"""本地助手形象库：一套形象对应一个原子写入的资源包，不执行外部脚本。"""
import asyncio
import base64
import binascii
import io
import json
import re
import secrets
import zipfile
from pathlib import Path
from typing import Literal

from PIL import Image, ImageOps
from pydantic import BaseModel, Field, model_validator

from src.schemas.assistant_pets import MAX_BYTES, MAX_UPLOAD, SLOTS
from src.services import pet_packages
from src.services.config_service import ConfigService
from src.services.file_storage_service import CONFIG_DIR, wait_for_settlement
from src.services.service_container import get_file_storage_service

ROOT = CONFIG_DIR / 'assistant' / 'pets'
PACKAGE_LOCK = asyncio.Lock()
ASSET_LIMIT = 2 * MAX_UPLOAD
MAX_PETS = 24
LOCK = asyncio.Lock()
DEFAULT = 'assistantPetDefault'


class Selection(BaseModel):
    """全局默认或当前登录账号的选择。"""
    scope: Literal['user', 'global']
    key: str = Field(pattern=r'^(builtin|default|[a-f0-9]{24})$')


class ActionMap(BaseModel):
    """不同动画格式共用同一组交互状态。"""
    actions: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode='after')
    def validate_actions(self) -> 'ActionMap':
        """只允许已知状态，限制动作组名称长度。"""
        if self.actions.keys() - (SLOTS - {'avatar', 'walk', 'peekLeft', 'peekRight'} | {'tap', 'drag'}):
            raise ValueError('未知动作')
        if any(not name.strip() or len(name) > 100 for name in self.actions.values()):
            raise ValueError('动作组名称无效')
        return self


class LiveModel(ActionMap):
    """管理员静态模型或包内清单相对路径。"""
    path: str = Field(max_length=240, pattern=r'^[^\x00-\x1f\x7f\\:%?#]+\.model3\.json$')

    @model_validator(mode='after')
    def validate_model(self) -> 'LiveModel':
        """禁止跨目录加载。"""
        if any(part.strip() in {'', '.', '..'} for part in self.path.split('/')):
            raise ValueError('模型路径无效')
        return self


class CodexModel(ActionMap):
    """精灵图版本由实际尺寸判定，编辑时不允许改变。"""
    version: Literal[1, 2]
    randomIdle: bool = True


class PetPack(BaseModel):
    """Live2D 复用待机图作为预览和低性能设备的回退。"""
    name: str = Field(min_length=1, max_length=40)
    mode: Literal['renderer', 'stage', 'live2d', 'codex'] = 'renderer'
    managed: bool = False
    codex: CodexModel | None = None
    live: LiveModel | None = None
    images: dict[str, str] = Field(max_length=len(SLOTS))

    @model_validator(mode='after')
    def validate_pack(self) -> 'PetPack':
        """校验槽位与总大小，避免把任意地址作为图片保存。"""
        if (self.mode == 'live2d') != (self.live is not None):
            raise ValueError('形象类型与模型配置不匹配')
        if self.live and not self.managed and not re.fullmatch(r'[\w ./-]+\.model3\.json', self.live.path):
            raise ValueError('手填模型路径无效')
        if (self.mode == 'codex') != (self.codex is not None) or (self.codex and not self.managed):
            raise ValueError('精灵图必须从素材包导入')
        if self.managed and self.mode not in ('live2d', 'codex'):
            raise ValueError('形象类型与资源不匹配')
        if not self.name.strip() or 'idle' not in self.images or self.images.keys() - SLOTS:
            raise ValueError('形象名称、待机图或动作名称不正确')
        if sum(map(len, self.images.values())) > MAX_BYTES:
            raise ValueError('形象包超过大小限制')
        return self


