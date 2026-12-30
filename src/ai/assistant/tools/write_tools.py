"""
御坂助手 · 站内手动运行定时任务（非外部控制动作）
------------------------------------------------------------
写类工具权限为 WRITE；模型提出操作后由 Web 端展示确认卡，
服务端领取当前用户的一次性令牌后才执行。
确认后透传当前用户的 Bearer 凭据，复用固定 UI 路由的验证与任务提交逻辑。
"""

from typing import Any, Dict

from ..api_gateway.contracts import ActionEffect
from ..api_gateway.executor import ApiExecutionError, execute_operation
from ..api_gateway.policy import ApiOperation
from ..security_gateway import ToolPermission
from .base import Tool, registry


async def _call_ui(
    context: Dict[str, Any], method: str, path: str,
    *, path_params: Dict[str, Any] | None = None, body: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """确认后以真实用户身份调用固定 UI 路由，错误交给注册表包装。"""
    if context.get("confirmed_action") is not True:
        return {"error": "操作尚未获得本次确认"}
    authorization = context.get("authorization")
    if not isinstance(authorization, str) or not authorization.lower().startswith("bearer ") or not authorization[7:].strip():
        return {"error": "当前渠道没有可透传的登录凭据，无法调用站内接口"}
    try:
        result = await execute_operation(
            ApiOperation(operation_id="assistant.write", method=method, path=path,
                         summary="助手写操作", effect=ActionEffect.EXTERNAL_SIDE_EFFECT,
                         path_params={key: key for key in (path_params or {})}),
            app=context.get("app"), authorization=authorization,
            path_params=path_params, body=body,
        )
    except ApiExecutionError as exc:
        return {"error": str(exc)}
    if not result.get("ok"):
        return {"error": result.get("error") or "接口调用失败"}
    data = result.get("data")
    return data if isinstance(data, dict) else {"data": data}


async def _run_scheduled_task(arguments: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """经 UI 路由立即触发指定定时任务。"""
    raw_task_id = arguments.get("taskId")
    task_id = raw_task_id.strip() if isinstance(raw_task_id, str) else ""
    if not task_id:
        return {"error": "缺少 taskId"}
    return await _call_ui(
        context, "POST", "/ui/scheduled-tasks/{taskId}/run",
        path_params={"taskId": task_id},
    )


def register_write_tools() -> None:
    """注册写类工具（权限 WRITE，需二次确认）。"""
    registry.register(Tool(
        name="run_scheduled_task",
        description="立即触发运行一个定时任务(如增量刷新)。需用户确认。taskId 来自定时任务列表。",
        parameters={
            "type": "object",
            "properties": {
                "taskId": {"type": "string", "description": "定时任务 ID"},
            },
            "required": ["taskId"],
        },
        permission=ToolPermission.WRITE,
        executor=_run_scheduled_task,
        running_label="运行定时任务",
        # 会真实触发抓取/刷新，对外部弹幕源产生请求，属外部副作用
        effect=ActionEffect.EXTERNAL_SIDE_EFFECT,
    ))
