"""通知事件、模板、订阅、图片与发送编辑的完整业务流程。"""

import asyncio
import logging
import math
from contextlib import suppress
from typing import Any, Dict, List, Optional

from src.notification.base import BaseNotificationChannel, ChannelCapability, IMAGE_MODE_TEXT, RenderedMessage
from src.notification.messages.base import NotificationMessage
from src.notification.aggregation import NotificationAggregator
from src.notification.events import EventContext, NotificationEvent, TaskOperation, TaskSource, TaskStatus
from src.notification.template_resolver import TemplateResolver
from src.notification.subscription_matcher import SubscriptionMatcher
from src.notification.messages.unified import UnifiedTaskMessage, UnifiedSystemMessage
from src.schemas.notification_template import (
    DEFAULT_PROGRESS_BODY, DEFAULT_PROGRESS_TITLE, TemplateID, empty_template_variables,
)
from src.utils.progress_bar import build_progress_bar
from src.utils.diagnostics import telemetry
from src.services.config_service import get_config_service
from src.services.template_renderer import get_template_renderer
from src.workflows.image_resources import load_image_bytes
from src.workflows.task_notification import is_fallback_download, is_skipped_import

logger = logging.getLogger(__name__)


def _record_delivery(ctx: Optional[EventContext], outcome: str, reason: Optional[str] = None,
                     *, matched: Optional[bool] = None) -> None:
    """仅记录受控事件、范围和模板；第三方消息缺少上下文时也不能影响投递。"""
    with suppress(Exception):
        if not isinstance(ctx, EventContext):
            telemetry.record('notification', sendOutcome=outcome, skipReason=reason, matched=matched)
            return
        event = ctx.operation or ctx.system_type or ctx.event_type
        telemetry.record('notification', event=event.value, scope=SubscriptionMatcher._get_scope_key(ctx),
                         template=TemplateResolver.resolve(ctx), sendOutcome=outcome, skipReason=reason, matched=matched)


