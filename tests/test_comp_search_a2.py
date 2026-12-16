#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_comp_search_a2.py — A2 补偿接线守护

A 默认 off：不调用 observe
B 开启：调用一次且参数正确（result_count / engines_called）
C 返回值不变
D observe 异常不影响返回
E 关闭后零副作用
"""
import os
import sys

ROOT = __import__('pathlib').Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import infoseek_pipeline as p  # noqa: E402
import compensation as cp  # noqa: E402

_P = _F = 0


def ok(cond, name, detail=''):
    global _P, _F
    if cond:
        _P += 1
        print(f'  ✅ {name}' + (f' — {detail}' if detail else ''))
    else:
        _F += 1
        print(f'  ❌ {name}' + (f' — {detail}' if detail else ''))


_orig_core = p._search_web_core
_orig_layer = p._default_layer
_orig_obs = cp.observe
calls = []


def setup():
    p._search_web_core = lambda q, n: [{'url': 'https://a'}, {'url': 'https://b'}]
    p._default_layer = lambda q: [1, 2, 3]
    cp.observe = lambda *a, **k: calls.append(a)


def restore():
    p._search_web_core = _orig_core
    p._default_layer = _orig_layer
    cp.observe = _orig_obs


try:
    setup()
    print('\n[A] 默认 off')
    os.environ.pop('INFOSEEK_COMP_SEARCH', None)
    calls.clear()
    r = p.search_web('q', 5)
    ok(len(r) == 2 and not calls, '不调用 observe，返回不变')

    print('\n[B] 开启')
    os.environ['INFOSEEK_COMP_SEARCH'] = '1'
    calls.clear()
    r = p.search_web('q', 5)
    ok(len(calls) == 1, '调用一次')
    ok(calls[0][0] == 'q' and calls[0][1] == 2 and calls[0][2] == 3 and calls[0][3] is None,
       f'参数正确 {calls[0]}')

    print('\n[C] 返回值不变')
    ok(len(r) == 2 and r[0]['url'] == 'https://a', '结果原样')

    print('\n[D] observe 异常不影响')
    def boom(*a, **k):
        raise RuntimeError('x')
    cp.observe = boom
    r2 = p.search_web('q', 5)
    ok(len(r2) == 2, '异常被吞，返回不变')

    print('\n[E] 关闭零副作用')
    setup()
    os.environ['INFOSEEK_COMP_SEARCH'] = '0'
    calls.clear()
    p.search_web('q', 5)
    ok(not calls, '关闭不调用')
finally:
    restore()
    os.environ.pop('INFOSEEK_COMP_SEARCH', None)

print(f'\n{"="*50}\nPASS = {_P} / FAIL = {_F}')
if _F:
    sys.exit(1)
