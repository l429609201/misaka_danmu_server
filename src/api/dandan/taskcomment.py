"""
弹幕异步任务轮询接口

GET /taskcomment/{taskId} — 轮询弹幕下载任务状态。
任务完成后返回 episodeId，客户端用此 ID 调 /comment/{episodeId} 获取弹幕。
"""

from fastapi import APIRouter, Depends, Path

# 轮询响应使用协议 Schema，不再依赖已删除的数据库模型兼容层。
from src.schemas.dandan import comment as models
from src.workflows.taskcomment import poll_danmaku_task_flow

from .route_handler import get_token_from_path, DandanApiRoute

taskcomment_router = APIRouter(route_class=DandanApiRoute)


@taskcomment_router.get(
    "/taskcomment/{taskId}",
    response_model=models.TaskCommentResponse,
    response_model_exclude_none=True,
    summary="[Misaka扩展] 轮询弹幕异步任务状态"
)
async def poll_danmaku_task(
    taskId: str = Path(..., description="由 /comment/{episodeId}?async=1 返回的任务ID"),
    token: str = Depends(get_token_from_path),
) -> models.TaskCommentResponse:
    """
    轮询弹幕下载任务状态，不返回弹幕内容。

    - **pending**：任务仍在执行，返回 progress/description，客户端继续轮询
    - **completed**：任务完成，返回 episodeId，客户端用此 ID 调 /comment/{episodeId} 获取弹幕
    - **failed**：任务失败，返回 description 说明原因
    """
    return await poll_danmaku_task_flow(taskId)
