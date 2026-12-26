"""授权入口共用的只读诊断；只读取本地快照、固定资源探针与性能仓储。"""

import asyncio
import json
import math
import re
from collections import Counter, defaultdict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from threading import Lock
from time import monotonic
from typing import Any

import psutil
from pydantic import ValidationError

from src.core.timezone import get_app_timezone, get_now
from src.schemas.diagnostics import DIAGNOSTIC_MODELS
from src.services.docker_diagnostics import inspect_docker
from src.services.log_manager import get_log_dir
from src.services.rust_acceleration_service import get_rust_acceleration_service
from src.services.service_container import get_database_service, get_file_storage_service
from src.utils.diagnostics import telemetry


_MAX_BYTES = 16 * 1024
_TIMEOUT = 3


class _Budget:
    """各入口共用同一进程预算；无需按调用者、任务或输入保留高基数键。"""

    def __init__(self) -> None:
        self.lock = Lock()
        self.requests: deque[float] = deque(maxlen=60)
        self.inflight = 0

    def acquire(self) -> int:
        """拒绝时给出重试秒数，不排队等待。"""
        with self.lock:
            now = monotonic()
            while self.requests and now - self.requests[0] >= 60:
                self.requests.popleft()
            if len(self.requests) == self.requests.maxlen:
                return max(1, math.ceil(60 - (now - self.requests[0])))
            if self.inflight >= 4:
                return 1
            self.requests.append(now)
            self.inflight += 1
            return 0

    def release(self) -> None:
        """即使查询超时或被取消也归还并发名额。"""
        with self.lock:
            self.inflight -= 1


_budget = _Budget()
_Row = dict[str, Any]
_LABEL = re.compile(r'[\w.:-]{1,128}')
# 采集端和查询端分别限域，不透传日志、用户参数、URL、缓存键、模板正文或异常详情。
_LABELS = frozenset('''kind taskId traceId parentTaskId joinedTaskId submittedTaskId attemptId provider version sourceVersion
    pool quotaOutcome outcome earlyStopReason statusGroup operation decision reason lookupKind cacheLayer
    region triggerReason event scope template sendOutcome skipReason failureType taskType'''.split())
_NUMBERS = frozenset('''episodeId animeId episode attempt queueMs runMs durationMs quotaWaitMs scheduled batch failed
    completed unconsumed concurrencyLimit segmentLimit peakSegments peakHttp requestCount networkWallMs
    intervalWaitMs retryCount decodeMs parseMs rawCount invalidCount mergeMs xmlMs fileMs dbMs writtenCount
    addedCount size nativeMs adapterMs searchMs candidateCount filteredCount failedCount index count'''.split())
_STEP_NAMES = frozenset('''整体执行 下载弹幕 写入XML文件 获取分集列表 批量下载并写入弹幕 验证第一集弹幕
    元数据查询 全流程 弹幕源搜索 AI映射修正 统一搜索 结果排序与匹配 缓存检查 结果缓存 关键词解析 统一搜索流程
    关键词解析与预处理 查找收藏源 触发导入任务 媒体库检查 触发导入任务（库内源）'''.split())


def _problem(field: str | None, reason: str = 'not_collected', message: str = '当前范围没有采集到该指标') -> _Row:
    return dict(field=field, reason=reason, message=message)


def _minutes(value: str) -> int:
    return int(value[:-1]) * (60 if value.endswith('h') else 1)


def _stamp(value: str | datetime | None) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if not value.tzinfo:
        value = value.replace(tzinfo=get_app_timezone())
    return value.astimezone(timezone.utc)


def _label(value: Any) -> str | None:
    return value if isinstance(value, str) and _LABEL.fullmatch(value) else None


def _project(source: _Row) -> _Row:
    result = {}
    for key, value in source.items():
        if key == 'statusGroup' and isinstance(value, dict):
            result[key] = {k: v for k, v in value.items() if _label(k) and type(v) is int}
        elif (key in _LABELS or key == 'episodeId') and _label(value):
            result[key] = value
        elif key in _NUMBERS and type(value) in (float, int) and math.isfinite(value):
            result[key] = value
        elif key in ('hit', 'joined', 'matched', 'success', 'error', 'expired', 'writeFailed') and type(value) is bool:
            result[key] = value
        elif key in ('startedAt', 'endedAt', 'createdAt', 'finishedAt', 'observedAt') and (stamp := _stamp(value)):
            result[key] = stamp.isoformat()
    return result


