"""桌宠市场公开目录与只读资源代理；不执行、不解压第三方内容。"""

import asyncio
import ipaddress
import json
import re
import socket
import unicodedata
from urllib.parse import unquote, urljoin, urlsplit

import aiohttp

from src.services.cache_service import get_cache_service


_CODEX = 'https://codex-pets.net'
_OPEN = 'https://openpets.dev'
_DEX = 'https://petdex.dev'
_MANIFEST = _DEX + '/api/manifest/v2'
_CATALOG = _OPEN + '/pets/catalog.v3'
_CDN = 'assets.petdex.dev'
_HOSTS = {'codex-pets.net', 'openpets.dev', 'zip.openpets.dev', 'petdex.dev', _CDN}
_IDS = {'codex-pets': r'[a-zA-Z0-9_-]{1,128}', 'openpets': r'[a-z0-9][a-z0-9_-]{0,63}',
        'petdex': r'[a-z0-9][a-z0-9-]{0,62}'}
_MAX = 8 * 1024 * 1024
_SLOTS = asyncio.Semaphore(6)


class _PublicResolver(aiohttp.ThreadedResolver):
    """在连接器内直接过滤解析结果，避免检查后再次解析。"""

    async def resolve(self, host: str, port: int = 0, family: int = socket.AF_INET) -> list:
        """拒绝非公网地址和组播地址。"""
        results = await super().resolve(host, port, family)
        for entry in results:
            address = ipaddress.ip_address(entry['host'])
            if not address.is_global or address.is_multicast:
                raise ValueError('市场地址不是公网地址')
        return results


def _url(value: str, host: str, prefix: str = '/') -> str:
    if not isinstance(value, str) or len(value) > 2048 or re.search(r'[\x00-\x20\x7f\\#]', value):
        raise ValueError('市场地址无效')
    parts = urlsplit(value)
    path = unquote(parts.path or '/')
    if (parts.scheme != 'https' or host not in _HOSTS or parts.netloc != host
            or not path.startswith(prefix) or '\\' in path or '%' in path
            or any(segment in {'.', '..'} for segment in path.split('/'))):
        raise ValueError('市场地址不受信任')
    return value


async def _read(client: aiohttp.ClientSession, url: str, limit: int = _MAX, params: dict | None = None) -> bytes:
    _url(url, urlsplit(url).netloc)
    async with _SLOTS, client.get(url, params=params, allow_redirects=False) as response:
        # 仅清单接口允许一次官方 CDN 跳转，不携带原查询参数。
        if url == _MANIFEST and response.status in (307, 308):
            target = _url(response.headers.get('Location', ''), _CDN, '/manifests/')
        else:
            if response.status != 200:
                raise ValueError(f'市场请求失败（HTTP {response.status}）')
            if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
                raise ValueError('市场响应编码不受支持')
            if (response.content_length or 0) > limit:
                raise ValueError('市场响应过大')
            data = bytearray()
            async for chunk in response.content.iter_chunked(65536):
                if len(data) + len(chunk) > limit:
                    raise ValueError('市场响应过大')
                data.extend(chunk)
            return bytes(data)
    return await _read(client, target, limit)


async def _json(client: aiohttp.ClientSession, url: str, params: dict | None = None) -> dict:
    raw = await _read(client, url, _MAX if url == _MANIFEST else 2 * 1024 * 1024, params)
    try:
        data = await asyncio.to_thread(json.loads, raw)
    except (ValueError, RecursionError) as exc:
        raise ValueError('市场目录无法解析') from exc
    if not isinstance(data, dict):
        raise ValueError('市场目录无效')
    return data


def _id(market: str, value: str) -> str:
    if (not isinstance(value, str) or not re.fullmatch(_IDS[market], value)
            or (market == 'openpets' and value == 'builtin')):
        raise ValueError('形象标识无效')
    return value


def _text(value: str | None, limit: int = 200) -> str:
    if value is None:
        return ''
    if not isinstance(value, str):
        raise ValueError('市场文本格式无效')
    return value.strip()[:limit].encode('utf-8', 'replace').decode()


def _preview(market: str, value: str) -> str:
    if market == 'codex-pets':
        return _url(value, 'codex-pets.net', '/assets/pets/')
    if market == 'openpets':
        return _url(value, 'openpets.dev', '/pets/')
    return _url(value, _CDN)