class NotificationWorkflow:
    """通过基础服务端口编排通知，不让 Service 反向调用流程。"""

    def __init__(self, manager, state, database_service) -> None:
        self.manager = manager
        self.state = state
        self._db = database_service
        self._aggregator = NotificationAggregator(time_window=30.0, max_count=10)
        self._flush_task = None

    async def start(self) -> None:
        """加载汇总策略并启动流程自有的刷新协程。"""
        await self.reload_surge_config()
        if self._flush_task is None:
            self._flush_task = asyncio.create_task(self._start_flush_loop())

    async def stop(self) -> None:
        """停止刷新并发送剩余汇总，再由组合根关闭渠道。"""
        if self._flush_task is not None:
            self._flush_task.cancel()
            try:
                await self._flush_task
            except asyncio.CancelledError:
                pass
            self._flush_task = None
        await self.flush_aggregations()

    async def reload_surge_config(self) -> None:
        """读取汇总业务策略，非法配置保留默认值。"""
        try:
            # 配置统一通过 ConfigService，避免旁路配置缓存。
            config = get_config_service()
            enabled = await config.get("notificationSurgeAggregationEnabled", "true")
            window = await config.get("notificationSurgeWindowSeconds", "30")
            threshold = await config.get("notificationSurgeThreshold", "5")
            try:
                parsed_window = float(window)
                window_value = parsed_window if math.isfinite(parsed_window) and parsed_window > 0 else 30.0
            except (ValueError, TypeError):
                window_value = 30.0
            try:
                threshold_value = max(1, int(threshold))
            except (ValueError, TypeError):
                threshold_value = 5
            self._aggregator.configure_surge(str(enabled).lower() == "true", window_value, threshold_value)
            self._aggregator._time_window = window_value
        except Exception as exc:
            logger.warning("读取通知汇总配置失败，使用默认值: %s", exc)

    @property
    def channels(self) -> Dict[int, BaseNotificationChannel]:
        """获取当前渠道快照，重载渠道后无需重建流程。"""
        # 投递跨越 await；固定本轮收件人，避免渠道热重载中断其他收件人的发送。
        return dict(self.manager.get_all_channels())

    # 旧事件名 → (操作类型, 触发来源) 的映射。
    # why：messages/registry.py 已随通用事件系统移除，旧的 self._registry 调用会抛
    #      AttributeError 导致所有任务完成通知静默失败。此处把旧事件名翻译成
    #      EventContext，统一转发到 notify_event_v2，避免维护两套发送链路。
    _LEGACY_EVENT_MAP: Dict[str, tuple] = {
        # 弹幕导入类
        "import": (TaskOperation.IMPORT, TaskSource.MANUAL),
        "auto_import": (TaskOperation.IMPORT, TaskSource.AUTO),
        "webhook_import": (TaskOperation.IMPORT, TaskSource.WEBHOOK),
        # 刷新类
        "refresh": (TaskOperation.REFRESH, TaskSource.MANUAL),
        "incremental_refresh": (TaskOperation.INCREMENTAL_REFRESH, TaskSource.AUTO),
        # 后备处理类
        "fallback_search": (TaskOperation.FALLBACK_SEARCH, TaskSource.API),
        "download_fallback": (TaskOperation.IMPORT, TaskSource.API),
        "predownload": (TaskOperation.IMPORT, TaskSource.API),
        "match_fallback": (TaskOperation.FALLBACK_MATCH, TaskSource.API),
        # 定时维护使用专属模板，不能冒充弹幕刷新。
        "scheduled_task": (TaskOperation.SCHEDULED_TASK, TaskSource.SCHEDULER),
    }

    # 无 _success/_failed 后缀的特殊事件名 → (操作, 来源, 状态)
    _LEGACY_EVENT_EXACT: Dict[str, tuple] = {
        "media_scan_complete": (TaskOperation.MEDIA_SCAN, TaskSource.MANUAL, TaskStatus.SUCCESS),
        "media_scan_failed": (TaskOperation.MEDIA_SCAN, TaskSource.MANUAL, TaskStatus.FAILED),
        # Webhook 触发发生在排队/提交之前，不映射成导入完成事件。
        "scheduled_task_complete": (TaskOperation.SCHEDULED_TASK, TaskSource.SCHEDULER, TaskStatus.SUCCESS),
        "scheduled_task_failed": (TaskOperation.SCHEDULED_TASK, TaskSource.SCHEDULER, TaskStatus.FAILED),
    }

    def _build_legacy_event_ctx(self, event_type: str, payload: dict) -> Optional[EventContext]:
        """把旧事件名 + payload 翻译成 EventContext。无法识别时返回 None。"""
        exact = self._LEGACY_EVENT_EXACT.get(event_type)
        if exact:
            operation, source, status = exact
        else:
            # 拆出 xxx_success / xxx_failed 形式
            if event_type.endswith("_success"):
                base, status = event_type[: -len("_success")], TaskStatus.SUCCESS
            elif event_type.endswith("_no_change"):
                base, status = event_type[: -len("_no_change")], TaskStatus.NO_CHANGE
            elif event_type.endswith("_failed"):
                base, status = event_type[: -len("_failed")], TaskStatus.FAILED
            else:
                return None
            mapped = self._LEGACY_EVENT_MAP.get(base)
            if not mapped:
                return None
            operation, source = mapped

        # 直接投递的历史事件也可能沿用匹配名；仅下载子任务使用入库范围。
        if is_fallback_download(payload.get("task_type"), payload.get("unique_key") or "") and operation in (
            TaskOperation.IMPORT, TaskOperation.FALLBACK_MATCH, TaskOperation.FALLBACK_SEARCH,
        ) and source in (TaskSource.MANUAL, TaskSource.API):
            operation, source = TaskOperation.IMPORT, TaskSource.API

        if payload.get("webhook_source") or (payload.get("task_parameters") or {}).get("webhookSource"):
            # 下游事件名可能沿用导入/后备类别，结构化来源始终决定独立订阅和模板。
            source = TaskSource.WEBHOOK

        # subject 承载展示主体，context 承载结果详情（与 UnifiedTaskMessage 约定一致）
        subject = {
            "anime_title": payload.get("anime_title", "") or payload.get("task_title", ""),
            "season": payload.get("season"),
            "episode": payload.get("episode"),
            "episode_range": payload.get("episode_range"),
            "episode_count": payload.get("episode_count"),
            "provider": payload.get("provider", "") or payload.get("source", ""),
            "source": payload.get("source", "") or payload.get("provider", ""),
            "media_type": payload.get("media_type", ""),
            "year": payload.get("year"),
            "tmdb_id": payload.get("tmdb_id", ""),
            "media_id": payload.get("media_id", ""),
            "image_url": payload.get("image_url", ""),
        }
        context = {
            "message": payload.get("message", ""),
            "task_title": payload.get("task_title", ""),
            "delayed": payload.get("delayed", False),
            "delay_hours": payload.get("delay_hours", 0),
            "finished_at": payload.get("finished_at", ""),
            "search_term": payload.get("search_term", ""),
            "search_type": payload.get("search_type", ""),
            "webhook_source": payload.get("webhook_source", "") or (payload.get("task_parameters") or {}).get("webhookSource", ""),
            "unique_key": payload.get("unique_key", ""),
            # 保留原始事件名，便于渠道端做细粒度区分与排查
            "legacy_event_type": event_type,
        }
        # 统计仅传递真实结构化结果；缺失时由共享变量合同留空，不解析描述伪造计数。
        details = payload.get("context") or payload.get("result") or {}
        if not isinstance(details, dict):
            details = {}
        if operation == TaskOperation.IMPORT and status == TaskStatus.SUCCESS and is_skipped_import(details):
            return None
        for key in ("comment_count", "added_count", "success_count", "failed_count", "locked_skipped_count", "duration", "error"):
            context[key] = payload.get(key, details.get(key, ""))
        if status == TaskStatus.FAILED and not context.get("error"):
            context["error"] = context.get("message", "")
        return EventContext(
            event_type=NotificationEvent.TASK_EVENT,
            operation=operation,
            source=source,
            status=status,
            subject=subject,
            context=context,
            task_id=payload.get("task_id"),
        )

    async def notify_event(self, event_type: str, payload: dict):
        """业务层最常用入口 — 旧事件名兼容层，内部转发到 notify_event_v2

        Args:
            event_type: 旧事件类型标识（如 refresh_success / import_failed）
            payload: 业务数据字典
        """
        event_ctx = self._build_legacy_event_ctx(event_type, payload)
        if event_ctx is None:
            # 未注册的事件没有明确模板和订阅，不能旁路发送任意正文。
            _record_delivery(None, 'skipped', 'unmapped')
            logger.warning("事件 [%s] 未注册模板与订阅，跳过推送", event_type)
            return

        await self.notify_event_v2(event_ctx)

    async def notify_event_v2(self, event_ctx: EventContext) -> None:
        """解析事件到消息后统一收集；立即发送和延迟摘要都在投递时检查订阅。"""
        # 第一步：解析模板 ID
        template_id = TemplateResolver.resolve(event_ctx)
        if not template_id:
            _record_delivery(event_ctx, 'skipped', 'no_template')
            logger.warning(f"无法解析事件到模板: {event_ctx.to_dict()}")
            return

        # 第二步：创建消息对象
        if event_ctx.event_type == NotificationEvent.TASK_EVENT:
            message = UnifiedTaskMessage(
                payload=event_ctx.to_dict(),
                event_ctx=event_ctx,
            )
        elif event_ctx.event_type == NotificationEvent.SYSTEM_EVENT:
            message = UnifiedSystemMessage(
                payload=event_ctx.to_dict(),
                event_ctx=event_ctx,
            )
        else:
            logger.warning(f"未知事件类型: {event_ctx.event_type}")
            return

        # 设置消息类型为模板 ID
        message.message_type = template_id

        await self.notify_message(message)

    async def prepare_rendered(self, message: NotificationMessage, channel: BaseNotificationChannel) -> RenderedMessage:
        """读取模板后按渠道能力加载原图，图片失败保留文本和现有渠道降级。"""
        await self._prepare_template(message)
        rendered = self.manager.render_for_channel(message, channel)
        # 纯文字不下载；自行处理原图的渠道负责一次读取及后续降级，避免串行重复请求。
        if (message.image_enabled and rendered.image and not rendered.image_bytes
                and channel.image_mode != IMAGE_MODE_TEXT and getattr(channel, 'preload_image', True)
                and channel.get_capabilities().supports(ChannelCapability.IMAGES)):
            try:
                rendered.image_bytes = await load_image_bytes(rendered.image)
            except Exception as exc:
                # 海报加载失败不能吞掉已渲染的正文，由渠道继续尝试外链或文本。
                logger.warning("通知海报加载失败，保留正文: %s", exc)
        return rendered

    async def notify_message(self, message: NotificationMessage):
        """直接发送消息对象 — 经过聚合后分发"""
        ready_messages = self._aggregator.collect(message)
        if not ready_messages:
            _record_delivery(getattr(message, 'event_ctx', None), 'pending', 'aggregation')
        for msg in ready_messages:
            await self.dispatch(msg)

    async def reply_message(self, reply: NotificationMessage,
                            target_channel_id: Optional[int] = None):
        """交互回复入口 — 发送到指定渠道"""
        if target_channel_id:
            channel = self.channels.get(target_channel_id)
            if channel:
                rendered = await self.prepare_rendered(reply, channel)
                await channel.send_rendered(rendered)
        else:
            await self.dispatch(reply)

    async def dispatch(self, message: NotificationMessage):
        """遍历已启用渠道并发送消息

        检查每个渠道的事件订阅配置，只发送给订阅了的渠道。
        """
        # 聚合海报（如后备搜索九宫格）：仅生成一次，复用给所有图片渠道，避免重复下载绘制。
        # _collage_cache: None=尚未尝试; False=已尝试但无图; bytes=已生成
        _collage_cache: Any = None
        _collage_tried = False

        channels = self.channels
        ctx = getattr(message, 'event_ctx', None)
        if not channels:
            _record_delivery(ctx, 'skipped', 'no_channels')
        for ch_id, channel in channels.items():
            # 匹配前异常或未尝试不能冒充未订阅；投递失败也不改变匹配结果。
            matched = None
            try:
                matched = self._check_subscription(channel, message)
                if not matched:
                    _record_delivery(ctx, 'skipped', 'unsubscribed', matched=False)
                    continue
                rendered = await self.prepare_rendered(message, channel)
                # 仅对支持图片的渠道尝试附加聚合海报（异步，不阻塞业务主流程——
                # 通知本身已在任务完成后异步发出）。失败静默降级为纯文字。
                if (message.image_enabled and type(message).build_image_bytes is not NotificationMessage.build_image_bytes
                        and channel.get_capabilities().supports(ChannelCapability.IMAGES)):
                    if not _collage_tried:
                        _collage_tried = True
                        _collage_cache = await self._build_collage_for(message)
                    if _collage_cache:
                        rendered.image_bytes = _collage_cache
                # 部分渠道没有回执，正常返回 None 不代表用户已收到。
                receipt = await channel.send_rendered(rendered)
                _record_delivery(ctx, 'sent' if receipt is True else 'failed' if receipt is False else 'unknown', matched=True)
            except asyncio.CancelledError:
                _record_delivery(ctx, 'cancelled', matched=matched)
                raise
            except Exception as e:
                _record_delivery(ctx, 'failed', matched=matched)
                logger.error(f"渠道 {ch_id} 发送消息 [{message.message_type}] 失败: {e}")

    async def _build_collage_for(self, message: NotificationMessage) -> Optional[bytes]:
        """为消息生成聚合海报（PNG bytes）。受配置开关与代理控制，全程容错返回 None。

        why：海报聚合是可选增强，任何环节失败都不应影响通知发出，故吞掉所有异常。
        """
        try:
            # 读取开关与代理配置（一次 dispatch 仅调用一次）
            enabled = True
            proxy = None
            ssl_verify = True
            try:
                config = get_config_service()
                enabled = str(await config.get("fallbackSearchPosterCollage", "true")).lower() == "true"
                proxy_enabled = str(await config.get("proxyEnabled", "false")).lower() == "true"
                proxy_url = await config.get("proxyUrl", "")
                ssl_verify = str(await config.get("proxySslVerify", "true")).lower() == "true"
                proxy = proxy_url if (proxy_enabled and proxy_url) else None
            except Exception:
                pass
            if not enabled:
                return None
            return await message.build_image_bytes(proxy=proxy, ssl_verify=ssl_verify)
        except Exception as e:
            logger.debug(f"生成聚合海报失败（忽略，降级纯文字）: {e}")
            return None

    async def _prepare_template(self, message: NotificationMessage) -> None:
        """在编排层短事务读取并渲染数据库模板，失败时保留基类兜底。"""
        template_id = message.message_type
        if not template_id:
            return
        message.payload.pop("_rendered_template", None)
        event_payload = message.payload or {}
        variables = empty_template_variables()
        variables.update(event_payload.get("subject") or {})
        variables.update(event_payload.get("context") or {})
        # 系统启动事件通常没有 message 字段，复用消息正文为默认模板提供内容。
        if isinstance(message, UnifiedSystemMessage) and not variables.get("message"):
            variables["message"] = message.to_markdown()[1]
        variables.update({key: value for key, value in event_payload.items()
                         if key not in ("subject", "context", "source", "operation", "status", "event_type")})
        status = event_payload.get("status") or ""
        variables["status_icon"] = {"success": "✅", "failed": "❌", "no_change": "ℹ️"}.get(status, "📋")
        variables["status_name"] = {"success": "成功", "failed": "失败", "no_change": "无变化"}.get(status, "")
        variables["episode_range"] = variables.get("episode_range") or variables.get("episode") or ""
        source_names = {"manual": "手动", "auto": "自动追更", "webhook": "Webhook", "api": "API", "scheduler": "定时任务"}
        variables["trigger_name"] = source_names.get(str(event_payload.get("source") or ""), "")
        operation_names = {"import": "导入", "refresh": "刷新", "incremental_refresh": "自动追更", "fallback_search": "后备处理", "fallback_predownload": "后备处理", "fallback_match": "后备处理", "media_scan": "媒体库扫描", "scheduled_task": "定时任务"}
        variables["action_name"] = operation_names.get(str(event_payload.get("operation") or ""), "任务")
        try:
            async with self._db.transaction():
                template = await self._db.notification_template.get_by_id(template_id)
            if not template:
                return
            if template.get("imageEnabled") is False:
                message.image_enabled = False
            ok, title, body, error = get_template_renderer().render(
                template.get("title", ""), template.get("body", ""), variables
            )
            if ok:
                message.payload["_rendered_template"] = {"title": title, "body": body}
            else:
                logger.warning("通知模板渲染失败 [%s]: %s", template_id, error)
        except Exception as exc:
            logger.debug("读取通知模板失败 [%s]: %s", template_id, exc)

    async def render_event_for_channel(self, event_type: str, payload: dict,
                                 channel: BaseNotificationChannel) -> Optional[RenderedMessage]:
        """根据旧事件名 + payload 为指定渠道生成 RenderedMessage。

        供 notification_service 的进度 edit / 完成消息 edit 路径复用统一消息类，
        避免维护重复的格式化模板。无法映射到通用事件模板时返回 None。
        """
        event_ctx = self._build_legacy_event_ctx(event_type, payload)
        if event_ctx is None:
            return None
        template_id = TemplateResolver.resolve(event_ctx)
        if not template_id:
            return None
        message = UnifiedTaskMessage(payload=event_ctx.to_dict(), event_ctx=event_ctx)
        message.message_type = template_id
        return await self.prepare_rendered(message, channel)

    @staticmethod
    def _check_subscription(channel: BaseNotificationChannel,
                            message: NotificationMessage) -> bool:
        """检查渠道是否订阅了此消息类型"""
        scopes = SubscriptionMatcher.channel_scopes(channel.config)
        event_ctx = getattr(message, "event_ctx", None)
        if event_ctx is not None:
            return SubscriptionMatcher.should_send(event_ctx, scopes)
        sub_key = message.subscription_key
        if not sub_key:
            return message.category.value == "interaction"
        return scopes.get(sub_key) is True

    async def flush_aggregations(self):
        """手动刷新所有聚合消息"""
        messages = self._aggregator.flush_all()
        for msg in messages:
            await self.dispatch(msg)

    async def _start_flush_loop(self):
        """定时刷新聚合桶的后台任务"""
        while True:
            try:
                await asyncio.sleep(10)
                messages = self._aggregator.flush_expired()
                for msg in messages:
                    await self.dispatch(msg)
                self._aggregator.cleanup_expired()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"聚合刷新异常: {e}")

    # 有进度消息记录时，完成通知会 edit 已有消息（适用于所有任务类型）
    _COMPLETE_EVENT_TYPES = {
        "download_fallback_success", "download_fallback_failed",
        "fallback_search_success", "fallback_search_failed",
        "predownload_success", "predownload_failed",
        "match_fallback_success", "match_fallback_failed",
        "import_success", "import_failed",
        "auto_import_success", "auto_import_failed",
        "webhook_import_success", "webhook_import_failed",
        "refresh_success", "refresh_failed",
        "incremental_refresh_success", "incremental_refresh_failed", "incremental_refresh_no_change",
        "scheduled_task_complete", "scheduled_task_failed",
        "media_scan_complete", "media_scan_failed",
    }

    async def emit_event(self, event_type: str, data: Dict[str, Any]):
        """向所有订阅了该事件的渠道发送通知

        C 方案重构后：优先走 NotificationManager.notify_event 新路径，
        进度消息编辑（task_progress_tg_msg）逻辑保留在此处处理。
        """
        if not self.manager:
            return

        is_any_complete = event_type in self._COMPLETE_EVENT_TYPES
        task_id: str = data.get("task_id", "")

        # 完成事件有进度消息缓存时，需要特殊处理 edit_message
        if is_any_complete and task_id and self.state.get_progress_messages(task_id):
            try:
                await self._emit_event_with_progress_edit(event_type, data, task_id)
            finally:
                # 终态不会再次上报进度，失败、取消或已移除的渠道也要释放关联。
                self.state.cleanup_task_progress(task_id)
        else:
            # 常规场景走新路径
            await self.notify_event(event_type, data)

    async def _emit_event_with_progress_edit(self, event_type: str, data: dict, task_id: str):
        """带进度消息编辑的事件发送 — 处理 TG edit_message 场景

        对有缓存进度消息的渠道：edit 已有消息
        对其他渠道：通过新路径正常发送
        """
        channels = self.channels
        cached = self.state.get_progress_messages(task_id)
        event_ctx = self._build_legacy_event_ctx(event_type, data)
        # 先完成已有进度的编辑，避免其他渠道的图片下载阻塞进度收尾。
        for ch_id in sorted(channels, key=lambda key: key not in cached):
            channel_instance = channels[ch_id]
            matched = None
            try:
                # 缓存进度不能绕过订阅；取消勾选后完成消息也不能继续推送。
                if event_ctx is None:
                    _record_delivery(None, 'skipped', 'unmapped')
                    continue
                scopes = SubscriptionMatcher.channel_scopes(channel_instance.config)
                matched = SubscriptionMatcher.should_send(event_ctx, scopes)
                if not matched:
                    _record_delivery(event_ctx, 'skipped', 'unsubscribed', matched=False)
                    continue

                # 统一使用新消息类渲染（registry + render_for_channel），不再用旧 _format_event_message
                rendered = await self.render_event_for_channel(
                    event_type, data, channel_instance
                )
                if rendered is None:
                    # 未注册的事件类型，跳过（由常规路径兜底）
                    _record_delivery(event_ctx, 'skipped', 'no_template', matched=True)
                    continue
                # why：特殊进度编辑路径也必须复用 send_rendered，不能绕过图片外链处理。
                if ch_id in cached and channel_instance.get_capabilities().supports_editing:
                    rendered.edit_message_id = cached[ch_id]
                    rendered.metadata["_msg_id_out"] = []
                receipt = await channel_instance.send_rendered(rendered)
                _record_delivery(event_ctx, 'sent' if receipt is True else 'failed' if receipt is False else 'unknown', matched=True)
            except asyncio.CancelledError:
                _record_delivery(event_ctx, 'cancelled', matched=matched)
                raise
            except Exception as e:
                _record_delivery(event_ctx, 'failed', matched=matched)
                logger.error(f"渠道 {ch_id} 发送事件 {event_type} 失败: {e}")

    async def emit_task_progress(self, task_id: str, task_title: str, progress: int,
                                  description: str, event_type: Optional[str] = None):
        """通过进度模板发送文本，必须同时订阅进度和对应业务范围。"""
        if not self.manager:
            return
        # 派发父任务只编辑交互回执，不额外创建进度消息或广播入库成功。
        dispatch = event_type == "auto_import_dispatch"
        cached = self.state.get_progress_messages(task_id) if dispatch else {}
        if dispatch and not cached:
            return
        channels = {
            ch_id: channel for ch_id, channel in self.channels.items()
            if channel.get_capabilities().supports_editing and (not dispatch or ch_id in cached)
        }
        if not channels:
            return
        # 每次回调只读取一次模板；事务在渲染及网络发送之前结束。
        variables = empty_template_variables()
        percent = max(0, min(100, int(progress)))
        variables.update({
            "task_id": task_id, "task_title": task_title, "progress": percent,
            "progress_bar": build_progress_bar(percent), "description": description,
            "status_icon": "⏳", "status_name": "进行中", "action_name": "任务",
        })
        template = None
        try:
            async with self._db.transaction():
                template = await self._db.notification_template.get_by_id(TemplateID.TASK_PROGRESS)
        except Exception as exc:
            logger.debug("读取进度模板失败，使用默认模板: %s", exc)
        renderer = get_template_renderer()
        ok, title, text, error = renderer.render(
            template.get("title", "") if template else DEFAULT_PROGRESS_TITLE,
            template.get("body", "") if template else DEFAULT_PROGRESS_BODY,
            variables,
        )
        if not ok:
            logger.warning("进度模板渲染失败，使用默认模板: %s", error)
            ok, title, text, error = renderer.render(DEFAULT_PROGRESS_TITLE, DEFAULT_PROGRESS_BODY, variables)
        if not ok:
            return
        if dispatch and percent == 100:
            # 自定义进度模板可能隐藏描述或固定显示“进行中”，终态直接显示派发结果。
            title, text = f"派发结束：{task_title}", description
        for ch_id, channel_instance in channels.items():
            try:
                # 未勾选进度或业务范围时不发送，尤其不能泄漏 Webhook 子任务。
                scopes = SubscriptionMatcher.channel_scopes(channel_instance.config)
                scope_event = "auto_import_success" if dispatch else event_type
                event_ctx = self._build_legacy_event_ctx(scope_event, {}) if scope_event else None
                if scopes.get("task_progress") is not True or event_ctx is None:
                    continue
                if not SubscriptionMatcher.should_send(event_ctx, scopes):
                    continue
                # 进度只有文本，不读取海报或生成图片。
                edit_mid = self.state.get_progress_messages(task_id).get(ch_id)
                msg_id_out: List[int] = []
                logger.debug(f"[进度通知] task_id={task_id[:8]} ch={ch_id} edit_mid={edit_mid} progress={progress}%")
                await channel_instance.send_message(
                    title=title, text=text,
                    edit_message_id=edit_mid, _msg_id_out=msg_id_out, _progress_only=percent < 100
                )
                # 记录新发出的 message_id（首次 send 或 edit 失败降级后均更新缓存）
                if msg_id_out:
                    logger.debug(f"[进度通知] task_id={task_id[:8]} 新消息 msg_id={msg_id_out[0]} (edit_mid was {edit_mid})")
                    self.state.set_progress_message(task_id, ch_id, msg_id_out[0])
            except Exception as e:
                logger.debug(f"渠道 {ch_id} 发送任务进度通知失败: {e}")
