#!/bin/sh
# 筹开平台 API 启动入口（FLOW-01 / §7.4）：
#   1) 建库种子（空间/图层/模板/账号/目录/矩阵 [+演示数据]），导出 space_registry.json
#   2) 上线前发布版转录：把当前 DB uid↔图上分区写成不可变 revision + 生效指针（内容寻址，幂等）
#      —— 保证「数据库 uid」与「发布 SVG uid」始终一致（前端按 data-space-uid 绑定）
#   3) 启动 uvicorn（单 worker：状态缓存为进程内，写触发 bump() 仅失效本进程缓存）
# 幂等：种子检测已有数据则跳过；已发布产物一经写入永不修改，重启只做指针自洽校验（readiness）。
set -e

python -m app.migrate

echo "[entrypoint] 1/3 种子建库..."
if [ "${SEED_DEMO:-0}" = "1" ]; then
  python -m seed.seed --demo
else
  python -m seed.seed --no-demo
fi

echo "[entrypoint] 2/3 上线前发布版转录（内容寻址，幂等；缺指针时补齐）..."
python -m app.bootstrap_release

echo "[entrypoint] 3/3 启动 API（uvicorn :8000）..."
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
