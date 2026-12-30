"""QQ 机器人图片素材、富媒体直传与消息发送；实例与登录会话同生命周期。"""

import asyncio
import base64
import hashlib
import re
import ssl
from collections import OrderedDict
from dataclasses import dataclass
from time import monotonic
from typing import Any

import aiohttp
from yarl import URL

_API = "https://api.bot.qq.com"
_TLS = ssl.create_default_context()
_TIMEOUT = aiohttp.ClientTimeout(total=30)
_MATERIAL_LIMIT = 90  # 平台上限 100，给同一机器人其他用途留余量。
_FILE_LIMIT = 256
_MATERIAL_TTL = 90 * 86400


class QQMediaError(RuntimeError):
    """对外仅暴露操作、状态及明确的 QQ 业务码，不附上原始响应或请求。"""

    def __init__(self, message: str, code: int | None = None) -> None:
        self.code = code
        super().__init__(message if code is None else f"{message}（QQ 错误码 {code}）")


@dataclass
class _Entry:
    value: str
    expires: float
    image_id: str = ""


def _format(raw: bytes, *, direct: bool) -> str:
    # 像素校验、压缩由调用方完成，此处仅匹配文件名和 MIME。
    if not raw or len(raw) > (5_000_000 if direct else 10_000_000):
        raise QQMediaError("QQ 图片为空或超过上传大小限制")
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if not direct:
        if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
            return "webp"
        if raw.startswith((b"GIF87a", b"GIF89a")):
            return "gif"
    raise QQMediaError("QQ 图片格式不支持")


def _conversation(target: str, is_group: bool) -> str:
    if not target or not re.fullmatch(r"[A-Za-z0-9_-]+", target):
        raise QQMediaError("QQ 目标 OpenID 无效")
    return f"/v2/{'groups' if is_group else 'users'}/{target}"


