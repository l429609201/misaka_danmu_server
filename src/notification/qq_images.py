"""QQ 通知图片的内存校验、转码和渠道测试海报。"""

import asyncio
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont, ImageOps

from src.workflows.image_resources import load_image_bytes

_MAX_INPUT = 20 * 1024 * 1024
_MAX_PIXELS = 24_000_000
_SUPPORTED = ("WEBP", "JPEG", "PNG", "GIF")
# 按十进制 MB 留足余量，两个接口均要求严格小于上限。
_SEPARATE_LIMIT = 5_000_000
_INLINE_LIMIT = 10_000_000


def _prepare(raw: bytes, separate: bool) -> bytes:
    if not raw or len(raw) > _MAX_INPUT:
        raise ValueError("QQ 图片为空或超过读取上限")
    limit = _SEPARATE_LIMIT if separate else _INLINE_LIMIT
    # 仅启用常见位图解码器，避免让外部内容触发依赖外部程序的插件。
    formats = (*_SUPPORTED, "BMP")
    with Image.open(BytesIO(raw), formats=formats) as source:
        if source.width * source.height > _MAX_PIXELS or max(source.size) > 16384:
            raise ValueError("QQ 图片尺寸过大")
        source.verify()

    # verify 不解码像素，重新打开并实际解码；原样发送的动图还要检查后续帧。
    with Image.open(BytesIO(raw), formats=formats) as source:
        source.load()
        if not separate and source.format in _SUPPORTED and len(raw) < limit:
            if not getattr(source, "is_animated", False):
                return raw
            pixels = source.width * source.height
            for index in range(1, 501):
                try:
                    source.seek(index)
                except EOFError:
                    return raw
                pixels += source.width * source.height
                if index == 500 or pixels > 80_000_000:
                    raise ValueError("QQ 动图解码量过大")
                source.load()

        # 独立图片仅发送静态像素，不透传外部元数据或附加内容。
        frame = ImageOps.exif_transpose(source)
        frame.thumbnail((2560, 2560), Image.Resampling.LANCZOS)
        rgba = frame.convert("RGBA")
        rgba.info.clear()
        if source.format == "PNG" or rgba.getextrema()[3][0] < 255:
            output = BytesIO()
            rgba.save(output, "PNG")
            if output.tell() < limit:
                return output.getvalue()

        # PNG 过大时先铺白底，避免透明区域转 JPEG 后变黑。
        rgb = Image.new("RGB", rgba.size, "white")
        rgb.paste(rgba, mask=rgba.getchannel("A"))
        for edge in (2560, 1920, 1280):
            rgb.thumbnail((edge, edge), Image.Resampling.LANCZOS)
            output = BytesIO()
            rgb.save(output, "JPEG", quality=87)
            if output.tell() < limit:
                return output.getvalue()
        raise ValueError("QQ 图片压缩后仍超限")


async def prepare_image(image: str, raw: bytes | None, *, separate: bool) -> bytes:
    """优先使用传入字节，否则加载项目图片或公网图片，按 QQ 投递方式校验并限容。"""
    try:
        data = raw if raw is not None else await load_image_bytes(image, max_bytes=_MAX_INPUT)
        if not data:
            raise ValueError("未读取到 QQ 图片")
        return await asyncio.to_thread(_prepare, data, separate)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("QQ 图片读取或解码失败") from exc


def _poster() -> bytes:
    canvas = Image.new("RGB", (640, 320), "#102143")
    draw = ImageDraw.Draw(canvas)
    draw.ellipse((358, -95, 804, 351), fill="#153365")
    draw.ellipse((417, 57, 623, 263), fill="#194881")
    # 消息气泡与回执勾均为矢量绘制，不依赖图标文件或系统字体。
    draw.rounded_rectangle((449, 100, 591, 209), radius=36, fill="#55e5dc")
    draw.polygon([(479, 200), (479, 232), (519, 200)], fill="#55e5dc")
    draw.line([(490, 153), (511, 174), (551, 134)], fill="#102143", width=12, joint="curve")
    draw.rounded_rectangle((46, 58, 65, 77), radius=9, fill="#55e5dc")
    for position, text, size, color in (
        ((80, 60), "MISAKA  /  DANMU", 19, "#82ede8"),
        ((44, 128), "QQ Channel", 54, "white"),
        ((47, 237), "Notification test", 25, "#b3c9ee"),
    ):
        # Pillow 10.0 内置字体尚不支持 size 参数。
        try:
            font = ImageFont.load_default(size=size)
        except TypeError:
            font = ImageFont.load_default()
        draw.text(position, text, font=font, fill=color, anchor="lt")
    output = BytesIO()
    canvas.save(output, "PNG")
    return output.getvalue()


async def test_image() -> bytes:
    """在工作线程内绘制小型 QQ 渠道测试海报，返回 PNG 字节。"""
    try:
        return await asyncio.to_thread(_poster)
    except Exception as exc:
        raise ValueError("QQ 测试海报生成失败") from exc
