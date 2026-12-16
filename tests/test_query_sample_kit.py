#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""样表工具守护：query_sample_kit（mod-v1.0.0）+ preflight label 兼容（1.1.0）"""
import json
import csv
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
TMP = Path(tempfile.mkdtemp(prefix='qsk_'))
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'core'))

import query_sample_kit as qsk  # noqa: E402

PASS = FAIL = 0


def ok(c, m, extra=''):
    global PASS, FAIL
    if c:
        PASS += 1
        print(f'  PASS {m}')
    else:
        FAIL += 1
        print(f'  FAIL {m} {extra}')


print('A. prep（生成样表）')
od = TMP / 'prep'
res = subprocess.run([sys.executable, str(ROOT / 'scripts/query_sample_kit.py'), 'prep',
                      '--from', 'benchmark', '--n', '120', '--out-dir', str(od)],
                     capture_output=True, text=True, timeout=300)
body = json.loads(res.stdout)
ok(res.returncode == 0, 'A1 prep 退出码 0', res.stderr[-160:])
ok(body['sample']['rows'] == 120, 'A2 抽样 120 条')
ok(len(body['sample']['label_hint_dist']) == 4 and
   all(v == 30 for v in body['sample']['label_hint_dist'].values()), 'A3 四类各 30 等比分層',
   str(body['sample']['label_hint_dist']))
ok((od / 'query-sample.jsonl').exists() and (od / 'query-sample.csv').exists(), 'A4 双格式产物')
ok(body['validate']['verdict'] == 'needs_labeling', 'A5 未标注 → needs_labeling')
ok(body['validate']['confirmed_ratio'] == 0.0, 'A6 confirmed 比例 0')

print('B. CSV 往返（带括号表头）')
rows = list(csv.reader((od / 'query-sample.csv').open(encoding='utf-8-sig')))
hdr, body_rows = rows[0], rows[1:]
li = next(i for i, h in enumerate(hdr) if h.startswith('label('))
hi = next(i for i, h in enumerate(hdr) if h.startswith('label_hint'))
si = next(i for i, h in enumerate(hdr) if h.startswith('label_status'))
ok(hdr[li].startswith('label('), 'B1 表头含 label 说明列', hdr[li])
for i in range(5):
    body_rows[i][li] = body_rows[i][hi]
    body_rows[i][si] = 'confirmed'
filled = TMP / 'filled.csv'
with filled.open('w', encoding='utf-8-sig', newline='') as f:
    w = csv.writer(f); w.writerow(hdr); w.writerows(body_rows)
fc = qsk.cmd_from_csv(filled, TMP / 'filled.jsonl')
ok(fc['rows'] == 120 and fc['confirmed'] == 5, 'B2 往返保留 120 行 / 5 条 confirmed', str(fc))
v = qsk.validate(TMP / 'filled.jsonl')
ok(v['ok'] and v['verdict'] == 'needs_labeling' and v['confirmed'] == 5, 'B3 部分标注仍 needs_labeling')

print('C. validate 规则')
bad = TMP / 'bad.jsonl'
bad.write_text('\n'.join(json.dumps(x, ensure_ascii=False) for x in [
    {'id': 'x1', 'query': 'q1', 'label': 'wrong', 'label_status': 'pending', 'label_source': 'human'},
    {'id': 'x2', 'query': 'q2', 'label': '', 'label_status': 'confirmed', 'label_source': 'human'},
    {'id': 'x3', 'query': 'q1', 'label': 'finance', 'label_status': 'confirmed', 'label_source': 'human'},
]) + '\n', encoding='utf-8')
vb = qsk.validate(bad)
ok(vb['ok'] is False and vb['verdict'] == 'invalid', 'C1 非法 label / 空 label 判 invalid')
ok(len(vb['errors']) >= 2, 'C2 错误逐条列出', str(vb['errors']))
ok(any('重复' in w for w in vb['warnings']), 'C3 重复 query 记 warning')
empty = TMP / 'empty.jsonl'; empty.write_text('', encoding='utf-8')
ok(qsk.validate(empty)['rows'] == 0 and qsk.stat(empty)['rows'] == 0, 'C4 空文件不崩')

print('D. decisions 采集')
dec = TMP / 'decisions.jsonl'
dec.write_text('\n'.join(json.dumps({'ts': '2026-12-08T10:00:00', 'query': q,
                                     'classified': 'general', 'low_confidence': True,
                                     'raw_type': rt}, ensure_ascii=False)
                         for q, rt in [('半导体 估值', 'finance'), ('光伏 出口', 'finance'),
                                       ('大模型 推理', 'tech'), ('品牌 危机', 'sentiment')]) + '\n',
                encoding='utf-8')
