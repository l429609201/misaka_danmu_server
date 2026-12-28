"""
弹幕获取核心流程（完整版）

职责：
1. 从数据库读取弹幕
2. 自动刷新检测和触发
3. 预下载下一集
4. 输出处理（简繁转换、采样、播放历史）
5. 路由到后备流程（匹配后备、搜索后备）
"""

import asyncio
import logging
from collections import Counter
from datetime import timedelta
from typing import Any

from fastapi import Request

from src.core.timezone import get_app_timezone, get_now
from src.schemas.dandan import CommentResponse as DandanCommentsResponse
from src.services.service_container import (
    get_database_service,
    get_task_manager,
    get_scraper_manager,
    get_rate_limiter,
    get_title_recognition_manager,
)
from src.services.config_service import get_config_service
from src.services.danmaku_service import DanmakuService
from src.services.cache_service import get_cache_service
from src.workflows.comments.helpers import (
    coalesce_or_own,
    release_coalesce,
)
# 复用现有预下载入口，避免调用已删除的 tasks.download 模块。
from src.workflows.danmaku.predownload_flow import (
    predownload_next_episode_flow,
    wait_for_refresh_task as wait_for_episode_refresh,
)
from src.workflows.comments.output_flow import apply_output_config
from src.workflows.comments.timing_rules import PlaybackTiming
from src.utils.misc.play_history import updated_play_history

# 导入后备流程
from src.workflows.match.fallback_flow import handle_match_fallback_comments, pending_download_response
from src.workflows.search.fallback_flow import handle_search_fallback_comments

logger = logging.getLogger(__name__)


async def get_comments_for_dandan(
    episodeId: int,
    token: str,
    request: Request,
    chConvert: int = 0,
    fromTime: int = 0,
    withRelated: bool = True,
    async_mode: bool = False,
    timing: PlaybackTiming = PlaybackTiming(),
) -> DandanCommentsResponse:
    """获取弹幕，协调自动刷新、预下载、输出处理和后备流程。"""
    task_manager = get_task_manager()
    config_service = get_config_service()
    related = withRelated and str(await config_service.get('danmakuMergeOutputEnabled', 'false')).lower() == 'true'

    await wait_for_refresh_task(episodeId, task_manager, max_wait_seconds=15.0)
    episode, groups = await _library_comments(episodeId, related)
    if groups:
        try:
            await check_and_trigger_refresh(episode, task_manager, config_service)
        except Exception as e:
            logger.warning(f"分集 {episodeId} 自动刷新检测失败: {e}")
        try:
            await trigger_predownload_next_episode(episodeId, None, task_manager, config_service)
        except Exception as e:
            logger.warning(f"分集 {episodeId} 预下载触发失败: {e}")
        return await process_output(groups, episode, token, chConvert, timing, config_service)

    # 锁定的空集（含文件缺失）不能回退到旧的虚拟编号缓存或重新下载。
    if episode.get('danmakuLocked'):
        return DandanCommentsResponse(count=0, comments=[])

    # 等下载时不要占用数据库连接；唤醒后另开事务才能看到其他任务的提交。
    am_i_owner, event = await coalesce_or_own(episodeId)
    if not am_i_owner:
        try:
            await asyncio.wait_for(event.wait(), timeout=30.0)
        except asyncio.TimeoutError:
            # 继续检查已提交的数据，避免恰好在超时边界丢失结果。
            pass
        episode, groups = await _library_comments(episodeId, related)
        if groups:
            return await process_output(groups, episode, token, chConvert, timing, config_service)
        if episode.get('danmakuLocked'):
            return DandanCommentsResponse(count=0, comments=[])
        # 虚拟编号与实际分集不同时，使用下载成功后发布的原始缓存。
        result = await handle_search_fallback_comments(episodeId, token, None, async_mode, chConvert=chConvert)
        if not result and async_mode:
            result = await pending_download_response(episodeId)
        return await timing.apply_response(result or DandanCommentsResponse(count=0, comments=[]), episodeId)

    try:
        # 后备流程按需自持短事务，不传递已关闭的请求会话。
        result = await handle_match_fallback_comments(
            episodeId, token, None, request, async_mode, chConvert=chConvert
        )
        if not result:
            result = await handle_search_fallback_comments(episodeId, token, None, async_mode, chConvert=chConvert)
        return await timing.apply_response(result or DandanCommentsResponse(count=0, comments=[]), episodeId)
    finally:
        await release_coalesce(episodeId)


