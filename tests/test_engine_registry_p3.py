#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_engine_registry_p3.py — P3 统一注册表 + 补充执行 守护

A register/get/names/unregister
B is_known（静态 KNOWN / 注册 / 候选池）
C mcp 执行器（宽容归一）
D sync_discovered（mcp 有/无 channel；http_api unsupported）
E execute（off 不执行 / on 合并去重 / MAX_ADD 上限）
F 零回归（pipeline 默认不变）
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import engine_registry as reg  # noqa: E402
import engine_discovery as ed  # noqa: E402
import compensation as cp  # noqa: E402

_tmp = Path(tempfile.mkdtemp(prefix='p3_'))
cp._DECISION_PATH = _tmp / 'dec.jsonl'
os.environ.pop('INFOSEEK_COMPENSATE', None)
reg.clear()

_P = _F = 0


def ok(cond, name, detail=''):
    global _P, _F
    if cond:
        _P += 1
        print(f'  ✅ {name}' + (f' — {detail}' if detail else ''))
    else:
        _F += 1
        print(f'  ❌ {name}' + (f' — {detail}' if detail else ''))


print('\n[A] 注册表基础')
reg.register('static-a', lambda q, n: [{'url': 'https://a'}], source='curated')
ok(reg.get('static-a') and reg.get('static-a')['source'] == 'curated', 'register/get')
ok('static-a' in reg.names(), 'names')
ok(reg.unregister('static-a') is True and reg.get('static-a') is None, 'unregister')
ok(reg.unregister('nope') is False, '不存在返回 False')
try:
    reg.register('', lambda q, n: [])
    ok(False, '空 name 应拒绝')
except ValueError:
    ok(True, '空 name 拒绝')

print('\n[B] is_known')
ok(reg.is_known('Exa'), '静态 KNOWN')
reg.register('dyn-x', lambda q, n: [])
ok(reg.is_known('dyn-x'), '注册表')
_saved = ed.list_candidates
ed.list_candidates = lambda: [{'id': 'c1', 'name': 'disc-1', 'status': 'active'}]
try:
    ok(reg.is_known('disc-1'), '候选池 active')
    ok(not reg.is_known('not-exist-xyz'), '未知')
finally:
    ed.list_candidates = _saved


class FakeChannel:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def _tool_call(self, tool, args):
        self.calls.append((tool, args))
        return self.payload


print('\n[C] mcp 执行器')
c = {'id': 'cand-1', 'name': 'disc', 'type': 'mcp_tool',
     'endpoint': {'tool': 'web_search'}, 'params': {'query': 'q', 'max_results': 'limit'}}
ch = FakeChannel({'results': [{'url': 'https://x', 'title': 'X'},
                              {'url': 'https://y', 'title': 'Y'},
                              {'title': 'no-url'}]})
fn = reg._make_mcp_executor(c, ch)
out = fn('hello', 5)
ok(len(out) == 2 and out[0]['url'] == 'https://x', f'归一 2 条 {out}')
ok(ch.calls and ch.calls[0][0] == 'web_search' and ch.calls[0][1] == {'q': 'hello', 'limit': 5}, '参数映射')
ch2 = FakeChannel(json.dumps({'items': [{'url': 'https://z'}]}))
ok(reg._make_mcp_executor(c, ch2)('q', 3)[0]['url'] == 'https://z', '字符串 JSON 归一')

print('\n[D] sync_discovered')
reg.clear()
_saved = ed.list_candidates
ed.list_candidates = lambda: [
    {'id': 'm1', 'name': 'disc-mcp', 'type': 'mcp_tool', 'status': 'active',
     'endpoint': {'tool': 'web_search'}, 'params': {}, 'tier': 'cold'},
    {'id': 'h1', 'name': 'disc-http', 'type': 'http_api', 'status': 'active',
     'endpoint': {'url': 'https://a.com'}},
    {'id': 'r1', 'name': 'rejected', 'type': 'mcp_tool', 'status': 'rejected',
     'endpoint': {'tool': 'x'}},
]
try:
    r = reg.sync_discovered(channel=None)
    ok('m1' in r['skipped'] and 'h1' in r['unsupported'] and 'r1' not in str(r), f'无 channel: {r}')
    r2 = reg.sync_discovered(channel=FakeChannel({'results': [{'url': 'https://m'}]}))
    ok('m1' in r2['registered'] and reg.get('m1') and reg.get('disc-mcp'), '有 channel: 注册 id+name')
finally:
    ed.list_candidates = _saved

print('\n[E] execute')
os.environ['INFOSEEK_COMPENSATE'] = 'off'
res = cp.execute([{'id': 'm1'}], 'q')
ok(res['executed'] is False and res['results'] == [], 'off 不执行')
os.environ['INFOSEEK_COMPENSATE'] = 'on'
lookup = {
    'a': {'fn': lambda q, n: [{'url': 'https://1'}, {'url': 'https://2'}]},
    'b': {'fn': lambda q, n: [{'url': 'https://2'}, {'url': 'https://3'}]},
    'c': {'fn': lambda q, n: (_ for _ in ()).throw(RuntimeError('boom'))},
}
res = cp.execute([{'id': 'a'}, {'id': 'b'}, {'id': 'c'}], 'q', max_results=10,
                 registry_lookup=lambda k: lookup.get(k))
ok(res['executed'] and len(res['results']) == 3, f"合并去重 {[r['url'] for r in res['results']]}")
ok(res['used'] == ['a', 'b'], '失败项跳过')
res2 = cp.execute([{'id': 'a'}], 'q', registry_lookup=lambda k: lookup.get(k))
ok(len(res2['results']) == 2, '单执行器')

print('\n[F] 零回归')
os.environ.pop('INFOSEEK_COMPENSATE', None)
import infoseek_pipeline as pipe  # noqa: E402
ok(pipe._apply_tiering([('Exa', 1)]) == [('Exa', 1)], 'tiering off 原样')
ok(pipe._apply_type_enable([('Exa', 1)], '美股财报') == [('Exa', 1)], 'type off 原样')

print(f'\n{"="*50}\nPASS = {_P} / FAIL = {_F}')
if _F:
    sys.exit(1)
