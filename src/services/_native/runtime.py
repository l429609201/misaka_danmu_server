"""进程内原生能力、执行策略和固定大小的累计统计，不保存参数或返回对象。"""
import platform
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
from threading import Lock
from time import perf_counter_ns
from typing import Any, Callable

from src.utils.danmaku.progress import current_work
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
_payload_ops = ('extract_json', 'extract_xml', 'extract_html', 'extract_embedded_json', 'extract_protobuf', 'convert_danmaku')
_operations = _payload_ops + ('generate_xml', 'parse_xml', 'normalize_batch', 'sample_indices',
               'format_output', 'repeat_indices', 'filter_literals', 'candidate_masks',
               'merge_order', 'adjust_times', 'playback_pipeline', 'filter_regex',
               'normalize_search_titles', 'fallback_match_scores', 'episode_mappings',
               'density', 'merge_sources', 'playback_timing', 'extract_season_episode_batch',
               'parse_danmaku_xml', 'decode_json', 'decompress', 'parse_filename')
_disabled: frozenset[str] = frozenset()
_lock = Lock()
_stats = {name: dict(hits=0, fallbacks=0, skipped=0, errors=0, ns=0, prepare=0, finish=0, reasons={}, providers={}) for name in _operations}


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


@dataclass(slots=True)
class _Call:
    name: str
    start: int
    size: int | None = None
    entered: int = 0
    elapsed: int = 0
    reason: str = 'unsupported_input'
    provider: str | None = None

    def publish(self) -> None:
        """一次业务调用只发布一次，耗时包含回退处理，不持有业务数据。"""
        end = perf_counter_ns()
        prepare = (self.entered or self.start) - self.start
        finish = end - self.start - prepare - self.elapsed
        reason = self.reason
        decision = ('hit' if reason == 'hit' else 'skipped' if reason in
                    ('disabled', 'operation_disabled', 'not_needed', 'component_disabled') else 'fallback')
        with _lock:
            row = _stats[self.name]
            row[{'hit': 'hits', 'skipped': 'skipped', 'fallback': 'fallbacks'}[decision]] += 1
            row['errors'] += int(reason == 'error')
            row['ns'] += self.elapsed
            row['prepare'] += prepare
            row['finish'] += finish
            reasons = row['reasons']
            reasons[reason] = reasons.get(reason, 0) + 1
            if self.provider:
                # 仅累计来源标识，不保存 URL、参数、响应正文或无限增长的标签。
                counts = row['providers']
                key = self.provider if self.provider in counts or len(counts) < 128 else 'other'
                counts[key] = counts.get(key, 0) + 1
        telemetry.record('rust', operation=self.name, provider=self.provider, size=self.size, decision=decision, reason=reason,
                         nativeMs=self.elapsed / 1e6, prepareMs=prepare / 1e6, finishMs=finish / 1e6,
                         adapterMs=(prepare + finish) / 1e6, fullMs=(end - self.start) / 1e6)


_current: ContextVar[_Call | None] = ContextVar('native_call', default=None)


def tracked(name: str) -> Callable:
    """以同步服务方法为边界，嵌套的组合回退各自独立计时。"""
    def decorate(fn: Callable) -> Callable:
        @wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            provider = kwargs.get('source') if name in _payload_ops + ('parse_danmaku_xml', 'decompress', 'decode_json') else None
            call = _Call(name, perf_counter_ns(), provider=provider)
            token = _current.set(call)
            try:
                return fn(*args, **kwargs)
            finally:
                _current.reset(token)
                if not call.entered and call.reason not in ('missing_extension', 'api_mismatch', 'missing_operation'):
                    if not _enabled:
                        call.reason = 'disabled'
                    elif is_disabled(call.name):
                        call.reason = 'operation_disabled'
                call.publish()
        return wrapper
    return decorate