def _field(data: dict, key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise QQMediaError(f"QQ 响应缺少有效的 {key}")
    return value


def _expiry(data: dict, default: int) -> float:
    ttl = data.get("ttl", default)
    if type(ttl) is not int or ttl < 0 or ttl > 0xFFFFFFFF:
        raise QQMediaError("QQ 响应的 ttl 无效")
    # 直传 ttl=0 可长期使用；素材不能根据本地读取推断消息已成功引用。
    if ttl == 0 and not default:
        return float("inf")
    ttl = min(ttl, default) if default else ttl
    return monotonic() + ttl - min(60, ttl / 10)


class QQMedia:
    """仅在同一已登录 BotAPI 实例内复用图片，不共享不同应用的资源或鉴权。"""

    def __init__(self, api: Any, app_id: str) -> None:
        self._api = api
        self._app_id = str(app_id)
        self._materials: OrderedDict[str, _Entry] = OrderedDict()
        self._files: OrderedDict[tuple[str, str], _Entry] = OrderedDict()
        self._material_lock = asyncio.Lock()
        self._file_locks = [asyncio.Lock() for _ in range(16)]

    async def _request(
        self, operation: str, path: str, payload: dict | None = None, *, method: str = "POST",
    ) -> dict:
        # botpy 1.2.1 的 request 会记录鉴权头、签名响应并丢弃业务码。
        # 仅复用它的登录刷新和连接池，强制校验证书，不重定向、不重试消息。
        try:
            http = self._api._http
            await http.check_session()
            headers = http._headers
            if not headers.get("Authorization") or str(headers.get("X-Union-Appid")) != self._app_id:
                raise QQMediaError("QQ 登录凭证缺失或应用不匹配")
            base = "https://sandbox.api.sgroup.qq.com" if http.is_sandbox else _API
            async with http._session.request(
                method, base + path, json=payload,
                headers=headers, ssl=_TLS, allow_redirects=False, timeout=_TIMEOUT,
            ) as response:
                status = response.status
                if status == 204:
                    return {}
                data = await response.json(content_type=None)
                # QQ 撤回成功可返回 HTTP 200 空正文，aiohttp 将其解析为 None。
                if method == "DELETE" and status == 200 and data is None:
                    return {}
        except QQMediaError:
            raise
        except TimeoutError:
            raise QQMediaError(f"QQ {operation}超时") from None
        except Exception:
            raise QQMediaError(f"QQ {operation}请求失败或响应无法解析") from None
        if not isinstance(data, dict):
            raise QQMediaError(f"QQ {operation}响应格式异常（HTTP {status}）")
        code = data.get("err_code") or data.get("code")
        if not 200 <= status < 300 or code not in (None, 0, "0"):
            number = int(code) if re.fullmatch(r"[1-9][0-9]{0,9}", str(code)) else None
            raise QQMediaError(f"QQ {operation}失败（HTTP {status}）", number)
        return data

    async def post(self, target: str, is_group: bool, payload: dict) -> dict:
        """发送一次单聊或群聊消息；不因超时或断连重复投递。"""
        return await self._request("发送消息", _conversation(target, is_group) + "/messages", payload)

    async def recall(self, target: str, is_group: bool, message_id: str) -> None:
        """撤回指定会话内已确认发送的机器人消息。"""
        if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", message_id):
            raise QQMediaError("QQ 消息 ID 无效")
        path = f"{_conversation(target, is_group)}/messages/{message_id}"
        await self._request("撤回消息", path, method="DELETE")

    @staticmethod
    async def _put(signed_url: str, raw: bytes, mime: str, md5: str) -> None:
        # 保持签名原始编码；独立会话确保不会把机器人鉴权或 Cookie 传给 COS。
        try:
            url = URL(signed_url, encoded=True)
            if url.scheme != "https" or not url.host or url.user is not None:
                raise QQMediaError("QQ 素材上传地址无效")
            async with aiohttp.ClientSession(timeout=_TIMEOUT) as session:
                async with session.put(
                    url, data=raw, headers={"Content-Type": mime}, allow_redirects=False,
                ) as response:
                    if not 200 <= response.status < 300:
                        raise QQMediaError(f"QQ 素材 PUT 失败（HTTP {response.status}）")
                    if response.headers.get("ETag", "").strip('"').lower() != md5:
                        raise QQMediaError("QQ 素材 PUT 的 ETag 缺失或不匹配")
        except QQMediaError:
            raise
        except Exception:
            raise QQMediaError("QQ 素材 PUT 请求失败") from None

    async def _create(self, raw: bytes, fmt: str, digest: str) -> _Entry:
        md5 = hashlib.md5(raw, usedforsecurity=False).hexdigest()
        mime = f"image/{fmt}"
        prepared = await self._request("素材 prepare", "/v2/media-images/prepare", {
            "file_name": f"misaka-{digest}.{fmt}", "file_size": len(raw), "content_type": mime,
            "md5": md5, "sha1": hashlib.sha1(raw, usedforsecurity=False).hexdigest(),
        })
        upload_id = _field(prepared, "upload_id")
        await self._put(_field(prepared, "presigned_url"), raw, mime, md5)
        result = await self._request("素材 complete", "/v2/media-images/complete", {
            "upload_id": upload_id, "md5": md5,
        })
        uri = _field(result, "url")
        image_id = _field(result, "image_id")
        if not re.fullmatch(r"qqbot-media://image/v1/[^\s()]+", uri) or not re.fullmatch(r"[\w-]+", image_id):
            raise QQMediaError("QQ 素材 complete 返回无效引用或图片 ID")
        return _Entry(uri, _expiry(result, _MATERIAL_TTL), image_id)

    async def _remove(self, key: str) -> None:
        # 只删除本实例 complete 取得的 ID；不扫远端列表、不依赖文件名前缀推断所有权。
        image_id = self._materials[key].image_id
        try:
            await self._request("删除素材", f"/v2/media-images/{image_id}/delete", method="DELETE")
        except QQMediaError as exc:
            if exc.code != 40035008:
                raise
        del self._materials[key]

    def invalidate(self, uri: str) -> None:
        """标记平台拒绝的素材引用失效，保留其 ID 供后续安全清理。"""
        for entry in self._materials.values():
            if entry.value == uri:
                entry.expires = 0

    async def material(self, raw: bytes) -> str:
        """按内容复用 Markdown 素材，返回完整的 qqbot-media:// 引用。"""
        fmt = _format(raw, direct=False)
        digest = hashlib.sha256(raw).hexdigest()
        # 同一机器人的素材限额是共享的，串行化淘汰与创建，避免并发超额。
        async with self._material_lock:
            entry = self._materials.get(digest)
            if entry and entry.expires > monotonic():
                self._materials.move_to_end(digest)
                return entry.value
            if entry:
                await self._remove(digest)
            elif len(self._materials) >= _MATERIAL_LIMIT:
                await self._remove(next(iter(self._materials)))
            try:
                created = await self._create(raw, fmt, digest)
            except QQMediaError as exc:
                if exc.code != 40035007 or not self._materials:
                    raise
                await self._remove(next(iter(self._materials)))
                created = await self._create(raw, fmt, digest)
            self._materials[digest] = created
            return created.value

    async def upload(self, raw: bytes, target: str, is_group: bool) -> str:
        """仅上传单聊或群聊图片，按会话隔离并返回可直接透传的 file_info。"""
        fmt = _format(raw, direct=True)
        path = _conversation(target, is_group) + "/files"
        digest = hashlib.sha256(raw).hexdigest()
        key = (path, digest)
        # 固定数量的锁避免按目标无限积累锁对象，同时允许不同目标并发。
        async with self._file_locks[hash(key) % len(self._file_locks)]:
            entry = self._files.get(key)
            if entry and entry.expires > monotonic():
                self._files.move_to_end(key)
                return entry.value
            result = await self._request("图片直传", path, {
                "file_type": 1, "srv_send_msg": False, "file_name": f"{digest}.{fmt}",
                "file_data": base64.b64encode(raw).decode("ascii"),
            })
            info = _field(result, "file_info")
            if "ttl" in result:
                self._files[key] = _Entry(info, _expiry(result, 0))
                self._files.move_to_end(key)
                if len(self._files) > _FILE_LIMIT:
                    self._files.popitem(last=False)
            return info
