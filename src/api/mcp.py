"""通过无状态 Streamable HTTP 暴露经授权的只读领域工具。"""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from time import perf_counter
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.shared.exceptions import McpError
from pydantic import ValidationError
from starlette.types import Message, Receive, Scope, Send

from src.api.control import gateway
from src.api.control.dependencies import audit, verify_api_key

_DESCRIPTIONS = {
    "catalog": "list 查询可用操作；describe 按 domain 和 action 获取单个操作的参数契约。",
    "library": "查询库内作品、来源、分集和剧集组。",
    "search": "查询在线媒体、分集和元数据。",
    "danmaku": "查询分集弹幕摘要。",
    "task": "查询后台任务及执行状态。",
    "scheduler": "查询定时任务和最近运行结果。",
    "scraper": "查询弹幕源公开信息。",
    "system": "查询输出设置或流控快照。",
    "diagnostic": "查询授权范围内的只读诊断摘要。",
}


def _tool_result(result: dict[str, Any]) -> types.ServerResult:
    # 同时兼容只读文本的客户端，以及使用结构化结果的客户端。
    data = jsonable_encoder(result)
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return types.ServerResult(types.CallToolResult(
        content=[types.TextContent(type="text", text=text)],
        structuredContent=data,
        isError=data["code"] >= 400,
    ))


def _create_server() -> Server:
    server = Server("Misaka Danmaku MCP Server", instructions="先用 operation_catalog 发现只读操作，无参数时 arguments 传 {}。")
    schema = gateway.ControlRequest.model_json_schema()
    domains = {name: domain for domain, name in gateway.DOMAINS.items()}

    @server.list_tools()
    async def _list_tools() -> list[types.Tool]:
        server.request_context.request.state.mcp_action = "tools/list"
        return [
            types.Tool(name=name, description=_DESCRIPTIONS[domain], inputSchema=schema)
            for domain, name in gateway.visible_domains("mcp", admin=False).items()
        ]

    async def _call_tool(call: types.CallToolRequest) -> types.ServerResult:
        request = server.request_context.request
        domain = domains.get(call.params.name)
        if domain not in gateway.visible_domains("mcp", admin=False):
            request.state.mcp_action = "tools/unknown"
            request.state.mcp_code = 404
            raise McpError(types.ErrorData(code=types.INVALID_PARAMS, message="未知或不可用的工具"))

        request.state.mcp_action = f"{domain}.invalid"
        try:
            body = gateway.ControlRequest.model_validate(call.params.arguments, strict=True)
        except ValidationError:
            request.state.mcp_code = 422
            return _tool_result(gateway.failure(422, "invalid_argument", "仅接受 action 和对象类型的 arguments"))

        # 只记注册过的名称，不能把调用者任意输入写进审计。
        if (domain, body.action) in gateway.OPERATIONS:
            request.state.mcp_action = f"{domain}.{body.action}"
        try:
            result = await gateway.dispatch(
                domain, body.action, body.arguments, channel="mcp", request=request, admin=False,
            )
            response = _tool_result(result)
            request.state.mcp_code = result["code"]
            return response
        except Exception:
            # 不让 SDK 把底层异常字符串直接作为 JSON-RPC 错误返回。
            request.state.mcp_code = 500
            return _tool_result(gateway.failure(500, "internal_error", "工具执行失败"))

    # 直接注册类型化处理器：未知工具用协议错误，业务参数错误用统一结果；
    # 不走 SDK 默认 jsonschema 校验，避免错误消息回显输入或记录任意工具名。
    server.request_handlers[types.CallToolRequest] = _call_tool
    return server


async def _check_access(request: Request) -> Response | None:
    config = request.app.state.config_service
    try:
        await verify_api_key(request)
    except HTTPException:
        return JSONResponse(gateway.failure(401, "unauthorized", "MCP 认证失败"), status_code=401)
    if str(await config.get("mcpEnabled", "true")).lower() not in {"true", "1"}:
        return JSONResponse(gateway.failure(403, "forbidden", "MCP 已关闭"), status_code=403)
    origins = request.headers.getlist("origin")
    if origins and origins != [f"{request.url.scheme}://{request.url.netloc}"]:
        return JSONResponse(gateway.failure(403, "forbidden", "不允许跨域调用 MCP"), status_code=403)
    # 无状态服务没有可恢复或可删除的会话，不建立空闲的独立 SSE 连接。
    if request.method != "POST":
        return Response(status_code=405, headers={"Allow": "POST"})
    return None


class _Endpoint:
    """原样交给 SDK 处理 ASGI 消息，避免读取或复制鉴权请求体。"""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope, receive)
        started = perf_counter()
        status = 500

        async def _send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            denied = await _check_access(request)
            if denied is not None:
                await denied(scope, receive, _send)
            else:
                await request.app.state.mcp_manager.handle_request(scope, receive, _send)
        finally:
            # JSON-RPC 传输成功不等于业务成功；鉴权失败与工具调用均仅写一次。
            action = getattr(request.state, "mcp_action", "mcp.transport")
            code = getattr(request.state, "mcp_code", status) if status == 200 else status
            await audit(request, action, code, (perf_counter() - started) * 1000)


def setup_mcp(app: FastAPI) -> None:
    """在主应用生命周期内启动 MCP，并精确匹配 /api/mcp，避免斜线重定向。"""
    server = _create_server()

    @asynccontextmanager
    async def _lifespan(application: FastAPI) -> AsyncIterator[None]:
        # SDK 的管理器只能运行一次；应用再次启动时必须重新创建。
        manager = StreamableHTTPSessionManager(server, stateless=True, json_response=True)
        async with manager.run():
            application.state.mcp_manager = manager
            try:
                yield
            finally:
                del application.state.mcp_manager

    router = APIRouter(lifespan=_lifespan)
    router.add_route("/api/mcp", _Endpoint(), methods=["POST", "GET", "DELETE"], include_in_schema=False)
    app.include_router(router)
