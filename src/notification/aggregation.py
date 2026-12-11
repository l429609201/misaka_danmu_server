"""通知洪峰检测与汇总；收集过程不做 I/O，投递时仍须检查原订阅。"""
import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import NamedTuple

from src.notification.events import TaskOperation, TaskStatus
from src.notification.messages.base import AggregationPolicy, MessageSeverity, NotificationMessage
from src.notification.messages.unified import UnifiedTaskMessage
from src.notification.subscription_matcher import SubscriptionMatcher


class Group(NamedTuple):
    """订阅与来源参与键比较，摘要不能混入其他订阅的数据。"""
    key: str
    template: str
    scope: str
    operation: str | None
    source: str | None
    webhook_source: str | None
    provider: str | None
    batch_id: str | None


@dataclass
class AggregationBucket:
    """在同一订阅和来源内收集明细。"""
    created_at: float
    messages: list[NotificationMessage] = field(default_factory=list)
    seen_ids: set[str] = field(default_factory=set)


class SummaryMessage(NotificationMessage):
    """汇总自带展示内容；不依赖一个并不存在的数据库模板。"""

    def to_text(self) -> tuple[str, str]:
        """返回逐行可读的任务摘要。"""
        return self.payload['title'], self.payload['message']

    def to_markdown(self) -> tuple[str, str]:
        """转义业务值，避免标题中的特殊字符破坏富文本。"""
        title, body = self.to_text()
        return self._escape_markdown(title), self._escape_markdown(body)


class NotificationAggregator:
    """同一组的前 threshold 条成功通知立即发送，后续按数量或时间汇总。"""

    _OPERATIONS = {TaskOperation.IMPORT, TaskOperation.REFRESH, TaskOperation.INCREMENTAL_REFRESH}
    _LEGACY_TYPES = {'import_success', 'webhook_import_success', 'auto_import_success',
                     'refresh_success', 'incremental_refresh_success'}

    def __init__(self, time_window: float = 30.0, max_count: int = 10,
                 surge_enabled: bool = True, surge_window: float = 30.0,
                 surge_threshold: int = 5) -> None:
        self._time_window = time_window
        self._max_count = max_count
        self._buckets: dict[Group, AggregationBucket] = {}
        self._recent: dict[Group, deque[float]] = {}
        self._seen: dict[tuple[Group, str], float] = {}
        self.configure_surge(surge_enabled, surge_window, surge_threshold)

    def configure_surge(self, enabled: bool, window: float, threshold: int) -> None:
        """更新洪峰设置，不丢弃正在等待刷新的明细。"""
        self._surge_enabled = enabled
        self._surge_window = window if math.isfinite(window) and window > 0 else 30.0
        self._surge_threshold = threshold if threshold > 0 else 5

    def collect(self, message: NotificationMessage) -> list[NotificationMessage]:
        """判断立即投递、去重或入桶；失败不受窗口或显式聚合策略影响。"""
        p = message.payload
        ctx = getattr(message, 'event_ctx', None)
        status = ctx.status if ctx else p.get('status')
        if (status in (TaskStatus.FAILED, TaskStatus.PARTIAL) or message.severity == MessageSeverity.ERROR
                or message.message_type.endswith('_failed')):
            return [message]

        # 通用任务类历史上固定声明 TIME_WINDOW，但真正的成功通知应遵守洪峰开关。
        explicit = not isinstance(message, UnifiedTaskMessage) and message.aggregation_policy != AggregationPolicy.NONE
        eligible = (status == TaskStatus.SUCCESS and ctx.operation in self._OPERATIONS
                    if ctx else message.message_type in self._LEGACY_TYPES)
        if not explicit and not (eligible and self._surge_enabled):
            return [message]

        scope = SubscriptionMatcher._get_scope_key(ctx) if ctx else message.subscription_key
        if not scope:
            return [message]
        details = ctx.context if ctx else p.get('context') or p
        subject = ctx.subject if ctx else p.get('subject') or p
        group = Group(message.aggregation_key or message.message_type, message.message_type, scope,
                      ctx.operation if ctx else p.get('operation'), ctx.source if ctx else p.get('source'),
                      details.get('webhook_source'), subject.get('provider') or subject.get('source'),
                      ctx.batch_id if ctx else p.get('batch_id'))
        identity = (details.get('event_id') or p.get('event_id') or (ctx.task_id if ctx else p.get('task_id'))
                    or details.get('unique_key'))
        now = time.monotonic()
        cutoff = now - self._surge_window
        if identity:
            identity = str(identity)
            last = self._seen.get((group, identity))
            if last is not None and last > cutoff:
                return []
            self._seen[group, identity] = now

        if not explicit:
            arrivals = self._recent.setdefault(group, deque())
            while arrivals and arrivals[0] <= cutoff:
                arrivals.popleft()
            surging = len(arrivals) >= self._surge_threshold
            arrivals.append(now)
            if surging:
                arrivals.popleft()
            else:
                return [message]

        bucket = self._buckets.get(group)
        if bucket is None:
            bucket = self._buckets[group] = AggregationBucket(created_at=now)
        if identity:
            if identity in bucket.seen_ids:
                return []
            bucket.seen_ids.add(identity)
        bucket.messages.append(message)
        return self._flush_bucket(group) if len(bucket.messages) >= self._max_count else []

    def flush(self, key: str) -> list[NotificationMessage]:
        """刷新指定业务键的所有桶，各来源分别生成摘要。"""
        return [msg for group in list(self._buckets) if group.key == key for msg in self._flush_bucket(group)]

    def flush_all(self) -> list[NotificationMessage]:
        """刷新全部剩余消息。"""
        return [msg for group in list(self._buckets) for msg in self._flush_bucket(group)]

    def flush_expired(self) -> list[NotificationMessage]:
        """仅刷新已到时间窗口的桶。"""
        now = time.monotonic()
        return [msg for group, bucket in list(self._buckets.items()) if now - bucket.created_at >= self._time_window
                for msg in self._flush_bucket(group)]

    def cleanup_expired(self) -> None:
        """回收过期任务 ID、批次及来源，不让长期运行的服务无限积累状态。"""
        cutoff = time.monotonic() - self._surge_window
        self._recent = {group: times for group, times in self._recent.items() if times and times[-1] > cutoff}
        self._seen = {key: ts for key, ts in self._seen.items() if ts > cutoff}

    def _flush_bucket(self, group: Group) -> list[NotificationMessage]:
        messages = self._buckets[group].messages
        if len(messages) == 1:
            del self._buckets[group]
            return messages
        first = messages[0]
        lines = []
        for msg in messages:
            payload = msg.payload
            subject = payload.get('subject') or payload
            details = payload.get('context') or payload
            name = subject.get('anime_title') or details.get('task_title') or details.get('message') or payload.get('task_id') or '未命名任务'
            parts = [str(name)]
            for label, key in (('季', 'season'), ('集', 'episode'), ('来源', 'provider')):
                value = subject.get(key)
                if value not in (None, ''):
                    parts.append(f'{label}：{value}')
            lines.append(' · '.join(' '.join(part.split())[:120] for part in parts))
        title = first.to_text()[0] if isinstance(first, UnifiedTaskMessage) else '任务通知'
        summary = SummaryMessage(message_type='aggregated_summary', subscription_key=group.scope,
                                 category=first.category, severity=first.severity, image_enabled=False,
                                 payload={'title': f'{title}汇总（{len(messages)} 条）', 'message': '\n'.join(lines),
                                          'count': len(messages)})
        del self._buckets[group]
        return [summary]
