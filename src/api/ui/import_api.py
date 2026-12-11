"""
Import相关的API端点 - 弹幕导入功能
"""
import hashlib
import logging

from fastapi import APIRouter, Depends, HTTPException, status
from src import tasks
from src.api.auth import get_current_user
from src.schemas.auth import User
from src.schemas.import_schemas import EditedImportRequest
from src.schemas.ui.search import ImportRequest
from src.services.config_service import get_config_service
from src.schemas.media_types import is_series_type
from src.services.service_container import (
    get_database_service, get_scraper_manager, get_task_manager,
    get_metadata_service, get_rate_limiter, get_title_recognition_manager,
)
from src.schemas.ui_models import (
    UITaskResponse, ImportFromUrlRequest, ValidateUrlRequest, ValidateUrlResponse,
    EpisodeOffsetPreviewRequest, EpisodeOffsetPreviewResponse, UrlCollectionInfo
)

logger = logging.getLogger(__name__)

router = APIRouter()

@router.post("/import", status_code=status.HTTP_202_ACCEPTED, summary="从指定数据源导入弹幕", response_model=UITaskResponse)
async def import_from_provider(
    request_data: ImportRequest,
    current_user: User = Depends(get_current_user),
) -> dict[str, str]:
    """校验源与重复分集后提交导入任务。"""
    # 服务在请求执行时获取，避免模块加载时访问尚未初始化的单例。
    scraper_manager = get_scraper_manager()
    task_manager = get_task_manager()
    rate_limiter = get_rate_limiter()
    metadata_manager = get_metadata_service()
    config_service = get_config_service()
    title_recognition_manager = get_title_recognition_manager()
    logger.info(f"导入请求: 用户={current_user.username}, provider={request_data.provider}, title={request_data.animeTitle}")
    # 搜索结果类型可能为 None（源站未明确类型）；进入导入流程前统一兜底为剧集
    if not request_data.type:
        request_data.type = "tv_series"
    try:
        # 在启动任务前检查provider是否存在
        scraper_manager.get_scraper(request_data.provider)
        logger.info(f"用户 '{current_user.username}' 正在从 '{request_data.provider}' 导入 '{request_data.animeTitle}' (media_id={request_data.mediaId})")
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))

    # 重复检查仅占用短事务，不在识别词处理或任务提交期间持有连接。
    db = get_database_service()
    async with db.transaction():
        # 分集数据域统一代理查询仓储，不再访问已移除的 episode_query 入口。
        duplicate_reason = await db.episode.check_duplicate_import(
            provider=request_data.provider,
            media_id=request_data.mediaId,
            anime_title=request_data.animeTitle,
            season=request_data.season,
            is_single_episode=request_data.currentEpisodeIndex is not None,
            episode_index=request_data.currentEpisodeIndex,
        )
    if duplicate_reason:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=duplicate_reason
        )

    # 创建一个将传递给任务管理器的协程工厂 (lambda)
    task_coro = lambda session, callback: tasks.generic_import_task(
        provider=request_data.provider,
        mediaId=request_data.mediaId,
        animeTitle=request_data.animeTitle,
        mediaType=request_data.type,
        season=request_data.season,
        year=request_data.year,
        currentEpisodeIndex=request_data.currentEpisodeIndex,
        imageUrl=request_data.imageUrl,
        config_service=config_service,
        metadata_manager=metadata_manager,
        progress_callback=callback,
        session=session,
        manager=scraper_manager,
        task_manager=task_manager,
        rate_limiter=rate_limiter,
        title_recognition_manager=title_recognition_manager,
        doubanId=request_data.doubanId,
        tmdbId=request_data.tmdbId,
        imdbId=None,
        tvdbId=None,
        bangumiId=request_data.bangumiId,
        # 新增: 补充源信息
        supplementProvider=request_data.supplementProvider,
        supplementMediaId=request_data.supplementMediaId
    )
    
    # 预先应用识别词转换来生成正确的任务标题
    display_title = request_data.animeTitle
    display_season = request_data.season

    if title_recognition_manager:
        try:
            converted_title, converted_season, was_converted, metadata_info, _ = await title_recognition_manager.apply_storage_postprocessing(
                request_data.animeTitle, request_data.season, request_data.provider
            )
            if was_converted:
                display_title = converted_title
                display_season = converted_season
                logger.info(f"任务标题应用识别词转换: '{request_data.animeTitle}' S{request_data.season:02d} -> '{display_title}' S{display_season:02d}")
        except Exception as e:
            logger.warning(f"任务标题识别词转换失败: {e}")

    # 构造任务标题（使用转换后的标题）
    task_title = f"导入: {display_title} ({request_data.provider})"
    # 如果是电视剧且指定了单集导入，则在标题中追加季和集信息
    if is_series_type(request_data.type) and request_data.currentEpisodeIndex is not None and display_season is not None:
        task_title += f" - S{display_season:02d}E{request_data.currentEpisodeIndex:02d}"

    # 生成unique_key以避免重复任务
    unique_key_parts = [request_data.provider, request_data.mediaId]
    if request_data.season is not None:
        unique_key_parts.append(f"season-{request_data.season}")
    if request_data.currentEpisodeIndex is not None:
        unique_key_parts.append(f"episode-{request_data.currentEpisodeIndex}")
    if request_data.type:
        unique_key_parts.append(request_data.type)
    unique_key = f"ui-import-{'-'.join(unique_key_parts)}"

    # 提交任务并获取任务ID
    task_parameters = {
        "provider": request_data.provider,
        "mediaId": request_data.mediaId,
        "animeTitle": request_data.animeTitle,
        "mediaType": request_data.type,
        "season": request_data.season,
        "year": request_data.year,
        "currentEpisodeIndex": request_data.currentEpisodeIndex,
        # episode 供完成通知模板展示集号（模板读 episode 而非 currentEpisodeIndex）
        "episode": request_data.currentEpisodeIndex,
        "imageUrl": request_data.imageUrl,
        "doubanId": request_data.doubanId,
        "tmdbId": request_data.tmdbId,
        "imdbId": None,
        "tvdbId": None,
        "bangumiId": request_data.bangumiId,
        "supplementProvider": request_data.supplementProvider,
        "supplementMediaId": request_data.supplementMediaId,
    }
    task_id, _ = await task_manager.submit_task(
        task_coro, task_title, unique_key=unique_key,
        task_type="generic_import", task_parameters=task_parameters
    )

    return {"message": f"'{request_data.animeTitle}' 的导入任务已提交，可在当前对话中继续查看进度。", "taskId": task_id}



