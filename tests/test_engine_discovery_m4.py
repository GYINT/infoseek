#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_engine_discovery_m4.py — M4 发现/归一/SSRF/候选池 守护

A 契约归一（默认参数/类型/ID）
B tools/list 发现（search 过滤 + schema 推断）
C catalog 发现（注入 search_fn）
D SSRF/协议校验（内网/回环/元数据/非 https/凭据）
E 状态机 pending→validated→active / rejected
F 去重（同端点签名）
G 限额
H export-profile（仅 active mcp_tool）
I 零回归哨兵
J CLI 冒烟（隔离 CANDIDATES_PATH）
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import engine_discovery as ed  # noqa: E402

_tmp = Path(tempfile.mkdtemp(prefix='m4_disc_'))
ed.CAND_PATH = _tmp / 'engine-candidates.json'
ed._AUDIT_PATH = _tmp / 'audit.log'
ed._LOCK_PATH = _tmp / '.lock'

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
    if ed.CAND_PATH.exists():
        ed.CAND_PATH.unlink()
    ed._CACHE.update({'mtime': None, 'data': None})


print('\n[A] 契约归一')
c = ed.normalize_candidate({'name': 'My Search Tool', 'tool': 'web_search'})
ok(c['name'] == 'my-search-tool', f"slug={c['name']}")
ok(c['type'] == 'mcp_tool' and c['endpoint']['transport'] == 'stdio', 'type/transport 推断')
ok(c['params'] == {'query': 'query', 'max_results': 'max_results'}, '参数默认')
ok(c['tier'] == 'cold' and c['status'] == 'pending', 'cold + pending 起步')
ok(c['id'].startswith('my-search-tool-'), f"id={c['id']}")

print('\n[B] tools/list 发现')
tools = [
    {'name': 'web_search', 'description': 'search the web',
     'inputSchema': {'properties': {'query': {}, 'limit': {}}}},
    {'name': 'browser_open', 'description': 'open a url'},
    {'name': 'kb_query', 'description': 'query knowledge base',
     'inputSchema': {'properties': {'q': {}}}},
]
cands = ed.discover_from_tools(tools)
ok(len(cands) == 2, f'过滤非 search（{len(cands)}）')
ok(cands[0]['params']['max_results'] == 'limit', 'schema 推断 max_results=limit')
ok(cands[1]['params']['query'] == 'q', 'schema 推断 query=q')
ok(ed.discover_from_tools([]) == [], '空列表 → []')

print('\n[C] catalog 发现')
fake = lambda keyword='', limit=10: [  # noqa: E731
    {'name': 'Search API', 'url': 'https://api.example.com/search', 'auth': 'No'},
    {'name': 'Keyed Search', 'url': 'https://keyed.example.com/v1', 'auth': 'apiKey'},
    {'name': 'No URL', 'url': '', 'auth': 'No'},
]
cc = ed.discover_from_catalog(search_fn=fake)
ok(len(cc) == 2, f'缺 url 被过滤（{len(cc)}）')
ok(cc[0]['auth'] == 'none' and cc[1]['auth'] == 'key', 'auth 归一')
ok(ed.discover_from_catalog(search_fn=lambda **k: []) == [], '空 catalog → []')

print('\n[D] SSRF / 协议校验')
cases = [
    ('https://127.0.0.1/x', False), ('https://10.1.2.3/x', False),
    ('https://192.168.1.1/x', False), ('https://169.254.169.254/latest', False),
    ('https://localhost/x', False), ('https://[::1]/x', False),
    ('http://example.com/x', False), ('file:///etc/passwd', False),
    ('ftp://example.com/x', False), ('https://user:pass@example.com/x', False),
    ('https://example.com/search?q=1', True),
]
for url, expect in cases:
    got, reason = ed.check_url(url)
    ok(got == expect, f'{url} → {got} ({reason or "ok"})')
ok(ed.validate_candidate({'name': 'Bad Name!', 'type': 'http_api',
                          'endpoint': {'url': 'https://a.com'}})[1] == 'bad_name', '非法 slug 拒绝')
ok(ed.validate_candidate({'name': 'x', 'type': 'mcp_tool',
                          'endpoint': {'transport': 'stdio', 'tool': 't', 'cmd': 'rm -rf /'}})[1]
   == 'stdio_cmd_forbidden', '拒绝 stdio cmd（防代码执行）')
