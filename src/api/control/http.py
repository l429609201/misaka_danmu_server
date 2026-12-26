"""外部控制的固定领域入口：只处理 HTTP 协议和最终审计。"""

from collections.abc import Awaitable, Callable
from time import perf_counter
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Security
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ValidationError

from .dependencies import api_key_scheme, audit, verify_api_key
from .gateway import DOMAINS, OPERATIONS, ControlRequest, dispatch, failure


class ControlMissing(BaseModel):
    """缺失项或已脱敏的错误原因。"""

    reason: str
    message: str
    field: str | None


class ControlResult(BaseModel):
    """普通响应的公共字段，动作特有字段见目录。"""

    code: int
    missing: list[ControlMissing]
    data: Any


def _response(result: dict[str, Any] | Response, request: Request) -> Response:
    # 不读取流式响应，避免阻塞 SSE 或将文件、空响应再次编码。
    if isinstance(result, Response):
        return result
    code = result["code"]
    if code == 204:
        return Response(status_code=204)
    headers = {}
    retry_after = getattr(request.state, "control_retry_after", None)
    if code == 429 and retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return JSONResponse(jsonable_encoder(result), status_code=code, headers=headers)


async def _parse_request(request: Request) -> ControlRequest | dict[str, Any]:
    # 在鉴权后手动解析，避免框架默认 422 回显输入以及绕过审计。
    if request.query_params:
        return failure(422, "invalid_argument", "不接受查询参数")
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
        return failure(415, "unsupported_media_type", "请使用 application/json")
    try:
        return ControlRequest.model_validate_json(await request.body(), strict=True)
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_context=False, include_url=False)
        if errors[0]["type"] == "json_invalid":
            return failure(400, "invalid_argument", "请求体不是合法 JSON")
        # 只向客户端指出固定契约字段，不回显任意用户提供的属性名。
        fields = {e["loc"][0] for e in errors if e["loc"]}
        known = [field for field in ("action", "arguments") if field in fields]
        if not known:
            return failure(422, "invalid_argument", "仅接受 action 和对象类型的 arguments")
        result = failure(422, "invalid_argument", "参数缺失或格式错误", known[0])
        for field in known[1:]:
            result["missing"].extend(failure(422, "invalid_argument", "参数缺失或格式错误", field)["missing"])
        return result


def _endpoint(domain: str) -> Callable[[Request], Awaitable[Response]]:
    # 领域由注册时的闭包固定，不能被查询参数或请求体覆盖。
    async def execute(request: Request) -> Response:
        """执行当前领域的一个动作；向目录入口提交 describe 可查看参数模型。"""
        start = perf_counter()
        action = "invalid"
        code = 500
        try:
            try:
                await verify_api_key(request)
            except HTTPException:
                code = 401
                return _response(failure(code, "unauthorized", "外部控制认证失败"), request)

            body = await _parse_request(request)
            if isinstance(body, ControlRequest):
                if (domain, body.action) in OPERATIONS:
                    action = body.action
                result = await dispatch(domain, body.action, body.arguments, channel="http", admin=True, request=request)
            else:
                result = body
            response = _response(result, request)
            code = response.status_code
            return response
        except Exception:
            # 网关之外的协议、依赖或序列化异常也不能把原始输入泄露给客户端。
            code = 500
            return _response(failure(code, "internal_error", "控制请求处理失败"), request)
        finally:
            await audit(request, f"{domain}.{action}", code, (perf_counter() - start) * 1000)

    return execute


def _register(router: APIRouter, domain: str, tool: str) -> None:
    # OpenAPI 只列出本领域动作，具体参数按需从同一注册表查询。
    actions = {name: op for (key, name), op in OPERATIONS.items() if key == domain}
    schema = ControlRequest.model_json_schema()
    schema["properties"]["action"]["enum"] = list(actions)
    parameters = []
    if any(op.access == '高危' for op in actions.values()):
        parameters.append({'name': 'X-Confirm-Operation', 'in': 'header', 'required': False,
                           'schema': {'type': 'string'}, 'description': '高危动作必须确认：领域.动作，如 system.updateConfig'})
    statuses = {op.code for op in actions.values()} | {400, 401, 403, 404, 409, 415, 422, 429, 500, 502, 503, 504}
    responses: dict[int, dict[str, Any]] = {
        code: {"model": ControlResult} for code in sorted(statuses) if code != 204
    }
    if 204 in statuses:
        responses[204] = {"description": "配置已更新，无响应体"}
    if domain == "system":
        responses[200]["content"] = {"text/event-stream": {"schema": {"type": "string"}}}
    router.add_api_route(
        f"/{domain}", _endpoint(domain), methods=["POST"], operation_id=tool, name=tool,
        summary=tool, responses=responses,
        openapi_extra={"parameters": parameters, "requestBody": {"required": True, "content": {"application/json": {"schema": schema}}}},
    )


# Header 依赖只声明 OpenAPI 安全方案；实际鉴权在审计范围内完成。
control_router = APIRouter(dependencies=[Security(api_key_scheme)])
for _domain, _tool in DOMAINS.items():
    _register(control_router, _domain, _tool)