@router.post("/import/edited", status_code=status.HTTP_202_ACCEPTED, summary="导入编辑后的分集列表", response_model=UITaskResponse)
async def import_edited_episodes(
    request_data: EditedImportRequest,
    current_user: User = Depends(get_current_user),
) -> dict[str, str]:
    """提交一个后台任务，使用用户在前端编辑过的分集列表进行导入。"""
    task_manager = get_task_manager()
    scraper_manager = get_scraper_manager()
    rate_limiter = get_rate_limiter()
    config_service = get_config_service()
    title_recognition_manager = get_title_recognition_manager()
    # 预先应用识别词转换来生成正确的任务标题
    display_title = request_data.animeTitle
    display_season = request_data.season

    if title_recognition_manager:
        try:
            converted_title, converted_season, was_converted, metadata_info, _ = await title_recognition_manager.apply_storage_postprocessing(
                request_data.animeTitle, request_data.season, request_data.provider
            )
            if was_converted:
                display_title = converted_title
                display_season = converted_season
                logger.info(f"编辑导入任务标题应用识别词转换: '{request_data.animeTitle}' S{request_data.season:02d} -> '{display_title}' S{display_season:02d}")
        except Exception as e:
            logger.warning(f"编辑导入任务标题识别词转换失败: {e}")

    task_title = f"编辑后导入: {display_title} ({request_data.provider})"
    task_coro = task_manager.build_task_coro_factory(
        "edited_import", request_data=request_data,
        manager=scraper_manager,
        config_service=config_service,
        rate_limiter=rate_limiter,
        title_recognition_manager=title_recognition_manager
    )
    # 修正：为编辑后导入任务添加一个唯一的键，以防止重复提交，同时允许对同一作品的不同分集范围进行排队。
    # 这个键基于提供商、媒体ID和正在导入的分集索引列表的哈希值。
    # 这修复了在一次导入完成后，立即为同一作品提交另一次导入时，因任务标题相同而被拒绝的问题。
    episode_indices_str = ",".join(sorted([str(ep.episodeIndex) for ep in request_data.episodes]))
    episodes_hash = hashlib.md5(episode_indices_str.encode('utf-8')).hexdigest()[:8]
    unique_key = f"import-{request_data.provider}-{request_data.mediaId}-{episodes_hash}"

    # 构造 task_parameters，供完成通知格式化使用（否则媒体信息段为空）
    # episode 取首集索引（编辑导入可能含多集，通知展示首集即可）
    first_episode = request_data.episodes[0].episodeIndex if request_data.episodes else None
    edited_task_parameters = {
        # 恢复需要原始编辑请求，不能用识别词转换后的通知摘要重建分集。
        "request_data": request_data.model_dump(mode="json"),
        "animeTitle": display_title,
        "season": display_season,
        "episode": first_episode,
        "episodeCount": len(request_data.episodes),
        "provider": request_data.provider,
        "mediaId": request_data.mediaId,
        "type": request_data.mediaType,
        "mediaType": request_data.mediaType,
        "tmdbId": request_data.tmdbId or "",
        "imageUrl": request_data.imageUrl or "",
        "bangumiId": request_data.bangumiId or "",
    }

    try:
        task_id, _ = await task_manager.submit_task(
            task_coro, task_title, unique_key=unique_key,
            task_type="edited_import", task_parameters=edited_task_parameters,
        )
    except HTTPException as e:
        # 重新抛出由 task_manager 引发的冲突错误
        raise e
    except Exception as e:
        logger.error(f"提交编辑后导入任务时发生未知错误: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="提交任务时发生内部错误。")
    return {"message": f"'{request_data.animeTitle}' 的编辑导入任务已提交，可在当前对话中继续查看进度。", "taskId": task_id}


@router.post("/import/preview-offset", response_model=EpisodeOffsetPreviewResponse, summary="预览集数偏移效果")
async def preview_episode_offset(
    request_data: EpisodeOffsetPreviewRequest,
    current_user: User = Depends(get_current_user),
) -> EpisodeOffsetPreviewResponse:
    """
    根据自定义识别词规则，预览指定标题和集数列表的偏移效果。
    仅返回有变化的集数映射，用于编辑导入界面的偏移预览提示。
    """
    title_recognition_manager = get_title_recognition_manager()
    offset_map = {}
    if title_recognition_manager and request_data.episodeIndices:
        for ep_index in request_data.episodeIndices:
            try:
                _, _, _, _, converted_ep = await title_recognition_manager.apply_storage_postprocessing(
                    request_data.animeTitle, episode=ep_index
                )
                if converted_ep is not None and converted_ep != ep_index:
                    offset_map[ep_index] = converted_ep
            except Exception as e:
                logger.warning(f"预览集数偏移失败: episode={ep_index}, error={e}")

    return EpisodeOffsetPreviewResponse(
        offsetMap=offset_map,
        hasOffset=len(offset_map) > 0
    )


@router.post("/validate-url", summary="校验并解析导入URL", response_model=ValidateUrlResponse)
async def validate_import_url(
    request_data: ValidateUrlRequest,
    current_user: User = Depends(get_current_user),
) -> ValidateUrlResponse:
    """动态校验 URL，返回平台、作品信息及可选的合集信息。"""
    scraper_manager = get_scraper_manager()
    url = request_data.url.strip()

    if not url:
        return ValidateUrlResponse(isValid=False, errorMessage="URL不能为空")

    # 1. 动态查找 scraper（基于 _domain_map，由各 scraper 的 handled_domains 构建）
    scraper = scraper_manager.get_scraper_by_domain(url)
    if not scraper:
        return ValidateUrlResponse(isValid=False, errorMessage="不支持的URL或平台，请检查URL是否正确")

    provider = scraper.provider_name

    try:
        # 2. 调用 scraper 的解析方法
        info = await scraper.get_info_from_url(url)
        if not info:
            return ValidateUrlResponse(
                isValid=False,
                provider=provider,
                errorMessage=f"无法从URL解析出有效信息，请检查URL格式是否正确"
            )

        # 3. 检测该 URL 是否属于合集（目前仅 B站 ugc_season 支持）
        collection_info = None
        if hasattr(scraper, "get_url_import_collection_info"):
            try:
                col = await scraper.get_url_import_collection_info(url)
                if col and col.get("seasonId") and col.get("mid"):
                    collection_info = UrlCollectionInfo(
                        seasonId=str(col["seasonId"]),
                        mid=str(col["mid"]),
                        title=col.get("title"),
                        total=col.get("total"),
                    )
            except Exception as e:
                # 合集检测失败不影响主流程，仅记录
                logger.warning(f"检测URL合集信息失败: {e}")

        # 4. 返回解析结果
        return ValidateUrlResponse(
            isValid=True,
            provider=provider,
            mediaId=info.mediaId,
            title=info.title,
            imageUrl=info.imageUrl,
            mediaType=info.type,
            year=info.year,
            episodeIndex=info.currentEpisodeIndex,  # 如果URL中包含集数信息
            collection=collection_info
        )
    except Exception as e:
        logger.error(f"解析URL时发生错误: {e}", exc_info=True)
        return ValidateUrlResponse(
            isValid=False,
            provider=provider,
            errorMessage=f"解析URL时发生错误: {str(e)}"
        )


@router.post("/import-from-url", status_code=status.HTTP_202_ACCEPTED, summary="从URL导入弹幕", response_model=UITaskResponse)
async def import_from_url(
    request_data: ImportFromUrlRequest,
    current_user: User = Depends(get_current_user),
) -> dict[str, str]:
    """解析 URL 并提交导入任务，用户指定参数优先于源返回信息。"""
    scraper_manager = get_scraper_manager()
    task_manager = get_task_manager()
    rate_limiter = get_rate_limiter()
    metadata_manager = get_metadata_service()
    config_service = get_config_service()
    title_recognition_manager = get_title_recognition_manager()
    url = request_data.url.strip()

    if not url:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="URL不能为空")

    # 1. 确定 scraper：优先使用指定的 provider，否则自动检测
    scraper = None
    provider = request_data.provider

    if provider:
        # 用户指定了 provider
        try:
            scraper = scraper_manager.get_scraper(provider)
        except ValueError as e:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    else:
        # 自动检测 provider
        scraper = scraper_manager.get_scraper_by_domain(url)
        if not scraper:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="无法识别URL所属平台，请检查URL是否正确或手动指定平台"
            )
        provider = scraper.provider_name

    # 2. 调用 scraper 的 get_info_from_url() 获取作品信息
    try:
        info = await scraper.get_info_from_url(url)
        if not info:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"无法从URL '{url}' 解析出有效的作品信息"
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"从URL解析作品信息时出错: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"从URL解析作品信息时出错: {str(e)}"
        )

    # 3. 确定最终使用的参数（用户指定的优先，否则使用从源获取的）
    final_title = request_data.title if request_data.title else info.title
    final_media_type = request_data.media_type if request_data.media_type else (info.type or "tv_series")
    final_season = request_data.season if request_data.season is not None else (info.season or 1)
    media_id = info.mediaId
    image_url = info.imageUrl
    year = info.year

    # 3.1 合集导入模式：改用 collection mediaId，让 get_episodes 展开整个合集为多集
    if (request_data.import_mode == "collection"
            and request_data.collection_season_id and request_data.collection_mid):
        season_id = str(request_data.collection_season_id).strip()
        mid = str(request_data.collection_mid).strip()
        if season_id.isdigit() and mid.isdigit():
            media_id = f"collection:{season_id}:{mid}"
            # 合集作为剧集聚合导入
            final_media_type = "tv_series"
            logger.info(f"URL导入: 启用合集模式 (season_id={season_id}, mid={mid})")
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="合集导入参数无效：season_id 与 mid 必须为数字"
            )

    logger.info(f"URL导入: provider={provider}, mediaId={media_id}, title={final_title}, type={final_media_type}, season={final_season}")

    # 4. 创建导入任务
    task_coro = lambda session, callback: tasks.generic_import_task(
        provider=provider,
        mediaId=media_id,
        animeTitle=final_title,
        mediaType=final_media_type,
        season=final_season,
        year=year,
        currentEpisodeIndex=None,
        imageUrl=image_url,
        config_service=config_service,
        metadata_manager=metadata_manager,
        progress_callback=callback,
        session=session,
        manager=scraper_manager,
        task_manager=task_manager,
        rate_limiter=rate_limiter,
        title_recognition_manager=title_recognition_manager
    )

    # 5. 生成 unique_key 以避免重复任务
    unique_key_parts = ["url-import", provider, media_id, final_media_type]
    if final_season:
        unique_key_parts.append(f"season-{final_season}")
    unique_key = "-".join(filter(None, unique_key_parts))

    task_title = f"URL导入: {final_title} ({provider})"
    # 补齐 task_parameters：供完成通知展示作品名/季/类型/来源
    url_task_parameters = {
        "provider": provider,
        "mediaId": media_id,
        "animeTitle": final_title,
        "mediaType": final_media_type,
        "season": final_season,
        "year": year,
        "imageUrl": image_url,
    }
    task_id, _ = await task_manager.submit_task(
        task_coro, task_title, unique_key=unique_key,
        task_parameters=url_task_parameters,
    )

    return {"message": f"'{final_title}' 的URL导入任务已提交。", "taskId": task_id}



