"""来源实例内共享的请求起始间隔，不持有 HTTP 客户端。"""
import asyncio
import time
from email.utils import parsedate_to_datetime

from src.utils.diagnostics.telemetry import download_timer


class RequestGate:
    """按实际发起时间排队，已在排队的请求也要遵守后到的退避信号。"""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._last = float('-inf')
        self._blocked_until = 0.0
        self._slow_until = 0.0
        self._successes = 0

    def segment_interval(self, initial: float) -> float:
        """同一来源每成功八片提速一档，自动档最多每秒十次。"""
        return max(0.1, initial - 0.1 * (self._successes // 8))

    def record_segment(self, success: bool) -> None:
        """失败后重新预热，冷却期间的在途成功响应不计入提速。"""
        if not success:
            self._successes = 0
        elif time.monotonic() >= self._slow_until:
            self._successes = min(16, self._successes + 1)

    async def wait(self, interval: float) -> None:
        """仅在发起前等待，不把响应耗时叠加到下一次间隔。"""
        with download_timer('intervalWaitMs'):
            async with self._lock:
                while True:
                    now = time.monotonic()
                    spacing = max(interval, 1.0) if now < self._slow_until else interval
                    delay = max(self._blocked_until, self._last + spacing) - now
                    if delay <= 0:
                        self._last = now
                        return
                    await asyncio.sleep(delay)

    def defer(self, retry_after: str | None, minimum: float, *, recovery: float = 0.0) -> None:
        """兼容 Retry-After 的秒数和 HTTP 日期；并行响应只能延长冷却。"""
        delay = minimum
        if retry_after:
            try:
                value = retry_after.strip()
                seconds = float(int(value)) if value.isascii() and value.isdigit() else (
                    parsedate_to_datetime(value).timestamp() - time.time()
                )
                delay = max(delay, seconds)
            except (TypeError, ValueError, OverflowError, OSError):
                pass
        self._blocked_until = max(self._blocked_until, time.monotonic() + delay)
        self._successes = 0
        if recovery:
            self._slow_until = max(self._slow_until, self._blocked_until + recovery)
