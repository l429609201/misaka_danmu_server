"""手动导入任务模块"""
import asyncio
import logging
from typing import Callable, Optional, List
from sqlalchemy.ext.asyncio import AsyncSession

from src.schemas import BatchManualImportItem
from src.rate_limiter import RateLimiter, RateLimitExceededError
from src.services.scraper_manager import ScraperManager
from src.services.service_container import get_database_service
from src.utils.danmaku.progress import BatchProgress
from src.utils.diagnostics.task_exceptions import DanmakuLocked, TaskFailed, TaskPauseForRateLimit, TaskSuccess
from src.services.task_manager import TaskStatus
# 单集及批量条目的业务直接交给 Workflow，任务只管理执行状态。
from src.workflows.manual_import import execute_manual_import
from src.workflows.manual_import_item import import_manual_item

logger = logging.getLogger(__name__)


async def manual_import_task(
    sourceId: int, animeId: int, title: Optional[str], episodeIndex: int, content: str, providerName: str,
    progress_callback: Callable, session: AsyncSession, manager: ScraperManager, rate_limiter: RateLimiter,
    config_service = None, scraperProvider: Optional[str] = None
):
    """后台任务：从URL手动导入弹幕。

    scraperProvider: 自定义源 URL 导入时，前端解析出的真实平台名（如 'bilibili'）。
                     有此参数时，跳过 XML 处理，直接用 scraperProvider 对应的 scraper 抓取，
                     但 DB 写入仍绑定到 sourceId/animeId。
    """

    # 入口只适配任务控制流，解析、抓取与保存不保留重复实现。
    try:
        message = await execute_manual_import(
            sourceId, animeId, title, episodeIndex, content, providerName,
            progress_callback, manager, rate_limiter, config_service, scraperProvider,
        )
    except DanmakuLocked:
        # 排队或下载期间锁定也属于跳过，不能发送导入成功通知。
        raise TaskSuccess(f"第 {episodeIndex} 集弹幕已锁定，已跳过，请先解锁再导入。", result={
            "skipped": True, "success_count": 0, "skipped_count": 1, "locked_skipped_count": 1,
        }) from None
    except RateLimitExceededError as exc:
        raise TaskPauseForRateLimit(
            retry_after_seconds=exc.retry_after_seconds,
            message=f"速率受限，将在 {exc.retry_after_seconds:.0f} 秒后自动重试...",
        ) from exc
    raise TaskSuccess(message)


async def batch_manual_import_task(
    sourceId: int, animeId: int, providerName: str, items: List[BatchManualImportItem],
    progress_callback: Callable, session: AsyncSession, manager: ScraperManager, rate_limiter: RateLimiter,
    scraperProvider: Optional[str] = None
):
    """后台任务：批量手动导入弹幕。

    scraperProvider: 自定义源批量 URL 导入时（如 B站合集），前端/调用方解析出的真实平台名
                     （如 'bilibili'）。有此参数时，即便 providerName='custom'，也按 URL 逐个调
                     scraperProvider 对应的 scraper 的 get_id_from_url 抓取弹幕，DB 写入仍绑定到
                     sourceId/animeId（与单集 manual_import_task 的 scraperProvider 语义一致）。
    """

    total_items = len(items)
    logger.info(f"开始批量手动导入任务: sourceId={sourceId}, provider='{providerName}', items={total_items}")
    await progress_callback(5, f"准备批量导入 {total_items} 个条目...")

    total_added_comments = 0
    failed_items = 0
    skipped_items = 0
    locked_items = 0

    progress = BatchProgress(progress_callback, total_items, 5, 95)
    # 预检一次读取整批锁，不在循环中逐集查询；限流重试后重新读取。
    db = get_database_service()
    async with db.transaction():
        protected = await db.episode.get_locked_indices(sourceId)
    i = 0
    while i < total_items:
        item = items[i]
        # 修正：使用 getattr 安全地访问可能不存在的 'title' 属性，
        # 以修复当请求体中的项目不包含 title 字段时引发的 AttributeError。
        # 这提供了向后兼容性，并使 title 字段成为可选。
        item_desc = getattr(item, 'title', None) or f"第 {item.episodeIndex} 集"
        await progress.report(i, 0, f'正在处理: {item_desc}')
        if item.episodeIndex in protected:
            locked_items += 1
            skipped_items += 1
            await progress.report(i, 100, f'{item_desc} 已锁定，跳过导入')
            i += 1
            continue

        try:
            # 单条业务返回统计值，任务只负责批次进度和重试。
            added_count, skipped, empty = await import_manual_item(
                sourceId, animeId, providerName, item, item_desc,
                manager, rate_limiter, scraperProvider, progress_callback=progress.item(i, item_desc),
            )
            total_added_comments += added_count
            skipped_items += int(skipped)
            failed_items += int(empty)
        except DanmakuLocked:
            skipped_items += 1
            locked_items += 1
            logger.info("%s 弹幕已锁定，跳过导入", item_desc)
        except RuntimeError as e:
            # 保存 Workflow 已完成自身回滚及补偿，不操作任务管理器传入的会话。
            logger.error(f"运行时错误，跳过条目 '{item_desc}': {str(e)}")
            failed_items += 1
        except RateLimitExceededError as e:
            logger.warning(f"批量导入任务因达到速率限制而暂停: {e}")
            await progress_callback(progress.current, f"速率受限，将在 {e.retry_after_seconds:.0f} 秒后自动重试...", status=TaskStatus.PAUSED)
            await asyncio.sleep(e.retry_after_seconds)
            async with db.transaction():
                protected = await db.episode.get_locked_indices(sourceId)
            await progress_callback(progress.current, f'正在重试: {item_desc}', status=TaskStatus.RUNNING)
            continue # 不增加 i，以便重试当前条目
        except Exception as e:
            logger.error(f"处理批量导入条目 '{item_desc}' 时失败: {e}", exc_info=True)
            failed_items += 1
        await progress.report(i, 100, f'{item_desc} 处理结束')
        i += 1

    comment_part = f"共获取 {total_added_comments} 条弹幕" if total_added_comments > 0 else "暂无弹幕数据"
    # 已存在是有效的幂等结果，不计为新增成功，也不算失败。
    success_count = total_items - failed_items - skipped_items
    all_failed = failed_items > 0 and failed_items == total_items
    outcome = "失败" if all_failed else "完成"
    lock_note = f"（其中 {locked_items} 个弹幕已锁定，请先解锁再导入）" if locked_items else ""
    final_message = (
        f"批量导入{outcome}。共处理 {total_items} 个条目，成功 {success_count} 个，"
        f"跳过 {skipped_items} 个{lock_note}，失败 {failed_items} 个，{comment_part}。"
    )
    if all_failed:
        raise TaskFailed(final_message)
    raise TaskSuccess(final_message, result={
        "success_count": success_count, "skipped_count": skipped_items, "failed_count": failed_items,
        "locked_skipped_count": locked_items,
    })
