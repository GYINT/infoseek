#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_engine_tiering_concurrency.py — M3 并发/压力守护

A 同引擎并发 observe 1000 次 → 计数精确（无丢写）
B 12 引擎并发 set_tier → 全部落盘
C 多引擎并发 observe → 各自记录正确
D 2000 次压力 observe → 无异常 + 时限
E 无 .tmp 残留
F 审计有记录
G 读写混合并发 → 读侧无异常
"""
import concurrent.futures as cf
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import engine_tiering as et  # noqa: E402

_tmp = Path(tempfile.mkdtemp(prefix='m3_conc_'))
et.TIERS_PATH = _tmp / 'engine-tiers.json'
et._AUDIT_PATH = _tmp / 'audit.log'
et._LOCK_PATH = _tmp / '.lock'
et.COOLDOWN_SECONDS = 0
os.environ.pop('INFOSEEK_ENGINE_TIERING', None)

ENGINES = ['exa', 'tavily', 'zhipu', 'metaso', 'tinyfish', 'qveris',
           'duckduckgo-html', 'bing-rss', 'jina-ai', 'wikipedia',
           'cn-ai-web', 'workbuddy-websearch']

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
    return json.loads(et._runtime_path().read_text(encoding='utf-8'))


print('\n[A] 同引擎并发 observe 1000 次')
errs = []


def one_fail(_):
    try:
        et.observe('exa', False)
    except Exception as e:
        errs.append(repr(e))


with cf.ThreadPoolExecutor(max_workers=100) as ex:
    list(ex.map(one_fail, range(1000)))
st = raw()['engines']['exa']
ok(not errs, f'无异常（errs={len(errs)}）')
ok(st['fail_streak'] == 1000, f"fail_streak == 1000（实测 {st['fail_streak']}）")
ok(st['tier'] == 'retired', f"tier == retired（实测 {st['tier']}）")

print('\n[B] 12 引擎并发 set_tier')


def one_set(i):
    et.set_tier(ENGINES[i], ['hot', 'warm', 'cold', 'retired'][i % 4], pin=True)


with cf.ThreadPoolExecutor(max_workers=12) as ex:
    list(ex.map(one_set, range(12)))
data = raw()['engines']
tiers = et.list_tiers()
ok(all(n in tiers for n in ENGINES), '12 引擎全部落盘（无丢写）')
ok(len({tiers[n] for n in ENGINES}) == 4, '四种 tier 均写入')

print('\n[C] 多引擎并发 observe')


def one_mixed(i):
    n = ENGINES[i % len(ENGINES)]
    et.observe(n, i % 3 != 0)


with cf.ThreadPoolExecutor(max_workers=32) as ex:
    list(ex.map(one_mixed, range(320)))
data = et._load()['engines']   # 合并视图（B 中部分引擎被 pin，证据不写 runtime）
ok(all(isinstance(data[n].get('fail_streak'), int) for n in ENGINES), '记录字段完整')

print('\n[D] 压力 2000 次')
t0 = time.time()
bad = 0
for i in range(2000):
    try:
        et.observe(ENGINES[i % len(ENGINES)], i % 2 == 0)
    except Exception:
        bad += 1
el = time.time() - t0
ok(bad == 0, f'2000 次无异常（bad={bad}）')
ok(el < 60, f'耗时 {el:.1f}s < 60s')

print('\n[E] 无 .tmp 残留')
left = list(_tmp.glob('.engine-tiers.*.tmp'))
ok(not left, f'残留 {len(left)}')

print('\n[F] 审计')
lines = [l for l in et._AUDIT_PATH.read_text(encoding='utf-8').splitlines() if l.strip()]
ok(len(lines) > 0, f'审计 {len(lines)} 条')

print('\n[G] 读写混合')
stop = threading.Event()
read_errs = []


def reader():
    while not stop.is_set():
        try:
            et.tier_of('exa'); et.list_tiers(); et.report()
        except Exception as e:
            read_errs.append(repr(e))
            return


ths = [threading.Thread(target=reader) for _ in range(6)]
for t in ths:
    t.start()
with cf.ThreadPoolExecutor(max_workers=16) as ex:
    list(ex.map(lambda i: et.observe(ENGINES[i % len(ENGINES)], True), range(300)))
stop.set()
for t in ths:
    t.join(timeout=5)
ok(not read_errs, f'读侧无异常（errs={len(read_errs)}）')

print(f'\n{"="*50}\nPASS = {_P} / FAIL = {_F}')
if _F:
    sys.exit(1)
