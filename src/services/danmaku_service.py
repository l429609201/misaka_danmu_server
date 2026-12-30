"""弹幕只读服务：通过统一数据库入口定位文件并读取缓存。"""

import logging
from typing import List, Dict, Any, Optional

from src.services.database_service import DatabaseService
from src.services.service_container import get_database_service
from src.services.cache_service import get_cache_service
from src.services.file_storage_service import get_file_storage_service
from src.services.rust_acceleration_service import get_rust_acceleration_service

logger = logging.getLogger(__name__)


class DanmakuService:
    """只提供弹幕读取；保存和删除由上层调用既有弹幕 Workflow。"""

    def __init__(self, database_service: Optional[DatabaseService] = None) -> None:
        """注入数据库服务，不接收 Session 或自行实例化仓储。"""
        self._database_service = database_service

    async def fetch_comments(self, episode_id: int, *, file_path: str | None = None) -> List[Dict[str, Any]]:
        """批量查询过路径时在事务外读取；未传路径时仍使用调用方事务。"""
        cache_key = f"fetch_comments_{episode_id}"
        cache = None
        try:
            cache = get_cache_service()
            cached = await cache.get(key=cache_key, region="default")
            if cached is not None:
                return cached
        except Exception:
            pass

        if file_path is None:
            db = self._database_service or get_database_service()
            episode = await db.episode.get_by_id(episode_id)
            file_path = episode.danmakuFilePath if episode else None
        if not file_path:
            return []
        try:
            fs = get_file_storage_service()
            absolute_path = fs.resolve_fs_path(file_path)
            if not absolute_path:
                return []
            xml_content = await fs.read_text(absolute_path)
            if xml_content is None:
                return []
            result = await get_rust_acceleration_service().execute_async('danmaku.parse_xml', xml_content)
            if cache is not None:
                try:
                    await cache.set(key=cache_key, value=result, ttl=300, region="default")
                except Exception:
                    pass
            return result
        except Exception as exc:
            logger.error("读取或解析弹幕文件失败: %s。错误: %s", file_path, exc, exc_info=True)
            return []
