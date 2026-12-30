"""进程内只保留有界数值摘要；采集不创建后台协程，不依赖服务或数据库。"""
import asyncio
import math
import random
import re
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, suppress
from contextvars import ContextVar
from copy import deepcopy
from datetime import datetime, timezone
from threading import Lock
from time import monotonic
from typing import Any
from uuid import uuid4


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


INSTANCE_ID = uuid4().hex
_STARTED = _utc()
_MAX_TASKS = 200
_MAX_EVENTS = 128
_MAX_FAILURES = 20
_enabled = True
_sample_rate = 0.05
_dropped = 0
_history: list[dict] = []
_lock = Lock()
_current: ContextVar[dict | None] = ContextVar('diagnostic_task', default=None)
_download: ContextVar[dict | None] = ContextVar('diagnostic_download', default=None)
_batch: ContextVar[dict | None] = ContextVar('diagnostic_batch', default=None)
_LABEL = re.compile(r'[a-zA-Z0-9_.:-]{1,80}')
_TAGS = frozenset('operation decision reason lookupKind cacheLayer provider triggerReason event scope template '
                  'sendOutcome skipReason failureType region joinedTaskId submittedTaskId episodeId outcome pool quotaOutcome'.split())
_NUMBERS = frozenset('size nativeMs adapterMs prepareMs finishMs fullMs hit joined mergeMs xmlMs fileMs dbMs writtenCount addedCount '
                     'searchMs candidateCount filteredCount animeId episode episodeId durationMs rawCount '
                     'invalidCount parseMs decodeMs writeFailed matched success error expired quotaWaitMs'.split())


def configure(*, enabled: bool = True, sample_rate: float = 0.05) -> None:
    """独立开关和成功采样率；关闭采集不清除历史。"""
    global _enabled, _sample_rate
    _enabled = enabled
    _sample_rate = max(0., min(1., sample_rate))


def snapshot() -> dict:
    """返回按完成时间倒序的副本；复制期间不占用写锁。"""
    with _lock:
        history = _history[::-1]
    return dict(instanceId=INSTANCE_ID, startedAt=_STARTED, enabled=_enabled,
                sampleRate=_sample_rate, dropped=_dropped, tasks=deepcopy(history))


def current_ids() -> dict[str, str]:
    """供跨队列传递最小标识，不传递采集容器。"""
    task = _current.get() or {}
    return {key: task[key] for key in ('traceId', 'taskId', 'parentTaskId', 'attemptId') if task.get(key)}


def _important(task: dict) -> bool:
    return (task['outcome'] != 'success' or task['runMs'] >= 30000
            or task.get('segmentFailures', 0) > 0 or task.get('hasFailures', False))


def _retain(task: dict) -> None:
    global _dropped
    priority = _important(task)
    if not priority and random.random() >= _sample_rate:
        return
    if not _lock.acquire(blocking=False):
        _dropped += 1
        return
    try:
        if len(_history) >= _MAX_TASKS:
            _dropped += 1
            index = next((i for i, old in enumerate(_history) if not _important(old)), None)
            if index is None and not priority:
                return
            _history.pop(index or 0)
        _history.append(task)
    finally:
        _lock.release()


@contextmanager
def task_scope(task_id: str | None, *, trace_id: str | None = None, parent_task_id: str | None = None,
               attempt: int = 1, queued_at: float | None = None) -> Iterator[dict]:
    """一轮执行对应一次独立采样，子协程不继承父任务的下载计数器。"""
    global _dropped
    if not _enabled:
        yield {}
        return
    start = monotonic()
    task = dict(traceId=trace_id or current_ids().get('traceId') or uuid4().hex,
                scope='task' if task_id else 'request', taskId=task_id, parentTaskId=parent_task_id,
                attemptId=uuid4().hex, attempt=attempt, startedAt=_utc(), outcome='success', events=[],
                queueMs=None if queued_at is None else (start - queued_at) * 1000)
    token = _current.set(task)
    download_token = _download.set(None)
    batch_token = _batch.set(None)
    try:
        yield task
    except BaseException as exc:
        task['outcome'] = 'cancelled' if isinstance(exc, asyncio.CancelledError) else 'failed'
        raise
    finally:
        _batch.reset(batch_token)
        _download.reset(download_token)
        _current.reset(token)
        try:
            task.update(endedAt=_utc(), runMs=(monotonic() - start) * 1000)
            if _enabled and (task_id or task['events']):
                _retain(task)
        except Exception:
            # 摘要不可用也不能覆盖业务异常、取消或成功返回。
            _dropped += 1


def request_scope() -> AbstractContextManager[dict]:
    """请求只关联服务器生成的标识，不读取头部或 URL。"""
    return task_scope(None, trace_id=uuid4().hex)


def _append(event: dict) -> None:
    global _dropped
    task = _current.get()
    if not _enabled or not task or 'endedAt' in task:
        return
    if event.get('outcome') == 'failed' or event.get('sendOutcome') == 'failed' or event.get('writeFailed'):
        task['hasFailures'] = True
    if len(task['events']) >= _MAX_EVENTS:
        _dropped += 1
        task['truncated'] = True
        return
    task['events'].append(event)


