#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""核心实体词子串剥离守护（2026-12-13 · 目标机报告建议）

A 粘连剥离 / B 单字前缀不剥离 / C 前缀为意图词不产出
D 开关回滚 / E 实体命中边界改善 / F A/B 噪音率不上升
"""
from __future__ import annotations

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'core'))

import infoseek_pipeline as p  # noqa: E402

PASS, FAIL = [], []


def ok(cond, name, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  ✅ ' if cond else '  ❌ ') + name + (f' — {extra}' if extra else ''))


_real_tokenize = p._tokenize_query

try:
    print('A. 粘连 token 剥离')
    os.environ['INFOSEEK_CORE_SPLIT'] = '1'
    p._tokenize_query = lambda q: ['板栗收购']
    sl = p._intent_slots('板栗收购')
    core = p._core_entity_words('板栗收购', sl)
    ok('板栗' in core, 'A1 板栗收购 → 产出「板栗」', str(core))
    ok('板栗收购' in core, 'A2 原 token 保留（不破坏旧行为）')

    print('B. 单字前缀不剥离')
    p._tokenize_query = lambda q: ['板收购']
    b = p._core_entity_words('板收购', p._intent_slots('板收购'))
    ok('板' not in b, 'B1 单字实体不产出', str(b))

    print('C. 前缀为意图词不产出')
    p._tokenize_query = lambda q: ['收购价格']
    c = p._core_entity_words('收购价格', p._intent_slots('收购价格'))
    ok('收购' not in c, 'C1 收购价格不剥出「收购」', str(c))

    print('D. 开关回滚')
    os.environ['INFOSEEK_CORE_SPLIT'] = '0'
    p._tokenize_query = lambda q: ['板栗收购']
    d = p._core_entity_words('板栗收购', p._intent_slots('板栗收购'))
    ok('板栗' not in d and '板栗收购' in d, 'D1 off 回到 2.7.19 行为', str(d))
    os.environ.pop('INFOSEEK_CORE_SPLIT', None)

    print('E. 命中边界改善（实体与意图词分写标题）')
    # 构造「板栗收购」粘连实体；标题写「板栗 ... 收购」，旧行为整串不命中
    query, slots = '板栗收购', p._intent_slots('板栗收购')
    p._tokenize_query = lambda q: ['板栗收购'] if q == query else _real_tokenize(q)
    title = '信阳板栗今日收购行情'
    os.environ['INFOSEEK_CORE_SPLIT'] = '0'
    old = p._passes_intent(title, query, slots)
    os.environ['INFOSEEK_CORE_SPLIT'] = '1'
    new = p._passes_intent(title, query, slots)
    ok(new is True and old is False, 'E1 分写标题由不命中→命中', f'old={old} new={new}')

    print('F. A/B 噪音率不上升（目标机 16 样本口径）')
    query = '信阳板栗产量'
    slots = p._intent_slots(query)
    p._tokenize_query = _real_tokenize
    true_pages = ['信阳板栗产量统计公报', '板栗产业分析：产量数据', '全国板栗产量排名', '板栗收购价格行情']
    noise_pages = ['信阳市概况', '信阳市政府门户网站', '信阳旅游攻略', '信阳天气预报',
                   '信阳美食推荐', '信阳行政区划', '信阳高铁站时刻表', '信阳租房信息']
    res = {}
    for mode in ('0', '1'):
        os.environ['INFOSEEK_CORE_SPLIT'] = mode
        kept_t = sum(1 for t in true_pages if p._passes_intent(t, query, slots))
        kept_n = sum(1 for t in noise_pages if p._passes_intent(t, query, slots))
        res[mode] = (kept_t, kept_n)
    ok(res['1'][0] >= res['0'][0], 'F1 真相关保留不下降', str(res))
    ok(res['1'][1] <= res['0'][1], 'F2 噪音保留不上升', str(res))
finally:
    p._tokenize_query = _real_tokenize
    os.environ.pop('INFOSEEK_CORE_SPLIT', None)

print(f'\n=== test_core_entity_split: {len(PASS)} PASS / {len(FAIL)} FAIL ===')
sys.exit(1 if FAIL else 0)
