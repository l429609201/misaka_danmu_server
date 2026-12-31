"""在同一 ASGI 生命周期内隔离首次安装、断库等待和正常业务。"""
import asyncio
import logging
from time import monotonic
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import anyio
from anyio.abc import TaskStatus
from fastapi import FastAPI
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from src.core.config import Settings, get_config_path
from src.db import DatabaseStartupError
from src.frontend import mount_frontend, register_pwa_routes
from src.setup_wizard import create_setup_app

logger = logging.getLogger(__name__)


class StartupGate:
    """业务启动完成前不向外暴露业务路由或中间件。"""

    def __init__(self, business: FastAPI, settings: Settings) -> None:
        self.business = business
        self.settings = settings
        self.active: FastAPI | None = None
        self.status = 'starting'
        self.diagnostic: dict[str, str] | None = None
        self.retry: anyio.Event | None = None
        self.retry_after = 0.0
        self.controller = FastAPI(lifespan=self._lifespan, openapi_url=None)
        # 安装和断库等待共用 React 入口，业务启动后改由正式应用提供。
        register_pwa_routes(self.controller)
        mount_frontend(self.controller, settings, public_only=True)

    @asynccontextmanager
    async def _lifespan(self, app: FastAPI) -> AsyncIterator[None]:
        # 生命周期子任务由 ASGI 作用域托管；不依赖尚未创建的业务任务队列。
        self.stop = anyio.Event()
        async with anyio.create_task_group() as group:
            await group.start(self._serve)
            try:
                yield
            finally:
                self.stop.set()
                if self.status != 'ok':
                    group.cancel_scope.cancel()

    async def _serve(self, *, task_status: TaskStatus[None]) -> None:
        announced = False
        if self.settings.needs_setup:
            saved = anyio.Event()
            # 同步响应回调可能由 Starlette 在线程池调用。
            loop = asyncio.get_running_loop()

            def on_complete() -> None:
                loop.call_soon_threadsafe(saved.set)

            self.active = create_setup_app(self.settings, get_config_path(), on_complete)
            self.status = 'setup'
            task_status.started()
            announced = True
            await saved.wait()
            self.active = None
            self.status = 'starting'
            fresh = await anyio.to_thread.run_sync(Settings)
            if fresh.needs_setup:
                raise RuntimeError('保存后的数据库配置不完整')
            # 业务模块共享同一对象；不替换引用或把表单写入系统环境。
            for field in ('database', 'cache', 'admin', 'jwt'):
                setattr(self.settings, field, getattr(fresh, field))

        while not self.stop.is_set():
            try:
                async with self.business.router.lifespan_context(self.business):
                    self.active = self.business
                    self.diagnostic = None
                    self.status = 'ok'
                    if not announced:
                        task_status.started()
                    await self.stop.wait()
                    self.active = None
                    return
            except DatabaseStartupError as exc:
                if self.status == 'ok':
                    raise
                self.status = 'database_unavailable'
                self.diagnostic = exc.diagnostic
                self.retry = anyio.Event()
                if not announced:
                    task_status.started()
                    announced = True
                logger.warning('数据库连接失败，10 秒后自动重试，不开放初始化接口')
                # 手动重试只唤醒已有循环，不并发启动、不接受客户端指定的连接参数。
                with anyio.move_on_after(10):
                    await self.retry.wait()
                self.retry = None
                self.retry_after = monotonic() + 3

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] == 'lifespan':
            await self.controller(scope, receive, send)
        elif (self.status != 'ok' and scope['type'] == 'http'
              and not scope['path'].startswith('/api/')):
            await self.controller(scope, receive, send)
        elif self.active is not None:
            await self.active(scope, receive, send)
        elif scope['type'] == 'websocket':
            await send({'type': 'websocket.close', 'code': 1013})
        else:
            message = '数据库连接失败，正在自动重试' if self.status == 'database_unavailable' else '正在启动服务'
            payload = {'status': self.status, 'detail': message}
            status_code = 503
            if self.status == 'database_unavailable':
                if (scope['path'] == '/api/startup/retry' and scope['method'] == 'POST'
                        and Headers(scope=scope).get('x-startup-retry') == '1'):
                    if self.retry is not None and not self.retry.is_set() and monotonic() >= self.retry_after:
                        self.retry.set()
                        status_code = 202
                        payload['detail'] = '正在重试启动'
                    else:
                        status_code = 429
                if scope['path'] in ('/api/health', '/api/startup/retry'):
                    payload.update(diagnostic=self.diagnostic,
                                   checking=self.retry is None or self.retry.is_set(),
                                   canRetry=self.retry is not None and not self.retry.is_set()
                                   and monotonic() >= self.retry_after)
            response = JSONResponse(payload, status_code=status_code)
            response.headers['Cache-Control'] = 'no-store'
            await response(scope, receive, send)
