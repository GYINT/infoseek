#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_engine_router_whitelist.py — M1 白名单管理守护（mod-v1.1.0）

覆盖：
  A CRUD（get/set/add/remove + 幂等 + 别名归一）
  B 校验（未知引擎拒绝）
  C 零引擎防护（set 空需 allow_empty）
  D 原子写（合法 JSON + 无 .tmp 残留）
  E mtime 缓存（改文件即重读）
  F 审计（变更落 engine-whitelist.audit.log）
  G env 治理（env 优先 + canon 归一）
  H CLI（list/set --dry-run/validate）
  K 兼容（空白名单=全放行语义）
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))

import engine_router as er  # noqa: E402

_P = _F = 0


def check(name, cond, extra=''):
    global _P, _F
    if cond:
        _P += 1
        print(f'  PASS {name} {extra}')
    else:
        _F += 1
        print(f'  FAIL {name} {extra}')


# 隔离：临时 config + audit，清 env
_tmp = Path(tempfile.mkdtemp(prefix='er_m1_'))
er.CONFIG_PATH = _tmp / 'engine-routes.json'
er._AUDIT_PATH = _tmp / 'engine-whitelist.audit.log'
er.CONFIG_PATH.write_text(json.dumps({'whitelist': [], 'probe': {}}), encoding='utf-8')
er._CONFIG_CACHE['mtime'] = None
er._CONFIG_CACHE['data'] = None
os.environ.pop('INFOSEEK_ENGINE_WHITELIST', None)


def reset():
    er.CONFIG_PATH.write_text(json.dumps({'whitelist': [], 'probe': {}}), encoding='utf-8')
    er._CONFIG_CACHE['mtime'] = None
    er._CONFIG_CACHE['data'] = None


print('=== A 组：CRUD ===')
reset()
check('A1 初始白名单空', er.get_whitelist() == [])
r = er.add_engine('exa')
check('A2 add exa', er.get_whitelist() == ['exa'], str(r))
r2 = er.add_engine('exa')
check('A3 add 幂等（unchanged）', r2.get('unchanged') is True)
r3 = er.add_engine('workbuddy')  # 别名
check('A4 别名归一 workbuddy→workbuddy-websearch',
      'workbuddy-websearch' in er.get_whitelist(), str(er.get_whitelist()))
er.remove_engine('exa')
check('A5 remove exa', er.get_whitelist() == ['workbuddy-websearch'], str(er.get_whitelist()))

print('=== B 组：校验 ===')
reset()
try:
    er.set_whitelist(['badname']); check('B1 未知引擎拒绝', False)
except ValueError:
    check('B1 未知引擎拒绝', True)
try:
    er.set_whitelist(['exa', 'badname']); check('B2 部分非法拒绝', False)
except ValueError:
    check('B2 部分非法拒绝', True)
check('B3 合法 set 通过', er.set_whitelist(['exa', 'tavily'])['whitelist'] == ['exa', 'tavily'])

print('=== C 组：零引擎防护 ===')
reset()
try:
    er.set_whitelist([]); check('C1 set 空拒绝（防误清）', False)
except ValueError:
    check('C1 set 空拒绝（防误清）', True)
check('C2 set 空 + allow_empty 通过', er.set_whitelist([], allow_empty=True)['ok'] is True)
check('C3 allow_empty 后白名单空(=全放行)', er.get_whitelist() == [])

print('=== D 组：原子写 ===')
reset()
er.set_whitelist(['exa'])
_txt = er.CONFIG_PATH.read_text(encoding='utf-8')
try:
    _cfg = json.loads(_txt); ok_json = True
except Exception:
    ok_json = False
check('D1 写后文件为合法 JSON', ok_json)
check('D2 无 .tmp 残留', not list(_tmp.glob('.engine-routes.*.tmp')))
check('D3 保留 probe 键', 'probe' in _cfg)

print('=== E 组：mtime 缓存 ===')
reset()
check('E1 缓存命中（同 mtime 不重读）', er.get_whitelist() == [])
import time as _t; _t.sleep(0.01)
er.CONFIG_PATH.write_text(json.dumps({'whitelist': ['tavily'], 'probe': {}}), encoding='utf-8')
check('E2 改文件后重读生效', er.get_whitelist() == ['tavily'])

print('=== F 组：审计 ===')
reset()
_audit_before = er._AUDIT_PATH.exists()
er.set_whitelist(['exa'])
_lines = er._AUDIT_PATH.read_text(encoding='utf-8').strip().splitlines() if er._AUDIT_PATH.exists() else []
check('F1 审计文件生成', er._AUDIT_PATH.exists())
check('F2 审计含 set 记录', any('"set"' in l for l in _lines), str(_lines[-1:] if _lines else ''))

print('=== G 组：env 治理 ===')
reset()
er.CONFIG_PATH.write_text(json.dumps({'whitelist': ['exa'], 'probe': {}}), encoding='utf-8')
er._CONFIG_CACHE['mtime'] = None; er._CONFIG_CACHE['data'] = None
os.environ['INFOSEEK_ENGINE_WHITELIST'] = 'tavily,workbuddy'
_wl = er.engine_whitelist()
check('G1 env 优先于文件', 'tavily' in _wl and 'exa' not in _wl, str(_wl))
check('G2 env canon 归一', 'workbuddy-websearch' in _wl, str(_wl))
os.environ.pop('INFOSEEK_ENGINE_WHITELIST', None)

print('=== H 组：CLI ===')
reset()
er.set_whitelist(['exa'])
rc = er.cli_main(['list'])
check('H1 cli list 返回 0', rc == 0)
_before = er.get_whitelist()
rc2 = er.cli_main(['set', 'tavily', '--dry-run'])
check('H2 cli set --dry-run 不改盘', rc2 == 0 and er.get_whitelist() == _before)
rc3 = er.cli_main(['validate', 'badname'])
check('H3 cli validate 非法返回 1', rc3 == 1)
rc4 = er.cli_main(['add', 'tavily'])
check('H4 cli add 生效', rc4 == 0 and 'tavily' in er.get_whitelist())

print('=== K 组：兼容语义 ===')
reset()
check('K1 空白名单 → engine_whitelist 空集(=全放行)', er.engine_whitelist() == set())

# 清理 env
os.environ.pop('INFOSEEK_ENGINE_WHITELIST', None)

print(f'\nM1 白名单管理守护: {_P} PASS / {_F} FAIL')
sys.exit(0 if _F == 0 else 1)
