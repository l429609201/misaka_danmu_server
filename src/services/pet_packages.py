"""形象包的内存编解码；只重建白名单资源，不落盘、不加载脚本。"""

import base64
import io
import json
import re
import stat
import struct
import zipfile
import zlib
from pathlib import PurePosixPath

from PIL import Image, ImageDraw

from src.schemas.assistant_pets import MAX_BYTES, MAX_UPLOAD, SLOTS

_MANIFEST = 'misaka-pet.json'
_LAYOUTS = {(1536, 1872): 1, (1536, 2288): 2}
_MAX_FILES = 512
_MAX_EXPANDED = 64 * 1024 * 1024
_MAX_JSON = 2 * 1024 * 1024
_MAX_PIXELS = 64 * 1024 * 1024
_IMAGE_TYPES = {'.png': 'PNG', '.webp': 'WEBP'}


def _path(value: str) -> str:
    # 同时按 ZIP 路径和浏览器 URL 路径校验，避免二次解码和跨目录引用。
    if (not isinstance(value, str) or len(value) > 240 or re.search(r'[\x00-\x1f\x7f\\:%?#]', value)
            or any(part.strip() in ('', '.', '..') for part in value.split('/'))):
        raise ValueError('形象资源路径无效')
    return value


def _resolve(parent: str, ref: str) -> str:
    if isinstance(ref, str):
        ref = ref.removeprefix('./')
    return _path(str(PurePosixPath(parent).parent / _path(ref)))


def _unzip(data: bytes) -> dict[str, bytes]:
    # ZipFile 构造时即为每个目录项分配对象，先对中央目录标记数量设上限。
    if not data.startswith(b'PK\x03\x04') or data.count(b'PK\x01\x02') > _MAX_FILES:
        raise ValueError('ZIP 格式错误或文件过多')
    files = {}
    seen = set()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if len(entries) > _MAX_FILES or sum(e.file_size for e in entries) > _MAX_EXPANDED:
            raise ValueError('形象包解压后过大')
        for entry in entries:
            path = _path(entry.orig_filename.removesuffix('/'))
            kind = stat.S_IFMT(entry.external_attr >> 16)
            if (path.casefold() in seen or entry.flag_bits & 1
                    or kind not in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG)
                    or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError('形象包包含重复、加密、链接或不支持的条目')
            seen.add(path.casefold())
            if entry.is_dir() or path.startswith('__MACOSX/'):
                continue
            if path.lower().endswith(('.json', '.png', '.webp', '.moc3')):
                if path.lower().endswith('.json') and entry.file_size > _MAX_JSON:
                    raise ValueError('形象包 JSON 过大')
                # 不使用无界 read()，即使中央目录伪造了过小的解压尺寸也限制解码器输出。
                with archive.open(entry) as stream:
                    content = stream.read(entry.file_size + 1)
                if len(content) != entry.file_size:
                    raise ValueError('ZIP 条目大小不符')
                files[path] = content
    return files


def _zip(files: dict[str, bytes]) -> bytes:
    if (len(files) > _MAX_FILES or sum(map(len, files.values())) > _MAX_EXPANDED
            or any(len(content) > _MAX_JSON for path, content in files.items() if path.lower().endswith('.json'))):
        raise ValueError('转换后资源过多或过大')
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for path, content in files.items():
            archive.writestr(path, content)
    if output.tell() > MAX_UPLOAD:
        raise ValueError('转换后形象包超过 32 MiB')
    return output.getvalue()