sd = qsk.cmd_sample('decisions', str(dec), 10, TMP / 'from_dec.jsonl')
ok(sd['rows'] == 4 and sd['hint_source'] == 'classifier', 'D1 从真实决策记录采集（预标来源）')
first = json.loads((TMP / 'from_dec.jsonl').read_text(encoding='utf-8').splitlines()[0])
ok(first['label'] == '' and first['label_hint'] == 'finance'
   and first['label_status'] == 'pending' and first['label_source'] == '',
   'D2 参考标签与人工标签分离')

print('E. rehearse（label 兼容修复）')
rh = qsk.rehearse(od / 'query-sample.jsonl', TMP / 'rehearse')
ok(rh['rows'] == 120 and rh['shadow']['decisions'] == 120, 'E1 shadow 覆盖 120 条')
ok(rh['shadow']['miss_rate'] is not None, 'E2 误剔率可算（不再是 null）')
ok(rh['preflight']['verdict'] in ('ready', 'conditional', 'not_ready'), 'E3 门禁有明确结论',
   rh['preflight']['verdict'])
ok(rh['preflight']['sample']['gap_rate'] is not None, 'E4 真缺口率可算')
ok((TMP / 'rehearse' / 'rehearsal.json').exists(), 'E5 结果落盘')
ok(rh['labeled_accuracy'] is None and rh['labeled_rows'] == 0, 'E6 无 confirmed 时不给准确率（不伪造金标）')


print('F. review 审核表（逐条用途）')
rv_csv = TMP / 'review.csv'
rv_md = TMP / 'review.md'
rv = qsk.review(od / 'query-sample.jsonl', rv_csv, TMP / 'splits', top_n=2, out_md=rv_md)
ok(rv['rows'] == 120, f'F1 逐条覆盖 120 行（{rv["rows"]}）')
ok(set(rv['purpose_counts']) <= {'POS', 'INTENT_MIX', 'GAP', 'BASE_G', 'MISMATCH'} and rv['purpose_counts'],
   'F2 用途码合法且非空', str(rv['purpose_counts']))
hdr2 = open(rv_csv, encoding='utf-8-sig').readline().strip().split(',')
ok(len(hdr2) == 16 and hdr2[0] == 'seq' and hdr2[9] == 'purpose_code', 'F3 CSV 16 列结构正确', str(hdr2[:3]))
ok(sum(x['rows'] for x in rv['splits']) == 120, 'F4 分片合计等于总行数')
ok(len(open(rv_md, encoding='utf-8').read().splitlines()) == 120 + 8, 'F5 Markdown 表行数对得上')
ok(all(r['purpose'] and r['action'] for r in rv['sample']), 'F6 每条都有用途与建议动作')


print('G. 采集规则（种子只做召回 / 预标 / 终审）')
g_seed = TMP / 'g_seed.jsonl'
g_cls = TMP / 'g_cls.jsonl'
qsk.cmd_sample('benchmark', '', 30, g_seed, 'seed')
qsk.cmd_sample('benchmark', '', 30, g_cls, 'classifier')
r_seed = [json.loads(x) for x in g_seed.read_text(encoding='utf-8').splitlines()]
r_cls = [json.loads(x) for x in g_cls.read_text(encoding='utf-8').splitlines()]
ok(all(x['hint_source'] == 'seed' for x in r_seed), 'G1 种子召回标 hint_source=seed')
ok(all(x['hint_source'] == 'classifier' for x in r_cls), 'G2 分类器预标标 hint_source=classifier')
ok(all(x['label_source'] == '' and x['label_status'] == 'pending' for x in r_cls),
   'G3 预标不写入 label / 不标 confirmed')
bad2 = [dict(x) for x in r_cls[:2]]
bad2[0].update({'label': 'finance', 'label_status': 'confirmed'})
gb = TMP / 'g_bad.jsonl'
gb.write_text('\n'.join(json.dumps(x, ensure_ascii=False) for x in bad2) + '\n', encoding='utf-8')
vb2 = qsk.validate(gb)
ok(vb2['ok'] is False and any('人工终审' in e for e in vb2['errors']),
   'G4 预标样本标 confirmed → invalid', str(vb2['errors'][:1]))
bad2[0]['label_source'] = 'human'
gb.write_text('\n'.join(json.dumps(x, ensure_ascii=False) for x in bad2) + '\n', encoding='utf-8')
vb3 = qsk.validate(gb)
ok(vb3['ok'] is True and vb3['confirmed'] == 1, 'G5 人工终审后可 confirmed')
g_none = TMP / 'g_none.jsonl'
qsk.cmd_sample('benchmark', '', 10, g_none, 'none')
r_none = [json.loads(x) for x in g_none.read_text(encoding='utf-8').splitlines()]
ok(all(x['label_hint'] == '' for x in r_none), 'G6 hint-from=none 不产出参考标签')

print(f'\n{PASS} PASS / {FAIL} FAIL')
sys.exit(1 if FAIL else 0)
