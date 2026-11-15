# 筹开空间数字化平台 · 店铺区域 MVP — 部署文档

购物中心开业筹备期空间数字化管理平台（PRD v1.0）。本部署面向**内网**环境，采用
docker-compose 三服务编排，运行时无外网依赖。

---

## 1. 架构（PRD §10.1）

```
浏览器 ──HTTP──▶ proxy (nginx:80)
                  ├── /            → 前端静态 SPA（Vue 3 构建产物）
                  └── /api/        → 反向代理 ──▶ api (uvicorn:8000, FastAPI)
                                                    └──▶ db (PostgreSQL 15:5432)
```

| 服务 | 镜像 | 职责 | 对外端口 |
| --- | --- | --- | --- |
| `proxy` | `nginx:1.27-alpine`（多阶段构建含前端） | 前端静态分发 + `/api` 反代 + SPA 回退 + gzip | `${HTTP_PORT:-8080}` |
| `api` | `python:3.12-slim` | FastAPI 业务 API、状态计算、JWT 权限、审计、Excel 导入导出、发布版 SVG 分发 | 仅内网 `expose:8000` |
| `db` | `postgres:15-alpine` | 持久化存储 | 不暴露（仅 compose 网络） |

前端与 API **同源**（经 nginx 反代），无需 CORS。数据库不暴露到宿主机。

---

## 2. 前置条件

- Docker Engine ≥ 24，Docker Compose v2（`docker compose` 命令）。
- 构建阶段需联网拉取基础镜像与依赖（一次性）；运行阶段无需外网。
- 宿主机开放 `${HTTP_PORT}`（默认 8080）供内网终端访问。
- 仓库需包含以下资产（已随仓库提供）：
  - `data/{L1,B1}_spaces.csv`、`data/{L1,B1}_shop_mapping.csv`（空间注册表）
  - `output/shop_codes/{L1,B1}/{L1,B1}_base_coded.svg`（带编码 SVG，发布构建输入）
  - `dont_read_this_fold/DPGCTJ.xlsx`（条件目录 / 规格矩阵）

---

## 3. 快速开始

```bash
# 1) 配置环境变量（务必修改密码与 JWT 密钥）
cp .env.example .env
#   编辑 .env：POSTGRES_PASSWORD、JWT_SECRET（建议 openssl rand -hex 32）

# 2) 构建并启动（首次会执行种子 + 发布版 SVG 构建）
docker compose up -d --build

# 3) 查看启动日志（确认种子与校验闸通过）
docker compose logs -f api

# 4) 浏览器访问
#    http://<宿主机IP>:8080
```

启动入口（`app/backend/docker-entrypoint.sh`）按序执行 **FLOW-01**：

1. **种子建库** `python -m seed.seed`：空间（97 铺位）/ 图层 / 节点模板 / 检查点 /
   账号 / 条件目录 / 规格矩阵 [+演示业务数据]，并导出 `space_registry.json`。
2. **发布版 SVG 构建** `python scripts/build_release_svg.py`：以本次种子的
   `space_uid` 注入 `data-space-uid`，经校验闸（对账 / 唯一性 / 无内联样式 / 无脚本 /
   元素与体积预算 / 面积偏差 ≤±5%）后落盘 `svg/release/{L1,B1}_release.svg`。
3. **启动 API** `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1`。

> **为何启动时重建发布 SVG？** `space_uid` 为随机 UUID，前端按 `data-space-uid`
> 绑定地图图元与业务数据。种子→发布构建在同一入口内顺序执行，确保数据库 uid 与
> SVG uid 始终一致；重启复用持久化卷时 uid 稳定，重建结果幂等。

### 默认账号（首登强制改密）

| 账号 | 初始密码 | 角色 | 管辖图层 |
| --- | --- | --- | --- |
| `admin` | `Admin@2026` | 系统管理员 | 全部 |
| `biz_leasing` | `Biz@2026` | 业务管理员 | 招商 |
| `biz_tc` | `Biz@2026` | 业务管理员 | TC / 工程条件 |
| `patrol` | `Patrol@2026` | 巡场员 | 全部 |
| `viewer` | `View@2026` | 只读访客 | 无 |

> 生产部署后请立即登录 `admin` 修改密码，并按需在「管理 → 用户管理」重置其他账号。

---

## 4. 配置项（`.env`）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `POSTGRES_USER` | `choukai` | 数据库用户 |
| `POSTGRES_PASSWORD` | `choukai_secret` | 数据库密码（**必改**） |
| `POSTGRES_DB` | `choukai` | 数据库名 |
| `JWT_SECRET` | 占位串 | JWT 签名密钥（**必改**，长随机串） |
| `PROJECT_ID` | `choukai-mvp` | 单项目标识（DOM-03） |
| `SEED_DEMO` | `1` | `1`=注入演示数据（开箱彩色状态）；`0`=空库，经 Excel 导入真实数据 |
| `HTTP_PORT` | `8080` | 反向代理对外端口 |

