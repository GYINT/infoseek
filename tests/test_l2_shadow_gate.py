#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""L2 影子词典 / holdout 门禁守护（2026-12-14）

A 文件与开关 / B 物理隔离 / C 评估增益 / D G4 误判硬门禁
E G2 意图混杂词 / F 审计 / G 词级回滚 / H 不晋级
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
from contextlib import redirect_stdout
from io import StringIO

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'core'))

import lexicon_auto_adapt as la  # noqa: E402
import type_router as tr  # noqa: E402

PASS, FAIL = [], []


def ok(cond, name, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  ✅ ' if cond else '  ❌ ') + name + (f' — {extra}' if extra else ''))


tmp = pathlib.Path(tempfile.mkdtemp(prefix='l2gate_'))
la.SHADOW_PATH = tmp / 'lexicon-shadow.json'
la.PENDING_PATH = tmp / 'lexicon-pending.json'
la.BASELINE_PATH = tmp / 'lexicon-baseline.json'
la.LOG_PATH = tmp / 'lexicon-autoadapt-log.jsonl'

SAMPLES = tmp / 'samples.jsonl'
SAMPLES.write_text('\n'.join(json.dumps(x, ensure_ascii=False) for x in [
    {'query': '财务报告', 'label': 'finance', 'label_source': 'human'},
    {'query': '半导体产业', 'label': 'tech', 'label_source': 'human'},
    {'query': '口碑载道', 'label': 'general', 'label_source': 'human'},
]) + '\n', encoding='utf-8')


def evaluate(shadow_words):
    la._atomic(la.SHADOW_PATH, {'_meta': {'version': '1.0.0'}, 'words': shadow_words})
    buf = StringIO()
    try:
        with redirect_stdout(buf):
            rc = la.cmd_evaluate(type('A', (), {'samples': str(SAMPLES), 'shadow': None})())
        return json.loads(buf.getvalue()), rc
    except SystemExit as e:
        return json.loads(buf.getvalue()), e.code


try:
    print('A. 文件与开关')
    la.cmd_init(); la.cmd_init()
    ok(all(p.exists() for p in (la.SHADOW_PATH, la.PENDING_PATH, la.BASELINE_PATH, la.LOG_PATH)),
       'A1 init 四文件齐备且幂等')
    os.environ.pop('INFOSEEK_LEX_AUTOADAPT', None)
    ok(not la._enabled(), 'A2 autoadapt 默认 off')
    ok(la._shadow_only(), 'A3 shadow_only 默认 on')

    print('B. 物理隔离')
    os.environ['INFOSEEK_LEX_SEMANTIC'] = 'off'
    before = tr.classify('财务报告')['type']
    la._atomic(la.SHADOW_PATH, {'words': {'finance': {'财务报告': 5}}})
    after = tr.classify('财务报告')['type']
    ok(before == after == 'general', 'B1 classify 不读影子词典', f'{before}→{after}')
    os.environ.pop('INFOSEEK_LEX_SEMANTIC', None)

    print('C. 评估增益')
    res, rc = evaluate({'finance': {'财务报告': 2}})
    ok(res['g3_physical_isolation'] is True, 'C1 主词典未被修改')
    ok(res['low_conf_gain'] > 0, 'C2 低置信下降', str(res['low_conf_gain']))
    ok(res['misjudge_delta'] <= 0, 'C3 误判增量≤0（允许减少）', str(res['misjudge_delta']))
    ok(res['verdict'] == 'approve_pending', 'C4 判定进入待审', res['verdict'])

    print('D. G4 误判硬门禁')
    res2, rc2 = evaluate({'finance': {'半导体产业': 2}, 'tech': {'财务报告': 2}})
    ok(res2['misjudge_delta'] > 0, 'D1 检出误判增量', str(res2['misjudge_delta']))
    ok(res2['verdict'] == 'reject' and rc2 == 1, 'D2 整批拒绝', res2['verdict'])

    print('E. G2 意图混杂词')
    res3, _ = evaluate({'sentiment': {'差评': 2}})
    ok('差评' in res3['g2_blocked_words'], 'E1 黑名单命中', str(res3['g2_blocked_words']))
    ok(res3['gates']['G2 意图混杂词'] is False, 'E2 G2 不通过')

    print('F. 审计完整')
    lines = la.LOG_PATH.read_text(encoding='utf-8').splitlines()
    acts = {json.loads(x)['action'] for x in lines if x.strip()}
    ok({'init', 'evaluate'} <= acts, 'F1 init/evaluate 有审计', str(sorted(acts)))

    print('G. 词级回滚')
    la._atomic(la.SHADOW_PATH, {'words': {'finance': {'财务报告': 2}}})
    buf = StringIO()
    with redirect_stdout(buf):
        la.cmd_rollback(type('A', (), {'word': '财务报告', 'scope': 'shadow', 'dry_run': False})())
    rb = json.loads(buf.getvalue())
    ok(rb['removed'] == 1, 'G1 单条撤销', str(rb))
    sh = json.loads(la.SHADOW_PATH.read_text(encoding='utf-8'))
    ok('财务报告' not in (sh.get('words', {}).get('finance') or {}), 'G2 影子词典已移除该词')

    print('H. 不晋级（骨架阶段）')
    la._atomic(la.PENDING_PATH, {'_meta': {}, 'items': []})
    with redirect_stdout(StringIO()):
        la.cmd_evaluate(type('A', (), {'samples': str(SAMPLES), 'shadow': None})())
    pe = json.loads(la.PENDING_PATH.read_text(encoding='utf-8'))
    ok(pe['items'] == [], 'H1 评估不自动写待审队列')

    print('I. L2-b 候选词挖掘')
    m_samples = tmp / 'mine.jsonl'
    m_samples.write_text('\n'.join(json.dumps(x, ensure_ascii=False) for x in [
        {'query': 'regulatory penalty penalty event', 'label': 'sentiment', 'label_source': 'human'},
        {'query': 'regulatory penalty penalty outcome', 'label': 'sentiment', 'label_source': 'human'},
        {'query': 'regulatory penalty penalty statement', 'label': 'sentiment', 'label_source': 'human'},
    ]) + '\n', encoding='utf-8')
    mined = la.mine_candidates(la._load_samples(m_samples), 2, {})
    got = mined.get('candidates', {}).get('sentiment', {})
    ok(mined['wrong_samples'] == 3, 'I1 识别全部错判样本', str(mined['wrong_samples']))
    ok('penalty' in got and 'regulatory' in got, 'I2 类内高频词入选', str(sorted(got)))
    ok('penalty' in got and got['penalty']['docs'] == 3, 'I3 证据计数正确')
    ok('event' in la._STOP_EN and 'event' not in got, 'I4 意图/停用词被过滤')
    ok(all('差评' not in ws for ws in mined['candidates'].values()), 'I5 黑名单词不入候选')
    mined2 = la.mine_candidates(la._load_samples(m_samples), 2,
                                {'sentiment': {'penalty': 2}})
    ok('penalty' not in mined2.get('candidates', {}).get('sentiment', {}),
       'I6 主词典已有词去重')

    print('J. L2-d 灰度晋升（需 confirm）')
    la.MAP_PATH = tmp / 'engine-type-map.json'
    la._atomic(la.MAP_PATH, {'keywords': {'finance': {}, 'sentiment': {}}, 'suppress': {}, 'margin': 1.0})
    la._atomic(la.SHADOW_PATH, {'words': {'finance': {'valuation': 2}}})
    A_no = type('A', (), {'word': 'valuation', 'confirm': False})()
    buf = StringIO()
    with redirect_stdout(buf):
        rc = la.cmd_promote(A_no)
    pj = json.loads(buf.getvalue())
    cfg_after = json.loads(la.MAP_PATH.read_text(encoding='utf-8'))
    ok(rc == 0 and pj.get('need_confirm') is True, 'J1 无 confirm 不生效', str(pj))
    ok('valuation' not in cfg_after['keywords']['finance'], 'J2 未确认时主词典不变')
    A_yes = type('A', (), {'word': 'valuation', 'confirm': True})()
    with redirect_stdout(StringIO()):
        la.cmd_promote(A_yes)
    cfg_after = json.loads(la.MAP_PATH.read_text(encoding='utf-8'))
    ok(abs(cfg_after['keywords']['finance'].get('valuation', 0) - 0.6) < 1e-6,
       'J3 confirm 后按 0.3 灰度写入', str(cfg_after['keywords']['finance']))
    sh_now = json.loads(la.SHADOW_PATH.read_text(encoding='utf-8'))
    ok('valuation' not in sh_now['words']['finance'], 'J4 晋升后从影子词典移除')
    pe_now = json.loads(la.PENDING_PATH.read_text(encoding='utf-8'))
    ok(any(x.get('word') == 'valuation' and x.get('status') == 'promoted'
           for x in pe_now['items']), 'J5 待审队列留晋升记录')

    print('K. L2-e 主词典词级回滚')
    A_rb = type('A', (), {'word': 'valuation', 'scope': 'main', 'dry_run': False})()
    buf = StringIO()
    with redirect_stdout(buf):
        la.cmd_rollback(A_rb)
    rb = json.loads(buf.getvalue())
    cfg_undo = json.loads(la.MAP_PATH.read_text(encoding='utf-8'))
    ok(rb['removed'] == 1 and rb['restored'] == 'removed', 'K1 新增词回滚为移除', str(rb))
    ok('valuation' not in cfg_undo['keywords']['finance'], 'K2 主词典已恢复')

    print('L. mine→evaluate 全链路')
    chain_words = {t: {w: m['weight'] for w, m in ws.items()}
                   for t, ws in mined['candidates'].items()}
    os.environ['INFOSEEK_LEX_AUTOADAPT'] = 'on'
    os.environ['INFOSEEK_LEX_SHADOW_ONLY'] = 'on'
    full, _ = evaluate(chain_words)
    ok(full['g3_physical_isolation'] is True, 'L1 全链路物理隔离保持')
    ok(full['g2_blocked_words'] == [], 'L2 挖掘结果无黑名单词')
    ok(full['misjudge_delta'] <= 0, 'L3 挖掘结果误判增量≤0', str(full['misjudge_delta']))
finally:
    os.environ.pop('INFOSEEK_LEX_AUTOADAPT', None)
    os.environ.pop('INFOSEEK_LEX_SEMANTIC', None)

print(f'\n=== test_l2_shadow_gate: {len(PASS)} PASS / {len(FAIL)} FAIL ===')
sys.exit(1 if FAIL else 0)
