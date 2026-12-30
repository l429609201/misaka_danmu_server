"""
外部控制 API 的独立 OpenAPI / Swagger UI 文档

why：从 main.py 抽离，main.py 只负责注册路由。为外部控制 API 生成仅含 API Key 鉴权的
独立 OpenAPI schema，并提供本地化 Swagger UI 页面。
"""

from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, HTMLResponse

# 工具已迁入 misc，顶层导入以便提前发现路径错误。
from src.api.control.dependencies import api_key_scheme
from src.api.control.gateway import OPERATIONS
from src.utils.misc.swagger_cn import get_swagger_ui_html_cn


_GUIDE = """点击 **Authorize（授权）** 填写 X-API-KEY。展开下方 POST，在请求体的 **Examples（示例）** 中选择动作，在参数表单里填写或选择，核对自动生成的 JSON 后再执行。可选项留空不发送。

### 搜索与导入：选一条流程即可
- **只搜索，不入库**：`/api/control/search` 选 `media`，按 `data.results` 的标题、年份和 provider 选源。`library.search` 只查已入库作品。
- **选源直接导入**：把上一步 `data.searchId` 和选中项的 `resultIndex` 填入 `/api/control/danmaku` 的 `directImport`。无需另调 select。
- **自己选集**：先用同一对值调用 `/api/control/search` 的 `episodes`，从返回的 `data` 数组挑出完整分集对象，放入 `/api/control/danmaku` 的 `editedImport`，不要再调用 directImport。
- **全自动搜索并导入**：直接在 `/api/control/danmaku` 选 `autoImport`，无需 searchId。关键词须给 mediaType（tv_series 或 movie）；指定集数时带 season，episode 是字符串，如 `1,3,5-7`。按 ID 搜索需启用对应元数据源。

**导入会写库**。202 仅表示已受理，把 `data.taskId` 填到 `/api/control/task` 的 `detail` 查询进度，不要重复提交。404 搜索会话失效时重新搜索；422 查看 `missing`。高危操作另需 `X-Confirm-Operation: 领域.动作`。
"""

# 只填写示例值；必填项和可选项从网关的实际模型取得，不使用旧版别名。
_VALUES = {
    'keyword': '葬送的芙莉莲', 'searchId': 'example-search', 'resultIndex': 0,
    'animeId': 123, 'sourceId': 456, 'episodeId': 789, 'taskId': 'example-task',
    'provider': 'bilibili', 'providerName': 'bilibili', 'mediaId': 'example-media',
    'title': '示例作品', 'type': 'tv_series', 'season': 1, 'episodeIndex': 1,
    'groupId': 'local-123', 'tmdbTvId': 123, 'name': '示例', 'dailyCallLimit': 100,
    'tokenId': 123, 'traceId': 'example-trace', 'region': 'search', 'filename': 'app.log',
    'key': 'webhookDelayedImportHours', 'value': '24', 'limitPerSource': 1000, 'mergeOutputEnabled': False,
    'domain': 'search', 'action': 'media', 'searchType': 'keyword', 'searchTerm': '葬送的芙莉莲',
    'url': 'https://example.com/video', 'content': '<i><d p="1,1,25,16777215,0,0,0,0,0">示例</d></i>',
    'comments': [{'cid': 1, 'p': '1,1,25,16777215,0,0,[xml],0,0', 'm': '示例'}],
    'groups': [{'order': 0, 'episodes': [{'id': 1, 'episodeNumber': 1, 'seasonNumber': 1}]}],
    'episodes': [{'provider': 'bilibili', 'episodeId': 'example-episode', 'title': '第1集', 'episodeIndex': 1}],
}
_EXTRA = {
    'search.media': {'season': 1}, 'search.metadata': {'provider': 'tmdb', 'keyword': _VALUES['keyword']},
    'danmaku.autoImport': {'mediaType': 'tv_series', 'season': 1, 'episode': '1-3'},
    'library.create': {'season': 1}, 'diagnostic.fallbackTrace': {'traceId': 'example-trace'},
    'scraper.update': {'searchTimeout': 30},
}
_TITLES = {'search': '在线搜索 · 选源与分集', 'danmaku': '弹幕 · 全自动搜索、直接导入与选集导入',
           'task': '任务 · 查询导入进度', 'catalog': '动作目录', 'library': '媒体库 · 本地搜索与管理',
           'system': '系统与 Token', 'scheduler': '定时任务', 'scraper': '弹幕源', 'diagnostic': '诊断与日志'}


