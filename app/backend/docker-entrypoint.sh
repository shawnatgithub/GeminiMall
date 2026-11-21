#!/bin/sh
# 筹开平台 API 启动入口（FLOW-01 / §7.4）：
#   1) 建库种子（空间/图层/模板/账号/目录/矩阵 [+演示数据]），导出 space_registry.json
#   2) 发布版 SVG 构建：以本次种子的 space_uid 注入 data-space-uid，过校验闸后落盘
#      —— 保证「数据库 uid」与「发布 SVG uid」始终一致（前端按 data-space-uid 绑定）
#   3) 启动 uvicorn（单 worker：状态缓存为进程内，写触发 bump() 仅失效本进程缓存）
# 幂等：种子检测已有数据则跳过；重启复用持久化卷时 uid 稳定，发布 SVG 重建结果一致。
set -e

python -m app.migrate

echo "[entrypoint] 1/3 种子建库..."
if [ "${SEED_DEMO:-0}" = "1" ]; then
  python -m seed.seed --demo
else
  python -m seed.seed --no-demo
fi

echo "[entrypoint] 2/3 发布版 SVG 构建（uid 注入 + 校验闸）..."
python scripts/build_release_svg.py --report-dir "${CHOUKAI_DATA_DIR:-data}/release-reports"

echo "[entrypoint] 3/3 启动 API（uvicorn :8000）..."
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
