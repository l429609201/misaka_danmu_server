"""
QQ 官方 Bot 通知渠道实现（WebSocket Gateway）
使用 qq-botpy SDK，通过 WebSocket 接收消息和事件，支持双向交互。
参考：MoviePilot 项目架构 + QQ 官方文档
官方文档：https://bot.q.qq.com/wiki/
"""

import asyncio
import base64
import json
import logging
import re
import time
from collections import OrderedDict
from enum import Enum
from io import BytesIO
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlsplit

import aiohttp
from PIL import Image

try:
    import botpy
except ImportError:
    botpy = None
try:
    from botpy.types.message import MarkdownPayload
except ImportError:
    MarkdownPayload = None

from src.notification.base import (
    BaseNotificationChannel, CandidateAction, CommandResult,
    ChannelCapability, ChannelCapabilities, IMAGE_MODE_FIELD,
    IMAGE_MODE_TEXT, IMAGE_MODE_PUBLIC_URL, IMAGE_MODE_SEPARATE,
)
from src.notification.messages.base import NotificationMessage, RenderedMessage
from src.notification.qq_images import prepare_image, test_image
from src.notification.qq_media import QQMedia, QQMediaError
from src.workflows.image_resources import load_image_bytes

logger = logging.getLogger(__name__)
bot_raw_logger = logging.getLogger("bot_raw")


def _get_botpy():
    """获取 QQ Bot SDK，缺少可选依赖时提供安装提示。"""
    if botpy is None:
        raise ImportError("请安装 qq-botpy: pip install qq-botpy")
    return botpy


def _get_markdown_payload():
    """获取 MarkdownPayload，可选依赖缺失时降级为纯文本。"""
    if MarkdownPayload is None:
        logger.warning("无法导入 MarkdownPayload，将使用纯文本格式")
    return MarkdownPayload


class _Delivery(Enum):
    TEXT = "文字消息"
    MATERIAL = "平台素材图文"
    PUBLIC = "外链图文"
    SEPARATE = "独立图片与正文"
    IMAGE = "独立图片"
    PARTIAL = "图片未确认，仅正文成功"


