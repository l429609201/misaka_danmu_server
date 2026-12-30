"""弹幕路径引用编排：写入复用当前事务，清理只使用提交后的新引用。"""

import asyncio
import logging
from pathlib import Path

from src.services.database_service import DatabaseService
from src.services.file_storage_service import get_file_storage_service
from src.services.service_container import get_database_service

logger = logging.getLogger(__name__)
ReferenceRows = tuple[dict[int, str], list[str]]


async def read_reference_rows(db: DatabaseService) -> ReferenceRows:
    """调用方持锁并声明事务；只复用原始引用，不缓存可能被外部改动的文件身份。"""
    episodes = await db.episode.get_danmaku_path_references()
    local = await db.local_danmaku.get_file_path_references()
    return dict(episodes), local


async def select_write_path(path: Path, episode_id: int, rows: ReferenceRows | None = None) -> Path:
    """当前分集以外的引用必须受保护，包括物理文件缺失的路径。"""
    if rows is None:
        rows = await read_reference_rows(get_database_service())
    target = await get_file_storage_service().select_danmaku_target(path, episode_id, *rows)
    if target.name != path.name:
        logger.info('弹幕写入目标已调整：%s → %s', path, target)
    return target


async def unreferenced_after_commit(db: DatabaseService, paths: set[Path]) -> set[Path]:
    """持变更锁重新读取已提交引用，结束读事务后再执行文件系统检查。"""
    async with db.transaction():
        rows = await read_reference_rows(db)
    return await get_file_storage_service().unreferenced_danmaku(paths, *rows)


async def cleanup_unreferenced_paths(paths: set[Path]) -> None:
    """持锁在提交后重新查询，只清理零引用文件；无法判断时保留文件。"""
    if not paths:
        return
    fs = get_file_storage_service()
    try:
        removable = await unreferenced_after_commit(get_database_service(), paths)
    except Exception:
        logger.exception('已提交，但共享引用核查失败，保留全部旧弹幕文件')
        return
    for path in removable:
        try:
            if await asyncio.to_thread(fs.exists, path) and not await fs.delete_file(path):
                logger.warning('已提交，旧弹幕文件清理失败：%s', path)
        except Exception:
            logger.exception('已提交，旧弹幕清理失败，保留待核查：%s', path)
