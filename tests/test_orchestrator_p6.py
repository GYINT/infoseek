#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P6 守护：三层决策链编排（search_orchestrator mod-v1.0.0）"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
TMP = Path(tempfile.mkdtemp(prefix='p6_'))
os.environ.pop('INFOSEEK_TYPE_ENABLE', None)
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'core'))

import search_orchestrator as orch  # noqa: E402
import type_router as tr            # noqa: E402

PASS = FAIL = 0


def ok(c, m, extra=''):
    global PASS, FAIL
    if c:
        PASS += 1
        print(f'  PASS {m}')
    else:
        FAIL += 1
        print(f'  FAIL {m} {extra}')


def step(res, name):
    return next((s for s in res['chain'] if s['step'] == name), None)


print('A. 链路结构')
r = orch.decide('美股财报')
names = [s['step'] for s in r['chain']]
ok(names[:3] == ['classify', 'subset', 'tiering'], 'A1 前段链路 classify→subset→tiering', str(names))
ok('compensation' in names, 'A2 含补偿判定步（无实测时 skipped）')
st = step(r, 'classify')
ok(st['status'] == 'ok' and st['output']['type'] == 'finance', 'A3 类型识别正确')
ok(r['final']['degraded_steps'] == [], 'A4 无降级步')

print('B. 三态语义')
off = orch.decide('美股财报', mode='off')
so = step(off, 'subset')['output']
ok(so['mode'] == 'off' and so['applied'] == so['expected_kept'], 'B1 off：applied == expected（全集）')
ok(so['after'] == 10 and not so['dropped'], 'B2 off：不丢引擎')
sh = orch.decide('美股财报', mode='shadow')
ss = step(sh, 'subset')['output']
ok(ss['mode'] == 'shadow' and len(ss['applied']) == 10 and len(ss['expected_kept']) < 10,
   'B3 shadow：实际全集、expected 为子集')
on = orch.decide('美股财报', mode='on')
onn = step(on, 'subset')['output']
ok(onn['mode'] == 'on' and on['final']['engine_count'] == len(onn['expected_kept']) and onn['dropped'],
   'B4 on：实际即子集且有丢弃')
ok(os.environ.get('INFOSEEK_TYPE_ENABLE') in (None, 'off'), 'B5 mode 覆盖后复位环境变量')

print('C. 冷热与补偿')
t = step(r, 'tiering')
ok(t['status'] == 'ok' and isinstance(t['output']['tiers'], dict), 'C1 冷热分级有输出')
ok(t['output']['ranked'] and len(t['output']['ranked']) == r['final']['engine_count'], 'C2 排序覆盖全部引擎')
c0 = step(r, 'compensation')
ok(c0['status'] == 'skipped' and '无实测' in c0['note'], 'C3 无实测 → skipped 且说明原因')
c1 = step(orch.decide('美股财报', result_count=0, engines_called=2), 'compensation')
ok(c1['status'] == 'ok' and c1['output']['need'] is True and 'no_result' in c1['output']['reasons'],
   'C4 0 结果 → need=True + no_result')
c2 = step(orch.decide('美股财报', result_count=9, engines_called=4), 'compensation')
ok(c2['output']['need'] is False, 'C5 结果充足 → need=False')
ok(step(orch.decide('美股财报'), 'supplement_plan')['status'] == 'skipped', 'C6 未触发补偿 → 不生成补充清单')

print('D. 批量与只读')
qf = TMP / 'q.jsonl'
qf.write_text('\n'.join(json.dumps({'query': q}, ensure_ascii=False) for q in
                        ['美股财报', '大模型 推理', '品牌 危机', '公积金', '房贷利率']) + '\n', encoding='utf-8')
mta = (ROOT / 'references' / 'engine-type-map.json').stat().st_mtime_ns
mtc = (ROOT / 'references' / 'engine-candidates.json').stat().st_mtime_ns if \
    (ROOT / 'references' / 'engine-candidates.json').exists() else 0
out = TMP / 'plan.json'
run = orch.run(qf, out=out)
ok(run['stat']['queries'] == 5 and sum(run['stat']['type_dist'].values()) == 5, 'D1 批量 5 条统计')
ok(out.exists() and json.loads(out.read_text(encoding='utf-8'))['stat']['queries'] == 5, 'D2 结果落盘')
ok((ROOT / 'references' / 'engine-type-map.json').stat().st_mtime_ns == mta, 'D3 不改 type_map')
ok(((ROOT / 'references' / 'engine-candidates.json').stat().st_mtime_ns if
     (ROOT / 'references' / 'engine-candidates.json').exists() else 0) == mtc, 'D4 不改候选池')
rep = orch.report(out)
ok(rep['stat']['queries'] == 5 and 'steps_status' in rep, 'D5 report 可汇总')

print('E. 低置信链')
rl = orch.decide('某某不太常见的查询短语 xyz')
ok(rl['final']['low_confidence'] is True and rl['final']['type'] == 'general', 'E1 低置信 → general')
ok(step(rl, 'subset')['output']['mode'] == 'off', 'E2 低置信仍按当前 mode 处理（不擅自放大）')

print(f'\n{PASS} PASS / {FAIL} FAIL')
sys.exit(1 if FAIL else 0)
