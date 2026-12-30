"""
异步方法耗时跟踪装饰器

用于搜索源（BaseScraper 子类）的方法耗时统计。
装饰器只记录日志；并发搜索由调用方计时，避免未消费的计时记录长期驻留。
"""

import logging
import time
from functools import wraps
from typing import Any, Callable

logger = logging.getLogger(__name__)


def track_performance(func: Callable) -> Callable:
    """
    装饰器：跟踪异步方法的执行时间，不影响并发性能。

    被装饰方法所属实例需具备 logger 与 provider_name 属性
    （BaseScraper 子类均满足）。

    Args:
        func: 待装饰的异步方法

    Returns:
        包装后的异步方法；无论成功或抛错都会记录耗时
    """

    @wraps(func)
    async def wrapper(self, *args, **kwargs) -> Any:
        start_time = time.perf_counter()
        try:
            result = await func(self, *args, **kwargs)
            elapsed = time.perf_counter() - start_time
            self.logger.info(
                f"[{self.provider_name}] {func.__name__} 耗时: {elapsed:.3f}s"
            )
            return result
        except Exception:
            elapsed = time.perf_counter() - start_time
            # 失败同样记录耗时，便于定位超时来源
            self.logger.warning(
                f"[{self.provider_name}] {func.__name__} 失败耗时: {elapsed:.3f}s"
            )
            raise

    return wrapper
