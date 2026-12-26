"""后备匹配、详情、下载共用短期分集快照，主动刷新与导入不走这里。"""
import asyncio
import hashlib
import json
import logging
from typing import Any
from weakref import WeakKeyDictionary, WeakValueDictionary

from src.schemas import ProviderEpisodeInfo
from src.services.cache_service import get_cache_service
from src.utils.diagnostics import telemetry
from src.workflows.supplement_episodes import get_episodes_routed

logger = logging.getLogger(__name__)
_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
# 生命周期由任务管理器持有的终态事件决定，不按标题长期保存查询状态。
_pending: WeakValueDictionary[tuple[int, int, int, int], asyncio.Event] = WeakValueDictionary()
_task_ids: WeakKeyDictionary[asyncio.Event, str] = WeakKeyDictionary()


def track_predownload(anime_id: int, season: int, episode: int, source_id: int, done: asyncio.Event,
                      task_id: str | None = None) -> None:
    """按真实作品、季度、集号和来源登记预下载，供指定集搜索短暂复用。"""
    _pending[anime_id, season, episode, source_id] = done
    if task_id:
        _task_ids[done] = task_id


async def wait_for_predownload(anime_ids: set[int], season: int | None, episode: int) -> bool:
    """仅在同一集正预下载时短等，超时后继续原搜索，不取消下载。"""
    for (anime_id, current_season, index, _), done in list(_pending.items()):
        if anime_id not in anime_ids or index != episode or season not in (None, current_season):
            continue
        if done.is_set():
            continue
        telemetry.record('fallback', lookupKind='predownload', animeId=anime_id, episode=episode,
                         joined=True, joinedTaskId=_task_ids.get(done), triggerReason='already_running')
        try:
            async with asyncio.timeout(1.0):
                await done.wait()
        except TimeoutError:
            return False
        return True
    return False


async def reserve_fallback_anime(db: Any, provider: str, media_id: str, media_type: str | None,
                                 season: int, title: str, parsed_title: str) -> int:
    """调用方事务内按来源坐标租用编号，防止正式入库前详情和匹配重复分配。"""
    identity = json.dumps([provider, media_id, media_type, season])
    key = 'fallback_anime_lease:' + hashlib.sha256(identity.encode()).hexdigest()
    lease = await db.cache.locked_json(key, initialize=True)
    existing = await db.source.get_anime_id_by_source_media_id(provider, media_id, season, media_type=media_type)
    # 同一媒体编号可能涵盖多季，不能放宽季度取任意一条。
    real_id = existing or lease.get('anime_id') or await db.fallback.find_anime_by_title_season(
        title, parsed_title, season, media_type=media_type
    ) or await db.fallback.get_next_real_anime_id()
    await db.cache.set_json(key, {'anime_id': real_id}, 10800)
    return real_id


async def get_fallback_episodes(
    scraper_manager: Any, provider: str, media_id: str, db_media_type: str | None = None,
) -> list[ProviderEpisodeInfo]:
    """同一来源坐标串行填充；空结果、失败不缓存，调用方不共享可变对象。"""
    scraper = scraper_manager.get_scraper(provider)
    if not scraper:
        raise ValueError(f'弹幕源 {provider} 不可用')
    config = scraper_manager.config_service
    filters = [await config.get('globalEpisodeTitleFilterEnabled', 'false'),
               await config.get('globalEpisodeTitleFilterRegex', '')]
    identity = [provider, media_id, db_media_type, str(getattr(scraper, '__version__', '')), filters]
    key = 'fallback_eps:' + hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    cache = get_cache_service()
    lock = _locks.setdefault(key, asyncio.Lock())
    waited = lock.locked()
    async with lock:
        failure = 'unavailable' if cache is None else None
        if cache is not None:
            try:
                rows = await cache.get(key, region='search')
                if isinstance(rows, list) and rows:
                    result = [ProviderEpisodeInfo.model_validate(row) for row in rows]
                    telemetry.record('cache', lookupKind='episodes', region='search', cacheLayer='service',
                                     provider=provider, hit=True, joined=waited)
                    return result
            except Exception:
                failure = 'error'
                logger.warning('后备分集缓存读取失败，重新获取：%s', provider, exc_info=True)
        telemetry.record('cache', lookupKind='episodes', region='search', cacheLayer='service',
                         provider=provider, hit=False if not failure else None, failureType=failure)
        telemetry.record('fallback', lookupKind='episodes', provider=provider,
                         triggerReason='cache_error' if failure else 'cache_miss')
        episodes = await get_episodes_routed(scraper_manager, provider, media_id, db_media_type=db_media_type)
        if episodes and cache is not None:
            try:
                rows = [ep.model_dump(mode='json') for ep in episodes]
                await cache.set_many({key: (rows, 300)}, region='search')
            except Exception:
                telemetry.record('cache', lookupKind='episodes', region='search', cacheLayer='service',
                                 provider=provider, writeFailed=True)
                logger.warning('后备分集缓存写入失败，保留源站结果：%s', provider, exc_info=True)
        return episodes or []
