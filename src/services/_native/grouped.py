"""按来源声明的字段表融合解析 JSON 数组、去重并合并同文弹幕。"""
from . import runtime


@runtime.tracked('convert_danmaku')
def convert_grouped(data: bytes, *, source: str, schema: dict) -> tuple[int, list[dict]] | None:
    """不支持时交还来源的完整参考路径，不把局部转换结果当作成功。"""
    if runtime.is_disabled('decode_json') or runtime.is_disabled('extract_json'):
        runtime.mark('component_disabled')
        return None
    # 复用弹幕转换项的开关与统计，旧扩展仍可用于其余转换。
    implementation = getattr(runtime._extension, 'convert_grouped', None)
    if not callable(implementation):
        runtime.mark('missing_operation')
        return None
    func = runtime.resolve('convert_danmaku', len(data), implementation=implementation)
    if func is None:
        return None
    fields = schema['fields']
    result = func(data, source, tuple(fields[k] for k in ('id', 'text', 'time', 'mode', 'color', 'size')),
                  schema['time_scale'], schema['modes'], schema['sizes'], schema['suffix'])
    if result is None:
        return None
    count, rows = result
    return count, [{'cid': cid, 'p': p, 'm': text, 't': t} for cid, p, text, t in rows]
