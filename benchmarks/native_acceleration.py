"""Linux 离线服务基准；在仓库根目录执行（需可导入的 release 扩展）。

venv/bin/python -m benchmarks.native_acceleration --sizes 64 1024 8192
venv/bin/python -m benchmarks.native_acceleration --cases parse_xml --sizes 20000 --workers 4 --seconds 120

每个规模、能力和后端各起一个新进程。标准输出为逐行 JSON，时间单位 ms，内存单位 MiB。
临时将被测能力的分派阈值置零，串行计时含服务分派和跨语言转换；不含造数、预热、摘要、
并发压测。并发阶段按批次间隔采集常驻内存；峰值为进程累计高水位和实测 RSS 的最大值
（含初始化和造数），并非单次分配量或泄漏判定。
"""
import argparse
import gc
import hashlib
import json
import random
import resource
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from functools import partial
from typing import Any, Callable

import psutil

from src.services._native import runtime
from src.services.rust_acceleration_service import get_rust_acceleration_service


# 键为真实扩展符号；值为业务方法。基准只通过服务调用，不绕开参数转换。
CASES = {
    'generate_xml': 'generate_xml', 'parse_xml': 'parse_xml', 'normalize_batch': 'normalize_batch',
    'sample_indices': 'sample', 'filter_literals': 'filter_comments', 'repeat_indices': 'highlight',
    'format_output': 'format_output', 'candidate_masks': 'candidate_masks',
    'merge_order': 'merge', 'adjust_times': 'adjust_times',
    'playback_pipeline': 'prepare_playback', 'filter_regex': 'filter_comments',
    'normalize_search_titles': 'normalize_search_titles', 'fallback_match_scores': 'fallback_match_scores',
    'episode_mappings': 'episode_mappings', 'extract_season_episode_batch': 'extract_season_episode_batch',
    'density': 'density', 'merge_sources': 'merge_sources', 'playback_timing': 'playback_timing',
}


