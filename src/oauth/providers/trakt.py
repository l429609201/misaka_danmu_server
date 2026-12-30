"""Trakt Worker OAuth 协议适配，用户身份以平台验证结果为准。"""

import json
from datetime import timedelta
from typing import Any

import httpx

from src.core.timezone import get_now
from src.oauth.providers.worker import WorkerOAuthProvider


class TraktOAuthProvider(WorkerOAuthProvider):
    """通过 Worker 发起和刷新授权，直接校验 Trakt 用户身份。"""

    name = "trakt"
    refresh_days = 7

    async def exchange(self, payload: dict[str, Any]) -> dict[str, Any]:
        """校验回调 token，忽略客户端提交的用户名称和 ID。"""
        access = payload.get("accessToken") or payload.get("access_token")
        client_id = payload.get("clientId") or payload.get("client_id")
        if not isinstance(access, str) or not access or not isinstance(client_id, str) or not client_id:
            raise ValueError("Trakt 回调缺少 token 或 client ID")
        async with httpx.AsyncClient(timeout=30, proxy=await self._proxy()) as client:
            response = await client.get("https://api.trakt.tv/users/settings", headers={
                "Authorization": f"Bearer {access}", "trakt-api-key": client_id, "trakt-api-version": "2"})
            response.raise_for_status()
            user = response.json()["user"]
        expires = payload.get("expiresIn") or payload.get("expires_in")
        if expires is None or int(expires) <= 0:
            raise ValueError("Trakt 回调缺少有效的令牌期限")
        extra = {"clientId": client_id, "redirectUri": payload["redirect_uri"]}
        return {"accessToken": access, "refreshToken": payload.get("refreshToken") or payload.get("refresh_token"),
                "expiresAt": get_now() + timedelta(seconds=int(expires)),
                "providerUserId": str(user.get("ids", {}).get("slug") or user.get("username", "")),
                "providerUsername": user.get("username", ""), "extraData": json.dumps(extra)}

    async def refresh(self, credentials: dict[str, Any]) -> dict[str, Any]:
        """通过固定 Worker 端点轮换凭证，不接受任意远端 URL。"""
        token = await self._refresh_token(credentials)
        return {"accessToken": token["access_token"],
                "refreshToken": token.get("refresh_token") or credentials["refreshToken"],
                "expiresAt": get_now() + timedelta(seconds=int(token.get("expires_in", 7776000)))}
