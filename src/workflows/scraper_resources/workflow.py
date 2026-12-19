"""
弹幕源资源流程编排
支持从 GitHub 仓库加载编译好的 scraper 资源文件
"""
import asyncio
import json
import logging
from functools import wraps
from datetime import datetime, timedelta
from typing import Any, AsyncIterator, Dict, Optional

import httpx

from src.services.file_storage_service import get_file_storage_service

from src._version import APP_VERSION
from src.services.cache_service import get_cache_service
from src.services.service_container import get_task_manager
from src.utils.diagnostics.task_exceptions import TaskSuccess
from src.services.config_service import ConfigService
from src.services.download_task_manager import TaskStatus, get_download_task_manager
from src.workflows.scraper_resources import resources as resource_service
from src.workflows.scraper_resources.resources import (
    BACKUP_DIR, SCRAPER_DOWNLOAD_TASK_CACHE_PREFIX, _download_lock,
    _get_scrapers_dir, _build_base_url, parse_gitee_url, parse_github_url,
    resource_version_cache,
)
from src.workflows.scraper_resources.executor import start_download_task
from src.workflows.scraper_resources.version_manager import ScraperVersionManager
# 使用迁移后的工具模块，统一在文件顶部导入以避免请求时导入失败。
from src.workflows.scraper_resources.remote_manifest import fetch_remote_manifest_info


logger = logging.getLogger(__name__)
_VERSION_CACHE_DURATION = timedelta(minutes=3)


class ResourceOperationError(Exception):
    """资源编排失败，由 API 映射为原有 HTTP 错误。"""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _get_local_min_server_version() -> Optional[str]:
    """读取本地包的服务器版本门槛。"""
    return ScraperVersionManager.get_min_server_version(_get_scrapers_dir())


async def _fetch_manifest_info_with_retry(manifest_url: str, headers: Dict[str, str], max_retries: int = 3, proxy: Optional[str] = None) -> Optional[Dict[str, Optional[str]]]:
    """
    带重试机制的版本信息获取函数（已废弃，使用 remote_manifest_fetcher 模块）

    为保持向后兼容，保留此函数作为适配器。
    """
    # 从完整 URL 中提取 base_url
    base_url = manifest_url.rsplit('/', 1)[0]

    return await fetch_remote_manifest_info(
        base_url=base_url,
        headers=headers,
        max_retries=max_retries,
        proxy=proxy,
        timeout_seconds=15.0,
        read_timeout_seconds=8.0
    )


