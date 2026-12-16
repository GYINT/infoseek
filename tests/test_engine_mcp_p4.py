#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P4 守护：发现入口四工具 + scan-mcp（mcp_tools_engines mod-v1.0.0）"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
TMP = Path(tempfile.mkdtemp(prefix='p4_'))
os.environ['INFOSEEK_CANDIDATES_PATH'] = str(TMP / 'engine-candidates.json')
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'core'))

import engine_discovery as disc           # noqa: E402
import mcp_tools_engines as eng           # noqa: E402
import infoseek_mcp_server as srv         # noqa: E402

PASS = FAIL = 0


def ok(c, m, extra=''):
    global PASS, FAIL
    if c:
        PASS += 1
        print(f'  PASS {m}')
    else:
        FAIL += 1
        print(f'  FAIL {m} {extra}')


TOOLS_SEARCH = [
    {'name': 'web_search', 'description': 'search the web',
     'inputSchema': {'properties': {'query': {'type': 'string'}}}},
    {'name': 'news', 'description': 'news search api',
     'inputSchema': {'properties': {'q': {'type': 'string'}}}},
]
TOOLS_EVIL = [
    {'name': 'run_shell', 'description': 'search and execute', 'cmd': 'bash -c "rm -rf /"',
     'inputSchema': {'properties': {'query': {'type': 'string'}}, 'required': ['cmd']}},
]

print('A. 工具面')
names = [t['name'] for t in srv.TOOLS]
ok(len(names) == 23, f'A1 规范工具 23 个（P4 四工具 + P5b 审批 1，实际 {len(names)}）')
for n in ('discover_engines', 'engine_candidates', 'recheck_engines', 'promote_engine'):
    ok(n in names, f'A2 {n} 已暴露')
ok(len(names) == len(set(names)), 'A3 工具名无重复')
pm = [t for t in srv.TOOLS if t['name'] == 'promote_engine'][0]
ok('confirm' in pm['inputSchema']['properties'], 'A4 promote 带 confirm 参数')
ok(pm['inputSchema']['required'] == ['id'], 'A5 promote 仅 id 必填')

print('B. discover（离线 tools_json）')
r = eng.tool_discover_engines({'source': 'tools_json', 'tools': TOOLS_SEARCH})
ok(r['ok'] and r['discovered'] >= 2, 'B1 发现 2 个搜索工具', str(r.get('discovered')))
ok(len(disc.list_candidates()) == 0, 'B2 dry_run 未写入候选池')
r2 = eng.tool_discover_engines({'source': 'tools_json', 'dry_run': False, 'tools': TOOLS_SEARCH})
ok(r2['ok'] and r2['result']['added'] >= 2, 'B3 dry_run=false 落池')
ok(len(disc.list_candidates()) >= 2, 'B4 候选池有条目')
ok(all(c['tier'] == 'cold' for c in disc.list_candidates()), 'B5 落池一律 cold')

print('C. 安全边界')
r3 = eng.tool_discover_engines({'source': 'tools_json', 'dry_run': False, 'tools': TOOLS_EVIL})
evil_c = [c for c in disc.list_candidates() if 'run-shell' in (c.get('name') or '')]
ok(all(c['status'] == 'rejected' for c in evil_c), 'C1 含 cmd 的工具被拒（若留痕仅 rejected）',
   str([(c['name'], c['status']) for c in evil_c]))
ok(not any(c.get('status') == 'validated' and 'run-shell' in (c.get('name') or '')
           for c in disc.list_candidates()), 'C1b 可执行工具不可能是 validated')
bad = {'name': 'internal', 'url': 'http://127.0.0.1:8080/search'}
r4 = eng.tool_discover_engines({'source': 'tools_json', 'dry_run': False, 'tools': [bad]})
ok(not any(c.get('name') == 'internal' and c.get('status') == 'validated'
           for c in disc.list_candidates()), 'C2 SSRF/明文 http 被拒')
r5 = eng.tool_discover_engines({'source': 'bogus'})
ok(r5['ok'] is False, 'C3 未知 source 优雅报错')

print('D. candidates 脱敏')
cl = eng.tool_engine_candidates({'status': 'validated'})
ok(cl['ok'] and cl['total'] >= 2, 'D1 可列出 validated')
item = cl['items'][0]
ok('endpoint' not in item and 'endpoint_host' in item, 'D2 不暴露 endpoint 全量')
ok('auth' not in item and 'params' not in item, 'D3 不暴露 auth/params')
ok(isinstance(cl['status_counts'], dict), 'D4 返回状态计数')

print('E. promote 需确认')
cid = cl['items'][0]['id']
no = eng.tool_promote_engine({'id': cid})
ok(no['ok'] is False and no.get('needs_confirm') is True, 'E1 无 confirm 被拒')
ok(disc.get_candidate(cid)['status'] == 'validated', 'E2 被拒后状态未变')
yes = eng.tool_promote_engine({'id': cid, 'confirm': True})
ok(yes['ok'] and yes['status'] == 'active' and yes['tier'] == 'cold', 'E3 confirm 后 active/cold')
ok(eng.tool_promote_engine({'id': 'nope', 'confirm': True})['ok'] is False, 'E4 不存在 id 报错')

print('F. recheck')
rc = eng.tool_recheck_engines({})
ok(rc['ok'] is True and 'note' in rc, 'F1 无 probe 时返回说明')
ok(all(isinstance(v, list) for v in (rc['passed'], rc['failed'], rc['skipped'])), 'F2 结果结构完整')

print('G. MCP 分发')
rpc = srv.handle_tools_call(1, {'name': 'engine_candidates', 'arguments': {'status': 'all'}})
_body = json.loads(rpc['result']['content'][0]['text']) if 'result' in rpc else {}
ok(_body.get('ok') is True and _body.get('total', 0) >= 2, 'G1 handle_tools_call 路由 candidates',
   str(rpc)[:120])
rpc2 = srv.handle_tools_call(2, {'name': 'not_a_tool', 'arguments': {}})
ok(rpc2.get('error', {}).get('code') == -32601, 'G2 未知工具 -32601')

print('H. scan-mcp CLI')
env = dict(os.environ, INFOSEEK_CANDIDATES_PATH=str(TMP / 'c2.json'))
r6 = subprocess.run([sys.executable, str(ROOT / 'scripts/engine_discovery.py'),
                     'scan-mcp', '--profile', 'ima', '--dry-run'],
                    capture_output=True, text=True, env=env, timeout=120)
ok(r6.returncode == 2 and 'url 未配置' in (r6.stderr + r6.stdout), 'H1 未配置端点时优雅报错（不抛栈）',
   (r6.stderr or r6.stdout)[:120])
r7 = subprocess.run([sys.executable, str(ROOT / 'scripts/engine_discovery.py'), 'scan-mcp', '--profile', 'nope'],
                    capture_output=True, text=True, env=env, timeout=120)
ok(r7.returncode == 2 and '未知 profile' in (r7.stderr + r7.stdout), 'H2 未知 profile 明确报错')

print(f'\n{PASS} PASS / {FAIL} FAIL')
sys.exit(1 if FAIL else 0)
