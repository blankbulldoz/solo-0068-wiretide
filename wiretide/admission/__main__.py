"""Run a joint-admission request file from the command line.

Usage::

    python3 -m wiretide.admission examples/admission-coupled.json \
        [--out admission-result.json]

The input is the same JSON envelope accepted by ``POST /api/admit``.  The
printed offset table is directly replayable: every combo carries its resolved
scenario, and the recommended combo carries the full hop evidence report.
"""
import argparse
import sys
from pathlib import Path

from wiretide.admission.service import evaluate_admission
from wiretide.contracts import InputError
from wiretide.exchange.codec import decode, encode


def main(argv=None):
    parser = argparse.ArgumentParser(description='帧汐联合准入验算')
    parser.add_argument('request', type=Path, help='准入请求 JSON（含 scenario 与 admission）')
    parser.add_argument('--out', type=Path, default=None, help='把完整结果写入该 JSON 文件')
    options = parser.parse_args(argv)
    try:
        value = decode(options.request.read_bytes())
        result = evaluate_admission(value)
    except InputError as exc:
        print(f'输入被拒绝：{exc}', file=sys.stderr)
        return 1

    print(f"判定：{result['verdict']}（{result['reason']}）")
    print(result['summary'])
    plan = result['plan']
    print(f"候选空间 {plan['space_size']} 组，预算 {plan['max_combinations']}，"
          f"已枚举 {plan.get('evaluated', 0)} 组；单流探针 {len(result['solo'])} 项")
    print('偏移表：')
    for combo in result['combos']:
        mark = {'pass': '通过', 'fail': '排除', 'inconclusive': '未决'}[combo['decision']]
        conflict = ' [单流可行→联合冲突]' if combo['conflict'] else ''
        first = combo['first_failure']
        evidence = ''
        if first:
            evidence = f"  关键证据 {first['code']} @ {first['frame']}"
        print(f"  #{combo['index']:02d} {combo['label']:<28s} {mark}"
              f"  新流最小余量={combo['min_new_slack']}{conflict}{evidence}")
    if result['recommended']:
        rec = result['recommended']
        print(f"推荐：{rec['label']}，最小余量 {rec['min_new_slack']} µs，"
              f"场景摘要 {rec['scenario_checksum'][:16]}")
    if result['undetermined']:
        print('未判定细节：', result['undetermined'].get('message', result['undetermined']['reason']))
    if options.out is not None:
        options.out.write_bytes(encode(result))
        print(f'完整结果已写入 {options.out}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