def _fill(result: _Row, rows: list[_Row], fields: str) -> None:
    for field in fields.split():
        if any(row.get(field) is None for row in rows):
            result['missing'].append(_problem(field))
            for row in rows:
                row.setdefault(field, None)


def _page(result: _Row, args: _Row, rows: list[_Row], key: str | None = None,
          *, offset_applied: bool = False) -> None:
    # 先按条数分页，再按 UTF-8 预算移去完整记录，游标仅跨过实际发出的记录。
    start, limit = args['cursor'], args['limit']
    rows = rows if offset_applied else rows[start:]
    page = rows[:limit]
    if key:
        result['data'][key] = page
    else:
        result['data'] = page
    result['nextCursor'] = start + len(page) if len(rows) > len(page) else None
    truncated = False
    while len(json.dumps(result, ensure_ascii=False).encode()) > _MAX_BYTES and page:
        if not truncated:
            result['missing'].append(_problem(key, 'truncated', '结果超过字节预算，请使用 nextCursor 续查'))
            truncated = True
        page.pop()
        result['nextCursor'] = start + len(page)
    if truncated and not page:
        result.update(code=500, data=None, nextCursor=None, missing=[_problem(key, 'truncated', '单条记录超出预算')])


def _events(snapshot: _Row, args: _Row, kinds: set[str]) -> list[_Row]:
    now = datetime.now(timezone.utc)
    since = now - timedelta(minutes=_minutes(args.get('window', '24h')))
    rows = []
    for task in snapshot['tasks']:
        direct = not args.get('taskId') or task.get('taskId') == args['taskId']
        if not direct and 'fallback' not in kinds:
            continue
        if args.get('traceId') and task.get('traceId') != args['traceId']:
            continue
        for event in task.get('events', []):
            # 复用/提交记录可能只存在于触发请求上，只纳入明确指向该任务的关联边。
            if not direct and args['taskId'] not in (event.get('joinedTaskId'), event.get('submittedTaskId')):
                continue
            if event.get('kind') not in kinds or any(
                args.get(k) is not None and str(args[k]) != str(event.get(k, ''))
                for k in ('episodeId', 'animeId', 'episode', 'region', 'operation', 'provider')
            ):
                continue
            when = _stamp(event.get('endedAt') or event.get('observedAt') or event.get('startedAt') or
                          task.get('endedAt') or task.get('startedAt'))
            if not when or not since <= when <= now:
                continue
            identity = {k: task.get(k) for k in ('traceId', 'taskId', 'attemptId', 'parentTaskId')}
            rows.append(_project({**event, **identity, 'observedAt': when}))
    return rows


def _group(rows: list[_Row], key: str) -> dict[str | None, list[_Row]]:
    groups = defaultdict(list)
    for row in rows:
        groups[row.get(key)].append(row)
    return groups


def _total(rows: list[_Row], key: str) -> float | None:
    values = [row[key] for row in rows if row.get(key) is not None]
    return sum(values) if values else None