async def get_repo_refs(
    current_user: Any,
    config_service: ConfigService
):
    """从 GitHub/Gitee API 获取仓库的分支列表和最近的标签"""
    repo_url = await config_service.get("scraper_resource_repo", "")
    if not repo_url:
        return {"branches": [], "tags": [], "appVersion": APP_VERSION, "minServerVersion": _get_local_min_server_version()}

    # 解析仓库 URL
    gitee_info = parse_gitee_url(repo_url)
    repo_info = None
    if not gitee_info:
        try:
            repo_info = parse_github_url(repo_url)
        except ValueError:
            pass

    if not repo_info and not gitee_info:
        return {"branches": [], "tags": [], "appVersion": APP_VERSION, "minServerVersion": _get_local_min_server_version()}

    # 构建请求头
    headers = {}
    if repo_info:
        github_token = await config_service.get("github_token", "")
        if github_token:
            headers["Authorization"] = f"Bearer {github_token}"

    # 获取代理
    proxy_url = await config_service.get("proxyUrl", "")
    proxy_enabled = (await config_service.get("proxyEnabled", "false")).lower() == "true"
    proxy = proxy_url if proxy_enabled and proxy_url else None

    branches = []
    tags = []
    timeout = httpx.Timeout(10.0, read=10.0)

    try:
        async with httpx.AsyncClient(timeout=timeout, headers=headers, follow_redirects=True, proxy=proxy) as client:
            if repo_info:
                owner, repo = repo_info['owner'], repo_info['repo']
                # 获取分支
                try:
                    resp = await client.get(f"https://api.github.com/repos/{owner}/{repo}/branches?per_page=10")
                    if resp.status_code == 200:
                        branches = [b["name"] for b in resp.json()]
                except Exception as e:
                    logger.warning(f"获取 GitHub 分支列表失败: {e}")
                # 获取最近5个 tag，并为每个 tag 获取其 min_server_version
                try:
                    resp = await client.get(f"https://api.github.com/repos/{owner}/{repo}/tags?per_page=5")
                    if resp.status_code == 200:
                        tag_names = [t["name"] for t in resp.json()]
                        # 并发获取每个 tag 的 scraper_manifest.json 中的 min_server_version
                        async def _get_tag_min_ver(tag_name):
                            try:
                                manifest_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{tag_name}/scraper_manifest.json"
                                manifest_resp = await client.get(manifest_url)
                                if manifest_resp.status_code == 200:
                                    return manifest_resp.json().get("min_server_version")
                            except Exception:
                                pass
                            return None

                        min_vers = await asyncio.gather(*[_get_tag_min_ver(t) for t in tag_names])
                        tags = [{"name": t, "minServerVersion": v} for t, v in zip(tag_names, min_vers)]
                except Exception as e:
                    logger.warning(f"获取 GitHub 标签列表失败: {e}")
            elif gitee_info:
                owner, repo = gitee_info['owner'], gitee_info['repo']
                try:
                    resp = await client.get(f"https://gitee.com/api/v5/repos/{owner}/{repo}/branches?per_page=10")
                    if resp.status_code == 200:
                        branches = [b["name"] for b in resp.json()]
                except Exception as e:
                    logger.warning(f"获取 Gitee 分支列表失败: {e}")
                try:
                    resp = await client.get(f"https://gitee.com/api/v5/repos/{owner}/{repo}/tags?per_page=5")
                    if resp.status_code == 200:
                        tag_names = [t["name"] for t in resp.json()]
                        # 并发获取每个 tag 的 scraper_manifest.json 中的 min_server_version
                        async def _get_gitee_tag_min_ver(tag_name):
                            try:
                                manifest_url = f"https://gitee.com/{owner}/{repo}/raw/{tag_name}/scraper_manifest.json"
                                manifest_resp = await client.get(manifest_url)
                                if manifest_resp.status_code == 200:
                                    return manifest_resp.json().get("min_server_version")
                            except Exception:
                                pass
                            return None

                        min_vers = await asyncio.gather(*[_get_gitee_tag_min_ver(t) for t in tag_names])
                        tags = [{"name": t, "minServerVersion": v} for t, v in zip(tag_names, min_vers)]
                except Exception as e:
                    logger.warning(f"获取 Gitee 标签列表失败: {e}")
    except Exception as e:
        logger.warning(f"获取仓库 refs 失败: {e}")

    return {
        "branches": branches,
        "tags": tags,
        "appVersion": APP_VERSION,
        "minServerVersion": _get_local_min_server_version(),
    }


