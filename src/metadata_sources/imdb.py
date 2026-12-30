"""IMDb 元数据：第三方标题 API 与官网建议、详情双通道。"""
import asyncio
import json
import re
from typing import Any
from urllib.parse import quote

import httpx
from bs4 import BeautifulSoup
from fastapi import HTTPException, Request

from src.schemas import MetadataDetailsResponse, User
from src.services.service_container import get_database_service
from .base import BaseMetadataSource

_API = 'https://api.tiffara.com'
_SUGGEST = 'https://v3.sg.media-imdb.com/suggestion/titles/x/'
_ID = re.compile(r'tt[0-9]+')
_TYPES = {
    'movie': 'movie', 'feature': 'movie', 'tvmovie': 'movie', 'video': 'movie',
    'short': 'movie', 'tvseries': 'tv', 'tvminiseries': 'tv', 'tvspecial': 'tv', 'tvshort': 'tv',
}
_TITLE_QUERY = '''query Title($id: ID!) {
  title(id: $id) {
    id titleText { text } originalTitleText { text } titleType { id }
    releaseYear { year } primaryImage { url } akas(first: 50) { edges { node { text } } }
  }
}'''


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ''


def _obj(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _rows(value: Any) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _kind(value: str) -> str | None:
    # q 是面向用户的显示文字，qid 才是稳定的机器类型。
    return _TYPES.get(re.sub(r'[\s_-]', '', value.lower()))


def _matches(kind: str | None, requested: str | None) -> bool:
    if not requested or requested in ('multi', 'all', 'auto'):
        return True
    if requested in ('tv_series', 'series', 'variety', 'short_drama'):
        requested = 'tv'
    return kind == requested


def _title(row: dict, media_type: str | None) -> MetadataDetailsResponse | None:
    """逐条读取可选字段，未知类型、人物和缺图条目不会拖垮整个列表。"""
    identity = _text(row.get('id'))
    title = _text(row.get('primaryTitle')) or _text(row.get('l')) or _text(row.get('originalTitle'))
    kind = _kind(_text(row.get('qid')) or _text(row.get('type')) or _text(row.get('q')))
    if not _ID.fullmatch(identity) or not title or not kind or not _matches(kind, media_type):
        return None
    raw_year = str(row.get('startYear') or row.get('y') or '')
    year = int(raw_year) if re.fullmatch('[0-9]{4}', raw_year) else None
    image = _text(_obj(row.get('primaryImage')).get('url')) or _text(_obj(row.get('i')).get('imageUrl'))
    details = [f'年份: {year}'] if year else []
    if actors := _text(row.get('s')):
        details.append(f'演员: {actors}')
    genres = row.get('genres')
    if isinstance(genres, list) and genres:
        details.append('类型: ' + ', '.join(filter(None, map(_text, genres[:3]))))
    rating = _obj(row.get('rating')).get('aggregateRating')
    if isinstance(rating, (float, int)) and 0 < rating <= 10:
        details.append(f'评分: {rating:.1f}')
    original = _text(row.get('originalTitle'))
    return MetadataDetailsResponse(id=identity, imdbId=identity, provider='imdb', title=title, nameEn=title,
                                   type=kind, year=year, imageUrl=image or None, details=' / '.join(details),
                                   aliasesCn=[original] if original and original != title else [])


def _official_title(data: dict, identity: str, media_type: str | None) -> MetadataDetailsResponse | None:
    """官网 GraphQL 和页面内嵌数据使用同一标题结构。"""
    if data.get('id', identity) != identity:
        return None
    result = _title({
        'id': identity, 'primaryTitle': _obj(data.get('titleText')).get('text'),
        'originalTitle': _obj(data.get('originalTitleText')).get('text'),
        'primaryImage': data.get('primaryImage'), 'type': _obj(data.get('titleType')).get('id'),
        'startYear': _obj(data.get('releaseYear')).get('year'),
    }, media_type)
    if result:
        aliases = [_text(_obj(edge.get('node')).get('text')) for edge in _rows(_obj(data.get('akas')).get('edges'))]
        result.aliasesCn = list(dict.fromkeys(filter(None, result.aliasesCn + aliases)))
    return result


class ImdbMetadataSource(BaseMetadataSource):
    """保留已有配置键和统一元数据响应，不依赖 MoviePilot 运行环境。"""
    provider_name = 'imdb'
    config_keys = ['imdbUseApi', 'imdbEnableFallback']
    bool_config_keys = config_keys
    test_url = _SUGGEST + 'tt1375666.json'
    configurable_fields = {
        'imdbUseApi': {'label': '使用第三方 API', 'type': 'boolean', 'default': 'true'},
        'imdbEnableFallback': {'label': '启用兜底', 'type': 'boolean', 'default': 'true'},
    }

    async def _channels(self) -> tuple[bool, ...]:
        primary = str(await self.config_service.get('imdbUseApi', 'true')).lower() == 'true'
        fallback = str(await self.config_service.get('imdbEnableFallback', 'true')).lower() == 'true'
        return (primary, not primary) if fallback else (primary,)

    async def _client(self) -> httpx.AsyncClient:
        # 两通道共享本次请求的连接池及代理配置，切换代理后不复用旧连接。
        mode = await self.config_service.get('proxyMode', 'none')
        if mode == 'none' and str(await self.config_service.get('proxyEnabled', 'false')).lower() == 'true':
            mode = 'http_socks'
        proxy = None
        if mode == 'http_socks' and (url := await self.config_service.get('proxyUrl', '')):
            db = get_database_service()
            async with db.transaction():
                settings = await db.metadata_source.get_metadata_source_setting_by_name(self.provider_name)
            if settings and settings.get('useProxy'):
                proxy = url
        return httpx.AsyncClient(timeout=5, follow_redirects=True, proxy=proxy,
                                 headers={'Accept-Language': 'en-US,en;q=0.9', 'Accept': 'application/json, text/html'})

    async def _lookup(self, client: httpx.AsyncClient, api: bool, keyword: str,
                      media_type: str | None) -> list[MetadataDetailsResponse]:
        if api:
            response = await client.get(f'{_API}/search/titles', params={'query': keyword, 'limit': 20})
        else:
            response = await client.get(f'{_SUGGEST}{quote(keyword.lower(), safe="")}.json')
        response.raise_for_status()
        rows = _obj(response.json()).get('titles' if api else 'd')
        if not isinstance(rows, list):
            raise ValueError('IMDb 搜索结果缺少列表')
        return [item for row in _rows(rows) if (item := _title(row, media_type))]

    async def search(self, keyword: str, user: User, mediaType: str | None = None) -> list[MetadataDetailsResponse]:
        """查询电影或剧集；网络失败与正常无匹配分开处理。"""
        keyword = keyword.strip()
        if not keyword:
            return []
        responded = False
        async with await self._client() as client:
            for api in await self._channels():
                try:
                    results = await self._lookup(client, api, keyword, mediaType)
                    responded = True
                    if results:
                        return results
                except (httpx.HTTPError, ValueError) as exc:
                    self.logger.warning('IMDb %s搜索失败：%s', '第三方' if api else '官方', type(exc).__name__)
        if not responded:
            raise HTTPException(503, 'IMDb 搜索通道不可用，请检查网络及兜底设置')
        return []

    async def _api_details(self, client: httpx.AsyncClient, identity: str,
                           media_type: str | None) -> MetadataDetailsResponse | None:
        url = f'{_API}/titles/{identity}'
        response = await client.get(url)
        response.raise_for_status()
        result = _title(_obj(response.json()), media_type)
        if not result or result.id != identity:
            return None
        # 别名是增强字段，不能因单独的 AKA 失败丢掉已获取的详情。
        try:
            response = await client.get(url + '/akas', timeout=3)
            response.raise_for_status()
            aliases = [_text(row.get('text')) for row in _rows(_obj(response.json()).get('akas'))]
            result.aliasesCn = list(dict.fromkeys(filter(None, result.aliasesCn + aliases)))
        except (httpx.HTTPError, ValueError) as exc:
            self.logger.debug('IMDb 别名补充失败：%s', type(exc).__name__)
        return result

    async def _official_details(self, client: httpx.AsyncClient, identity: str,
                                media_type: str | None) -> MetadataDetailsResponse | None:
        # 详情页或 GraphQL 受限时，建议接口支持按 tt 编号精确获取基础信息。
        try:
            response = await client.post('https://caching.graphql.imdb.com/', timeout=3,
                                         json={'query': _TITLE_QUERY, 'variables': {'id': identity}})
            response.raise_for_status()
            data = _obj(_obj(response.json()).get('data')).get('title')
            if result := _official_title(_obj(data), identity, media_type):
                return result
        except (httpx.HTTPError, ValueError) as exc:
            self.logger.debug('IMDb 官方详情接口不可用：%s', type(exc).__name__)
        try:
            response = await client.get(f'https://www.imdb.com/title/{identity}/', timeout=3)
            response.raise_for_status()
            page = BeautifulSoup(response.text, 'html.parser')
            script = page.find('script', id='__NEXT_DATA__')
            if script and script.string:
                props = _obj(_obj(_obj(json.loads(script.string)).get('props')).get('pageProps'))
                data = {**_obj(props.get('aboveTheFoldData')), **_obj(props.get('mainColumnData'))}
                if result := _official_title(data, identity, media_type):
                    return result
            # 部分页面只有结构化电影/剧集数据，不依赖易变的样式类名。
            for block in page.find_all('script', type='application/ld+json'):
                try:
                    entry = _obj(json.loads(block.string or ''))
                except ValueError:
                    continue
                if entry.get('url') and f'/title/{identity}/' not in _text(entry['url']):
                    continue
                if result := _title({
                    'id': identity, 'primaryTitle': entry.get('name'), 'type': entry.get('@type'),
                    'originalTitle': entry.get('alternateName'), 'primaryImage': {'url': entry.get('image')},
                    'startYear': _text(entry.get('datePublished'))[:4],
                }, media_type):
                    return result
        except (httpx.HTTPError, ValueError) as exc:
            self.logger.debug('IMDb 详情网页不可用：%s', type(exc).__name__)
        rows = await self._lookup(client, False, identity, media_type)
        return next((row for row in rows if row.id == identity), None)

    async def get_details(self, item_id: str, user: User, mediaType: str | None = None) -> MetadataDetailsResponse | None:
        """按 IMDb 标识读取详情，拒绝误用相似片名或其他作品。"""
        identity = str(item_id).strip().lower()
        if identity.isascii() and identity.isdigit():
            identity = 'tt' + identity
        if not _ID.fullmatch(identity):
            return None
        async with await self._client() as client:
            for api in await self._channels():
                try:
                    method = self._api_details if api else self._official_details
                    if result := await method(client, identity, mediaType):
                        return result
                except (httpx.HTTPError, ValueError) as exc:
                    self.logger.warning('IMDb %s详情获取失败：%s', '第三方' if api else '官方', type(exc).__name__)
        return None

    async def search_aliases(self, keyword: str, user: User) -> set[str]:
        """详情不可达时保留搜索已确认的片名。"""
        aliases: set[str] = set()
        try:
            rows = await self.search(keyword, user)
            if rows:
                aliases.update([rows[0].title, *rows[0].aliasesCn])
                details = await self.get_details(rows[0].id, user)
                if details:
                    aliases.update([details.title, *details.aliasesCn])
        except (HTTPException, httpx.HTTPError, ValueError) as exc:
            self.logger.warning('IMDb 辅助搜索不可用：%s', type(exc).__name__)
        return aliases

    async def check_connectivity(self) -> dict[str, str]:
        """用已知作品验证实际搜索通道，不把配置可读当成连接成功。"""
        try:
            async with await self._client() as client:
                for i, api in enumerate(await self._channels()):
                    try:
                        async with asyncio.timeout(3):
                            rows = await self._lookup(client, api, 'Inception', 'movie')
                    except (TimeoutError, httpx.HTTPError, ValueError):
                        continue
                    if any(row.id == 'tt1375666' for row in rows):
                        mode = '第三方 API' if api else 'IMDb 官方建议'
                        return {'code': 'ok', 'message': ('主通道不可用，兜底成功：' if i else '搜索可用：') + mode}
        except (ValueError, httpx.HTTPError, ImportError) as exc:
            self.logger.warning('IMDb 客户端初始化失败：%s', type(exc).__name__)
        return {'code': 'error', 'message': 'IMDb 搜索未通过验证，请检查网络、代理和兜底设置'}

    async def execute_action(self, action_name: str, payload: dict[str, Any], user: User, request: Request) -> Any:
        """IMDb 没有自定义操作。"""
        raise NotImplementedError(f"源 '{self.provider_name}' 不支持任何自定义操作。")
