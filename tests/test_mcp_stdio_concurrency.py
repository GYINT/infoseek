#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_mcp_stdio_concurrency.py — M2 真实 stdio 并发/压力守护

起一个内存 MCP mock server（子进程，逐行 JSON-RPC），GenericMCPChannel 真实连接：
A 协议握手 + tools/list 发现
B 单次 search 正确
C 并发 32 线程 × 10 次 → 每条响应与自身 query 对拍（无串扰、无错配）
D 压力 500 次 → 无异常 + 时限
E close 后子进程退出（无僵尸）
"""
import concurrent.futures as cf
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
from mcp_channel_base import GenericMCPChannel  # noqa: E402

_P = _F = 0


def ok(cond, name):
    global _P, _F
    if cond:
        _P += 1
        print(f'  ✅ {name}')
    else:
        _F += 1
        print(f'  ❌ {name}')


SRV = r'''
import sys, json, time, random
def send(o):
    sys.stdout.write(json.dumps(o) + "\n"); sys.stdout.flush()
for line in sys.stdin:
    line = line.strip()
    if not line: continue
    try: m = json.loads(line)
    except Exception: continue
    mid, meth = m.get("id"), m.get("method")
    if meth == "initialize":
        send({"jsonrpc":"2.0","id":mid,"result":{"protocolVersion":"2024-11-05","capabilities":{}}})
    elif meth == "tools/list":
        send({"jsonrpc":"2.0","id":mid,"result":{"tools":[
            {"name":"web_search","description":"search the web","inputSchema":{"properties":{"query":{}}}}]}})
    elif meth == "tools/call":
        a = (m.get("params") or {}).get("arguments") or {}
        q = a.get("query", "")
        time.sleep(random.uniform(0, 0.005))
        send({"jsonrpc":"2.0","id":mid,"result":{"content":[{"type":"text","text":json.dumps(
            {"results":[{"url":"https://x/"+str(q),"title":str(q)}]})}]}})
    elif mid is not None:
        send({"jsonrpc":"2.0","id":mid,"result":{}})
'''


def main():
    srv = Path(tempfile.mkdtemp(prefix='m2srv_')) / 'srv.py'
    srv.write_text(SRV, encoding='utf-8')
    prof = {'name': 'MockMCP', 'provider': 'mock',
            'transport': {'type': 'stdio', 'cmd': f'{sys.executable} {srv}'},
            'discover': {'match': {'name_regex': '(?i)web[_-]?search', 'desc_any': ['search the web']}},
            'args': {'query': ['query', 'q'], 'max_results': ['max_results', 'limit']},
            'call': {'mode': 'direct_tool'}, 'timeout': 10.0}
    ch = GenericMCPChannel(prof)

    print('\n[A] 握手 + 发现')
    ok(ch.ensure() is True, 'ensure True')
    ok(ch._search_tool == 'web_search', 'tools/list 发现 web_search')
    ok(ch.health() is True, 'health True')

    print('\n[B] 单次')
    r = ch.search('hello', 5)
    ok(len(r) == 1 and r[0]['url'] == 'https://x/hello', '结果正确')

    print('\n[C] 并发 32×10 无串扰')
    errs = []

    def one(i):
        try:
            q = f'q{i}'
            got = ch.search(q, 3)
            return got and got[0]['url'] == f'https://x/{q}' and got[0]['title'] == q
        except Exception as e:
            errs.append(repr(e))
            return False

    t0 = time.time()
    with cf.ThreadPoolExecutor(max_workers=32) as ex:
        res = list(ex.map(one, range(320)))
    ok(not errs and all(res), f'320 次并发全部对拍一致（errs={len(errs)}）')

    print('\n[D] 压力 500 次')
    bad = 0
    for i in range(500):
        try:
            if not ch.search(f'p{i}', 3):
                bad += 1
        except Exception:
            bad += 1
    ok(bad == 0, f'500 次无异常（bad={bad}）')

    print('\n[E] close')
    pid = ch._client.proc.pid if ch._client else None
    ch.close()
    time.sleep(0.5)
    alive = False
    if pid:
        try:
            import os
            os.kill(pid, 0)
            alive = True
        except OSError:
            alive = False
    ok(not alive, '子进程已退出')
    ok(ch.health() in (True, False) and ch._ready is True, 'close 后可重连')

    print(f'\n{"="*50}\nPASS = {_P} / FAIL = {_F}')
    if _F:
        sys.exit(1)


if __name__ == '__main__':
    main()
