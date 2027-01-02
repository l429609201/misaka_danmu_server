"""刷新任务模块，业务交给 Workflow，入口仅管理任务生命周期。"""
import logging
from typing import Any, Callable, List

from sqlalchemy.ext.asyncio import AsyncSession

from src.rate_limiter import RateLimiter
from src.workflows.source_refresh_import import prepare_source_refresh_import
from src.services.scraper_manager import ScraperManager
from src.services.task_manager import TaskManager
from src.utils.diagnostics.task_exceptions import DanmakuLocked, TaskFailed, TaskSuccess
from src.workflows.title_recognition import TitleRecognitionWorkflow
from src.services.metadata_service import MetadataService
from src.services.performance_service import TaskProfiler
from src.schemas.import_schemas import ImportCounts
from src.schemas.performance import FLOW_FULL_REFRESH, FLOW_SINGLE_REFRESH, FLOW_BULK_REFRESH
from src.utils.parsing.filename_parser import format_episode_ranges
from src.workflows.bulk_episode_refresh import iter_bulk_refresh
from src.workflows.episode_refresh import refresh_one_episode
from src.workflows.source_refresh import refresh_stored_source
from .import_core import generic_import_task

logger = logging.getLogger(__name__)

async def full_refresh_task(sourceId: int, session: AsyncSession, scraper_manager: ScraperManager, task_manager: TaskManager, rate_limiter: RateLimiter, progress_callback: Callable, metadata_manager: MetadataService, config_service = None):
    """
    后台任务：全量刷新一个已存在的番剧。

    优化：直接使用数据库中已存储的分集 ID 获取弹幕，不依赖源站的"获取分集列表"接口。
    这样可以避免因源站接口不稳定（如限流）导致的刷新失败。
    """
    profiler = TaskProfiler(FLOW_FULL_REFRESH)
    logger.info(f"开始刷新源 ID: {sourceId}")
    try:
        # 全量刷新业务由 Workflow 自持短事务，任务仅负责生命周期。
        message, result = await refresh_stored_source(
            sourceId, scraper_manager, rate_limiter, progress_callback, config_service,
        )
        # 空响应或无净增是跳过；只有所有已处理条目都失败才标记失败。
        if result["failed_count"] and not (result["success_count"] or result["skipped_count"]):
            raise TaskFailed(message)
        raise TaskSuccess(message, result=result)

    except (TaskSuccess, TaskFailed):
        await profiler.flush(session)
        raise
    except Exception as e:
        await profiler.flush(session)
        # 数据事务由服务上下文负责回滚，不触碰任务注入会话。
        logger.error(f"全量刷新任务 (源ID: {sourceId}) 失败: {e}", exc_info=True)
        raise


async def refresh_episode_task(
    episodeId: int, session: AsyncSession, manager: ScraperManager, rate_limiter: RateLimiter,
    progress_callback: Callable, config_service: Any = None, *, unlock_version: int | None = None,
    force_refresh: bool = False,
) -> None:
    """后台任务：刷新单个分集的弹幕"""
    profiler = TaskProfiler(FLOW_SINGLE_REFRESH)
    logger.info(f"开始刷新分集 ID: {episodeId}")
    try:
        # 单集刷新策略统一由 Workflow 承担，任务仅记录完成信号。
        message = await refresh_one_episode(
            episodeId, manager, rate_limiter, progress_callback, config_service, profiler,
            unlock_version=unlock_version, force_refresh=force_refresh,
        )
        raise TaskSuccess(message)
    except DanmakuLocked:
        # 排队或下载期间重新锁定属于业务跳过，不触发失败重试。
        await profiler.flush(session)
        raise TaskSuccess("分集弹幕已锁定或锁版本已变化，已跳过刷新。", result={
            "success_count": 0, "failed_count": 0, "skipped_count": 1, "locked_skipped_count": 1,
        }) from None
    except TaskSuccess:
        await profiler.flush(session)
        raise
    except Exception as e:
        await profiler.flush(session)
        logger.error(f"刷新分集 ID: {episodeId} 时发生严重错误: {e}", exc_info=True)
        raise


