"""播放阶段批量适配，未覆盖的格式交还 Python。"""
import re
from typing import Any

from .runtime import resolve


def _batch(operation: str, items: Any, field: str, *args: Any) -> list | None:
    func = resolve(operation)
    if func is None or type(items) is not list:
        return None
    try:
        return func([item.get(field, '') for item in items], *args)
    except (TypeError, OverflowError, UnicodeError):
        return None


def sample_indices(items: list, target: int) -> list[int] | None:
    """按原始 p 字段采样，避免使用可能未同步的 t。"""
    return _batch('sample_indices', items, 'p', target)


def format_output(items: list) -> list[str] | None:
    """将标准存储格式转换成播放器字段。"""
    return _batch('format_output', items, 'p')


def repeat_indices(items: Any, threshold: int) -> set[int] | None:
    """仅加速次数识别，随机颜色仍按原顺序生成。"""
    result = _batch('repeat_indices', items, 'm', threshold)
    return set(result) if result is not None else None


def filter_literals(items: list, patterns: str) -> list[int] | None:
    """仅处理不涉及大小写折叠的中文及数字字面量，正则保留原语义。"""
    if not resolve('filter_literals'):
        return None
    words = patterns.strip().split('|')
    if not all(re.fullmatch(r'[\u4e00-\u9fff0-9]+', word) for word in words):
        return None
    return _batch('filter_literals', items, 'm', words)
