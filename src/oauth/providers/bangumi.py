"""Bangumi 公共 OAuth 服务适配；不承担授权生命周期或数据库写入。"""

import time
from datetime import timedelta
from typing import Any

import httpx

from src.core.timezone import get_now
from src.oauth.providers.worker import WORKER_URL, WorkerOAuthProvider


class BangumiOAuthProvider(WorkerOAuthProvider):
    """通过公共服务授权，用户资料仅信任 Bangumi 官方接口。"""

    name = "bangumi"

    @staticmethod
    def _tokens(payload: dict[str, Any], previous: str | None = None) -> dict[str, Any]:
        """兼容公共服务的回调和续期字段，拒绝无效的令牌期限。"""
        access = payload.get("access_token") or payload.get("accessToken")
        refresh = payload.get("refresh_token") or payload.get("refreshToken") or previous
        expires = int(payload.get("expires_in") or payload.get("expiresIn") or 0)
        if not isinstance(access, str) or not access.strip() or expires <= 0:
            raise ValueError("Bangumi 授权缺少有效令牌或期限")
        if refresh is not None and not isinstance(refresh, str):
            raise ValueError("Bangumi 刷新凭据格式错误")
        return {"accessToken": access, "refreshToken": refresh,
                "expiresAt": get_now() + timedelta(seconds=expires)}

    async def exchange(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Worker 已完成换票，用返回的令牌验证实际账号。"""
        tokens = self._tokens(payload)
        async with httpx.AsyncClient(timeout=30, proxy=await self._proxy()) as client:
            response = await client.get("https://api.bgm.tv/v0/me", headers={
                "Authorization": f"Bearer {tokens['accessToken']}", "User-Agent": "DanmuApiServer/1.0"})
            response.raise_for_status()
            user = response.json()
        if not user.get("id"):
            raise ValueError("Bangumi 未返回有效用户 ID")
        avatar = (user.get("avatar") or {}).get("large")
        if avatar and avatar.startswith("//"):
            avatar = "https:" + avatar
        # 记录授权服务来源，只允许该服务续期自己签发的凭据。
        return {**tokens, "redirectUri": WORKER_URL, "bangumiUserId": user["id"],
                "username": user.get("username"), "nickname": user.get("nickname"),
                "sign": user.get("sign", ""), "avatarUrl": avatar}

    async def remaining_seconds(self, credentials: dict[str, Any]) -> int | None:
        """保留远端 token_status 有效期检查，失败时回退本地时间。"""
        try:
            async with httpx.AsyncClient(timeout=15, proxy=await self._proxy()) as client:
                response = await client.post("https://bgm.tv/oauth/token_status", data={"access_token": credentials["accessToken"]})
                response.raise_for_status()
                expires = response.json().get("expires")
                return int(expires) - int(time.time()) if expires is not None else None
        except Exception:
            return None

    async def refresh(self, credentials: dict[str, Any]) -> dict[str, Any]:
        """旧应用的刷新凭据不能交给公共应用使用。"""
        if credentials.get("redirectUri") != WORKER_URL:
            raise ValueError("旧版 Bangumi 授权需要重新登录")
        return self._tokens(await self._refresh_token(credentials), credentials["refreshToken"])
