#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""L1 词元语义层守护（2026-12-12 · 版本维持 2.7.x）

A 开关语义 / B 同义归一 / C 繁简归一 / D 否定降权
E general 特征不压领域 / F 跨类冲突声明 / G 回滚一致性
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'core'))

import type_router as tr  # noqa: E402

PASS, FAIL = [], []


def ok(cond, name, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  ✅ ' if cond else '  ❌ ') + name + (f' — {extra}' if extra else ''))


def set_mode(v: str):
    os.environ['INFOSEEK_LEX_SEMANTIC'] = v
    tr._CACHE['data'] = None
    tr._LEX_CACHE.update({'mtime': None, 'data': None})


try:
    print('A. 开关语义')
    set_mode('off')
    off = tr.classify('财务报告')
    set_mode('on')
    on = tr.classify('财务报告')
    ok(off['type'] == 'general', 'A1 off 状态不启用 L1', str(off['scores']))
    ok(on['type'] == 'finance', 'A2 on 状态同义归一生效', str(on['scores']))

    print('B. 同义归一')
    for q, want in (('财务报告', 'finance'), ('舆论', 'sentiment'), ('晶片', 'tech')):
        ok(tr.classify(q)['type'] == want, f'B 同义 {q} → {want}')

    print('C. 繁简归一')
    for q, want in (('半導體', 'tech'), ('財報', 'finance'), ('顯示卡', 'tech')):
        ok(tr.classify(q)['type'] == want, f'C 繁简 {q} → {want}')

    print('D. 否定降权')
    ok(tr.classify('不是财报')['type'] == 'general', 'D1 否定词使领域不命中')
    ok(tr.classify('财报')['type'] == 'finance', 'D2 无否定仍正常')

    print('E. general 特征不压领域')
    for q, want in (('ai 图片', 'tech'), ('a股是什么意思', 'finance'),
                    ('体检需要多少钱', 'general')):
        r = tr.classify(q)
        ok(r['type'] == want, f'E {q} → {want}', str(r['scores']))
    ok(tr.classify('体检需要多少钱')['low_confidence'] is False,
       'E4 general 特征抬高置信度')

    print('F. 跨类冲突声明')
    conf = tr.detect_lex_conflicts()
    ok('半导体' in (conf.get('conflicts') or {}), 'F1 冲突表可读')
    ok(conf['conflicts']['半导体'].get('declared') is True, 'F2 半导体显式声明')

    print('G. 回滚一致性')
    set_mode('off')
    rows = [json.loads(l) for l in
            (ROOT / 'references' / 'type-goldset-v2.jsonl').read_text(encoding='utf-8').splitlines()
            if l.strip()]
    acc = sum(tr.classify(r['query'])['type'] == r['type'] for r in rows)
    ok(acc == len(rows), 'G1 off 时金标 v2 恢复 100%', f'{acc}/{len(rows)}')
finally:
    os.environ.pop('INFOSEEK_LEX_SEMANTIC', None)

print(f'\n=== test_l1_lexicon_semantic: {len(PASS)} PASS / {len(FAIL)} FAIL ===')
sys.exit(1 if FAIL else 0)
