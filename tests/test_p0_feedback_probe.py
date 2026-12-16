#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_p0_feedback_probe.py — P0 守护（观察探针 + 分级证据回流）

A _report_tier 成功/失败 → observe 调用
B INFOSEEK_ENGINE_FEEDBACK=0 关闭
C observe 异常不影响主链
D build_default_probes 分支（http / mcp 有无通道 / 未知类型）
E _probe_http_candidate / _probe_mcp_candidate
F cron 默认传 probes；--no-probe 传 None；--max-items 透传
G 端到端：pipeline._call_engine → tiering 证据落盘
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import engine_discovery as ed  # noqa: E402
import engine_tiering as et  # noqa: E402
import engine_lifecycle as el  # noqa: E402
import engine_tier_cron as tc  # noqa: E402
import infoseek_pipeline as p  # noqa: E402

_tmp = Path(tempfile.mkdtemp(prefix='p0_'))
os.environ['INFOSEEK_DATA_DIR'] = str(_tmp)
os.environ.pop('INFOSEEK_ENGINE_FEEDBACK', None)
ed.CAND_PATH = _tmp / 'c.json'; ed._AUDIT_PATH = _tmp / 'da.log'; ed._LOCK_PATH = _tmp / '.dl'
et.TIERS_PATH = _tmp / 't.json'; et._AUDIT_PATH = _tmp / 'ta.log'; et._LOCK_PATH = _tmp / '.tl'
et.COOLDOWN_SECONDS = 0
el.reset_instance()

_P = _F = 0


def ok(cond, name, detail=''):
    global _P, _F
    if cond:
        _P += 1
        print(f'  ✅ {name}' + (f' — {detail}' if detail else ''))
    else:
        _F += 1
        print(f'  ❌ {name}' + (f' — {detail}' if detail else ''))


print('\n[A] _report_tier')
calls = []
_orig = et.observe
et.observe = lambda n, o, source='runtime': calls.append((n, o, source))
try:
    p._report_tier('Exa', True)
    p._report_tier('Exa', False)
    ok(calls == [('Exa', True, 'pipeline'), ('Exa', False, 'pipeline')], f'调用序列 {calls}')
finally:
    et.observe = _orig

print('\n[B] 开关')
os.environ['INFOSEEK_ENGINE_FEEDBACK'] = '0'
calls.clear()
et.observe = lambda n, o, source='runtime': calls.append((n, o))
try:
    p._report_tier('Exa', True)
    ok(calls == [], '关闭后零调用')
finally:
    et.observe = _orig
    os.environ.pop('INFOSEEK_ENGINE_FEEDBACK', None)

print('\n[C] 异常容忍')
def boom(*a, **k):
    raise RuntimeError('disk full')
et.observe = boom
try:
    r = p._report_tier('Exa', True)
    ok(r is None, '不抛异常、返回 None')
finally:
    et.observe = _orig

print('\n[D] build_default_probes')
http_c = ed.normalize_candidate({'name': 'h1', 'type': 'http_api',
                                 'endpoint': {'transport': 'http', 'url': 'https://a.com'}})
mcp_c = ed.normalize_candidate({'name': 'm1', 'tool': 'web_search'})
probes = ed.build_default_probes([http_c], timeout=1, mcp_channel=None)
ok(list(probes) == [http_c['id']], 'http 生成探针')
probes2 = ed.build_default_probes([mcp_c], timeout=1, mcp_channel=None)
ok(probes2 == {}, 'mcp 无通道 → 不生成')


class FakeCh:
    def search(self, q, n):
        return [{'url': 'https://x'}, {'url': 'https://y'}]


probes3 = ed.build_default_probes([mcp_c], timeout=1, mcp_channel=FakeCh())
ok(list(probes3) == [mcp_c['id']], 'mcp 有通道 → 生成')

print('\n[E] 探针实现')
import engine_router as er  # noqa: E402
_orig_probe = er.probe_http
er.probe_http = lambda url, t: (True, 0.01, '')
try:
    r = ed._probe_http_candidate(http_c, 1)
    ok(r['ok'] is True, 'http 可达 → ok')
finally:
    er.probe_http = _orig_probe
r = ed._probe_mcp_candidate(FakeCh(), mcp_c)
ok(r['ok'] is True and r['count'] == 2, 'mcp 试调计分')

print('\n[F] cron 参数')
ed.CAND_PATH.unlink(missing_ok=True)
ed._CACHE.update({'mtime': None, 'data': None})
cap = {}


def fake_recheck(**kw):
    cap.update(kw)
    return {'checked': [], 'passed': [], 'failed': [], 'skipped': [], 'rejected': []}


_orig_rc = ed.recheck_candidates
ed.recheck_candidates = fake_recheck
try:
    import contextlib, io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        tc.main(['--if-due', '0', '--max-items', '7', '--probe-timeout', '2'])
    ok(cap.get('max_items') == 7 and cap.get('probe_fns') is not None, '默认生成 probes + 参数透传')
    cap.clear()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        tc.main(['--if-due', '0', '--no-probe'])
    ok(cap.get('probe_fns') is None, '--no-probe → None')
finally:
    ed.recheck_candidates = _orig_rc

print('\n[G] 端到端回流')
et._CACHE.update({'mtime': None, 'data': None})
p._call_engine('Exa', lambda q, n: [{'url': 'https://a'}], 'q', 3)
st = et._load()['engines'].get('exa')
ok(st and st['ok_streak'] == 1 and st['last_ok'] > 0, '成功 → ok_streak=1')
p._call_engine('Tavily', lambda q, n: (_ for _ in ()).throw(RuntimeError('boom')), 'q', 3)
st2 = et._load()['engines'].get('tavily')
ok(st2 and st2['fail_streak'] == 1, '失败 → fail_streak=1')
ok(p._call_engine('Exa', lambda q, n: [], 'q', 3) == [], 'empty 不影响返回')
st3 = et._load()['engines'].get('exa')
ok(st3['ok_streak'] == 2 and st3['fail_streak'] == 0, 'empty 计为可用（不降级）')

print(f'\n{"="*50}\nPASS = {_P} / FAIL = {_F}')
if _F:
    sys.exit(1)
