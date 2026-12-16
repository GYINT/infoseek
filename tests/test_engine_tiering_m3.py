#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_engine_tiering_m3.py — M3 冷热分级 + 复核 守护

A 初值 warm
B warm→hot 滞回（3 次成功）
C hot→warm（2 次失败）
D warm→cold→retired（4/6 次失败）
E retired→cold 复活（2 次复核成功）
F pin 优先 / unpin 恢复
G 冷却期防抖
H order_engines：off 原样 / on 排序
I 校验：未知引擎 / 非法 tier
J recheck_all：TTL 门控 / dry_run / pin 跳过
K 审计落盘
L 零回归：pipeline 默认 off / lifecycle 未改
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))

import engine_tiering as et  # noqa: E402

_tmp = Path(tempfile.mkdtemp(prefix='m3_tier_'))
et.TIERS_PATH = _tmp / 'engine-tiers.json'
et._AUDIT_PATH = _tmp / 'audit.log'
et._LOCK_PATH = _tmp / '.lock'
et.COOLDOWN_SECONDS = 0
os.environ.pop('INFOSEEK_ENGINE_TIERING', None)

_P = _F = 0


def ok(cond, name, detail=''):
    global _P, _F
    if cond:
        _P += 1
        print(f'  ✅ {name}' + (f' — {detail}' if detail else ''))
    else:
        _F += 1
        print(f'  ❌ {name}' + (f' — {detail}' if detail else ''))


def reset_file():
    for p in (et.TIERS_PATH, et._runtime_path()):
        if p.exists():
            p.unlink()
    et._CACHE.update({'gov_mtime': None, 'rt_mtime': None, 'data': None})
    et.COOLDOWN_SECONDS = 0


E = 'exa'

print('\n[A] 初值')
reset_file()
ok(et.tier_of(E) == 'warm', '未记录 → warm')
ok(et.tier_weight(E) == 0.8, 'warm 权重 0.8')

print('\n[B] warm→hot 滞回')
et.observe(E, True); ok(et.tier_of(E) == 'warm', '1 次成功仍 warm')
et.observe(E, True); ok(et.tier_of(E) == 'warm', '2 次成功仍 warm')
et.observe(E, True); ok(et.tier_of(E) == 'hot', '3 次成功 → hot')

print('\n[C] hot→warm')
et.observe(E, False); ok(et.tier_of(E) == 'hot', '1 次失败仍 hot')
et.observe(E, False); ok(et.tier_of(E) == 'warm', '2 次失败 → warm')

print('\n[D] warm→cold→retired')
et.observe(E, False); ok(et.tier_of(E) == 'warm', 'fail=3 仍 warm')
et.observe(E, False); ok(et.tier_of(E) == 'cold', 'fail=4 → cold')
et.observe(E, False); ok(et.tier_of(E) == 'cold', 'fail=5 仍 cold')
et.observe(E, False); ok(et.tier_of(E) == 'retired', 'fail=6 → retired')
ok(et.tier_weight(E) == 0.0, 'retired 权重 0')

print('\n[E] 复活')
ok(et.revalidate(E, lambda n: True) is True, '复核成功 #1')
ok(et.tier_of(E) == 'retired', '1 次成功仍 retired')
et.revalidate(E, lambda n: True)
ok(et.tier_of(E) == 'cold', '2 次成功 → cold（复活）')
st = et.tier_of(E)
ok(st == 'cold', '复活落在 cold 而非直接 hot')

print('\n[F] pin / unpin')
reset_file()
et.set_tier(E, 'hot', pin=True)
for _ in range(10):
    et.observe(E, False)
ok(et.tier_of(E) == 'hot', 'pin 后连续失败不改 tier')
et.unpin(E)
et.observe(E, False); et.observe(E, False)
ok(et.tier_of(E) == 'warm', 'unpin 后证据驱动（2 失败 → warm）')

print('\n[G] 冷却期')
reset_file()
et.COOLDOWN_SECONDS = 9999
for _ in range(3):
    et.observe(E, True)
ok(et.tier_of(E) == 'warm', '冷却期内不迁移')
et.COOLDOWN_SECONDS = 0

print('\n[H] order_engines')
layer = [('Bing-RSS', 1), ('Exa', 2), ('Wikipedia', 3)]
ok(et.order_engines(layer) == layer, '默认 off 原样返回')
et.set_tier('exa', 'hot', pin=True)
et.set_tier('bing-rss', 'cold', pin=True)
et.set_tier('wikipedia', 'retired', pin=True)
os.environ['INFOSEEK_ENGINE_TIERING'] = '1'
ordered = et.order_engines(layer)
ok([n for n, _ in ordered] == ['Exa', 'Bing-RSS', 'Wikipedia'], 'on：hot > cold > retired')
ok([n for n, _ in et.order_engines(layer, drop_retired=True)] == ['Exa', 'Bing-RSS'], 'drop_retired 生效')
os.environ.pop('INFOSEEK_ENGINE_TIERING', None)

print('\n[I] 校验')
try:
    et.set_tier('no-such-engine', 'hot')
    ok(False, '未知引擎应拒绝')
except ValueError:
    ok(True, '未知引擎 ValueError')
try:
    et.set_tier('exa', 'ultra')
    ok(False, '非法 tier 应拒绝')
except ValueError:
    ok(True, '非法 tier ValueError')

print('\n[J] recheck_all')
reset_file()
et.set_tier('exa', 'cold', pin=False)
et.set_tier('bing-rss', 'retired', pin=False)
et.set_tier('wikipedia', 'cold', pin=True)
r = et.recheck_all(probe_fns={'exa': lambda n: True, 'bing-rss': lambda n: False,
                              'wikipedia': lambda n: True}, if_due=0)
ok('exa' in [x[0] for x in r['checked']], 'cold 到期被复核')
ok('wikipedia' not in [x[0] for x in r['checked']], 'pin 跳过')
ok('bing-rss' in r['failed'], '复核失败记录')
r2 = et.recheck_all(probe_fns={'exa': lambda n: True}, if_due=99999)
ok(r2['checked'] == [], 'TTL 未到期 → 不复核')
r3 = et.recheck_all(if_due=0, dry_run=True)
ok(r3['checked'] == [] and any(x[1] == 'dry_run' for x in r3['skipped']), 'dry_run 不落盘')

print('\n[K] 审计')
lines = [l for l in et._AUDIT_PATH.read_text(encoding='utf-8').splitlines() if l.strip()]
acts = {json.loads(l)['action'] for l in lines}
ok(len(lines) > 0 and 'tier_change' in acts and 'set' in acts, f'审计记录 {len(lines)} 条')

print('\n[L] 零回归')
sys.path.insert(0, str(ROOT / 'scripts'))
import infoseek_pipeline as pipe  # noqa: E402
sample = [('Exa', 1), ('Bing-RSS', 2)]
ok(pipe._apply_tiering(sample) == sample, 'pipeline 默认 off 原样')
import engine_lifecycle as el  # noqa: E402
ok(hasattr(el, 'EngineLifecycle') and hasattr(el, 'get_lifecycle'), 'lifecycle 未改（API 存在）')
ok(hasattr(el.EngineLifecycle, 'reconcile_all'), 'lifecycle reconcile_all 保留')

print(f'\n{"="*50}\nPASS = {_P} / FAIL = {_F}')
if _F:
    sys.exit(1)
