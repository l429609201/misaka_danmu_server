"""
弹幕评论相关业务流程

包含：
- 获取弹幕流程
- 弹幕过滤和处理
- 弹幕缓存管理
- 请求合并机制
"""

from .helpers import (
    coalesce_or_own,
    release_coalesce,
    process_comments_for_dandanplay,
)
from .external_flow import get_external_comments_from_url
# 主流程反向调用匹配后备；仅在调用处直接导入，避免加载输出工具时循环初始化。

__all__ = [
    'coalesce_or_own',
    'release_coalesce',
    'process_comments_for_dandanplay',
    'get_external_comments_from_url',
]
