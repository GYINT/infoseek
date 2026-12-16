#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""搜索链语言路由守护（2026-12-12）

A 引擎注册 / B 语言分流 / C 开关回滚 / D AnySearch 字段映射
E AnySearch 429 冷却与日配额 / F Mwmbl 映射 / G 类型白名单
"""
from __future__ import annotations

import io
import json
import os
import pathlib
import sys
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'core'))

import engine_router as er  # noqa: E402
import infoseek_pipeline as p  # noqa: E402

PASS, FAIL = [], []


def ok(cond, name, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  ✅ ' if cond else '  ❌ ') + name + (f' — {extra}' if extra else ''))


def fake_resp(payload: bytes, status: int = 200):
    r = mock.MagicMock()
    r.read.return_value = payload
    r.status = status
    r.headers = {'Content-Type': 'application/json'}
    r.__enter__ = mock.Mock(return_value=r)
    r.__exit__ = mock.Mock(return_value=False)
    return r


try:
    print('A. 引擎注册')
    ok('anysearch' in er.KNOWN_ENGINES, 'A1 anysearch 注册')
    ok('mwmbl' in er.KNOWN_ENGINES, 'A2 mwmbl 注册')
    ok(er._canon_engine('AnySearch') == 'anysearch', 'A3 名字归一')

    print('B. 语言分流')
    zh = [n for n, _ in p._default_layer('公积金缴存基数什么意思')]
    en = [n for n, _ in p._default_layer('semiconductor supply chain outlook')]
    ok('Bing-RSS' in zh and 'AnySearch' in zh, 'B1 中文层含 Bing-RSS + AnySearch', str(zh))
    ok('AnySearch' in en and 'Mwmbl' in en, 'B2 英文层含 AnySearch + Mwmbl', str(en))
    ok('Bing-RSS' not in en, 'B3 英文层排除 Bing-RSS（实测召回失效）')

    print('C. 开关回滚')
    os.environ['INFOSEEK_SEARCH_LANG_ROUTE'] = '0'
    en_off = [n for n, _ in p._default_layer('semiconductor supply chain outlook')]
    ok('Bing-RSS' in en_off and 'Mwmbl' not in en_off, 'C1 off 回到旧行为', str(en_off))
    os.environ.pop('INFOSEEK_SEARCH_LANG_ROUTE', None)

    print('D. AnySearch 字段映射')
    payload = {'code': 0, 'data': {'results': [
        {'url': 'https://a.cn/1', 'title': '标题', 'snippet': '摘要', 'content': '正文' * 10},
        {'url': '', 'title': '无 URL', 'content': 'x'},
    ]}}
    p._ANY_STATE.update({'count': 0, 'cooldown': 0})
    with mock.patch('urllib.request.urlopen', return_value=fake_resp(json.dumps(payload).encode())):
        r = p._search_anysearch('财报', 10)
    ok(len(r) == 1, 'D1 无 URL 条目被过滤', str(len(r)))
    ok(r and r[0]['title'] == '标题' and r[0]['content'].endswith('正文'), 'D2 字段映射正确')
    ok(r and len(r[0]['content']) <= 2000, 'D3 content 截断 ≤2000')

    print('E. 配额与冷却')
    p._ANY_STATE.update({'count': 999999, 'cooldown': 0})
    with mock.patch('urllib.request.urlopen') as m:
        ok(p._search_anysearch('财报') == [], 'E1 超日配额零网络返回空')
        ok(m.call_count == 0, 'E2 超配额未发请求')
    p._ANY_STATE.update({'count': 0, 'cooldown': 0})
    err402 = mock.MagicMock()
    err402.read.side_effect = RuntimeError('HTTP Error 402: Payment Required')
    err402.__enter__ = mock.Mock(side_effect=RuntimeError('HTTP Error 402: Payment Required'))
    err402.__exit__ = mock.Mock(return_value=False)
    with mock.patch('urllib.request.urlopen', side_effect=RuntimeError('HTTP Error 402: Payment Required')):
        ok(p._search_anysearch('财报') == [], 'E3 402 时返回空')
    ok(p._ANY_STATE['cooldown'] > 0, 'E4 402 触发冷却', str(int(p._ANY_STATE['cooldown'])))
    p._ANY_STATE.update({'count': 0, 'cooldown': 0})

    print('F. Mwmbl 映射')
    pl = {'results': [{'url': 'https://x.org/a', 'title': 'Mwmbl Title', 'description': 'desc'},
                      {'title': '无链接'}]}
    with mock.patch('urllib.request.urlopen', return_value=fake_resp(json.dumps(pl).encode())):
        r2 = p._search_mwmbl('english query', 10)
    ok(len(r2) == 1 and r2[0]['title'] == 'Mwmbl Title', 'F1 mwmbl 字段映射', str(r2))

    print('G. 类型白名单')
    cfg = json.loads((ROOT / 'references' / 'engine-type-map.json').read_text(encoding='utf-8'))
    ok(not any('anysearch' in v.get('engines', []) for v in cfg['types'].values()),
       'G1 anysearch 暂不进类型白名单（误剔率基线未闭环）')
    ok(not any('mwmbl' in v.get('engines', []) for v in cfg['types'].values()),
       'G2 mwmbl 不进类型白名单（英文专用备用）')
finally:
    os.environ.pop('INFOSEEK_SEARCH_LANG_ROUTE', None)

print(f'\n=== test_search_chain_lang_route: {len(PASS)} PASS / {len(FAIL)} FAIL ===')
sys.exit(1 if FAIL else 0)
