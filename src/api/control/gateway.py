"""HTTP、MCP 和站内助手共用的领域目录及调用边界。"""

import asyncio
import json
import logging
from functools import lru_cache
from inspect import signature
from time import monotonic
from typing import Any

import httpx
from fastapi import HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from pydantic import Field, ValidationError

from src.schemas.diagnostics import DIAGNOSTIC_MODELS, Page
from src.services import service_container
from src.services.config_service import get_config_service
from src.services.diagnostic_service import DiagnosticService
from src.utils.model_content_policy import is_forbidden_control_identifier
from . import dependencies
from .projection import project
from .registry import OPERATIONS, Operation, StrictArguments, register
# 固定导入触发显式登记，不根据用户输入查找模块或函数。
from . import (danmaku_routes, episode_group_routes, import_routes, library_routes, log_routes,
               rate_limit_routes, scheduler_routes, scraper_routes, settings_routes, task_routes, token_routes)

logger = logging.getLogger(__name__)
DOMAINS = {'catalog': 'operation_catalog', **{name: f'{name}_operation' for name in (
    'library', 'search', 'danmaku', 'task', 'scheduler', 'scraper', 'system', 'diagnostic')}}
_PAGED = {'list', 'search', 'listSources', 'listEpisodes', 'listGroups', 'groupDetail', 'rateLimitStatus'}
# 站内工具没有 ASGI 请求，只允许解析已授权只读动作需要的服务。
_LOCAL = {dependencies.get_config_service: get_config_service,
          dependencies.get_scraper_manager: service_container.get_scraper_manager,
          dependencies.get_scheduler_manager: service_container.get_scheduler_manager}


class ControlRequest(StrictArguments):
    """外部动作只允许无前缀的小驼峰短名。"""

    action: str = Field(pattern=r'^[a-z][a-zA-Z0-9]{0,63}$')
    arguments: dict[str, Any]


class CatalogList(Page):
    """按领域或关键词查询当前身份可见的摘要。"""

    domain: str | None = None
    keyword: str = Field('', max_length=128)


class Describe(StrictArguments):
    """精确查询单个动作。"""

    domain: str
    action: str


register('catalog', 'list', Operation(200, '读', '按关键词查询操作', CatalogList))
register('catalog', 'describe', Operation(200, '读', '查看单个动作契约', Describe))
for _action, _model in DIAGNOSTIC_MODELS.items():
    register('diagnostic', _action, Operation(200, '读', _model.__doc__ or _action, _model))


def failure(code: int, reason: str, message: str, field: str | None = None) -> dict:
    """返回无原始入参的错误。"""
    return {'code': code, 'missing': [{'field': field, 'reason': reason, 'message': message}], 'data': None}


def _allowed(key: tuple[str, str], channel: str, admin: bool) -> bool:
    domain, action = key
    if channel == 'http':
        return admin
    if channel not in {'ai', 'mcp'}:
        return False
    if channel == 'ai' and not admin and domain not in {'library', 'catalog'}:
        return False
    if key == ('system', 'rateLimitStatus'):
        return channel == 'mcp'
    return OPERATIONS[key].access == '读' or key in {('scraper', 'list'), ('danmaku', 'get')}


def visible_domains(channel: str, admin: bool = False) -> dict[str, str]:
    """仅公布至少有一个可执行动作的领域。"""
    domains = {key[0] for key in OPERATIONS if _allowed(key, channel, admin)}
    return {d: name for d, name in DOMAINS.items() if d in domains}


@lru_cache(maxsize=32)
def _catalog(channel: str, admin: bool, language: str, version: int, minute: int) -> dict:
    # 只缓存静态目录，不缓存调用者、参数、请求和业务结果。
    return {key: {'domain': key[0], 'action': key[1], 'summary': op.summary, 'access': op.access}
            for key, op in sorted(OPERATIONS.items()) if _allowed(key, channel, admin)}


