"""弹幕拆分与合并编排，沿用前端字段与历史时间处理规则。"""

import asyncio
import logging
from contextlib import asynccontextmanager
from math import isfinite
from pathlib import Path
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional
from xml.etree import ElementTree

from src.services.service_container import get_database_service
from src.services.cache_service import get_cache_service
from src.services.file_storage_service import get_file_storage_service, wait_for_settlement
from src.services.rust_acceleration_service import get_rust_acceleration_service
from src.utils.parsing.xml_repair import repair_danmaku_xml
from src.utils.storage.path_template import generate_danmaku_path
from src.workflows.danmaku_paths import ReferenceRows, cleanup_unreferenced_paths, read_reference_rows, select_write_path

logger = logging.getLogger(__name__)


def _parse_edit_xml(content: str) -> ElementTree.Element:
    """校时应保留根节点内的 XML 注释和处理指令。"""
    parser = ElementTree.XMLParser(target=ElementTree.TreeBuilder(insert_comments=True, insert_pis=True))
    return ElementTree.fromstring(content, parser=parser)


class DanmakuEditWriteContext:
    """编辑流程的单次业务状态；文件能力委托文件服务，事务委托数据库服务。"""

    def __init__(self) -> None:
        self.db = get_database_service()
        self.fs = get_file_storage_service()
        self.backups: Dict[Path, Optional[str]] = {}
        self.obsolete: set[Path] = set()
        self.written: set[Path] = set()
        self.affected_episodes: set[int] = set()
        self._references: ReferenceRows | None = None

    @asynccontextmanager
    async def transaction(self) -> AsyncGenerator[None, None]:
        """声明业务事务与补偿范围，不自行实现数据库提交或回滚。"""
        outcome = self.db.TransactionOutcome()
        async with self.fs.danmaku_mutation():
            try:
                async with self.db.transaction(outcome=outcome):
                    yield
            except BaseException:
                if outcome.can_restore_files:
                    if not await self.fs.restore_backups(self.backups):
                        logger.error("弹幕编辑补偿未完成，需人工恢复文件")
                elif outcome.status != "committed":
                    logger.error("弹幕编辑事务结果未知，保留文件待核查：%s", list(self.backups))
                raise
            finally:
                # 不把事务中未提交的变化用于清理、补偿或下一次编辑。
                self._references = None
                # 已提交后的取消仍须完成收尾，且不能误入恢复旧文件的分支。
                if outcome.status == "committed":
                    await wait_for_settlement(self._after_commit())

    async def _after_commit(self) -> None:
        """持锁完成提交后清理与缓存失效，单项失败不阻断其余收尾。"""
        # 提交后重新读取引用，不以 obsolete/written 的字符串差集决定删除。
        await cleanup_unreferenced_paths(self.obsolete)
        for episode_id in self.affected_episodes:
            try:
                cache = get_cache_service()
                await cache.delete(f"fetch_comments_{episode_id}", region="default")
                for key in await cache.keys(f"sampled_{episode_id}_*", region="default"):
                    await cache.delete(key, region="default")
            except Exception:
                logger.exception("弹幕编辑已提交，缓存失效失败：%s", episode_id)

    async def read_xml(self, episode: Any) -> tuple[ElementTree.Element, str]:
        """读取并校验原 XML，不归一化历史参数或丢弃扩展属性。"""
        self.affected_episodes.add(episode.id)
        path = self.fs.resolve_fs_path(episode.danmakuFilePath)
        if not path or not self.fs.exists(path):
            raise ValueError(f"分集 {episode.id} 的弹幕文件不存在")
        content = await self.fs.read_text(path)
        if not content:
            raise ValueError(f"分集 {episode.id} 的弹幕文件读取失败或为空")
        # 先尝试直接解析；失败时用修复工具宽容处理，修复后写回 content
        try:
            root = _parse_edit_xml(content)
        except ElementTree.ParseError as exc:
            repaired = repair_danmaku_xml(content, episode.id, file_path=str(path))
            if repaired is None:
                raise ValueError(
                    f"分集 {episode.id} 的弹幕文件格式损坏，无法修复（{exc}）"
                ) from exc
            content = repaired
            root = _parse_edit_xml(content)
        # 播放允许容错，编辑不能把跳过的坏节点静默覆盖丢失。
        nodes = list(root.iter('d'))
        if root.tag != 'i' or len(nodes) != len(root.findall('d')):
            raise ValueError("弹幕 XML 结构异常，拒绝覆盖源文件")
        if any(not node.get('p') or len(node.get('p', '').split(',')) < 3
               or len(node) for node in nodes):
            raise ValueError("弹幕节点参数缺失或含有不支持的子节点")
        return root, content

    async def read(self, episode: Any) -> List[Dict[str, Any]]:
        """拆分、合并需要标准化后的弹幕字典，同时拒绝不完整解析。"""
        root, content = await self.read_xml(episode)
        comments = await get_rust_acceleration_service().execute_async('danmaku.parse_xml', content)
        if len(comments) != len(root.findall('d')):
            raise ValueError("弹幕解析不完整，拒绝覆盖源文件")
        if any(not isfinite(c['t']) for c in comments):
            raise ValueError("弹幕时间必须为有限数值")
        return comments

    async def write(
        self, path: Path, content: str, episode_id: int, comment_count: int,
    ) -> None:
        """选择独立写入目标，并在同一事务回写路径与数量。"""
        episode = await self.db.episode.get_by_id_with_relations(episode_id)
        if episode is None:
            raise ValueError("目标分集已不存在")
        old_path = await asyncio.to_thread(self.fs.resolve_fs_path, episode.danmakuFilePath)
        if episode.danmakuFilePath and old_path is None:
            raise ValueError("原弹幕路径无法解析，拒绝修改")
        old_path = await asyncio.to_thread(self.fs.canonical_path, old_path) if old_path else None
        if self._references is None:
            self._references = await read_reference_rows(self.db)
        path = await select_write_path(path, episode_id, self._references)
        # 共享目标已分离；无归属的现有文件仍不能因模板碰撞而被覆盖。
        if await asyncio.to_thread(self.fs.path_occupied, path) and (
            old_path is None or not await asyncio.to_thread(self.fs.same_file_path, path, old_path)
        ):
            raise ValueError(f"目标弹幕文件已存在：{path}")
        await self.fs.write_with_backup(path, content, self.backups)
        stored = self.fs.to_web_path(path)
        if not stored or not await self.db.episode.update_danmaku_info(episode_id, stored, comment_count):
            raise ValueError("目标分集已不存在")
        self._references[0][episode_id] = stored
        self.written.add(path)
        self.affected_episodes.add(episode_id)
        if old_path:
            # 是否仍被引用交由提交后的重新查询决定，包括本集继续引用的情形。
            self.obsolete.add(old_path)

    async def save(self, episode: Any, comments: List[Dict[str, Any]], config: Any) -> None:
        """生成模板路径后复用共享保护写入，统一更新分集元信息。"""
        episode = await self.db.episode.get_by_id_with_relations(episode.id)
        if episode is None:
            raise ValueError("目标分集已不存在")
        _, path = await generate_danmaku_path(episode, config)
        xml = await get_rust_acceleration_service().execute_async(
            'danmaku.generate_xml', comments, episode.id, episode.source.providerName)
        await self.write(path, xml, episode.id, len(comments))

    async def delete(self, episode: Any) -> None:
        """删除数据库记录并延后清理文件，回滚期间保留原文件。"""
        self.affected_episodes.add(episode.id)
        path = self.fs.resolve_fs_path(episode.danmakuFilePath)
        if path:
            self.obsolete.add(path.absolute())
        if not await self.db.episode.delete(episode.id):
            raise ValueError("源分集已不存在")
        self.forget_reference(episode.id)

    def forget_reference(self, episode_id: int) -> None:
        """同一编辑事务中删除分集后，释放该分集的路径引用。"""
        if self._references is not None:
            self._references[0].pop(episode_id, None)


