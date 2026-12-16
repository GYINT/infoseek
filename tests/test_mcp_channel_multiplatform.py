#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_mcp_channel_multiplatform.py — M2 通用 MCP 多平台 守护

A 纯逻辑：_match_tool / _normalize / _arg_name / profile extends
B standard-mcp direct_tool 全链路（tools/list 发现 → tools/call → 归一）
C workbuddy-equivalent capability_run 全链路
D 无 search 工具 → health False（不注册）
E platform_adapter profile 分支（_make_profile_channel / _probe_channel）
F 零回归哨兵（旧 _DEFAULT_MODULES / workbuddy 模块 API）
G 并发（多线程 search 不串扰）
H 压力（1000 次 search 无异常 + 时限）
"""
import concurrent.futures as cf
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))

import platform_adapter as pa  # noqa: E402
from mcp_channel_base import GenericMCPChannel, _normalize  # noqa: E402

_P = _F = 0


def ok(cond, name):
    global _P, _F
    if cond:
        _P += 1
        print(f'  ✅ {name}')
    else:
        _F += 1
        print(f'  ❌ {name}')


class FakeMCP(GenericMCPChannel):
    """注入式通道：override _call，不触网/不起子进程。"""

    def __init__(self, profile, tools, call_result=None):
        super().__init__(profile)
        self._tools = tools
        self._call_result = call_result or {}
        self.calls = []

    def _call(self, method, params):
        if method == 'tools/list':
            return {'tools': self._tools}
        if method == 'tools/call':
            self.calls.append((params.get('name'), params.get('arguments')))
            return self._call_result
        return {}


PROFILES = pa._load_profiles()
RESULT_2 = {'content': [{'type': 'text',
                         'text': json.dumps({'results': [
                             {'url': 'https://a.com', 'title': 'A', 'snippet': 'sa'},
                             {'url': 'https://b.com', 'title': 'B', 'snippet': 'sb'},
                         ]})}]}


def main():
    print('\n[A] 纯逻辑')
    ch = GenericMCPChannel(PROFILES['standard-mcp'])
    names = ['browser_open', 'web_search', 'run']
    ok(ch._match_tool([{'name': n} for n in names]) == 'web_search', 'name_regex 命中 web_search')
    ok(ch._match_tool([{'name': 'browser_open'}]) is None, '无匹配 → None')
    ok(ch._arg_name('query') == 'query' and ch._arg_name('max_results') == 'max_results', 'args 主名解析')
    ok(_normalize({'results': [{'url': 'https://x'}]}, 5)[0]['url'] == 'https://x', '归一 results')
    ok(_normalize(['https://y'], 5)[0]['url'] == 'https://y', '归一 裸列表')
    ok(_normalize({'foo': 'bar'}, 5) == [], '无结果 → []')
    codex = pa._resolve_profile(PROFILES, 'codex')
    ok(codex['name'] == 'Codex-WebSearch' and codex['call']['mode'] == 'direct_tool', 'extends 合并 + 子覆盖')

    print('\n[B] standard-mcp direct_tool')
    tools = [{'name': 'web_search', 'description': 'search the web',
              'inputSchema': {'properties': {'query': {}, 'max_results': {}}}}]
    b = FakeMCP(PROFILES['standard-mcp'], tools, RESULT_2)
    ok(b.health() is True, 'health True')
    res = b.search(' Infoseek 多平台 ', 10)
    ok(len(res) == 2 and res[0]['url'] == 'https://a.com', 'search 返回 2 条')
    ok(b.calls and b.calls[-1][0] == 'web_search', '调用 web_search')
    ok(b.calls[-1][1].get('query') == ' Infoseek 多平台 ', 'query 参数映射')

    print('\n[C] workbuddy-equivalent capability_run')
    wb = PROFILES['workbuddy-equivalent']
    wtools = [{'name': 'wb_run', 'description': 'run capability'}]
    c = FakeMCP(wb, wtools, RESULT_2)
    ok(c.health() is True, 'health True')
    r2 = c.search('q', 5)
    ok(len(r2) == 2, 'search 返回 2 条')
    ok(c.calls[-1][0] == 'wb_run', '调用 wb_run')
    args = c.calls[-1][1]
    ok(args.get('capability') == 'web_search' and args.get('params', {}).get('query') == 'q',
       'capability_run 参数形态')

    print('\n[D] 无 search 工具')
    d = FakeMCP(PROFILES['standard-mcp'], [{'name': 'browser_open'}])
    ok(d.health() is False, '无工具 → health False')
    try:
        d.search('q', 5)
        ok(False, 'search 应抛异常')
    except RuntimeError:
        ok(True, 'search 抛 RuntimeError')

    print('\n[E] adapter profile 分支')
    e = pa._make_profile_channel('standard-mcp')
    ok(isinstance(e, GenericMCPChannel) and e.name == 'StandardMCP-Search', '按 profile 构建通道')
    os.environ['INFOSEEK_PLATFORM_PROFILE'] = 'no-such-profile'
    pa._ENGINE_PROBED = False
    pa._ENGINE_CACHE = None
    ok(pa.platform_engine() is None, '未知 profile → None（不注册）')
    os.environ.pop('INFOSEEK_PLATFORM_PROFILE', None)
    pa._ENGINE_PROBED = False
    pa._ENGINE_CACHE = None
    try:
        pa._make_profile_channel('no-such-profile')
        ok(False, '未知 profile 应 KeyError')
    except KeyError:
        ok(True, '未知 profile 抛 KeyError')

    print('\n[F] 零回归哨兵')
    ok(pa._DEFAULT_MODULES[pa.CHANNEL_ENV] == 'workbuddy_channel', '约定模块 workbuddy_channel 保留')
    ok(pa._MODE_ORDER['wb'] == (pa.CHANNEL_ENV,), 'wb 模式保留')
    ok(pa._MODE_ORDER['auto'] == (pa.CHANNEL_ENV, pa.MCP_CHANNEL_ENV, pa.IMA_CHANNEL_ENV), 'auto 顺序保留')
    try:
        import workbuddy_channel as wbc
        attrs = ('name', 'meta', 'health', 'search', 'gateway_pid', 'reset_gateway', 'is_simulated')
        ok(all(hasattr(wbc, a) for a in attrs), 'workbuddy 模块 API 完整')
    except Exception as ex:
        ok(False, f'workbuddy 导入失败: {ex}')

    print('\n[G] 并发 search')
    g = FakeMCP(PROFILES['standard-mcp'], tools, RESULT_2)
    errs = []

    def one(_):
        try:
            return len(g.search('q', 5))
        except Exception as ex:
            errs.append(ex)
            return -1

    with cf.ThreadPoolExecutor(max_workers=16) as ex:
        lens = list(ex.map(one, range(200)))
    ok(not errs and all(n == 2 for n in lens), f'200 并发全成功（errs={len(errs)}）')

    print('\n[H] 压力 1000 次')
    h = FakeMCP(PROFILES['standard-mcp'], tools, RESULT_2)
    h.health()
    t0 = time.time()
    bad = 0
    for _ in range(1000):
        if len(h.search('q', 5)) != 2:
            bad += 1
    el = time.time() - t0
    ok(bad == 0 and el < 10, f'1000 次无异常（bad={bad}, {el:.2f}s）')

    print(f'\n{"="*50}\nPASS = {_P} / FAIL = {_F}')
    if _F:
        sys.exit(1)


if __name__ == '__main__':
    main()
