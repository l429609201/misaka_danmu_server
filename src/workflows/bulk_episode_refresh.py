"""批量刷新：并发读取和下载，按输入顺序持久化。"""
import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any

from src.rate_limiter import RateLimitExceededError
from src.schemas.import_schemas import ImportCounts
from src.services.service_container import get_database_service
from src.utils.danmaku.progress import BatchProgress, progress_range
from src.workflows.danmaku_import import save_danmaku_for_episode
from src.workflows.episode_download import iter_episode_batches

logger = logging.getLogger(__name__)


async def iter_bulk_refresh(
    episode_ids: list[int], manager: Any, rate_limiter: Any, progress_callback: Callable,
    config_service: Any, counts: ImportCounts,
) -> AsyncIterator[tuple[int, int, int, bool]]:
    """单源配额不足只跳过该来源；全局流控等待，保留逐条结果与统计。"""
    db = get_database_service()
    limited: set[str] = set()
    total = len(episode_ids)
    progress = BatchProgress(progress_callback, total, 5, 95)

    async def fetch(i: int) -> tuple[int, list | None]:
        episode_id = episode_ids[i]
        async with db.transaction():
            info = await db.episode.get_episode_provider_info(episode_id)
        index = info.get('episodeIndex', episode_id) if info else episode_id
        if not info or not info.get('providerName') or not info.get('providerEpisodeId'):
            return index, None
        provider = info['providerName']
        scraper = manager.get_scraper(provider)
        download = progress_range(progress.item(i, f'{provider} 第 {index} 集'), 0, 89)
        await download(0, '准备下载')
        while provider not in limited:
            try:
                await rate_limiter.check(provider)
                comments = await scraper.get_comments(info['providerEpisodeId'], pool='global', progress_callback=download)
                await download(100, '下载结束，等待处理')
                return index, comments or []
            except RateLimitExceededError as exc:
                if '全局速率限制' not in str(exc) and '__global__' not in str(exc):
                    limited.add(provider)
                    break
                await download(0, f'全局流控等待中，{exc.retry_after_seconds:.0f} 秒后继续')
                await asyncio.sleep(exc.retry_after_seconds + 1)
        return index, None

    async for i, result in iter_episode_batches(total, fetch):
        episode_id = episode_ids[i]
        index, added, success = episode_id, 0, False
        try:
            if isinstance(result, Exception):
                raise result
            index, comments = result
            if comments:
                await progress.report(i, 90, f'正在保存第 {index} 集弹幕')
                counts.comment_count += len(comments)
                added = await save_danmaku_for_episode(
                    episode_id, comments, config_service, force=True, update_fetch_time_on_skip=True, counts=counts,
                    progress_callback=progress.item(i, f'第 {index} 集'),
                )
                success = True
            elif comments is not None:
                # 只有实际下载过的空结果才更新时间，不将限流误报为刷新成功。
                async with db.transaction():
                    await db.episode.update_fetch_time(episode_id)
        except Exception as exc:
            logger.error('刷新分集 ID %s 时发生错误: %s', episode_id, exc, exc_info=True)
        await progress.report(i, 100, f'分集 ID {episode_id} 处理结束')
        yield episode_id, index, added, success
