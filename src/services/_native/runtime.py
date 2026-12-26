"""进程内原生能力、执行策略和固定大小的累计统计，不保存参数或返回对象。"""
import platform
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from time import perf_counter_ns
from typing import Any, Callable

from src.utils.diagnostics import telemetry

try:
    # 镜像中的组件与流控同级，仅在缺少该模块时兼容开发环境安装的 wheel。
    try:
        import src.misaka_danmu_rust as _extension
    except ModuleNotFoundError as missing:
        if missing.name != 'src.misaka_danmu_rust':
            raise
        import misaka_danmu_rust as _extension
except (ImportError, OSError, RuntimeError) as exc:
    _extension = None
    _error = str(exc)
else:
    _error = ''

_enabled = False
_operations = ('generate_xml', 'parse_xml', 'normalize_batch', 'sample_indices',
               'format_output', 'repeat_indices', 'filter_literals', 'candidate_masks',
               'merge_order', 'adjust_times', 'playback_pipeline', 'filter_regex',
               'normalize_search_titles', 'fallback_match_scores', 'episode_mappings',
               'density', 'merge_sources', 'playback_timing', 'extract_season_episode_batch',
               'parse_ezdmw_xml')
_disabled: frozenset[str] = frozenset()
# 离线基准按批量行数分流；单独排序在 8192 行仍落后，32768 行才有收益。
_thresholds = {
    'candidate_masks': 64, 'filter_regex': 1024, 'merge_order': 32768,
    'filter_literals': 64, 'repeat_indices': 64, 'sample_indices': 64,
    'playback_pipeline': 64, 'density': 64, 'merge_sources': 64, 'playback_timing': 64,
    'episode_mappings': 32, 'extract_season_episode_batch': 32,
    'normalize_search_titles': 8192, 'fallback_match_scores': 1024,
}
_override: ContextVar[dict[str, int]] = ContextVar('native_thresholds', default={})
_lock = Lock()
_stats = {name: dict(hits=0, fallbacks=0, skipped=0, errors=0, ns=0) for name in _operations}


@contextmanager
def override_thresholds(values: dict[str, int]) -> Iterator[None]:
    """基准测试仅覆盖当前上下文，退出时恢复正常策略。"""
    token = _override.set(dict(values))
    try:
        yield
    finally:
        _override.reset(token)


def set_disabled(names: frozenset[str]) -> None:
    """整批替换分项配置，避免读取到更新一半的集合。"""
    global _disabled
    _disabled = names


def is_disabled(name: str) -> bool:
    """组合计算也需要尊重单项开关。"""
    return name in _disabled


def configure(enabled: bool) -> None:
    """原子替换本进程的同步开关。"""
    global _enabled
    _enabled = enabled


def resolve(name: str, size: int | None = None) -> Callable[..., Any] | None:
    """决策跳过、调用回退与有效空结果分开统计，锁不跨越原生计算。"""
    if name not in _stats:
        return None
    # 适配计时只覆盖本层决策和包装开销，不把调用方准备参数的时间算入原生耗时。
    started = perf_counter_ns()
    counts = _stats[name]
    minimum = _override.get().get(name, _thresholds.get(name, 0))
    func = getattr(_extension, name, None)
    reason = None
    decision = 'skipped'
    if not _enabled:
        reason = 'disabled'
    elif is_disabled(name):
        reason = 'operation_disabled'
    elif size is not None and size < minimum:
        reason = 'threshold'
    elif getattr(_extension, 'API_VERSION', None) != 1 or not callable(func):
        decision = 'fallback'
        reason = 'missing_extension' if _extension is None else (
            'api_mismatch' if getattr(_extension, 'API_VERSION', None) != 1 else 'missing_operation'
        )
    if reason:
        with _lock:
            counts['fallbacks' if decision == 'fallback' else 'skipped'] += 1
        telemetry.record('rust', operation=name, size=size, decision=decision, reason=reason,
                         adapterMs=(perf_counter_ns() - started) / 1_000_000)
        return None

    decision_ns = perf_counter_ns() - started

    def measured(*args: Any, **kwargs: Any) -> Any:
        start = perf_counter_ns()
        error = False
        try:
            result = func(*args, **kwargs)
        except (TypeError, ValueError, OverflowError, RuntimeError, OSError):
            # 不捕获进程退出、取消和内存耗尽等不可恢复错误。
            error = True
            result = None
        elapsed = perf_counter_ns() - start
        with _lock:
            counts['hits' if result is not None else 'fallbacks'] += 1
            counts['errors'] += int(error)
            counts['ns'] += elapsed
        telemetry.record('rust', operation=name, size=size,
                         decision='hit' if result is not None else 'fallback',
                         reason='error' if error else 'unsupported' if result is None else 'hit',
                         nativeMs=elapsed / 1_000_000,
                         adapterMs=(decision_ns + perf_counter_ns() - start - elapsed) / 1_000_000)
        return result

    return measured


def status() -> dict[str, Any]:
    """区分配置意图、二进制可用性和实际生效状态。"""
    supported = [key for key in _operations if getattr(_extension, 'API_VERSION', None) == 1
                 and callable(getattr(_extension, key, None))]
    with _lock:
        snapshot = {name: row.copy() for name, row in _stats.items()}
    for name, row in snapshot.items():
        row['calls'] = row['hits'] + row['fallbacks'] + row['skipped']
        row['totalMs'] = round(row.pop('ns') / 1_000_000, 6)
        row['minSize'] = _thresholds.get(name, 0)
    disabled = _disabled
    return dict(configured=_enabled, available=bool(supported), enabled=_enabled and bool(set(supported) - disabled),
                architecture=platform.machine(), disabled=sorted(disabled), statistics=snapshot,
                api_version=getattr(_extension, 'API_VERSION', None),
                version=getattr(_extension, 'VERSION', None), capabilities=supported, import_error=_error)