def _downloads(rows: list[_Row], health: bool) -> list[_Row]:
    results = []
    for provider, samples in _group(rows, 'provider').items():
        events = [row for row in samples if row['kind'] == 'download']
        if not events:
            continue
        outcomes = Counter(e.get('outcome') for e in events)
        resolved = sum(outcomes[k] for k in ('success', 'failed', 'cancelled'))
        item = dict(provider=provider, sampleCount=len(events), outcomeCount=resolved,
                    successRate=outcomes['success'] / resolved if resolved else None)
        if health:
            failures = [e.get('failureType') for e in events if e.get('failureType')]
            versions = list(dict.fromkeys(e['sourceVersion'] for e in events if e.get('sourceVersion')))
            item.update(timeouts=failures.count('timeout') if failures else None,
                        emptyResponses=sum(e.get('rawCount') == 0 for e in events) if any(
                            'rawCount' in e for e in events) else None,
                        parseFailures=failures.count('parse') if failures else None,
                        versionCount=len(versions) if versions else None, versions=versions[:10] or None)
        else:
            times = sorted(e['durationMs'] for e in events if 'durationMs' in e)
            # 小样本不报告 P95；并发阶段只报各自样本分布，不累加为总耗时。
            item.update(timingCount=len(times), p50Ms=median(times) if times else None,
                        p95Ms=times[math.ceil(0.95 * len(times)) - 1] if len(times) >= 20 else None,
                        rawCount=_total(events, 'rawCount'))
            item['stageSampleCounts'] = {}
            for key in ('quotaWaitMs', 'networkWallMs', 'intervalWaitMs', 'decodeMs', 'parseMs',
                        'mergeMs', 'xmlMs', 'fileMs', 'dbMs'):
                values = [e[key] for e in samples if key in e]
                item[key] = median(values) if values else None
                item['stageSampleCounts'][key] = len(values)
            for key in ('writtenCount', 'addedCount'):
                item[key] = _total(samples, key)
        results.append(item)
    return results


def _cache(rows: list[_Row]) -> list[_Row]:
    results = []
    for layer, events in _group(rows, 'cacheLayer').items():
        hits = [e['hit'] for e in events if 'hit' in e]
        results.append(dict(cacheLayer=layer, sampleCount=len(events), hits=sum(hits) if hits else None,
                            misses=hits.count(False) if hits else None,
                            expired=sum(e['expired'] for e in events if 'expired' in e) if any(
                                'expired' in e for e in events) else None,
                            writeFailures=sum(e['writeFailed'] for e in events if 'writeFailed' in e) if any(
                                'writeFailed' in e for e in events) else None))
    return results


def _rust(result: _Row, args: _Row, snapshot: _Row) -> None:
    if args.get('taskId'):
        # 单任务没有采样就没有证据，绝不能退回进程累计。
        groups = _group(_events(snapshot, args, {'rust'}), 'operation')
        stats = {}
        for name, events in groups.items():
            if not name:
                continue
            counts = Counter(e.get('decision') for e in events)
            reasons = Counter(e['reason'] for e in events if e.get('reason'))
            stats[name] = dict(hits=counts['hit'], fallbacks=counts['fallback'], skipped=counts['skipped'],
                               errors=sum(e.get('decision') == 'fallback' and e.get('reason') in ('exception', 'error')
                                          for e in events), reasons=dict(reasons), nativeMs=_total(events, 'nativeMs'),
                               adapterMs=_total(events, 'adapterMs'))
        if not stats:
            result['missing'].append(_problem('rustStatistics'))
    else:
        state = get_rust_acceleration_service().get_status()
        stats = state['statistics']
        if result['operation'] == 'rustStatus':
            data = {k: state.get(k) for k in ('configured', 'available', 'enabled', 'architecture', 'version',
                                              'disabled', 'capabilities')}
            data.update(apiVersion=state.get('api_version'), abiVersion=state.get('abi_version'),
                        thresholds={k: v.get('minSize') for k, v in stats.items()})
            _fill(result, [data], 'apiVersion abiVersion version')
            result['data'] = data
            return
        stats = {k: {field: v[field] for field in ('hits', 'fallbacks', 'errors', 'skipped', 'totalMs', 'minSize')}
                 for k, v in stats.items() if not args.get('operation') or args['operation'] == k}
    for name, item in stats.items():
        attempts = item['hits'] + item['fallbacks']
        calls = attempts + item['skipped']
        item.update(operation=name, calls=calls, usageRate=item['hits'] / calls if calls else None,
                    hitRate=item['hits'] / attempts if attempts else None)
    rows = list(stats.values())
    for key in ('usageRate', 'hitRate'):
        if any(row[key] is None for row in rows):
            result['missing'].append(_problem(key, 'insufficient_samples', '没有对应的调用样本'))
    _page(result, args, rows)


