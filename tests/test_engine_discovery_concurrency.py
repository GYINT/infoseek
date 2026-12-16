#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_engine_discovery_concurrency.py — M4 并发/压力守护

A 并发 add 100 个不同候选 → 全部入池（无丢写）
B 并发 add 同端点 100 次 → 仅 1 条（去重 + 锁）
C 并发 promote/reject 混合 → 状态合法
D 压力 2000 次 validate（纯函数）
E 并发 scan-tools → 无异常
F 无 .tmp 残留
G 读线程始终能解析合法 JSON
"""
import concurrent.futures as cf
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import engine_discovery as ed  # noqa: E402

_tmp = Path(tempfile.mkdtemp(prefix='m4_conc_'))
ed.CAND_PATH = _tmp / 'engine-candidates.json'
ed._AUDIT_PATH = _tmp / 'audit.log'
ed._LOCK_PATH = _tmp / '.lock'
ed.MAX_CANDIDATES = 500

_P = _F = 0


def ok(cond, name, detail=''):
    global _P, _F
    if cond:
        _P += 1
        print(f'  ✅ {name}' + (f' — {detail}' if detail else ''))
    else:
        _F += 1
        print(f'  ❌ {name}' + (f' — {detail}' if detail else ''))


def raw():
    return json.loads(ed.CAND_PATH.read_text(encoding='utf-8'))


print('\n[A] 并发 add 100 不同候选')
errs = []


def one(i):
    try:
        ed.add_candidate({'name': f'engine-{i}', 'tool': f'search_{i}'})
    except Exception as e:
        errs.append(repr(e))


with cf.ThreadPoolExecutor(max_workers=32) as ex:
    list(ex.map(one, range(100)))
n = len(raw()['candidates'])
ok(not errs, f'无异常（errs={len(errs)}）')
ok(n == 100, f'100 条全部入池（实测 {n}）')

print('\n[B] 并发 add 同端点 100 次')
before = len(raw()['candidates'])
res = []


def one_dup(_):
    try:
        res.append(ed.add_candidate({'name': 'same-sig', 'tool': 'dup_tool'}))
    except Exception as e:
        errs.append(repr(e))


with cf.ThreadPoolExecutor(max_workers=32) as ex:
    list(ex.map(one_dup, range(100)))
after = len(raw()['candidates'])
dups = sum(1 for r in res if r.get('duplicate'))
oks = sum(1 for r in res if r.get('ok'))
ok(after == before + 1, f'仅新增 1 条（{before}→{after}）')
ok(oks == 1 and dups == 99, f'ok={oks} dup={dups}')

print('\n[C] 并发 promote/reject')
ids = []
for i in range(20):
    r = ed.add_candidate({'name': f'pm-{i}', 'tool': f'pms_{i}'})
    ids.append(r['id'])


def one_state(i):
    if i < 10:
        ed.promote(ids[i])
    else:
        ed.reject(ids[i], 'batch')


with cf.ThreadPoolExecutor(max_workers=20) as ex:
    list(ex.map(one_state, range(20)))
d = raw()['candidates']
act = sum(1 for i in ids if d[i]['status'] == 'active')
rej = sum(1 for i in ids if d[i]['status'] == 'rejected')
ok(act == 10 and rej == 10, f'active={act} rejected={rej}')

print('\n[D] 压力 2000 次 validate')
items = [ed.normalize_candidate({'name': f's{i}', 'tool': f't{i}'}) for i in range(2000)]
bad = 0
for c in items:
    okv, _ = ed.validate_candidate(c)
    if not okv:
        bad += 1
ok(bad == 0, f'2000 次校验无异常（bad={bad}）')

print('\n[E] 并发 scan-tools')
tools = [{'name': f'web_search_{i}', 'description': 'search the web'} for i in range(50)]
scan_errs = []


def one_scan(_):
    try:
        ed.discover_from_tools(tools)
    except Exception as e:
        scan_errs.append(repr(e))


with cf.ThreadPoolExecutor(max_workers=16) as ex:
    list(ex.map(one_scan, range(50)))
ok(not scan_errs, f'并发发现无异常（errs={len(scan_errs)}）')

print('\n[F] 无 .tmp 残留')
left = list(_tmp.glob('.engine-candidates.*.tmp'))
ok(not left, f'残留 {len(left)}')

print('\n[G] 读线程始终合法')
stop = threading.Event()
read_errs = []


def reader():
    while not stop.is_set():
        try:
            json.loads(ed.CAND_PATH.read_text(encoding='utf-8'))
        except Exception as e:
            read_errs.append(repr(e))
            return


ths = [threading.Thread(target=reader) for _ in range(4)]
for t in ths:
    t.start()
with cf.ThreadPoolExecutor(max_workers=16) as ex:
    list(ex.map(lambda i: ed.add_candidate({'name': f'r-{i}', 'tool': f'rs_{i}'}), range(200)))
stop.set()
for t in ths:
    t.join(timeout=5)
ok(not read_errs, f'读侧无异常（errs={len(read_errs)}）')

print(f'\n{"="*50}\nPASS = {_P} / FAIL = {_F}')
if _F:
    sys.exit(1)
