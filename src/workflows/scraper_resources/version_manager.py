"""弹幕源版本清单整合、校验与文件部署编排。"""
import json
import logging
import platform as plat
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.services.file_storage_service import get_file_storage_service

logger = logging.getLogger(__name__)


class ScraperVersionManager:
    """弹幕源版本管理器

    核心职责：
    - 从 package.json + versions.json 提取并合并为统一的 manifest
    - 保存/加载 scraper_manifest.json
    - 版本比较和校验
    - 随 .so 文件同步复制 manifest
    """

    MANIFEST_FILENAME = "scraper_manifest.json"

    # 弹幕源二进制扩展名
    _BINARY_SUFFIXES = ('.so', '.pyd')

    # ─── 平台与架构基础设施 ───

    # ELF e_machine（偏移 0x12，2 字节小端）→ 架构名
    _ELF_MACHINE_MAP = {
        0x3E: "x86_64",
        0xB7: "aarch64",
        0x28: "arm",
        0x03: "i386",
    }

    # PE COFF Machine（e_lfanew+4，2 字节小端）→ 架构名
    _PE_MACHINE_MAP = {
        0x8664: "x86_64",
        0xAA64: "aarch64",
        0x01C0: "arm",
        0x014C: "i386",
    }

    # 平台键中的架构片段 → 规范化架构名
    # why：平台键历史上有 x86 / amd64 / arm 三种写法指向同一类架构，
    # 架构校验必须先归一化再比对，否则 windows-amd64 与 x86_64 会被判为不匹配。
    _ARCH_ALIASES = {
        "x86": "x86_64",
        "amd64": "x86_64",
        "x86_64": "x86_64",
        "arm": "aarch64",
        "arm64": "aarch64",
        "aarch64": "aarch64",
    }

    @staticmethod
    def get_platform_key() -> str:
        """获取当前平台的资源 key（linux-x86 / linux-arm / windows-amd64 等）。

        why：与 scraper_resources.get_platform_key 保持完全一致的映射规则。
        此处独立实现以避免 utils 反向依赖 api 层造成循环导入。
        平台键是 manifest 中 hashes/files 字典的唯一键来源，绝不可再从
        versions.json 的 platform+type 拼接（那会在 Windows 上得到
        windows-x86_64，与 package.json 的 windows-amd64 对不上）。
        """
        system = plat.system().lower()
        machine = plat.machine().lower()

        arch_map = {
            'x86_64': 'x86',
            'amd64': 'amd64',
            'aarch64': 'arm',
            'arm64': 'arm',
        }
        arch = arch_map.get(machine, machine)

        if system == 'linux':
            return f'linux-{arch}'
        elif system == 'windows':
            return f'windows-{arch}'
        elif system == 'darwin':
            return f'macos-{arch}'
        return f'{system}-{arch}'

    # 规范架构名 → 各操作系统下的平台键架构片段
    # why：linux 用 x86/arm，windows 用 amd64/arm，同一架构在不同系统下写法不同。
    _PLATFORM_ARCH_SEGMENT = {
        "linux": {"x86_64": "x86", "aarch64": "arm"},
        "windows": {"x86_64": "amd64", "aarch64": "arm"},
        "macos": {"x86_64": "x86", "aarch64": "arm"},
    }

    @staticmethod
    def normalize_platform_key(platform: Optional[str], arch: Optional[str]) -> Optional[str]:
        """把 legacy 的 platform + type 归一化为标准平台键。

        why：versions.json 用 platform="linux" / type="x86" 描述自身平台，而 manifest
        的 hashes 字典以标准平台键为索引。直接拼接会产出 windows-x86_64 这类
        与 package.json（windows-amd64）对不上的键，导致哈希查不到。
        """
        if not platform:
            return None

        system = platform.strip().lower()
        if system == "darwin":
            system = "macos"

        normalized_arch = ScraperVersionManager.normalize_arch(arch or "")
        if not normalized_arch:
            return None

        segment = ScraperVersionManager._PLATFORM_ARCH_SEGMENT.get(system, {}).get(normalized_arch)
        if not segment:
            # 未知组合时保留原始架构片段，至少不丢信息
            segment = normalized_arch

        return f"{system}-{segment}"

    @staticmethod
    def normalize_arch(value: str) -> str:
        """把平台键或架构名归一化为规范架构名（x86_64 / aarch64 等）。"""
        if not value:
            return ""
        token = value.strip().lower()
        # 平台键形如 linux-x86，取末段
        if "-" in token:
            token = token.rsplit("-", 1)[-1]
        return ScraperVersionManager._ARCH_ALIASES.get(token, token)

    @staticmethod
    def is_scraper_binary(file_path: Path) -> bool:
        """是否为需要纳管的弹幕源二进制（排除 _ 前缀与 base）。"""
        if not get_file_storage_service().resource_is_file(file_path):
            return False
        if file_path.suffix not in ScraperVersionManager._BINARY_SUFFIXES:
            return False
        stem = file_path.name.split('.')[0]
        return not (stem.startswith('_') or stem == 'base')

    @staticmethod
    def extract_manifest_from_legacy(
        package_json_path: Path,
        versions_json_path: Path,
        scrapers_dir: Path
    ) -> Dict[str, Any]:
        """从现有 package.json + versions.json 提取信息构建完整的 manifest

        生成时即完成全部数据整合——包含各源版本、当前平台哈希（缺失则从 .so 实算）、
        实际架构、文件大小。生成后 manifest 即为唯一权威来源，后续所有操作只读它，
        不再回头查 legacy 文件。

        Args:
            package_json_path: package.json 文件路径
            versions_json_path: versions.json 文件路径
            scrapers_dir: 弹幕源 .so/.pyd 文件所在目录

        Returns:
            完整的 manifest 字典，包含所有必要信息
        """
        # 平台键一律由运行环境决定，不从 versions.json 的 platform+type 拼接。
        # why：拼接会在 Windows 上得到 windows-x86_64，而 package.json 用的是
        # windows-amd64，键对不上导致哈希永久查不到。
        platform_key = ScraperVersionManager.get_platform_key()

        manifest: Dict[str, Any] = {
            "version": "unknown",
            "updated_at": datetime.now().isoformat(),
            "min_server_version": None,
            "platform": platform_key,
            "branch": "main",  # 默认分支
            "sources": {}
        }

        # 从 package.json 提取全局版本号和各源的完整信息
        if get_file_storage_service().resource_exists(package_json_path):
            try:
                package_data = json.loads(get_file_storage_service().resource_read_text(package_json_path, encoding='utf-8'))
                manifest["version"] = package_data.get("version", "unknown")
                manifest["min_server_version"] = package_data.get("min_server_version") or package_data.get("min_fetchable_version")

                # 从 resources 提取各源详情
                resources = package_data.get("resources", {})
                for scraper_name, scraper_info in resources.items():
                    if isinstance(scraper_info, dict):
                        source_entry: Dict[str, Any] = {
                            "version": scraper_info.get("version"),
                        }
                        # 单源最低服务端版本是可选字段：包里没声明就不写键。
                        # why：写入 None 会让加载器把"键存在但为空"判为非法，导致全部源被拒。
                        src_min_ver = scraper_info.get("min_server_version")
                        if src_min_ver:
                            source_entry["min_server_version"] = src_min_ver

                        # 提取多架构哈希值（package.json 的 hashes 是 {平台键: 哈希}）
                        hashes = scraper_info.get("hashes", {})
                        if hashes and isinstance(hashes, dict):
                            source_entry["hashes"] = dict(hashes)

                        # 提取多架构文件路径信息
                        files = scraper_info.get("files", {})
                        if files and isinstance(files, dict):
                            source_entry["files"] = files

                        manifest["sources"][scraper_name] = source_entry

            except Exception as e:
                logger.warning(f"从 package.json 提取信息失败: {e}")

        # 从 versions.json 提取分支信息和当前平台的哈希值
        if get_file_storage_service().resource_exists(versions_json_path):
            try:
                versions_data = json.loads(get_file_storage_service().resource_read_text(versions_json_path, encoding='utf-8'))

                # 全局版本号：package.json 缺失时用 versions.json 兜底
                if manifest["version"] == "unknown":
                    manifest["version"] = versions_data.get("version", "unknown")

                # 优先使用 versions.json 的 updated_at（更准确）
                if "updated_at" in versions_data:
                    manifest["updated_at"] = versions_data["updated_at"]

                # 提取分支信息
                if "branch" in versions_data:
                    manifest["branch"] = versions_data["branch"]

                # 补充 min_server_version（如果 package.json 没有）
                if not manifest["min_server_version"]:
                    manifest["min_server_version"] = (
                        versions_data.get("min_server_version")
                        or versions_data.get("min_fetchable_version")
                    )

                # 补充各源的版本号
                scrapers_versions = versions_data.get("scrapers", {})
                for scraper_name, version_info in scrapers_versions.items():
                    if scraper_name not in manifest["sources"]:
                        manifest["sources"][scraper_name] = {}
                    # 优先使用 package.json 的版本，如果没有则使用 versions.json 的
                    if isinstance(version_info, dict):
                        if not manifest["sources"][scraper_name].get("version"):
                            manifest["sources"][scraper_name]["version"] = version_info.get("version")
                        # 同上：仅在 versions.json 明确声明时才写入，避免写入 None
                        if not manifest["sources"][scraper_name].get("min_server_version") \
                                and version_info.get("min_server_version"):
                            manifest["sources"][scraper_name]["min_server_version"] = version_info["min_server_version"]
                    elif not manifest["sources"][scraper_name].get("version"):
                        manifest["sources"][scraper_name]["version"] = version_info

                # 合并 versions.json 的哈希值
                # 其 hashes 结构是 {源名: 哈希}，属于**单一平台**的落地记录，该平台由
                # 自身的 platform+type 字段声明。必须挂到它声明的平台键下，不能挂到当前
                # 运行平台——否则在 Windows 上读一份 linux 的 versions.json 时，会把
                # linux 哈希写进 windows-amd64 键，覆盖掉 package.json 里正确的值。
                legacy_platform_key = ScraperVersionManager.normalize_platform_key(
                    versions_data.get("platform"),
                    versions_data.get("type"),
                ) or platform_key

                hashes = versions_data.get("hashes", {})
                for scraper_name, hash_value in hashes.items():
                    if scraper_name not in manifest["sources"]:
                        manifest["sources"][scraper_name] = {}
                    entry = manifest["sources"][scraper_name]
                    if "hashes" not in entry or not isinstance(entry.get("hashes"), dict):
                        entry["hashes"] = {}
                    entry["hashes"][legacy_platform_key] = hash_value

            except Exception as e:
                logger.warning(f"从 versions.json 提取信息失败: {e}")

        # 扫描实际 .so/.pyd 文件，一次性补齐文件名/大小/架构/哈希。
        # why：生成时即整合完整数据，不留"事后补"。legacy 文件随后会被清理，
        # 之后所有校验与决策都只读 manifest，不再回头查 legacy。
        if get_file_storage_service().resource_exists(scrapers_dir):
            for file_path in sorted(get_file_storage_service().resource_iterdir(scrapers_dir)):
                if not ScraperVersionManager.is_scraper_binary(file_path):
                    continue

                # 提取弹幕源名称（文件名第一个点之前的部分）
                scraper_name = file_path.name.split('.')[0]

                # 不在列表内的文件不得进入权威文件
                # why：此前会为目录里任意二进制自动建条目，等于"文件自己给自己发证"，
                # 未声明的错误版本也能被加载。
                if scraper_name not in manifest["sources"]:
                    logger.warning(f"{file_path.name} 不在版本文件列表中，不纳入权威文件")
                    continue

                entry = manifest["sources"][scraper_name]
                entry["filename"] = file_path.name
                entry["size"] = get_file_storage_service().resource_stat(file_path).st_size

                # 记录二进制真实架构（来自文件头，不可伪造）
                detected_arch = get_file_storage_service().detect_binary_arch(file_path)
                if detected_arch:
                    entry["arch"] = detected_arch

                # 不再从文件实算补哈希：期望哈希只能来自列表，否则校验形同虚设。
                # 缺哈希的条目会在 finalize_verified_manifest 中被拒绝并报错。

        return manifest

    @staticmethod
    def verify_sources(
        directory: Path,
        manifest: Optional[Dict[str, Any]],
    ) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, str]]:
        """以版本文件列表为基准，逐个校验目录内的弹幕源二进制。

        校验项：在列表内 / 有版本号 / 有本平台期望哈希 / 架构一致 / 哈希一致。

        Returns:
            (通过校验的 {源名: 条目}, 未通过的 {源名: 原因})
        """
        fs = get_file_storage_service()
        platform_key = ScraperVersionManager.get_platform_key()
        expected_arch = ScraperVersionManager.normalize_arch(platform_key)
        sources = manifest.get("sources") if isinstance(manifest, dict) else None

        valid: Dict[str, Dict[str, Any]] = {}
        rejected: Dict[str, str] = {}
        if not fs.resource_exists(directory):
            return valid, rejected

        for file_path in sorted(fs.resource_iterdir(directory)):
            if not ScraperVersionManager.is_scraper_binary(file_path):
                continue
            name = file_path.name.split('.')[0]

            if not isinstance(sources, dict):
                rejected[name] = "缺少权威版本文件"
                continue
            entry = sources.get(name)
            if not isinstance(entry, dict):
                rejected[name] = "不在版本文件列表中"
                continue

            version = entry.get("version")
            if not isinstance(version, str) or not version.strip():
                rejected[name] = "版本文件中缺少该源的版本号"
                continue

            hashes = entry.get("hashes")
            expected_hash = hashes.get(platform_key) if isinstance(hashes, dict) else None
            expected_hash = expected_hash or entry.get("hash")
            if not expected_hash:
                rejected[name] = f"版本文件中缺少本平台({platform_key})哈希"
                continue

            actual_arch = fs.detect_binary_arch(file_path)
            if actual_arch and expected_arch and \
                    ScraperVersionManager.normalize_arch(actual_arch) != expected_arch:
                rejected[name] = f"架构不符：本机 {expected_arch}，文件 {actual_arch}"
                continue

            try:
                actual_hash = fs.calculate_file_hash(file_path)
            except OSError as e:
                rejected[name] = f"无法读取文件计算哈希：{e}"
                continue
            if actual_hash != expected_hash:
                rejected[name] = (
                    f"哈希不符：期望 {expected_hash[:12]}…，实际 {actual_hash[:12]}…"
                )
                continue

            valid[name] = entry

        return valid, rejected

    @staticmethod
    def finalize_verified_manifest(
        manifest: Optional[Dict[str, Any]],
        directory: Path,
    ) -> Tuple[Optional[Dict[str, Any]], Dict[str, str]]:
        """生成权威文件前的最终校验：只保留通过校验的源。

        至少一个源通过才返回可保存的 manifest；一个都没有则返回 None（调用方不得生成）。
        """
        valid, rejected = ScraperVersionManager.verify_sources(directory, manifest)
        for name, reason in rejected.items():
            logger.error(f"弹幕源 {name} 校验未通过，不写入权威文件：{reason}")

        if not valid:
            logger.error(f"{directory} 内没有任何弹幕源通过校验，不生成权威版本文件")
            return None, rejected

        result = dict(manifest or {})
        result["sources"] = valid
        return result, rejected

    @staticmethod
    def save_manifest(manifest: Dict[str, Any], target_dir: Path) -> bool:
        """保存 manifest 到指定目录

        Args:
            manifest: manifest 字典
            target_dir: 目标目录

        Returns:
            是否保存成功
        """
        try:
            get_file_storage_service().resource_mkdir(target_dir, parents=True, exist_ok=True)
            manifest_file = target_dir / ScraperVersionManager.MANIFEST_FILENAME

            get_file_storage_service().publish_resources({
                manifest_file: json.dumps(manifest, indent=2, ensure_ascii=False).encode('utf-8'),
            })

            logger.info(f"已保存 manifest 到: {manifest_file}")
            return True

        except Exception as e:
            logger.error(f"保存 manifest 失败: {e}", exc_info=True)
            return False

    @staticmethod
    def load_manifest(source_dir: Path) -> Optional[Dict[str, Any]]:
        """从目录加载 manifest

        Args:
            source_dir: 源目录

        Returns:
            manifest 字典，如果不存在或加载失败返回 None
        """
        manifest_file = source_dir / ScraperVersionManager.MANIFEST_FILENAME

        if not get_file_storage_service().resource_exists(manifest_file):
            return None

        try:
            manifest = json.loads(get_file_storage_service().resource_read_text(manifest_file, encoding='utf-8'))
            return manifest
        except Exception as e:
            logger.warning(f"加载 manifest 失败: {e}")
            return None

    @staticmethod
    def compare_manifests(
        manifest_a: Optional[Dict[str, Any]],
        manifest_b: Optional[Dict[str, Any]]
    ) -> Tuple[int, str]:
        """比较两个 manifest 的版本

        **版本号是唯一权威依据**。updated_at 仅在版本号相同时用作辅助区分。

        why：此前优先比 updated_at。但 updated_at 是"文件被写入的时间"，不是"版本发布时间"。
        启动流程中 _ensure_manifest_exists / sync_manifest_with_binaries 会刷新运行目录的
        updated_at 为当前时刻，导致旧版运行目录的时间戳比新版备份目录更晚 → 恢复判定为
        "运行目录更新、无需恢复"，新版永远不生效。把版本号提到最高优先级彻底根治此问题。

        Args:
            manifest_a: 第一个 manifest
            manifest_b: 第二个 manifest

        Returns:
            (比较结果, 原因描述)
            比较结果: 1 表示 a 更新, -1 表示 b 更新, 0 表示相同或无法比较
        """
        if manifest_a is None and manifest_b is None:
            return (0, "两个 manifest 都不存在")

        if manifest_a is None:
            return (-1, "manifest_a 不存在")

        if manifest_b is None:
            return (1, "manifest_b 不存在")

        # 优先比较版本号（权威依据）
        version_a = manifest_a.get("version", "")
        version_b = manifest_b.get("version", "")

        if version_a and version_b and version_a != version_b:
            # 使用语义化版本比较
            try:
                parts_a = [int(x) for x in version_a.lstrip('v').split('.')]
                parts_b = [int(x) for x in version_b.lstrip('v').split('.')]
                max_len = max(len(parts_a), len(parts_b))
                parts_a.extend([0] * (max_len - len(parts_a)))
                parts_b.extend([0] * (max_len - len(parts_b)))
                for a, b in zip(parts_a, parts_b):
                    if a > b:
                        return (1, f"manifest_a 版本更高 ({version_a} > {version_b})")
                    elif a < b:
                        return (-1, f"manifest_b 版本更高 ({version_b} > {version_a})")
            except (ValueError, AttributeError):
                # 无法解析为语义化版本，回退字符串比较
                if version_a > version_b:
                    return (1, f"manifest_a 版本更高 ({version_a} > {version_b})")
                else:
                    return (-1, f"manifest_b 版本更高 ({version_b} > {version_a})")

        # 版本号相同时，比较 updated_at 作为辅助区分
        updated_at_a = manifest_a.get("updated_at", "")
        updated_at_b = manifest_b.get("updated_at", "")

        if updated_at_a and updated_at_b:
            if updated_at_a > updated_at_b:
                return (1, f"版本相同({version_a})，manifest_a 更新时间更晚")
            elif updated_at_a < updated_at_b:
                return (-1, f"版本相同({version_a})，manifest_b 更新时间更晚")

        return (0, "版本和时间戳相同")

    @staticmethod
    def get_hashes_from_manifest(
        manifest: Optional[Dict[str, Any]],
        platform_key: Optional[str] = None
    ) -> Dict[str, str]:
        """从 manifest 读取当前平台各源的哈希，返回 {源名: 哈希}。

        why：历史上存在两种字段写法——复数 hashes={平台键:哈希}（由 legacy 合并生成）
        与单数 hash=哈希（由备份持久化路径写入）。此处统一读取并兼容单数形式，
        使旧 manifest 不会因字段名不同而被判定为"无哈希"。
        """
        if not manifest:
            return {}

        key = platform_key or manifest.get("platform") or ScraperVersionManager.get_platform_key()
        result: Dict[str, str] = {}

        for scraper_name, entry in (manifest.get("sources") or {}).items():
            if not isinstance(entry, dict):
                continue

            hashes = entry.get("hashes")
            value = hashes.get(key) if isinstance(hashes, dict) else None

            # 兼容单数字段
            if not value:
                value = entry.get("hash")

            if value:
                result[scraper_name] = value

        return result

    @staticmethod
    def get_versions_from_manifest(manifest: Optional[Dict[str, Any]]) -> Dict[str, str]:
        """从 manifest 读取各源版本号，返回 {源名: 版本}。"""
        if not manifest:
            return {}

        result: Dict[str, str] = {}
        for scraper_name, entry in (manifest.get("sources") or {}).items():
            if isinstance(entry, dict) and entry.get("version"):
                result[scraper_name] = entry["version"]
        return result

    @staticmethod
    def sync_manifest_with_binaries(
        scrapers_dir: Path,
        backup_dir: Path,
        force_extract: bool = False
    ) -> bool:
        """同步 manifest 到 scrapers 和 backup 目录

        确保 manifest 随 .so/.pyd 文件一起被复制和同步。

        Args:
            scrapers_dir: scrapers 目录
            backup_dir: backup 目录
            force_extract: 是否强制从 legacy 文件重新提取（默认 False）

        Returns:
            是否同步成功
        """
        try:
            # 检查 scrapers 目录是否存在 manifest
            scrapers_manifest = ScraperVersionManager.load_manifest(scrapers_dir)

            # 如果不存在或需要强制提取，从 legacy 文件提取
            if scrapers_manifest is None or force_extract:
                logger.info("从 legacy 文件提取 manifest...")
                package_json = scrapers_dir / "package.json"
                versions_json = scrapers_dir / "versions.json"

                candidate = ScraperVersionManager.extract_manifest_from_legacy(
                    package_json,
                    versions_json,
                    scrapers_dir
                )
                # 列表内文件校验通过后才生成权威文件
                scrapers_manifest, _ = ScraperVersionManager.finalize_verified_manifest(
                    candidate, scrapers_dir
                )
                if scrapers_manifest is None:
                    return False

                # 保存到 scrapers 目录
                ScraperVersionManager.save_manifest(scrapers_manifest, scrapers_dir)

            # 同步到 backup 目录
            if scrapers_manifest:
                ScraperVersionManager.save_manifest(scrapers_manifest, backup_dir)
                logger.info("已同步 manifest 到 backup 目录")
                return True

            return False

        except Exception as e:
            logger.error(f"同步 manifest 失败: {e}", exc_info=True)
            return False

    @staticmethod
    def get_version_from_manifest(manifest: Optional[Dict[str, Any]]) -> str:
        """从 manifest 获取全局版本号

        Args:
            manifest: manifest 字典

        Returns:
            版本号字符串，如果无法获取返回 "unknown"
        """
        if manifest is None:
            return "unknown"

        return manifest.get("version", "unknown")

    @staticmethod
    def has_binaries(directory: Path) -> bool:
        """检查目录是否包含弹幕源二进制文件

        Args:
            directory: 要检查的目录

        Returns:
            是否包含 .so 或 .pyd 文件
        """
        if not get_file_storage_service().resource_exists(directory):
            return False

        for file_path in get_file_storage_service().resource_iterdir(directory):
            if file_path.suffix in ['.so', '.pyd']:
                # 跳过内部文件
                if not file_path.name.startswith('_') and file_path.name.split('.')[0] != 'base':
                    return True

        return False

    @staticmethod
    def get_local_version(scrapers_dir: Path) -> str:
        """获取本地弹幕源的版本号

        Args:
            scrapers_dir: scrapers 目录路径

        Returns:
            版本号字符串，如果无法获取返回 "unknown"
        """
        manifest = ScraperVersionManager.load_manifest(scrapers_dir)
        return ScraperVersionManager.get_version_from_manifest(manifest)

    @staticmethod
    def get_min_server_version(scrapers_dir: Path) -> Optional[str]:
        """获取本地弹幕源要求的最低服务端版本

        Args:
            scrapers_dir: scrapers 目录路径

        Returns:
            最低服务端版本字符串，如果无法获取返回 None
        """
        manifest = ScraperVersionManager.load_manifest(scrapers_dir)
        if manifest is None:
            return None
        return manifest.get("min_server_version")

    @staticmethod
    def get_source_version(scrapers_dir: Path, scraper_name: str) -> str:
        """获取指定弹幕源的版本号

        Args:
            scrapers_dir: scrapers 目录路径
            scraper_name: 弹幕源名称

        Returns:
            版本号字符串，如果无法获取返回 "unknown"
        """
        manifest = ScraperVersionManager.load_manifest(scrapers_dir)
        if manifest is None:
            return "unknown"

        sources = manifest.get("sources", {})
        if scraper_name not in sources:
            return "unknown"

        return sources[scraper_name].get("version", "unknown")

    @staticmethod
    def get_all_sources(scrapers_dir: Path) -> Dict[str, Dict[str, Any]]:
        """获取所有弹幕源的信息

        Args:
            scrapers_dir: scrapers 目录路径

        Returns:
            弹幕源信息字典，格式: {scraper_name: {version, hash, filename, ...}}
        """
        manifest = ScraperVersionManager.load_manifest(scrapers_dir)
        if manifest is None:
            return {}

        return manifest.get("sources", {})

    @staticmethod
    def update_manifest_version(scrapers_dir: Path, version: str, min_server_version: Optional[str] = None) -> bool:
        """更新 manifest 的全局版本号和最低服务端版本

        Args:
            scrapers_dir: scrapers 目录路径
            version: 新的版本号
            min_server_version: 新的最低服务端版本（可选）

        Returns:
            是否更新成功
        """
        manifest = ScraperVersionManager.load_manifest(scrapers_dir)
        if manifest is None:
            logger.warning(f"无法加载 manifest，无法更新版本")
            return False

        manifest["version"] = version
        manifest["updated_at"] = datetime.now().isoformat()

        if min_server_version is not None:
            manifest["min_server_version"] = min_server_version

        return ScraperVersionManager.save_manifest(manifest, scrapers_dir)

    @staticmethod
    def update_source_info(
        scrapers_dir: Path,
        scraper_name: str,
        version: Optional[str] = None,
        hash_value: Optional[str] = None
    ) -> bool:
        """更新指定弹幕源的信息

        Args:
            scrapers_dir: scrapers 目录路径
            scraper_name: 弹幕源名称
            version: 新的版本号（可选）
            hash_value: 新的哈希值（可选）

        Returns:
            是否更新成功
        """
        manifest = ScraperVersionManager.load_manifest(scrapers_dir)
        if manifest is None:
            logger.warning(f"无法加载 manifest，无法更新弹幕源 {scraper_name} 的信息")
            return False

        if scraper_name not in manifest["sources"]:
            manifest["sources"][scraper_name] = {}

        if version is not None:
            manifest["sources"][scraper_name]["version"] = version

        if hash_value is not None:
            manifest["sources"][scraper_name]["hash"] = hash_value

        manifest["updated_at"] = datetime.now().isoformat()

        return ScraperVersionManager.save_manifest(manifest, scrapers_dir)

    @staticmethod
    def validate_manifest(manifest: Optional[Dict[str, Any]]) -> bool:
        """验证 manifest 的有效性

        Args:
            manifest: 要验证的 manifest 字典

        Returns:
            manifest 是否有效
        """
        if manifest is None:
            return False

        # 检查必需字段
        if "version" not in manifest:
            return False

        if "sources" not in manifest or not isinstance(manifest["sources"], dict):
            return False

        return True


    # ─── 统一文件搬运工具（只搬 manifest + 二进制） ───

    # 弹幕源二进制扩展名（跨平台）
    _BINARY_SUFFIXES = frozenset((".so", ".pyd"))

    @staticmethod
    def publish_incremental(
        stage: Path, live: Path, backup: Path, package: dict, *, first: bool, branch: str,
    ) -> int:
        """将未变化的运行文件与本次下载合成完整候选包，校验后一次发布。"""
        fs = get_file_storage_service()
        platform = ScraperVersionManager.get_platform_key()
        entries = package.get('resources') or package.get('sources') or {}
        expected = {}
        for name, entry in entries.items():
            path = (entry.get('files') or {}).get(platform)
            if not path:
                continue
            filename = Path(path).name
            if filename.split('.')[0] != name or Path(filename).suffix not in ScraperVersionManager._BINARY_SUFFIXES:
                raise ValueError(f'弹幕源名称与文件不匹配：{name}')
            if not fs.resource_is_file(stage / filename):
                # 只从运行目录复用，禁止相信历史版本文件中缓存的哈希。
                fs.resource_copy2(live / filename, stage / filename)
            expected[filename] = name
        actual = {f.name for f in fs.resource_iterdir(stage) if f.suffix in ScraperVersionManager._BINARY_SUFFIXES}
        if not expected or actual != expected.keys():
            raise ValueError('增量更新文件集合与本平台清单不一致')
        # 增量包可能只列变化源；保留已有权威清单中其余源，并与新文件一起复验。
        sources = {name: dict(entries[name], filename=file) for file, name in expected.items()}
        previous = ScraperVersionManager.load_manifest(live) or {}
        for item in fs.resource_iterdir(live) if fs.resource_is_dir(live) else ():
            if not ScraperVersionManager.is_scraper_binary(item):
                continue
            name = item.name.split('.')[0]
            if name in sources:
                continue
            entry = (previous.get('sources') or {}).get(name)
            if not entry:
                raise ValueError(f'原有弹幕源缺少校验依据：{name}，请使用全量更新')
            fs.resource_copy2(item, stage / item.name)
            sources[name] = dict(entry, filename=item.name)
        manifest = {
            'version': package.get('version'), 'platform': platform, 'branch': branch,
            'updated_at': datetime.now().isoformat(),
            'min_server_version': package.get('min_server_version') or package.get('min_fetchable_version'),
            'sources': sources,
        }
        verified, rejected = ScraperVersionManager.finalize_verified_manifest(manifest, stage)
        if not manifest['version'] or rejected or not verified or verified['sources'].keys() != sources.keys():
            raise ValueError(f'增量包校验未全部通过：{rejected}')
        if not ScraperVersionManager.save_manifest(verified, stage):
            raise OSError('暂存增量包清单失败')
        return ScraperVersionManager.copy_scraper_files(stage, backup, clear_dst=True, mirror_dir=live if first else None)

    @staticmethod
    def copy_scraper_files(
        src_dir: Path,
        dst_dir: Path,
        *,
        clear_dst: bool = False,
        mirror_dir: Optional[Path] = None,
        verified_manifest: Optional[Dict[str, Any]] = None,
    ) -> int:
        """在两个目录之间搬运弹幕源文件。

        **只搬两类**：
        1. ``scraper_manifest.json``（权威版本文件）
        2. ``*.so`` / ``*.pyd``（编译后的弹幕源二进制）

        其余文件（``package.json``、``versions.json``、``backup_metadata.json`` 等）
        **不搬**。所有调用方应使用本方法替代各自实现的复制循环，确保"搬什么"的定义
        全局唯一、不再散落多处。

        Args:
            src_dir:   来源目录（运行目录、备份目录或临时目录均可）
            dst_dir:   目标目录（会自动 mkdir -p）
            clear_dst: 随发布移除旧包多余文件，不提前清空。
            mirror_dir: 可选第二个部署目录，与主目录一起成功或补偿。

        Returns:
            实际复制的文件数
        """

        fs = get_file_storage_service()
        manifest_name = ScraperVersionManager.MANIFEST_FILENAME
        binaries = {f.name: f for f in fs.resource_iterdir(src_dir)
                    if f.suffix in ScraperVersionManager._BINARY_SUFFIXES and fs.resource_is_file(f)}
        if not binaries:
            return 0
        has_manifest = verified_manifest is not None or fs.resource_is_file(src_dir / manifest_name)
        changes: dict[Path, Path | bytes | None] = {}
        for directory in (dst_dir, mirror_dir):
            if directory is None:
                continue
            fs.resource_mkdir(directory, parents=True, exist_ok=True)
            changes.update({directory / name: source for name, source in binaries.items()})
            if clear_dst:
                # 清单与旧版元数据必须一起切换，失败时一并还原。
                if has_manifest:
                    for legacy in ('package.json', 'versions.json'):
                        if fs.resource_is_file(directory / legacy):
                            changes[directory / legacy] = None
                for old in fs.resource_iterdir(directory):
                    if old.name not in binaries and ScraperVersionManager.is_scraper_binary(old):
                        changes[old] = None
            # 保证备份先成为完整可恢复版本，再切换运行目录。
            if has_manifest:
                # 手动备份的合并清单和二进制必须在同一次发布中切换。
                changes[directory / manifest_name] = (src_dir / manifest_name if verified_manifest is None
                    else json.dumps(verified_manifest, ensure_ascii=False, indent=2).encode('utf-8'))
            elif clear_dst:
                changes[directory / manifest_name] = None
        fs.publish_resources(changes)
        return len(binaries) + int(has_manifest)
