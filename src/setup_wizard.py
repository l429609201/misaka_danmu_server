"""首次安装专用应用，不注册业务路由或跨域中间件。"""
import asyncio
import os
import secrets
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from pydantic import ValidationError

from src.core.config import Settings, environment_values
from src.services.setup_probe import probe_database, probe_redis
from src.utils.diagnostics.database_failure import database_failure

_FIELDS = {'database': {'type', 'host', 'port', 'name', 'user', 'password'},
           'cache': {'backend', 'redis_url'}, 'admin': {'initial_user', 'initial_password'}}
_PRIVATE = {'database.password', 'admin.initial_password', 'cache.redis_url'}


def _snapshot(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return b''


def _persist(path: Path, original: bytes, changes: dict) -> None:
    # 不覆盖向导打开后由管理员修改的配置。
    data = yaml.safe_load(original) if original else None
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ValueError('配置格式错误')
    for section, fields in changes.items():
        if fields:
            data[section] = {**data.get(section, {}), **fields}
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf-8', delete=False) as stream:
        temp = Path(stream.name)
        try:
            yaml.safe_dump(data, stream, allow_unicode=True, sort_keys=False)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            if path.is_symlink() or _snapshot(path) != original:
                raise HTTPException(409, '配置文件已变化或为软链接，请检查后重新启动')
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def create_setup_app(settings: Settings, config_path: Path, on_complete: Callable[[], None]) -> FastAPI:
    """只在必要配置缺失时开放由控制台随机码保护的安装接口。"""
    if not settings.needs_setup:
        raise RuntimeError('配置完整，拒绝开放初始化')
    app = FastAPI(openapi_url=None)
    code = secrets.token_urlsafe(18)
    print(f'首次安装验证码：{code}', flush=True)
    original = _snapshot(config_path)
    env = environment_values()
    locked = {f'{s}.{k}' for s in _FIELDS for k in env.get(s, {})}
    mutex = asyncio.Lock()
    finished = False

    @app.get('/api/health')
    async def health() -> dict:
        return {'status': 'setup'}

    @app.post('/api/setup/{action}')
    async def handle(action: str, request: Request, background: BackgroundTasks) -> dict:
        nonlocal finished
        if not secrets.compare_digest(request.headers.get('X-Setup-Code', '').encode(), code.encode()):
            raise HTTPException(403, '初始化码错误，请查看启动控制台')
        async with mutex:
            if finished:
                raise HTTPException(409, '初始化已完成')
            if action == 'state':
                values: dict[str, Any] = {}
                configured = []
                for section, keys in _FIELDS.items():
                    obj = getattr(settings, section)
                    values[section] = {}
                    for key in keys:
                        name = f'{section}.{key}'
                        value = getattr(obj, key)
                        if name in _PRIVATE:
                            if key in obj.model_fields_set and (value or name == 'database.password'):
                                configured.append(name)
                        elif key in obj.model_fields_set or key in {'backend', 'port', 'type', 'name'}:
                            values[section][key] = value
                return {'values': values, 'locked': sorted(locked), 'configured': configured}
            if action not in {'database', 'redis', 'save'}:
                raise HTTPException(404)
            try:
                payload = await request.json()
                if not isinstance(payload, dict) or payload.keys() - _FIELDS.keys():
                    raise ValueError
                models = {}
                for section, keys in _FIELDS.items():
                    fields = payload.get(section, {})
                    if not isinstance(fields, dict) or fields.keys() - keys:
                        raise ValueError
                    for key, value in fields.items():
                        if f'{section}.{key}' in locked or not isinstance(value, str) and not (key == 'port' and type(value) is int):
                            raise ValueError
                    base = getattr(settings, section)
                    models[section] = type(base).model_validate({**base.model_dump(exclude_unset=True), **fields})
            except (ValueError, ValidationError):
                raise HTTPException(400, '配置格式错误或试图修改环境变量') from None
            db, cache, admin = models['database'], models['cache'], models['admin']
            if action != 'redis':
                if (settings.model_copy(update=models).needs_setup or db.type not in {'mysql', 'postgresql'}
                        or not 1 <= db.port <= 65535):
                    raise HTTPException(400, '请完整填写数据库配置，包括密码或明确选择空密码')
                try:
                    has_users = await probe_database(db)
                except Exception as exc:
                    # 探测与保存复检共用同一脱敏结果，不能回显连接串或 SQL。
                    raise HTTPException(400, database_failure(exc, 'probe')) from None
                if action == 'database':
                    return {'has_users': has_users}
            if cache.backend not in {'memory', 'hybrid', 'database', 'redis'}:
                raise HTTPException(400, '不支持的缓存类型')
            if action == 'redis' or cache.backend == 'redis':
                try:
                    await probe_redis(cache.redis_url)
                except Exception:
                    raise HTTPException(400, 'Redis 连接失败，请检查连接地址及凭据') from None
                if action == 'redis':
                    return {'ok': True}
            if has_users:
                payload.pop('admin', None)
            elif not (admin.initial_user or '').strip() or not admin.initial_password:
                raise HTTPException(400, '请设置管理员账户及密码')
            if 'secret_key' not in env.get('jwt', {}) and (not settings.jwt.secret_key or settings.jwt.secret_key == type(settings.jwt)().secret_key):
                payload['jwt'] = {'secret_key': secrets.token_urlsafe(48)}
            try:
                await asyncio.to_thread(_persist, config_path, original, payload)
            except (OSError, ValueError, yaml.YAMLError):
                raise HTTPException(500, '无法保存配置，请检查配置目录写权限和文件格式') from None
            finished = True
            background.add_task(on_complete)
            return {'ok': True}

    return app