def retime_xml(root: ElementTree.Element, transform: Callable[[float], float]) -> tuple[str, int]:
    """只改时间字段，保留原 XML 的头信息、节点顺序和任意长度的 p 后缀。"""
    nodes = root.findall('d')
    for node in nodes:
        first, comma, rest = node.attrib['p'].partition(',')
        seconds = float(first)
        if not isfinite(seconds):
            raise ValueError('弹幕时间必须为有限数值')
        time = transform(seconds)
        if not isfinite(time) or time < 0:
            raise ValueError('校时后的弹幕时间必须为非负有限数值')
        stamp = f'{time:.3f}'
        node.set('p', stamp + comma + rest)
        if 't' in node.attrib:
            node.set('t', stamp)
    return ElementTree.tostring(root, encoding='unicode', xml_declaration=True), len(nodes)


def shift_comments(comments: List[Dict[str, Any]], seconds: float, clamp: bool = False) -> List[Dict[str, Any]]:
    """复制后同时调整排序时间和 XML 参数，防止多段拆分互相污染。"""
    if not isfinite(seconds):
        raise ValueError("偏移秒数必须为有限数值")
    result = []
    shifted = get_rust_acceleration_service().adjust_times([c['t'] for c in comments], seconds, clamp)
    for comment, time in zip(comments, shifted, strict=True):
        item = comment.copy()
        if not isfinite(time):
            raise ValueError("偏移后的时间超出范围")
        parts = item['p'].split(',')
        parts[0] = f"{time:.3f}"
        item.update(p=','.join(parts), t=time)
        result.append(item)
    return result