def _encode(pack: PetPack, key: str) -> bytes:
    images = {}
    for slot, value in pack.images.items():
        try:
            prefix, payload = value.split(',', 1)
            if prefix not in ('data:image/png;base64', 'data:image/jpeg;base64', 'data:image/webp;base64'):
                raise ValueError
            with Image.open(io.BytesIO(base64.b64decode(payload, validate=True)), formats=['JPEG', 'PNG', 'WEBP']) as image:
                if image.width * image.height > 4_000_000 or getattr(image, 'is_animated', False):
                    raise ValueError
                frame = ImageOps.exif_transpose(image).convert('RGBA')
                if slot == 'walk' and frame.width % 7:
                    raise ValueError
                frame.thumbnail((3584 if slot == 'walk' else 768, 960))
                if slot == 'walk' and frame.width % 7:
                    frame = frame.resize((frame.width - frame.width % 7, frame.height))
                output = io.BytesIO()
                frame.save(output, 'WEBP', quality=90)
                images[slot] = 'data:image/webp;base64,' + base64.b64encode(output.getvalue()).decode('ascii')
        except (ValueError, OSError, SyntaxError, binascii.Error, Image.DecompressionBombError) as exc:
            raise ValueError(f'无效图片或尺寸不符合要求：{slot}') from exc
    record = dict(pack.model_dump(exclude_none=True), key=key, name=pack.name.strip(), images=images)
    data = json.dumps(record).encode()
    if len(data) > MAX_BYTES:
        raise ValueError('转换后形象过大，请缩小图片')
    return data


def _path(key: str) -> Path:
    if not re.fullmatch('[a-f0-9]{24}', key):
        raise ValueError('形象编号无效')
    return ROOT / f'{key}.json'


async def load_pet(key: str) -> dict:
    """读取指定形象；损坏或下架时交给客户端降级。"""
    data = await get_file_storage_service().read_bytes(_path(key), max_bytes=MAX_BYTES)
    if not data:
        raise ValueError('形象不存在')
    pack = PetPack.model_validate_json(data)
    if not all(re.fullmatch(r'data:image/webp;base64,[a-zA-Z0-9+/]+=*', value) for value in pack.images.values()):
        raise ValueError('形象数据损坏')
    return dict(key=key, **pack.model_dump(exclude_none=True))


async def _versions() -> dict[str, str]:
    storage = get_file_storage_service()

    def scan() -> dict[str, str]:
        versions = {}
        for path in sorted(storage.resource_glob(ROOT, '*.json')):
            if re.fullmatch('[a-f0-9]{24}', path.stem) and not storage.is_symlink(path):
                try:
                    versions[path.stem] = str(storage.resource_stat(path).st_mtime_ns)
                except FileNotFoundError:
                    continue
        return versions

    return await asyncio.to_thread(scan)


async def catalog(config: ConfigService, user_id: int, previews: bool = False) -> dict:
    """日常只读取选择与索引；打开选择器时才加载缩略图。"""
    versions = await _versions()
    items = []
    if previews:
        for key in versions:
            try:
                pet = await load_pet(key)
                items.append(dict(key=key, name=pet['name'], mode=pet['mode'], managed=pet['managed'],
                                  preview=await asyncio.to_thread(_preview, pet['images']['idle'])))
            except (ValueError, OSError):
                items.append(dict(key=key, name=key, broken=True))
    return dict(versions=versions, items=items, selection=await config.get(f'assistantPetUser_{user_id}', 'default'),
                default=await config.get(DEFAULT, 'builtin'))


def _preview(value: str) -> str:
    with Image.open(io.BytesIO(base64.b64decode(value.split(',', 1)[1]))) as image:
        image.thumbnail((112, 136))
        output = io.BytesIO()
        image.save(output, 'WEBP')
        return 'data:image/webp;base64,' + base64.b64encode(output.getvalue()).decode()


async def save_pet(pack: PetPack, key: str | None = None) -> str:
    """新增或整体替换同一形象，保留已有用户选择。"""
    async with LOCK:
        keys = await _versions()
        if key is not None and key not in keys:
            raise ValueError('原形象已不存在')
        # 普通编辑只修改显示配置，不能伪造资源归属或切换到另一个清单。
        old = await load_pet(key) if key else {}
        if pack.managed != old.get('managed', False) or (pack.managed and (
            pack.mode != old['mode'] or (pack.live and pack.live.path != old['live']['path'])
            or (pack.codex and pack.codex.version != old['codex']['version'])
        )):
            raise ValueError('请重新导入模型资源')
        if key is None and len(keys) >= MAX_PETS:
            raise ValueError('最多保存 24 套形象')
        key = key or secrets.token_hex(12)
        content = await asyncio.to_thread(_encode, pack, key)
        if not await get_file_storage_service().write_bytes(_path(key), content):
            raise OSError('形象写入失败')
        return key


