#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_engine_lifecycle_concurrency.py — OPT-1 引擎状态写并发守护

A 多进程并发 record_failure 无丢写（8 进程 × 50 写，expected=400）
B 并发写后 JSON 合法、无损坏
C 无 .engine-state.*.tmp 残留（原子写）
D 每引擎计数准确（total_calls / total_failures）
E 新增实例重载后状态与磁盘一致

全程 tempfile，不污染 ~/.infoseek；真实调用 EngineLifecycle（非合成探针）。
"""
import json
import multiprocessing as mp
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))

_tmp = Path(tempfile.mkdtemp(prefix='el_conc_'))
os.environ['INFOSEEK_DATA_DIR'] = str(_tmp)
import engine_lifecycle as el  # noqa: E402

_P = _F = 0


def ok(name, cond, extra=''):
    global _P, _F
    if cond:
        _P += 1; print(f'  PASS {name} {extra}')
    else:
        _F += 1; print(f'  FAIL {name} {extra}')


def _writer(wid, n, barrier, q):
    """子进程：独立实例 + Barrier 同步起跑，各自对同一引擎写 n 次。"""
    el.reset_instance()
    lc = el.EngineLifecycle()
    barrier.wait()
    try:
        for _ in range(n):
            lc.record_failure('EngineX', Exception('boom'))
        q.put((wid, 'ok'))
    except Exception as e:
        q.put((wid, repr(e)))


if __name__ == '__main__':
    W, N = 8, 50
    expected = W * N
    state = _tmp / 'engine_state.json'
    if state.exists():
        state.unlink()
    el.reset_instance()
    el.EngineLifecycle().reset()  # 初始化空状态

    ctx = mp.get_context('fork')
    barrier = ctx.Barrier(W)
    q = ctx.Queue()
    procs = [ctx.Process(target=_writer, args=(w, N, barrier, q)) for w in range(W)]
    [p.start() for p in procs]
    [p.join(timeout=60) for p in procs]

    errs = [q.get(timeout=5) for _ in range(W)]
    ok('进程无异常', all(s == 'ok' for _, s in errs), f'errs={[e for _, e in errs if e != "ok"]}')

    # A/B: JSON 合法 + 计数
    try:
        data = json.loads(state.read_text(encoding='utf-8'))
        corruption = 0
    except Exception as e:
        data = {}
        corruption = 1
    ok('B JSON 无损坏', corruption == 0)
    st = data.get('EngineX', {})
    actual = st.get('total_failures', 0)
    ok('A 无丢写', actual == expected, f'expected={expected} actual={actual} lost={expected - actual}')
    ok('D total_calls 准确', st.get('total_calls', 0) == expected,
       f'total_calls={st.get("total_calls", 0)}')
    ok('D fail_count 累计', st.get('fail_count', 0) == expected,
       f'fail_count={st.get("fail_count", 0)}')

    # C: 无临时残留
    leftovers = list(_tmp.glob('.engine-state.*.tmp'))
    ok('C 无 .tmp 残留', not leftovers, f'leftovers={[p.name for p in leftovers]}')

    # E: 新实例重载一致
    el.reset_instance()
    lc2 = el.EngineLifecycle()
    ok('E 重载后 total_failures 一致',
       lc2.status().get('EngineX', {}).get('total_failures') == expected)

    print(f'\n=== lifecycle 并发守护: {_P} PASS / {_F} FAIL ===')
    sys.exit(1 if _F else 0)
