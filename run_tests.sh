#!/usr/bin/env bash
# 完工自测：规划器纯逻辑测试（仅需标准库）+ Flask API 测试（需安装 requirements.txt）。
set -euo pipefail
cd "$(dirname "$0")"

echo "== [1/2] 规划器 / 配置校验 =="
python3 -m unittest tests.test_planner -v

echo
echo "== [2/2] Flask API / 状态机 =="
if python3 -c "import flask" >/dev/null 2>&1; then
  python3 -m unittest tests.test_api -v
else
  echo "未检测到 Flask：先执行 pip install -r requirements.txt 后再跑本脚本。"
  exit 1
fi

echo
echo "全部自测通过。"
