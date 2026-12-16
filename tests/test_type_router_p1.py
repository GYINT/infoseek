#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_type_router_p1.py — P1 类型启用守护

A classify（4 类 + 低置信回退）
B enabled_for_type（子集/未知→general/空）
C apply off（原样零副作用）
D apply shadow（原样 + 记录本应子集）
E apply on（白名单∩type_map；空交集回退）
F 白名单约束（type_map 不能扩大准入）
G report
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import type_router as tr  # noqa: E402

_tmp = Path(tempfile.mkdtemp(prefix='p1_'))
tr._DECISION_PATH = _tmp / 'dec.jsonl'
os.environ.pop('INFOSEEK_TYPE_ENABLE', None)

_P = _F = 0


def ok(cond, name, detail=''):
    global _P, _F
    if cond:
        _P += 1
        print(f'  ✅ {name}' + (f' — {detail}' if detail else ''))
    else:
        _F += 1
        print(f'  ❌ {name}' + (f' — {detail}' if detail else ''))


def lines():
    if not tr._DECISION_PATH.exists():
        return []
    return [json.loads(l) for l in tr._DECISION_PATH.read_text(encoding='utf-8').splitlines() if l.strip()]


ENG = [('Exa', 1), ('Zhipu', 2), ('Bing-RSS', 3), ('DuckDuckGo-HTML', 4),
       ('Jina-AI', 5), ('Wikipedia', 6), ('CN-AI-Web', 7)]

print('\n[A] classify')
ok(tr.classify('美股财报 营收 利润 估值')['type'] == 'finance', 'finance')
ok(tr.classify('大模型 推理 GPU 算力')['type'] == 'tech', 'tech')
ok(tr.classify('品牌舆情 争议 处罚 投诉')['type'] == 'sentiment', 'sentiment')
ok(tr.classify('个税专项扣除 办理流程')['type'] == 'finance', 'finance（民生金融，对齐 473 人工终审）')
r = tr.classify('随便看看')
ok(r['type'] == 'general' and r['low_confidence'] is True, '无命中 → general + 低置信')
r2 = tr.classify('财报 芯片')
ok(r2['type'] == 'general' and r2['low_confidence'] is True, f'接近分数 → 低置信（{r2}）')

print('\n[B] enabled_for_type')
ok('exa' in tr.enabled_for_type('finance') and 'wikipedia' not in tr.enabled_for_type('finance'),
   'finance 子集')
ok(tr.enabled_for_type('unknown-type') == tr.enabled_for_type('general'), '未知类型回退 general')

print('\n[C] off')
before = len(lines())
out, dec = tr.apply(ENG, '美股财报 营收')
ok(out == ENG and dec is None, '原样返回')
ok(len(lines()) == before, '零审计写入')

print('\n[D] shadow')
os.environ['INFOSEEK_TYPE_ENABLE'] = 'shadow'
out, dec = tr.apply(ENG, '美股财报 营收 利润')
ok(out == ENG, 'shadow 不改变引擎池')
ok(dec and dec['type'] == 'finance' and dec['after'] < dec['before'], f"记录本应子集 {dec['before']}→{dec['after']}")
ok(len(lines()) == before + 1 and lines()[-1]['mode'] == 'shadow', '审计写入')

print('\n[E] on')
os.environ['INFOSEEK_TYPE_ENABLE'] = 'on'
out, dec = tr.apply(ENG, '美股财报 营收 利润')
names = [n for n, _ in out]
ok(all(tr._canon(n) in tr.enabled_for_type('finance') for n in names), f'on 过滤 {names}')
ok('Wikipedia' not in names, 'Wikipedia 被剔除')
empty_map = {'margin': 1.0, 'keywords': {'finance': {'财报': 2}},
             'types': {'finance': {'engines': ['nonexistent-engine']}, 'general': {'engines': []}}}
saved = tr.TYPE_MAP_PATH
tr.TYPE_MAP_PATH = _tmp / 'empty.json'
tr.TYPE_MAP_PATH.write_text(json.dumps(empty_map), encoding='utf-8')
tr._CACHE.update({'mtime': None, 'data': None})
out2, dec2 = tr.apply(ENG, '财报')
ok(out2 == ENG and dec2 and dec2.get('fallback'), '空交集 → 回退全集')
tr.TYPE_MAP_PATH = saved
tr._CACHE.update({'mtime': None, 'data': None})
out_g, _ = tr.apply(ENG, '随便看看')
ok('Wikipedia' not in [n for n, _ in out_g], 'general exclude 生效（全集减例外）')

print('\n[F] 白名单约束')
# 只传入白名单内的 3 个 → 结果只能是这 3 个的子集，不会出现 type_map 里的其他引擎
sub = [('Exa', 1), ('Bing-RSS', 2), ('CN-AI-Web', 3)]
out3, _ = tr.apply(sub, '财报 营收')
ok(set(n for n, _ in out3) <= set(n for n, _ in sub), '不引入白名单外引擎')

print('\n[G] report')
os.environ['INFOSEEK_TYPE_ENABLE'] = 'off'
rep = tr.report()
ok(rep['mode'] == 'off' and 'finance' in rep['types'], f"report mode={rep['mode']}")

# ── suppress（关键词级语境排除，mod-v1.3.0 · 语料校准）──
print("\n=== suppress 语境排除 ===")
cases = [
    ("开源证券", "finance"),      # 券商，不应因「开源」判 tech
    ("开源节流", "general"),      # 成语
    ("开源项目", "tech"),         # 真技术，不能被误伤
    ("口碑歌曲原唱", "general"),  # 歌名
    ("口碑分析", "sentiment"),    # 真舆情，不能被误伤
    ("召回率", "tech"),           # ML 指标
    ("召回事件", "sentiment"),    # 真舆情
    ("公关危机电视剧", "general"),  # 影视
    ("公关危机事件", "sentiment"),  # 真舆情
    ("翻车鱼", "general"),        # 生物
]
for q, exp in cases:
    got = tr.classify(q)["type"]
    ok(got == exp, f"suppress {q} -> {exp}", f"got={got}")

print(f'\n{"="*50}\nPASS = {_P} / FAIL = {_F}')
if _F:
    sys.exit(1)
