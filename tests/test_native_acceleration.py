"""无需启动服务，分别在有、无独立 wheel 时执行。"""
import random
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src.services._native import danmaku, runtime
from src.services.config_service import ConfigService
from src.services.rust_acceleration_service import RUST_ACCEL_KEY, RustAccelerationService, get_rust_acceleration_service
from src.api.ui.config_extra import native_status
from src.workflows.search.engine import _is_cross_language
from src.utils.danmaku.p_fields import normalize_p_attr
from src.utils.danmaku.xml_generator import generate_xml_from_comments
from src.utils.parsing.danmaku_parser import parse_dandan_xml_to_comments
from src.workflows.comments.output_flow import apply_output_config


class NativeTests(unittest.IsolatedAsyncioTestCase):
    """对照 Python 参考输出及失败语义。"""

    def setUp(self) -> None:
        self.addCleanup(runtime.configure, runtime.status()['configured'])
        self.addCleanup(random.setstate, random.getstate())
        self.service = get_rust_acceleration_service()

    async def test_service_boundary(self) -> None:
        """工具层不调用扩展，服务层保留合法空结果和异步执行语义。"""
        xml = '<i><d p="1,1,255">测试</d></i>'
        self.service.configure('true')
        with patch.object(runtime, '_extension', SimpleNamespace(API_VERSION=1, parse_xml=lambda _: [])):
            self.assertEqual(len(parse_dandan_xml_to_comments(xml)), 1)
            self.assertEqual(await self.service.execute_async('danmaku.parse_xml', xml), [])
            self.assertNotIn('import_error', await native_status(SimpleNamespace()))
            self.service.configure('false')
            self.assertEqual(len(self.service.execute('danmaku.parse_xml', xml)), 1)
            with self.assertRaises(ValueError):
                self.service.execute('configure', 'true')

    async def test_playback_and_edit(self) -> None:
        """采样边界、随机着色、正则回退、偏移缩放和去重结果保持一致。"""
        rows = [dict(p=f'{i/2},1,25,123,0,0,[demo],{i},0', t=i/2,
                     m=['广告','测试 X20','正常','123'][i%4]) for i in range(1001)]
        random.Random(37).shuffle(rows)
        values = {'danmakuOutputLimitPerSource':'347','danmakuBlacklistEnabled':'true','danmakuBlacklistPatterns':'广告|123'}
        results = []
        for enabled in ('false', 'true'):
            self.service.configure(enabled)
            random.seed(123)
            config = SimpleNamespace(get=AsyncMock(side_effect=values.get))
            results.append((await apply_output_config(rows, config), self.service.filter_comments(rows, r'^\d+'),
                            self.service.merge(rows + rows[:50], True), self.service.sample(rows, 31),
                            self.service.adjust_times([0., 1., 9.], -2., True),
                            self.service.adjust_times([0., 1., 9.], scale=(3., 7.))))
        self.assertEqual(results[0], results[1])

    @unittest.skipUnless('candidate_masks' in runtime.status()['capabilities'], '未安装搜索扩展')
    def test_candidate_masks(self) -> None:
        """核对跨语言免检、中文、长标题及位图最高位。"""
        titles = ['动画', '劇場版', 'x'*31, 'Sword Art', '한글', 'カナ', 'a', '😃']*10
        aliases = titles[:64]
        self.service.configure('true')
        masks = self.service.execute('search.candidate_masks', titles, aliases)
        for title, (length, chars) in zip(titles, masks, strict=True):
            for i, alias in enumerate(aliases):
                skip = abs(len(title)-len(alias)) > max(len(alias),20)
                self.assertEqual(bool(length & (1<<i)), skip)
                self.assertEqual(bool(chars & (1<<i)), not skip and not _is_cross_language(title,alias) and set(title).isdisjoint(alias))

    async def test_config(self) -> None:
        """写入成功后刷新，写入失败时保留原策略。"""
        db = SimpleNamespace(transaction=nullcontext, config=AsyncMock())
        config = ConfigService(None, database_service=db)
        await config.set(RUST_ACCEL_KEY, 'true')
        self.assertTrue(RustAccelerationService.get_status()['configured'])
        db.config.upsert.side_effect = RuntimeError('模拟失败')
        with self.assertRaises(RuntimeError):
            await config.set(RUST_ACCEL_KEY, 'false')
        self.assertTrue(runtime.status()['configured'])

    def test_disabled_missing_incompatible(self) -> None:
        """关闭、缺失、版本错误时不触发扩展。"""
        with patch.object(runtime, '_extension', SimpleNamespace(API_VERSION=1, parse_xml=lambda _: [])):
            runtime.configure(False)
            self.assertIsNone(danmaku.parse_xml('x'))
            runtime.configure(True)
            self.assertEqual(danmaku.parse_xml('x'), [])
            self.assertIsNone(runtime.resolve('generate_xml'))
            runtime._extension.API_VERSION = 2
            self.assertIsNone(danmaku.parse_xml('x'))
        with patch.object(runtime, '_extension', None):
            self.assertFalse(runtime.status()['enabled'])
            self.assertIn('中文', generate_xml_from_comments([{'p': '1,1,255', 'm': '中文'}], 31))

    @unittest.skipUnless(runtime.status()['available'], '独立 wheel 未安装')
    async def test_real_extension(self) -> None:
        """确保真实原生分支被调用且结果逐字段一致，旧格式回退。"""
        inputs = ['0.1,1,255', '1,5,25,123,0,0,0,0', '2,1,25,16777215,0,0,[demo],3,0',
                  '3,10,0,99999999,0,0,[abc],4,0']
        rows = [dict(p=p, m='中文<&>😃\x01' if i else '', cid=i+1) for i, p in enumerate(inputs)]
        config = SimpleNamespace(get=AsyncMock(side_effect=lambda key, default: default))
        runtime.configure(False)
        baseline = await apply_output_config(rows, config)
        runtime.configure(True)
        self.assertEqual(danmaku.normalize_batch(rows), [normalize_p_attr(p) for p in inputs])
        self.assertEqual(await apply_output_config(rows, config), baseline)
        for tag in (None, '', 'alias'):
            runtime.configure(False)
            xml = generate_xml_from_comments(rows, 31, 'demo', 'example.org', tag)
            parsed = parse_dandan_xml_to_comments(xml)
            runtime.configure(True)
            self.assertEqual(danmaku.generate_xml(rows, 31, 'demo', 'example.org', tag), xml)
            self.assertEqual(danmaku.parse_xml(xml), parsed)
        self.assertEqual(inputs, [r['p'] for r in rows])
        self.assertIsNone(danmaku.parse_xml('<i/>'))
        self.assertIsNone(danmaku.normalize_batch([{'p': '1,1,25,255'}]))
        self.assertEqual(parse_dandan_xml_to_comments('<i><d p="1,1,25,255">旧</d></i>')[0]['m'], '旧')
        with self.assertRaises(ValueError):
            generate_xml_from_comments(rows, 31, source_tag='坏,标签')
