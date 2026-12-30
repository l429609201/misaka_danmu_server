"""弹幕统计和校时的批量适配；未启用或遇到不兼容输入时按原规则计算。"""

from collections import Counter
from math import isfinite

from src.services._native import runtime
from src.utils.danmaku.timing import scale_timestamp

Correction = tuple[float, tuple[float, float] | None] | None


def _source(attr: str) -> str:
    # 编辑器取最后一组括号，与播放器标签识别不同。
    if '[' in attr and ']' in attr:
        return attr[attr.rfind('[') + 1:attr.rfind(']')]
    return 'unknown'


def density(comments: list[dict]) -> dict:
    """汇总来源、每分钟分布、时间范围与按时间稳定排序的前一百条预览。"""
    func = runtime.resolve('density', len(comments))
    result = None
    if func is not None:
        result = func([(c.get('t', 0), c.get('p', '')) for c in comments])
    if result is None:
        times = [c.get('t', 0) for c in comments]
        start, end = min(times, default=0), max(times, default=0)
        counts = Counter(_source(c.get('p', '')) for c in comments).items()
        minutes = Counter(int(t // 60) for t in times)
        preview = sorted(range(len(times)), key=times.__getitem__)[:100]
    else:
        start, end, counts, minutes, preview = result
    preview_comments = (comments[i] for i in preview)
    minute_count = int(end // 60) + 1 if comments else 0
    # 异常时间戳不能按跨度申请数十亿个空桶；超过七天只列有弹幕的分钟。
    buckets = range(minute_count) if minute_count <= 7 * 1440 + 1 else sorted(m for m in minutes if m >= 0)
    return {
        'totalCount': len(comments),
        'timeRange': {'start': start, 'end': end},
        'sources': [{'name': name, 'count': count} for name, count in counts],
        'distribution': [{'minute': m, 'count': minutes.get(m, 0)}
                         for m in buckets],
        'comments': [{'time': c.get('t', 0), 'content': c.get('m', ''), 'source': _source(c.get('p', ''))}
                     for c in preview_comments],
    }


def merge_sources(sources: list[tuple[list[dict], float]], deduplicate: bool) -> list[dict]:
    """对手动选择的每组弹幕独立偏移，按请求顺序留首条后稳定排序。"""
    if any(not isfinite(offset) for _, offset in sources):
        raise ValueError('偏移秒数必须为有限数值')
    total = sum(len(items) for items, _ in sources)
    # 直接写回要求偏移为原生浮点数，整数相加时保留 Python 原有的结果类型。
    render = None
    if deduplicate and all(type(offset) is float for _, offset in sources):
        render = runtime.compact_merge(rows=True)
    compact = (render or runtime.compact_merge()) if deduplicate else None
    if compact is not None:
        func = runtime.resolve('merge_sources', total, implementation=compact)
        order = func(sources) if func is not None else None
        if order is not None:
            if render is not None:
                return order
            comments = []
            offsets = []
            for items, offset in sources:
                comments.extend(items)
                offsets.extend([offset] * len(items))
            output = []
            for i in order:
                comment = comments[i]
                time = comment['t'] + offsets[i]
                _, sep, rest = comment['p'].partition(',')
                output.append(dict(comment, t=time, p=f'{time:.3f}{sep}{rest}'))
            return output
        func = None
    elif deduplicate and total >= 50_000:
        runtime.mark('prefer_reference')
        func = None
    else:
        func = runtime.resolve('merge_sources', total)
    result = None
    if func is not None:
        result = func([([(c['t'], c['m'] if deduplicate else '') for c in items], offset)
                       for items, offset in sources], deduplicate)
    if result is None:
        result = []
        seen = set()
        for source, (items, offset) in enumerate(sources):
            for i, comment in enumerate(items):
                time = comment['t'] + offset
                if not isfinite(time):
                    raise ValueError('偏移后的时间超出范围')
                if deduplicate:
                    key = f"{time:.1f}_{comment['m']}"
                    if key in seen:
                        continue
                    seen.add(key)
                result.append((source, i, time, f'{time:.3f}'))
        result.sort(key=lambda row: row[2])
    output = []
    for source, i, time, stamp in result:
        comment = sources[source][0][i]
        _, sep, rest = comment['p'].partition(',')
        output.append(dict(comment, t=time, p=stamp + sep + rest))
    return output


def _adjust(p: str, correction: Correction) -> str:
    if not correction or not correction[0]:
        return p
    offset, durations = correction
    timestamp, sep, suffix = p.partition(',')
    try:
        seconds = float(timestamp)
    except ValueError:
        return p
    if not sep or not isfinite(seconds) or seconds < 0:
        return p
    adjusted = scale_timestamp(seconds, *durations) if durations else max(0., seconds + offset)
    if not isfinite(adjusted):
        raise ValueError('校时后的弹幕时间超出范围')
    return f'{adjusted:.3f}{sep}{suffix}'


def playback_timing(attrs: list[str], corrections: list[Correction], strict: bool) -> list[str]:
    """按已匹配规则校时；单次请求传播异常，后台规则保留异常行。"""
    func = runtime.resolve('playback_timing', len(attrs))
    if func is not None:
        result = func(attrs, corrections)
        if result is not None and len(result) == len(attrs):
            return result
        runtime.mark('invalid_output')
    output = []
    for attr, correction in zip(attrs, corrections, strict=True):
        try:
            output.append(_adjust(attr, correction))
        except ValueError:
            if strict:
                raise
            output.append(attr)
    return output