def _document_actions(domain: str, post: dict) -> None:
    """为同一 POST 的各个动作生成可切换的请求体，保留九个真实入口。"""
    media = post['requestBody']['content']['application/json']
    examples = media['examples'] = {}
    # 扩展字段保留各动作独立的 JSON Schema，避免同名参数跨动作混用类型。
    schemas = post['x-action-schemas'] = {}
    rows = ['在请求体下拉框选择动作。`—` 表示无需该类参数。', '',
            '动作 | 用途 | 必填参数 | 可选参数 | 成功状态', '---|---|---|---|---']
    # 默认先展示只读请求，避免打开调试页就预填写操作。
    for (key, action), op in sorted(OPERATIONS.items(), key=lambda item: item[1].access in ('写', '高危')):
        if key != domain:
            continue
        fields = op.model.model_fields
        # Swagger 从整份 OpenAPI 文档解析 $ref；路径键中的斜杠按 JSON Pointer 转义。
        ref_template = f'#/paths/~1api~1control~1{domain}/post/x-action-schemas/{action}/$defs/{{model}}'
        schemas[action] = op.model.model_json_schema(by_alias=False, ref_template=ref_template)
        required = [name for name, field in fields.items() if field.is_required()]
        optional = [name for name in fields if name not in required]
        args = {name: _VALUES[name] for name in required if name in _VALUES}
        args.update(_EXTRA.get(f'{domain}.{action}', {}))
        examples[action] = {'summary': f'{op.summary} · {action} [{op.access}]',
                            'value': {'action': action, 'arguments': args}}
        rows.append(f'`{action}` | {op.summary}（{op.access}） | {", ".join(required) or "—"} | '
                    f'{", ".join(optional) or "—"} | {op.code}')
    if domain == 'danmaku':
        rows.insert(1, '\n`autoImport` 按关键词时必须传 mediaType，指定 episode 时必须传 season。`editedImport` 的 episodes 应使用分集查询返回的对象。')
        examples['autoImportTmdb'] = {'summary': '全自动搜索并导入 · TMDB 电影 ID [写]', 'value': {
            'action': 'autoImport', 'arguments': {'searchType': 'tmdb', 'searchTerm': '27205', 'mediaType': 'movie'}}}
    if domain == 'search':
        rows.insert(1, '\n`resultIndex` 是候选索引，不是集号。`episodes` 默认返回数组；includeFiltered 为 1 时读取 `data.episodes` 和 `data.filteredEpisodes`。`metadata` 需提供 keyword 或 id。')
        post['responses']['200']['content']['application/json']['examples'] = {
            'media': {'summary': '搜索候选（节选）', 'value': {'code': 200, 'missing': [], 'data': {
                'searchId': 'example-search', 'results': [{'resultIndex': 0, 'provider': 'bilibili',
                'mediaId': 'example-media', 'title': _VALUES['keyword']}]}}},
            'episodes': {'summary': '默认分集列表', 'value': {'code': 200, 'missing': [], 'data': _VALUES['episodes']}},
        }
    if '202' in post['responses']:
        post['responses']['202']['content']['application/json']['example'] = {
            'code': 202, 'missing': [], 'data': {'taskId': 'example-task', 'message': '任务已提交'}}
    post['summary'] = _TITLES[domain]
    post['description'] = '\n'.join(rows)


def build_control_api_openapi(app: FastAPI) -> dict:
    """生成仅包含外部控制 API 路由和 API Key 认证的独立 OpenAPI schema（带缓存）。"""

    if getattr(app, "_control_openapi_schema", None):
        return app._control_openapi_schema

    _doc_helper_paths = {"/api/control/openapi.json", "/api/control/docs"}
    control_routes = [
        route for route in app.routes
        if hasattr(route, 'path') and route.path.startswith('/api/control/')
        and route.path not in _doc_helper_paths
    ]

    schema = get_openapi(
        title="Misaka Danmaku External Control API",
        version="1.0.0",
        # 固定为 3.0.3：FastAPI 默认生成 OAS 3.1.0，但项目内置的旧版 swagger-ui-bundle
        # 解析 3.1.0 的 paths 失败，导致文档页显示 "No operations defined in spec!"。
        openapi_version="3.0.3",
        description=_GUIDE + '\n' + (
            "外部控制与 MCP 均只接受 `X-API-KEY` 请求头。各领域使用 POST，JSON 请求体只含 "
            "`action` 与 `arguments`。先向 `/api/control/catalog` 提交 "
            '`{"action":"list","arguments":{}}` 查询授权目录，再用 '
            '`{"action":"describe","arguments":{"domain":"task","action":"detail"}}` 获取单个操作契约。'
            "普通 JSON 结果按 `code` 和 `missing` 判断；204 空响应、SSE 等遵循原协议。"
        ),
        routes=control_routes,
    )

    # 领域路由在统一异常处理范围内鉴权，文档直接复用同一请求头契约。
    schema.setdefault("components", {})["securitySchemes"] = {
        api_key_scheme.scheme_name: jsonable_encoder(api_key_scheme.model, exclude_none=True),
    }
    for path, path_item in schema.get("paths", {}).items():
        if "post" in path_item:
            path_item["post"]["security"] = [{api_key_scheme.scheme_name: []}]
            _document_actions(path.rsplit('/', 1)[-1], path_item['post'])

    app._control_openapi_schema = schema
    return schema


def register_control_api_docs(app: FastAPI) -> None:
    """注册外部控制 API 的 openapi.json 与本地化 Swagger UI 文档路由。"""

    @app.get("/api/control/openapi.json", include_in_schema=False)
    async def control_api_openapi_json() -> JSONResponse:
        """外部控制API的独立 OpenAPI JSON"""
        return JSONResponse(content=build_control_api_openapi(app))

    @app.get("/api/control/docs", include_in_schema=False)
    async def custom_swagger_ui_html() -> HTMLResponse:
        """提供一个使用本地静态资源、部分汉化的 Swagger UI 页面。"""
        page = get_swagger_ui_html_cn(
            openapi_url="/api/control/openapi.json",
            title="Misaka Danmaku 外部控制 API 文档",
        )
        # 只增强外部控制文档，其他 Swagger 页保持原样。
        assets = ('<link rel="stylesheet" href="/static/swagger-ui/control-form.css">'
                  '<script src="/static/swagger-ui/control-form.js"></script>')
        return HTMLResponse(page.body.decode().replace('</body>', assets + '</body>'))
