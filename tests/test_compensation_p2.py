#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_compensation_p2.py — P2 补偿判定守护

A assess 信号（no_engine/no_result/low_result/low_engines/isolation）
B 隔离滞回（连续失败 → 冷却 → 恢复）
C off 模式（零副作用）
D dryrun（计划 + 审计，不执行）
E plan 排序（候选池注入）
F probe 回放（基线 results.jsonl）
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import compensation as cp  # noqa: E402
import compensation_probe as cpb  # noqa: E402

_tmp = Path(tempfile.mkdtemp(prefix='p2_'))
cp._DECISION_PATH = _tmp / 'dec.jsonl'
os.environ.pop('INFOSEEK_COMPENSATE', None)
cp.reset_state()

_P = _F = 0


def ok(cond, name, detail=''):
    global _P, _F
    if cond:
        _P += 1
        print(f'  ✅ {name}' + (f' — {detail}' if detail else ''))
    else:
        _F += 1
        print(f'  ❌ {name}' + (f' — {detail}' if detail else ''))


def lines():
    if not cp._DECISION_PATH.exists():
        return []
    return [json.loads(l) for l in cp._DECISION_PATH.read_text(encoding='utf-8').splitlines() if l.strip()]


print('\n[A] assess 信号')
r = cp.assess('q', 5, 3, {})
ok(not r['need'], '正常不触发')
r = cp.assess('q', 0, 0, {})
ok(r['need'] and 'no_engine' in r['reasons'] and 'no_result' in r['reasons'],
   f"空引擎 + 空结果 {r['reasons']}")
r = cp.assess('q', 1, 3, {})
ok('low_result' in r['reasons'], '结果不足')
r = cp.assess('q', 5, 1, {})
ok('low_engines' in r['reasons'], '引擎数不足')

print('\n[B] 隔离滞回')
cp.reset_state()
stats = {'Bing-RSS': {'fail': 1, 'err': 'timeout'}}
r1 = cp.assess('q', 5, 3, stats, now=1000)
ok('isolation' not in r1['reasons'], '1 次失败不隔离')
r2 = cp.assess('q', 5, 3, stats, now=1001)
ok('isolation' in r2['reasons'] and 'Bing-RSS' in r2['isolated'], '2 次失败 → 隔离')
r3 = cp.assess('q', 5, 3, {}, now=1001 + cp.ISO_COOLDOWN + 1)
ok('isolation' not in r3['reasons'], '冷却到期恢复')

print('\n[C] off 模式')
before = len(lines())
res = cp.observe('q', 0, 0, {})
ok(res['mode'] == 'off' and res['need'] is False, 'off 直接返回')
ok(len(lines()) == before, '不写审计')

print('\n[D] dryrun')
os.environ['INFOSEEK_COMPENSATE'] = 'dryrun'
res = cp.observe('q', 0, 0, {}, candidates=[{'id': 'c1', 'name': 'x', 'score': 80, 'tier': 'cold'}])
ok(res['need'] and res['plan'][0]['id'] == 'c1', f"生成计划 {res['plan']}")
ok(len(lines()) == before + 1 and lines()[-1]['executed'] is False, '审计且未执行')

print('\n[E] plan 排序')
import engine_discovery as ed  # noqa: E402
_t = Path(tempfile.mkdtemp(prefix='p2c_'))
ed.CAND_PATH = _t / 'c.json'; ed._LOCK_PATH = _t / '.l'; ed._AUDIT_PATH = _t / 'a.log'
r1_ = ed.add_candidate({'name': 'low', 'tool': 'web_search'})
r2_ = ed.add_candidate({'name': 'high', 'tool': 'web_search'})
ed.promote(r2_['id'])
d = ed._load(); d['candidates'][r2_['id']]['score'] = 90; ed._atomic_write(d)
p = cp.plan(limit=5)
ok(p and p[0]['score'] >= (p[-1]['score'] if len(p) > 1 else 0), f'按 score 降序 {p[:2]}')

print('\n[F] probe 回放')
rows = [
    {'id': 'q1', 'query': 'a', 'result_count': 5, 'engines_called': 3, 'engine_stats': {}},
    {'id': 'q2', 'query': 'b', 'result_count': 0, 'engines_called': 0, 'engine_stats': {}},
    {'id': 'q3', 'query': 'c', 'result_count': 1, 'engines_called': 2, 'engine_stats': {}},
]
_rp = _t / 'results.jsonl'
with _rp.open('w', encoding='utf-8') as f:
    for r in rows:
        f.write(json.dumps(r) + '\n')
cp.reset_state()
rc = cpb.main(['--results', str(_rp), '--out', str(_t / 'probe')])
ok(rc == 0 and (_t / 'probe' / 'compensation_probe.json').exists(), '回放产出')
s = json.loads((_t / 'probe' / 'compensation_probe.json').read_text(encoding='utf-8'))['summary']
ok(s['total'] == 3 and s['need'] == 2 and s['need_rate'] == 0.667, f"need {s['need']}/{s['total']}")

print(f'\n{"="*50}\nPASS = {_P} / FAIL = {_F}')
os.environ.pop('INFOSEEK_COMPENSATE', None)
if _F:
    sys.exit(1)
