"""后备流程专属工具

后备 ID 编解码保持零 IO；缓存写入归匹配工作流，不在工具层引入服务依赖。
"""

from .id_mapping import (
    encode_episode_id,
    decode_episode_id,
    encode_series_base_id,
    is_virtual_anime_id,
    is_fallback_episode_id,
)

__all__ = [
    # 纯算术（零IO）
    "encode_episode_id",
    "decode_episode_id",
    "encode_series_base_id",
    "is_virtual_anime_id",
    "is_fallback_episode_id",
]