async def _resources(result: _Row, args: _Row) -> None:
    if args.get('instanceId') and args['instanceId'] != result['instanceId']:
        result.update(code=404, missing=[_problem('instanceId', 'not_found', '实例不可见')])
        return
    fs = get_file_storage_service()
    # 只读固定 cgroup 探针；max 表示当前层未设置上限，不等于宿主总内存。
    for usage, limit in [('memory.current', 'memory.max'), ('memory/memory.usage_in_bytes', 'memory/memory.limit_in_bytes')]:
        current = await fs.read_text(Path('/sys/fs/cgroup') / usage)
        if current is not None:
            maximum = await fs.read_text(Path('/sys/fs/cgroup') / limit)
            break
    else:
        maximum = None
    process = psutil.Process()
    host = psutil.virtual_memory()
    data = dict(cpuPercent=await asyncio.to_thread(psutil.cpu_percent, 0.1), hostUsedBytes=host.used,
                hostTotalBytes=host.total, processRssBytes=process.memory_info().rss,
                processStartedAt=datetime.fromtimestamp(process.create_time(), timezone.utc).isoformat(),
                cgroupUsageBytes=int(current) if current and current.strip().isdigit() else None,
                cgroupLimitBytes=int(maximum) if maximum and maximum.strip().isdigit() else None)
    _fill(result, [data], 'cgroupUsageBytes cgroupLimitBytes')
    result['data'] = data


# 只匹配主日志的记录头；堆栈中的多行异常属于同一条记录，正文不出服务层。
_HEADER = re.compile(r'^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] \[[^\]\n]+\] \[([A-Z]+)\] - ', re.M)
_ERROR_TYPES = (
    ('memory', ('memoryerror', 'out of memory', '内存不足')),
    ('storage', ('no space left', 'enospc', '磁盘空间不足')),
    ('database', ('sqlalchemy', '数据库', 'operationalerror', 'asyncpg', 'asyncmy', 'alembic')),
    ('docker', ('docker', '容器')),
    ('dependency', ('modulenotfounderror', 'importerror')),
    ('timeout', ('timeout', '超时', 'timed out')),
    ('scraper', ('scraper', '弹幕源', '刮削')),
    ('network', ('connecterror', 'connectionerror', '连接失败')),
)


def _error_summary(result: _Row, window: str) -> None:
    size = 512 * 1024
    try:
        storage = get_file_storage_service()
        with storage.resource_open_binary(get_log_dir() / 'app.log') as stream:
            start = max(0, stream.seek(0, 2) - size)
            stream.seek(start)
            raw = stream.read(size)
    except OSError:
        result['missing'].append(_problem('items', 'unavailable', '当前主日志不可读'))
        return
    if start:
        result['missing'].append(_problem('items', 'truncated', '仅统计当前主日志末尾 512 KiB 内的完整记录头'))
        raw = raw.partition(b'\n')[2]
    text = raw.decode('utf-8', errors='replace')
    headers = list(_HEADER.finditer(text))
    # logging.Formatter 使用进程本地时间，而非应用配置时区。
    now = datetime.now()
    cutoff = now - timedelta(minutes=_minutes(window))
    counts = Counter()
    for i, match in enumerate(headers):
        if match[2] not in ('ERROR', 'CRITICAL'):
            continue
        try:
            stamp = datetime.fromisoformat(match[1])
        except ValueError:
            continue
        if cutoff <= stamp <= now:
            end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
            record = text[match.start():end].lower()
            counts[next((name for name, words in _ERROR_TYPES if any(w in record for w in words)), 'other')] += 1
    if not headers:
        result['missing'].append(_problem('items', 'not_collected', '未找到可识别的主日志记录'))
    result['data'] = {'items': [{'category': k, 'count': v} for k, v in counts.most_common()],
                      'source': 'currentLogTail', 'truncated': bool(start)}


