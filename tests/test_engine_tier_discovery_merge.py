#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_engine_tier_discovery_merge.py — M4 发现复核并入 M3 节奏 守护

A quality_score 边界
B 无 probe → skipped（不改证据）
C probe 成功 → 质量分 + ok_streak + verified_at，tier 仍 cold
D probe 失败 → fail_streak + score 0
E 连续失败 + auto_reject_fails → rejected
F TTL 门控
G dry_run 不落盘
H pending/rejected 不在复核范围
I cron 集成（默认含 discovery；--no-discovery 关闭）
J 并发 recheck 无异常 + 文件合法
"""
import concurrent.futures as cf
import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import engine_discovery as ed  # noqa: E402
import engine_tiering as et  # noqa: E402
import engine_tier_cron as tc  # noqa: E402

_tmp = Path(tempfile.mkdtemp(prefix='m3m4_'))
ed.CAND_PATH = _tmp / 'candidates.json'
ed._AUDIT_PATH = _tmp / 'disc_audit.log'
ed._LOCK_PATH = _tmp / '.disc.lock'
et.TIERS_PATH = _tmp / 'tiers.json'
et._AUDIT_PATH = _tmp / 'tier_audit.log'
et._LOCK_PATH = _tmp / '.tier.lock'
et.COOLDOWN_SECONDS = 0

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
    for p in (ed.CAND_PATH, et.TIERS_PATH, et._runtime_path()):
        if p.exists():
            p.unlink()
    ed._CACHE.update({'mtime': None, 'data': None})
    et._CACHE.update({'gov_mtime': None, 'rt_mtime': None, 'data': None})


def mk(name, tool=None):
    r = ed.add_candidate({'name': name, 'tool': tool or f'{name}_search'})
    return r['id']


print('\n[A] quality_score')
ok(ed.quality_score(False) == 0, '失败 = 0')
ok(ed.quality_score(True, 0, 0) == 40, '通过无结果 = 40')
ok(ed.quality_score(True, 5, 5) == 80, f'5 条全 url = {ed.quality_score(True, 5, 5)}')
ok(ed.quality_score(True, 10, 10) == 100, '10 条全 url = 100')
ok(ed.quality_score(True, 20, 20) == 100, '封顶 100')

print('\n[B] 无 probe → skipped')
reset()
cid = mk('no-probe')
r = ed.recheck_candidates(if_due=0)
ok(cid in r['skipped'] and r['checked'] == [], 'skipped 且不改证据')
ok(ed.get_candidate(cid)['score'] == 0, 'score 未变')

print('\n[C] probe 成功')
reset()
cid = mk('good')
res5 = [{'url': f'https://x/{i}'} for i in range(5)]
r = ed.recheck_candidates(if_due=0, probe_fns={cid: lambda c: {'ok': True, 'count': 5, 'results': res5}})
c = ed.get_candidate(cid)
ok(cid in r['passed'], 'passed')
ok(c['score'] == 80, f"score={c['score']}")
ok(c['ok_streak'] == 1 and c['fail_streak'] == 0, 'streak 证据')
ok(c['last_review'] > 0 and c['verified_at'] > 0, 'review/verified 时间')
ok(c['tier'] == 'cold', '仍 cold（升格不自动）')

print('\n[D] probe 失败')
reset()
cid = mk('bad')
ed.recheck_candidates(if_due=0, probe_fns={cid: lambda c: {'ok': False}})
c = ed.get_candidate(cid)
ok(c['fail_streak'] == 1 and c['ok_streak'] == 0, 'fail_streak=1')
ok(c['score'] == 0, 'score=0')

print('\n[E] 自动 reject')
reset()
cid = mk('will-fail')
for _ in range(2):
    ed.recheck_candidates(if_due=0, probe_fns={cid: lambda c: False},
                          auto_reject_fails=2)
c = ed.get_candidate(cid)
ok(c['status'] == 'rejected' and c['reason'] == 'auto_reject_after_failures', '连续 2 次失败 → rejected')

print('\n[F] TTL 门控')
reset()
cid = mk('ttl')
ed.recheck_candidates(if_due=0, probe_fns={cid: lambda c: True})
r = ed.recheck_candidates(if_due=99999, probe_fns={cid: lambda c: True})
ok(r['checked'] == [] and r['skipped'] == [], '未到期不处理')

print('\n[G] dry_run')
reset()
cid = mk('dry')
before = ed.get_candidate(cid)['score']
ed.recheck_candidates(if_due=0, dry_run=True, probe_fns={cid: lambda c: True})
ok(ed.get_candidate(cid)['score'] == before, 'dry_run 不落盘')

print('\n[H] 范围过滤')
reset()
p = ed.normalize_candidate({'name': 'pend', 'tool': 'p'})
pend = ed.add_candidate(p)          # validated
ed.reject(pend['id'])
r = ed.recheck_candidates(if_due=0, probe_fns={pend['id']: lambda c: True})
ok(r['checked'] == [], 'rejected 不在范围')

print('\n[I] cron 集成')
reset()
cid = mk('cron-cand')
_captured = []


def fake_recheck(**kw):
    _captured.append(kw)
    return {'checked': [cid], 'passed': [cid], 'failed': [], 'skipped': [], 'rejected': []}


orig = ed.recheck_candidates
try:
    ed.recheck_candidates = fake_recheck
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        tc.main(['--if-due', '0'])
    out = json.loads(buf.getvalue().strip().splitlines()[-1])
    ok('discovery' in out and out['discovery']['checked'] == [cid], '默认含 discovery 段')
    ok(_captured and _captured[0].get('if_due') == 0, 'TTL 参数透传')
    _captured.clear()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        tc.main(['--if-due', '0', '--no-discovery'])
    out2 = json.loads(buf.getvalue().strip().splitlines()[-1])
    ok('discovery' not in out2 and not _captured, '--no-discovery 关闭')
finally:
    ed.recheck_candidates = orig

print('\n[J] 并发 recheck')
reset()
ids = [mk(f'conc-{i}') for i in range(30)]
probes = {i: (lambda c: {'ok': True, 'count': 2, 'results': [{'url': 'https://a'}, {'url': 'https://b'}]})
          for i in ids}
errs = []


def one(_):
    try:
        ed.recheck_candidates(if_due=0, probe_fns=probes, max_items=30)
    except Exception as e:
        errs.append(repr(e))


with cf.ThreadPoolExecutor(max_workers=10) as ex:
    list(ex.map(one, range(10)))
data = json.loads(ed.CAND_PATH.read_text(encoding='utf-8'))['candidates']
ok(not errs, f'无异常（errs={len(errs)}）')
ok(all(data[i]['score'] == 68 for i in ids), '30 候选均得分 68（40+2×4+20）')
ok(all(data[i]['ok_streak'] >= 1 for i in ids), '证据已累积')

print(f'\n{"="*50}\nPASS = {_P} / FAIL = {_F}')
if _F:
    sys.exit(1)