async def import_pet(data: bytes, filename: str) -> dict:
    """先校验素材，再发布索引；不替用户切换当前形象。"""
    async with PACKAGE_LOCK:
        raw, assets = await asyncio.to_thread(pet_packages.parse_package, data, filename)
        try:
            pack = PetPack.model_validate({**raw, 'managed': assets is not None})
        except ValueError as exc:
            raise ValueError('形象配置不符合要求') from exc
        key = secrets.token_hex(12)
        content = await asyncio.to_thread(_encode, pack, key)
        path = _path(key)
        archive = path.with_suffix('.zip')
        storage = get_file_storage_service()

        async def publish() -> None:
            if assets is not None and not await storage.write_bytes(archive, assets):
                raise OSError('素材写入失败')
            try:
                if not await storage.write_bytes(path, content):
                    raise OSError('形象写入失败')
            except (OSError, asyncio.CancelledError):
                if assets is not None:
                    await storage.delete_file(archive, cleanup_empty_dirs=False)
                raise

        async with LOCK:
            if len(await _versions()) >= MAX_PETS:
                raise ValueError('最多保存 24 套形象')
            await wait_for_settlement(publish())
        return json.loads(content)


async def export_pet(key: str) -> bytes:
    """仅打包所选形象，不携带账号、人设或管理员静态目录。"""
    async with PACKAGE_LOCK:
        pet = await load_pet(key)
        assets = None
        if pet['managed']:
            assets = await get_file_storage_service().read_bytes(_path(key).with_suffix('.zip'), max_bytes=ASSET_LIMIT)
            if not assets:
                raise ValueError('找不到已导入的素材')
        return await asyncio.to_thread(pet_packages.export_package, pet, assets)


async def read_asset(key: str, member: str) -> tuple[bytes, str]:
    """只在清洗后的 ZIP 内精确查找文件，不把请求路径拼到文件系统。"""
    path = _path(key).with_suffix('.zip')
    storage = get_file_storage_service()
    mime = {'.png': 'image/png', '.webp': 'image/webp', '.jpg': 'image/jpeg',
            '.jpeg': 'image/jpeg', '.json': 'application/json', '.moc3': 'application/octet-stream'}
    media_type = mime.get(Path(member).suffix.lower())
    if not media_type or not 1 <= len(member) <= 512:
        raise ValueError('资源不可用')

    def read() -> bytes:
        if storage.is_symlink(path) or not storage.resource_exists(_path(key)):
            raise ValueError('资源不可用')
        with storage.resource_open_binary(path) as stream, zipfile.ZipFile(stream) as archive:
            with archive.open(member) as asset:
                payload = asset.read(ASSET_LIMIT + 1)
                if len(payload) > ASSET_LIMIT:
                    raise ValueError('资源过大')
                return payload

    try:
        return await asyncio.to_thread(read), media_type
    except (OSError, KeyError, zipfile.BadZipFile) as exc:
        raise ValueError('资源不可用') from exc


async def choose_pet(config: ConfigService, user_id: int, selection: Selection) -> None:
    """个人偏好只使用认证身份，跟随默认与强制内置分开存储。"""
    async with LOCK:
        if selection.scope == 'global' and selection.key == 'default':
            raise ValueError('全局形象不能跟随自身')
        if selection.key not in ('default', 'builtin'):
            await load_pet(selection.key)
        await config.set(DEFAULT if selection.scope == 'global' else f'assistantPetUser_{user_id}', selection.key)


async def remove_pet(config: ConfigService, key: str) -> None:
    """删除共享形象；个人偏好失效时由选择器回退内置。"""
    async with LOCK:
        path = _path(key)
        if await config.get(DEFAULT, 'builtin') == key:
            raise ValueError('请先切换全局默认形象')
        if not await get_file_storage_service().delete_file(path, cleanup_empty_dirs=False):
            raise ValueError('形象删除失败或已不存在')
        archive = path.with_suffix('.zip')
        storage = get_file_storage_service()
        if storage.resource_exists(archive) and not await storage.delete_file(archive, cleanup_empty_dirs=False):
            raise OSError('素材清理失败')
