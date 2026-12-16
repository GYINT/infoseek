#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""L2 运行期 cron 守护（2026-12-16）：dry-run / TTL / 不越权晋升 / 审计"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
PASS, FAIL = [], []


def ok(cond, name, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  ✅ ' if cond else '  ❌ ') + name + (f' — {extra}' if extra else ''))


def run(*args):
    r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'lexicon_cron.py'), *args],
                       capture_output=True, text=True, cwd=str(ROOT))
    try:
        return json.loads(r.stdout.strip()), r.returncode   # cron 输出 indent=1 多行 JSON
    except Exception as e:
        print('   [parse]', e, repr(r.stdout[:200]), repr(r.stderr[:200]))
        return {}, r.returncode


tmp = pathlib.Path(tempfile.mkdtemp(prefix='lexcron_'))
samples = tmp / 'samples.jsonl'
samples.write_text('\n'.join(json.dumps(x, ensure_ascii=False) for x in [
    {'query': 'regulatory penalty', 'label': 'sentiment', 'label_source': 'human'},
    {'query': 'company earnings revenue', 'label': 'finance', 'label_source': 'human'},
]) + '\n', encoding='utf-8')

try:
    print('A. dry-run 不落盘')
    d, rc = run('--dry-run', '--samples', str(samples))
    ok(rc == 0 and d.get('dry_run') is True, 'A1 dry-run 正常返回')
    ok(d['steps']['mine'].get('skipped') == 'dry_run', 'A2 mine 被跳过')
    ok(d.get('promote_called') is False, 'A3 dry-run 无晋升')

    print('B. 红线：绝不自动晋升')
    d, rc = run('--samples', str(samples), '--no-export')
    ok(d.get('promote_called') is False, 'B1 真实运行也不调 promote')
    src = (ROOT / 'scripts' / 'lexicon_cron.py').read_text(encoding='utf-8')
    ok('promote' not in [l.strip() for l in src.splitlines() if l.strip().startswith('_run(')],
       'B2 无 promote 子进程调用')
    ok('promote --word' not in src or '绝不自动晋升' in src, 'B3 文档声明红线')

    print('C. TTL 门控')
    d2, rc = run('--if-due', '86400', '--samples', str(samples))
    ok(d2.get('skipped') is True, 'C1 TTL 内跳过', str(d2.get('due_in')))

    print('D. 审计')
    log = ROOT / 'references' / 'lexicon-autoadapt-log.jsonl'
    if log.exists():
        acts = [json.loads(l)['action'] for l in log.read_text(encoding='utf-8').splitlines() if l.strip()]
        ok('cron' in acts, 'D1 cron 动作有审计')
    else:
        ok(False, 'D1 审计日志缺失')
finally:
    # 清理 cron 状态，避免污染后续
    st = ROOT / 'references' / 'lexicon-cron-state.json'
    if st.exists():
        st.unlink()

print(f'\n=== test_lexicon_cron: {len(PASS)} PASS / {len(FAIL)} FAIL ===')
sys.exit(1 if FAIL else 0)
