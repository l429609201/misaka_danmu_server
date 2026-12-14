"""安装向导使用的临时连接，不更改运行中的连接池。"""
import asyncio
from urllib.parse import urlsplit

from redis.asyncio import Redis

from src.services.database_service import DatabaseService

probe_database = DatabaseService.probe_setup


async def probe_redis(url: str) -> None:
    """限制为 Redis 网络连接，检测完成后立即释放。"""
    parsed = urlsplit(url)
    if parsed.scheme not in {'redis', 'rediss'} or not parsed.hostname:
        raise ValueError('Redis 地址无效')
    async with asyncio.timeout(8):
        async with Redis.from_url(url, socket_connect_timeout=4, socket_timeout=4) as client:
            if not await client.ping():
                raise ValueError('Redis 无响应')
