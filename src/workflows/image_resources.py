"""图片资源流程：加载来源、编码缓存并生成公开路径。"""

import asyncio
import hashlib
import logging
import re
from pathlib import Path
from typing import Optional, Union
from urllib.parse import unquote, urlparse

from src.services.file_storage_service import CONFIG_DIR, get_file_storage_service
from src.services.image_http_service import fetch_image
from src.services.service_container import get_database_service
from src.utils.misc.image_processing import (
    PUBLIC_THUMBNAIL_WIDTH, THUMBNAIL_FORMAT_WEBP, THUMBNAIL_SUFFIXES, encode_thumbnail,
)

logger = logging.getLogger(__name__)
IMAGE_DIR = CONFIG_DIR / "image"


def _poster_key(url: str) -> str:
    # 使用完整地址，保留图片尺寸、签名等查询参数；不缓存域名配置或令牌。
    return f'poster:w{PUBLIC_THUMBNAIL_WIDTH}:webp:{hashlib.sha256(url.encode()).hexdigest()}'


async def cached_posters(urls: list[str]) -> dict[str, str]:
    """先查源地址到缩略图的索引；本地文件被清理后只补缺失项。"""
    if not urls:
        return {}
    keys = {_poster_key(url): url for url in urls}
    try:
        db = get_database_service()
        async with db.transaction():
            entries = await db.cache.get_json_many(list(keys))
        storage = get_file_storage_service()

        def verify() -> dict[str, str]:
            hits = {}
            for key, name in entries.items():
                if not isinstance(name, str) or not re.fullmatch(rf'w{PUBLIC_THUMBNAIL_WIDTH}_[0-9a-f]{{16}}\.webp', name):
                    continue
                try:
                    path = IMAGE_DIR / name
                    if storage.exists(path) and storage.resource_stat(path).st_size > 0:
                        hits[keys[key]] = f'/data/images/{name}'
                except OSError:
                    continue
            return hits

        return await asyncio.to_thread(verify)
    except Exception:
        logger.warning('海报索引读取失败，按原流程生成', exc_info=True)
        return {}


async def remember_posters(paths: dict[str, str]) -> None:
    """仅保存成功落盘的文件名；一天后重新检查源图是否变化。"""
    if not paths:
        return
    entries = {_poster_key(url): (Path(path).name, 86400) for url, path in paths.items()}
    try:
        db = get_database_service()
        async with db.transaction():
            await db.cache.set_json_many(entries)
    except Exception:
        logger.warning('海报索引写入失败，本次仍使用已生成的图片', exc_info=True)


async def load_image_bytes(
    image_source: Optional[str], max_bytes: int = 10 * 1024 * 1024,
) -> Optional[bytes]:
    """按图片来源协调网络或文件服务，限量读取图片内容。"""
    if not image_source:
        return None
    try:
        storage = get_file_storage_service()
        if image_source.startswith("/data/images/"):
            path = IMAGE_DIR / Path(urlparse(image_source).path).name
            return await storage.read_bytes(path, max_bytes=max_bytes)
        if image_source.startswith("file://"):
            path = Path(unquote(urlparse(image_source).path))
            return await storage.read_bytes(path, max_bytes=max_bytes)
        result = await fetch_image(image_source, max_bytes=max_bytes)
        return result[0] if result else None
    except (OSError, ValueError):
        logger.warning("读取图片失败", exc_info=True)
        return None


async def save_public_thumbnail(
    image_source: Optional[Union[str, bytes]], width: int = PUBLIC_THUMBNAIL_WIDTH,
    fmt: str = THUMBNAIL_FORMAT_WEBP,
) -> Optional[str]:
    """加载图片、复用内容哈希缓存并返回可公开访问的缩略图路径。

    fmt 默认 WebP；不支持 WebP 的调用方传 jpeg，两种格式按后缀分别缓存。
    """
    suffix = THUMBNAIL_SUFFIXES.get(fmt)
    if suffix is None:
        raise ValueError(f"不支持的缩略图格式: {fmt}")
    raw = image_source if isinstance(image_source, bytes) else await load_image_bytes(image_source)
    if not raw:
        return None
    # 通知与检索共用内容缓存；实际原子落盘仍由文件服务负责。
    filename = f"w{width}_{hashlib.sha256(raw).hexdigest()[:16]}{suffix}"
    path = IMAGE_DIR / filename
    storage = get_file_storage_service()
    if not storage.exists(path):
        try:
            data = await asyncio.to_thread(encode_thumbnail, raw, width, fmt)
        except Exception:
            logger.warning("生成缩略图失败", exc_info=True)
            return None
        if not await storage.write_bytes(path, data):
            return None
    return f"/data/images/{filename}"
