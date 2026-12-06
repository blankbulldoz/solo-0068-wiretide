#!/usr/bin/env bash
# 帧汐信用整形复测材料：一键重新生成三份报告并执行有界核验。
# 在交班机上从仓库根目录运行： bash credit-replay/run.sh
set -euo pipefail
cd "$(dirname "$0")/.."

echo '[1/4] 编译检查'
python3 -m compileall -q wiretide

echo '[2/4] 生成主复测边界报告（credit-coupled，源自 coupled）'
python3 -m wiretide.credit_report examples/credit-coupled.json \
  --out credit-replay/reports --name credit-coupled --time-limit 2

echo '[3/4] 生成 1.8 秒监控回放报告（credit-monitor）'
python3 -m wiretide.credit_report examples/credit-monitor.json \
  --out credit-replay/reports --name credit-monitor --time-limit 2

echo '[4/4] 生成短对照逐拍表（credit-beat）并运行信用工作流核验（含封存复算）'
python3 -m wiretide.credit_report examples/credit-beat.json \
  --out credit-replay/reports --name credit-beat --time-limit 2 --beats
python3 -m wiretide.inspection credit

echo
echo '完成。报告位于 credit-replay/reports/：'
echo '  credit-coupled.boundary.md   双落点主复测边界报告'
echo '  credit-monitor.boundary.md   1.8 秒静默监控回放边界报告'
echo '  credit-beat.boundary.md      短对照边界报告'
echo '  credit-beat.beats.md         逐拍状态表（逐拍核对用）'
echo '  *.report.json                同内容机器可读完整结果'
