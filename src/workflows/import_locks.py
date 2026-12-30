"""导入预检：按目标来源和实际入库集号排除锁定分集。"""
import logging
from typing import Any

from src.schemas.import_schemas import ImportCounts
from src.services.service_container import get_database_service
from src.utils.diagnostics.task_exceptions import TaskSuccess
from src.utils.parsing.filename_parser import format_episode_ranges
from src.workflows.danmaku_import import import_titles_match

logger = logging.getLogger(__name__)


async def find_import_source(
    provider: str, media_id: str, title: str, season: int | None,
    recognition: Any, preassigned_anime_id: int | None = None,
) -> int | None:
    """只读预判将复用的来源，避免其他季度或同一占位 ID 的作品误触发跳过。"""
    db = get_database_service()
    if preassigned_anime_id:
        async with db.transaction():
            sources = await db.source.get_sources_by_anime(preassigned_anime_id)
            return next((s.id for s in sources if s.providerName == provider and s.mediaId == media_id), None)
    if recognition:
        title, season, *_ = await recognition.apply_storage_postprocessing(title, season, provider)
    async with db.transaction():
        identity = await db.anime.find_import_identity(provider=provider, media_id=media_id, season=season)
    if identity and import_titles_match(title, identity['title']):
        return identity['source_id']
    return None


async def filter_import_episodes(
    episodes: list[Any], source_id: int | None, counts: ImportCounts, *,
    title: str = '', recognition: Any = None, edited: bool = False, selected: bool = False,
) -> list[Any]:
    """首集验证前批量筛选；编辑导入跳过已有集，整季选择优先验证缺集。"""
    if source_id is None:
        return episodes
    db = get_database_service()
    async with db.transaction():
        # 常规追更通常只请求一集，未锁定时无需加载整个来源的分集记录。
        if not (selected or edited) and not await db.episode.get_locked_indices(source_id):
            return episodes
        stored = await db.source.get_episodes_for_source(source_id)
        locked = {ep.episodeIndex for ep in stored if ep.danmakuLocked}
        locked_ids = {ep.providerEpisodeId for ep in stored if ep.danmakuLocked and ep.providerEpisodeId}
        existing = {ep.episodeIndex for ep in stored if ep.danmakuFilePath and (ep.commentCount or 0) > 0}
    pending, present, protected = [], [], []
    for episode in episodes:
        index = episode.episodeIndex
        if recognition and title:
            *_, converted = await recognition.apply_storage_postprocessing(title, episode=index)
            if converted is not None:
                index = converted
        # 源站改号后保存层仍会优先按源站 ID 复用记录；占位 ID 不代表真实身份。
        if index in locked or (episode.episodeId != 'custom_xml' and episode.episodeId in locked_ids):
            protected.append(index)
        elif (edited or selected) and index in existing:
            present.append(episode)
        else:
            pending.append(episode)
    counts.locked_skipped_count += len(protected)
    if not pending:
        reasons = []
        if protected:
            reasons.append(f'已锁定 {len(protected)} 集')
        if present:
            reasons.append(f'已有弹幕 {len(present)} 集')
        raise TaskSuccess('导入完成，全部跳过：' + '，'.join(reasons) + '。',
                          result={**counts.model_dump(), 'skipped': True, 'skipped_count': len(episodes),
                                  'success_count': 0, 'failed_count': 0})
    if protected:
        logger.info('来源 %s 跳过锁定集：%s', source_id, format_episode_ranges(protected))
    return pending if edited else pending + present