def _discover(args: CatalogList | Describe, channel: str, admin: bool, language: str) -> dict:
    entries = _catalog(channel, admin, language, 1, int(monotonic() // 60))
    if isinstance(args, CatalogList):
        rows = [item.copy() for key, item in entries.items() if (not args.domain or args.domain == key[0])
                and args.keyword.casefold() in ' '.join(item.values()).casefold()]
        end = args.cursor + args.limit
        return {'code': 200, 'missing': [], 'data': rows[args.cursor:end], 'nextCursor': end if end < len(rows) else None}
    key = args.domain, args.action
    if key not in entries:
        return failure(404, 'not_found', '操作不可见')
    op = OPERATIONS[key]
    schema = op.model.model_json_schema(by_alias=False)
    if channel != 'http' and op.handler and args.action in _PAGED:
        schema['properties'].update(Page.model_json_schema()['properties'])
    if channel != 'http' and args.action == 'rateLimitStatus':
        schema['properties']['stream']['const'] = False
    example = {'taskId': 'example-task'} if op.code == 202 else ([] if args.action == 'list' else {})
    data = {**entries[key], 'inputSchema': schema, 'successCode': op.code,
            'requiresConfirmation': op.access == '高危', 'writes': op.access in {'写', '高危'},
            'externalLookup': op.access == '外查' or (args.domain == 'danmaku' and args.action not in {'get', 'replace', 'importXml'}),
            'example': None if op.code == 204 else {'code': op.code, 'missing': [], 'data': example}}
    return {'code': 200, 'missing': [], 'data': data}


async def _call(op: Operation, values: Any, request: Request | None) -> Any:
    kwargs = dict(values)
    if op.body:
        name, model = op.body
        # 只传显式给出的字段，保持局部更新的 exclude_unset 语义。
        body = {k: kwargs.pop(k) for k in model.model_fields}
        kwargs[name] = model.model_construct(_fields_set=values.model_fields_set & body.keys(), **body)
    if op.needs_request:
        kwargs['request'] = request
    for name, factory in op.dependencies:
        if request is None and factory in _LOCAL:
            kwargs[name] = _LOCAL[factory]()
        elif factory is dependencies.verify_api_key:
            # 外部认证在 HTTP 适配器内完成，搜索锁只取已认证请求头。
            kwargs[name] = request.headers['x-api-key']
        elif 'request' in signature(factory).parameters:
            kwargs[name] = factory(request)
        else:
            kwargs[name] = factory()
    return await op.handler(**kwargs)


def _assistant_diagnostic(value: Any) -> Any:
    # 在助手原有整包安全检查前移除受保护指标，避免一项缺测导致整份性能报告不可读。
    if isinstance(value, dict):
        return {key: _assistant_diagnostic(item) for key, item in value.items()
                if not is_forbidden_control_identifier(key)}
    if isinstance(value, list):
        return [_assistant_diagnostic(item) for item in value if not (isinstance(item, dict) and
                (is_forbidden_control_identifier(item.get('kind')) or is_forbidden_control_identifier(item.get('field'))))]
    return None if is_forbidden_control_identifier(value) else value


async def dispatch(domain: str, action: str, arguments: dict, *, channel: str, admin: bool = False,
                   request: Request | None = None) -> dict | Response:
    """直接调用登记的处理器；每次执行独立复核授权，不向站内工具传递密钥。"""
    key = domain, action
    op = OPERATIONS.get(key)
    if not op or not isinstance(arguments, dict):
        return failure(422, 'invalid_argument', '未知动作或参数格式错误')
    if not _allowed(key, channel, admin) or (channel != 'http' and arguments.get('stream')):
        return failure(403, 'forbidden', '无权执行此操作')
    if channel == 'http' and op.access == '高危' and (not request or request.headers.get('x-confirm-operation') != f'{domain}.{action}'):
        return failure(403, 'confirmation_required', '请使用 X-Confirm-Operation 请求头确认领域.动作')
    args = arguments.copy()
    page = Page()
    try:
        if channel != 'http' and op.handler and action in _PAGED and 'cursor' not in op.model.model_fields:
            page = Page.model_validate({k: args.pop(k) for k in ('limit', 'cursor') if k in args})
        # JSON 严格模式允许枚举字符串，但拒绝布尔值作 ID、数字字符串和嵌套旧别名。
        values = op.model.model_validate_json(json.dumps(args, allow_nan=False), strict=True,
                                              by_name=True, by_alias=False, extra='forbid')
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_context=False, include_url=False)
        fields = op.model.model_fields
        return {'code': 422, 'data': None, 'missing': [
            {'field': e['loc'][0] if e['loc'] and e['loc'][0] in fields else 'arguments',
             'reason': 'invalid_argument', 'message': '字段缺失、未声明或格式错误'} for e in errors[:20]]}
    except (TypeError, ValueError, OverflowError):
        return failure(422, 'invalid_argument', '参数必须是有效 JSON')
    if request is not None:
        request.state.control_task_id = getattr(values, 'taskId', None)
    try:
        if domain == 'catalog':
            language = 'en' if request and request.headers.get('accept-language', '').startswith('en') else 'zh'
            return _discover(values, channel, admin, language)
        if domain == 'diagnostic' and action in DIAGNOSTIC_MODELS:
            result = await DiagnosticService().query(action, args)
            if request and result['code'] == 429:
                request.state.control_retry_after = result.get('retryAfter', 1)
            if channel == 'ai':
                if result['code'] == 429:
                    return failure(429, 'busy', '诊断请求过于频繁，请稍后重试')
                return _assistant_diagnostic(result)
            return result
        async with asyncio.timeout(None if channel == 'http' else 3):
            data = await _call(op, values, request)
        if isinstance(data, Response):
            return data
        if op.output:
            data = op.output.validate_python(data, from_attributes=True)
        data = jsonable_encoder(data, by_alias=False, exclude_defaults=op.exclude_defaults)
        if isinstance(data, dict):
            if 'available_keys' in data:
                data['availableKeys'] = data.pop('available_keys')
            if request and 'taskId' in data:
                request.state.control_task_id = data['taskId']
        if 'cursor' in op.model.model_fields:
            # 库和任务列表已在数据库偏移，工具预算截断后要返回全局游标。
            result = project(domain, action, data[:values.limit], channel=channel, limit=values.limit)
            consumed = len(result['data'])
            result['nextCursor'] = values.cursor + consumed if consumed < len(data) else None
        else:
            result = project(domain, action, data, channel=channel, cursor=page.cursor, limit=page.limit)
        if result['code'] == 200:
            result['code'] = op.code
        return result
    except HTTPException as exc:
        code = 422 if exc.status_code == 400 else exc.status_code
        reason = {403: 'forbidden', 404: 'not_found', 409: 'conflict', 422: 'invalid_argument',
                  429: 'rate_limited', 500: 'internal_error'}.get(code, 'operation_failed')
        return failure(code, reason, '控制动作未完成')
    except (TimeoutError, httpx.TimeoutException):
        return failure(504, 'timeout', '操作超时')
    except httpx.HTTPError:
        return failure(502, 'upstream_error', '上游服务不可用')
    except Exception as exc:
        logger.error('控制动作 %s.%s 失败：%s', domain, action, type(exc).__name__)
        return failure(500, 'internal_error', '控制动作执行失败')
