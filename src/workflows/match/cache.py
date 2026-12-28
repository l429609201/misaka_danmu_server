"""匹配后备弹幕和整季缓存编排；锁定分集只允许向轮询方发布本地结果。"""

import logging
from typing import Any

from src.schemas.dandan.constants import (
    COMMENTS_FETCH_CACHE_PREFIX,
    COMMENTS_FETCH_CACHE_TTL,
    EPISODE_MAPPING_TTL,
    FALLBACK_SEARCH_CACHE_PREFIX,
    FALLBACK_SEARCH_CACHE_TTL,
)
from src.services.cache_service import get_cache_service
from src.services.danmaku_service import DanmakuService
from src.services.service_container import get_database_service
from src.utils.diagnostics.task_exceptions import TaskSuccess
from src.utils.fallback.id_mapping import encode_series_base_id
from src.workflows.dandan.helpers import set_db_cache

logger = logging.getLogger(__name__)

# 缓存 region（与 helpers 旧封装一致，统一用 "default"）
_CACHE_REGION = "default"


async def locked_episode_id(anime_id: int, provider: str, media_id: str, index: int) -> int | None:
    """按真实来源和入库集号查锁，不能用预测的虚拟编号或源站集号代替。"""
    db = get_database_service()
    async with db.transaction():
        source = await db.source.get_by_provider_and_media(anime_id, provider, media_id)
        episode = await db.episode.get_by_source_and_index(source.id, index) if source else None
        return episode.id if episode and episode.danmakuLocked else None


async def read_locked_comments(episode_id: int, virtual_id: int) -> list[dict]:
    """并发等待者也要拿到本地结果；文件缺失时用空列表覆盖残留的后备缓存。"""
    db = get_database_service()
    async with db.transaction():
        episode = await db.episode.get_by_id(episode_id)
        path = episode.danmakuFilePath if episode else None
    stored = await DanmakuService(db).fetch_comments(episode_id, file_path=path) if path else []
    await set_db_cache(None, COMMENTS_FETCH_CACHE_PREFIX, f'comments_{virtual_id}', stored, COMMENTS_FETCH_CACHE_TTL)
    return stored


def locked_skip_result(index: int) -> TaskSuccess:
    """锁定跳过不计下载成功，避免触发入库通知。"""
    return TaskSuccess('分集弹幕已锁定，跳过后备下载并沿用本地结果', result={
        'skipped': True, 'locked_skipped_count': 1, 'comment_count': 0,
        'success_count': 0, 'episode_range': str(index),
    })


def _to_serializable(value: Any) -> Any:
    """将 value 转为可写入缓存的形式。

    统一缓存后端（hybrid/redis/database）在 L2 落地时需要可 JSON 序列化的数据。
    这里对 dict/list 原样返回（后端自行序列化），仅兜底处理不可直接序列化的对象。
    why: 原 set_db_cache 会对非基础类型调用 convert_to_serializable；后备这 3 种缓存
    写入的都是 dict（已是基础类型组合），无需额外转换，保持简单。
    """
    return value


async def _safe_set(key: str, value: Any, ttl: int) -> bool:
    """统一的"纯写"入口：backend 为 None 时 no-op 降级，异常不外抛。

    Returns:
        True 表示已写入；False 表示 backend 不可用或写入失败（已降级/记日志）。
    """
    backend = get_cache_service()
    if backend is None:
        logger.debug(f"缓存后端不可用，跳过写入（no-op 降级）: {key}")
        return False
    try:
        await backend.set(key, _to_serializable(value), ttl=ttl, region=_CACHE_REGION)
        return True
    except Exception as e:
        logger.warning(f"后备缓存写入失败（忽略）: key={key}, 错误: {e}")
        return False


async def write_episode_comment_cache(
    episode_id: int, comments: list, ttl: int = COMMENTS_FETCH_CACHE_TTL
) -> bool:
    """写入弹幕缓存，供 /comment 接口快速返回。

    完整键：COMMENTS_FETCH_CACHE_PREFIX + f"comments_{episode_id}"
           = "comments_fetch_comments_{episode_id}"
    TTL：默认 300 秒（5 分钟）
    """
    key = f"{COMMENTS_FETCH_CACHE_PREFIX}comments_{episode_id}"
    return await _safe_set(key, comments, ttl)


async def write_series_fallback_cache(
    real_anime_id: int, source_order: int, info: dict, ttl: int = EPISODE_MAPPING_TTL
) -> bool:
    """写入整季基准缓存，供连续播放时下一集请求命中并触发后备下载。

    完整键：f"fallback_episode_{baseId}"（**无前缀**，对照 comments.py:665）
           baseId = 25{real_anime_id:06d}{source_order:02d}0000
    TTL：默认 10800 秒（3 小时）

    Args:
        info: 整部剧缓存数据（real_anime_id/provider/mediaId/final_title/
              original_title/final_season/media_type/imageUrl/year/total_episodes）
    """
    base_id = encode_series_base_id(real_anime_id, source_order)
    key = f"fallback_episode_{base_id}"
    return await _safe_set(key, info, ttl)


async def write_match_season_cache(
    pure_title: str, season: int, info: dict, ttl: int = FALLBACK_SEARCH_CACHE_TTL
) -> bool:
    """写入整季匹配缓存，供后续 /match 请求直接命中（避免重新搜索）。

    完整键：FALLBACK_SEARCH_CACHE_PREFIX + f"match_season_{pure_title}_{season}"
           = "fallback_search_match_season_{pure_title}_{season}"（对照 comments.py:713）
    TTL：默认 3600 秒（1 小时）

    why: 由后备下载写入，但被后备匹配读取（跨流程复用）。
         pure_title 需为 parse_search_keyword 解析后的纯标题，与读取端保持一致。

    Args:
        info: 整季匹配数据（provider/mediaId/real_anime_id/virtual_anime_id/
              final_title/original_title/final_season/source_order/media_type/
              imageUrl/year/timestamp）
    """
    key = f"{FALLBACK_SEARCH_CACHE_PREFIX}match_season_{pure_title}_{season}"
    return await _safe_set(key, info, ttl)