class QQBotChannel(BaseNotificationChannel):
    """QQ 官方 Bot 通知渠道 — 基于 WebSocket Gateway 的双向交互"""

    channel_type = "qq"
    display_name = "QQ"
    display_name_en = "QQ"
    display_name_tw = "QQ"

    # SDK 的鉴权、REST 与 WebSocket 均自行创建会话，没有实例级代理入口。
    hide_proxy = True
    preload_image = False  # 四种投递模式共用一次限时取图，失败不再重复拉取。
    _PROXY_UNSUPPORTED = "当前 QQ Bot SDK 不支持渠道代理；历史代理设置不会生效，QQ 请求仍然直连。"

    # QQ Bot 渠道能力配置
    _CAPABILITIES = ChannelCapabilities(
        capabilities={
            ChannelCapability.INLINE_BUTTONS,  # 支持内联按钮（Keyboard）
            ChannelCapability.MENU_COMMANDS,   # 支持菜单命令
            ChannelCapability.RICH_TEXT,       # 支持 Markdown
            ChannelCapability.IMAGES,          # 支持图片
            ChannelCapability.LINKS,           # 支持链接
            ChannelCapability.CALLBACK_QUERIES, # 支持按钮回调
        },
    )

    def __init__(self, channel_id: int, name: str, config: dict, notification_service):
        super().__init__(channel_id, name, config, notification_service)

        # 旧渠道即使开启过顶层开关也仍能运行；明确提示实际传输行为。
        if self.proxy_url:
            logger.warning(self._PROXY_UNSUPPORTED)

        self.app_id = config.get("app_id", "")
        self.app_secret = config.get("app_secret", "")

        # 用户 OpenID（单聊）和群组 OpenID（群聊）
        self.user_openid = config.get("user_openid", "")
        self.group_openid = config.get("group_openid", "")

        # 管理员白名单（可选）
        self.admin_whitelist = config.get("admin_whitelist", "")

        # Bot 客户端实例；WebSocket 在主事件循环中以任务形式运行
        # （原先在子线程调用 botpy.run() 会因复用已运行的主循环而抛 "This event loop is already running"，收消息从未生效）
        self._bot_client = None
        self._media: Optional[QQMedia] = None
        self._bot_task: Optional[asyncio.Task] = None
        self._should_stop = False

        # 已处理的事件 ID（botpy RESUME 后可能重放事件，按 ID 去重，容量有限防止无限增长）
        self._seen_event_ids: "OrderedDict[str, None]" = OrderedDict()
        # 只认本实例收到的按钮消息回执，避免群管理员误撤其他人的消息。
        self._menus: OrderedDict[tuple[bool, str, str], float] = OrderedDict()
        self._busy_menus: set[tuple[bool, str, str]] = set()
        # 被动回复的 msg_seq 计数：同一 msg_id + msg_seq 重复发送会被平台拒绝
        self._reply_seq: "OrderedDict[str, int]" = OrderedDict()
        # 仅保存短期收件地址候选，与推送配置、命令授权和原始日志完全独立。
        self._recent_targets: OrderedDict[tuple[str, str], float] = OrderedDict()

    def _remember_target(self, kind: str, openid: Optional[str]) -> None:
        if not isinstance(openid, str) or not openid.strip():
            return
        key = (kind, openid.strip())
        self._recent_targets[key] = time.monotonic()
        self._recent_targets.move_to_end(key)
        if len(self._recent_targets) > 32:
            self._recent_targets.popitem(last=False)

    async def recent_qq_targets(self) -> list[tuple[str, str]]:
        """返回此实例最近十分钟的候选地址，最近互动排在前面。"""
        cutoff = time.monotonic() - 600
        while self._recent_targets and next(iter(self._recent_targets.values())) < cutoff:
            self._recent_targets.popitem(last=False)
        return [(f"{kind}_openid", target) for kind, target in reversed(self._recent_targets)]

    config_actions = {
        "recent_targets": CandidateAction(
            handler=recent_qq_targets, fields=("user_openid", "group_openid"),
            label="获取 OpenID", label_en="Get OpenID", label_tw="取得 OpenID",
            description="先私聊机器人或在群内 @机器人，再获取最近 10 分钟的候选（最多 32 个）。无需开启「记录交互」。",
            description_en="Message the bot or @mention it in a group first. Shows up to 32 targets from the last 10 minutes. Interaction logging is not required.",
            description_tw="先私訊機器人或在群組內 @機器人，再取得最近 10 分鐘的候選（最多 32 個）。無需開啟「記錄互動」。",
        ),
    }

    def _is_log_raw(self) -> bool:
        """检查是否启用原始日志"""
        return str(self.config.get("log_raw", "false")).lower() == "true"

    def _log_raw(self, direction: str, data):
        """记录原始交互日志"""
        if self._is_log_raw():
            bot_raw_logger.info(
                f"[QQ Bot #{self.channel_id}] {direction}\n"
                f"{json.dumps(data, ensure_ascii=False, indent=2) if isinstance(data, (dict, list)) else data}\n"
                f"{'─' * 60}"
            )

    _MAX_TRACKED_IDS = 1000

    def _is_duplicate_event(self, event_id: Optional[str]) -> bool:
        """判断事件是否已处理过（首次出现时登记并返回 False）"""
        if not event_id:
            return False
        if event_id in self._seen_event_ids:
            return True
        self._seen_event_ids[event_id] = None
        while len(self._seen_event_ids) > self._MAX_TRACKED_IDS:
            self._seen_event_ids.popitem(last=False)
        return False

    def _next_reply_seq(self, reply_id: str) -> int:
        """为同一条被动回复目标分配递增的 msg_seq（从 1 开始）"""
        seq = self._reply_seq.pop(reply_id, 0) + 1
        self._reply_seq[reply_id] = seq
        while len(self._reply_seq) > self._MAX_TRACKED_IDS:
            self._reply_seq.popitem(last=False)
        return seq

    def _is_allowed(self, user_openid: Optional[str]) -> bool:
        """管理员白名单校验（未配置白名单时全部放行）"""
        if not self.admin_whitelist:
            return True
        allowed_users = [u.strip() for u in self.admin_whitelist.split(",") if u.strip()]
        if user_openid in allowed_users:
            return True
        logger.warning(f"用户 {user_openid} 不在管理员白名单中，忽略消息")
        return False

    async def _start_bot_client(self):
        """启动 Bot WebSocket 客户端（用于接收消息和事件）"""
        if not self.app_id or not self.app_secret:
            logger.warning("QQ Bot 配置不完整，无法启动消息接收")
            return

        try:
            botpy = _get_botpy()

            # 创建 Bot 客户端
            class MessageBot(botpy.Client):
                def __init__(self, parent_channel: 'QQBotChannel'):
                    # 配置 intents - 指定需要监听的事件类型
                    intents = botpy.Intents(
                        public_messages=True,      # 监听公域消息（群聊）
                        direct_message=True,       # 监听私信
                        interaction=True,          # 监听交互事件（按钮回调）
                    )
                    super().__init__(intents=intents)
                    self.parent_channel = parent_channel

                async def on_ready(self):
                    """Bot 连接成功回调"""
                    logger.info(f"QQ Bot WebSocket 已连接: {self.robot.name}")

                async def on_c2c_message_create(self, message):
                    """处理单聊（C2C）消息"""
                    await self.parent_channel._handle_c2c_message(message)

                async def on_group_at_message_create(self, message):
                    """处理群聊 @机器人 消息"""
                    await self.parent_channel._handle_group_message(message)

                async def on_interaction_create(self, interaction):
                    """处理按钮交互回调"""
                    # 热重载前的连接不能代替新客户端处理按钮。
                    if self.parent_channel._bot_client is not self:
                        return
                    await self.parent_channel._handle_interaction(interaction)

            self._bot_client = MessageBot(self)
            # 在当前运行中的主循环初始化 botpy 的异步对象，保证 client.loop 与事件分发所在循环一致
            await self._bot_client._async_setup_hook()
            self._bot_task = asyncio.create_task(
                self._run_bot(), name=f"qqbot-ws-{self.channel_id}"
            )
            logger.info("QQ Bot WebSocket 客户端已启动")

        except Exception as e:
            logger.error(f"QQ Bot 启动失败: {e}")

    async def _run_bot(self):
        """运行 botpy WebSocket 主协程；异常时记录日志而不是静默吞掉"""
        try:
            await self._bot_client.start(appid=self.app_id, secret=self.app_secret)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"QQ Bot WebSocket 运行异常: {e}", exc_info=True)

    async def _handle_c2c_message(self, message):
        """处理单聊（C2C）消息"""
        if self._is_duplicate_event(getattr(message, "id", None)):
            return
        try:
            # 记录原始消息
            self._log_raw("⬇️ 收到单聊消息", {
                "message_id": message.id,
                "user_openid": message.author.user_openid,
                "content": message.content,
                "timestamp": message.timestamp if hasattr(message, 'timestamp') else None,
            })

            user_openid = message.author.user_openid
            self._remember_target("user", user_openid)
            content = (message.content or "").strip()
            msg_id = message.id

            # 检查管理员权限（如果配置了白名单）
            if not self._is_allowed(user_openid):
                return

            # 判断是命令还是普通消息
            if content.startswith('/'):
                # 解析命令和参数
                parts = content.strip().split(maxsplit=1)
                command = parts[0].lstrip('/') if parts else ""
                args = parts[1] if len(parts) > 1 else ""

                # 处理命令
                result = await self.service.handle_command(
                    command=command,
                    user_id=user_openid,
                    args=args,
                    channel=self,
                )

                # 发送回复
                if result and result.text:
                    await self._send_c2c_message(
                        user_openid=user_openid,
                        content=result.text,
                        keyboard=self._build_keyboard_from_markup(result.reply_markup),
                        msg_id=msg_id,
                    )
            else:
                # 普通消息：检查是否有活跃对话或触发 LLM Agent
                conv = self.service.get_conversation(user_openid)
                if not conv and await self.service.is_llm_chat_enabled():
                    # 没有活跃对话且 LLM 可用 → 触发 Agent 对话
                    await self._llm_chat_qq(
                        text=content,
                        user_id=user_openid,
                        user_openid=user_openid,
                        reply_msg_id=msg_id,
                        message=message,  # 传递原始消息对象
                    )
                    return

                # 有活跃对话 → 处理文本输入
                result = await self.service.handle_text_input(
                    content, user_openid, self
                )
                if result and result.text:
                    await self._send_c2c_message(
                        user_openid=user_openid,
                        content=result.text,
                        keyboard=self._build_keyboard_from_markup(result.reply_markup),
                        msg_id=msg_id,
                    )

        except Exception as e:
            logger.error(f"QQ Bot 处理单聊消息失败: {e}", exc_info=True)

    async def _handle_group_message(self, message):
        """处理群聊 @机器人 消息"""
        if self._is_duplicate_event(getattr(message, "id", None)):
            return
        try:
            # 群消息的 author 只有 member_openid（没有 user_openid），白名单与会话都按它判断
            user_openid = getattr(message.author, "member_openid", None)

            # 记录原始消息
            self._log_raw("⬇️ 收到群聊消息", {
                "message_id": message.id,
                "group_openid": message.group_openid,
                "member_openid": user_openid,
                "content": message.content,
                "timestamp": message.timestamp if hasattr(message, 'timestamp') else None,
            })

            content = (message.content or "").strip()
            group_openid = message.group_openid
            self._remember_target("group", group_openid)
            msg_id = message.id

            # 检查管理员权限（如果配置了白名单）
            if not self._is_allowed(user_openid):
                return

            # 判断是命令还是普通消息
            if content.startswith('/'):
                # 解析命令和参数
                parts = content.strip().split(maxsplit=1)
                command = parts[0].lstrip('/') if parts else ""
                args = parts[1] if len(parts) > 1 else ""

                # 处理命令
                result = await self.service.handle_command(
                    command=command,
                    user_id=user_openid,
                    args=args,
                    channel=self,
                    group_openid=group_openid,
                )

                # 发送回复
                if result and result.text:
                    await self._send_group_message(
                        group_openid=group_openid,
                        content=result.text,
                        keyboard=self._build_keyboard_from_markup(result.reply_markup),
                        msg_id=msg_id,
                    )
            else:
                # 普通消息：检查是否有活跃对话或触发 LLM Agent
                conv = self.service.get_conversation(user_openid)
                if not conv and await self.service.is_llm_chat_enabled():
                    # 没有活跃对话且 LLM 可用 → 触发 Agent 对话（群聊版本）
                    await self._llm_chat_qq_group(
                        text=content,
                        user_id=user_openid,
                        group_openid=group_openid,
                        reply_msg_id=msg_id,
                        message=message,  # 传递原始消息对象
                    )
                    return

                # 有活跃对话 → 处理文本输入
                result = await self.service.handle_text_input(
                    content, user_openid, self
                )
                if result and result.text:
                    await self._send_group_message(
                        group_openid=group_openid,
                        content=result.text,
                        keyboard=self._build_keyboard_from_markup(result.reply_markup),
                        msg_id=msg_id,
                    )

        except Exception as e:
            logger.error(f"QQ Bot 处理群聊消息失败: {e}", exc_info=True)

    async def _handle_interaction(self, interaction):
        """处理按钮交互回调：先 ACK（否则客户端提示操作失败），再交给统一回调分发并回复结果"""
        # SDK 已派发的回调可能晚于渠道关闭；不能再提交导入任务。
        client = self._bot_client
        if self._should_stop or client is None:
            return
        if self._is_duplicate_event(getattr(interaction, "id", None)):
            return
        resolved = interaction.data.resolved
        callback_data = resolved.button_data or ""
        group_openid = getattr(interaction, "group_openid", None)
        # 单聊用 user_openid，群聊用 group_member_openid
        user_openid = (
            getattr(interaction, "group_member_openid", None) if group_openid
            else getattr(interaction, "user_openid", None)
        ) or resolved.user_id

        self._log_raw("⬇️ 收到按钮回调", {
            "interaction_id": interaction.id,
            "user_openid": user_openid,
            "group_openid": group_openid,
            "callback_data": callback_data,
        })

        allowed = self._is_allowed(user_openid)
        try:
            # code: 0 成功，4 没有权限
            await client.api.on_interaction_result(interaction.id, 0 if allowed else 4)
        except Exception as ack_err:
            logger.warning(f"QQ Bot 按钮回调 ACK 失败: {ack_err}")

        if not allowed or not callback_data or self._should_stop or client is not self._bot_client:
            return

        target = group_openid or user_openid
        old_id = getattr(resolved, 'message_id', None)
        key = (bool(group_openid), target, old_id)
        # 同一菜单不同按钮也互斥；负值表示已替换，拦截延迟到达的重复点击。
        if not target or key in self._busy_menus or self._menus.get(key, 0) < 0:
            return
        self._busy_menus.add(key)
        try:
            result = await self.service.handle_callback(
                callback_data, user_openid, self,
                chat_id=target, message_id=old_id,
            )
            if self._should_stop or client is not self._bot_client:
                return
            text = (result.text if result else None) or (result.answer_callback_text if result else None)
            if not text:
                return
            keyboard = None
            if result.reply_markup:
                keyboard = self._build_keyboard_from_markup(result.reply_markup)
            # 按钮回调没有可引用的 msg_id，使用 event_id 进行被动回复
            event_id = getattr(interaction, "event_id", None)
            # 纯提示和业务失败不替换菜单，方便用户继续选择。
            replace = result.success and result.text and (not result.reply_markup or keyboard)
            await self._send_to_target(
                bool(group_openid), target, content=text, keyboard=keyboard, event_id=event_id,
                replace_id=old_id if replace else None,
            )
        except Exception as e:
            logger.error(f"QQ Bot 处理按钮回调失败: {e}", exc_info=True)
        finally:
            self._busy_menus.discard(key)

    async def _record_reply(self, group: bool, target: str, new_id: str,
                            has_buttons: bool, replace_id: Optional[str]) -> None:
        """登记新菜单，确认替换后再尽力撤回两分钟内的旧菜单。"""
        now = time.monotonic()
        old_key = (group, target, replace_id)
        deadline = self._menus.get(old_key, 0)
        if has_buttons:
            self._menus[group, target, new_id] = now + 120
            while len(self._menus) > self._MAX_TRACKED_IDS:
                self._menus.popitem(last=False)
        if not replace_id or new_id == replace_id or deadline <= 0:
            return
        if old_key in self._menus:
            self._menus[old_key] = -1
        if now >= deadline:
            return
        try:
            if self._media is None:
                self._media = QQMedia(self._bot_client.api, self.app_id)
            await self._media.recall(target, group, replace_id)
        except Exception as exc:
            # 新消息已送达，撤回失败不能触发重发。
            logger.warning("QQ Bot 新消息已发送，旧菜单撤回失败：%s", exc)

    @staticmethod
    def _is_markdown_denied(err: Exception) -> bool:
        """仅明确拒绝 Markdown 权限时重发，超时或回执未知不重试。"""
        msg = str(err).lower()
        return bool(re.search(r"\b11244\b", msg) or ("markdown" in msg and any(
            reason in msg for reason in ("permission denied", "no permission", "not permitted", "not allowed", "未开通", "无权限", "没有权限", "权限不足")
        )))

    async def _send_to_target(
        self,
        is_group: bool,
        target: str,
        content: Optional[str] = None,
        keyboard: Optional[Dict] = None,
        image_url: Optional[str] = None,
        msg_id: Optional[str] = None,
        markdown: bool = True,
        event_id: Optional[str] = None,
        plain_content: Optional[str] = None,
        replace_id: Optional[str] = None,
    ) -> bool:
        """单聊/群聊共用的发送实现，返回是否全部发送成功

        - 图片：先上传（/files，返回 dict），再以 msg_type=7 + media 发送
        - 被动回复：图片与文字都带 msg_id/event_id，并按引用递增 msg_seq（同一 msg_id+msg_seq 重复会被拒绝）
        - Markdown 未开通权限时自动回退纯文本（并去掉按钮，按钮依赖 Markdown）
        - botpy 超时会返回 None，视为失败
        """
        kind = "群聊" if is_group else "单聊"
        if not content and not image_url:
            logger.error("QQ Bot 无可发送的消息内容")
            return False
        if not self._bot_client:
            logger.error("Bot 客户端未初始化")
            return False

        client = self._bot_client
        api = client.api
        if is_group:
            upload = lambda **kw: api.post_group_file(group_openid=target, **kw)
            post = lambda **kw: api.post_group_message(group_openid=target, **kw)
        else:
            upload = lambda **kw: api.post_c2c_file(openid=target, **kw)
            post = lambda **kw: api.post_c2c_message(openid=target, **kw)

        reply_ref = msg_id or event_id

        def with_reply(data: Dict) -> Dict:
            """为被动回复补齐 msg_id/event_id 与递增的 msg_seq"""
            if msg_id:
                data["msg_id"] = msg_id
            elif event_id:
                data["event_id"] = event_id
            if reply_ref:
                data["msg_seq"] = self._next_reply_seq(reply_ref)
            return data

        ok = True
        # 第一步：如果有图片，先上传并发送图片消息
        if image_url:
            try:
                self._log_raw(f"⬆️ 上传{kind}图片", {"target": target, "image_url": image_url})
                media = await upload(file_type=1, url=image_url, srv_send_msg=False)
                # botpy 返回的是 dict，原先用 hasattr 判断恒为 False，图片一直被跳过
                if isinstance(media, dict) and media.get("file_info"):
                    resp = await post(**with_reply({"msg_type": 7, "media": media}))
                    if not resp:
                        ok = False
                        logger.warning(f"QQ Bot {kind}图片发送无响应（可能超时）: {target}")
                    else:
                        logger.info(f"QQ Bot {kind}图片发送成功: {target}")
                else:
                    ok = False
                    logger.warning(f"QQ Bot {kind}图片上传失败，跳过图片: {image_url} -> {media}")
            except Exception as img_err:
                ok = False
                logger.error(f"QQ Bot {kind}图片发送失败，将只发送文本: {img_err}")

        # 第二步：如果有文本内容，发送文本/Markdown 消息
        if content:
            MarkdownPayload = _get_markdown_payload()
            plain_payload = {"content": plain_content if plain_content is not None else content, "msg_type": 0}
            data: Dict[str, Any] = dict(plain_payload)
            use_md = False
            if markdown and MarkdownPayload:
                try:
                    # QQ 要求 Markdown 与顶层 content 互斥。
                    data = {"markdown": MarkdownPayload(content=content), "msg_type": 2}
                    use_md = True
                except Exception as md_err:
                    logger.warning(f"Markdown 创建失败，降级为纯文本: {md_err}")
            if keyboard and use_md:
                data["keyboard"] = keyboard

            try:
                self._log_raw(f"⬆️ 发送{kind}消息", {"target": target, "message_data": data})
                try:
                    resp = await post(**with_reply(dict(data)))
                except Exception as send_err:
                    if not (use_md and self._is_markdown_denied(send_err)):
                        raise
                    logger.warning(f"QQ Bot Markdown 发送被拒（{send_err}），回退纯文本")
                    use_md = False
                    resp = await post(**with_reply(dict(plain_payload)))
                new_id = resp.get('id') if isinstance(resp, dict) else None
                if not isinstance(new_id, str) or not new_id.strip() or any(
                    resp.get(k) not in (None, 0, '0') for k in ('code', 'err_code')
                ):
                    ok = False
                    logger.warning(f"QQ Bot {kind}文本发送未获得有效回执")
                else:
                    if ok and client is self._bot_client and not self._should_stop and (not keyboard or use_md):
                        await self._record_reply(is_group, target, new_id, bool(keyboard), replace_id)
                    self._log_raw(f"✅ {kind}消息发送成功", {"target": target})
                    logger.info(f"QQ Bot {kind}文本发送成功: {target}")
            except Exception as e:
                ok = False
                logger.error(f"QQ Bot {kind}消息发送失败: {e}")
        return ok

    async def _send_c2c_message(
        self,
        user_openid: str,
        content: Optional[str] = None,
        keyboard: Optional[Dict] = None,
        image_url: Optional[str] = None,
        msg_id: Optional[str] = None,
        markdown: bool = True,
        event_id: Optional[str] = None,
    ) -> bool:
        """发送单聊消息（通过 botpy API），返回是否成功"""
        return await self._send_to_target(
            False, user_openid, content, keyboard, image_url, msg_id, markdown, event_id,
        )

    async def _send_group_message(
        self,
        group_openid: str,
        content: Optional[str] = None,
        keyboard: Optional[Dict] = None,
        image_url: Optional[str] = None,
        msg_id: Optional[str] = None,
        markdown: bool = True,
        event_id: Optional[str] = None,
    ) -> bool:
        """发送群聊消息（通过 botpy API），返回是否成功"""
        return await self._send_to_target(
            True, group_openid, content, keyboard, image_url, msg_id, markdown, event_id,
        )

    # ========== BaseNotificationChannel 实现 ==========

    async def send_rendered(self, rendered: RenderedMessage) -> None:
        """保留原始图片字节，外链转存失败时可直接上传，不重复生成缩略图。"""
        await self.send_message(
            rendered.title, rendered.body, **{
                **rendered.metadata, "formatted_body": rendered.format == "markdown",
                "image": rendered.image, "image_bytes": rendered.image_bytes,
                "reply_markup": rendered.buttons,
            },
        )

    @staticmethod
    def _qq_url(value: Optional[str]) -> str:
        """仅将完整 HTTP(S) 地址放入 Markdown，防止路径或括号破坏消息。"""
        value = (value or "").strip()
        try:
            parts = urlsplit(value)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                return ""
        except ValueError:
            return ""
        return quote(value, safe=":/?#=&%+@!$*,;~_-")

    @staticmethod
    def _poster_dimensions(raw: Optional[bytes]) -> tuple[int, int]:
        """使用已有图片头计算展示比例；不为排版另发网络请求。"""
        if raw:
            try:
                with Image.open(BytesIO(raw)) as image:
                    width, height = image.size
                scale = min(1, 512 / max(width, height))
                return max(1, round(width * scale)), max(1, round(height * scale))
            except (OSError, ValueError, Image.DecompressionBombError):
                pass
        return 208, 320

    async def send_message(self, title: str, text: str, **kwargs: Any) -> bool:
        """发送消息（BaseNotificationChannel 要求实现）"""
        if not self._bot_client:
            raise RuntimeError("QQ Bot 尚未启动")
        if self._media is None:
            self._media = QQMedia(self._bot_client.api, self.app_id)
        outcome = await self._deliver(self._media, title, text, **kwargs)
        logger.info("QQ Bot 通知投递结果：%s", outcome.value)
        return True

    async def _deliver(self, media: QQMedia, title: str, text: str, **kwargs: Any) -> _Delivery:
        """按配置发送主动通知，返回本次真实投递方式；不重放结果未知的请求。"""
        openid = kwargs.get("openid")
        target = openid or self.user_openid or self.group_openid
        if not target:
            raise ValueError("QQ Bot 未配置用户 OpenID 或群组 OpenID")
        group = bool(openid == self.group_openid if openid else not self.user_openid)
        reply_id = kwargs.get("msg_id") or kwargs.get("event_id")

        async def post(payload: dict) -> None:
            if reply_id:
                payload["msg_id" if kwargs.get("msg_id") else "event_id"] = reply_id
                payload["msg_seq"] = self._next_reply_seq(reply_id)
            result = await media.post(target, group, payload)
            if not result or not result.get("id"):
                raise QQMediaError("QQ 消息未获得有效回执，不自动重发")
            if payload.get('keyboard') and media is self._media and isinstance(result['id'], str):
                await self._record_reply(group, target, result['id'], True, None)

        image = kwargs.get("image") or ""
        raw = kwargs.get("image_bytes")
        mode = self.image_mode
        wants_image = bool(image or raw) and mode != IMAGE_MODE_TEXT
        separate = mode == IMAGE_MODE_SEPARATE or kwargs.get("image_separate")
        uri = ""
        # 原图不可读时切换上传接口也无济于事；把等待预算留给正文投递。
        if wants_image and not raw:
            try:
                async with asyncio.timeout(6):
                    raw = await load_image_bytes(image, max_bytes=20 * 1024 * 1024)
            except (TimeoutError, ValueError, OSError):
                raw = None
            if not raw:
                logger.warning("QQ 原图读取失败或超时，跳过上传并保留正文")
        if wants_image and raw and not separate:
            if mode == IMAGE_MODE_PUBLIC_URL:
                uri = self._qq_url(await self.build_public_image_url(image, raw))
                if uri and image:
                    text = (text or "").replace(image, uri).replace(NotificationMessage._escape_markdown(image), uri)
                if not uri:
                    logger.warning("QQ 外链不可用，改用平台素材")
            if not uri:
                try:
                    raw = await prepare_image(image, raw, separate=False)
                    uri = await media.material(raw)
                except (ValueError, QQMediaError) as exc:
                    logger.warning("QQ 素材准备失败，改用独立图片：%s", type(exc).__name__)

        # 模板正文已渲染，普通正文才转义；分别构造 Markdown 和无标记退路。
        def escape(value: str) -> str:
            return re.sub(r"([\\*_\[\]`])", r"\\\1", value)

        heading = " ".join((title or kwargs.get("article_title") or "").splitlines()).strip()
        body = (text or "").strip()
        if body == heading:
            body = ""
        formatted = kwargs.get("formatted_body", False)
        plain_body = NotificationMessage._strip_markdown(body) if formatted else body
        if formatted:
            plain_body = re.sub(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)", r"\1：\2", plain_body)
        rich_parts = [f"**{escape(heading)}**" if heading else "", body if formatted else escape(body)]
        plain_parts = [f"【{heading}】" if heading else "", plain_body]
        link = self._qq_url(kwargs.get("link"))
        if link:
            rich_parts.append(f"[查看详情]({link})")
            plain_parts.append(link)
        full_text = "\n\n".join(filter(None, rich_parts))
        plain_content = "\n".join(filter(None, plain_parts))

        keyboard = self._build_keyboard_from_markup(kwargs.get("reply_markup"))

        async def rich(body_md: str, verify: bool = False) -> None:
            markdown = {"content": body_md}
            if verify:
                markdown["force_verify_image_resource"] = True
            payload = {"msg_type": 2, "markdown": markdown}
            if keyboard:
                payload["keyboard"] = keyboard
            await post(payload)

        plain = mode == IMAGE_MODE_TEXT
        if uri:
            width, height = self._poster_dimensions(raw)
            poster = f"![海报 #{width}px #{height}px]({uri})"
            try:
                await rich((full_text + "\n\n" + poster).strip(), verify=True)
                return _Delivery.PUBLIC if uri.startswith("https://") else _Delivery.MATERIAL
            except QQMediaError as exc:
                # 只有明确未投递的图片错误或 Markdown 权限错误可以改发。
                if exc.code == 11244:
                    plain = True
                elif exc.code in (40035008, 40035009, 40035010):
                    media.invalidate(uri)
                elif exc.code not in (304010, 40034004):
                    raise
                logger.warning("QQ 图文被拒绝（%s），改发独立图片和正文", exc.code)

        image_sent = False
        if wants_image and raw:
            try:
                picture = await prepare_image(image, raw, separate=True)
                info = await media.upload(picture, target, group)
                await post({"msg_type": 7, "media": {"file_info": info}})
                image_sent = True
            except (ValueError, QQMediaError) as exc:
                # 独立图片可能已送达，不重复发图片；正文此时尚未提交。
                logger.warning("QQ 独立图片未确认，继续发送正文：%s", exc)
                if not full_text:
                    raise
        if full_text:
            if not plain:
                try:
                    await rich(full_text)
                except QQMediaError as exc:
                    if exc.code != 11244:
                        raise
                    plain = True
            if plain:
                await post({"msg_type": 0, "content": plain_content})
        elif not image_sent:
            raise ValueError("QQ Bot 无可发送的内容")
        if image_sent:
            return _Delivery.SEPARATE if full_text else _Delivery.IMAGE
        return _Delivery.PARTIAL if wants_image else _Delivery.TEXT

    def _build_keyboard_from_markup(self, reply_markup: Optional[List[List[Dict]]]) -> Optional[Dict]:
        """从通用按钮格式转换为 QQ Bot 按钮格式"""
        # reply_markup 格式: [[{"text": "按钮1", "callback_data": "action:param"}]]
        rows = []
        # 按钮 id 使用自增序号：原先截取 callback_data 前 20 字符，前缀相同的按钮会撞 id
        btn_seq = 0

        for row_buttons in reply_markup or []:
            button_row = []
            for btn in row_buttons:
                # URL 按钮在客户端打开；业务按钮使用回调，不把内部动作当聊天指令。
                url = self._qq_url(btn.get("url")) if btn.get("url") else None
                data = url if btn.get("url") else btn.get("callback_data")
                if not data:
                    continue
                btn_seq += 1
                button_obj = {
                    "id": str(btn_seq),
                    "render_data": {
                        "label": btn["text"],
                        "visited_label": btn.get("text", btn["text"]),
                    },
                    "action": {
                        "type": 0 if url else 1,
                        "permission": {"type": 2},  # 点击者权限另由回调白名单校验
                        "data": data,
                    }
                }
                button_row.append(button_obj)

                # QQ Bot 每行最多 5 个按钮
                if len(button_row) >= 5:
                    break

            if button_row:
                rows.append({"buttons": button_row})

            # QQ Bot 最多 10 行按钮
            if len(rows) >= 10:
                break

        return {"content": {"rows": rows}} if rows else None

    async def test_connection(self) -> Dict[str, Any]:
        """测试连接"""
        try:
            # 测试 botpy 是否可用
            sdk = _get_botpy()

            # 验证配置完整性
            if not self.app_id or not self.app_secret:
                return {"success": False, "message": "App ID 或 App Secret 未配置"}

            if not self.user_openid and not self.group_openid:
                return {"success": False, "message": "请至少配置一个用户 OpenID 或群组 OpenID"}

            # 测试与正常通知共用投递路径；临时实例无需启动网关。
            raw = None if self.image_mode == IMAGE_MODE_TEXT else await test_image()
            http = None
            try:
                if self._bot_client:
                    if self._media is None:
                        self._media = QQMedia(self._bot_client.api, self.app_id)
                    media = self._media
                else:
                    http = sdk.BotHttp(timeout=10, is_sandbox=False)
                    if not await http.login(sdk.Token(self.app_id, self.app_secret)):
                        return {"success": False, "message": "QQ Bot 登录失败"}
                    media = QQMedia(sdk.BotAPI(http=http), self.app_id)
                outcome = await self._deliver(media, "测试连接", "Misaka 弹幕服务器 - QQ 渠道连接测试", image_bytes=raw)
            finally:
                if http is not None:
                    await http.close()
            message = f"QQ 测试结果：{outcome.value}"
            if self.proxy_url:
                message += f" {self._PROXY_UNSUPPORTED}"
            return {"success": outcome is not _Delivery.PARTIAL, "message": message}
        except ImportError as e:
            return {"success": False, "message": f"请安装 qq-botpy: pip install qq-botpy"}
        except Exception as e:
            return {"success": False, "message": f"连接测试失败: {str(e)}"}

    async def start(self):
        """启动渠道"""
        await super().start()
        # 启动 Bot WebSocket 客户端（主循环中的后台任务）
        self._should_stop = False
        await self._start_bot_client()

        # QQ 不发布客户端命令清单；聊天内的 /help 仍由命令处理器响应。
        logger.info(f"QQ Bot 渠道已启动: {self.name}")

    async def stop(self):
        """停止渠道"""
        self._should_stop = True

        # 关闭 Bot 客户端
        if self._bot_client:
            try:
                await self._bot_client.close()
            except Exception as e:
                logger.debug(f"QQ Bot 客户端关闭异常: {e}")

        # botpy.close() 只关闭 HTTP，不会结束 WebSocket 协程，需要取消后台任务
        task, self._bot_task = self._bot_task, None
        if task and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(task, timeout=10)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
            except Exception as e:
                logger.debug(f"QQ Bot WebSocket 任务结束异常: {e}")
        self._bot_client = None
        self._media = None
        self._menus.clear()

        await super().stop()
        logger.info(f"QQ Bot 渠道已停止: {self.name}")

    @staticmethod
    def get_config_schema() -> List[Dict]:
        """返回配置字段定义"""
        return [
            {
                "key": "app_id",
                "label": "App ID",
                "label_en": "App ID",
                "label_tw": "App ID",
                "type": "string",
                "rowGroup": "qq_credential_row",
                "required": True,
                "description": "QQ 开放平台机器人 AppID",
                "description_en": "QQ Bot App ID",
                "description_tw": "QQ 開放平台機器人 AppID",
            },
            {
                "key": "app_secret",
                "label": "App Secret",
                "label_en": "App Secret",
                "label_tw": "App Secret",
                "type": "password",
                "rowGroup": "qq_credential_row",
                "required": True,
                "description": "QQ 开放平台机器人 AppSecret",
                "description_en": "QQ Bot App Secret",
                "description_tw": "QQ 開放平台機器人 AppSecret",
            },
            {
                "key": "user_openid",
                "label": "用户 OpenID",
                "label_en": "User OpenID",
                "label_tw": "用戶 OpenID",
                "type": "string",
                "rowGroup": "qq_openid_row",
                "required": False,
                "description": "默认接收者 openid（单聊），用户需曾与机器人交互过。与「群组 OpenID」二选一",
                "description_en": "Default receiver openid (C2C). User must have interacted with the bot. Choose one of User OpenID or Group OpenID",
                "description_tw": "預設接收者 openid（單聊），用戶需曾與機器人互動過。與「群組 OpenID」二選一",
            },
            {
                "key": "group_openid",
                "label": "群组 OpenID",
                "label_en": "Group OpenID",
                "label_tw": "群組 OpenID",
                "type": "string",
                "rowGroup": "qq_openid_row",
                "required": False,
                "description": "默认群组 openid（群聊）。与「用户 OpenID」二选一",
                "description_en": "Default group openid (Group chat). Choose one of User OpenID or Group OpenID",
                "description_tw": "預設群組 openid（群聊）。與「用戶 OpenID」二選一",
            },
            {
                "key": "admin_whitelist",
                "label": "管理员白名单",
                "label_en": "Admin Whitelist",
                "label_tw": "管理員白名單",
                "type": "string",
                "required": False,
                "description": "可使用管理菜单及命令的用户ID列表，多个ID使用逗号分隔",
                "description_en": "User IDs allowed to use admin menu and commands, separated by commas",
                "description_tw": "可使用管理選單及命令的使用者ID列表，多個ID使用逗號分隔",
            },
            {
                "key": "log_raw",
                "label": "记录原始交互",
                "label_en": "Log Raw Interactions",
                "label_tw": "記錄原始互動",
                "type": "boolean",
                "description": "启用后，Bot 的所有收发消息将记录到 config/logs/bot_raw.log 文件中，用于调试",
                "description_en": "When enabled, all Bot messages will be logged to config/logs/bot_raw.log for debugging",
                "description_tw": "啟用後，Bot 的所有收發訊息將記錄到 config/logs/bot_raw.log 檔案中，用於除錯",
                "default": False,
            },
            IMAGE_MODE_FIELD,
        ]

    # 单张图片下载上限（超过则只给文字描述，不喂给 vision 模型）
    _VISION_MAX_BYTES = 4 * 1024 * 1024

    async def _download_photo_data_url(self, file_url: str) -> Optional[str]:
        """
        把 QQ 图片下载为 data URL（base64），供 vision 模型识别。

        :param file_url: 附件自带的下载地址（botpy 没有 get_file_info 接口，附件对象直接提供 url）
        :return: data URL 或 None（失败时）
        """
        try:
            if not file_url:
                return None
            # 部分附件 url 不带协议头
            if file_url.startswith("//"):
                file_url = "https:" + file_url
            elif not file_url.startswith(("http://", "https://")):
                file_url = "https://" + file_url

            # 下载图片
            async with aiohttp.ClientSession() as session:
                async with session.get(file_url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status != 200:
                        logger.warning(f"[QQ 图片] 下载失败: status={resp.status}")
                        return None

                    raw = await resp.read()
                    if len(raw) > self._VISION_MAX_BYTES:
                        logger.info(f"[QQ 图片] 图片超过 {self._VISION_MAX_BYTES // 1024 // 1024}MB，跳过识别")
                        return None

                    # 转换为 base64 data URL
                    content_type = resp.headers.get('Content-Type', 'image/jpeg')
                    if 'png' in content_type.lower():
                        mime = 'image/png'
                    elif 'gif' in content_type.lower():
                        mime = 'image/gif'
                    elif 'webp' in content_type.lower():
                        mime = 'image/webp'
                    else:
                        mime = 'image/jpeg'

                    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"

        except Exception as e:
            logger.warning(f"[QQ 图片] 下载失败: {e}")
            return None

    async def _normalize_incoming(self, message) -> tuple:
        """
        把一条 QQ 消息规范化为 (给 LLM 的文本, 图片 data URL 列表)。

        处理的类型：
        - 纯文本消息
        - 图片消息（下载并转换为 data URL）
        - 引用消息（提取被引用的内容作为上下文）

        :return: (文本内容, 图片列表)
        """
        parts: List[str] = []
        images: List[str] = []

        # 获取消息内容
        content = getattr(message, "content", "") or ""
        if content:
            parts.append(content.strip())

        # 处理图片附件
        attachments = getattr(message, "attachments", None)
        if attachments and len(attachments) > 0:
            parts.append("[用户发来图片]")
            for attach in attachments:
                # botpy 的附件是 _Attachments 对象，只能按属性访问（没有 .get()）
                if (getattr(attach, "content_type", None) or "").startswith("image/"):
                    file_url = getattr(attach, "url", None)
                    if file_url:
                        data_url = await self._download_photo_data_url(file_url)
                        if data_url:
                            images.append(data_url)
                        else:
                            parts.append("（图片过大或下载失败，无法识别内容，请让用户改用文字描述）")

        # 处理引用消息
        reference = getattr(message, "message_reference", None)
        if reference:
            # reference 是 _MessageRef 对象，不是字典，需要用属性访问
            ref_msg_id = getattr(reference, "message_id", None)
            if ref_msg_id:
                parts.insert(0, f"[用户引用了之前的消息 ID: {ref_msg_id}]")

        # 兜底
        if not parts:
            parts.append("[用户发来一条无法识别的消息]（请让用户改用文字说明需求）")

        return "\n".join(parts), images

    async def _llm_chat_qq(
        self,
        text: str,
        user_id: str,
        user_openid: str,
        reply_msg_id: str,
        message = None,
    ):
        """QQ Bot LLM 对话（非流式，直接发送完整回复）

        QQ Bot API 不支持编辑消息，所以无法像 Telegram 一样实现伪流式。
        只能等 Agent 完成后一次性发送完整回复。

        :param message: 原始消息对象，用于提取图片等附件
        """
        try:
            logger.info(f"[QQ LLM] 开始处理用户消息: user={user_id}, text={text[:50]}...")

            # 规范化消息（提取文本和图片）
            if message:
                llm_text, images = await self._normalize_incoming(message)
            else:
                llm_text, images = text, []

            # 调用 Agent 处理（阻塞等待完整响应）
            result = await self.service.handle_llm_chat(
                text=llm_text or text,
                user_id=user_id,
                images=images if images else None,
                stream_callback=None,  # QQ 不支持流式
                rich_text=False,  # QQ 不支持富文本
                rich_message=False,
                channel=self,
            )

            # 提取响应文本
            if result and hasattr(result, 'text') and result.text:
                response = result.text
            elif isinstance(result, str):
                response = result
            else:
                response = None

            if not response or not response.strip():
                logger.warning(f"[QQ LLM] Agent 返回空响应")
                await self._send_c2c_message(
                    user_openid=user_openid,
                    content="抱歉，我现在无法回复您的消息。",
                    msg_id=reply_msg_id,
                )
                return

            # 发送完整回复
            logger.info(f"[QQ LLM] Agent 响应完成，长度: {len(response)}")
            await self._send_c2c_message(
                user_openid=user_openid,
                content=response,
                keyboard=self._build_keyboard_from_markup(result.reply_markup),
                msg_id=reply_msg_id,
            )

        except Exception as e:
            logger.error(f"[QQ LLM] 处理失败: {e}", exc_info=True)
            try:
                await self._send_c2c_message(
                    user_openid=user_openid,
                    content="抱歉，处理您的消息时出现错误。",
                    msg_id=reply_msg_id,
                )
            except Exception:
                pass

    async def _llm_chat_qq_group(
        self,
        text: str,
        user_id: str,
        group_openid: str,
        reply_msg_id: str,
        message = None,
    ):
        """QQ Bot 群聊 LLM 对话（非流式，直接发送完整回复）

        :param message: 原始消息对象，用于提取图片等附件
        """
        try:
            logger.info(f"[QQ LLM Group] 开始处理群聊消息: group={group_openid}, user={user_id}, text={text[:50]}...")

            # 规范化消息（提取文本和图片）
            if message:
                llm_text, images = await self._normalize_incoming(message)
            else:
                llm_text, images = text, []

            # 调用 Agent 处理（阻塞等待完整响应）
            result = await self.service.handle_llm_chat(
                text=llm_text or text,
                user_id=user_id,
                images=images if images else None,
                stream_callback=None,  # QQ 不支持流式
                rich_text=False,  # QQ 不支持富文本
                rich_message=False,
                channel=self,
            )

            # 提取响应文本
            if result and hasattr(result, 'text') and result.text:
                response = result.text
            elif isinstance(result, str):
                response = result
            else:
                response = None

            if not response or not response.strip():
                logger.warning(f"[QQ LLM Group] Agent 返回空响应")
                await self._send_group_message(
                    group_openid=group_openid,
                    content="抱歉，我现在无法回复您的消息。",
                    msg_id=reply_msg_id,
                )
                return

            # 发送完整回复
            logger.info(f"[QQ LLM Group] Agent 响应完成，长度: {len(response)}")
            await self._send_group_message(
                group_openid=group_openid,
                content=response,
                keyboard=self._build_keyboard_from_markup(result.reply_markup),
                msg_id=reply_msg_id,
            )

        except Exception as e:
            logger.error(f"[QQ LLM Group] 处理失败: {e}", exc_info=True)
            try:
                await self._send_group_message(
                    group_openid=group_openid,
                    content="抱歉，处理您的消息时出现错误。",
                    msg_id=reply_msg_id,
                )
            except Exception:
                pass
