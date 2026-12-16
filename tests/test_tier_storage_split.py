#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_tier_storage_split.py — 存储分离守护（治理文件 / 运行时证据）

A observe 只写 runtime，不创建/不改 gov
B set_tier 只写 gov，并清 runtime 中该引擎证据
C 合并：pinned 时 gov.tier 优先
D unpin 后从零（不跳级）
E revalidate 写 runtime；pinned 跳过
F 默认路径：gov 在包内 → runtime 落 DATA_DIR（不污染包内）
G 兼容：gov 中历史非 pinned 记录可读
H 并发 observe 精确 + gov 不变
I runtime 损坏 → 容错为空
"""
import json
import os
import sys
import tempfile
import concurrent.futures as cf
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import engine_tiering as et  # noqa: E402

_tmp = Path(tempfile.mkdtemp(prefix='split_'))
et.TIERS_PATH = _tmp / 'gov.json'
et._AUDIT_PATH = _tmp / 'a.log'
et._LOCK_PATH = _tmp / '.l'
et.COOLDOWN_SECONDS = 0
os.environ['INFOSEEK_DATA_DIR'] = str(_tmp / 'data')
os.environ.pop('INFOSEEK_TIERS_RUNTIME_PATH', None)

_P = _F = 0


def ok(cond, name, detail=''):
    global _P, _F
    if cond:
        _P += 1
        print(f'  ✅ {name}' + (f' — {detail}' if detail else ''))
    else:
        _F += 1
        print(f'  ❌ {name}' + (f' — {detail}' if detail else ''))


def reset():
    for p in (et.TIERS_PATH, et._runtime_path()):
        if p.exists():
            p.unlink()
    et._CACHE.update({'gov_mtime': None, 'rt_mtime': None, 'data': None})


print('\n[A] observe 只写 runtime')
reset()
et.observe('exa', True)
ok(not et.TIERS_PATH.exists(), 'gov 未创建')
rt = json.loads(et._runtime_path().read_text(encoding='utf-8'))
ok('exa' in rt['engines'], 'runtime 有记录')

print('\n[B] set_tier 只写 gov，清 runtime')
reset()
et.observe('exa', False)
ok('exa' in et._load_rt()['engines'], '前置：runtime 有证据')
et.set_tier('exa', 'cold', pin=True)
gov = json.loads(et.TIERS_PATH.read_text(encoding='utf-8'))
ok(gov['engines']['exa']['tier'] == 'cold' and gov['engines']['exa']['pinned'], 'gov 已写')
ok('exa' not in (et._load_rt().get('engines') or {}), 'runtime 证据已清')

print('\n[C] 合并：pinned 优先')
reset()
et.set_tier('exa', 'hot', pin=True)
rt = {'_meta': {'schema': 1}, 'engines': {'exa': {'tier': 'cold', 'fail_streak': 5}}}
et._atomic_write_to(et._runtime_path(), rt)
ok(et.tier_of('exa') == 'hot', 'gov pinned hot 覆盖 runtime cold')

print('\n[D] unpin 从零')
reset()
et.set_tier('exa', 'hot', pin=True)
et.unpin('exa')
et.observe('exa', False)
et.observe('exa', False)
ok(et.tier_of('exa') == 'warm', 'unpin 后 2 失败 → warm（非直接 cold）')

print('\n[E] revalidate')
reset()
et.set_tier('exa', 'cold', pin=False)
et.revalidate('exa', lambda n: True)
ok('exa' in et._load_rt()['engines'], '非 pin → 写 runtime')
reset()
et.set_tier('exa', 'cold', pin=True)
et.revalidate('exa', lambda n: True)
ok('exa' not in (et._load_rt().get('engines') or {}), 'pin → 不写 runtime')
ok(et.tier_of('exa') == 'cold', 'pin tier 不变')

print('\n[F] 默认路径派生')
saved = et.TIERS_PATH
try:
    et.TIERS_PATH = et._DEFAULT_GOV_PATH
    rp = et._runtime_path()
    ok(rp.parent == Path(os.environ['INFOSEEK_DATA_DIR']), f'默认 → DATA_DIR（{rp}）')
    ok(rp != et._DEFAULT_GOV_PATH and 'references' not in str(rp), '不落包内 references')
finally:
    et.TIERS_PATH = saved

print('\n[G] 兼容历史 gov 记录')
reset()
et._atomic_write_to(et.TIERS_PATH, {'_meta': {'schema': 1}, 'engines': {
    'exa': {'tier': 'cold', 'pinned': False, 'fail_streak': 0, 'ok_streak': 0}}})
ok(et.tier_of('exa') == 'cold', '历史非 pinned 记录可读')

print('\n[H] 并发 + gov 不变')
reset()
gov_before = et.TIERS_PATH.read_bytes() if et.TIERS_PATH.exists() else None
with cf.ThreadPoolExecutor(max_workers=50) as ex:
    list(ex.map(lambda _: et.observe('tavily', False), range(200)))
rt = json.loads(et._runtime_path().read_text(encoding='utf-8'))
ok(rt['engines']['tavily']['fail_streak'] == 200, '计数精确')
ok((et.TIERS_PATH.read_bytes() if et.TIERS_PATH.exists() else None) == gov_before,
   'gov 未被并发写')

print('\n[I] runtime 损坏容错')
reset()
et._runtime_path().parent.mkdir(parents=True, exist_ok=True)
et._runtime_path().write_text('{bad json', encoding='utf-8')
ok(et.tier_of('exa') == 'warm', '损坏 → 容错默认 warm')

print(f'\n{"="*50}\nPASS = {_P} / FAIL = {_F}')
if _F:
    sys.exit(1)
