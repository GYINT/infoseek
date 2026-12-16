#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""G1–G5 守护：type_review 低置信闭环（mod-v1.0.0）"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import type_review as tr  # noqa: E402

PASS = FAIL = 0


def ok(cond, msg):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS {msg}")
    else:
        FAIL += 1
        print(f"  FAIL {msg}")


def write(p, rows):
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')


def dec(q, low=True, typ='general', score=0.5, margin=0.5, ts='2026-12-01T10:00:00'):
    return {'ts': ts, 'query': q, 'classified': typ, 'score': score,
            'margin': margin, 'low_confidence': low}


tmp = Path(tempfile.mkdtemp(prefix='typerev_'))
D = tmp / 'type-decisions.jsonl'
L = tmp / 'type-lowconf.jsonl'
tr.CRON_STATE = tmp / 'cron.json'
tr.ARCHIVE_DIR = tmp / 'archive_cron'   # 禁止污染 ~/.infoseek
tr.DECISIONS = tmp / 'default-decisions.jsonl'
tr.LOWCONF = tmp / 'default-lowconf.jsonl'

print('A. G1 export-lowconf')
write(D, [dec('财报 芯片 怎么样'), dec('财报 芯片 怎么样'), dec('  财报  芯片 怎么样 '),
          dec('比亚迪 销量', typ='finance'), dec('大模型 推理 成本', low=False, typ='tech')])
r = tr.export_lowconf(D, L)
rows = tr.load_jsonl(L)
ok(r['total'] == 2, f"A1 仅导出低置信且去重聚合（total={r['total']}）")
by = {x['query'].strip(): x for x in rows}
k = [x for x in rows if '财报' in x['query']][0]
ok(k['count'] == 3, f"A2 归一化去重计数=3（实际 {k['count']}）")
ok(k['status'] == 'pending', "A3 新样本默认 pending")
ok(tr.export_lowconf(D, L, min_count=2)['total'] == 1, "A4 min_count 过滤生效")
ok(len(tr.load_jsonl(L)) == 1 and tr.export_lowconf(D, L, limit=1)['total'] == 1, "A5 limit 生效")

print('B. G1 合并保留审核状态')
tr.export_lowconf(D, L)
tr.mark(L, '比亚迪 销量', 'new_term', term='销量', typ='finance')
tr.export_lowconf(D, L)
b = [x for x in tr.load_jsonl(L) if '比亚迪' in x['query']][0]
ok(b['status'] == 'new_term' and b['term'] == '销量', "B1 重导出保留 status/term")

print('C. G2 mark')
ok(tr.mark(L, '财报 芯片 怎么样', 'reviewed')['status'] == 'reviewed', "C1 mark reviewed 成功")
try:
    tr.mark(L, '财报 芯片 怎么样', 'bogus')
    ok(False, "C2 非法 status 应抛错")
except ValueError:
    ok(True, "C2 非法 status 抛 ValueError")
try:
    tr.mark(L, '不存在的查询', 'reviewed')
    ok(False, "C3 不存在的 query 应抛错")
except ValueError:
    ok(True, "C3 不存在的 query 抛 ValueError")

print('D. G3 mine-terms')
write(L, [
    {'query': '钙钛矿 涂布 出口 数据', 'count': 3, 'raw_type': 'finance', 'status': 'pending'},
    {'query': '钙钛矿 涂布 价格 走势', 'count': 2, 'raw_type': 'finance', 'status': 'pending'},
    {'query': '固态 电解质 产能', 'count': 2, 'raw_type': 'tech', 'status': 'pending'},
    {'query': '固态 电解质 价格', 'count': 1, 'raw_type': 'tech', 'status': 'pending'},
])
terms = tr.mine_terms(L, top=20)
tm = {t['term']: t for t in terms}
ok(all(t['count'] >= 2 for t in terms), "D1 仅输出频次≥2 的候选")
ok('钙钛矿' in tm and tm['钙钛矿']['suggested_type'] == 'finance', "D2 用 raw_type 投票给类型")
ok('涂布' in tm and tm['涂布']['count'] == 2, "D3 同频次词并列输出")
ok(tm['钙钛矿']['kinds'] == 'candidate', "D3b 纯度达标标 candidate")
an = tr.analyze_lowconf(L, top=5)
ok(an['zero_hit'] == 0 and an['need_term'] == 4, "D3c 诊断：有最可能类型=需补词")
known = tr._known_terms()
ok(not (set(tm) & known), "D4 已知词典词不入候选")
before = tr.TYPE_MAP.read_text(encoding='utf-8')
tr.mine_terms(L, top=20)
ok(before == tr.TYPE_MAP.read_text(encoding='utf-8'), "D5 建议不写回词典（只读）")

print('E. G4 rotate')
write(D, [dec('q1', ts='2026-12-01T10:00:00'), dec('q2', ts='2026-12-01T11:00:00'),
          dec('q3', ts='2026-12-02T09:00:00')])
ad = tmp / 'archive'
rr = tr.rotate(D, keep_days=30, archive_dir=ad)
ok(rr['archived_days'] == 2, f"E1 按日切分（天={rr['archived_days']}）")
ok(len(tr.load_jsonl(D)) == 0, "E2 原文件已清空")
a1 = ad / 'type-decisions-2026-12-01.jsonl'
ok(a1.exists() and len(tr.load_jsonl(a1)) == 2, "E3 归档内容完整")
old = ad / 'type-decisions-2020-01-01.jsonl'
old.write_text('{}\n', encoding='utf-8')
os.utime(old, (time.time() - 100 * 86400,) * 2)
rm = tr.rotate(D, keep_days=30, archive_dir=ad)['removed']
ok('type-decisions-2020-01-01.jsonl' in rm, "E4 超期归档被清理")
ok(a1.exists(), "E5 保留期内归档未被误删")
write(tmp / 'd2.jsonl', [dec('q4', ts='2026-12-01T12:00:00')])
tr.rotate(tmp / 'd2.jsonl', keep_days=30, archive_dir=ad)
ok(len(tr.load_jsonl(a1)) == 3, "E6 同日多文件轮转为追加（不覆盖）")

print('F. G5 cron')
write(D, [dec('低置信 样本 A'), dec('低置信 样本 A')])
tr.CRON_STATE = tmp / 'cron.json'
c1 = tr.cron(if_due=3600, decisions=D, out=L, keep_days=30)
ok(c1.get('skipped') is False and c1['export']['total'] == 1, "F1 首次执行导出 1 条")
c2 = tr.cron(if_due=3600, decisions=D, out=L, keep_days=30)
ok(c2.get('skipped') is True and 'due_in' in c2, "F2 未到期跳过并给出 due_in")
ok(tr.cron(if_due=0, decisions=D, out=L, keep_days=30).get('skipped') is False, "F3 if_due=0 强制执行")

print('G. 边界')
empty = tmp / 'empty.jsonl'
empty.write_text('', encoding='utf-8')
ok(tr.export_lowconf(empty, tmp / 'o1.jsonl')['total'] == 0, "G1 空输入 total=0 不崩")
bad = tmp / 'bad.jsonl'
bad.write_text('{not json}\n' + json.dumps(dec('好 行'), ensure_ascii=False) + '\n\n', encoding='utf-8')
ok(tr.export_lowconf(bad, tmp / 'o2.jsonl')['total'] == 1, "G2 坏行/空行被容忍")

print(f"\n{PASS} PASS / {FAIL} FAIL")
sys.exit(1 if FAIL else 0)
