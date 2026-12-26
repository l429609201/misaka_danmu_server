"""分集映射的批量构造与兼容回退，不读写缓存。"""
from typing import Any

from src.schemas.dandan.constants import EPISODE_MAPPING_CACHE_PREFIX, EPISODE_MAPPING_TTL

from .runtime import resolve

MappingBatch = tuple[int, dict[str, tuple[dict[str, Any], int]]]


def _build_episode_mappings_python(
    episode_indices: dict[int, int], provider: str, media_id: str,
    original_title: str, season: int, timestamp: float,
) -> MappingBatch:
    real_ids = {int(str(episode_id)[2:8]) for episode_id in episode_indices}
    if len(real_ids) != 1:
        raise ValueError("一次切源只能更新同一作品的分集映射")
    return real_ids.pop(), {
        f"{EPISODE_MAPPING_CACHE_PREFIX}{episode_id}": ({
            "provider": provider, "media_id": media_id,
            "episode_index": index, "original_title": original_title,
            "season": season, "timestamp": timestamp,
        }, EPISODE_MAPPING_TTL)
        for episode_id, index in episode_indices.items()
    }


def episode_mappings(
    episode_indices: dict[int, int], provider: str, media_id: str,
    original_title: str, season: int, timestamp: float,
) -> MappingBatch:
    """按输入顺序生成同一作品的分集缓存记录，非标准编号沿用 Python 切片规则。"""
    args = (episode_indices, provider, media_id, original_title, season, timestamp)
    if type(episode_indices) is dict:
        func = resolve('episode_mappings', len(episode_indices))
        if func is not None:
            # 在 Python 侧定义字段顺序，原生逐集浅拷贝模板，复用不可变元数据。
            template = dict(provider=provider, media_id=media_id, episode_index=None,
                            original_title=original_title, season=season, timestamp=timestamp)
            result = func(episode_indices, template, EPISODE_MAPPING_CACHE_PREFIX, EPISODE_MAPPING_TTL)
            if result is not None:
                return result
    return _build_episode_mappings_python(*args)
