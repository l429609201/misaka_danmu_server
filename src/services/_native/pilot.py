"""来源解析试点：业务回退由来源提供，避免复制协议或反向依赖来源模块。"""
from collections.abc import Callable
from contextvars import ContextVar
from time import perf_counter_ns

from src.services._native import runtime
from src.utils.diagnostics.telemetry import download_timer

# 仅离线基准设置接收器；线上不保留任何调用样本。
benchmark_sink: ContextVar[Callable[[int, int], None] | None] = ContextVar('xml_benchmark', default=None)


def parse_ezdmw_xml(xml: str, fallback: Callable[[str], list[dict]]) -> list[dict]:
    """一次处理整个文档；空列表是正常命中，不能误走第二次解析。"""
    with download_timer('parseMs'):
        func = runtime.resolve('parse_ezdmw_xml', len(xml))
        if func is None:
            return fallback(xml)
        sink = benchmark_sink.get()
        start = perf_counter_ns() if sink else 0
        result = func(xml)
        if result is None:
            return fallback(xml)
        kernel_ns, rows = result
        comments = [{'p': p, 'm': text} for p, text in rows]
        if sink:
            sink(kernel_ns, perf_counter_ns() - start - kernel_ns)
        return comments
