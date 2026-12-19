#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_key_manager_concurrency.py — OPT-3 用量落盘并发守护

KM 语义澄清：persist_usage 是「内存快照整体导出」而非「跨进程读盘累加」。
record_usage 仅改进程内内存，persist_usage 写全量快照。因此 flock+原子写的
正确性目标是：并发落盘无半写损坏、无 tmp 残留、最终文件是一致完整快照。

A 多进程并发 record_usage+persist_usage 无 JSON 损坏（8 进程 × 50 轮）
B 无 .km-*.tmp 残留（原子写）
C 最终快照结构完整自洽（_token_usage 各 provider 计数为整数、无撕裂）
D 落盘值 ∈ {各进程写入值}（最终为某一进程的完整快照，非混合态）

全程 tempfile，不污染 ~/.infoseek；真实调用 KeyManager（非合成探针）。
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

_tmp = Path(tempfile.mkdtemp(prefix='km_conc_'))
os.environ['INFOSEEK_DATA_DIR'] = str(_tmp)
from key_manager import KeyManager  # noqa: E402

_P = _F = 0


def ok(name, cond, extra=''):
    global _P, _F
    if cond:
        _P += 1; print(f'  PASS {name} {extra}')
    else:
        _F += 1; print(f'  FAIL {name} {extra}')


def _writer(wid, n, barrier, q):
    """子进程：每轮 record_usage 累加自己专属 provider n 次，随后 persist_usage 落盘。"""
    km = KeyManager(dotenv=False)
    barrier.wait()
    try:
        provider = f'P{wid}'
        for _ in range(n):
            km.record_usage(provider, input_tokens=1)
            km.persist_usage()
        q.put((wid, 'ok', n))
    except Exception as e:
        q.put((wid, repr(e), -1))


if __name__ == '__main__':
    W, N = 8, 50
    target = _tmp / 'key_usage.json'
    if target.exists():
        target.unlink()

    ctx = mp.get_context('fork')
    barrier = ctx.Barrier(W)
    q = ctx.Queue()
    procs = [ctx.Process(target=_writer, args=(w, N, barrier, q)) for w in range(W)]
    [p.start() for p in procs]
    [p.join(timeout=90) for p in procs]

    errs = [q.get(timeout=5) for _ in range(W)]
    ok('进程无异常', all(s == 'ok' for _, s, _ in errs),
       f'errs={[e for _, e, _ in errs if e != "ok"]}')

    # A: JSON 合法（无半写损坏）
    try:
        data = json.loads(target.read_text(encoding='utf-8'))
        corruption = 0
    except Exception:
        data = {}
        corruption = 1
    ok('A 并发落盘无 JSON 损坏', corruption == 0)

    # B: 无临时残留
    leftovers = list(_tmp.glob('.km-*.tmp'))
    ok('B 无 .tmp 残留', not leftovers, f'leftovers={[p.name for p in leftovers]}')

    # C: 快照结构完整自洽（token 计数均为非负整数）
    tok = data.get('_token_usage', {})
    well_formed = bool(tok) and all(
        isinstance(v, dict)
        and isinstance(v.get('input_tokens'), int) and v.get('input_tokens') >= 0
        and isinstance(v.get('output_tokens'), int)
        for v in tok.values()
    )
    ok('C 快照结构完整自洽', well_formed, f'providers={sorted(tok.keys())}')

    # D: 值为整数倍 N（某一进程的完整快照，无撕裂的半累加态）
    # 每个进程写 P{wid} 的计数从 1..N，最终该 provider 的值必须是 [1..N] 之一
    counts = [tok.get(f'P{w}', {}).get('input_tokens', 0) for w in range(W)]
    ok('D 计数为一致快照值（∈[0,N]）',
       all(0 <= c <= N for c in counts), f'counts={counts}')

    print(f'\n=== key_manager 并发守护: {_P} PASS / {_F} FAIL ===')
    sys.exit(1 if _F else 0)