ok(ed.validate_candidate({'name': 'x', 'type': 'mcp_tool',
                          'endpoint': {'transport': 'stdio', 'tool': ''}})[1] == 'missing_tool', '缺 tool 拒绝')

print('\n[E] 状态机')
reset()
r = ed.add_candidate({'name': 'good-search', 'tool': 'web_search'})
ok(r['ok'] and r['status'] == 'validated', '合法候选 → validated')
cid = r['id']
try:
    ed.promote(cid)
    ok(True, 'validated → active')
except ValueError:
    ok(False, 'validated → active 失败')
ok(ed.get_candidate(cid)['status'] == 'active', '状态落盘')
r2 = ed.add_candidate({'name': 'bad-http', 'type': 'http_api',
                       'endpoint': {'transport': 'http', 'url': 'http://example.com'}})
ok(r2['status'] == 'rejected', 'http 公网 → rejected')
try:
    ed.promote(r2['id'])
    ok(False, 'rejected 不应可晋级')
except ValueError:
    ok(True, 'rejected 晋级被拒')
ok(ed.reject(cid, 'manual')['status'] == 'rejected', 'active → rejected')

print('\n[F] 去重')
reset()
a = ed.add_candidate({'name': 'dup-a', 'tool': 'web_search'})
b = ed.add_candidate({'name': 'dup-a', 'tool': 'web_search'})
ok(a['ok'] and b.get('duplicate') and b['id'] == a['id'], '同端点签名去重')
c2 = ed.add_candidate({'name': 'other-name', 'tool': 'web_search'})
ok(c2.get('duplicate'), '不同名同端点 → 仍去重')

print('\n[G] 限额')
reset()
old = ed.MAX_CANDIDATES
ed.MAX_CANDIDATES = 2
e1 = ed.add_candidate({'name': 'l1', 'tool': 't1'})
e2 = ed.add_candidate({'name': 'l2', 'tool': 't2'})
e3 = ed.add_candidate({'name': 'l3', 'tool': 't3'})
ok(e1['ok'] and e2['ok'] and e3.get('full'), '超限即拒（full）')
ed.MAX_CANDIDATES = old

print('\n[H] export-profile')
reset()
r = ed.add_candidate({'name': 'exp-tool', 'tool': 'web_search'})
ed.promote(r['id'])
p = ed.export_profile(r['id'])
prof = p['profile']
ok(prof['transport']['type'] == 'stdio' and prof['call']['mode'] == 'direct_tool', 'profile 结构')
ok(prof['discover']['match']['name_regex'] == '^web_search$', '工具名精确匹配')
ok('cmd' in prof['transport'] and prof['transport']['cmd'] == '', 'cmd 空（由 env 注入，不含任意命令）')
try:
    ed.export_profile('not-exist')
    ok(False, '不存在应报错')
except ValueError:
    ok(True, '不存在 ValueError')

print('\n[I] 零回归')
import engine_router as er  # noqa: E402
import engine_lifecycle as el  # noqa: E402
import engine_tiering as et  # noqa: E402
import infoseek_pipeline as pipe  # noqa: E402
ok(hasattr(er, 'set_whitelist') and hasattr(er, 'route_engines'), 'router API 不变')
ok(hasattr(el.EngineLifecycle, 'reconcile_all'), 'lifecycle API 不变')
ok(hasattr(et, 'observe') and hasattr(et, 'recheck_all'), 'tiering API 不变')
ok(pipe._apply_tiering([('Exa', 1)]) == [('Exa', 1)], 'pipeline 默认 off 不变')

print('\n[J] CLI 冒烟')
env = dict(os.environ, INFOSEEK_CANDIDATES_PATH=str(_tmp / 'cli.json'),
           INFOSEEK_DATA_DIR=str(_tmp))
env.pop('INFOSEEK_ENGINE_TIERING', None)
tpl = _tmp / 'tpl.json'
tpl.write_text(json.dumps({'name': 'cli-tool', 'tool': 'web_search'}), encoding='utf-8')
for args in (['report'], ['add', str(tpl)]):
    r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'engine_discovery.py')] + args,
                       capture_output=True, text=True, env=env, timeout=60)
    ok(r.returncode == 0, f'CLI {args[0]} rc=0', (r.stderr or '')[:60])

print(f'\n{"="*50}\nPASS = {_P} / FAIL = {_F}')
if _F:
    sys.exit(1)