def mark(reason: str) -> None:
    """标记适配层提前退出或返回值校验失败，不覆盖已记录的原生错误。"""
    call = _current.get()
    if call and call.reason in ('unsupported_input', 'hit'):
        call.reason = reason


def supports_title_ratio() -> bool:
    """区分旧版预评分接口与支持整批标题的扩展。"""
    return getattr(_extension, 'BATCH_TITLE_RATIO', False) is True


def resolve(name: str, size: int | None = None, *, implementation: Callable | None = None) -> Callable[..., Any] | None:
    """仅按开关与组件能力分流；实际计时包含原生绑定的数据转换。"""
    if name not in _stats:
        return None
    call = _current.get()
    standalone = call is None
    if call is None:
        call = _Call(name, perf_counter_ns())
    call.name, call.size = name, size
    func = getattr(_extension, name, None)
    if not _enabled:
        call.reason = 'disabled'
    elif is_disabled(name):
        call.reason = 'operation_disabled'
    elif getattr(_extension, 'API_VERSION', None) != 1 or not callable(func):
        call.reason = 'missing_extension' if _extension is None else (
            'api_mismatch' if getattr(_extension, 'API_VERSION', None) != 1 else 'missing_operation'
        )
    else:
        # 同一项内可复用已有的 Rust 库；组件版本、能力检查及分项开关仍统一生效。
        if implementation is not None:
            func = implementation
        def measured(*args: Any, **kwargs: Any) -> Any:
            call.entered = perf_counter_ns()
            try:
                # 旧扩展没有计数器时保持原始签名，绝不因进度改变计算路径。
                work = current_work()
                if work and implementation is None:
                    legacy = name in ('parse_danmaku_xml', 'generate_xml', 'normalize_batch', 'merge_order',
                                      'filter_regex', 'filter_literals')
                    extended = name in _payload_ops + ('decompress', 'decode_json')
                    if legacy or (extended and getattr(_extension, 'PAYLOAD_PROGRESS', False)):
                        factory = getattr(_extension, 'ProgressCounter', None)
                        if factory:
                            counter = factory()
                            if name == 'decode_json':
                                work.stage('扫描 JSON 输入', 0, 20)
                            unit = '字节' if name in ('parse_danmaku_xml', 'decompress', 'decode_json') else '条'
                            work.watch(counter, unit)
                            kwargs['counter'] = counter
                result = func(*args, **kwargs)
                call.reason = 'hit' if result is not None else 'unsupported'
                return result
            except (TypeError, ValueError, OverflowError, RuntimeError, OSError):
                call.reason = 'error'
                return None
            finally:
                call.elapsed = perf_counter_ns() - call.entered
                if standalone:
                    call.publish()
        return measured
    if standalone:
        call.publish()
    return None


def status() -> dict[str, Any]:
    """区分配置意图、二进制可用性和实际生效状态。"""
    supported = [key for key in _operations if getattr(_extension, 'API_VERSION', None) == 1
                 and callable(getattr(_extension, key, None))]
    with _lock:
        snapshot = {name: dict(row, reasons=row['reasons'].copy(), providers=row['providers'].copy())
                    for name, row in _stats.items()}
    for name, row in snapshot.items():
        row['calls'] = row['hits'] + row['fallbacks'] + row['skipped']
        native, prepare, finish = row.pop('ns'), row.pop('prepare'), row.pop('finish')
        row.update(totalMs=native / 1e6, prepareMs=prepare / 1e6, finishMs=finish / 1e6,
                   adapterMs=(prepare + finish) / 1e6, fullMs=(native + prepare + finish) / 1e6)
    disabled = _disabled
    return dict(configured=_enabled, available=bool(supported), enabled=_enabled and bool(set(supported) - disabled),
                architecture=platform.machine(), disabled=sorted(disabled), statistics=snapshot,
                api_version=getattr(_extension, 'API_VERSION', None),
                version=getattr(_extension, 'VERSION', None), capabilities=supported, import_error=_error)
