"""弹幕源离线包校验、清单生成与部署流程。"""
import asyncio
import json
import logging
import platform
import tarfile
import zipfile
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict

from src._version import APP_VERSION
from src.services.file_storage_service import get_file_storage_service, wait_for_settlement
from src.services.scraper_manager import _version_satisfies
from src.services.download_task_manager import get_download_task_manager
from src.workflows.scraper_resources.state import _download_lock, resource_version_cache
from src.workflows.scraper_resources.deployment import count_scraper_files, should_restart_for_deployment
from src.workflows.scraper_resources.resources import BACKUP_DIR, _get_scrapers_dir
from src.workflows.scraper_resources.version_manager import ScraperVersionManager

logger = logging.getLogger(__name__)
_MAX_ARCHIVE_MEMBERS = 256
_MAX_MEMBER_BYTES = 128 * 1024 * 1024
_MAX_EXTRACTED_BYTES = 512 * 1024 * 1024
_MAX_COMPRESSION_RATIO = 200


class OfflineUploadError(Exception):
    """离线包业务错误，由 HTTP 入口转换为原有错误响应。"""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _safe_archive_target(extract_dir: Path, member_name: str) -> Path:
    """拒绝绝对路径与目录穿越，解压目录由文件服务独立创建。"""
    # 只做路径计算，不通过 pathlib 执行文件 I/O。
    member = Path(member_name)
    if member.is_absolute() or '..' in member.parts:
        raise OfflineUploadError(400, f"检测到恶意压缩包路径: {member_name}")
    return extract_dir / member


def _validate_archive_size(member_count: int, member_size: int, total_size: int, packed_size: int) -> None:
    """限制解压规模，防止恶意压缩包耗尽资源。"""
    if member_count > _MAX_ARCHIVE_MEMBERS:
        raise OfflineUploadError(400, f"压缩包文件数超过限制（{_MAX_ARCHIVE_MEMBERS}）")
    if member_size > _MAX_MEMBER_BYTES:
        raise OfflineUploadError(400, "压缩包内单个文件过大")
    if total_size > _MAX_EXTRACTED_BYTES:
        raise OfflineUploadError(400, "压缩包解压后总大小超过限制")
    if packed_size > 0 and total_size / packed_size > _MAX_COMPRESSION_RATIO:
        raise OfflineUploadError(400, "压缩包压缩比异常，已拒绝解压")


def _write_member(source: Any, target: Path) -> None:
    """经文件服务分块写入成员，避免把解压后文件整体载入内存。"""
    fs = get_file_storage_service()
    fs.resource_mkdir(target.parent, parents=True, exist_ok=True)
    fs.resource_write_bytes(target, b'')
    while chunk := source.read(1024 * 1024):
        fs.resource_append_bytes(target, chunk)


def _extract_archive_safely(file_path: Path, extract_dir: Path) -> None:
    """在流程层解析压缩包，真实文件访问统一委托文件服务。"""
    fs = get_file_storage_service()
    # 直接从临时文件读取，避免大包在内存中再保留一份压缩数据。
    packed_size = fs.resource_stat(file_path).st_size
    total_size = 0
    total_packed_size = 0
    if file_path.name.endswith('.zip'):
        with fs.resource_open_binary(file_path) as stream, zipfile.ZipFile(stream, 'r') as archive:
            members = archive.infolist()
            if len(members) > _MAX_ARCHIVE_MEMBERS:
                raise OfflineUploadError(400, f"压缩包文件数超过限制（{_MAX_ARCHIVE_MEMBERS}）")
            for index, member in enumerate(members, 1):
                total_size += member.file_size
                total_packed_size += member.compress_size
                _validate_archive_size(index, member.file_size, total_size, total_packed_size)
                if (member.external_attr >> 16) & 0o170000 == 0o120000:
                    raise OfflineUploadError(400, f"压缩包包含符号链接: {member.filename}")
                target = _safe_archive_target(extract_dir, member.filename)
                if member.is_dir():
                    fs.resource_mkdir(target, parents=True, exist_ok=True)
                else:
                    with archive.open(member) as source:
                        _write_member(source, target)
        return
    if file_path.name.endswith(('.tar.gz', '.tgz')):
        with fs.resource_open_binary(file_path) as stream, tarfile.open(fileobj=stream, mode='r:gz') as archive:
            for index, member in enumerate(archive, 1):
                total_size += member.size
                _validate_archive_size(index, member.size, total_size, max(packed_size, 1))
                if not (member.isdir() or member.isfile()):
                    raise OfflineUploadError(400, f"压缩包包含不安全成员: {member.name}")
                target = _safe_archive_target(extract_dir, member.name)
                if member.isdir():
                    fs.resource_mkdir(target, parents=True, exist_ok=True)
                    continue
                source = archive.extractfile(member)
                if source is None:
                    raise OfflineUploadError(400, f"无法读取压缩包成员: {member.name}")
                with source:
                    _write_member(source, target)
        return
    raise OfflineUploadError(400, "不支持的文件格式，仅支持 .zip 或 .tar.gz")


