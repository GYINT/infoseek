#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_engine_router_concurrency.py — M1 白名单管理 并发/压力守护

A 并发 add 无丢写（核心：线程+文件锁保护 read-modify-write）
B 并发 set 文件合法
C 读写并发读者无异常
D 1000 次 set 压力（合法 + 时限）
E 无 .tmp 残留
F 审计有记录
"""
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import engine_router as er  # noqa: E402

_tmp = Path(tempfile.mkdtemp(prefix='m1_conc_'))
er.CONFIG_PATH = _tmp / 'engine-routes.json'
er._AUDIT_PATH = _tmp / 'audit.log'
os.environ.pop('INFOSEEK_ENGINE_WHITELIST', None)

_P = _F = 0


def ok(name, cond, extra=''):
    global _P, _F
    if cond:
        _P += 1; print(f'  PASS {name} {extra}')
    else:
        _F += 1; print(f'  FAIL {name} {extra}')


def reset():
    er.CONFIG_PATH.write_text(json.dumps({'whitelist': [], 'probe': {}}), encoding='utf-8')
    er._CONFIG_CACHE['mtime'] = None
    er._CONFIG_CACHE['data'] = None


# A 并发 add
reset()
engines = sorted(er.KNOWN_ENGINES)[:12]
bar = threading.Barrier(len(engines))
errs = []


def worker_add(e):
    bar.wait()
    try:
        er.add_engine(e)
    except Exception as ex:  # noqa
        errs.append((e, repr(ex)))


ts = [threading.Thread(target=worker_add, args=(e,)) for e in engines]
[t.start() for t in ts]; [t.join() for t in ts]
final = set(er.get_whitelist())
lost = set(engines) - final
ok('A 并发 add 无丢写', not lost, f'期望{len(engines)} 实际{len(final)} 丢{sorted(lost)}')

# B 并发 set
reset()
subs = [['exa'], ['tavily'], ['zhipu'], ['metaso'], ['exa', 'tavily'], ['wikipedia']]
bar2 = threading.Barrier(len(subs))


def worker_set(sub):
    bar2.wait()
    try:
        er.set_whitelist(sub)
    except Exception:
        pass


ts2 = [threading.Thread(target=worker_set, args=(s,)) for s in subs]
[t.start() for t in ts2]; [t.join() for t in ts2]
try:
    _bj = json.loads(er.CONFIG_PATH.read_text(encoding='utf-8')); ok('B 并发 set 文件合法 JSON', True)
except Exception:
    _bj = {}; ok('B 并发 set 文件合法 JSON', False)
ok('B 并发 set 结果非空合法', isinstance(_bj.get('whitelist'), list) and len(_bj['whitelist']) >= 1)

# C 读写并发
reset()
stop = threading.Event(); read_errs = []


def reader():
    while not stop.is_set():
        try:
            er.get_whitelist(); er.engine_whitelist()
        except Exception as ex:  # noqa
            read_errs.append(repr(ex)); break


rt = threading.Thread(target=reader); rt.start()
for i in range(200):
    try:
        er.set_whitelist(['exa'] if i % 2 else ['tavily'])
    except Exception:
        pass
stop.set(); rt.join()
ok('C 读写并发读者无异常', not read_errs, str(read_errs[:2]))

# D 压力 1000 次
reset()
t0 = time.time()
for i in range(1000):
    try:
        er.set_whitelist(['exa'])
    except Exception:
        pass
dt = time.time() - t0
try:
    json.loads(er.CONFIG_PATH.read_text(encoding='utf-8')); sj = True
except Exception:
    sj = False
ok('D 1000 次 set 文件合法', sj)
ok('D 1000 次 set 耗时 <30s', dt < 30, f'{dt:.2f}s')

# E/F
ok('E 无 .tmp 残留', not list(_tmp.glob('.engine-routes.*.tmp')))
_al = er._AUDIT_PATH.read_text(encoding='utf-8').strip().splitlines() if er._AUDIT_PATH.exists() else []
ok('F 审计有记录', len(_al) > 0, f'{len(_al)} 行')

print(f'\nM1 并发/压力守护: {_P} PASS / {_F} FAIL')
sys.exit(0 if _F == 0 else 1)
