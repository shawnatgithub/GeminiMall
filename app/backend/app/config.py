"""全局配置：数据库、JWT、业务时区、资产路径。

部署形态（PRD §10.1）：docker-compose 三服务（反向代理 / API / PostgreSQL）。
本地开发默认 SQLite 以便零依赖运行；生产通过 DATABASE_URL 指向 PostgreSQL 15+。
"""
from __future__ import annotations

import os
from pathlib import Path

# 目录锚点：app/backend/app/config.py -> 项目根
BACKEND_DIR = Path(__file__).resolve().parent.parent          # app/backend
APP_DIR = BACKEND_DIR.parent                                   # app
PROJECT_ROOT = APP_DIR.parent                                  # 仓库根

DATA_DIR = Path(os.environ.get("CHOUKAI_DATA_DIR", BACKEND_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DATABASE_URL = os.environ.get("DATABASE_URL", f"sqlite:///{(DATA_DIR / 'choukai.db').as_posix()}")

PRODUCTION = os.environ.get("APP_ENV", "development").lower() == "production"
JWT_SECRET = os.environ.get("JWT_SECRET", "dev-only-secret-change-me")
JWT_ALGORITHM = "HS256"
JWT_TTL_HOURS = 8                       # PRD §10.3：会话 8h

PROJECT_ID = os.environ.get("PROJECT_ID", "choukai-mvp")       # DOM-03 单项目
BUSINESS_TZ = "Asia/Shanghai"           # DATA-05

# 资产路径（PRD 附录 A / §7.2）
CODED_SVG_DIR = PROJECT_ROOT / "output" / "shop_codes"
RELEASE_SVG_DIR = Path(os.environ.get("CHOUKAI_RELEASE_DIR", PROJECT_ROOT / "svg" / "release"))
SPACES_CSV_DIR = PROJECT_ROOT / "data"
DPGCTJ_XLSX = PROJECT_ROOT / "dont_read_this_fold" / "DPGCTJ.xlsx"

TEMPLATE_VERSION = "shop-mvp-1.0"       # §8.1
PAGE_SIZE_DEFAULT = 50
PAGE_SIZE_MAX = 200

# 首次启动自动种子（开发/演示便利；生产由部署流程显式执行 seed）
AUTO_SEED = os.environ.get("AUTO_SEED", "0" if PRODUCTION else "1") == "1"
IMPORT_DISPATCHER = os.environ.get("IMPORT_DISPATCHER", "1") == "1"