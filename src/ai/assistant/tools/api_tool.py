"""
御坂助手 · 只读控制领域与站内专用 UI 白名单
------------------------------------------------------------
控制领域仅调用应用注入的共享分发器，不透传凭据，不回调 HTTP。
订阅、日历等未纳入外部控制的专用操作仍经固定 UI 路由及确认卡执行。

安全边界：
- AI 只提交短动作或站内白名单 operation_id，不接收 URL、HTTP 方法、认证头或令牌作为路由。
- 未在白名单登记的 operation 一律拒绝（默认拒绝原则）。
- 写操作权限为 WRITE，由 agent 先向用户说明再执行。
- 返回值仍走 registry 的 sanitize_output 出口脱敏。
"""

import re
from functools import partial
from typing import Any, Awaitable, Callable, Dict

from src.core.config import settings
from src.schemas.auth import User

from ..api_gateway import (
    ApiExecutionError,
    ConfirmationMode,
    EFFECT_LABELS,
    execute_operation,
    is_destructive,
    list_exposed_operations,
    resolve_api_operation,
)
from ..security_gateway import ToolPermission
from .base import Tool, registry

VisibleDomains = Callable[[str, bool], dict[str, str]]
Dispatch = Callable[..., Awaitable[dict]]
_DOMAIN_LABELS = {
    "catalog": "操作目录：list 按关键词查摘要，describe 按 domain 和 action 查单项契约",
    "library": "媒体库作品、来源和分集", "task": "后台任务及执行状态",
    "scheduler": "定时任务和最近结果", "diagnostic": "性能、下载分段、来源与 Rust 诊断",
    "scraper": "弹幕源状态", "system": "系统设置摘要", "danmaku": "分集弹幕摘要",
}


def _admin(context: dict) -> bool | None:
    """只接受站内鉴权产生的用户对象；身份缺失或会话归属不符时拒绝。"""
    user = context.get("current_user")
    if not isinstance(user, User) or context.get("owner_id") != user.id:
        return None
    return user.username == (settings.admin.initial_user or "admin")


def _visible(discover: VisibleDomains, domain: str, name: str, context: dict) -> bool:
    admin = _admin(context)
    return admin is not None and discover("ai", admin).get(domain) == name


async def _dispatch(dispatch: Dispatch, domain: str, payload: dict, context: dict) -> dict:
    """固定渠道和领域，动作权限及业务参数由共享注册表再次校验。"""
    admin = _admin(context)
    if admin is None:
        return {"error": "需要站内登录"}
    action = payload.get("action")
    if (set(payload) != {"action", "arguments"} or not isinstance(action, str)
            or not re.fullmatch(r"[a-z][a-zA-Z0-9]*", action)
            or not isinstance(payload["arguments"], dict)):
        return {"error": "仅接受短 action 与 arguments 对象，请按操作目录修正参数"}
    return await dispatch(domain, action, payload["arguments"], channel="ai", admin=admin)


def register_api_gateway_tools(visible_domains: VisibleDomains, dispatch: Dispatch) -> None:
    """由应用入口注入领域目录和执行器；只注册 AI 渠道有权发现的只读入口。"""
    for domain, name in visible_domains("ai", True).items():
        label = _DOMAIN_LABELS[domain]
        registry.register(Tool(
            name=name, description=f"只读查询{label}",
            parameters={
                "type": "object", "additionalProperties": False,
                "required": ["action", "arguments"],
                "properties": {
                    "action": {"type": "string", "pattern": "^[a-z][a-zA-Z0-9]*$"},
                    "arguments": {"type": "object"},
                },
            },
            permission=ToolPermission.READ_ONLY,
            domain_visible=partial(_visible, visible_domains, domain, name),
            executor=partial(_dispatch, dispatch, domain),
            running_label=f"正在查询{label.split('：')[0]}",
        ))