会话有效期 8h（`JWT_TTL_HOURS`，PRD §10.3）；业务时区 `Asia/Shanghai`；基准日恒为今日。

---

## 5. 数据持久化与运维

- **卷**：`db_data`（PostgreSQL 数据）、`api_data`（`space_registry.json` 等）。
- **日志**：`docker compose logs -f api|proxy|db`。
- **重启**：`docker compose restart api`（种子幂等，发布 SVG 重建一致）。
- **停止**：`docker compose down`（保留卷）；`docker compose down -v`（**清空数据**）。
- **备份**：
  ```bash
  docker compose exec db pg_dump -U choukai choukai > backup_$(date +%F).sql
  ```
- **恢复**：
  ```bash
  cat backup.sql | docker compose exec -T db psql -U choukai -d choukai
  ```
- **重置演示数据**（开发）：`docker compose down -v && docker compose up -d --build`。

### 导入真实数据

部署时设 `SEED_DEMO=0` 得到空业务库（空间/配置仍在），随后以 `admin` 或业务管理员
登录「导入导出」，按两阶段流程（预检 → 核对差异 → 确认异步执行）导入 Excel；
批次可审计、可回滚。导出按角色字段可见性过滤。

---

## 6. 本地开发（无需 Docker）

后端默认 SQLite，零外部依赖：

```bash
# 后端
cd app/backend
pip install -r requirements.txt
python -m seed.seed                 # 建库种子 + 导出注册表
python scripts/build_release_svg.py # 发布版 SVG（校验闸）
python run_server.py --port 8000    # AUTO_SEED=1 时启动亦会自动种子

# 前端（另开终端）
cd app/frontend
npm install
npm run dev                         # http://localhost:5173，/api 代理到 127.0.0.1:8000
```

测试与构建：

```bash
cd app/backend && python -m pytest -q      # 70 项边界用例
cd app/frontend && npm run build           # 产物 dist/
```

---

## 7. 安全与合规要点（PRD §9 / §10.3）

- 角色：`admin / business_admin / patrol / viewer` + `managed_layers` 管辖图层。
- 字段可见性由**服务端响应层强制过滤**（不可见字段直接移除，非置空）；编号始终全员可见。
- JWT Bearer 8h；登出即失效（jti 吊销）；首登强制改密。
- 乐观锁 `version`：冲突返回 409 + 最新值；审计不可变。
- 统一错误信封 `{code,message,details}`；分页 `page/page_size`（默认 50，上限 200）。
- 发布版 SVG 禁止内联 style/script/外链；前端以 CSS 类全权负责状态着色。
- **内网部署**：数据库不暴露端口；生产务必修改 `JWT_SECRET` 与数据库密码，
  并建议置于内网防火墙 / 反向代理 TLS 之后。

### 已知约束

- 状态缓存为**进程内**，写触发 `bump()` 仅失效本进程；故 API 以**单 worker** 运行。
  横向扩容需引入共享缓存（如 Redis）与跨进程失效广播——超出 MVP 范围。
- 演示业务数据锚定固定基准日生成；设 `SEED_DEMO=0` 并导入真实数据可用于生产。

---

## 8. 故障排查

| 现象 | 排查 |
| --- | --- |
| 地图空白 / 图元无色 | 查 `docker compose logs api` 中发布构建校验闸是否 `passed:true`；确认 `svg/release/*.svg` 已生成且 uid 与种子一致 |
| 启动中止于发布构建 | 校验闸未过（面积偏差 / 对账失败）；查 `output/_release/*_release_report.json` 的 `errors` |
| 502 / API 不可达 | `docker compose ps` 确认 api 健康；`depends_on` 已等待 db healthcheck |
| 登录 401 | 会话过期（8h）或账号停用；重新登录 |
| 上传 413 | nginx `client_max_body_size 12m`；Excel 须 ≤10MB |

---

## 9. 目录索引

```
docker-compose.yml            # 三服务编排（仓库根）
.env.example                  # 环境变量模板
.dockerignore                 # 后端构建上下文过滤
app/backend/Dockerfile        # API 镜像
app/backend/docker-entrypoint.sh
app/frontend/Dockerfile       # 前端构建 + nginx 镜像
app/frontend/nginx.conf       # SPA + /api 反代
app/backend/scripts/build_release_svg.py  # 发布版 SVG 构建（校验闸）
app/backend/seed/seed.py      # 建库种子
```