async def split_episode_danmaku(
    source_episode_id: int, splits: List[Dict[str, Any]], delete_source: bool,
    reset_time: bool, config_service: Any,
) -> Dict[str, Any]:
    """按左闭右开区间拆分，验证完成后才修改数据库和文件。"""
    ctx = DanmakuEditWriteContext()
    try:
        async with ctx.transaction():
            source = await ctx.db.episode.get_by_id_with_relations(source_episode_id)
            if not source:
                raise ValueError("源分集不存在")
            if not splits:
                raise ValueError("没有指定拆分配置")
            comments = await ctx.read(source)
            indices = [s['episodeIndex'] for s in splits]
            if len(set(indices)) != len(indices) or any(i < 1 for i in indices):
                raise ValueError("拆分集数必须为正整数且不能重复")
            batches = []
            for item in splits:
                start, end = item['startTime'], item['endTime']
                if not isfinite(start) or not isfinite(end) or start < 0 or end <= start:
                    raise ValueError("拆分时间范围无效")
                existing = await ctx.db.episode.get_by_source_and_index(source.sourceId, item['episodeIndex'])
                if existing and not (delete_source and existing.id == source.id):
                    raise ValueError(f"集数 {item['episodeIndex']} 已存在")
                selected = [c for c in comments if start <= c['t'] < end]
                if selected:
                    batches.append((item, shift_comments(selected, -start) if reset_time else selected))
            if not batches:
                raise ValueError("指定范围内没有弹幕，保留源分集")
            # 同集数拆分复用原记录，避免唯一键冲突和删除后 ID 被重新分配。
            reused = False
            result = []
            for item, selected in batches:
                title = item.get('title') or f"第{item['episodeIndex']}集"
                if delete_source and item['episodeIndex'] == source.episodeIndex:
                    target = await ctx.db.episode.update(source.id, title=title)
                    reused = True
                else:
                    target = await ctx.db.episode.create(source.sourceId, item['episodeIndex'], title)
                await ctx.save(target, selected, config_service)
                result.append({'episodeId': target.id, 'episodeIndex': item['episodeIndex'], 'commentCount': len(selected)})
            if delete_source and not reused:
                await ctx.delete(source)
        return {'success': True, 'newEpisodes': result}
    except ValueError as exc:
        return {'success': False, 'error': str(exc)}
    except Exception:
        logger.exception("分集拆分失败，已尝试回滚并恢复文件")
        return {'success': False, 'error': '拆分失败，请查看服务日志'}


async def merge_episodes_danmaku(
    source_episodes: List[Dict[str, Any]], target_episode_index: int,
    target_title: str, delete_sources: bool, deduplicate: bool, config_service: Any,
) -> Dict[str, Any]:
    """按请求顺序收集、偏移并可选去重；任一源读取失败都不删除原数据。"""
    ctx = DanmakuEditWriteContext()
    try:
        async with ctx.transaction():
            ids = [s['episodeId'] for s in source_episodes]
            if not ids or len(ids) != len(set(ids)):
                raise ValueError("源分集不能为空或重复")
            if target_episode_index < 1 or not target_title.strip():
                raise ValueError("目标集数或标题无效")
            episodes = {e.id: e for e in await ctx.db.episode.get_by_ids(ids)}
            if len(episodes) != len(ids):
                raise ValueError("部分源分集不存在")
            source_id = episodes[ids[0]].sourceId
            batches = []
            for item in source_episodes:
                source = episodes[item['episodeId']]
                batches.append((await ctx.read(source), item.get('offsetSeconds', 0)))
            # 只合并用户选定的分集，各自偏移后再按请求顺序决定去重优先级。
            comments = await get_rust_acceleration_service().execute_async(
                'danmaku.merge_sources', batches, deduplicate,
            )
            del batches
            if not comments:
                raise ValueError("没有收集到任何弹幕")
            target = await ctx.db.episode.get_by_source_and_index(source_id, target_episode_index)
            if target and not (delete_sources and target.id in episodes):
                raise ValueError(f"目标集数 {target_episode_index} 已存在")
            if target:
                target = await ctx.db.episode.update(target.id, title=target_title)
            else:
                target = await ctx.db.episode.create(source_id, target_episode_index, target_title)
            await ctx.save(target, comments, config_service)
            result = {'success': True, 'newEpisodeId': target.id, 'commentCount': len(comments)}
            if delete_sources:
                for source in episodes.values():
                    if source.id != target.id:
                        await ctx.delete(source)
        return result
    except ValueError as exc:
        return {'success': False, 'error': str(exc)}
    except Exception:
        logger.exception("分集合并失败，已尝试回滚并恢复文件")
        return {'success': False, 'error': '合并失败，请查看服务日志'}