async def refresh_bulk_episodes_task(episodeIds: List[int], session: AsyncSession, manager: ScraperManager, rate_limiter: RateLimiter, progress_callback: Callable, config_service = None):
    """后台任务：批量刷新多个分集的弹幕"""
    profiler = TaskProfiler(FLOW_BULK_REFRESH)
    total = len(episodeIds)
    logger.info(f"开始批量刷新 {total} 个分集")
    await progress_callback(5, f"准备刷新 {total} 个分集...")

    success_episodes = []  # 存储 (episodeNumber, episodeId) 元组
    failed_episodes = []   # 存储 (episodeNumber, episodeId) 元组
    counts = ImportCounts()
    total_added_comments = 0

    # 区间压缩复用纯工具层；任务报告仅保留展示格式。

    try:

        # 批次内只并发获取，工作流按原顺序更新计数和入库。
        async for episode_id, episode_index, added_count, succeeded in iter_bulk_refresh(
            episodeIds, manager, rate_limiter, progress_callback, config_service, counts,
        ):
            total_added_comments += added_count
            target = success_episodes if succeeded else failed_episodes
            target.append((episode_index, episode_id))

        success_count = len(success_episodes)
        failed_count = len(failed_episodes)

        success_ranges = "<" + (format_episode_ranges([item[0] for item in success_episodes], separator=",") or "无") + ">"
        failed_ranges = "<" + (format_episode_ranges([item[0] for item in failed_episodes], separator=",") or "无") + ">"

        comment_part = f"共获取 {total_added_comments} 条弹幕" if total_added_comments > 0 else "暂无新弹幕"
        # 只有非空批次的每个条目都失败时，才报告任务失败。
        all_failed = failed_count > 0 and failed_count == total
        outcome = "失败" if all_failed else "完成"
        message = f"批量刷新{outcome}，共处理 {total} 个，成功 {success_count} 个 {success_ranges}，失败 {failed_count} 个 {failed_ranges}，{comment_part}。"
        if counts.locked_skipped_count:
            message += f"\n锁定跳过: {counts.locked_skipped_count} 集"
        if all_failed:
            raise TaskFailed(message)
        counts.episode_range = format_episode_ranges([index for index, _ in success_episodes], separator=",")
        raise TaskSuccess(message, result={
            **counts.model_dump(), "success_count": success_count,
            "failed_count": failed_count, "skipped_count": counts.locked_skipped_count,
        })
    except (TaskSuccess, TaskFailed):
        await profiler.flush(session)
        raise
    except Exception as e:
        await profiler.flush(session)
        # 每次保存自持事务，失败不再回滚无关的任务会话。
        logger.error(f"批量刷新分集任务失败: {e}", exc_info=True)
        raise


async def incremental_refresh_task(sourceId: int, nextEpisodeIndex: int, session: AsyncSession, manager: ScraperManager, task_manager: TaskManager, config_service, rate_limiter: RateLimiter, metadata_manager: MetadataService, progress_callback: Callable, animeTitle: str, title_recognition_manager: TitleRecognitionWorkflow) -> None:
    """管理单集增量导入生命周期，源信息与参数由 Workflow 准备。"""
    parameters = await prepare_source_refresh_import(sourceId, animeTitle, nextEpisodeIndex)
    await generic_import_task(
        **parameters, session=session, progress_callback=progress_callback,
        manager=manager, task_manager=task_manager, config_service=config_service,
        metadata_manager=metadata_manager, rate_limiter=rate_limiter,
        title_recognition_manager=title_recognition_manager,
    )


async def fill_missing_task(sourceId: int, session: AsyncSession, manager: ScraperManager, task_manager: TaskManager, config_service, rate_limiter: RateLimiter, metadata_manager: MetadataService, progress_callback: Callable, animeTitle: str, title_recognition_manager: TitleRecognitionWorkflow) -> None:
    """仅补全未收录分集，下载前过滤已有集，保存时再次查重。"""
    # 获取完整目录用于查缺，但不把已有集交给弹幕下载流程。
    parameters = await prepare_source_refresh_import(sourceId, animeTitle, None)
    await generic_import_task(
        **parameters, session=session, progress_callback=progress_callback,
        manager=manager, task_manager=task_manager, config_service=config_service,
        metadata_manager=metadata_manager, rate_limiter=rate_limiter,
        title_recognition_manager=title_recognition_manager,
        only_missing_source_id=sourceId,
    )