def _fixture(case: str, size: int) -> Callable[[], Any]:
    service = get_rust_acceleration_service()
    method = getattr(service, CASES[case])
    if case == 'normalize_search_titles':
        return partial(method, [f'[1080P] 標題：ABC {i}（第二季）' for i in range(size)])
    if case == 'fallback_match_scores':
        return partial(method, [(i % 101, bool(i % 2), None if i % 3 else True, False) for i in range(size)])
    if case == 'extract_season_episode_batch':
        names = ['中文剧名.S01E02', '第2季第55集', '1x12', 'ep12', 'Movie', '第２集']
        return partial(method, [f'{i:05d} {names[i % len(names)]}' for i in range(size)])
    if case == 'episode_mappings':
        indices = {25000136010000 + i: i for i in range(1, size + 1)}
        return partial(method, indices, 'demo', '123', '测试', 1, 1700000000.)
    if case == 'candidate_masks':
        titles = [f'{s}{i}' for i, s in enumerate(['动画', '劇場版', 'Sword Art', 'カナ'] * ((size + 3) // 4))]
        return partial(method, titles[:size], ['动画', '映画', 'Sword Art', '한글', 'カナ', '动漫'])
    if case == 'adjust_times':
        return partial(method, [i / 2 for i in range(size)], scale=(1368., 1400.))
    rows = [dict(p=f'{i/2},1,25,16777215,0,0,[demo],{i},0', t=i/2, cid=i+1,
                 m=['广告', '精彩 X20', '普通<&>😃', f'第{i}条'][i % 4]) for i in range(size)]
    if case == 'generate_xml':
        return partial(method, rows, 31)
    if case == 'merge_sources':
        return partial(method, [(rows[:size // 2], 0.), (rows[size // 2:], -1.2)], True)
    if case == 'playback_timing':
        return partial(method, [row['p'] for row in rows], [(1., None)] * size, True)
    if case == 'playback_pipeline':
        return partial(method, rows, max(1, size // 3), '广告|推广|123')
    if case == 'filter_regex':
        return partial(method, rows, r'^广告.*|推广[0-9]+')
    if case == 'parse_xml':
        # 两组解析同一份由 Python 生成的标准 XML。
        return partial(method, service.generate_xml(rows, 31))
    if case == 'merge_order':
        rows[:size // 8] = rows[size - size // 8:]
        random.Random(37).shuffle(rows)
        return partial(method, rows, True)
    if case == 'sample_indices':
        random.Random(37).shuffle(rows)
        return partial(method, rows, max(1, size // 3))
    if case == 'filter_literals':
        return partial(method, rows, '广告|推广|123')
    if case == 'repeat_indices':
        return partial(method, rows, [123])
    return partial(method, rows)


def _peak() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 3)


def _rss() -> float:
    return round(psutil.Process().memory_info().rss / 2**20, 3)


def _stress(call: Callable[[], Any], workers: int, seconds: float) -> dict:
    # 每个线程只保留当前调用，避免积压 Future 持有完整输出，影响内存趋势。
    def run() -> None:
        call()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        start = time.perf_counter()
        rounds = 0
        samples = [_rss()]
        while True:
            # 线程池不会像 asyncio.to_thread 一样自动继承临时阈值。
            futures = [pool.submit(copy_context().run, run) for _ in range(workers)]
            for future in futures:
                future.result()
            rounds += 1
            elapsed = time.perf_counter() - start
            if not seconds or rounds == 1 or elapsed >= seconds * (len(samples) - 1) / 10:
                samples.append(_rss())
            if rounds >= 5 and elapsed >= seconds:
                break
    gc.collect()
    after_gc = _rss()
    return dict(workers=workers, rounds=rounds, elapsed_s=round(elapsed, 4), rss_samples=samples,
                rss_after_gc=after_gc, peak=max(_peak(), after_gc, *samples))


def _measure(case: str, size: int, args: argparse.Namespace) -> dict:
    runtime.configure(False)
    call = _fixture(case, size)
    native = args.backend == 'rust'
    runtime.configure(native)
    with runtime.override_thresholds({case: 0}):
        baseline = runtime.status()['statistics'][case]['hits']
        call()
        times = []
        for _ in range(args.repeat):
            start = time.perf_counter_ns()
            call()
            times.append((time.perf_counter_ns() - start) / 1e6)
        serial_peak = _peak()
        stress = _stress(call, args.workers, args.seconds)
        random.seed(123)
        data = json.dumps(call(), sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
        hits = runtime.status()['statistics'][case]['hits'] - baseline
        expected = args.repeat + 2 + args.workers * stress['rounds'] if native else 0
        return dict(median_ms=statistics.median(times), serial_peak=serial_peak, stress=stress,
                    hits=hits, backend_ok=hits == expected,
                    digest=hashlib.sha256(data).hexdigest())


def main() -> int:
    """逐组运行两套实现；缺失扩展、意外回退或结果差异均返回非零退出码。"""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--cases', nargs='+', choices=CASES, default=list(CASES))
    parser.add_argument('--sizes', nargs='+', type=int, default=[64, 1024, 8192])
    parser.add_argument('--repeat', type=int, default=11)
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--seconds', type=float, default=0, help='每组最短并发压测秒数，至少五轮')
    parser.add_argument('--backend', choices=['python', 'rust'], help=argparse.SUPPRESS)
    args = parser.parse_args()
    if min(args.sizes) < 2 or min(args.repeat, args.workers) < 1 or not 0 <= args.seconds < float('inf'):
        parser.error('规模至少 2，重复次数和线程数必须为正，并发时长须非负且有限')
    if args.backend:
        print(json.dumps(_measure(args.cases[0], args.sizes[0], args)))
        return 0
    missing = set(args.cases).difference(runtime.status()['capabilities'])
    if missing:
        parser.error(f'扩展缺失或版本不兼容：{sorted(missing)}')
    failed = False
    for size in args.sizes:
        for case in args.cases:
            cmd = [sys.executable, '-B', '-m', 'benchmarks.native_acceleration', '--cases', case,
                   '--sizes', str(size), '--repeat', str(args.repeat), '--workers', str(args.workers),
                   '--seconds', str(args.seconds), '--backend']
            py, rust = [json.loads(subprocess.check_output([*cmd, backend])) for backend in ('python', 'rust')]
            equal = py.pop('digest') == rust.pop('digest', None)
            valid = equal and py['backend_ok'] and rust['backend_ok']
            speedup = round(py['median_ms'] / rust['median_ms'], 3) if valid else None
            print(json.dumps(dict(case=case, size=size, equal=equal, speedup=speedup, python=py, rust=rust)), flush=True)
            failed |= not valid
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