def _summary(market: str, row: dict) -> tuple[dict, str]:
    key = _id(market, row['slug' if market == 'petdex' else 'id'])
    name = _text(row['displayName'], 120)
    if not name:
        raise ValueError('市场形象缺少名称')
    if market == 'openpets':
        path = urlsplit(_url(row['zip'], 'zip.openpets.dev', '/pets/')).path
        match = re.fullmatch(r'/pets/([a-zA-Z0-9_-]+)/' + re.escape(key) + r'\.zip', path)
        if not match:
            raise ValueError('市场下载地址与形象不符')
        source = f'{_OPEN}/pets/{match[1]}'
        author, candidates = row.get('author'), [row.get('thumbnail')]
    elif market == 'petdex':
        source = f'{_DEX}/pets/{key}'
        author = (row.get('submittedBy') or {}).get('name')
        candidates = [row.get('spritesheetPath')]
    else:
        source = f'{_CODEX}/#/pets/{key}'
        author = row.get('ownerName') or row.get('ownerHandle')
        candidates = [row.get('posterUrl'), row.get('previewUrl')]
    preview = ''
    for value in candidates:
        if isinstance(value, str) and value:
            try:
                preview = _preview(market, urljoin(_CODEX, value) if market == 'codex-pets' else value)
                break
            except ValueError:
                continue
    return {'id': key, 'name': name, 'author': _text(author), 'description': _text(row.get('description'), 2000),
            'license': _text(row.get('license')), 'preview': bool(preview), 'sourceUrl': source}, preview


def _normalize(text: str) -> str:
    return unicodedata.normalize('NFKC', text).casefold()


def _index(data: dict, search: bool) -> int:
    size, total = data['pageSize'], data['total']
    if (data['version'] != 3 or type(size) is not int or not 1 <= size <= 1000
            or type(total) is not int or not 0 <= total <= 20000 or not data['generatedAt']):
        raise ValueError('OpenPets 索引无效')
    count = (total + size - 1) // size
    prefix = 'search-page' if search else 'page'
    if count > 200 or data['pages'] != [f'{_CATALOG}/{prefix}-{i:03}.json' for i in range(count)]:
        raise ValueError('OpenPets 分页地址无效')
    return size


async def _open_page(client: aiohttp.ClientSession, index: dict, number: int) -> list[dict]:
    data = await _json(client, index['pages'][number])
    size = index['pageSize']
    rows = data['pets']
    if (data['version'] != 3 or data['page'] != number or data['pageSize'] != size or not isinstance(rows, list)
            or len(rows) != min(size, index['total'] - number * size)):
        raise ValueError('OpenPets 分页与索引不符')
    return rows


async def _open_rows(client: aiohttp.ClientSession, keyword: str, offset: int, size: int,
                     *, exact: bool = False) -> tuple[list[dict], bool]:
    index = await _json(client, _CATALOG + '.json')
    chunk = _index(index, False)
    total = index['total']
    if keyword:
        search = await _json(client, _CATALOG + '/search.json')
        _index(search, True)
        if search['generatedAt'] != index['generatedAt'] or search['total'] != total:
            raise ValueError('OpenPets 目录已更新，请刷新')
        terms = _normalize(keyword).split()
        matches = []
        # 只读取轻量索引分片，找到当前页和下一条后即可停止。
        for number in range(len(search['pages'])):
            for row in await _open_page(client, search, number):
                key = _id('openpets', row['id'])
                text = _normalize(f"{key} {_text(row['displayName'])} {_text(row['searchText'], 20000)}")
                if (key == keyword if exact else all(term in text for term in terms)):
                    page = row['catalogPage']
                    if type(page) is not int or not 0 <= page < len(index['pages']):
                        raise ValueError('OpenPets 搜索映射无效')
                    matches.append((page, key))
            if len(matches) > offset + size or (exact and matches):
                break
        total = len(matches)
        selected = matches[offset:offset + size]
    else:
        selected = [divmod(i, chunk) for i in range(offset, min(offset + size, total))]
    pages = {}
    result = []
    for number, position in selected:
        if number not in pages:
            rows = await _open_page(client, index, number)
            pages[number] = {row['id']: row for row in rows} if keyword else rows
        result.append(pages[number][position])
    return result, offset + size < total


async def _rows(client: aiohttp.ClientSession, market: str, keyword: str, page: int, size: int) -> tuple[list, bool]:
    offset = (page - 1) * size
    if market == 'openpets':
        return await _open_rows(client, keyword, offset, size)
    params = {'q': keyword} if keyword else {}
    if market == 'codex-pets':
        data = await _json(client, _CODEX + '/api/pets', dict(params, page=page, pageSize=size))
        if (data['page'] != page or data['pageSize'] != size or type(data['total']) is not int
                or data['total'] < len(data['pets'])):
            raise ValueError('Codex Pets 分页无效')
        more = offset + size < data['total']
    else:
        data = await _json(client, _DEX + '/api/pets/search', dict(params, cursor=offset, limit=size,
                                                                  sort='alpha', includeMeta=1))
        cursor = data['nextCursor']
        more = cursor is not None
        if more and (type(cursor) is not int or cursor <= offset or cursor != offset + len(data['pets'])):
            raise ValueError('Petdex 分页无效')
    if not isinstance(data['pets'], list) or len(data['pets']) > size:
        raise ValueError('市场列表无效')
    return data['pets'], more


