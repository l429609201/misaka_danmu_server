"""使用临时目录、模拟配置和任务验证助手与运行链路，不启动业务服务。"""
import asyncio
import base64
import hashlib
import io
import json
import logging
import os
import tarfile
import tempfile
import unittest
import zipfile
from contextlib import asynccontextmanager, nullcontext
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from PIL import Image

from src.ai.assistant.agent import AssistantAgent
from src.ai.assistant import personas
from src.db.repositories.scraper import ScraperRepository
from src.workflows import assistant_personas as profiles
from src.scrapers.base import BaseScraper, track_performance
from src.services.download_task_manager import DownloadTask, TaskStatus, get_download_task_manager
from src.services.task_manager import TaskManager
from src.services.scraper_manager import ScraperManager
from src.services.metadata_service import MetadataService
from src.services.file_storage_service import FileStorageService
from src.services.notification_service import NotificationService
from src.utils.diagnostics.buffered_logging import create_buffered_logger, search_logger
from src.workflows import assistant_pets as pets
from src.workflows.scraper_resources import auto_update, executor, offline_upload, resources, workflow
from src.workflows.scraper_resources.version_manager import ScraperVersionManager
from src.workflows.search import anime_flow, engine, fallback_search


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    """覆盖用户偏好、图片失败、并发日志、终态与二进制替换。"""

    async def test_parallel_search_context(self) -> None:
        """交错调用同一源，验证失败信息、补充计时、超时参数与父上下文隔离。"""
        class Source:
            provider_name = 'demo'
            logger = BaseScraper.logger
            _search_timeout = BaseScraper._search_timeout

            async def search(self, keyword: str, **kwargs: object) -> None:
                await asyncio.sleep(0)
                raise ValueError(f'{keyword}:{self._search_timeout}')

        async def config_get(key: str, default: str) -> str:
            return '42' if key.endswith('_search_timeout') else default

        config = SimpleNamespace(get=config_get)
        manager = ScraperManager(None, config, None, None)
        source = Source()
        source._search_timeout = 30
        source.logger = logging.getLogger('demo')
        manager.scrapers = {'demo': source}
        manager.scraper_settings = {'demo': {'isEnabled': True}}
        meta = MetadataService(None, config, manager, source_classes=[], offline_bangumi_service=None)

        async def supplement(_: object, keyword: str, providers: set, *, timings: list) -> list:
            timings.append((keyword, 2, 0))
            await asyncio.sleep(0)
            return []

        async def run(keyword: str) -> None:
            await engine.search_all(manager, [keyword], metadata_manager=meta)
            await asyncio.sleep(0)
            self.assertEqual(manager.last_search_errors, [f'demo: {keyword}:42.0'])
            self.assertEqual(manager.last_search_timing[-1], (f'补充:{keyword}', 2, 0))

        with patch.object(engine, 'supplement_empty_search_results', supplement), \
                patch.object(engine, 'get_task_manager', return_value=AsyncMock()):
            await asyncio.gather(run('甲'), run('乙'))
            with patch.object(engine, 'supplement_empty_search_results', side_effect=TimeoutError), \
                    patch.object(engine, 'flush_buffered_logs'), self.assertLogs(engine.__name__, 'WARNING') as logs:
                await engine.search_all(manager, ['超时'], metadata_manager=meta)
            self.assertEqual(len(logs.records), 1)
            self.assertEqual(manager.last_search_timing[-1][0], '搜索补充源')
        self.assertEqual(source._search_timeout, 30)

    async def test_search_child_cleanup(self) -> None:
        """主搜索失败与取消时，别名请求都应在返回前结束。"""
        started, stopped = asyncio.Event(), asyncio.Event()

        async def aliases(*args: object) -> None:
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        async def fail(*args: object, **kwargs: object) -> None:
            await started.wait()
            if args[1] == ['取消']:
                raise asyncio.CancelledError
            raise RuntimeError('模拟失败')

        meta = SimpleNamespace(is_offline_bangumi_enabled=AsyncMock(return_value=False))
        with patch.object(engine, 'get_database_service'), patch.object(engine, 'get_cache_service', return_value=None), \
                patch.object(engine, 'get_config_service'), patch.object(engine, 'read_search_cache_ttl', return_value=60), \
                patch.object(engine, '_build_shared_search_cache_key', return_value='key'), \
                patch.object(engine, 'read_search_results', return_value=None), \
                patch.object(engine, 'search_supplemental_sources', aliases), patch.object(engine, 'search_all', fail):
            with self.assertRaisesRegex(RuntimeError, '模拟失败'):
                await asyncio.wait_for(engine.unified_search('测试', None, SimpleNamespace(), meta, max_results_per_source=2), 1)
            self.assertTrue(stopped.is_set())
            started.clear()
            stopped.clear()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(engine.unified_search('取消', None, SimpleNamespace(), meta, max_results_per_source=2), 1)
            self.assertTrue(stopped.is_set())

    async def test_fallback_warmup_exit(self) -> None:
        """后备搜索在关键词处理阶段取消也要退出预热。"""
        started, stopped = asyncio.Event(), asyncio.Event()

        async def warmup() -> None:
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        ai = SimpleNamespace(is_available=AsyncMock(return_value=True), get_matcher=warmup)
        with patch.object(fallback_search, 'convert_to_chinese_title') as convert, \
                patch.object(fallback_search, 'SearchTimer'):
            async def cancel(*args: object) -> None:
                await started.wait()
                raise asyncio.CancelledError

            convert.side_effect = cancel
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(fallback_search.execute_fallback_search_task(
                    '测试', 'key', '', None, AsyncMock(), None, None,
                    SimpleNamespace(get=AsyncMock(return_value='true')), None, None, ai,
                ), 1)
        self.assertTrue(stopped.is_set())

    async def test_immediate_download_lifetime(self) -> None:
        """真实调度、模拟数据库，验证提交失败、抢占、首次调度前关闭和运行中退出。"""
        db = SimpleNamespace(transaction=nullcontext, task=AsyncMock())
        manager = TaskManager(nullcontext, None, database_service=db)
        downloads = get_download_task_manager()
        started = asyncio.Event()
        stopped = asyncio.Event()

        async def hold(instance: object) -> None:
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        args = ('offline', False, 'main', None, None, None)
        with patch.object(executor, 'get_task_manager', return_value=manager), \
                patch.object(executor.ScraperDownloadExecutor, '_do_download', hold):
            with patch.object(manager, 'submit_task', side_effect=RuntimeError('模拟提交失败')):
                with self.assertRaises(RuntimeError):
                    await executor.start_download_task(*args)
            self.assertIsNone(downloads.current_task)
            pending = await executor.start_download_task(*args)
            with self.assertRaises(ValueError):
                await executor.start_download_task(*args)
            await manager.stop()
            self.assertEqual(pending.status, TaskStatus.FAILED)
            self.assertFalse(started.is_set())
            self.assertIsNone(downloads.current_task)
            self.assertFalse(manager._pending_titles)
            manager = TaskManager(nullcontext, None, database_service=db)
            with patch.object(executor, 'get_task_manager', return_value=manager):
                running = await executor.start_download_task(*args)
                await asyncio.wait_for(started.wait(), 1)
                await manager.stop()
            self.assertTrue(stopped.is_set())
            self.assertEqual(running.status, TaskStatus.CANCELLED)
            self.assertIsNone(running._asyncio_task)
            self.assertFalse(manager._immediate_runners)
            self.assertIsNone(downloads.current_task)
            self.assertFalse(executor._download_lock.locked())

    async def test_download_progress_window(self) -> None:
        """窗口满后继续发送新日志，且旧日志不重复。"""
        task = DownloadTask('window', status=TaskStatus.RUNNING)
        for i in range(60):
            task.add_message(str(i))
        with patch.object(workflow, 'get_download_task_manager', return_value=SimpleNamespace(get_task=lambda _: task)):
            stream = workflow.download_progress_events(task.task_id)
            self.assertEqual(len(json.loads((await anext(stream))[6:])['messages']), 50)
            task.add_message('新日志')
            messages = json.loads((await anext(stream))[6:])['messages']
            self.assertEqual(len(messages), 1)
            self.assertTrue(messages[0].endswith('新日志'))
            await stream.aclose()

    async def test_legacy_download_events(self) -> None:
        """旧 SSE 复用统一入口，慢客户端仍能拿到最后的文件事件和重启提示。"""
        task = DownloadTask('legacy', status=TaskStatus.RUNNING)
        config = SimpleNamespace(get=AsyncMock(return_value='false'))
        with patch.object(workflow, 'start_download_task', return_value=task) as start, \
                patch.object(workflow, 'get_download_task_manager', return_value=SimpleNamespace(get_task=lambda _: task)):
            stream = workflow.load_resource_events({'branch': 'dev'}, None, config, None)
            await anext(stream)
            start.assert_awaited_once_with('', False, 'dev', config, None, None)
            task.progress.total = 2
            task.progress.downloaded.extend(['foo', 'bar'])
            task.progress.filenames['foo'] = 'foo.so'
            task.add_message('更新完毕')
            task.need_restart = task.manual_restart = True
            task.status = TaskStatus.COMPLETED
            events = [json.loads(packet[6:]) async for packet in stream]
            self.assertEqual([e['filename'] for e in events if e['type'] == 'success'], ['foo.so', 'bar'])
            self.assertEqual([e['type'] for e in events[-3:]], ['complete', 'restart_required', 'done'])
            self.assertEqual(events[-3]['downloaded'], 2)

    async def test_inactive_conversations(self) -> None:
        """模拟统一定时器到期，不需要离开的用户再次访问。"""
        service = NotificationService()
        for i in range(500):
            service.set_conversation(str(i), 'wait')
            service.get_conversation(str(i)).created_at -= 601
        service.set_conversation('active', 'wait')
        service._expiry_timer.cancel()
        service._expire_conversations()
        self.assertEqual(list(service._conversations), ['active'])
        service.clear_conversation('active')
        self.assertIsNone(service._expiry_timer)

    async def test_search_transaction(self) -> None:
        """后备搜索等待时无事务，候选集号检查只调用一次。"""
        active = False

        @asynccontextmanager
        async def transaction():
            nonlocal active
            self.assertFalse(active)
            active = True
            try:
                yield
            finally:
                active = False

        async def fallback(*args: object) -> object:
            self.assertFalse(active)
            self.assertIsNone(args[2])
            return SimpleNamespace(animes=[])

        db = SimpleNamespace(transaction=transaction, anime=AsyncMock(), episode=AsyncMock(), api_token=AsyncMock())
        db.anime.search_animes_for_dandan.return_value = [{'animeId': i} for i in range(20)]
        db.episode.search_episodes_by_anime_title.return_value = []
        db.api_token.get_by_token_str.return_value = SimpleNamespace(id=1)
        config = SimpleNamespace(get=AsyncMock(side_effect={'searchFallbackEnabled': 'true'}.get))
        with patch.object(anime_flow, 'handle_command', AsyncMock(return_value=None)), \
                patch.object(anime_flow, 'get_ai_service', return_value=None), \
                patch.object(anime_flow, 'handle_fallback_search', AsyncMock(side_effect=fallback)) as online, \
                patch.object(anime_flow, 'parse_search_keyword', return_value=dict(title='测试', season=1, episode=2)):
            await anime_flow.search_anime_flow('测试', None, None, 'fixture', db, None, config, None, None, None, None)
            online.assert_awaited_once()
            db.episode.search_episodes_by_anime_title.assert_awaited_once()
            self.assertEqual(db.episode.search_episodes_by_anime_title.await_args.kwargs['candidate_ids'], list(range(20)))

    async def test_persona_accounts(self) -> None:
        """跨账号、旧页面、损坏文件和内置回退均不泄漏或覆盖私人风格。"""
        key = 'a' * 24
        item = profiles.Persona(key=key, name='测试', prompt='言简意赅', pet='builtin')
        book = profiles.PersonaBook(selected=key, items=[item])
        with tempfile.TemporaryDirectory() as root, patch.object(profiles, 'CONFIG_DIR', Path(root)), \
                patch.object(profiles, 'get_file_storage_service', return_value=FileStorageService(Path(root))):
            saved = await profiles.save_book(1, book)
            self.assertEqual((await profiles.load_book(1)).resolve(), (key, item))
            self.assertEqual((await profiles.load_book(2)).resolve(key), (personas.DEFAULT_PERSONA, None))
            with self.assertRaises(ValueError):
                await profiles.save_book(1, book)
            await profiles.save_book(1, profiles.PersonaBook(revision=saved.revision))
            self.assertIsNone((await profiles.load_book(1)).resolve()[1])
            path = profiles._path(1)
            path.write_bytes(b'{')
            self.assertIsNone((await profiles.load_book(1)).resolve()[1])
            with self.assertRaises(OSError):
                await profiles.save_book(1, book)
            self.assertEqual(path.read_bytes(), b'{')
        with self.assertRaises(ValueError):
            profiles.PersonaBook(items=[item, item])
        with self.assertRaises(ValueError):
            profiles.Persona(key=key, name='测试', prompt='   ')

    async def test_persona_style(self) -> None:
        """单次风格保留知识与技能，不污染下一个请求。"""
        with patch.object(personas, 'get_system_knowledge', return_value='系统知识标记'), \
                patch.object(personas, '_build_skills_section', return_value='技能标记'):
            agent = AssistantAgent(AsyncMock(), custom_style='私人风格标记')
            text = agent._build_messages([], 'a' * 24)[0]['content']
            for value in ('私人风格标记', '系统知识标记', '技能标记', personas._FORMAT_RICH):
                self.assertIn(value, text)
            self.assertNotIn('私人风格标记', AssistantAgent(AsyncMock())._build_messages([], 'a' * 24)[0]['content'])

    async def test_pets(self) -> None:
        """修改失败保留旧图；切换全局默认不会覆盖个人偏好。"""
        values = {}
        config = SimpleNamespace(get=AsyncMock(side_effect=values.get), set=AsyncMock(side_effect=values.__setitem__))
        image = io.BytesIO()
        Image.new('RGBA', (70, 100), 'green').save(image, 'PNG')
        src = 'data:image/png;base64,' + base64.b64encode(image.getvalue()).decode()
        pack = pets.PetPack(name='测试', mode='stage', images={'idle': src, 'walk': src})
        with tempfile.TemporaryDirectory() as root, patch.object(pets, 'ROOT', Path(root)), \
                patch.object(pets, 'get_file_storage_service', return_value=FileStorageService(Path(root))):
            key = await pets.save_pet(pack)
            await pets.choose_pet(config, 1, pets.Selection(scope='user', key='builtin'))
            await pets.choose_pet(config, 2, pets.Selection(scope='global', key=key))
            self.assertEqual((await pets.catalog(config, 1))['selection'], 'builtin')
            other = await pets.catalog(config, 2, True)
            self.assertEqual((other['selection'], other['default']), ('default', key))
            self.assertTrue(other['items'][0]['preview'].startswith('data:image/webp;base64,'))
            with self.assertRaises(ValueError):
                await pets.save_pet(pets.PetPack(name='失败', images={'idle': 'bad'}), key)
            self.assertEqual((await pets.load_pet(key))['name'], '测试')
            with self.assertRaises(ValueError):
                await pets.remove_pet(config, key)
            await pets.choose_pet(config, 2, pets.Selection(scope='global', key='builtin'))
            await pets.remove_pet(config, key)
            self.assertFalse((await pets.catalog(config, 2))['versions'])

    async def test_buffers(self) -> None:
        """同一来源的并发请求不会交叉写日志或遗留计时记录。"""
        class Probe:
            logger = BaseScraper.logger
            provider_name = 'probe'

            @track_performance
            async def search(self) -> None:
                await asyncio.sleep(0)

        source = Probe()
        source.logger = original = logging.getLogger('test_probe')

        async def run(index: int) -> None:
            logger, handler = create_buffered_logger('probe', index)
            token = search_logger.set((id(source), logger))
            try:
                await source.search()
                source.logger.info(str(index))
                await asyncio.sleep(0)
                self.assertEqual([r.msg for r in handler.records[1:]], [str(index)])
            finally:
                search_logger.reset(token)
                logger.removeHandler(handler)
                handler.close()

        await asyncio.gather(*(run(index) for index in range(100)))
        self.assertIs(source.logger, original)
        self.assertFalse(getattr(source, '_task_timings', {}))

    async def test_stream(self) -> None:
        """手动、自动、热加载的进度及完成消息一致。"""
        for need, manual, pending in [(False, False, True), (True, True, True), (True, True, False), (True, False, True)]:
            task = DownloadTask('test', status=TaskStatus.COMPLETED, need_restart=need,
                                manual_restart=manual, restart_pending=pending)
            with patch.object(workflow, 'get_download_task_manager') as manager:
                manager.return_value.get_task.return_value = task
                events = [json.loads(line[6:]) async for line in workflow.download_progress_events('test')]
            self.assertEqual(events[0]['need_restart'], need)
            self.assertEqual(events[-1]['type'], 'done')
            self.assertEqual(bool(events[-1].get('manual_restart')), manual)
            self.assertEqual(any(e['type'] == 'restart' for e in events), need and not manual)

    async def test_health_single_query(self) -> None:
        """同一来源多次返回只查询一次，仓储不自行提交。"""
        row = SimpleNamespace(providerName='demo', totalSearches=0, totalDurationMs=0, failCount=0,
                              successCount=0, emptyCount=0, totalResultCount=0, timeoutCount=0)
        session = AsyncMock()
        session.execute.return_value = SimpleNamespace(scalars=lambda: [row])
        await ScraperRepository.record_search_health(SimpleNamespace(_session=session), [
            ('demo', 3, 10, None, False), ('demo', 0, 20, None, False),
            ('demo', 0, 5, '', True), ('missing', 0, 1, None, False),
        ], datetime.now())
        session.execute.assert_awaited_once()
        session.flush.assert_awaited_once()
        session.commit.assert_not_awaited()
        self.assertEqual((row.totalSearches, row.totalDurationMs, row.totalResultCount, row.successCount,
                          row.emptyCount, row.failCount, row.timeoutCount), (3, 35, 3, 1, 1, 1, 1))

    async def test_offline_package(self) -> None:
        """实测两种离线包、双目录热加载、仅备份及哈希错误不发布。"""
        for ext, restart, bad in [('zip', False, False), ('tgz', True, False), ('zip', False, True)]:
            with self.subTest(ext=ext, restart=restart, bad=bad), tempfile.TemporaryDirectory() as root:
                live, backup = Path(root) / 'live', Path(root) / 'backup'
                versions = dict(platform='linux', type='x86', version='2.0.0', scrapers={'demo': '1'},
                                hashes={'demo': hashlib.sha256(b'new').hexdigest()})
                files = {'versions.json': json.dumps(versions).encode(), 'demo.so': b'bad' if bad else b'new'}
                blob = io.BytesIO()
                if ext == 'zip':
                    with zipfile.ZipFile(blob, 'w') as archive:
                        for name, content in files.items():
                            archive.writestr(name, content)
                else:
                    with tarfile.open(fileobj=blob, mode='w:gz') as archive:
                        for name, content in files.items():
                            info = tarfile.TarInfo(name)
                            info.size = len(content)
                            archive.addfile(info, io.BytesIO(content))
                manager = AsyncMock()
                with (patch.object(offline_upload, '_get_scrapers_dir', return_value=live),
                      patch.object(offline_upload, 'BACKUP_DIR', backup),
                      patch.object(offline_upload, 'should_restart_for_deployment', return_value={'need_restart': restart}),
                      patch.object(offline_upload.platform, 'machine', return_value='x86_64'),
                      patch.object(offline_upload.platform, 'system', return_value='Linux')):
                    upload = offline_upload.install_offline_package('demo.'+ext, AsyncMock(side_effect=[blob.getvalue(), b'']), manager, '测试')
                    if bad:
                        with self.assertRaises(offline_upload.OfflineUploadError) as error:
                            await upload
                        self.assertEqual(error.exception.status_code, 400)
                        self.assertFalse(backup.exists() or live.exists())
                        continue
                    self.assertEqual((await upload)['need_restart'], restart)
                    self.assertEqual((backup / 'demo.so').read_bytes(), b'new')
                    if restart:
                        manager.load_and_sync_scrapers.assert_not_awaited()
                        self.assertFalse((live / 'demo.so').exists())
                    else:
                        manager.load_and_sync_scrapers.assert_awaited_once_with(skip_backup_restore=True)
                        self.assertEqual((live / 'demo.so').read_bytes(), b'new')

    async def test_full_update_restart_failure(self) -> None:
        """模拟无内置清单的压缩包；重启失败不能重下，也不能覆盖已加载的文件。"""
        blob = io.BytesIO()
        with zipfile.ZipFile(blob, 'w') as archive:
            archive.writestr('package/demo.so', b'new')
        platform = ScraperVersionManager.get_platform_key()
        package = {'version': '2.0.0', 'resources': {'demo': {
            'version': '1', 'hashes': {platform: hashlib.sha256(b'new').hexdigest()},
        }}}
        asset = {'version': 'v2.0.0', 'filename': 'package.zip', 'download_url': 'https://fixture.invalid'}
        config = AsyncMock()
        config.get.return_value = 'true'
        restart = AsyncMock(return_value={'success': False, 'message': '模拟失败'})
        with tempfile.TemporaryDirectory() as directory:
            live, backup = Path(directory) / 'live', Path(directory) / 'backup'
            live.mkdir()
            (live / 'demo.so').write_bytes(b'old')
            with (
                patch.object(auto_update, 'get_config_service', return_value=config),
                patch.object(auto_update, 'get_scraper_manager'),
                patch.object(auto_update, '_get_scrapers_dir', return_value=live),
                patch.object(auto_update, 'BACKUP_DIR', backup),
                patch.object(resources, 'BACKUP_DIR', backup),
                patch.object(auto_update, 'should_restart_for_deployment', return_value={'need_restart': True}),
                patch.object(auto_update, '_fetch_github_release_asset', AsyncMock(return_value=asset)),
                patch.object(resources, 'check_scraper_compat_in_dir', AsyncMock(return_value={})),
                patch.object(resources.httpx, 'AsyncClient') as client,
                patch.object(auto_update, 'is_docker_socket_available', return_value=True),
                patch.object(auto_update, 'is_running_in_docker', return_value=True),
                patch.object(auto_update, 'restart_container', restart),
                patch.object(auto_update.asyncio, 'sleep', AsyncMock()),
                patch.object(auto_update, '_download_single_scraper') as fallback,
            ):
                client.return_value.__aenter__.return_value = client.return_value
                stream = client.return_value.stream
                stream.return_value.__aenter__.return_value = resources.httpx.Response(200, content=blob.getvalue())
                await auto_update._perform_update(None, package, 'fixture', {}, None, '1.0.0', '2.0.0', {'repo': 'fixture'})
                restart.assert_awaited_once()
                fallback.assert_not_called()
                self.assertEqual((live / 'demo.so').read_bytes(), b'old')
                self.assertEqual((backup / 'demo.so').read_bytes(), b'new')
                self.assertFalse((live / '.tmp_update').exists())
                (backup / 'demo.so').write_bytes(b'broken')
                self.assertFalse(auto_update._verify_backup_version('2.0.0'))

    async def test_incremental_cancel(self) -> None:
        """下载最后一个文件期间取消，不允许部署或改写清单。"""
        task = DownloadTask('cancel')
        task._cancel_event.set()
        worker = executor.ScraperDownloadExecutor(task, None, None, None)
        package = {'version': '2', 'resources': {'demo': {'files': {'fixture': 'demo.so'}}}}
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(executor, '_get_scrapers_dir', return_value=Path(directory)), \
                patch.object(executor, '_get_temp_download_base_dir', return_value=Path(directory)), \
                patch.object(worker, '_fetch_package_json', AsyncMock(return_value=package)), \
                patch.object(ScraperVersionManager, 'publish_incremental') as deploy:
            with self.assertRaises(asyncio.CancelledError):
                await worker._do_incremental_download('fixture', {}, None, 'fixture', {})
            deploy.assert_not_called()
            self.assertFalse(list(Path(directory).iterdir()))

    async def test_incremental_package(self) -> None:
        """自动增量复用本地文件；模拟 ABI 文件名、部分包、校验失败和首次双写。"""
        platform = ScraperVersionManager.get_platform_key()
        with tempfile.TemporaryDirectory() as directory:
            stage, live, backup = (Path(directory) / i for i in ('stage', 'live', 'backup'))
            live.mkdir()
            stage.mkdir()
            entries = {}
            for name in ('keep', 'demo'):
                filename = name + '.cpython-312-x86_64-linux-gnu.so'
                data = name.encode()
                (live / filename).write_bytes(data)
                entries[name] = {'version': '1', 'files': {platform: filename},
                                 'hashes': {platform: hashlib.sha256(data).hexdigest()}}
            package = {'version': '1', 'resources': entries}
            client = AsyncMock()
            with patch.object(auto_update, '_get_scrapers_dir', return_value=live):
                result = await auto_update._download_single_scraper(client, 'demo', entries['demo'], platform, 'fixture', stage, {}, {})
            self.assertEqual(result, 'skipped')
            client.get.assert_not_awaited()
            ScraperVersionManager.publish_incremental(stage, live, backup, package, first=True, branch='main')
            before = {p.name: p.read_bytes() for p in backup.iterdir()}
            stage = Path(directory) / 'second'
            stage.mkdir()
            (stage / filename).write_bytes(b'changed')
            package = {'version': '2', 'sources': {'demo': entries['demo']}}
            with self.assertRaises(ValueError):
                ScraperVersionManager.publish_incremental(stage, live, backup, package, first=False, branch='main')
            self.assertEqual(before, {p.name: p.read_bytes() for p in backup.iterdir()})
            entries['demo']['hashes'][platform] = hashlib.sha256(b'changed').hexdigest()
            retry = Path(directory) / 'retry'
            retry.mkdir()
            (retry / filename).write_bytes(b'changed')
            ScraperVersionManager.publish_incremental(retry, live, backup, package, first=False, branch='main')
            self.assertEqual(set(ScraperVersionManager.load_manifest(backup)['sources']), {'keep', 'demo'})
            self.assertEqual((backup / filename).read_bytes(), b'changed')
            self.assertEqual((live / filename).read_bytes(), b'demo')

    def test_package_rollback(self) -> None:
        """第二个目录的清单换入失败时，两个目录均恢复旧文件。"""
        with tempfile.TemporaryDirectory() as directory:
            source, backup, live = (Path(directory) / name for name in ('src', 'bak', 'live'))
            manifest = ScraperVersionManager.MANIFEST_FILENAME
            old = {'a.so': b'old', 'stale.so': b'old', manifest: b'old', 'user.txt': b'user'}
            for dest in (backup, live, source):
                dest.mkdir()
                data = old if dest != source else {'a.so': b'new', 'b.so': b'new', manifest: b'new'}
                for name, value in data.items():
                    (dest / name).write_bytes(value)
            replace = os.replace

            def fail_last(src: Path, dst: Path) -> None:
                if dst == live / manifest and src.name.startswith('new-'):
                    raise OSError('模拟发布中断')
                replace(src, dst)

            with patch('os.replace', side_effect=fail_last), self.assertRaises(OSError):
                ScraperVersionManager.copy_scraper_files(source, backup, clear_dst=True, mirror_dir=live)
            for dest in (backup, live):
                self.assertEqual({p.name: p.read_bytes() for p in dest.iterdir()}, old)

    def test_replace(self) -> None:
        """替换假文件时旧句柄仍读取旧数据，不加载任何动态库。"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dest = root / 'target'
            dest.mkdir()
            (root / 'probe.so').write_bytes(b'new')
            path = dest / 'probe.so'
            path.write_bytes(b'old')
            with path.open('rb') as previous:
                self.assertEqual(ScraperVersionManager.copy_scraper_files(root, dest), 1)
                self.assertEqual(previous.read(), b'old')
                self.assertEqual(path.read_bytes(), b'new')
