"""
匹配后备流程 - Workflow 层实现

职责：处理匹配后备场景的弹幕下载
- 虚拟 episodeId 解析（25000000000000+）
- fallback_info 缓存查询
- DB 兜底逻辑（从数据库重建后备信息）
- 分集信息获取和验证
- Anime/Source/Episode 条目创建
- 弹幕下载任务提交
- 整部剧缓存管理
- 整季缓存写入
"""

import logging
import asyncio
from typing import Optional, Dict, Any
from weakref import WeakValueDictionary

from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Request

from src.schemas.media_types import is_movie_type
from src.schemas.import_schemas import DanmakuEpisodeCreate
from src.schemas.dandan import CommentResponse as DandanCommentResponse
# 后备编排使用全局配置入口，不依赖请求级配置注入。
from src.services.config_service import get_config_service
from src.services.service_container import (
    get_database_service,
    get_task_manager,
    get_scraper_manager,
    get_rate_limiter,
)
# 复用编排层缓存辅助函数，保留现有缓存键拼接和序列化契约。
from src.workflows.dandan.helpers import get_db_cache, set_db_cache, delete_db_cache
from src.schemas.dandan.constants import (
    FALLBACK_SEARCH_CACHE_PREFIX,
    COMMENTS_FETCH_CACHE_PREFIX,
    COMMENTS_FETCH_CACHE_TTL,
)
from src.services.performance_service import TaskProfiler
from src.schemas.performance import FLOW_FALLBACK_MATCH
# 从零依赖异常模块导入，避免旧任务管理器路径及额外依赖链。
from src.utils.diagnostics.task_exceptions import DanmakuLocked, TaskFailed, TaskSuccess
from src.utils.diagnostics import telemetry
from src.utils.danmaku.progress import progress_range
from src.services.danmaku_service import DanmakuService
from src.workflows.danmaku_import import save_danmaku_for_episode
from src.workflows.comments.output_flow import apply_output_config
from src.workflows.match.cache import locked_episode_id, locked_skip_result, read_locked_comments

from src.workflows.fallback_episodes import get_fallback_episodes

logger = logging.getLogger(__name__)
_creation_locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()


async def pending_download_response(episode_id: int) -> Optional[DandanCommentResponse]:
    """并发等待者仅在任务仍活跃时返回可轮询的编号。"""
    db = get_database_service()
    async with db.transaction():
        task = await db.task.find_recent_task_by_unique_key(f'match_fallback_comments_{episode_id}', 1)
        if task and task.status in {'排队中', '运行中', '已暂停'}:
            telemetry.record('fallback', lookupKind='comments', joined=True, joinedTaskId=task.taskId,
                             triggerReason='already_running')
            return DandanCommentResponse(count=0, comments=[], status='pending', taskId=task.taskId, episodeId=episode_id)
    return None