def _prepare_manifest(extract_dir: Path) -> Dict[str, Any]:
    """先校验版本和平台，再复用既有入口生成权威清单。"""
    fs = get_file_storage_service()
    versions_file = extract_dir / 'versions.json'
    if not fs.resource_exists(versions_file):
        raise OfflineUploadError(400, "压缩包中缺少 versions.json 文件")
    versions_data = json.loads(fs.resource_read_text(versions_file, encoding='utf-8'))
    package_file = extract_dir / 'package.json'
    min_server_version = None
    if fs.resource_exists(package_file):
        try:
            min_server_version = json.loads(fs.resource_read_text(package_file, encoding='utf-8')).get('min_server_version')
        except Exception as exc:
            logger.warning(f"离线包 package.json 解析失败，回退 versions.json: {exc}")
    min_server_version = min_server_version or versions_data.get('min_server_version')
    if min_server_version and not _version_satisfies(APP_VERSION, min_server_version):
        raise OfflineUploadError(400, f"离线包要求服务器版本 >= {min_server_version}，当前版本 {APP_VERSION}，请先升级服务器")

    # 沿用离线上传的历史平台与架构映射，不改变包的兼容范围。
    expected_platform = {'linux': 'linux', 'darwin': 'macos', 'windows': 'windows'}.get(
        platform.system().lower(), platform.system().lower(),
    )
    current_arch = platform.machine().lower()
    expected_arch = {'x86_64': 'x86', 'amd64': 'x86', 'aarch64': 'arm', 'arm64': 'arm'}.get(
        current_arch, current_arch,
    )
    package_platform = versions_data.get('platform', '').lower()
    package_arch = versions_data.get('type', '').lower()
    if package_platform != expected_platform:
        raise OfflineUploadError(400, f"平台不匹配: 当前系统是 {expected_platform}, 压缩包是 {package_platform}")
    if package_arch != expected_arch:
        raise OfflineUploadError(400, f"架构不匹配: 当前系统是 {expected_arch}, 压缩包是 {package_arch}")
    if not fs.resource_exists(package_file):
        fs.resource_write_text(package_file, json.dumps({
            'version': versions_data.get('version', 'unknown'),
            'platform': versions_data.get('platform', ''),
            'type': versions_data.get('type', ''),
            'min_server_version': versions_data.get('min_server_version'),
        }, indent=2, ensure_ascii=False), encoding='utf-8')
    try:
        candidate = ScraperVersionManager.extract_manifest_from_legacy(package_file, versions_file, extract_dir)
    except Exception as exc:
        raise OfflineUploadError(500, f"生成 manifest 失败: {exc}") from exc
    # 列表内文件校验通过（至少一个）才生成权威文件，否则拒绝部署
    manifest, rejected = ScraperVersionManager.finalize_verified_manifest(candidate, extract_dir)
    if manifest is None or rejected:
        detail = "；".join(f"{k}: {v}" for k, v in rejected.items()) or "包内无弹幕源"
        raise OfflineUploadError(400, f"离线包校验未通过，未部署：{detail}")
    return manifest


