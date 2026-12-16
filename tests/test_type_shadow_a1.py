#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_type_shadow_a1.py — A1 shadow 跑量守护

A 基本统计（total/keep/drop）
B 误剔判定（被剔引擎有产出 → misdrop）
C fallback（交集为空）
D verdict 阈值
E 真实基线：misdrop_rate == 0（修正后）
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import type_shadow as ts  # noqa: E402

_P = _F = 0


def ok(cond, name, detail=''):
    global _P, _F
    if cond:
        _P += 1
        print(f'  ✅ {name}' + (f' — {detail}' if detail else ''))
    else:
        _F += 1
        print(f'  ❌ {name}' + (f' — {detail}' if detail else ''))


print('\n[A] 基本统计')
rows = [{
    'id': 'q1', 'query': '美股财报 营收 利润', 'type': 'finance',
    'engine_stats': {'Bing-RSS': {'ok': 1, 'empty': 0, 'fail': 0},
                     'Wikipedia': {'ok': 0, 'empty': 1, 'fail': 0}},
}]
s = ts.analyze(rows)
ok(s['total'] == 1, 'total')
ok(s['engines_dropped'].get('Wikipedia') == 1, 'Wikipedia 被剔')
ok(s['by_type']['finance']['n'] == 1, '按类型统计')

print('\n[B] 误剔判定')
rows2 = [{
    'id': 'q2', 'query': '大模型 推理 算力', 'type': 'tech',
    'engine_stats': {'Bing-RSS': {'ok': 1, 'empty': 0, 'fail': 0},
                     'DuckDuckGo-HTML': {'ok': 1, 'empty': 0, 'fail': 0}},
}]
# tech 子集不含 duckduckgo? 当前含；改用一个确定被剔的：Wikipedia
rows2[0]['engine_stats']['Wikipedia'] = {'ok': 1, 'empty': 0, 'fail': 0}
s2 = ts.analyze(rows2)
ok(s2['engines_dropped'].get('Wikipedia') == 1, 'Wikipedia 被剔')
ok(s2['engines_misdropped'].get('Wikipedia') == 1, '有产出 → 误剔')
ok(s2['misdrop_rate'] == 1.0, f"misdrop_rate={s2['misdrop_rate']}")

print('\n[C] fallback')
rows3 = [{'id': 'q3', 'query': '随便看看', 'type': 'general',
          'engine_stats': {'Wikipedia': {'ok': 0, 'empty': 1, 'fail': 0}}}]
s3 = ts.analyze(rows3)
ok(s3['fallback_rate'] == 1.0, '交集空 → fallback 100%')

print('\n[D] verdict')
s4 = ts.analyze([{'id': 'q', 'query': '美股财报 营收', 'type': 'finance',
                  'engine_stats': {'Bing-RSS': {'ok': 1, 'empty': 0, 'fail': 0}}}])
ok(s4['verdict'] == 'shadow_ok', '无误剔 → shadow_ok')
s5 = ts.analyze([{'id': 'q', 'query': '大模型 算力', 'type': 'tech',
                  'engine_stats': {'Wikipedia': {'ok': 1, 'empty': 0, 'fail': 0},
                                   'Bing-RSS': {'ok': 1, 'empty': 0, 'fail': 0}}}])
ok(s5['verdict'] == 'hold', f"误剔 > 20% → hold（{s5['misdrop_rate']}）")

print('\n[E] 真实基线')
real = Path('/sandbox/workspace/infoseek_s0/baseline_sandbox/results.jsonl')
if real.exists():
    s6 = ts.analyze(ts.load_jsonl(real))
    ok(s6['total'] == 200, f"200 条（{s6['total']}）")
    ok(s6['misdrop_rate'] == 0.0, f"misdrop_rate={s6['misdrop_rate']}")
    ok(s6['verdict'] == 'shadow_ok', 'verdict shadow_ok')
else:
    ok(True, '基线不存在，跳过')

print(f'\n{"="*50}\nPASS = {_P} / FAIL = {_F}')
if _F:
    sys.exit(1)
