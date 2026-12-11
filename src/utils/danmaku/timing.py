"""不依赖存储格式的弹幕校时计算。"""

from math import frexp, isfinite, ldexp


def scale_timestamp(seconds: float, source_duration: float, target_duration: float) -> float:
    """按目标/来源时长换算非负时间（秒），不限制在片尾，也不提前舍入。"""
    if not isfinite(source_duration) or not isfinite(target_duration) or min(source_duration, target_duration) <= 0:
        raise ValueError("来源时长和目标时长必须为正有限数值")
    if not isfinite(seconds) or seconds < 0:
        raise ValueError("弹幕时间必须为非负有限数值")
    # 单独组合尾数和指数，避免比例本身溢出/下溢而误判可表示的结果。
    t, et = frexp(seconds)
    src, es = frexp(source_duration)
    dst, ed = frexp(target_duration)
    try:
        return ldexp(t * (dst / src), et + ed - es)
    except OverflowError as exc:
        raise ValueError("比例校时后的时间超出范围") from exc