def _publish_package(extract_dir: Path, need_restart: bool) -> Dict[str, Any]:
    """在工作线程内校验及发布同一批文件，不操作异步管理器。"""
    fs = get_file_storage_service()
    scrapers_dir = _get_scrapers_dir()
    file_count = count_scraper_files(extract_dir)
    manifest = _prepare_manifest(extract_dir)
    fs.resource_mkdir(scrapers_dir, parents=True, exist_ok=True)
    fs.resource_mkdir(BACKUP_DIR, parents=True, exist_ok=True)
    # 先在临时目录生成清单，确保热加载双目录共用同一批快照。
    if not ScraperVersionManager.save_manifest(manifest, extract_dir):
        raise OfflineUploadError(500, '暂存弹幕源版本清单失败')
    if not ScraperVersionManager.copy_scraper_files(
        extract_dir, BACKUP_DIR, clear_dst=True, mirror_dir=None if need_restart else scrapers_dir,
    ):
        raise OfflineUploadError(400, '没有可部署的弹幕源')
    return {
        'message': f"上传成功,共安装 {file_count} 个文件（{'需重启容器生效' if need_restart else '已热加载'}）",
        'version': manifest.get('version'),
        'scrapers': list(manifest.get('sources', {}).keys()),
        'need_restart': need_restart,
    }


async def _deploy_package(extract_dir: Path, manager: Any, username: str) -> Dict[str, Any]:
    """发布后在释放锁之前刷新缓存和首次热加载。"""
    strategy = should_restart_for_deployment(_get_scrapers_dir(), BACKUP_DIR, manager, logger_instance=logger)
    result = await asyncio.to_thread(_publish_package, extract_dir, strategy['need_restart'])
    resource_version_cache.clear()
    logger.info('用户 %s 上传了离线包，版本 %s', username, result['version'])
    if not result['need_restart']:
        await manager.load_and_sync_scrapers(skip_backup_restore=True)
    return result


async def install_offline_package(
    filename: str, read_chunk: Callable[[int], Awaitable[bytes]], manager: Any, username: str,
) -> Dict[str, Any]:
    """保存请求提供的分块数据，校验并安装离线包，始终清理临时资源。"""
    fs = get_file_storage_service()
    temp_path = None
    try:
        temp_path = fs.resource_temp_dir()
        file_path = temp_path / Path(filename).name
        await wait_for_settlement(asyncio.to_thread(fs.resource_write_bytes, file_path, b''))
        while chunk := await read_chunk(1024 * 1024):
            await wait_for_settlement(asyncio.to_thread(fs.resource_append_bytes, file_path, chunk))
        extract_dir = temp_path / 'extracted'
        fs.resource_mkdir(extract_dir)
        await wait_for_settlement(asyncio.to_thread(_extract_archive_safely, file_path, extract_dir))
        if _download_lock.locked() or get_download_task_manager().is_running():
            raise OfflineUploadError(409, '弹幕源正在更新，请稍后再试')
        async with _download_lock:
            # 客户端断开时仍需等本批发布与热加载结束，不能提前清理临时目录或释放锁。
            return await wait_for_settlement(_deploy_package(extract_dir, manager, username))
    except OfflineUploadError:
        raise
    except PermissionError as exc:
        raise OfflineUploadError(403, f"权限错误: 无法写入弹幕源文件到 {_get_scrapers_dir()}。错误: {exc}") from exc
    except OSError as exc:
        raise OfflineUploadError(500, f"文件系统错误: 无法写入弹幕源文件到 {_get_scrapers_dir()}。错误: {exc}") from exc
    except Exception as exc:
        logger.error(f"上传弹幕源离线包失败: {exc}", exc_info=True)
        raise OfflineUploadError(500, f"上传失败: {exc}") from exc
    finally:
        if temp_path is not None:
            await wait_for_settlement(asyncio.to_thread(fs.resource_rmtree, temp_path))
