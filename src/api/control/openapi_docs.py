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
from src.utils.misc.swagger_cn import get_swagger_ui_html_cn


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
        description=(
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
    for path_item in schema.get("paths", {}).values():
        if "post" in path_item:
            path_item["post"]["security"] = [{api_key_scheme.scheme_name: []}]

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
        return get_swagger_ui_html_cn(
            openapi_url="/api/control/openapi.json",
            title="Misaka Danmaku 外部控制 API 文档",
        )
