"""按登录账号保存 Web 人设；形象绑定只覆盖展示，不改个人形象偏好。"""
import asyncio
import secrets
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.ai.assistant.personas import DEFAULT_PERSONA, PERSONAS
from src.services.file_storage_service import CONFIG_DIR
from src.services.service_container import get_file_storage_service

_LOCK = asyncio.Lock()


class Persona(BaseModel):
    """自定义风格不包含工具授权、模型参数或外部资源。"""
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    key: str = Field(pattern=r'^[a-f0-9]{24}$')
    name: str = Field(min_length=1, max_length=40)
    prompt: str = Field(min_length=1, max_length=2000)
    pet: str | None = Field(default=None, pattern=r'^(builtin|[a-f0-9]{24})$')


class PersonaBook(BaseModel):
    """一次保存人设列表与选择，避免删除后仍引用旧键。"""
    revision: str = Field(default='', pattern=r'^([a-f0-9]{24})?$')
    selected: str = DEFAULT_PERSONA
    items: list[Persona] = Field(default_factory=list, max_length=16)

    @model_validator(mode='after')
    def validate_keys(self) -> 'PersonaBook':
        """拒绝重复键和不存在的选择。"""
        keys = {item.key for item in self.items}
        if len(keys) != len(self.items) or self.selected not in keys | PERSONAS.keys():
            raise ValueError('人设编号重复或选择无效')
        return self

    def resolve(self, key: str | None = None) -> tuple[str, Persona | None]:
        """旧客户端传入失效编号时回退内置，不跨账号查找。"""
        key = key or self.selected
        for item in self.items:
            if item.key == key:
                return key, item
        return (key if key in PERSONAS else DEFAULT_PERSONA), None


def _path(user_id: int) -> Path:
    return CONFIG_DIR / 'assistant' / 'personas' / f'{int(user_id)}.json'


async def load_book(user_id: int, *, strict: bool = False) -> PersonaBook:
    """损坏时聊天降级，编辑器拒绝覆盖原文件。"""
    storage = get_file_storage_service()
    path = _path(user_id)
    if not await asyncio.to_thread(storage.resource_exists, path):
        return PersonaBook()
    data = await storage.read_bytes(path, max_bytes=256 * 1024)
    try:
        return PersonaBook.model_validate_json(data or b'')
    except ValueError as exc:
        if strict:
            raise OSError('无法读取人设') from exc
        return PersonaBook()


async def save_book(user_id: int, book: PersonaBook) -> PersonaBook:
    """原子写入并检测同一进程内多个页面的过期编辑。"""
    async with _LOCK:
        current = await load_book(user_id, strict=True)
        if current.revision != book.revision:
            raise ValueError('人设已更改，请重新加载')
        saved = book.model_copy(update={'revision': secrets.token_hex(12)})
        if not await get_file_storage_service().write_bytes(_path(user_id), saved.model_dump_json().encode()):
            raise OSError('人设保存失败')
        return saved
