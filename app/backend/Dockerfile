# syntax=docker/dockerfile:1
# 筹开空间数字化平台 · API 服务（PRD §10.1 三服务之 api）
# 构建上下文 = 仓库根：docker build -f app/backend/Dockerfile .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv/app/backend

# 依赖层（缓存友好）
COPY app/backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# 后端代码（app / seed / scripts / tests）
COPY app/backend/ ./

# 资产：保持 config.py 的 PROJECT_ROOT=/srv 相对布局
#   data/              → 空间注册 CSV（种子输入）
#   output/shop_codes/ → 带编码 SVG（发布构建输入）
#   DPGCTJ.xlsx        → 条件目录 / 规格矩阵（种子输入）
COPY data/ /srv/data/
COPY output/shop_codes/ /srv/output/shop_codes/
COPY dont_read_this_fold/DPGCTJ.xlsx /srv/dont_read_this_fold/DPGCTJ.xlsx

# 底图显示文字白名单口径 (app/release_build.py 与 scripts/dxf_to_svg.py 共用同一份)
COPY scripts/display_text.py /srv/scripts/display_text.py

# 入口脚本（去除可能的 CRLF，赋予执行权限）
RUN sed -i 's/\r$//' docker-entrypoint.sh && chmod +x docker-entrypoint.sh

# AUTO_SEED=0：种子由入口脚本显式执行（随后构建发布 SVG，保证 uid 一致）
ENV CHOUKAI_DATA_DIR=/srv/app/backend/data \
    CHOUKAI_RELEASE_DIR=/srv/app/backend/data/release \
    APP_ENV=production \
    AUTO_SEED=0 \
    SEED_DEMO=0

EXPOSE 8000
ENTRYPOINT ["./docker-entrypoint.sh"]
