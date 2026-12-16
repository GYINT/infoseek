#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P5b 守护：A/B/C 审批分档 + cold 灰度（candidate_approval mod-v1.0.0）"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
TMP = Path(tempfile.mkdtemp(prefix='p5b_'))
os.environ['INFOSEEK_CANDIDATES_PATH'] = str(TMP / 'engine-candidates.json')
os.environ.pop('INFOSEEK_CAND_AUTO_APPROVE', None)
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'core'))

import engine_discovery as disc      # noqa: E402
import candidate_approval as ap      # noqa: E402
import mcp_tools_engines as eng      # noqa: E402

PASS = FAIL = 0


def ok(c, m, extra=''):
    global PASS, FAIL
    if c:
        PASS += 1
        print(f'  PASS {m}')
    else:
        FAIL += 1
        print(f'  FAIL {m} {extra}')


def mk(name, score, typ='mcp_tool', url=''):
    raw = {'name': name, 'score': score, 'tool': f'{name}_search'}
    if typ == 'http_api':
        raw = {'name': name, 'score': score, 'type': 'http_api', 'url': url}
    return disc.add_candidate(raw, source='test')['id']


print('A. 分档判定')
a_low = mk('lowscore', 30)
a_b = mk('midscore', 75)
a_c = mk('highmcp', 85)
a_http_bad = mk('httpbad', 85, 'http_api', 'https://evil.example.com/search')
a_http_ok = mk('httpok', 85, 'http_api', 'https://api.tavily.com/search')
ok(ap.audit_class(disc.get_candidate(a_low) or {})['class'] if False else
   ap.audit_class({'score': 30, 'type': 'mcp_tool'})['class'] == 'A', 'A1 score<70 → A')
ok(ap.audit_class({'score': 75, 'type': 'mcp_tool'})['class'] == 'B', 'A2 score 70-79 → B')
ok(ap.audit_class({'score': 85, 'type': 'mcp_tool'})['class'] == 'C', 'A3 score≥80 且 mcp_tool → C')
ok(ap.audit_class({'score': 85, 'type': 'http_api',
                   'endpoint': {'url': 'https://evil.example.com/x'}})['class'] == 'B',
   'A4 http_api 非白名单域 → 降 B')
ok(ap.audit_class({'score': 85, 'type': 'http_api',
                   'endpoint': {'url': 'https://api.tavily.com/x'}})['class'] == 'C',
   'A5 http_api 白名单域 → C')

print('B. scan 落 review_status')
sc = ap.scan(persist=True)
ok(sc['total'] >= 5, f'B1 扫描全部候选（{sc["total"]}）')
ok(sc['counts']['A'] >= 1 and sc['counts']['B'] >= 2 and sc['counts']['C'] >= 2,
   'B2 三档均有样本', str(sc['counts']))
c_low = disc.get_candidate(a_low)
ok(c_low['review_status'] == 'manual' and c_low['audit_class'] == 'A', 'B3 低分标 manual')
c_b = disc.get_candidate(a_b)
ok(c_b['review_status'] == 'pending' and c_b['status'] == 'validated', 'B4 B 档待审且未晋级')
c_c = disc.get_candidate(a_c)
ok(c_c['review_status'] == 'pending_auto' and c_c['status'] == 'validated', 'B5 C 档等开关')

print('C. auto 开关（默认关）')
r0 = ap.auto_approve()
ok(r0['ok'] is False and r0['skipped'] is True, 'C1 开关 off 时不执行')
ok(disc.get_candidate(a_c)['status'] == 'validated', 'C2 未晋级')

print('D. auto 开关 on')
os.environ['INFOSEEK_CAND_AUTO_APPROVE'] = 'on'
os.environ['INFOSEEK_CAND_AUTO_MAX'] = '1'
r1 = ap.auto_approve()
ok(r1['ok'] is True and len(r1['approved']) == 1, 'D1 单次上限 1 生效', str(r1))
ok(len(r1['deferred']) >= 1, 'D2 超限进入 deferred')
cid1 = r1['approved'][0]
c1 = disc.get_candidate(cid1)
ok(c1['status'] == 'active' and c1['tier'] == 'cold' and abs(c1['gray_weight'] - 0.2) < 1e-9,
   'D3 晋级为 active/cold/weight 0.2')
ok(c1['approved_by'].startswith('auto'), 'D4 审计记录 auto 来源')
os.environ.pop('INFOSEEK_CAND_AUTO_APPROVE', None)
os.environ.pop('INFOSEEK_CAND_AUTO_MAX', None)

print('E. 人工 approve')
no = ap.approve(a_b, confirm=False)
ok(no['ok'] is False and no.get('needs_confirm') is True, 'E1 无 confirm 被拒')
ok(disc.get_candidate(a_b)['status'] == 'validated', 'E2 被拒后状态不变')
yes = ap.approve(a_b, confirm=True)
ok(yes['ok'] and disc.get_candidate(a_b)['status'] == 'active', 'E3 confirm 后 active')
ok(abs(disc.get_candidate(a_b)['gray_weight'] - 0.2) < 1e-9, 'E4 人工晋级同样 cold 灰度')
dup = ap.approve(a_b, confirm=True)
ok(dup['ok'] is False, 'E5 重复晋级被拒')

print('F. 批量审批')
no2 = ap.batch_approve('C', confirm=False)
ok(no2['ok'] is False and no2.get('needs_confirm') is True, 'F1 批量无 confirm 被拒')
bat = ap.batch_approve('C', confirm=True)
ok(bat['ok'] is True and len(bat['approved']) >= 1, 'F2 批量晋级 C 档', str(bat))

print('G. MCP 工具')
mcp_no = eng.tool_approve_engine_candidates({})
ok(mcp_no['ok'] is False and mcp_no.get('needs_confirm') is True, 'G1 工具无 confirm 被拒')
cid_new = mk('mcpmid', 72)
mcp_ok = eng.tool_approve_engine_candidates({'ids': [cid_new], 'confirm': True})
ok(mcp_ok['ok'] is True and mcp_ok['approved'], 'G2 工具按 ids 晋级', str(mcp_ok))
cl = eng.tool_engine_candidates({'status': 'active'})
ok(all('audit_class' in i and 'gray_weight' in i for i in cl['items']), 'G3 候选输出含分档与灰度权重')
ok(ap.report()['auto_on'] is False, 'G4 默认 auto 关（report 自述）')

print(f'\n{PASS} PASS / {FAIL} FAIL')
sys.exit(1 if FAIL else 0)
