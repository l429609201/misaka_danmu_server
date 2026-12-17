"""公共 OAuth Worker 的登录、代理选择和续期协议。"""

from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from src.oauth.base import OAuthProvider
from src.services.config_service import get_config_service
from src.services.service_container import get_database_service

WORKER_URL = "https://danmu-api.misaka10876.top"


class WorkerOAuthProvider(OAuthProvider):
    """由公共服务保管应用凭据，本地平台适配器负责核实用户身份。"""

    async def _proxy(self) -> str | None:
        """读取平台代理设置，保持各来源独立的网络代理开关。"""
        config = get_config_service()
        mode = await config.get("proxyMode", "none")
        if mode == "none" and str(await config.get("proxyEnabled", "false")).lower() == "true":
            mode = "http_socks"
        if mode != "http_socks":
            return None
        db = get_database_service()
        async with db.transaction():
            source_settings = await db.metadata_source.get_all_metadata_source_settings()
        if any(item.get("providerName") == self.name and item.get("useProxy") for item in source_settings):
            return await config.get("proxyUrl", "") or None
        return None

    async def authorize_url(self, redirect_uri: str, state: str) -> str:
        """将本地 state 放入 Worker 回调地址，不依赖额外参数透传。"""
        parsed = urlsplit(redirect_uri)
        query = [(key, value) for key, value in parse_qsl(parsed.query) if key != "state"]
        callback = urlunsplit(parsed._replace(query=urlencode([*query, ("state", state)])))
        return WORKER_URL + "/oauth/login?" + urlencode({"provider": self.name, "redirect_uri": callback})

    async def _refresh_token(self, credentials: dict[str, Any]) -> dict[str, Any]:
        """仅向固定公共服务提交刷新请求。"""
        async with httpx.AsyncClient(timeout=30, proxy=await self._proxy()) as client:
            response = await client.post(WORKER_URL + "/oauth/refresh", json={
                "provider": self.name, "refresh_token": credentials["refreshToken"]})
            response.raise_for_status()
            return response.json()