async def _list_api_operations(
    arguments: Dict[str, Any], context: Dict[str, Any]
) -> Dict[str, Any]:
    """按需查询专用操作，禁止空关键词一次性拉取完整目录。"""
    keyword = arguments.get("keyword")
    if not isinstance(keyword, str) or not keyword.strip():
        return {"error": "缺少查询关键词"}
    keyword = keyword.strip().lower()
    items = []
    for op in list_exposed_operations():
        if keyword not in op.operation_id.lower() and keyword not in op.summary.lower():
            continue
        items.append({
            "operationId": op.operation_id,
            "summary": op.summary,
            # 风险三维：让 AI 据此决定说明措辞的轻重，而非只知道"是写操作"
            "effect": EFFECT_LABELS.get(op.effect, "操作"),
            "irreversible": is_destructive(op.effect),
            "needsConfirmation": op.required_confirmation is ConfirmationMode.REQUIRED,
            "resultSensitivity": op.result_sensitivity.value,
            "pathParams": op.path_params or None,
            "queryParams": op.query_params or None,
            "bodyFields": op.body_fields or None,
        })
    return {
        "total": len(items),
        "operations": items,
        "hint": (
            "选定 operationId 后用 call_api 执行。needsConfirmation 为 true 的操作会先暂停，"
            "由用户在界面确认后才执行；irreversible 为 true 的操作还应告知后果不可撤销。"
            "参数名必须与上面列出的完全一致。"
        ),
    }


async def _call_api(arguments: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """执行一个白名单 API 操作（内部 ASGI 调用，复用路由层校验）。"""
    operation_id = (arguments.get("operation_id") or "").strip()
    if not operation_id:
        return {"error": "缺少 operation_id，可先调 list_api_operations 查看可用操作"}

    operation = resolve_api_operation(operation_id)
    if operation is None:
        return {
            "error": f"操作 `{operation_id}` 不在允许清单内",
            "hint": "调 list_api_operations 查看当前可用的 operationId，不要自行猜测或拼造。",
        }

    for field_name, allowed_keys in (
        ("path_params", operation.path_params),
        ("query", operation.query_params),
        ("body", operation.body_fields),
    ):
        supplied = arguments.get(field_name)
        if supplied is None:
            supplied = {}
        if not isinstance(supplied, dict):
            return {"error": f"{field_name} 必须是对象"}
        unexpected = set(supplied) - set(allowed_keys)
        if unexpected:
            return {"error": f"{field_name} 含未开放字段：{', '.join(sorted(unexpected))}"}
    if set(arguments) - {"operation_id", "path_params", "query", "body"}:
        return {"error": "存在未开放的顶层参数"}

    app = context.get("app")
    current_user = context.get("current_user")
    authorization = context.get("authorization")
    if app is None or current_user is None or not authorization:
        return {"error": "运行环境不完整，无法执行 API 调用（缺少用户认证凭据）"}

    try:
        result = await execute_operation(
            operation,
            app=app,
            authorization=authorization,
            path_params=arguments.get("path_params") or {},
            query=arguments.get("query") or {},
            body=arguments.get("body"),
        )
    except ApiExecutionError as e:
        return {"error": str(e)}

    if not result.get("ok"):
        return {
            "error": result.get("error") or "接口调用失败",
            "status": result.get("status"),
            "operationId": operation.operation_id,
        }

    data = result.get("data")
    payload: Dict[str, Any] = {
        "ok": True,
        "operationId": operation.operation_id,
        "status": result.get("status"),
        "data": data,
    }
    if operation.success_hint:
        payload["message"] = operation.success_hint
    # 不可逆操作在结果里标明，供 AI 在复述时明确告知用户后果已生效且无法撤销
    if is_destructive(operation.effect):
        payload["irreversible"] = True

    return payload


def register_ui_tools() -> None:
    """注册非外部控制的 UI 白名单工具，按需查询，不内联目录。"""
    registry.register(Tool(
        name="list_api_operations",
        description=(
            "按关键词查站内专用操作及参数（订阅、日历、媒体服务器等），不含控制领域。"
        ),
        parameters={
            "type": "object",
            "required": ["keyword"],
            "properties": {
                "keyword": {
                    "type": "string",
                    "description": "按关键词过滤（如订阅、日历）",
                },
            },
        },
        permission=ToolPermission.READ_ONLY,
        executor=_list_api_operations,
        running_label="正在查询可用操作",
    ))
    registry.register(Tool(
        name="call_api",
        description=(
            "仅执行 list_api_operations 返回的站内专用操作，写入须经确认卡；不可代调控制领域。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "operation_id": {
                    "type": "string",
                    "description": "操作标识，必须来自 list_api_operations 返回的清单，不得自行拼造",
                },
                "path_params": {
                    "type": "object",
                    "description": "路径参数",
                },
                "query": {
                    "type": "object",
                    "description": "查询参数",
                },
                "body": {
                    "type": "object",
                    "description": "请求体字段，字段名须与操作声明的 bodyFields 一致",
                },
            },
            "required": ["operation_id"],
        },
        permission=ToolPermission.WRITE,
        executor=_call_api,
        running_label="正在执行系统操作",
    ))