async def get_versions(
    current_user: Any,
    config_service: ConfigService,
    force_refresh: bool = False  # 新增参数：强制刷新缓存
):
    """获取本地和远程资源包版本号（带缓存机制）"""

    try:
        # 检查缓存是否有效
        if not force_refresh and resource_version_cache.value and resource_version_cache.updated_at:
            cache_age = datetime.now() - resource_version_cache.updated_at
            if cache_age < _VERSION_CACHE_DURATION:
                logger.debug(f"使用缓存的版本信息 (缓存时间: {cache_age.total_seconds():.1f}秒)")
                return resource_version_cache.value

        # 获取本地版本
        # why: 使用 ScraperVersionManager 统一读取
        local_version = ScraperVersionManager.get_local_version(_get_scrapers_dir())

        # 获取代理配置
        proxy_url = await config_service.get("proxyUrl", "")
        proxy_enabled_str = await config_service.get("proxyEnabled", "false")
        proxy_enabled = proxy_enabled_str.lower() == 'true'
        proxy_to_use = proxy_url if proxy_enabled and proxy_url else None

        # 获取远程版本（当前配置的资源仓库）
        remote_version = None
        remote_min_server_version = None
        repo_url = await config_service.get("scraper_resource_repo", "")

        if repo_url:
            headers = {}
            repo_info = None
            gitee_info = None

            # 先尝试解析为 Gitee URL
            gitee_info = parse_gitee_url(repo_url)
            if not gitee_info:
                # 不是 Gitee，尝试解析为 GitHub URL
                try:
                    repo_info = parse_github_url(repo_url)
                except ValueError:
                    pass

            # 如果是GitHub仓库,添加Token（Gitee不需要Token）
            if repo_info:
                github_token = await config_service.get("github_token", "")
                if github_token:
                    headers["Authorization"] = f"Bearer {github_token}"

            base_url = _build_base_url(repo_info, repo_url, gitee_info)
            manifest_url = f"{base_url}/scraper_manifest.json"

            # 区分日志：用户配置的仓库
            platform_name = "Gitee" if gitee_info else "GitHub"
            logger.info(f"[版本检查] 正在获取用户配置仓库版本 ({platform_name}): {repo_url}")
            remote_info = await _fetch_manifest_info_with_retry(manifest_url, headers, max_retries=1, proxy=proxy_to_use)
            if remote_info:
                remote_version = remote_info["version"]
                remote_min_server_version = remote_info.get("minServerVersion")
                logger.info(f"[版本检查] 用户配置仓库版本: {remote_version}")
            else:
                logger.warning(f"[版本检查] 用户配置仓库版本获取失败")

        # 固定源仓库（官方仓库）版本——仅在用户已配置资源仓库时才请求，避免无谓的网络超时
        official_version = None
        if repo_url:
            try:
                official_repo_info = parse_github_url("https://github.com/l429609201/Misaka-Scraper-Resources")

                github_token = await config_service.get("github_token", "")
                headers_official = {}
                if github_token:
                    headers_official["Authorization"] = f"Bearer {github_token}"

                official_base_url = _build_base_url(official_repo_info, "https://github.com/l429609201/Misaka-Scraper-Resources")
                official_manifest_url = f"{official_base_url}/scraper_manifest.json"

                logger.info(f"[版本检查] 正在获取官方仓库版本 (GitHub): https://github.com/l429609201/Misaka-Scraper-Resources")
                official_info = await _fetch_manifest_info_with_retry(official_manifest_url, headers_official, max_retries=1, proxy=proxy_to_use)
                if official_info:
                    official_version = official_info["version"]
                    logger.info(f"[版本检查] 官方仓库版本: {official_version}")
                else:
                    logger.warning(f"[版本检查] 官方仓库版本获取失败")
            except Exception as e:
                logger.warning(f"获取官方资源仓库版本失败: {e}")

        # 构建结果
        result = {
            "localVersion": local_version,
            "remoteVersion": remote_version,
            "officialVersion": official_version,
            "hasUpdate": remote_version and local_version != "unknown" and remote_version != local_version,
            "minServerVersion": remote_min_server_version,
        }

        # 更新缓存
        resource_version_cache.value = result
        resource_version_cache.updated_at = datetime.now()

        return result

    except Exception as e:
        logger.error(f"获取版本信息失败: {e}", exc_info=True)
        raise ResourceOperationError(status_code=500, detail=f"获取版本信息失败: {str(e)}")


def _exclusive(operation: Any) -> Any:
    """备份、恢复和删除不能与发布交错执行。"""
    @wraps(operation)
    async def guarded(*args: Any, **kwargs: Any) -> Any:
        if _download_lock.locked() or get_download_task_manager().is_running():
            raise ResourceOperationError(409, '弹幕源正在更新，请稍后再试')
        async with _download_lock:
            return await operation(*args, **kwargs)
    return guarded


async def _submit_reload(manager: Any, *, skip_restore: bool = False) -> None:
    """重载与发布互斥；主动删除后不能通过自动还原复活已删除的文件。"""
    async def reload_task(session: Any, callback: Any) -> None:
        async with _download_lock:
            await manager.load_and_sync_scrapers(skip_backup_restore=skip_restore)
        raise TaskSuccess('弹幕源重载完成')

    await get_task_manager().submit_task(reload_task, '弹幕源重载', queue_type='management')


