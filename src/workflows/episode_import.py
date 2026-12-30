"""逐集导入编排：协调下载、识别词偏移和弹幕保存。"""
import logging
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.rate_limiter import RateLimiter
from src.schemas.import_schemas import DanmakuEpisodeCreate, ImportCounts
from src.utils.diagnostics.error_message import extract_short_error_message
from src.utils.diagnostics.task_exceptions import DanmakuLocked
from src.utils.parsing.filename_parser import format_episode_ranges
from src.workflows.danmaku_import import save_danmaku_for_episode
from src.workflows.episode_download import iter_episode_comments

logger = logging.getLogger(__name__)


async def import_episodes_iteratively(
    scraper: Any, rate_limiter: RateLimiter,
    progress_callback: Callable, episodes: List, anime_id: int, source_id: int,
    first_episode_comments: Optional[List] = None, config_service: Any = None,
    is_single_episode: bool = False, smart_refresh: bool = False,
    is_fallback: bool = False, fallback_type: Optional[str] = None,
    title_recognition_manager: Any = None, anime_title: Optional[str] = None,
    only_missing: bool = False, counts: Optional[ImportCounts] = None,
) -> Tuple[int, List[int], List[int], int, Dict[int, str]]:
    """下载并逐集保存，保持首集复用、流控等待和部分成功统计语义。"""
    # 保存流程自持事务，不接收或借用任务会话。
    domains = getattr(scraper, 'handled_domains', [])
    chat_server = domains[0] if domains else None
    total_added = 0
    successful: List[int] = []
    skipped: List[int] = []
    failures: Dict[int, str] = {}
    failed_count = 0

    async def save_episode(episode: Any, comments: Optional[List]) -> None:
        nonlocal total_added, failed_count
        if counts is not None:
            counts.comment_count += len(comments or [])
        if not comments:
            failed_count += 1
            failures[episode.episodeIndex] = "获取弹幕失败" if comments is None else "获取弹幕为空"
            logger.warning(f"分集 '{episode.title}' {failures[episode.episodeIndex]}，不创建分集记录")
            return
        try:
            stored_index = episode.episodeIndex
            if title_recognition_manager and anime_title:
                _, _, _, _, converted = await title_recognition_manager.apply_storage_postprocessing(
                    anime_title, episode=episode.episodeIndex,
                )
                if converted is not None and converted != stored_index:
                    logger.info(f"部分集数偏移: '{anime_title}' 第{stored_index}集 => 第{converted}集")
                    stored_index = converted
            added = await save_danmaku_for_episode(
                episode_id=None, comments=comments, config_service=config_service,
                chat_server=chat_server, counts=counts,
                create_episode=DanmakuEpisodeCreate(
                    anime_id=anime_id, source_id=source_id, episode_index=stored_index,
                    title=episode.title, url=episode.url,
                    provider_episode_id=episode.episodeId, update_existing_title=False,
                    skip_existing=only_missing,
                ),
                # 补缺不能覆盖并发任务刚收录的集，普通导入仍按数量判断更新。
                import_if_increased=not only_missing,
            )
            if added == 0:
                skipped.append(stored_index)
                return
            total_added += added
            successful.append(stored_index)
            logger.info(f"分集 '{episode.title}' 写入 {added} 条弹幕并已提交")
        except DanmakuLocked as exc:
            # 预检后仍可能被锁定，不能将用户主动保护的分集计为下载失败。
            if counts is not None:
                counts.locked_skipped_count += 1
            logger.info('分集 %s 已锁定，跳过导入', exc.episode_id)
        except Exception as exc:
            failed_count += 1
            failures[episode.episodeIndex] = f"写入数据库失败: {extract_short_error_message(exc)}"
            logger.error(f"分集 '{episode.title}' 写入数据库失败: {exc}", exc_info=True)

    # 验证首集先提交，后续最多五集同时获取，写入仍按列表顺序逐集提交。
    stream = iter_episode_comments(
        scraper, episodes, rate_limiter, progress_callback, first_episode_comments, is_fallback, fallback_type,
    )
    del first_episode_comments
    async for i, result in stream:
        episode = episodes[i]
        if isinstance(result, Exception):
            failed_count += 1
            if isinstance(result, RuntimeError):
                prefix = "配置错误" if "配置验证失败" in str(result) else "运行时错误"
                failures[episode.episodeIndex] = f"{prefix}: {result}"
            else:
                failures[episode.episodeIndex] = extract_short_error_message(result)
            logger.error("处理分集 %s 时发生错误: %s", episode.title, result)
            del result
            continue
        await save_episode(episode, result)
        del result
    if counts is not None:
        counts.episode_range = format_episode_ranges(successful, separator=",")
    return total_added, successful, skipped, failed_count, failures
