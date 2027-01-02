"""分集下载编排：每批并发获取，按原顺序交付，保存仍由调用方串行完成。"""
import asyncio
import logging
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import nullcontext
from time import monotonic
from typing import Any, TypeVar

from src.rate_limiter import RateLimiter, RateLimitExceededError
from src.utils.danmaku.progress import BatchProgress
from src.utils.danmaku.segment_cache import bypass_segment_cache
from src.utils.danmaku.segments import DOWNLOAD_CONCURRENCY, share_segment_pool
from src.utils.diagnostics import telemetry

logger = logging.getLogger(__name__)
_T = TypeVar('_T')


async def iter_episode_batches(
    total: int, fetch: Callable[[int], Awaitable[_T]],
) -> AsyncIterator[tuple[int, _T | Exception]]:
    """限制分集和嵌套分段并发；一批完成后才交付，避免整季结果滞留。"""
    async def one(i: int) -> _T | Exception:
        try:
            return await fetch(i)
        except Exception as exc:
            return exc

    for start in range(0, total, DOWNLOAD_CONCURRENCY):
        indices = range(start, min(start + DOWNLOAD_CONCURRENCY, total))
        with share_segment_pool(), telemetry.batch_scope(start // DOWNLOAD_CONCURRENCY + 1):
            async with asyncio.TaskGroup() as group:
                tasks = deque(group.create_task(one(i)) for i in indices)
        # 消费一集就释放相应 Task，避免保存后仍持有全批结果及上一批尾集。
        for i in indices:
            yield i, tasks.popleft().result()


async def iter_episode_comments(
    scraper: Any, episodes: Sequence, rate_limiter: RateLimiter, progress_callback: Callable,
    first_episode_comments: list | None = None, is_fallback: bool = False,
    fallback_type: str | None = None, *, wait_all_limits: bool = False,
    force_refresh: bool = False,
) -> AsyncIterator[tuple[int, list | Exception | None]]:
    """返回原始位置而非集号，避免同集号不同记录错配。"""
    total = len(episodes)
    logger.info('下载 %d 个分集，分集和独立分段并发上限均为 %d', total, DOWNLOAD_CONCURRENCY)
    report = BatchProgress(progress_callback, total, 30, 90).report

    async def fetch(i: int) -> list | None:
        episode = episodes[i]
        if not episode.episodeId:
            raise ValueError('缺少源站分集ID')

        async def progress(percent: float, description: str) -> None:
            await report(i, percent, description)

        await report(i, 0, f'正在获取 {episode.title}')
        while True:
            try:
                if is_fallback:
                    if not fallback_type:
                        raise ValueError('后备任务必须指定fallback_type参数')
                    await rate_limiter.check_fallback(fallback_type, scraper.provider_name)
                else:
                    await rate_limiter.check(scraper.provider_name)
                # 只读预检后仍须由统一入口原子占额，不能绕过许可直接调用源。
                # 仅手动刷新在抓取期间跳过分片缓存，不影响自动下载或后续入库。
                with bypass_segment_cache() if force_refresh else nullcontext():
                    result = await scraper.get_comments(episode.episodeId, progress_callback=progress,
                                                        pool=fallback_type if is_fallback else 'global')
                await report(i, 100, f'{episode.title} 获取完成，共 {len(result or [])} 条')
                return result
            except RateLimitExceededError as exc:
                # 预检拒绝与真实占额分开统计，未下载的等待不冒充源站网络失败。
                quota = dict(provider=scraper.provider_name, episodeId=episode.episodeId,
                             pool=fallback_type if is_fallback else 'global')
                if not wait_all_limits and '全局速率限制' not in str(exc) and '__global__' not in str(exc):
                    telemetry.record('quota', **quota, quotaOutcome='limited')
                    raise
                await report(i, 0, f'流控等待中，{exc.retry_after_seconds:.0f} 秒后继续')
                start_wait = monotonic()
                outcome = 'cancelled'
                try:
                    await asyncio.sleep(exc.retry_after_seconds + 1)
                    outcome = 'waited'
                finally:
                    telemetry.record('quota', **quota, quotaOutcome=outcome, quotaWaitMs=(monotonic() - start_wait) * 1000)

    start = int(total > 0 and first_episode_comments is not None)
    if start:
        await report(0, 100, '复用首集验证弹幕')
        yield 0, first_episode_comments
        first_episode_comments = None
    # 同批部分请求可能已成功占额；先交付这些结果再上抛单源限流，不丢弃成功下载。
    limited = None
    async for index, result in iter_episode_batches(total - start, lambda i: fetch(i + start)):
        if isinstance(result, RateLimitExceededError):
            limited = result
        else:
            yield index + start, result
        del result
        if limited is not None and (index + 1 == total - start or (index + 1) % DOWNLOAD_CONCURRENCY == 0):
            raise limited


async def download_episode_comments_concurrent(
    scraper: Any, episodes: list, rate_limiter: RateLimiter, progress_callback: Callable,
    first_episode_comments: list | None = None, is_fallback: bool = False, fallback_type: str | None = None,
    *, force_refresh: bool = False,
) -> list[tuple[int, list | None]]:
    """兼容单集刷新等列表调用方；限流不能冒充无弹幕。"""
    results = []
    async for i, result in iter_episode_comments(scraper, episodes, rate_limiter, progress_callback,
                                                  first_episode_comments, is_fallback, fallback_type,
                                                  force_refresh=force_refresh):
        if isinstance(result, Exception):
            logger.error('分集 %s 下载失败: %s', episodes[i].title, result)
            result = None
        results.append((episodes[i].episodeIndex, result))
    return results
