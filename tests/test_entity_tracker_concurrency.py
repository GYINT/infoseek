#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_entity_tracker_concurrency.py — OPT-2 实体命中写并发守护

A 多进程并发 record_hit 无丢写（8 进程 × 50 写，expected=400）
B 并发写后 JSON 合法、无损坏
C 无 .entities_state.*.tmp 残留（唯一 tmp + 原子写）
D 新实例重载后 hit_count_30d 与磁盘一致

全程 tempfile，不污染 ~/.infoseek；真实调用 EntityTracker（非合成探针）。
"""
import json
import multiprocessing as mp
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
CORE = ROOT / 'core'
sys.path.insert(0, str(CORE))

_tmp = Path(tempfile.mkdtemp(prefix='et_conc_'))
os.environ['INFOSEEK_DATA_DIR'] = str(_tmp)
import entity_tracker as et  # noqa: E402

_ENTITY = 'OpenAI'  # entities.yaml 中稳定存在的实体
_P = _F = 0


def ok(name, cond, extra=''):
    global _P, _F
    if cond:
        _P += 1; print(f'  PASS {name} {extra}')
    else:
        _F += 1; print(f'  FAIL {name} {extra}')


def _writer(wid, n, barrier, q):
    """子进程：独立实例 + Barrier 同步起跑，各自对同一实体写 n 次。"""
    et.reset_tracker()
    tracker = et.EntityTracker()
    barrier.wait()
    try:
        for _ in range(n):
            tracker.record_hit(_ENTITY)
        q.put((wid, 'ok'))
    except Exception as e:
        q.put((wid, repr(e)))


if __name__ == '__main__':
    W, N = 8, 50
    expected = W * N
    state = _tmp / 'entities_state.json'
    if state.exists():
        state.unlink()
    et.reset_tracker()

    ctx = mp.get_context('fork')
    barrier = ctx.Barrier(W)
    q = ctx.Queue()
    procs = [ctx.Process(target=_writer, args=(w, N, barrier, q)) for w in range(W)]
    [p.start() for p in procs]
    [p.join(timeout=60) for p in procs]

    errs = [q.get(timeout=5) for _ in range(W)]
    ok('进程无异常', all(s == 'ok' for _, s in errs), f'errs={[e for _, e in errs if e != "ok"]}')

    # A/B: JSON 合法 + 无丢写
    try:
        data = json.loads(state.read_text(encoding='utf-8'))
        corruption = 0
    except Exception:
        data = {}
        corruption = 1
    ok('B JSON 无损坏', corruption == 0)
    ents = data.get('entities', {})
    actual = ents.get(_ENTITY, {}).get('hit_count_30d', 0)
    ok('A 无丢写', actual == expected, f'expected={expected} actual={actual} lost={expected - actual}')

    # C: 无临时残留
    leftovers = list(_tmp.glob('.entities_state.*.tmp'))
    ok('C 无 .tmp 残留', not leftovers, f'leftovers={[p.name for p in leftovers]}')

    # D: 新实例重载一致
    et.reset_tracker()
    t2 = et.EntityTracker()
    reloaded = t2._state.get(_ENTITY, {}).get('hit_count_30d', 0)
    ok('D 重载后 hit_count_30d 一致', reloaded == expected, f'reloaded={reloaded}')

    print(f'\n=== entity_tracker 并发守护: {_P} PASS / {_F} FAIL ===')
    sys.exit(1 if _F else 0)
