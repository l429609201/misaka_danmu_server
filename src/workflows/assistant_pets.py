"""本地助手形象库：一套形象对应一个原子写入的资源包，不执行外部脚本。"""
import asyncio
import base64
import binascii
import io
import json
import re
import secrets
from pathlib import Path
from typing import Literal

from PIL import Image, ImageOps
from pydantic import BaseModel, Field, model_validator

from src.services.config_service import ConfigService
from src.services.file_storage_service import CONFIG_DIR
from src.services.service_container import get_file_storage_service

ROOT = CONFIG_DIR / 'assistant' / 'pets'
SLOTS = {'idle', 'avatar', 'queued', 'working', 'paused', 'thinking', 'tool', 'happy',
         'sad', 'surprised', 'talking', 'greeting', 'walk', 'peekLeft', 'peekRight'}
MAX_BYTES = 6 * 1024 * 1024
MAX_PETS = 24
LOCK = asyncio.Lock()
DEFAULT = 'assistantPetDefault'


class Selection(BaseModel):
    """全局默认或当前登录账号的选择。"""
    scope: Literal['user', 'global']
    key: str = Field(pattern=r'^(builtin|default|[a-f0-9]{24})$')


class PetPack(BaseModel):
    """只接受静态图片数据，舞台模式允许接管行走与探头。"""
    name: str = Field(min_length=1, max_length=40)
    mode: Literal['renderer', 'stage'] = 'renderer'
    images: dict[str, str] = Field(max_length=len(SLOTS))

    @model_validator(mode='after')
    def validate_pack(self) -> 'PetPack':
        """校验槽位与总大小，避免把任意地址作为图片保存。"""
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
    data = json.dumps(dict(key=key, name=pack.name.strip(), mode=pack.mode, images=images)).encode()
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
    return dict(key=key, **pack.model_dump())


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
                items.append(dict(key=key, name=pet['name'], mode=pet['mode'],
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
        if key is None and len(keys) >= MAX_PETS:
            raise ValueError('最多保存 24 套形象')
        key = key or secrets.token_hex(12)
        content = await asyncio.to_thread(_encode, pack, key)
        if not await get_file_storage_service().write_bytes(_path(key), content):
            raise OSError('形象写入失败')
        return key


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