async def handle_match_fallback_comments(
    episodeId: int,
    token: str,
    session: Optional[AsyncSession],
    request: Request,
    async_mode: bool = False,
    chConvert: int = 0,
) -> Optional[DandanCommentResponse]:
    """
    匹配后备流程：处理虚拟 episodeId 的弹幕下载

    流程：
    1. 解析虚拟 episodeId（25000000000000+）
    2. 查询 fallback_info 缓存（或从数据库重建）
    3. 获取分集信息并验证
    4. 创建 Anime/Source/Episode 条目
    5. 提交弹幕下载任务
    6. 等待下载完成或超时返回

    :param episodeId: 虚拟集数ID
    :param token: 用户token
    :param session: 数据库会话
    :param request: FastAPI 请求对象（用于获取 session_factory）
    :param async_mode: 是否异步模式
    :return: 弹幕响应或None
    """
    # 后备信息只读取调用方会话；建库交给下载任务，避免等待时持有写锁。
    db = get_database_service()
    scraper_manager = get_scraper_manager()
    task_manager = get_task_manager()
    rate_limiter = get_rate_limiter()
    config_service = get_config_service()

    # 后备路径性能统计
    _fallback_profiler: Optional[TaskProfiler] = None

    # 步骤1：解析虚拟 episodeId
    if episodeId < 25000000000000:
        # 不是匹配后备的 episodeId
        return None

    # 提取 anime_id, source_order, episode_number
    temp_id = episodeId - 25000000000000
    anime_id_part = temp_id // 1000000
    temp_id = temp_id % 1000000
    source_order_part = temp_id // 10000
    episode_number = temp_id % 10000

    logger.info(f"解析虚拟episodeId: {episodeId} → anime_id={anime_id_part}, source_order={source_order_part}, episode={episode_number}")

    # 步骤2：查询 fallback_info 缓存
    fallback_info = await _get_fallback_info(
        session, episodeId, anime_id_part, source_order_part, episode_number, db
    )

    if not fallback_info:
        logger.warning(f"无法获取 fallback_info，跳过匹配后备流程: episodeId={episodeId}")
        return None

    # 步骤3：开始匹配后备流程
    _fallback_profiler = TaskProfiler(FLOW_FALLBACK_MATCH)
    logger.info(f"检测到匹配后备的episodeId: {episodeId}, 集数: {episode_number}")

    # 从缓存中提取信息
    real_anime_id = fallback_info["real_anime_id"]
    provider = fallback_info["provider"]
    mediaId = fallback_info["mediaId"]
    final_title = fallback_info["final_title"]
    display_title = fallback_info.get("original_title") or final_title
    final_season = fallback_info["final_season"]
    media_type = fallback_info["media_type"]
    imageUrl = fallback_info.get("imageUrl")
    year = fallback_info.get("year")

    # 步骤4：获取分集信息
    logger.info(f"开始获取分集信息: provider={provider}, mediaId={mediaId}, episode_number={episode_number}")

    scraper = scraper_manager.get_scraper(provider)
    # 虚拟编号可能指向另一真实编号；锁定优先于短期缓存和源站分集解析。
    locked_id = await locked_episode_id(real_anime_id, provider, mediaId, episode_number)
    if locked_id is not None:
        stored = await read_locked_comments(locked_id, episodeId)
        processed = await apply_output_config(
            stored, config_service, chConvert, fire_threshold=scraper.likes_fire_threshold if scraper else 1000,
        ) if stored else []
        return DandanCommentResponse(count=len(processed), comments=processed)
    if not scraper:
        logger.error(f"无法获取 scraper: provider={provider}")
        return None

    # 只有已提交的下载才会发布该缓存；重复请求无需再解析源站分集。
    cached = await get_db_cache(session, COMMENTS_FETCH_CACHE_PREFIX, f'comments_{episodeId}')
    telemetry.record('cache', lookupKind='comments', region='default', cacheLayer='dandan',
                     provider=provider, hit=bool(cached))
    if cached:
        processed = await apply_output_config(cached, config_service, chConvert, fire_threshold=scraper.likes_fire_threshold)
        return DandanCommentResponse(count=len(processed), comments=processed)

    try:
        episodes_list = await get_fallback_episodes(scraper_manager, provider, mediaId, db_media_type=media_type)
        if not episodes_list:
            logger.error(f"无法获取分集列表")
            return None

        # 播放器集号用于入库，下载则使用匹配时实际验证过的源站集号。
        source_episode_number = fallback_info.get("source_episode_number", episode_number)
        target_episode = None
        for ep in episodes_list:
            if ep.episodeIndex == source_episode_number:
                target_episode = ep
                break

        if not target_episode:
            logger.error(f"分集列表中未找到源站第{source_episode_number}集（共{len(episodes_list)}条记录）")
            return None

        provider_episode_id = target_episode.episodeId
        episode_title = target_episode.title
        episode_url = target_episode.url

        logger.info(f"获取到分集信息: title='{episode_title}', provider_episode_id='{provider_episode_id}'")

    except Exception as e:
        logger.error(f"获取分集信息失败: {e}", exc_info=True)
        return None

    # 作品和源由下载任务创建，主请求不得持有写锁等待下载任务。
    task_unique_key = f"match_fallback_comments_{episodeId}"
    async with db.transaction(session=session):
        recent_task = await db.task.find_recent_task_by_unique_key(task_unique_key, 1)
    existing_task = (
        recent_task
        if recent_task and recent_task.status in {'排队中', '运行中', '已暂停'}
        else None
    )

    if existing_task:
        telemetry.record('fallback', lookupKind='comments', provider=provider, joined=True,
                         joinedTaskId=existing_task.taskId, triggerReason='already_running')
        logger.info(f"弹幕下载任务正在执行: {task_unique_key}，等待任务完成...")
        # 等待最多30秒，检查缓存中是否有结果
        cache_key = f"comments_{episodeId}"
        for _ in range(30):
            await asyncio.sleep(1)
            cached_comments = await get_db_cache(None, COMMENTS_FETCH_CACHE_PREFIX, cache_key)
            if cached_comments:
                logger.info(f"从缓存中获取到弹幕数据，共 {len(cached_comments)} 条")
                # 命中缓存时直接返回实际弹幕，避免成功下载仍输出空列表。
                processed = await apply_output_config(
                    cached_comments, config_service, chConvert,
                    fire_threshold=scraper.likes_fire_threshold,
                )
                return DandanCommentResponse(count=len(processed), comments=processed)
            # 失败、取消或过期后停止无效等待，不让客户端空等满 30 秒。
            async with db.transaction():
                latest = await db.task.get_task_by_id(existing_task.taskId)
            if not latest or latest['status'] not in {'排队中', '运行中', '已暂停'}:
                break

        if async_mode:
            # 旧任务可能已在等待期间失败，不能继续让客户端轮询已结束的任务。
            async with db.transaction():
                latest = await db.task.get_task_by_id(existing_task.taskId)
            if latest and latest["status"] in {'排队中', '运行中', '已暂停'}:
                return DandanCommentResponse(
                    count=0, comments=[], status="pending", taskId=existing_task.taskId,
                )
        return DandanCommentResponse(count=0, comments=[])

    # 步骤7：提交弹幕下载任务
    telemetry.record('fallback', lookupKind='comments', provider=provider, triggerReason='cache_miss')
    comments_data = await _submit_download_task(
        episodeId=episodeId,
        real_anime_id=real_anime_id,
        provider=provider,
        mediaId=mediaId,
        episode_number=episode_number,
        episode_title=episode_title,
        episode_url=episode_url,
        provider_episode_id=provider_episode_id,
        final_title=final_title,
        display_title=display_title,
        final_season=final_season,
        media_type=media_type,
        imageUrl=imageUrl,
        year=year,
        episodes_list=episodes_list,
        allow_season_cache=fallback_info.get("allow_season_cache", True) and source_episode_number == episode_number,
        scraper=scraper,
        rate_limiter=rate_limiter,
        config_service=config_service,
        task_manager=task_manager,
        task_unique_key=task_unique_key,
        session=session,
        request=request,
        async_mode=async_mode,
    )

    # 写入性能统计
    if _fallback_profiler is not None:
        _fallback_profiler.record_step("全流程", _fallback_profiler.total_duration_ms)
        await _fallback_profiler.flush(session, session_factory=request.app.state.db_session_factory)

    # 超时只返回实际提交的任务编号，不能把编号当作弹幕列表处理。
    if isinstance(comments_data, str):
        if async_mode:
            return DandanCommentResponse(count=0, comments=[], status='pending', taskId=comments_data, episodeId=episodeId)
        return DandanCommentResponse(count=0, comments=[])
    if comments_data:
        # 主流程直接返回本响应，必须携带实际弹幕，不能返回空占位响应。
        processed = await apply_output_config(
            comments_data, config_service, chConvert,
            fire_threshold=scraper.likes_fire_threshold,
        )
        return DandanCommentResponse(count=len(processed), comments=processed)

    return DandanCommentResponse(count=0, comments=[])