async def _library_comments(episode_id: int, related: bool) -> tuple[dict, list[tuple[dict, list[dict]]]]:
    # 只在查询快照时占用连接；缓存、XML 和批量计算都在事务外完成。
    db = get_database_service()
    async with db.transaction():
        rows = await db.episode.list_playback_sources(episode_id, related)
    if not rows or rows[0]['id'] != episode_id:
        return {}, []
    primary = rows[0]
    if not primary.get('isEnabled') or primary['episodeIndex'] <= 0:
        rows = [primary]
    # 同平台可能有多个视频版本，只有明确点选的版本可消除歧义。
    counts = Counter(row['providerName'].strip().casefold() for row in rows)
    groups = []
    paths = set()
    reader = DanmakuService(db)
    for row in rows:
        path = row['danmakuFilePath'] or ''
        name = row['providerName'].strip().casefold()
        if row is not primary and (not name or counts[name] != 1 or not path or path in paths):
            continue
        paths.add(path)
        items = await reader.fetch_comments(row['id'], file_path=path)
        if items:
            groups.append((row, items))
    return primary, groups


async def wait_for_refresh_task(episodeId: int, task_manager, max_wait_seconds: float = 15.0) -> None:
    """按实际任务去重键等待刷新，避免将去重键误当成任务 UUID。"""
    await wait_for_episode_refresh(episodeId, task_manager, max_wait_seconds)


async def check_and_trigger_refresh(episode: dict, task_manager: Any, config_service: Any) -> None:
    """按获取时间和条数阈值触发自动刷新，默认关闭。"""
    if episode.get('danmakuLocked'):
        return
    refresh_days = int(await config_service.get("danmakuAutoRefreshDays", "0"))
    if refresh_days <= 0 or not episode['fetchedAt']:
        return
    threshold = int(await config_service.get("danmakuRefreshThreshold", "5000"))
    if threshold > 0 and (episode['commentCount'] or 0) >= threshold:
        return
    # 数据库时间使用应用时区的无时区时间，避免与 UTC aware 时间直接比较。
    fetched_at = episode['fetchedAt']
    if fetched_at.tzinfo is not None:
        fetched_at = fetched_at.astimezone(get_app_timezone()).replace(tzinfo=None)
    if fetched_at >= get_now() - timedelta(days=refresh_days):
        return
    episode_id = episode['id']
    manager = get_scraper_manager()
    rate_limiter = get_rate_limiter()
    await task_manager.submit_task(
        task_manager.build_task_coro_factory(
            'refresh_episode', episodeId=episode_id, manager=manager, rate_limiter=rate_limiter,
            config_service=config_service,
        ),
        f"自动刷新分集 {episode_id}",
        unique_key=f"refresh-episode-{episode_id}",
        task_type="refresh_episode",
        task_parameters={"episodeId": episode_id},
        queue_type="download",
    )


async def trigger_predownload_next_episode(episodeId: int, _session, task_manager, config_service) -> None:
    """复用预下载编排；保留会话位置参数兼容调用，内部由编排管理事务。"""
    await predownload_next_episode_flow(
        episodeId, config_service, task_manager,
        get_scraper_manager(), get_rate_limiter(), get_title_recognition_manager(),
    )


async def process_output(
    groups: list[tuple[dict, list[dict]]], episode: dict, token: str, chConvert: int,
    timing: PlaybackTiming, config_service: Any,
) -> DandanCommentsResponse:
    """多源先校时去重，只对最终集合采样一次；单源保留原输出顺序。"""
    merged = len(groups) > 1 or groups[0][0]['id'] != episode['id']
    comments_data = await timing.apply_sources(groups) if merged else groups[0][1]
    processed_comments = await apply_output_config(comments_data, config_service, chConvert)
    result = DandanCommentsResponse(count=len(processed_comments), comments=processed_comments)
    if not merged:
        result = await timing.apply_response(result, episode['id'], episode)
    # 每次播放仅记录请求作品；不为关联来源另开会话或重复写入。
    try:
        cache = get_cache_service()
        key = f'play_history_{token}'
        history = await cache.get(key=key, region='default')
        await cache.set(key=key, value=updated_play_history(history or [], episode), ttl=600, region='default')
    except Exception as exc:
        logger.warning('记录分集 %s 播放历史失败：%s', episode['id'], exc)
    return result
