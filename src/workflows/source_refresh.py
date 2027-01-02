"""全量刷新编排：只读取已入库分集，不依赖源站分集列表。"""
import logging
from typing import Any, Callable

from src.schemas import ProviderEpisodeInfo
from src.schemas.import_schemas import ImportCounts
from src.utils.parsing.filename_parser import format_episode_ranges
from src.services.service_container import get_database_service
from src.utils.diagnostics.task_exceptions import DanmakuLocked, TaskFailed
from src.workflows.danmaku_import import save_danmaku_for_episode
from src.workflows.episode_download import iter_episode_comments
from src.workflows.episode_refresh import update_empty_refresh_time

logger = logging.getLogger(__name__)


async def refresh_stored_source(
    source_id: int, manager: Any, rate_limiter: Any,
    progress_callback: Callable, config_service: Any,
) -> tuple[str, dict]:
    """刷新已有源的全部分集，保持空响应和弹幕未增加时的原有策略。"""
    db = get_database_service()
    async with db.transaction():
        source = await db.source.get_anime_source_info(source_id)
    if not source:
        raise ValueError(f"找不到源ID {source_id} 的信息。")
    provider = source["providerName"]
    await progress_callback(5, "正在获取已存储的分集列表...")
    async with db.transaction():
        stored = await db.episode.get_all(source_id=source_id)
        total = len(stored)
        # 在事务内冻结字段，下载阶段不依赖已脱离会话的 ORM 对象。
        episodes = [
            (ep.id, ep.episodeIndex, ep.providerEpisodeId, ep.title, ep.sourceUrl)
            for ep in stored if not ep.danmakuLocked
        ]
    if not total:
        raise TaskFailed("刷新失败：该源没有已存储的分集。请先导入分集。")
    counts = ImportCounts()
    # 全锁源是正常跳过，即便对应源已停用也不必获取抓取器。
    counts.locked_skipped_count = total - len(episodes)
    scraper = manager.get_scraper(provider) if episodes else None
    added_total = 0
    # 同一集号可对应多条记录，失败按实际处理条目累计，不按集号去重。
    succeeded, skipped, failures = [], [], []
    # 路径和入库编号按原始位置关联，不能用可能重复的集号反查。
    requests = [ProviderEpisodeInfo(provider=provider, episodeIndex=index, title=title or f'第{index}集',
                                    episodeId=provider_id or '', url=url or '')
                for _, index, provider_id, title, url in episodes]
    async for position, comments in iter_episode_comments(
        scraper, requests, rate_limiter, progress_callback, wait_all_limits=True, force_refresh=True,
    ):
        episode_id, index, *_ = episodes[position]
        try:
            if isinstance(comments, Exception):
                raise comments
            if not comments:
                await update_empty_refresh_time(episode_id)
                skipped.append(index)
                continue
            counts.comment_count += len(comments)
            added = await save_danmaku_for_episode(
                episode_id, comments, config_service, update_fetch_time_on_skip=True, counts=counts,
            )
            if added > 0:
                added_total += added
                succeeded.append(index)
            else:
                skipped.append(index)
        except DanmakuLocked:
            counts.locked_skipped_count += 1
        except Exception as exc:
            logger.error("分集 %s (第%s集) 刷新失败: %s", episode_id, index, exc, exc_info=True)
            text = str(exc)
            failures.append((index, text[:50] + "..." if len(text) > 50 else text))
        finally:
            # 不把上一批最后一集的结果带入下一批网络等待。
            del comments
    await progress_callback(98, "正在生成刷新报告...")
    comment_part = f"共获取 {added_total} 条弹幕" if added_total else "暂无新弹幕"
    outcome = "失败" if len(failures) == total else "完成"
    message = f"全量刷新{outcome}，处理了 {total} 个分集，{comment_part}。"
    if succeeded:
        message += f"\n成功刷新: {len(succeeded)} 集"
    if skipped:
        message += f"\n跳过(弹幕未增加): {len(skipped)} 集"
    if counts.locked_skipped_count:
        message += f"\n锁定跳过: {counts.locked_skipped_count} 集"
    if failures:
        details = [f"第{index}集: {text}" for index, text in sorted(failures)]
        message += f"\n失败 {len(failures)} 集:\n" + "\n".join(details[:10])
        if len(details) > 10:
            message += f"\n... 还有 {len(details) - 10} 条失败记录"
    # 只发布成功刷新的集号，跳过与失败不能冒充成功。
    counts.episode_range = format_episode_ranges(succeeded, separator=",")
    return message, {
        **counts.model_dump(), "success_count": len(succeeded),
        "failed_count": len(failures), "skipped_count": len(skipped) + counts.locked_skipped_count,
    }