def _dump(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()


def _object(pairs: list[tuple]) -> dict:
    value = dict(pairs)
    if len(value) != len(pairs) or value.keys() & {'__proto__', 'constructor', 'prototype'}:
        raise ValueError('形象包 JSON 键无效')
    return value


def _json(data: bytes) -> dict:
    value = json.loads(data.decode('utf-8-sig'), object_pairs_hook=_object)
    if not isinstance(value, dict):
        raise ValueError('形象包 JSON 应为对象')
    # 禁止非有限数和孤立代理项穿透至浏览器或持久化层。
    _dump(value)
    return value


def _unique(paths: list[str]) -> str | None:
    if len(paths) > 1:
        raise ValueError('形象包中存在多个候选文件')
    return paths[0] if paths else None


def _encode(image: Image.Image, fmt: str = 'WEBP') -> bytes:
    output = io.BytesIO()
    image.info.clear()
    image.save(output, fmt, lossless=True, method=2)
    return output.getvalue()


def _uri(image: Image.Image, slot: str) -> str:
    if slot == 'walk' and image.width % 7:
        raise ValueError('行走图须为七格横条')
    image.thumbnail((3584 if slot == 'walk' else 768, 960))
    if slot == 'walk' and image.width % 7:
        image = image.resize((max(7, image.width - image.width % 7), image.height))
    return 'data:image/webp;base64,' + base64.b64encode(_encode(image)).decode('ascii')


def _placeholder() -> Image.Image:
    image = Image.new('RGBA', (128, 128))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((8, 24, 120, 108), 32, fill='#7085e6')
    for x in (43, 85):
        draw.ellipse((x - 5, 50, x + 5, 66), fill='white')
    draw.arc((47, 62, 81, 87), 15, 165, 'white', 4)
    return image


class _Package:
    """逐张解码，限制累计像素预算，重复引用同样计费。"""

    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.pixels = 0
        self.assets = {}

    def image(self, path: str) -> Image.Image:
        """限定真实格式和静态画布，不把原图元数据带入新包。"""
        fmt = _IMAGE_TYPES.get(PurePosixPath(path).suffix.lower())
        if not fmt or path not in self.files:
            raise ValueError('图片缺失或格式无效')
        with Image.open(io.BytesIO(self.files[path]), formats=[fmt]) as image:
            self.pixels += image.width * image.height
            if (max(image.size) > 4096 or self.pixels > _MAX_PIXELS
                    or getattr(image, 'is_animated', False)):
                raise ValueError('仅支持尺寸受限的静态图片')
            return image.convert('RGBA')

    def slots(self, manifest: dict, parent: str, auto: bool) -> dict[str, str]:
        """清单中的图片数组按从底到顶的顺序合成，未声明时识别同名槽位。"""
        refs = manifest.get('images', manifest.get('layers', {}))
        if isinstance(refs, list):
            refs = {'idle': refs}
        if not isinstance(refs, dict) or refs.keys() - SLOTS:
            raise ValueError('形象槽位无效')
        if not refs and auto:
            names = {slot.lower(): slot for slot in SLOTS}
            paths = [PurePosixPath(path) for path in self.files if path.lower().endswith(('.png', '.webp'))]
            for path in paths:
                slot = names.get(path.stem.lower())
                if slot:
                    if slot in refs:
                        raise ValueError('形象槽位重复')
                    refs[slot] = str(path)
            if not refs and len(paths) == 1:
                refs['idle'] = str(paths[0])
            parent = ''
        images = {}
        for slot, ref in refs.items():
            layers = ref if isinstance(ref, list) else [ref]
            if not 1 <= len(layers) <= 16:
                raise ValueError('分层数量无效')
            canvas = self.image(_resolve(parent, layers[0]))
            for layer in layers[1:]:
                overlay = self.image(_resolve(parent, layer))
                if overlay.size != canvas.size:
                    raise ValueError('分层图片的画布尺寸必须一致')
                canvas.alpha_composite(overlay)
            images[slot] = _uri(canvas, slot)
            if sum(map(len, images.values())) > MAX_BYTES:
                raise ValueError('形象槽位图片过大')
        return images

    def model(self, path: str) -> None:
        """按 Cubism 清单逐项验证，重建资源引用，排除声音及非标准入口。"""
        model = _json(self.files[path])
        refs = model.get('FileReferences')
        if model.get('Version') != 3 or not isinstance(refs, dict):
            raise ValueError('无效的 Cubism 3 清单')
        textures = refs.get('Textures')
        if not isinstance(textures, list) or not textures or len(textures) > 32:
            raise ValueError('模型缺少纹理或纹理过多')

        def include(ref: str, suffix: str) -> str:
            resource = _resolve(path, ref)
            if not resource.lower().endswith(suffix) or resource not in self.files:
                raise ValueError('模型引用缺失或类型不符')
            if resource not in self.assets:
                data = self.files[resource]
                if suffix == '.moc3':
                    if not data.startswith(b'MOC3') or len(data) < 64:
                        raise ValueError('无效的 MOC3 文件')
                elif suffix == '.png':
                    data = _encode(self.image(resource), 'PNG')
                else:
                    data = _dump(_json(data))
                self.assets[resource] = data
            return ref.removeprefix('./')

        clean = {'Moc': include(refs.get('Moc'), '.moc3'),
                 'Textures': [include(ref, '.png') for ref in textures]}
        for field, suffix in (('Physics', '.physics3.json'), ('Pose', '.pose3.json'),
                              ('DisplayInfo', '.cdi3.json'), ('UserData', '.userdata3.json')):
            if field in refs:
                clean[field] = include(refs[field], suffix)
        motions = refs.get('Motions', {})
        expressions = refs.get('Expressions', [])
        if (not isinstance(motions, dict) or not isinstance(expressions, list)
                or len(motions) > _MAX_FILES or len(expressions) > _MAX_FILES):
            raise ValueError('模型动作或表情格式无效')
        count = 0
        for group, entries in motions.items():
            if not isinstance(entries, list) or len(group) > 100 or count + len(entries) > _MAX_FILES:
                raise ValueError('模型动作组无效')
            count += len(entries)
            for entry in entries:
                if not isinstance(entry, dict):
                    raise ValueError('模型动作无效')
                entry.pop('Sound', None)
                entry['File'] = include(entry.get('File'), '.motion3.json')
        for entry in expressions:
            if not isinstance(entry, dict) or not isinstance(entry.get('Name'), str):
                raise ValueError('模型表情无效')
            entry['File'] = include(entry.get('File'), '.exp3.json')
        clean.update(Motions=motions, Expressions=expressions)
        model['FileReferences'] = clean
        self.assets[path] = _dump(model)


def _actions(config: dict) -> dict[str, str]:
    actions = config.get('actions', {})
    if not isinstance(actions, dict) or any(
        not isinstance(value, str) or not value.strip() or len(value) > 100 for value in actions.values()
    ):
        raise ValueError('动作映射无效')
    return actions


def _parse(data: bytes, filename: str) -> tuple[dict, bytes | None]:
    source = PurePosixPath(filename)
    raw = source.suffix.lower() in _IMAGE_TYPES
    if raw:
        stem = 'spritesheet' if source.stem.lower().split('.')[-1] == 'spritesheet' else 'idle'
        files = {stem + source.suffix.lower(): data}
    elif source.suffix.lower() == '.zip':
        files = _unzip(data)
    else:
        raise ValueError('只支持 ZIP、PNG 或 WebP')
    package = _Package(files)
    manifest_path = _unique([p for p in files if PurePosixPath(p).name.lower() in (_MANIFEST, 'pet.json')])
    manifest = _json(files[manifest_path]) if manifest_path else {}
    name = manifest.get('displayName') or manifest.get('name') or source.stem.removesuffix('.spritesheet')
    if not isinstance(name, str) or not name.strip():
        raise ValueError('形象名称无效')
    pet = {'name': name.strip()[:40]}
    mode = manifest.get('mode')
    model = _unique([p for p in files if p.endswith('.model3.json')])
    parent = manifest_path or ''
    sheet = None
    if 'spritesheetPath' in manifest:
        sheet = _resolve(parent, manifest['spritesheetPath'])
    elif not model:
        sheet = _unique([p for p in files if PurePosixPath(p).name.lower() in ('spritesheet.webp', 'spritesheet.png')])
    image = None
    if not sheet and (raw or (len(files) == 1 and not manifest and not model)):
        single = next(iter(files))
        image = package.image(single)
        if image.size in _LAYOUTS:
            sheet = single
        else:
            return dict(**pet, mode='renderer', images={'idle': _uri(image, 'idle')}, managed=False), None

    if sheet:
        if model or mode not in (None, 'codex'):
            raise ValueError('形象包类型冲突')
        image = image or package.image(sheet)
        version = _LAYOUTS.get(image.size)
        # 仅清单明确指定或名为 spritesheet 的等比整格图允许缩放，避免误判普通立绘。
        if not version and image.width % 8 == 0:
            for (width, height), candidate in _LAYOUTS.items():
                if image.height % (height // 208) == 0 and image.width * height == image.height * width:
                    version = candidate
                    image = image.resize((width, height), Image.Resampling.NEAREST)
                    break
        config = manifest.get('codex', {})
        if not version or not isinstance(config, dict):
            raise ValueError('Codex 精灵图必须为 1536×1872、1536×2288 或对应等比整格图')
        for declared in (manifest.get('spriteVersionNumber', version), config.get('version', version)):
            if type(declared) is not int or declared != version:
                raise ValueError('Codex 版本与精灵图不匹配')
        random_idle = config.get('randomIdle', True)
        if not isinstance(random_idle, bool):
            raise ValueError('随机待机开关无效')
        images = package.slots(manifest, parent, False)
        if 'idle' not in images:
            images['idle'] = _uri(image.crop((0, 0, 192, 208)), 'idle')
        package.assets['spritesheet.webp'] = _encode(image)
        pet.update(mode='codex', codex=dict(version=version, actions=_actions(config), randomIdle=random_idle))
    elif model or mode == 'live2d':
        config = manifest.get('live', {})
        if mode not in (None, 'live2d') or not isinstance(config, dict):
            raise ValueError('模型配置不匹配')
        if model:
            if 'path' in config and _resolve(parent, config['path']) != model:
                raise ValueError('模型路径与清单不匹配')
            package.model(model)
        else:
            # 旧的手填模式仅引用管理员已配置的相对地址，绝不读取服务器文件。
            model = _path(config.get('path'))
            if PurePosixPath(parent).name != _MANIFEST or not re.fullmatch(r'[\w ./-]+\.model3\.json', model):
                raise ValueError('手填模型路径无效')
        images = package.slots(manifest, parent, False)
        if 'idle' not in images:
            idle = _unique([p for p in files if p not in package.assets and PurePosixPath(p).name.lower()
                            in ('idle.webp', 'idle.png')])
            images['idle'] = _uri(package.image(idle) if idle else _placeholder(), 'idle')
        pet.update(mode='live2d', live=dict(path=model, actions=_actions(config)))
    else:
        images = package.slots(manifest, parent, True)
        if mode not in (None, 'renderer', 'stage') or 'idle' not in images or 'spriteVersionNumber' in manifest:
            raise ValueError('未识别形象类型或缺少待机图')
        pet['mode'] = mode or ('stage' if images.keys() & {'walk', 'peekLeft', 'peekRight'} else 'renderer')
    if sum(map(len, images.values())) > MAX_BYTES:
        raise ValueError('形象槽位图片过大')
    pet.update(images=images, managed=bool(package.assets))
    return pet, _zip(package.assets) if package.assets else None


def parse_package(data: bytes, filename: str) -> tuple[dict, bytes | None]:
    """导入独立图片或 ZIP，返回形象配置和仅含可信类型的本地资产包。"""
    if not data or len(data) > MAX_UPLOAD:
        raise ValueError('形象包不能为空或超过 32 MiB')
    try:
        return _parse(data, filename)
    except (zipfile.BadZipFile, zlib.error, struct.error, OSError, EOFError, SyntaxError,
            Image.DecompressionBombError, RecursionError, OverflowError, UnicodeError,
            json.JSONDecodeError, NotImplementedError) as exc:
        raise ValueError('形象包、图片或 JSON 格式损坏') from exc


def export_package(pet: dict, assets: bytes | None) -> bytes:
    """导出本地已清洗资源与配置，不携带服务器编号、托管标记或个人偏好。"""
    files = _unzip(assets) if assets is not None else {}
    if pet['mode'] == 'codex' and 'spritesheet.webp' not in files:
        raise ValueError('缺少 Codex 精灵图')
    if pet['mode'] == 'live2d' and (assets is not None or pet.get('managed')) and pet['live']['path'] not in files:
        raise ValueError('缺少托管模型')
    manifest = {k: pet[k] for k in ('mode', 'name', 'live', 'codex') if pet.get(k) is not None}
    if 'codex' in manifest:
        manifest.update(spritesheetPath='spritesheet.webp', spriteVersionNumber=pet['codex']['version'])
    refs = {}
    # 选择模型未占用的目录，避免预览图覆盖同名纹理。
    roots = {p.split('/')[0].casefold() for p in files}
    folder = 'misaka-images'
    if folder in roots:
        folder = next(f'misaka-images-{i}' for i in range(len(roots) + 1) if f'misaka-images-{i}' not in roots)
    for slot, value in pet['images'].items():
        prefix, payload = value.split(',', 1)
        if slot not in SLOTS or prefix not in ('data:image/webp;base64', 'data:image/png;base64'):
            raise ValueError('无效的槽位或图片格式')
        ext = 'png' if prefix == 'data:image/png;base64' else 'webp'
        refs[slot] = f'{folder}/{slot}.{ext}'
        files[refs[slot]] = base64.b64decode(payload, validate=True)
    files[_MANIFEST] = _dump(dict(**manifest, images=refs))
    return _zip(files)
