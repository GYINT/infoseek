#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_baseline_runner.py — S0 基线采集器守护

A 基准集校验（合法/缺字段/重复）
B 错误分类（timeout/dns/ssl/network/quota/forbidden/unknown）
C run_one 成功/异常/超时
D run + resume（断点不重复）
E 隔离事件生成
F summarize（类型/引擎/隔离）
G 真实基准集 300 条校验通过
"""
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import baseline_runner as br  # noqa: E402

_P = _F = 0


def ok(cond, name, detail=''):
    global _P, _F
    if cond:
        _P += 1
        print(f'  ✅ {name}' + (f' — {detail}' if detail else ''))
    else:
        _F += 1
        print(f'  ❌ {name}' + (f' — {detail}' if detail else ''))


def write_bench(p: Path, rows):
    with p.open('w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')


print('\n[A] 基准集校验')
_t = Path(tempfile.mkdtemp(prefix='s0_'))
good = [{'id': f'q{i}', 'query': f'q{i}', 'type': 'tech', 'lang': 'zh'} for i in range(3)]
write_bench(_t / 'good.jsonl', good)
v = br.validate_benchmark(br.load_benchmark(_t / 'good.jsonl'))
ok(v['total'] == 3 and v['invalid_count'] == 0 and v['duplicate_ids'] == 0, '合法集通过')
bad = good + [{'id': 'q0', 'query': 'x', 'type': 'tech', 'lang': 'zh'},
              {'id': 'q9', 'query': '', 'type': 'tech', 'lang': 'zh'}]
v2 = br.validate_benchmark(bad)
ok(v2['duplicate_ids'] == 1 and v2['invalid_count'] == 1, f"重复/缺字段被识别 {v2}")

print('\n[B] 错误分类')
cases = [('request timed out', 'timeout'), ('getaddrinfo failed', 'dns'),
         ('SSL handshake failed', 'ssl'), ('connection refused', 'network'),
         ('429 too many requests', 'quota'), ('403 forbidden', 'forbidden'),
         ('something odd', 'unknown'), ('', 'none')]
for msg, exp in cases:
    ok(br.classify_error(msg) == exp, f'{msg or "(空)"} → {br.classify_error(msg)}')

print('\n[C] run_one')
_orig_snap = br._snapshot
br._snapshot = lambda: {'Exa': {'ok': 1, 'empty': 0, 'fail': 0, 'skip': 0}}
try:
    r = br.run_one('q', 5, 2, lambda q, n: [{'url': 'https://a'}, {'url': 'https://b'}])
    ok(r['ok'] and r['result_count'] == 2, '成功采集')
    r = br.run_one('q', 5, 2, lambda q, n: (_ for _ in ()).throw(RuntimeError('connection refused')))
    ok(not r['ok'] and r['error_kind'] == 'network', '异常分类 network')
    r = br.run_one('q', 5, 0.1, lambda q, n: time.sleep(0.3) or [])
    ok(not r['ok'] and r['error_kind'] == 'timeout', '超时分类 timeout')
finally:
    br._snapshot = _orig_snap

print('\n[D] run + resume')
_t2 = Path(tempfile.mkdtemp(prefix='s0run_'))
bench2 = _t2 / 'b.jsonl'
write_bench(bench2, [{'id': f'q{i}', 'query': f'q{i}', 'type': 'tech', 'lang': 'zh'}
                     for i in range(5)])
calls = []


def fake_search(q, n):
    calls.append(q)
    return [{'url': f'https://x/{q}'}]


r1 = br.run(br.load_benchmark(bench2), _t2, limit=2, search_fn=fake_search)
ok(r1['processed'] == 2 and len(calls) == 2, '首轮处理 2 条')
r2 = br.run(br.load_benchmark(bench2), _t2, resume=True, search_fn=fake_search)
ok(r2['processed'] == 3 and r2['resume_skipped'] == 2 and len(calls) == 5, '续跑只处理剩余 3 条')
lines = (_t2 / 'results.jsonl').read_text(encoding='utf-8').strip().splitlines()
ok(len(lines) == 5, f'结果共 5 行（实测 {len(lines)}）')

print('\n[E] 隔离事件')
_t3 = Path(tempfile.mkdtemp(prefix='s0iso_'))
bench3 = _t3 / 'b.jsonl'
write_bench(bench3, [{'id': 'q0', 'query': 'q0', 'type': 'tech', 'lang': 'zh'}])
_orig_snap = br._snapshot
br._snapshot = lambda: {'Bing-RSS': {'ok': 0, 'empty': 0, 'fail': 1, 'skip': 0,
                                     'err': 'handshake timed out'}}
try:
    br.run(br.load_benchmark(bench3), _t3, search_fn=lambda q, n: [])
finally:
    br._snapshot = _orig_snap
ev = [json.loads(l) for l in
      (_t3 / 'isolation-events.jsonl').read_text(encoding='utf-8').splitlines() if l.strip()]
ok(len(ev) == 1 and ev[0]['engine'] == 'Bing-RSS' and ev[0]['err_kind'] == 'timeout',
   f'隔离事件 {ev}')

print('\n[F] summarize')
s = br.summarize(_t3)
ok(s['total'] == 1 and 'tech' in s['by_type'], '类型汇总')
ok('Bing-RSS' in s['engines'] and s['engines']['Bing-RSS']['fail'] == 1, '引擎汇总')
ok(s['isolation'].get('timeout') == 1, '隔离汇总')
ok((_t3 / 'baseline_report.md').exists() and (_t3 / 'baseline_report.json').exists(), '报告落盘')

print('\n[G] 真实基准集')
real = ROOT / 'references' / 'query-benchmark-v1.jsonl'
ok(real.exists(), '基准集存在')
rows = br.load_benchmark(real)
vv = br.validate_benchmark(rows)
ok(vv['total'] == 900 and vv['invalid_count'] == 0 and vv['duplicate_ids'] == 0,
   f"900 条且合法（{vv['total']}/{vv['invalid_count']}/{vv['duplicate_ids']}）")
ok(all(vv['by_type'].get(t) == 225 for t in ('finance', 'tech', 'sentiment', 'general')),
   f"四类各 225（{vv['by_type']}）")

print(f'\n{"="*50}\nPASS = {_P} / FAIL = {_F}')
if _F:
    sys.exit(1)
