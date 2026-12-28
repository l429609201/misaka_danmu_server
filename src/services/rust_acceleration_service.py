"""将配置服务中的开关应用到可选原生模块。"""
import asyncio
import json
import logging
from typing import Any, Callable

from src.services._native import danmaku, filenames, fusion, grouped, mapping, matching, playback, runtime
from src.services.payload_parser_service import parse_payload
from src.utils.danmaku.progress import Progress, counted, run_with_progress
from src.utils.danmaku.p_fields import comment_source, normalize_p_attr
from src.utils.danmaku.timing import scale_timestamp
from src.utils.danmaku.xml_generator import generate_xml_from_comments
from src.utils.misc.common import sample_comments_evenly
from src.utils.parsing.danmaku_color import DEFAULT_REPEAT_HIGHLIGHT_MIN_COUNT, apply_repeat_highlight
from src.utils.parsing.danmaku_filter import apply_blacklist_filter
from src.utils.parsing.danmaku_parser import parse_dandan_xml_to_comments
from src.utils.parsing.search_features import candidate_masks as python_masks

RUST_ACCEL_KEY = 'rustAccelerationEnabled'
RUST_DISABLED_KEY = 'rustDisabledOperations'
logger = logging.getLogger(__name__)


class RustAccelerationService:
    """原生计算唯一入口；调用方无需管理扩展、格式兼容和降级。"""

    # 适配器内已配对参考实现，直接暴露相同签名，避免重复转换。
    density = staticmethod(runtime.tracked('density')(fusion.density))
    merge_sources = staticmethod(runtime.tracked('merge_sources')(fusion.merge_sources))
    playback_timing = staticmethod(runtime.tracked('playback_timing')(fusion.playback_timing))
    normalize_search_titles = staticmethod(runtime.tracked('normalize_search_titles')(matching.normalize_search_titles))
    fallback_match_scores = staticmethod(runtime.tracked('fallback_match_scores')(matching.fallback_match_scores))
    episode_mappings = staticmethod(runtime.tracked('episode_mappings')(mapping.episode_mappings))
    extract_season_episode_batch = staticmethod(runtime.tracked('extract_season_episode_batch')(filenames.extract_season_episode_batch))
    parse_payload = staticmethod(parse_payload)
    convert_grouped = staticmethod(grouped.convert_grouped)
    parse_filename = staticmethod(runtime.tracked('parse_filename')(filenames.parse_filename))

    def __init__(self) -> None:
        # 只允许显式登记的业务函数，不按外部字符串反射扩展。
        self._operations: dict[str, Callable[..., Any]] = {
            'danmaku.generate_xml': self.generate_xml,
            'danmaku.parse_xml': self.parse_xml,
            'source.parse_payload': self.parse_payload,
            'danmaku.normalize_batch': self.normalize_batch,
            'danmaku.sample': self.sample,
            'danmaku.filter': self.filter_comments,
            'danmaku.highlight': self.highlight,
            'danmaku.format_output': self.format_output,
            'search.candidate_masks': self.candidate_masks,
            'danmaku.merge': self.merge,
            'danmaku.adjust_times': self.adjust_times,
            'danmaku.density': self.density,
            'danmaku.merge_sources': self.merge_sources,
            'danmaku.playback_timing': self.playback_timing,
            'danmaku.prepare_playback': self.prepare_playback,
            'search.normalize_search_titles': self.normalize_search_titles,
            'search.fallback_match_scores': self.fallback_match_scores,
            'search.episode_mappings': self.episode_mappings,
            'search.extract_season_episode_batch': self.extract_season_episode_batch,
            'search.parse_filename': self.parse_filename,
        }

    def execute(self, operation: str, *args: Any, **kwargs: Any) -> Any:
        """按业务名执行，未知操作显式报错，输入不兼容则由具体方法回退。"""
        if operation not in self._operations:
            raise ValueError(f'未注册的计算操作：{operation}')
        # 外层 operation 是业务名，解析工具的子操作使用独立参数，避免同名冲突。
        if operation == 'source.parse_payload' and 'payload_operation' in kwargs:
            kwargs['operation'] = kwargs.pop('payload_operation')
        return self._operations[operation](*args, **kwargs)

    async def execute_async(self, operation: str, *args: Any, progress_callback: Progress | None = None,
                            progress_range: tuple[int, int] = (0, 100), **kwargs: Any) -> Any:
        """将整批转换和计算移出事件循环。"""
        if progress_callback is not None:
            labels = {'danmaku.generate_xml': '生成弹幕 XML', 'danmaku.merge': '去重与排序',
                      'danmaku.filter': '过滤弹幕', 'danmaku.normalize_batch': '标准化弹幕'}
            def compute(work: Any) -> Any:
                if operation == 'source.parse_payload':
                    kwargs.setdefault('on_records', work)
                return self.execute(operation, *args, **kwargs)
            pure_decode = (operation == 'source.parse_payload' and kwargs.get('payload_operation', 'decode') == 'decode'
                           and not kwargs.get('compression') and not (kwargs.get('schema') or {}).get('path'))
            return await run_with_progress(compute, progress_callback, *progress_range,
                                           labels.get(operation, '处理数据'), sample=not pure_decode)
        return await asyncio.to_thread(self.execute, operation, *args, **kwargs)

    @runtime.tracked('generate_xml')
    def generate_xml(self, comments: list, episode_id: int, provider_name: str | None = 'misaka',
                     chat_server: str | None = 'danmaku.misaka.org', source_tag: str | None = None) -> str:
        """统一生成 XML，保留原始默认值和别名语义。"""
        args = (comments, episode_id, provider_name, chat_server, source_tag)
        result = danmaku.generate_xml(*args)
        return result if result is not None else generate_xml_from_comments(*args)

    @runtime.tracked('parse_xml')
    def parse_xml(self, xml_content: str, source_tag: str = '[xml]', input_format: str = 'auto') -> list[dict]:
        """显式指定协议时使用 Python 完整兼容解析器。"""
        if input_format != 'auto':
            runtime.mark('explicit_format')
        result = danmaku.parse_xml(xml_content) if input_format == 'auto' else None
        return result if result is not None else parse_dandan_xml_to_comments(xml_content, source_tag, input_format)

    @runtime.tracked('normalize_batch')
    def normalize_batch(self, comments: list) -> list[str]:
        """批量标准化九段弹幕属性。"""
        attrs = danmaku.normalize_batch(comments)
        return attrs if attrs is not None else [normalize_p_attr(item.get('p', '')) for item in counted(comments)]

    @runtime.tracked('sample_indices')
    def sample(self, comments: list, target: int) -> list:
        """按原始时间采样，保留同一时刻随机抽样规则。"""
        if not 0 < target < len(comments):
            runtime.mark('not_needed')
            return sample_comments_evenly(comments, target)
        indices = playback.sample_indices(comments, target)
        return [comments[i] for i in indices] if indices is not None else sample_comments_evenly(comments, target)

    @runtime.tracked('playback_pipeline')
    def prepare_playback(self, comments: list[dict], limit: int, patterns: str) -> list[dict]:
        """组合计算不可用时按原顺序执行，并隔离缓存数据。"""
        result = playback.prepare_playback(comments, limit, patterns)
        if result is not None:
            return result
        attrs = self.normalize_batch(comments)
        result = [dict(c, p=p) for c, p in zip(comments, attrs, strict=True)]
        if limit > 0:
            result = self.sample(result, limit)
        return self.filter_comments(result, patterns) if patterns else result

    @runtime.tracked('filter_regex')
    def filter_comments(self, comments: list, patterns: str) -> list:
        """字面量及兼容正则批处理，其余保留 Python 正则语义。"""
        if not patterns:
            runtime.mark('not_needed')
        indices = playback.filter_indices(comments, patterns) if patterns else None
        return [comments[i] for i in indices] if indices is not None else apply_blacklist_filter(comments, patterns)

    @runtime.tracked('repeat_indices')
    def highlight(self, comments: list, palette_list: list[int] | None = None,
                  min_count: int = DEFAULT_REPEAT_HIGHLIGHT_MIN_COUNT) -> list:
        """批量检测重复次数，保留原随机染色行为。"""
        indices = playback.repeat_indices(comments, min_count)
        return apply_repeat_highlight(comments, min_count, palette_list, indices=indices)

    @runtime.tracked('format_output')
    def format_output(self, comments: list) -> list[str]:
        """生成播放器属性，不输出内部存储元数据。"""
        attrs = playback.format_output(comments)
        if attrs is not None and len(attrs) == len(comments):
            return attrs
        runtime.mark('invalid_output')
        output = []
        for item in comments:
            attr = normalize_p_attr(item.get('p', ''))
            parts = attr.split(',')
            fields = [parts[0], parts[1], parts[3]]
            source = comment_source(attr)
            if source is not None:
                fields.append(f'[{source}]')
            output.append(','.join(fields))
        return output

    @runtime.tracked('candidate_masks')
    def candidate_masks(self, titles: list[str], aliases: list[str]) -> list[tuple[int, int]]:
        """批量生成长度和字符排除位图；不支持的输入使用纯 Python。"""
        func = runtime.resolve('candidate_masks', len(titles))
        if func is not None:
            try:
                # 完整交给扩展；旧版不支持宽位图时返回 None，整批走参考实现。
                masks = func(titles, aliases)
                if masks is not None:
                    return masks
            except UnicodeError:
                pass
        return python_masks(titles, aliases)

    @runtime.tracked('merge_order')
    def merge(self, comments: list[dict], deduplicate: bool) -> list[dict]:
        """按原顺序留首条，再稳定排序；不修改源列表。"""
        func = runtime.resolve('merge_order', len(comments))
        if func is not None:
            try:
                order = func([(c['t'], c['m'] if deduplicate else '') for c in comments], deduplicate)
            except (TypeError, OverflowError, UnicodeError):
                order = None
            if order is not None:
                return [comments[i] for i in order]
        if deduplicate:
            unique = {}
            for c in counted(comments):
                unique.setdefault(f"{c['t']:.1f}_{c['m']}", c)
            comments = list(unique.values())
        return sorted(comments, key=lambda c: c['t'])

    @runtime.tracked('adjust_times')
    def adjust_times(self, times: list[float], offset: float = 0, clamp: bool = False,
                     scale: tuple[float, float] | None = None) -> list[float]:
        """批量平移或缩放，极端数值交回参考算法。"""
        func = runtime.resolve('adjust_times', len(times))
        if func is not None:
            result = func(times, offset, clamp, scale)
            if result is not None:
                return result
        shifted = [scale_timestamp(t, *scale) for t in times] if scale else [t + offset for t in times]
        return [max(0, t) for t in shifted] if clamp else shifted

    @staticmethod
    def parse_disabled(value: str) -> frozenset[str]:
        """只接受已登记的操作名，允许未安装扩展时预先配置。"""
        if not isinstance(value, str) or len(value) > 4096:
            raise ValueError('Rust 分项配置必须为操作名数组')
        try:
            names = json.loads(value)
        except RecursionError as exc:
            raise ValueError('Rust 分项配置嵌套过深') from exc
        # 兼容旧版试点开关，不能因一项改名丢失整组禁用配置。
        if isinstance(names, list):
            names = ['parse_danmaku_xml' if n == 'parse_ezdmw_xml' else n for n in names]
        if not isinstance(names, list) or not all(isinstance(n, str) and n in runtime._operations for n in names):
            raise ValueError('Rust 分项配置包含未知操作')
        return frozenset(names)

    @staticmethod
    def configure_disabled(names: frozenset[str]) -> None:
        """配置提交成功后再刷新进程内分项开关。"""
        runtime.set_disabled(names)

    @staticmethod
    def configure(value: str) -> None:
        """只有显式 true 才开启；组件缺失不阻止服务启动。"""
        runtime.configure(str(value).strip().lower() == 'true')
        state = runtime.status()
        if state['configured'] and not state['available']:
            logger.warning('Rust 加速组件未安装或接口不兼容，继续使用 Python')
        elif state['enabled']:
            logger.info('Rust 加速已启用：版本 %s，功能 %s', state['version'], state['capabilities'])

    @staticmethod
    def get_status() -> dict[str, Any]:
        """返回原生扩展实际可用状态。"""
        return runtime.status()


_service = RustAccelerationService()


def get_rust_acceleration_service() -> RustAccelerationService:
    """返回进程内共享服务；未启动时默认走 Python。"""
    return _service
