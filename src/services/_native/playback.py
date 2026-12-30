"""播放阶段批量适配，未覆盖的格式交还 Python。"""
import re
from typing import Any

from . import runtime

# 只放行两端语义一致的原子；拒绝内联标志、反向引用、Unicode 类和集合运算。
_LITERAL = re.compile(r'[\u4e00-\u9fff0-9]+(?:\|[\u4e00-\u9fff0-9]+)*')
_SAFE_REGEX = re.compile(
    r'(?:[\u4e00-\u9fff0-9a-zA-Z ._#,:!。！？|()^$*+?\-]'
    r'|\[0-9\]|\[[\u4e00-\u9fff0-9]+\]|\{[0-9]+(?:,[0-9]*)?\})+'
)


def _case_class(match: re.Match[str]) -> str:
    # re.IGNORECASE 的 ASCII 字母还会匹配四个非 ASCII 字符。
    letter = match[0].lower()
    extra = {'i': 'İı', 'k': 'K', 's': 'ſ'}.get(letter, '')
    return f'[{letter}{letter.upper()}{extra}]'


def _rules(patterns: str) -> tuple[list[str], str | None] | None:
    text = (patterns or '').strip()
    if not text:
        return [], None
    if _LITERAL.fullmatch(text):
        return text.split('|'), None
    if len(text) > 4096:
        return None
    lines = [text] if '\n' not in text else [
        line.strip() for line in text.split('\n') if line.strip() and not line.strip().startswith('#')
    ]
    for line in lines:
        # Python 3.11 的占有量词在 Rust 中含义不同；无效规则由参考实现记录日志。
        if not _SAFE_REGEX.fullmatch(line) or '(?' in line or re.search(r'[?*+}]\+', line):
            return None
        try:
            re.compile(line, re.IGNORECASE)
        except (re.error, OverflowError, RecursionError):
            return None
    return [], re.sub('[a-zA-Z]', _case_class, '|'.join(lines)) if lines else None


def _batch(operation: str, items: Any, field: str, *args: Any) -> list | None:
    if type(items) is not list:
        return None
    func = runtime.resolve(operation, len(items))
    if func is None:
        return None
    return func([item.get(field, '') for item in items], *args)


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


def filter_indices(items: list, patterns: str) -> list[int] | None:
    """按规则类型选择字面量或兼容正则批处理。"""
    rules = _rules(patterns)
    if rules is None:
        runtime.mark('unsupported_regex')
        return None
    words, pattern = rules
    if pattern is not None:
        return _batch('filter_regex', items, 'm', pattern)
    return _batch('filter_literals', items, 'm', words) if words else None


def prepare_playback(items: list[dict], limit: int, patterns: str) -> list[dict] | None:
    """一次完成标准化、按时间采样和黑名单过滤，仅复制最终保留的弹幕。"""
    if type(items) is not list:
        return None
    if runtime.is_disabled('normalize_batch') or (0 < limit < len(items) and runtime.is_disabled('sample_indices')):
        runtime.mark('component_disabled')
        return None
    rules = _rules(patterns)
    if rules is None:
        runtime.mark('unsupported_regex')
        return None
    words, pattern = rules
    if (words and runtime.is_disabled('filter_literals')) or (pattern and runtime.is_disabled('filter_regex')):
        runtime.mark('component_disabled')
        return None
    compact = runtime.compact_playback()
    func = runtime.resolve('playback_pipeline', len(items), implementation=compact)
    if func is None:
        return None
    if compact is not None:
        return func(items, max(0, limit), words, pattern)
    texts = [item.get('m', '') for item in items] if words or pattern else []
    rows = func([item.get('p', '') for item in items], texts, max(0, limit), words, pattern)
    return [dict(items[i], p=p) for i, p in rows] if rows is not None else None
