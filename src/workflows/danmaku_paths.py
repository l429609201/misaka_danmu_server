"""弹幕路径引用编排：调用方必须持有文件变更锁，写入查询复用当前事务。"""

import asyncio
import logging
from pathlib import Path
from typing import List, Optional, Tuple

from src.services.danmaku_path_cache import PathReferenceSnapshot, build_path_snapshot
from src.services.file_storage_service import get_file_storage_service
from src.services.service_container import get_database_service

logger = logging.getLogger(__name__)


async def _read_reference_rows() -> Tuple[List[Tuple[int, str]], List[str]]:
    """读取当前事务内的全部路径引用原始行。"""
    db = get_database_service()
    episodes = await db.episode.get_danmaku_path_references()
    local_paths = await db.local_danmaku.get_file_path_references()
    return episodes, local_paths


async def _build_snapshot(
    episodes: List[Tuple[int, str]], local_paths: List[str],
) -> PathReferenceSnapshot:
    """路径解析与 inode 收集放在线程池，避免阻塞事件循环。"""
    fs = get_file_storage_service()
    return await asyncio.to_thread(build_path_snapshot, fs, episodes, local_paths)


async def _get_reference_snapshot() -> PathReferenceSnapshot:
    episodes, local_paths = await _read_reference_rows()
    return await _build_snapshot(episodes, local_paths)


async def get_referenced_paths(exclude_episode_id: Optional[int] = None) -> list[Path]:
    """在调用方事务内获取引用路径，解析不明时拒绝冒险修改文件。"""
    snapshot = await _get_reference_snapshot()
    return snapshot.canonical_paths(exclude_episode_id)


async def is_path_referenced(path: Path) -> bool:
    """判断给定路径是否仍被任一分集或本地弹幕引用（含硬链接/路径别名）。"""
    snapshot = await _get_reference_snapshot()
    snapshot.validate()
    return snapshot.collides(get_file_storage_service().canonical_path(path))


async def select_write_path(path: Path, episode_id: int) -> Path:
    """持锁选择当前分集的写入目标，共享目标写时分离，缺失文件引用同样保护。"""
    fs = get_file_storage_service()
    snapshot = await _get_reference_snapshot()
    snapshot.validate(episode_id)
    path = fs.canonical_path(path)
    if not snapshot.collides(path, episode_id):
        return path
    # 既检查物理占用，也检查数据库中的缺失文件引用，避免抢占其他分集路径。
    index = 0
    while True:
        suffix = f"_{index}" if index else ""
        candidate = path.with_name(f"{path.stem}_episode_{episode_id}{suffix}{path.suffix}")
        if not fs.path_occupied(candidate) and not snapshot.collides(
            fs.canonical_path(candidate), episode_id,
        ):
            logger.info("共享弹幕文件写时分离：%s → %s", path, candidate)
            return candidate
        index += 1


async def cleanup_unreferenced_paths(paths: set[Path]) -> None:
    """持锁在提交后重新查询，只清理零引用文件；无法判断时保留文件。"""
    if not paths:
        return
    db = get_database_service()
    fs = get_file_storage_service()
    try:
        # 事务只包围重新读取引用；路径解析和 inode 收集在线程池中完成。
        async with db.transaction():
            episodes, local_paths = await _read_reference_rows()
        snapshot = await _build_snapshot(episodes, local_paths)
        snapshot.validate()
    except Exception:
        logger.exception("已提交，但共享引用查询失败，保留全部旧弹幕文件")
        return
    for path in paths:
        try:
            if snapshot.collides(fs.canonical_path(path)):
                logger.info("旧弹幕文件仍有引用，保留：%s", path)
                continue
            if fs.exists(path) and not await fs.delete_file(path):
                logger.warning("已提交，旧弹幕文件清理失败：%s", path)
        except Exception:
            logger.exception("已提交，旧弹幕路径身份判断或清理失败，保留待核查：%s", path)