@_exclusive
async def backup_scrapers(
    current_user: Any,
    new_versions_data: Optional[Dict[str, str]] = None,
    new_hashes_data: Optional[Dict[str, str]] = None,
    package_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """通过共享服务备份弹幕源。"""
    try:
        return await resource_service.backup_scrapers(
            current_user, new_versions_data, new_hashes_data, package_data
        )
    except RuntimeError as exc:
        raise ResourceOperationError(status_code=500, detail=str(exc)) from exc


async def get_backup_info(
    current_user: Any
):
    """获取当前备份的详细信息"""
    try:
        # 检查备份目录和 manifest 文件
        manifest_file = BACKUP_DIR / "scraper_manifest.json"
        if not get_file_storage_service().resource_exists(BACKUP_DIR) or not get_file_storage_service().resource_exists(manifest_file):
            return {
                "hasBackup": False,
                "message": "暂无备份"
            }

        # 从 manifest 读取版本信息
        manifest = json.loads(get_file_storage_service().resource_read_text(manifest_file, encoding="utf-8"))

        # 统计备份文件数量
        backup_files = list(get_file_storage_service().resource_glob(BACKUP_DIR, "*.so")) + list(get_file_storage_service().resource_glob(BACKUP_DIR, "*.pyd"))

        return {
            "hasBackup": True,
            "backupTime": manifest.get("updated_at"),
            "fileCount": len(backup_files),
            "platform": manifest.get("platform"),
            "packageVersion": manifest.get("version"),
            "sourceCount": len(manifest.get("sources", {}))
        }

    except Exception as e:
        logger.error(f"获取备份信息失败: {e}", exc_info=True)
        return {
            "hasBackup": False,
            "message": f"读取备份信息失败: {str(e)}"
        }


@_exclusive
async def restore_scrapers(
    current_user: Any,
    manager: Any,
) -> Dict[str, Any]:
    """通过共享服务还原文件并重载弹幕源。"""
    try:
        result = await resource_service.restore_scrapers(current_user)
        await _submit_reload(manager, skip_restore=True)
        return result
    except FileNotFoundError as exc:
        raise ResourceOperationError(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise ResourceOperationError(status_code=500, detail=f"还原失败: {exc}") from exc


@_exclusive
async def reload_scrapers(
    current_user: Any,
    manager: Any
):
    """重新加载所有弹幕源"""
    try:
        logger.info(f"用户 '{current_user.username}' 请求重载弹幕源")

        await _submit_reload(manager, skip_restore=False)
        return {"message": "弹幕源重载请求已提交，正在后台重载..."}
    except Exception as e:
        logger.error(f"重载弹幕源失败: {e}", exc_info=True)
        raise ResourceOperationError(status_code=500, detail=f"重载失败: {str(e)}")


async def get_download_status(
    task_id: str,
    current_user: Any,
):
    """获取下载任务的当前状态和进度"""
    task_manager = get_download_task_manager()
    task = task_manager.get_task(task_id)

    if not task:
        raise ResourceOperationError(status_code=404, detail="任务不存在")

    return task.to_dict()


async def get_current_download(
    current_user: Any,
):
    """获取当前正在运行的下载任务（如果有）"""
    task_manager = get_download_task_manager()
    task = task_manager.current_task

    if task and task.status in (TaskStatus.PENDING, TaskStatus.RUNNING):
        return task.to_dict()

    return {"task_id": None, "status": "idle", "message": "没有正在运行的下载任务"}


async def cancel_download(
    task_id: str,
    current_user: Any,
):
    """取消正在运行的下载任务"""
    task_manager = get_download_task_manager()

    if task_manager.cancel_task(task_id):
        logger.info(f"用户 '{current_user.username}' 取消了下载任务: {task_id}")
        return {"message": "任务已取消"}
    else:
        raise ResourceOperationError(status_code=400, detail="无法取消任务（任务不存在或已完成）")


async def get_cached_task_status(
    task_id: str,
    current_user: Any,  # noqa: ARG001
):
    """
    查询持久化到数据库的任务状态

    用于容器重启后前端查询之前任务的完成状态
    缓存有效期为1小时
    """
    # 与执行器使用同一 CacheService 区域，保留数据库回退能力。
    cached_data = await get_cache_service().get(
        key=task_id, region=SCRAPER_DOWNLOAD_TASK_CACHE_PREFIX
    )

    if cached_data:
        return {
            "found": True,
            "data": cached_data
        }
    else:
        return {
            "found": False,
            "data": None
        }


@_exclusive
async def delete_backup(
    current_user: Any
):
    """删除持久化备份目录中的所有备份文件"""
    try:
        if not get_file_storage_service().resource_exists(BACKUP_DIR):
            raise ResourceOperationError(status_code=404, detail="未找到备份目录")

        # 统计并删除备份文件
        deleted_count = 0
        for file in get_file_storage_service().resource_glob(BACKUP_DIR, "*"):
            if get_file_storage_service().resource_is_file(file):
                get_file_storage_service().resource_unlink(file)
                deleted_count += 1

        # 删除备份目录（如果为空）
        try:
            get_file_storage_service().resource_rmdir(BACKUP_DIR)
        except OSError:
            pass  # 目录不为空或其他原因无法删除，忽略

        logger.info(f"用户 '{current_user.username}' 删除了 {deleted_count} 个备份文件")
        return {"message": f"成功删除 {deleted_count} 个备份文件"}

    except ResourceOperationError:
        raise
    except Exception as e:
        logger.error(f"删除备份失败: {e}", exc_info=True)
        raise ResourceOperationError(status_code=500, detail=f"删除备份失败: {str(e)}")


@_exclusive
async def delete_current_scrapers(
    current_user: Any,
    manager: Any
):
    """删除当前 scrapers 目录下的所有编译文件（.so/.pyd）"""
    try:
        scrapers_dir = _get_scrapers_dir()

        if not get_file_storage_service().resource_exists(scrapers_dir):
            raise ResourceOperationError(status_code=404, detail="未找到弹幕源目录")

        # 删除 .so 和 .pyd 文件
        deleted_count = 0
        for file in get_file_storage_service().resource_glob(scrapers_dir, "*"):
            if file.suffix in ['.so', '.pyd']:
                get_file_storage_service().resource_unlink(file)
                deleted_count += 1

        # 删除所有版本相关文件（legacy + 新架构）
        version_files = ["package.json", "versions.json", "scraper_manifest.json"]
        for version_file in version_files:
            version_path = scrapers_dir / version_file
            if get_file_storage_service().resource_exists(version_path):
                get_file_storage_service().resource_unlink(version_path)
                logger.info(f"已删除 {version_file}")

        # 清除版本缓存
        resource_version_cache.value = None
        resource_version_cache.updated_at = None

        logger.info(f"用户 '{current_user.username}' 删除了 {deleted_count} 个弹幕源文件")

        await _submit_reload(manager, skip_restore=True)
        return {"message": f"成功删除 {deleted_count} 个弹幕源文件，正在后台重载..."}

    except ResourceOperationError:
        raise
    except Exception as e:
        logger.error(f"删除当前弹幕源失败: {e}", exc_info=True)
        raise ResourceOperationError(status_code=500, detail=f"删除失败: {str(e)}")


@_exclusive
async def delete_all_scrapers(
    current_user: Any,
    manager: Any
):
    """删除当前弹幕源和备份目录中的所有文件"""
    try:
        scrapers_dir = _get_scrapers_dir()
        deleted_current = 0
        deleted_backup = 0

        # 删除当前源
        if get_file_storage_service().resource_exists(scrapers_dir):
            for file in get_file_storage_service().resource_glob(scrapers_dir, "*"):
                if file.suffix in ['.so', '.pyd']:
                    get_file_storage_service().resource_unlink(file)
                    deleted_current += 1

            # 删除所有版本相关文件（legacy + 新架构）
            version_files = ["package.json", "versions.json", "scraper_manifest.json"]
            for version_file in version_files:
                version_path = scrapers_dir / version_file
                if get_file_storage_service().resource_exists(version_path):
                    get_file_storage_service().resource_unlink(version_path)
                    logger.info(f"已删除 {version_file}")

        # 删除备份
        if get_file_storage_service().resource_exists(BACKUP_DIR):
            for file in get_file_storage_service().resource_glob(BACKUP_DIR, "*"):
                if get_file_storage_service().resource_is_file(file):
                    get_file_storage_service().resource_unlink(file)
                    deleted_backup += 1
            # 尝试删除空目录
            try:
                get_file_storage_service().resource_rmdir(BACKUP_DIR)
            except OSError:
                pass

        # 清除版本缓存
        resource_version_cache.value = None
        resource_version_cache.updated_at = None

        logger.info(f"用户 '{current_user.username}' 删除了 {deleted_current} 个当前源文件和 {deleted_backup} 个备份文件")

        await _submit_reload(manager, skip_restore=True)
        return {"message": f"成功删除 {deleted_current} 个当前源文件和 {deleted_backup} 个备份文件，正在后台重载..."}

    except ResourceOperationError:
        raise
    except Exception as e:
        logger.error(f"删除所有弹幕源失败: {e}", exc_info=True)
        raise ResourceOperationError(status_code=500, detail=f"删除失败: {str(e)}")


async def load_resource_events(payload: Dict[str, Any], current_user: Any, config_service: ConfigService, manager: Any) -> AsyncIterator[str]:
    """旧 SSE 协议只适配事件，不再维护另一套下载和文件覆盖流程。"""
    def event(kind: str, **fields: Any) -> str:
        return 'data: ' + json.dumps(dict(type=kind, **fields), ensure_ascii=False) + '\n\n'

    try:
        full = await config_service.get('scraperFullReplaceEnabled', 'false')
        task = await start_download_task(
            payload.get('repoUrl') or '', full.lower() == 'true', payload.get('branch') or 'main',
            config_service, manager, current_user,
        )
    except Exception as exc:
        yield event('error', message=str(exc))
        yield event('done')
        return

    compared = False
    successes = failures = 0
    progress = task.progress
    async for packet in download_progress_events(task.task_id):
        data = json.loads(packet.removeprefix('data: '))
        # 旧客户端以单文件事件累计计数，两次轮询之间完成的文件也要逐个补发。
        if not compared and (progress.total or progress.skipped or progress.unsupported):
            compared = True
            yield event('compare_result', to_download=progress.total, to_skip=len(progress.skipped),
                        unsupported=len(progress.unsupported),
                        total=progress.total + len(progress.skipped) + len(progress.unsupported))
            yield event('total', total=progress.total)
        while successes < len(progress.downloaded):
            name = progress.downloaded[successes]
            successes += 1
            yield event('success', scraper=name, filename=progress.filenames.get(name, name))
        while failures < len(progress.failed):
            name = progress.failed[failures]
            failures += 1
            yield event('failed', scraper=name, message=f'{name} 下载失败')
        if data['type'] == 'progress':
            for message in data.get('messages', []):
                yield event('info', message=message)
            current, total = data['current'], data['total']
            yield event('progress', scraper=data['current_file'], filename=progress.filenames.get(data['current_file'], data['current_file']),
                        current=current, total=total, download_index=current,
                        progress=int(100 * current / total) if total else 0)
        elif data['type'] == 'done':
            if data['status'] == 'completed' or progress.failed:
                failed = progress.failed + progress.unsupported
                yield event('complete', downloaded=len(progress.downloaded), skipped=len(progress.skipped),
                            failed=len(failed), failed_list=failed, full_replace=task.use_full_replace)
            if data['status'] == 'completed':
                if task.need_restart:
                    yield event('restart_required' if task.manual_restart else 'container_restart_required',
                                message='请手动重启服务' if task.manual_restart else '容器即将重启')
            else:
                yield event('error', message=task.error_message or '下载已取消')
            yield event('done')
        elif data['type'] == 'error':
            yield packet
            yield event('done')


async def download_progress_events(task_id: str) -> AsyncIterator[str]:
    """推送专用资源任务状态，保持旧 SSE 包语义。"""
    task_manager = get_download_task_manager()
    last_message_count = 0
    while True:
        # 获取最新状态
        current_task = task_manager.get_task(task_id)
        if not current_task:
            yield f"data: {json.dumps({'type': 'error', 'message': '任务不存在'}, ensure_ascii=False)}\n\n"
            break

        # 发送进度更新
        progress_data = {
            "type": "progress",
            "status": current_task.status.value,
            "current": current_task.progress.current,
            "total": current_task.progress.total,
            "current_file": current_task.progress.current_file,
            "downloaded_count": len(current_task.progress.downloaded),
            "skipped_count": len(current_task.progress.skipped),
            "failed_count": len(current_task.progress.failed),
            "error_message": current_task.error_message,
            "success_message": current_task.success_message,  # 成功完成时的友好消息
            "need_restart": current_task.need_restart,
            "manual_restart": current_task.manual_restart,
        }

        # 发送新消息
        # 使用累计序号而不是窗口长度，避免第 50 条之后永远取不到新消息。
        count = current_task.progress.message_count
        delta = count - last_message_count
        new_messages = current_task.progress.messages[-delta:] if delta > 0 else []
        if new_messages:
            progress_data["messages"] = new_messages
            last_message_count = count

        yield f"data: {json.dumps(progress_data, ensure_ascii=False)}\n\n"

        # 网络背压期间任务可能已经结束；先重发完整终态快照，避免丢失最后一批消息。
        if current_task.status.value != progress_data['status'] or current_task.progress.message_count != count:
            continue

        # 手动重启不会产生服务离线事件，不发送自动重启通知。
        if current_task.manual_restart and current_task.status == TaskStatus.COMPLETED:
            done_data = dict(type='done', status='completed', need_restart=True, manual_restart=True)
            yield f"data: {json.dumps(done_data)}\n\n"
            break

        # 检测是否需要发送终止消息（restart_pending 用于通知 SSE 流退出）
        if current_task.restart_pending:
            if current_task.need_restart:
                # 需要重启容器的情况
                logger.info(f"[SSE] 任务 {task_id} 需要重启容器，发送 restart 和 done 消息")
                yield f"data: {json.dumps({'type': 'restart', 'message': '弹幕源更新完成，容器即将重启...'}, ensure_ascii=False)}\n\n"
                yield f"data: {json.dumps({'type': 'done', 'status': 'completed', 'need_restart': True}, ensure_ascii=False)}\n\n"
            else:
                # 热加载完成，不需要重启容器
                logger.info(f"[SSE] 任务 {task_id} 热加载完成，发送 done 消息 (need_restart=False)")
                done_data = {'type': 'done', 'status': 'completed', 'need_restart': False}
                if current_task.success_message:
                    done_data['success_message'] = current_task.success_message
                yield f"data: {json.dumps(done_data, ensure_ascii=False)}\n\n"
            logger.info(f"[SSE] 任务 {task_id} done 消息已发送，退出 SSE 流")
            break

        # 任务完成则退出（备用逻辑，正常情况下应该通过 restart_pending 退出）
        # why：FAILED/CANCELLED 路径不设 restart_pending，必须靠此处退出；
        #      同时兼容 status 为枚举成员或字符串值两种情况（避免 in 比较失效）。
        _terminal_values = {TaskStatus.COMPLETED.value, TaskStatus.FAILED.value, TaskStatus.CANCELLED.value}
        _status_val = current_task.status.value if hasattr(current_task.status, 'value') else str(current_task.status)
        if _status_val in _terminal_values:
            logger.info(f"[SSE] 任务 {task_id} 状态为 {current_task.status.value}，准备发送 done 消息")
            # 等待一小段时间，确保前端有时间处理最后的 progress 消息
            await asyncio.sleep(0.1)
            logger.info(f"[SSE] 任务 {task_id} 发送 done 消息")
            done_data = {'type': 'done', 'status': current_task.status.value, 'need_restart': current_task.need_restart}
            if current_task.success_message:
                done_data['success_message'] = current_task.success_message
            yield f"data: {json.dumps(done_data, ensure_ascii=False)}\n\n"
            logger.info(f"[SSE] 任务 {task_id} done 消息已发送，退出 SSE 流")
            break

        await asyncio.sleep(0.5)  # 每 0.5 秒更新一次





def require_download_task(task_id: str) -> Any:
    """校验 SSE 订阅目标，由 API 映射不存在的 HTTP 错误。"""
    task = get_download_task_manager().get_task(task_id)
    if task is None:
        raise ResourceOperationError(status_code=404, detail="任务不存在")
    return task