async def _get_fallback_info(
    session: Optional[AsyncSession],
    episodeId: int,
    anime_id_part: int,
    source_order_part: int,
    episode_number: int,
    db
) -> Optional[Dict[str, Any]]:
    """
    获取 fallback_info 缓存

    单集可能带有源站集号修正，优先于整剧默认映射。
    """
    virtual_anime_base = 25000000000000 + anime_id_part * 1000000 + source_order_part * 10000
    fallback_info = await get_db_cache(session, FALLBACK_SEARCH_CACHE_PREFIX, f"fallback_episode_{episodeId}")
    if not fallback_info:
        fallback_info = await get_db_cache(session, "", f"fallback_episode_{virtual_anime_base}")

    # 3. DB 兜底：从数据库重建
    if not fallback_info:
        try:
            # 借用外部会话，确保仓储代理在有效上下文内访问。
            async with db.transaction(session=session):
                db_anime = await db.anime.get_by_id(anime_id_part)
                db_sources = await db.source.get_sources_by_anime(anime_id_part, order_by_priority=True)
            db_src = next((s for s in db_sources if s.sourceOrder == source_order_part), None)

            if db_anime and db_src:
                fallback_info = {
                    "real_anime_id": anime_id_part,
                    "provider": db_src.providerName,
                    "mediaId": db_src.mediaId,
                    "final_title": db_anime.title,
                    "original_title": db_anime.title,
                    "final_season": db_anime.season,
                    "media_type": db_anime.type,
                    "imageUrl": db_anime.imageUrl,
                    "year": db_anime.year,
                }
                logger.info(
                    f"[DB兜底] 缓存缺失，从数据库重建后备信息: anime_id={anime_id_part}, "
                    f"provider={db_src.providerName}, mediaId={db_src.mediaId}, 集号={episode_number}"
                )
            else:
                logger.debug(
                    f"[DB兜底] 未找到可重建的作品/源 (anime_id={anime_id_part}, "
                    f"source_order={source_order_part})"
                )
        except Exception as e:
            logger.warning(f"[DB兜底] 从数据库重建后备信息失败: {e}")

    return fallback_info


