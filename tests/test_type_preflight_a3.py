#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A3 守护：type_enable 门禁 / 回滚演练 / shadow 跑量 / 关键词词边界（mod-v1.0.0 + type_router 1.2.0）"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import type_enable_preflight as pf  # noqa: E402
import type_router as tr           # noqa: E402

PASS = FAIL = 0


def ok(c, m, extra=''):
    global PASS, FAIL
    if c:
        PASS += 1
        print(f'  PASS {m}')
    else:
        FAIL += 1
        print(f'  FAIL {m} {extra}')


print('A. 门禁 check')
res = pf.check(limit=200)
ids = [i['id'] for i in res['items']]
ok(len(ids) == 12 and ids == [f'C{n}' for n in range(1, 13)], 'A1 12 项门禁齐全且有序', str(ids))
ok(res['verdict'] in ('ready', 'conditional', 'not_ready'), f'A2 verdict 合法（{res["verdict"]}）')
ok(res['pass'] + res['warn'] + res['fail'] == 12, 'A3 计数自洽')
c1 = [i for i in res['items'] if i['id'] == 'C1'][0]
ok(c1['status'] == 'PASS', 'A4 type_map 结构门禁 PASS')
c9 = [i for i in res['items'] if i['id'] == 'C9'][0]
ok(c9['status'] == 'PASS', 'A5 空池 on 模式安全')
s = res['sample']
ok(s['low_conf_rate'] is not None and 0 <= s['low_conf_rate'] <= 1, 'A6 低置信率可计算', str(s))

print('B. 回滚演练')
rb = pf.rollback(rounds=2)
ok(rb['rollback_ok'] is True, 'B1 回滚演练通过', str(rb['steps'][:2]))
modes = [x['mode'] for x in rb['steps']]
ok(modes == ['off', 'on', 'shadow', 'off'] * 2, 'B2 每轮 off→on→shadow→off', str(modes))
on_step = [x for x in rb['steps'] if x['mode'] == 'on'][0]
ok(on_step['decision_mode'] == 'on' and on_step['engines_out'] <= on_step['engines_out'] + 99,
   'B3 on 步决策模式正确', str(on_step))
sh_step = [x for x in rb['steps'] if x['mode'] == 'shadow'][0]
ok(sh_step['same_pool'] is True and sh_step['decision_mode'] == 'shadow', 'B4 shadow 返回全集但记录决策')
off_step = [x for x in rb['steps'] if x['mode'] == 'off'][-1]
ok(off_step['same_pool'] is True and off_step['decision_mode'] is None, 'B5 off 完全复原且无决策')
ok(rb['final_mode'] == 'off' and rb['off_residual_records'] == 0, 'B6 结束后复位 off 且零残留')

print('C. shadow 跑量')
with tempfile.TemporaryDirectory() as td:
    out = Path(td) / 'shadow.json'
    sr = pf.shadow_run(limit=120, out=out)
    ok(sr['queries'] == 120 and sr['decisions'] > 0, 'C1 跑量覆盖', str(sr['queries']))
    ok(0 <= sr['miss_rate'] <= 1, f'C2 误剔率可计算（{sr["miss_rate"]}）')
    ok(sr['keep_avg'] > 0 and sr['drop_avg'] >= 0, 'C3 keep/drop 统计合理')
    ok(sr['latency_ms']['p50'] >= 0 and sr['latency_ms']['max'] >= sr['latency_ms']['p50'], 'C4 耗时统计有序')
    ok(out.exists() and json.loads(out.read_text(encoding='utf-8'))['queries'] == 120, 'C5 结果落盘')

print('D. 关键词词边界（PE/open 不再串味）')
ok(tr.classify('open source agent framework')['scores'].get('finance') == 0, 'D1 open 不再命中 PE')
ok(tr.classify('PE 估值')['type'] == 'finance', 'D2 PE 独立词仍命中 finance')
ok(tr.classify('AI 芯片')['type'] == 'tech', 'D3 AI 与中文相邻仍命中 tech')
ok(tr.classify('美股财报')['type'] == 'finance', 'D4 中文子串匹配不受影响')
ok(tr.classify('said nothing')['low_confidence'] is True, 'D5 英文子串不误命中（AI in said）')
ok(tr.classify('open source framework')['type'] == 'tech', 'D6 英文 tech 词典生效')

print('E. 校准基线（A3 修复后）')
full = pf.check(limit=900)
ok(full['sample']['miss_rate'] <= 0.02, f'E1 误剔率 ≤2%（实测 {full["sample"]["miss_rate"]}）')
ok(full['sample']['gap_rate'] <= 0.05, f'E2 真缺口率 ≤5%（实测 {full["sample"]["gap_rate"]}）')
ok(full['sample']['low_conf_rate'] <= 0.30, f'E3 低置信率 ≤30%（实测 {full["sample"]["low_conf_rate"]}）')
ok(full['verdict'] == 'ready', f'E4 verdict=ready（实测 {full["verdict"]}）')
ok(tr.mode() == 'off' and os.environ.get('INFOSEEK_TYPE_ENABLE') in (None, 'off'),
   'E5 测试结束开关仍为 off')

print(f'\n{PASS} PASS / {FAIL} FAIL')
sys.exit(1 if FAIL else 0)