async def _dex_asset(client: aiohttp.ClientSession, key: str, preview: bool) -> str:
    data = await _json(client, _MANIFEST)
    fields = ['slug', 'displayName', 'kind', 'submittedBy', 'spritesheet', 'petJson', 'zip', 'spriteVersionNumber']
    rows = data['pets']
    if (data['v'] != 2 or data['fields'] != fields or not isinstance(rows, list)
            or data['total'] != len(rows) or len(rows) > 20000):
        raise ValueError('Petdex 素材清单无效')
    base = _url(data['assetBase'], _CDN).rstrip('/') + '/'
    for row in rows:
        if isinstance(row, list) and len(row) == len(fields) and row[0] == key:
            path = row[4] if preview else row[6] or row[4]
            if not isinstance(path, str) or not path:
                raise ValueError('Petdex 素材地址无效')
            return _url(urljoin(base, path), _CDN)
    raise ValueError('形象不存在或已下架')


async def _locate(client: aiohttp.ClientSession, market: str, key: str, preview: bool) -> str:
    if not preview:
        if market == 'codex-pets':
            return f'{_CODEX}/api/pets/{key}/download'
        if market == 'petdex':
            return await _dex_asset(client, key, False)
    cache = get_cache_service()
    try:
        entry = await cache.get(f'{market}:{key}', region='pet_market') if cache else None
    except Exception:
        # 外部缓存短时不可用不应阻止从公开目录重新定位。
        entry = None
    if entry:
        if preview and entry.get('preview'):
            return _preview(market, entry['preview'])
        if not preview:
            return _url(entry['zip'], 'zip.openpets.dev', '/pets/')
    # 目录定位信息只是优化，过期或跨进程时从官方目录按标识重新定位。
    if market == 'petdex':
        return await _dex_asset(client, key, True)
    if market == 'openpets':
        rows, _ = await _open_rows(client, key, 0, 1, exact=True)
    else:
        rows, _ = await _rows(client, market, key, 1, 8)
    for row in rows:
        if row.get('id') == key:
            _, image = _summary(market, row)
            if not preview or image:
                return image if preview else row['zip']
    raise ValueError('形象资源不可用，请刷新目录')


def _client() -> aiohttp.ClientSession:
    return aiohttp.ClientSession(connector=aiohttp.TCPConnector(resolver=_PublicResolver()),
                                 cookie_jar=aiohttp.DummyCookieJar(), trust_env=False, auto_decompress=False,
                                 headers={'Accept-Encoding': 'identity'}, timeout=aiohttp.ClientTimeout(total=20))


async def list_items(market: str, keyword: str, page: int, page_size: int) -> dict:
    """按一基页码检索公开目录，只输出展示字段与预览可用性。"""
    if (not isinstance(market, str) or market not in _IDS or not isinstance(keyword, str) or len(keyword) > 200 or type(page) is not int
            or not 1 <= page <= 20000 or type(page_size) is not int or not 1 <= page_size <= 50):
        raise ValueError('市场查询参数无效')
    try:
        async with asyncio.timeout(30), _client() as client:
            rows, more = await _rows(client, market, keyword.strip(), page, page_size)
            items = []
            cache = get_cache_service()
            entries = {}
            for row in rows:
                item, image = _summary(market, row)
                items.append(item)
                if cache and (image or market == 'openpets'):
                    entry = {'preview': image, 'zip': row['zip'] if market == 'openpets' else ''}
                    entries[f"{market}:{item['id']}"] = (entry, 300)
            if entries:
                # 只批量保存已验证的定位信息，不持久化素材或查询词。
                try:
                    await cache.set_many(entries, region='pet_market')
                except Exception:
                    pass  # 缓存失败不影响本次查询，下载时可按标识重新定位。
            return {'items': items, 'hasMore': more}
    except (aiohttp.ClientError, OSError, TimeoutError, RuntimeError, TypeError, KeyError, IndexError, AttributeError) as exc:
        raise ValueError('市场目录暂不可用，请稍后重试') from exc


async def get_asset(market: str, item_id: str, preview: bool) -> tuple[bytes, str]:
    """按市场及形象标识获取有界二进制，预览只接受 WebP 或 PNG。"""
    if not isinstance(market, str) or market not in _IDS or type(preview) is not bool:
        raise ValueError('市场资源参数无效')
    key = _id(market, item_id)
    try:
        async with asyncio.timeout(30), _client() as client:
            url = await _locate(client, market, key, preview)
            data = await _read(client, url)
    except (aiohttp.ClientError, OSError, TimeoutError, RuntimeError, TypeError, KeyError, IndexError, AttributeError) as exc:
        raise ValueError('市场资源暂不可用，请稍后重试') from exc
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return data, 'image/png'
    if data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        return data, 'image/webp'
    if not preview and data.startswith(b'PK\x03\x04'):
        return data, 'application/zip'
    raise ValueError('市场资源格式不受支持')