async def _database_check(result: _Row) -> None:
    # 连接成功不代表表结构可读；元数据无权限时不能把未知项当作缺表。
    data = dict(status='unavailable', connected=False, missingTables=None, missingColumns=None)
    result['data'] = data
    try:
        db = get_database_service()
        async with asyncio.timeout(2), db.transaction():
            data['connected'] = await db.health_query.probe_connection()
            if not data['connected']:
                raise ConnectionError
            data.update(await db.health_query.inspect_core_schema())
        data['status'] = 'degraded' if data['missingTables'] or data['missingColumns'] else 'healthy'
    except Exception as exc:
        connected = data['connected']
        data['status'] = 'degraded' if connected else 'unavailable'
        result['missing'].append(_problem('schema' if connected else 'connection',
            'timeout' if isinstance(exc, TimeoutError) else 'unavailable',
            '未完成核心表结构核对' if connected else '当前连接未通过最小查询，无法检查表结构'))


async def _history(result: _Row, args: _Row) -> None:
    db = get_database_service()
    until = get_now()
    since = until - timedelta(minutes=_minutes(args['window']))
    instance = result['instanceId']
    async with db.transaction():
        if result['operation'] == 'databaseHealth':
            data = {}
            for key, name in [('usagePercent', 'db_pool_usage_rate'), ('poolSize', 'db_pool_size'),
                              ('checkedOut', 'db_pool_checked_out'), ('waitMs', 'db_pool_wait_ms'),
                              ('timeouts', 'db_pool_timeouts')]:
                values = await db.performance.get_metric_aggregation('database', name, since, until, instance)
                data[key] = values if values['count'] else None
            _fill(result, [data], 'usagePercent poolSize checkedOut waitMs timeouts')
            result['data'] = data
            return
        interval = _minutes(args['interval'])
        history = await db.performance.diagnostic_memory(instance, since, until, interval)
    buckets = {}
    for row in history:
        first = row['first']
        key = first.replace(minute=first.minute // interval * interval, second=0, microsecond=0)
        bucket = buckets.setdefault(key, dict(startedAt=_stamp(key).isoformat()))
        if row['name'] == 'active_tasks':
            bucket['maxActiveTasks'] = row['high']
        else:
            bucket.update(sampleCount=row['count'], minRssBytes=row['low'], peakRssBytes=row['high'],
                          lastSampleAt=_stamp(row['last']).isoformat())
    rows = [b for b in buckets.values() if 'sampleCount' in b]
    if not rows:
        result['missing'].append(_problem('processRssBytes'))
        result['data'] = []
        return
    peak = max(row['peakRssBytes'] for row in rows)
    peak_index = next(i for i, row in enumerate(rows) if row['peakRssBytes'] == peak)
    idle = [r['minRssBytes'] for r in rows[peak_index + 1:] if r.get('maxActiveTasks') == 0]
    data = dict(peakRssBytes=peak, idleDropBytes=peak - min(idle) if idle else None,
                sampleCount=sum(r['sampleCount'] for r in rows), coveredBuckets=len(rows), interval=args['interval'])
    _fill(result, [data], 'idleDropBytes')
    result['data'] = data
    _page(result, args, rows, 'items')


def _task_row(row: _Row) -> _Row:
    data = _project(row)
    if row.get('status') in ('排队中', '运行中', '已完成', '失败', '已暂停', '已取消', '超时'):
        data['status'] = row['status']
    return data


async def _task(result: _Row, args: _Row, snapshot: _Row) -> None:
    task_id, cursor, limit = args['taskId'], args['cursor'], args['limit']
    attempts = [t for t in snapshot['tasks'] if t.get('taskId') == task_id]
    events = _events(snapshot, args, {'search', 'download', 'batch', 'quota', 'storage', 'playback', 'fallback'})
    # 事件先于历史计时，子任务与步骤共享分页偏移，不在 Python 中全量拉取历史。
    offset = max(cursor - len(events), 0)
    history = None
    try:
        db = get_database_service()
        async with db.transaction():
            since = get_now() - timedelta(minutes=_minutes(args['window']))
            history = await db.performance.diagnostic_task(task_id, since, offset, limit + 1)
    except Exception:
        if not attempts:
            raise
        result['missing'].append(_problem('history', 'unavailable', '仅可读取当前实例样本'))
    history = history or dict(task=None, steps=[], children=[])
    if not (attempts or history['task'] or history['steps'] or history['children']):
        result.update(code=404, missing=[_problem('taskId', 'not_found', '任务不可见')])
        return
    data = _task_row(history['task'] or {'taskId': task_id})
    if attempts:
        data.update(_project(attempts[0]))
    data['retryCount'] = data['attempt'] - 1 if data.get('attempt') else None
    _fill(result, [data], 'queueMs runMs retryCount')
    steps = events[cursor:cursor + limit + 1]
    for row in history['steps']:
        steps.append(dict(kind='profile', stepName=row['stepName'] if row['stepName'] in _STEP_NAMES else '其他阶段',
                          success=row['success'], durationMs=float(row['durationMs']),
                          totalDurationMs=float(row['totalDurationMs']) if row['totalDurationMs'] is not None else None))
    children = [_task_row(row) for row in history['children']]
    # 每个游标位置最多包含一个步骤与一个子任务，统一在字节预算内截断。
    if not steps and cursor == 0:
        result['missing'].append(_problem('steps'))
    pairs = [{'step': step} for step in steps]
    start = max(0, len(events) - cursor)
    for i, child in enumerate(children, start):
        if i > limit:
            break
        if i >= len(pairs):
            pairs.append({})
        pairs[i]['child'] = child
    result['data'] = data
    data.update(steps=[], children=[])
    _page(result, args, pairs, 'pairs', offset_applied=True)
    for pair in data.pop('pairs'):
        if 'step' in pair:
            data['steps'].append(pair['step'])
        if 'child' in pair:
            data['children'].append(pair['child'])


def _samples(result: _Row, args: _Row, snapshot: _Row) -> None:
    action = result['operation']
    if action in ('downloadPerformance', 'sourceHealth'):
        health = action == 'sourceHealth'
        rows = _downloads(_events(snapshot, args, {'download', 'storage', 'playback'}), health)
        if health and any((r['versionCount'] or 0) > 10 for r in rows):
            result['missing'].append(_problem('versions', 'truncated', '每个来源只展示最近十个版本'))
        _fill(result, rows, 'timeouts emptyResponses parseFailures versions' if health else
              'p50Ms rawCount quotaWaitMs networkWallMs intervalWaitMs decodeMs parseMs mergeMs xmlMs '
              'fileMs dbMs writtenCount addedCount')
        if not health and any(r['p95Ms'] is None for r in rows):
            result['missing'].append(_problem('p95Ms', 'insufficient_samples', '单源有效耗时样本不足 20 条'))
    elif action == 'cacheStatistics':
        rows = _cache(_events(snapshot, args, {'cache'}))
        _fill(result, rows, 'hits misses expired writeFailures')
    elif action == 'downloadSegments':
        rows = _events(snapshot, args, {'download', 'segmentFailure', 'batch'})
        for row in rows:
            if row['kind'] != 'segmentFailure':
                row['segmentLimit'] = row.get('concurrencyLimit')
        downloads = [r for r in rows if r['kind'] == 'download']
        _fill(result, downloads, 'segmentLimit peakSegments peakHttp retryCount unconsumed intervalWaitMs parseMs '
              'scheduled completed failedCount networkWallMs requestCount statusGroup')
        if rows:
            result['data'] = downloads[0].copy() if len(downloads) == 1 else {'taskId': args['taskId']}
            _page(result, args, rows, 'items')
            return
    elif action == 'searchPerformance':
        rows = _events(snapshot, args, {'cache', 'search'})
        _fill(result, [r for r in rows if r['kind'] == 'search'], 'candidateCount filteredCount searchMs')
    elif action == 'predownloadStatus':
        rows = [r for r in _events(snapshot, args, {'fallback'}) if r.get('lookupKind') == 'predownload']
    elif action == 'fallbackTrace':
        rows = _events(snapshot, args, {'fallback', 'cache', 'playback'})
    else:
        rows = _events(snapshot, args, {'notification'})
        _fill(result, rows, 'event scope matched template sendOutcome')
    if not rows and (args.get('taskId') or args.get('traceId')):
        result['missing'].append(_problem(action))
    _page(result, args, rows)


class DiagnosticService:
    """各入口独立鉴权后使用的只读查询服务。"""

    async def query(self, action: str, arguments: dict) -> dict:
        """同时限制参数、查询时间与结果预算；不回显输入或内部异常。"""
        model = DIAGNOSTIC_MODELS.get(action) if isinstance(action, str) else None
        if model is None:
            return dict(code=422, data=None, missing=[_problem('action', 'unsupported_operation', '不支持该诊断动作')])
        try:
            args = model.model_validate(arguments).model_dump()
        except ValidationError as exc:
            problems = []
            for issue in exc.errors(include_input=False, include_context=False, include_url=False)[:16]:
                field = next(iter(issue['loc']), None)
                problems.append(_problem(field if field in model.model_fields else None, 'invalid_argument', '参数无效'))
            return dict(code=422, operation=action, data=None, missing=problems)
        budget = _budget
        if retry := budget.acquire():
            return dict(code=429, operation=action, data=None, retryAfter=retry,
                        missing=[_problem(None, 'rate_limited', '诊断请求过于频繁，请稍后重试')])
        try:
            return await asyncio.wait_for(self._execute(action, args), timeout=_TIMEOUT)
        except asyncio.TimeoutError:
            return dict(code=504, operation=action, data=None, missing=[_problem(None, 'timeout', '诊断查询超时')])
        except Exception:
            return dict(code=500, operation=action, data=None, missing=[_problem(None, 'internal_error', '诊断查询失败')])
        finally:
            budget.release()

    async def _execute(self, action: str, args: _Row) -> _Row:
        scope = 'task' if args.get('taskId') else 'trace' if args.get('traceId') else 'instance'
        result = dict(code=200, missing=[], operation=action, data=None, schemaVersion=1, scope=scope,
                      instanceId=telemetry.INSTANCE_ID, observedAt=datetime.now(timezone.utc).isoformat())
        if 'window' in args:
            result['window'] = args['window']
        if action == 'dockerCheck':
            result['data'] = await inspect_docker()
        elif action == 'databaseCheck':
            await _database_check(result)
        elif action == 'errorSummary':
            await asyncio.to_thread(_error_summary, result, args['window'])
        elif action == 'resources':
            await _resources(result, args)
        elif action in ('memoryTrend', 'databaseHealth'):
            result['processStartedAt'] = datetime.fromtimestamp(psutil.Process().create_time(), timezone.utc).isoformat()
            await _history(result, args)
        elif action in ('rustStatus', 'rustStatistics') and not args.get('taskId'):
            _rust(result, args, {})
        else:
            snapshot = await asyncio.to_thread(telemetry.snapshot)
            # 缓存按条数淘汰，低流量实例仍需应用明细的时间边界。
            cutoff = datetime.now(timezone.utc) - timedelta(minutes=_minutes(args.get('window', '24h')))
            snapshot['tasks'] = [t for t in snapshot['tasks'] if (end := _stamp(t.get('endedAt'))) and end >= cutoff]
            result.update(sampleRate=snapshot['sampleRate'], dropped=snapshot['dropped'],
                          collectionEnabled=snapshot['enabled'], startedAt=snapshot['startedAt'])
            if not snapshot['enabled']:
                result['missing'].append(_problem('collection', 'not_collected', '采集已关闭，仅展示保留的历史样本'))
            if any(t.get('truncated') and (not args.get('taskId') or t.get('taskId') == args['taskId'])
                   and (not args.get('traceId') or t.get('traceId') == args['traceId']) for t in snapshot['tasks']):
                result['missing'].append(_problem('events', 'truncated', '采集时事件数达到上限'))
            if action == 'taskPerformance':
                await _task(result, args, snapshot)
            elif action == 'rustStatistics':
                _rust(result, args, snapshot)
            else:
                await asyncio.to_thread(_samples, result, args, snapshot)
        if len(json.dumps(result, ensure_ascii=False, allow_nan=False).encode()) > _MAX_BYTES:
            return dict(code=500, operation=action, data=None, missing=[_problem(None, 'truncated', '诊断结果超过预算')])
        return result