async def _submit_download_task(
    episodeId: int,
    real_anime_id: int,
    provider: str,
    mediaId: str,
    episode_number: int,
    episode_title: str,
    episode_url: str,
    provider_episode_id: str,
    final_title: str,
    display_title: str,
    final_season: int,
    media_type: str,
    imageUrl: Optional[str],
    year: Optional[int],
    episodes_list: list,
    scraper,
    rate_limiter,
    config_service,
    task_manager,
    task_unique_key: str,
    session: Optional[AsyncSession],
    request: Request,
    async_mode: bool,
    allow_season_cache: bool = True,
) -> list | str:
    """
    提交弹幕下载任务

    :return: 已结束时返回弹幕列表（可为空），超时返回用于轮询的任务编号。
    """
    # 保存变量到闭包（避免闭包问题）
    current_scraper = scraper
    current_provider_episode_id = provider_episode_id
    current_provider = provider
    current_real_anime_id = real_anime_id
    current_mediaId = mediaId
    current_episode_number = episode_number
    current_episode_title = episode_title
    current_episode_url = episode_url
    current_episodeId = episodeId
    current_fallback_episode_cache_key = f"fallback_episode_{episodeId}"
    current_rate_limiter = rate_limiter
    current_final_title = final_title
    current_display_title = display_title
    current_final_season = final_season
    current_media_type = media_type
    current_imageUrl = imageUrl
    current_year = year
    current_episodes_list = episodes_list
    # 只有保存成功的真实分集才能用来回读弹幕，虚拟编号不保证与其相同。
    saved_episode_id: Optional[int] = None
    locked_comments: list[dict] | None = None

    async def download_match_fallback_comments_task(task_session, progress_callback):
        """匹配后备弹幕下载任务"""
        nonlocal saved_episode_id, locked_comments
        # 自持事务只覆盖建库阶段，下载和文件保存不占用该事务。
        task_db = get_database_service()

        try:
            await progress_callback(10, "开始下载弹幕...")

            # 与预下载共用后备队列，出队时复查真实来源，避免再次占额下载。
            async with task_db.transaction():
                source = await task_db.source.get_by_provider_and_media(
                    current_real_anime_id, current_provider, current_mediaId,
                )
                existing = await task_db.episode.get_by_source_and_index(source.id, current_episode_number) if source else None
                locked_id = existing.id if existing and existing.danmakuLocked else None
                reusable = (existing.id, existing.danmakuFilePath) if (
                    existing and existing.commentCount and existing.danmakuFilePath
                    and existing.providerEpisodeId == current_provider_episode_id
                ) else None
            if locked_id is not None:
                raise DanmakuLocked(locked_id)
            if reusable:
                stored = await DanmakuService(task_db).fetch_comments(reusable[0], file_path=reusable[1])
                if stored:
                    telemetry.record('fallback', lookupKind='comments', provider=current_provider,
                                     triggerReason='already_saved', episode=current_episode_number,
                                     animeId=current_real_anime_id)
                    saved_episode_id = reusable[0]
                    await set_db_cache(None, COMMENTS_FETCH_CACHE_PREFIX, f'comments_{current_episodeId}', stored, COMMENTS_FETCH_CACHE_TTL)
                    raise TaskSuccess('同源分集已有弹幕，复用入库结果', result={'skipped': True})

            # 检查流控
            await current_rate_limiter.check_fallback("match", current_provider)

            # 下载弹幕
            actual_episode_id = current_provider_episode_id
            if actual_episode_id and actual_episode_id.startswith("http"):
                try:
                    parsed_id = await current_scraper.get_id_from_url(actual_episode_id)
                    if parsed_id:
                        actual_episode_id = current_scraper.format_episode_id_for_comments(parsed_id)
                        logger.info(f"URL 已解析为 episode_id: {actual_episode_id}")
                except Exception as e:
                    logger.warning(f"URL 解析失败，尝试直接使用: {e}")

            # 下载前原子占额，故障转移换源时也必须重新获得对应许可。
            comments = await current_scraper.get_comments(
                actual_episode_id, progress_callback=progress_range(progress_callback, 10, 59), pool="match"
            )

            if not comments:
                logger.warning(f"下载失败，未获取到弹幕")
                raise TaskFailed("未获取到弹幕，源站可能暂时不可用")

            logger.info(f"下载成功，共 {len(comments)} 条弹幕")

            await progress_callback(60, "创建数据库条目...")

            # 先提交建库结果，后续保存编排自持事务才能读取分集且不会互相等待。
            async with _creation_locks.setdefault(current_real_anime_id, asyncio.Lock()), task_db.transaction():
                existing_anime = await task_db.anime.get_by_id(current_real_anime_id)
                if not existing_anime:
                    await task_db.anime.create(
                        id=current_real_anime_id,
                        title=current_display_title,
                        type=current_media_type,
                        season=current_final_season,
                        imageUrl=current_imageUrl,
                        year=current_year,
                    )
                source_id = await task_db.source.link_source_to_anime(
                    current_real_anime_id, current_provider, current_mediaId
                )
                source_obj = await task_db.source.get_by_id(source_id)
                source_order = source_obj.sourceOrder
            # 分集和文件交给同一保存事务；失败不残留空分集，也不发布成功缓存。
            await progress_callback(80, "保存弹幕...")
            added_count = await save_danmaku_for_episode(
                None, comments, config_service, fire_threshold=current_scraper.likes_fire_threshold,
                progress_callback=progress_callback,
                create_episode=DanmakuEpisodeCreate(
                    anime_id=current_real_anime_id, source_id=source_id, episode_index=current_episode_number,
                    title=current_episode_title, url=current_episode_url, provider_episode_id=current_provider_episode_id,
                ),
            )
            saved_episode_id = int(f'25{current_real_anime_id:06d}{source_order:02d}{current_episode_number:04d}')
            if not added_count:
                # 数量未增加时沿用已有文件，不能用较少的下载结果覆盖缓存。
                async with task_db.transaction():
                    comments = await DanmakuService(task_db).fetch_comments(saved_episode_id)
                if not comments:
                    raise TaskFailed('弹幕保存后无法读取，请重试')

            if allow_season_cache:
                # 为整部剧创建缓存记录
                try:
                    virtual_anime_base = 25000000000000 + current_real_anime_id * 1000000 + source_order * 10000
                    fallback_series_key = f"fallback_episode_{virtual_anime_base}"

                    cache_value = {
                        "real_anime_id": current_real_anime_id,
                        "provider": current_provider,
                        "mediaId": current_mediaId,
                        "final_title": current_final_title,
                        "original_title": current_display_title,
                        "final_season": current_final_season,
                        "media_type": current_media_type,
                        "imageUrl": current_imageUrl,
                        "year": current_year,
                        "total_episodes": len(current_episodes_list)
                    }

                    # 存储到缓存，3小时过期
                    await set_db_cache(task_session, "", fallback_series_key, cache_value, 10800)
                    logger.info(f"为整部剧创建了缓存记录: {fallback_series_key} (共{len(current_episodes_list)}集)")
                except Exception as e:
                    logger.warning(f"创建缓存记录失败: {e}")

            # 将弹幕数据写入短期缓存表
            cache_key = f"comments_{current_episodeId}"
            await set_db_cache(None, COMMENTS_FETCH_CACHE_PREFIX, cache_key, comments, COMMENTS_FETCH_CACHE_TTL)
            logger.info(f"保存成功，共 {added_count} 条弹幕")
            logger.debug(f"弹幕数据已写入缓存: {cache_key}")

            # 清理数据库缓存
            await delete_db_cache(task_session, FALLBACK_SEARCH_CACHE_PREFIX, current_fallback_episode_cache_key)
            logger.debug(f"清理数据库缓存: {current_fallback_episode_cache_key}")

            # 整季匹配缓存只由验证过完整分集清单的匹配流程写入。
            await progress_callback(100, "完成")
            raise TaskSuccess(f"后备下载完成，共写入 {added_count} 条弹幕", result={
                'comment_count': added_count, 'success_count': int(added_count > 0),
                'episode_range': str(current_episode_number), 'skipped': not added_count,
            })

        except DanmakuLocked as exc:
            # 下载期间加锁：丢弃网络结果，按写入事务确认的真实分集回读。
            locked_comments = await read_locked_comments(exc.episode_id, current_episodeId)
            raise locked_skip_result(current_episode_number) from exc
        except (TaskFailed, TaskSuccess):
            raise
        except Exception as e:
            logger.error(f"匹配后备弹幕下载任务执行失败: {e}", exc_info=True)
            raise


    # 提交弹幕下载任务到后备队列
    try:
        # 结构化通知参数
        _mf_params = {
            "notification_event": "import",
            "animeTitle": display_title or final_title or '', "animeId": real_anime_id,
            "mediaId": mediaId, "mediaType": media_type, "year": year,
            "anime_title": display_title or final_title or "",
            "season": final_season,
            "episode": episode_number,
            "provider": provider,
            "imageUrl": imageUrl or "",
            "is_movie": (episode_number is None and is_movie_type(media_type)),
            "media_type": media_type,
        }

        task_id, done_event = await task_manager.submit_task(
            download_match_fallback_comments_task,
            f"匹配后备弹幕下载: {final_title} 第{episode_number}集 [{provider}:{mediaId}]",
            unique_key=task_unique_key,
            task_type="download_comments",
            queue_type="fallback",
            task_parameters=_mf_params
        )
        telemetry.record('fallback', lookupKind='comments', provider=provider,
                         triggerReason='queued', submittedTaskId=task_id)
        logger.info(f"已提交匹配后备弹幕下载任务: {task_id}")

        # 当前没有实际预下载动作；单次等待即可区分终态与仍在后台运行。
        try:
            await asyncio.wait_for(done_event.wait(), timeout=30.0)
        except asyncio.TimeoutError:
            logger.info("匹配后备弹幕下载任务超时（30秒），任务将在后台继续执行")
            return task_id

        # 缓存不可写时也不能回读旧后备内容；空列表是有效的锁定结果。
        if locked_comments is not None:
            return locked_comments
        try:
            cached = await get_db_cache(None, COMMENTS_FETCH_CACHE_PREFIX, f"comments_{episodeId}")
        except Exception as exc:
            logger.warning("读取后备弹幕缓存失败，尝试按真实分集回读: %s", exc)
            cached = None
        if cached:
            return cached
        if saved_episode_id is not None:
            db = get_database_service()
            async with db.transaction():
                return await DanmakuService(db).fetch_comments(saved_episode_id) or []
        return []

    except Exception as e:
        logger.error(f"提交或读取匹配后备弹幕下载任务失败: {e}", exc_info=True)
        return []
