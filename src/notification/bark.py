"""Bark iOS 单向推送渠道。"""
from typing import Any
from urllib.parse import urlsplit

import httpx

from src.notification.base import BaseNotificationChannel


class BarkChannel(BaseNotificationChannel):
    """向官方或自建 Bark 服务发送纯文本通知。"""

    channel_type = "bark"
    display_name = display_name_en = display_name_tw = "Bark"

    async def start(self) -> None:
        """仅推送，不启动后台监听。"""

    async def stop(self) -> None:
        """客户端按请求关闭，无需停止监听。"""

    async def send_message(self, title: str, text: str, **kwargs: Any) -> None:
        """使用 JSON 推送，设备密钥不进入 URL 或错误日志。"""
        key = str(self.config.get("device_key") or "").strip()
        if not key or '/' in key:
            raise ValueError("请填写 Bark 设备密钥，不要粘贴整个推送链接")
        base = str(self.config.get("server_url") or "https://api.day.app").strip().rstrip('/')
        parts = urlsplit(base)
        if (parts.scheme not in ('http', 'https') or not parts.hostname or parts.username is not None
                or parts.password is not None or parts.query or parts.fragment or key in parts.path.split('/')):
            raise ValueError("Bark 服务地址应为不含设备密钥、查询参数或凭据的 HTTP(S) 基础地址")
        heading = (title or kwargs.get('article_title') or '').strip()
        payload = {'device_key': key, 'body': text or heading}
        if heading and heading != payload['body']:
            payload['title'] = heading
        if not payload['body'].strip():
            raise ValueError("Bark 通知不能为空")
        try:
            async with httpx.AsyncClient(timeout=10, proxy=self.proxy_url or None, follow_redirects=False) as client:
                response = await client.post(f'{base}/push', json=payload)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise RuntimeError(f"Bark 请求失败：{type(exc).__name__}") from None
        if response.status_code != 200:
            raise RuntimeError(f"Bark 推送未受理：HTTP {response.status_code}")
        try:
            result = response.json()
        except ValueError:
            raise RuntimeError("Bark 返回了无效的 JSON 响应") from None
        if not isinstance(result, dict) or result.get('code') != 200:
            raise RuntimeError("Bark 未确认受理，请核对设备密钥和服务地址")

    async def test_connection(self) -> dict[str, Any]:
        """实际投递一条测试通知，验证设备密钥而非仅测试连通性。"""
        try:
            await self.send_message("Bark 测试通知", "来自御坂弹幕服务器的测试消息")
        except (ValueError, RuntimeError) as exc:
            return {'success': False, 'message': str(exc)}
        return {'success': True, 'message': 'Bark 已受理测试通知'}

    @staticmethod
    def get_config_schema() -> list[dict[str, Any]]:
        """配置一个设备和可选的自建服务地址。"""
        return [
            {'key': 'device_key', 'label': 'Device Key', 'type': 'password', 'required': True,
             'description': '填写 Bark App 的设备密钥。测试连接会发送一条通知。',
             'description_tw': '填寫 Bark App 的裝置金鑰。測試連線會發送一條通知。',
             'description_en': 'Device key from the Bark app. Testing sends one notification.'},
            {'key': 'server_url', 'label': '服务地址', 'label_tw': '服務位址', 'label_en': 'Server URL', 'type': 'string',
             'placeholder': 'https://api.day.app', 'description': '留空使用官方服务；自建服务请填写基础地址，不含设备密钥或 /push。建议使用 HTTPS。',
             'description_tw': '留空使用官方服務；自建服務請填基礎位址，不含裝置金鑰或 /push。建議使用 HTTPS。',
             'description_en': 'Leave blank for the official service. For self-hosting, enter the base URL without the device key or /push. Prefer HTTPS.'},
        ]