def record(kind: str, **fields: Any) -> None:
    """只接受固定指标及短枚举，不保留正文、参数、异常消息或搜索词。"""
    if not _enabled or not _current.get():
        return
    with suppress(Exception):
        if kind not in ('rust', 'cache', 'fallback', 'storage', 'playback', 'notification', 'search', 'quota'):
            return
        event = {'kind': kind}
        for name, value in fields.items():
            if name in _NUMBERS and type(value) in (bool, int, float) and math.isfinite(value):
                event[name] = value
            elif name in _TAGS and type(value) is str and _LABEL.fullmatch(value):
                event[name] = value
        _append(event)


@contextmanager
def measure(kind: str, field: str, **fields: Any) -> Iterator[None]:
    """记录阶段单调耗时，失败时仍透传原异常。"""
    start = monotonic()
    try:
        yield
    finally:
        fields[field] = (monotonic() - start) * 1000
        record(kind, **fields)


@contextmanager
def batch_scope(index: int) -> Iterator[None]:
    """跨分集共享独立的在途计数，不能把各集峰值相加。"""
    if not _enabled or not _current.get():
        yield
        return
    batch = {'kind': 'batch', 'batch': index}
    token = _batch.set(batch)
    try:
        yield
    finally:
        _batch.reset(token)
        if 'requestCount' in batch or 'scheduled' in batch:
            _append(batch)


@contextmanager
def download_scope(provider: str, episode_id: str, pool: str) -> Iterator[dict]:
    """一次整集占额和下载共享一份摘要，不缓存源站链接。"""
    if not _enabled or not _current.get():
        yield {}
        return
    start = monotonic()
    data = dict(kind='download', startedAt=_utc(), outcome='success')
    for key, value in (('provider', provider), ('episodeId', episode_id), ('pool', pool)):
        if isinstance(value, str) and _LABEL.fullmatch(value):
            data[key] = value
    if batch := _batch.get():
        data['batch'] = batch['batch']
    token = _download.set(data)
    try:
        yield data
    except BaseException as exc:
        data['outcome'] = 'cancelled' if isinstance(exc, asyncio.CancelledError) else 'failed'
        raise
    finally:
        _download.reset(token)
        if data.get('unconsumed'):
            data.setdefault('earlyStopReason', 'consumer_stopped' if data['outcome'] == 'success' else data['outcome'])
        data.update(endedAt=_utc(), durationMs=(monotonic() - start) * 1000)
        _append(data)


def download_early_stop() -> None:
    """源内连续失败可能发生在批末，不能只依赖未消费数量推断。"""
    if data := _download.get():
        data['earlyStopReason'] = 'consecutive_failures'


def download_metric(field: str, value: float) -> None:
    """累加本集的数值指标；无测量不填零。"""
    data = _download.get()
    if (data and field in ('parseMs', 'decodeMs', 'intervalWaitMs', 'quotaWaitMs', 'invalidCount', 'retryCount')
            and type(value) in (float, int) and 0 <= value < 1e15):
        data[field] = data.get(field, 0) + value


@contextmanager
def download_timer(field: str) -> Iterator[None]:
    """记录源内显式计时段，绝不从总时间减网络时间推测解析时间。"""
    start = monotonic()
    try:
        yield
    finally:
        download_metric(field, (monotonic() - start) * 1000)


def schedule_segments(count: int, limit: int) -> None:
    """记录预取量；消费者提前退出时无需等待异步生成器终结。"""
    for data in (_download.get(), _batch.get()):
        if data:
            data['concurrencyLimit'] = limit
            data['scheduled'] = data.get('scheduled', 0) + count
            data.setdefault('completed', 0)
            data.setdefault('unconsumed', 0)


def consume_segment() -> None:
    """只把已交给消费者的分段从未消费计数中扣除。"""
    for data in (_download.get(), _batch.get()):
        if data and data.get('unconsumed'):
            data['unconsumed'] -= 1


@contextmanager
def in_flight(*, http: bool = False) -> Iterator[dict]:
    """工作单元和实际 HTTP 分别计峰值；网络墙钟取在途时间区间的并集。"""
    data_sets = [d for d in (_download.get(), _batch.get()) if d]
    result: dict = {}
    if not data_sets:
        yield result
        return
    active, peak = ('_http', 'peakHttp') if http else ('_segments', 'peakSegments')
    for data in data_sets:
        data[active] = data.get(active, 0) + 1
        data[peak] = max(data[active], data.get(peak, 0))
        if http:
            data['requestCount'] = data.get('requestCount', 0) + 1
            data.setdefault('_networkStart', monotonic())
    try:
        yield result
    except BaseException as exc:
        result['error'] = 'cancelled' if isinstance(exc, asyncio.CancelledError) else 'failed'
        raise
    finally:
        for data in data_sets:
            data[active] -= 1
            if not data[active]:
                del data[active]
                if http:
                    elapsed = monotonic() - data.pop('_networkStart')
                    data['networkWallMs'] = data.get('networkWallMs', 0.) + elapsed * 1000
            if http:
                groups = data.setdefault('statusGroup', {})
                status = result.get('error') or result.get('status', 'unknown')
                groups[status] = groups.get(status, 0) + 1
            elif result.get('error') != 'cancelled':
                data['completed'] += 1
                data['unconsumed'] += 1
                if result.get('error'):
                    data['failedCount'] = data.get('failedCount', 0) + 1
        if not http and result.get('error') and (task := _current.get()):
            task['segmentFailures'] = task.get('segmentFailures', 0) + 1
            if task['segmentFailures'] <= _MAX_FAILURES:
                _append({'kind': 'segmentFailure', 'outcome': result['error'],
                         'episodeId': data_sets[0].get('episodeId'), 'batch': data_sets[0].get('batch')})
