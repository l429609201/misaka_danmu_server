"""
实时任务状态 API：提供当前正在执行的任务快照
"""
import asyncio
import json
import logging
from typing import AsyncGenerator

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from src.api.auth import get_current_user
from src.api.dependencies import get_task_manager
from src.schemas.auth import User
from src.services.task_manager import TaskManager

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/task-status/live")
async def get_live_task_status(
    current_user: User = Depends(get_current_user),
    task_manager: TaskManager = Depends(get_task_manager),
) -> StreamingResponse:
    """
    SSE 推送当前正在执行的任务状态
    返回格式：{"running": [{"taskId": "...", "title": "..."}], "pendingCount": 5, "pausedCount": 2}
    """
    async def event_generator() -> AsyncGenerator[str, None]:
        yield ": connected\n\n"
        try:
            while True:
                try:
                    snapshot = task_manager.get_queue_snapshot()
                    data = json.dumps(snapshot, ensure_ascii=False)
                    yield f"data: {data}\n\n"
                except Exception as exc:
                    logger.exception("任务状态 SSE 构建失败: %s", exc)
                    # 发送可解析的错误事件并继续重试
                    data = json.dumps({"error": "任务状态暂时不可用"}, ensure_ascii=False)
                    yield f"data: {data}\n\n"
                await asyncio.sleep(1.0)
        except asyncio.CancelledError:
            # 客户端断开属于正常生命周期
            pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
    )
