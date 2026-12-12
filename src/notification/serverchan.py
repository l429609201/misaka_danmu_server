"""Server酱 Max 单向通知渠道，只发送模板标题与 Markdown 正文。"""

import re
from typing import Any

import httpx

from src.notification.base import BaseNotificationChannel, ChannelCapabilities, ChannelCapability


class ServerChanChannel(BaseNotificationChannel):
    """通过用户专属 HTTPS 端点推送，不启动监听器或接收命令。"""

    channel_type = "servermax"
    display_name = "Server酱 Max"
    display_name_en = "ServerChan Max"
    display_name_tw = "Server醬 Max"
    _CAPABILITIES = ChannelCapabilities(capabilities={ChannelCapability.RICH_TEXT, ChannelCapability.LINKS})

    async def start(self) -> None:
        """单向推送无需注册 Webhook 或保持连接。"""

    async def stop(self) -> None:
        """请求级客户端在发送完成后关闭，无后台资源。"""

    async def send_message(self, title: str, text: str, **kwargs: Any) -> None:
        """按 Max API 发送通知，受理失败向上报告，不重试可能已投递的消息。"""
        key = (self.config.get("sendkey") or "").strip()
        match = re.fullmatch(r"scx-([0-9]+)-[A-Za-z0-9]{24}", key)
        if not match:
            raise ValueError("请配置 Server酱 Max SendKey（scx- 开头）；旧 Bot Token 不适用")
        # 公共渲染层通过 article_title 传模板标题；纯标题通知不重复写入正文。
        heading = (title or kwargs.get("article_title") or "").strip()
        body = text or ""
        if not heading and not body.strip():
            raise ValueError("Server酱 Max 通知不能为空")
        payload = {"title": (heading or "御坂弹幕通知")[:100]}
        if body and body != heading:
            if len(body.encode("utf-8")) > 32768:
                raise ValueError("Server酱 Max 正文超过 32 KB，请缩短通知模板")
            payload["desp"] = body
        url = f"https://{match[1]}.max.ft07.com/v1/send"
        async with httpx.AsyncClient(timeout=10.0, proxy=self.proxy_url or None) as client:
            response = await client.post(url, headers={"Authorization": f"Bearer {key}"}, json=payload)
        if response.status_code != 200:
            retry = response.headers.get("Retry-After", "")
            hint = f"，请在 {retry} 秒后重试" if response.status_code == 429 and retry.isdecimal() else ""
            raise RuntimeError(f"Server酱 Max 推送未受理：HTTP {response.status_code}{hint}")
        data = response.json()
        if not isinstance(data, dict) or not (data.get("pushid") or data.get("message_id")):
            raise ValueError("Server酱 Max 未返回消息 ID，无法确认受理")

    async def test_connection(self) -> dict[str, Any]:
        """通过一条测试通知验证推送是否受理。"""
        try:
            await self.send_message("Server酱 Max 测试通知", "来自御坂弹幕服务器的测试消息")
        except (ValueError, RuntimeError) as exc:
            return {"success": False, "message": str(exc)}
        except httpx.HTTPError as exc:
            return {"success": False, "message": f"Server酱 Max 网络请求失败：{type(exc).__name__}"}
        return {"success": True, "message": "Server酱 Max 已受理测试通知"}

    @staticmethod
    def get_config_schema() -> list[dict[str, Any]]:
        """只暴露发送凭据；旧渠道可原地更换密钥并保留订阅。"""
        return [{
            "key": "sendkey", "label": "SendKey", "type": "password", "required": True,
            "description": "填写 Max 控制台生成的 SendKey，仅用于推送；旧 Bot Token 不适用。测试连接将发送一条通知。",
            "description_en": "Use a Max SendKey, not a legacy bot token. Testing sends one notification.",
            "description_tw": "填寫 Max 控制台產生的 SendKey，舊 Bot Token 不適用。測試連線會發送通知。",
            "placeholder": "scx-<uid>-…",
        }]
