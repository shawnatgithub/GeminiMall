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
#   Set POSTGRES_PASSWORD and JWT_SECRET to independent random hex strings.
#   Set BOOTSTRAP_ADMIN_PASSWORD (at least 12 characters) for initial provisioning.
#   Set BUSINESS_CONFIG_PATH to the approved UTF-8 business configuration JSON.

# 2) 构建并启动（首次会执行种子 + 发布版 SVG 构建）
docker compose up -d --build

# 3) 查看启动日志（确认种子与校验闸通过）
docker compose logs -f api

# 4) 浏览器访问
#    http://<宿主机IP>:8080
```

启动入口（`app/backend/docker-entrypoint.sh`）按序执行 **FLOW-01**：

1. Run additive Alembic migrations (`python -m app.migrate`). Legacy schemas are validated before baseline stamping; no reset is performed.
2. Seed 97 shop identities, templates, catalog/matrix and initial configuration (`python -m seed.seed --no-demo`). Production rejects demo data and requires a valid business configuration file. Existing nonempty configuration and business data are preserved.
3. Transcribe the pre-launch releases into immutable revisions (`python -m app.bootstrap_release`). The command is content-addressed and idempotent: with a pointer already in place it reports `already` and writes nothing. Identity, uniqueness, geometry and size gates must pass; a failed gate leaves the pointer and the database untouched and stops startup.
4. Start one Uvicorn worker. Production startup rejects an unavailable/old database, wrong migration head, missing business dates, demo configuration, or a release pointer whose artifact or adjudications no longer match. The proxy waits for API readiness.

> **为何启动时还要跑一次转录？** 转录把「当前数据库的 uid/编号 ↔ 图上分区」写成一份不可变
> revision 加生效指针；内容寻址保证重复执行是 no-op，已发布产物一经写入永不修改。重启只做
> 指针自洽校验（`readiness` 比对 `floor_release_pointers` → `plan_revisions` → 产物 →
> `space_adjudications`），不再重建任何 SVG，也不会因为多一层楼或少一个铺位拒绝启动。

### Development-only accounts (first login requires password change)

Production creates only `admin`, using `BOOTSTRAP_ADMIN_PASSWORD`; it does not create the development accounts below. After first login, change the password, provision named staff accounts, and remove the bootstrap secret from the deployment environment. Restarting does not reset existing passwords.

| 账号 | 初始密码 | 角色 | 管辖图层 |
| --- | --- | --- | --- |
| `admin` | `Admin@2026` | 系统管理员 | 全部 |
| `biz_leasing` | `Biz@2026` | 业务管理员 | 招商 |
| `biz_tc` | `Biz@2026` | 业务管理员 | TC / 工程条件 |
| `patrol` | `Patrol@2026` | 巡场员 | 全部 |
| `viewer` | `View@2026` | 只读访客 | 无 |

> The table above applies only to nonproduction seeds. Never use a demo database as the production starting point.

---

## 4. 配置项（`.env`）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `POSTGRES_USER` | `choukai` | 数据库用户 |
| `POSTGRES_PASSWORD` | Required | Random hex password; the Compose URL requires URL-safe characters |
| `POSTGRES_DB` | `choukai` | 数据库名 |
| `JWT_SECRET` | Required | Independent random signing secret, at least 32 characters |
| `PROJECT_ID` | `choukai-mvp` | 单项目标识（DOM-03） |
| `APP_ENV` | `production` in Compose/image | Enables fail-closed production checks |
| `BUSINESS_CONFIG_PATH` | Required host file | Read-only JSON mounted as `BUSINESS_CONFIG_FILE` |
| `BOOTSTRAP_ADMIN_PASSWORD` | Required for a new production database | At least 12 characters; ignored once users exist |
| `SEED_DEMO` | `0` | Production forbids demo seeding; local development uses explicit `--demo` |
| 发布产物落盘 | `api_data` 卷 `data/revisions/{楼层}/{revision_id}/` | 不可变产物 + 生效指针；已无任何固定发布目录 |
| `HTTP_PORT` | `8080` | 反向代理对外端口 |

Business configuration JSON must contain `project_name` (nonempty string), `opening_date` (`YYYY-MM-DD`), and `milestones` (nonempty object of named `YYYY-MM-DD` dates). Business owners must supply the real values; no sample dates are production defaults. Existing configured values are not overwritten on restart. A syntactically valid file is not evidence of business approval.

`GET /api/health/live` (and legacy `/api/health`) checks process liveness only. `GET /api/health/ready` returns 503 unless database, migration, business configuration, 97-shop SVG identity reconciliation, startup, and background-task checks pass. Use readiness for routing and alerting, not liveness. Responses expose only boolean checks, never connection strings or business values.

Session lifetime remains 8 hours; business timezone remains `Asia/Shanghai`.

---

## 5. 数据持久化与运维

- **卷**：`db_data`（PostgreSQL 数据）、`api_data`（`space_registry.json` 等）。
- **日志**：`docker compose logs -f api|proxy|db`。
- **重启**：`docker compose restart api`（种子与转录都幂等；已发布产物不会被重建）。
- Stop with `docker compose down`, which preserves volumes. Never remove production volumes or use seed reset during deployment or recovery.
- Backup and restore acceptance remains a release gate: daily off-host backups, at least 30 retained sets, RPO ≤24 hours, and demonstrated RTO ≤4 hours.
- Restore only into a newly created, isolated database/host. Never stream an old dump into a live business database. Verify schema, row counts, immutable UIDs, audits and release assets before a controlled cutover.
- Rehearse application/schema compatibility on the restored copy. Preserve all writes since the recovery point; an old backup is not a safe application rollback mechanism.
- Development experiments and restore drills use new isolated databases and separate data directories. Keep the business database and its volumes untouched.

### 导入真实数据

Production starts without demo progress. Imports retain precheck → differences/errors → explicit confirmation. Confirmation persists `queued`; the supervised database dispatcher claims and executes the batch. Busy/stale shops are excluded as complete groups; global matrix changes are all-or-nothing. The original submitter's current permissions are rechecked, even when an administrator confirms.

Failed or interrupted jobs are never replayed automatically: upload with a new idempotency key, precheck and confirm again. Rollback is administrator-only and available only for completed manifest-backed batches. Any later touched-shop work, new dependency or active editing lease rejects the whole rollback. Versions increase when original facts are restored; legacy batches without manifests cannot be rolled back.

---

## 6. 本地开发（无需 Docker）

后端默认 SQLite，零外部依赖：

```bash
# 后端
cd app/backend
pip install -r requirements.txt
python -m seed.seed --demo          # Explicit development demo, never production
python -m app.bootstrap_release   # 上线前发布版转录（幂等，过同一道发布闸）
python run_server.py --port 8000    # AUTO_SEED=1 时启动亦会自动种子

# 前端（另开终端）
cd app/frontend
npm install
npm run dev                         # http://localhost:5173，/api 代理到 127.0.0.1:8000
```

测试与构建：

```bash
python -m pytest app/backend/tests -q
npm --prefix app/frontend test
npm --prefix app/frontend run build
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

- Keep one API worker initially. Cache validity is database-revision based; authenticated SSE replays the durable, commit-ordered outbox. Nginx buffering is disabled for the stream. No Redis or WebSockets are required.
- Leases are shop-wide across all four layers: 60-second expiry, 20-second renewal. Ownership does not grant additional field permissions. Only administrators may change shop numbers, business area or format.
- Demo data uses fabricated dates and is forbidden in production. All technical, business and IT/security release gates remain mandatory.

---

## 8. 故障排查

| 现象 | 排查 |
| --- | --- |
| Blank map or missing colors | Inspect `docker compose logs api`; check `floor_release_pointers` rows and that `/srv/app/backend/data/revisions/<floor>/<revision_id>/<floor>_release.svg` exists in the API container |
| Startup refuses to become ready | Read the `release` flag of `/api/health/ready`; a pointer whose artifact is missing, whose `data-revision` differs, or whose drawn `(serial, uid)` pairs no longer match `space_adjudications` means the data volume was truncated — republish or restore, never rewrite the file in place |
| 502 / API 不可达 | `docker compose ps` 确认 api 健康；`depends_on` 已等待 db healthcheck |
| 登录 401 | 会话过期（8h）或账号停用；重新登录 |
| 上传 413 | nginx `client_max_body_size 12m`；Excel 须 ≤10MB |

---

## 9. Isolated PostgreSQL qualification and CI

Normal tests always use a newly allocated SQLite database, ignoring a business `DATABASE_URL`. To run the same API/recovery suite and migration upgrades on PostgreSQL 15+, explicitly set `CHOUKAI_TEST_POSTGRES_URL` to a disposable server database named **exactly `choukai_test_control`**. The test user needs `CREATEDB` permission. Other database names are rejected before connecting.

The fixture creates UUID-named databases, points the application only at those databases, and removes only those databases after testing. PostgreSQL-specific tests exercise independent-shop progress, commit-ordered event publication, and concurrent confirmation. SQLite skips are not PostgreSQL acceptance evidence.

`.github/workflows/reliability.yml` defines SQLite/PostgreSQL test jobs, migration and isolated SVG release gates, frontend tests/build, and Compose validation. The workflow must actually run before its gates can be claimed passed. Browser/device, 50-user end-to-end P95, restore-drill and business reconciliation evidence are separate gates.

## 10. External release gates

Do not switch the authoritative source until all of these have signed evidence:
- 97/97 shops reconciled, the two flagged B1 mappings closed, real dates confirmed, and business-format/plan-date coverage thresholds approved.
- Two consecutive weekly reconciliation cycles against the current spreadsheet.
- 50 simultaneous users with initial display and committed-update-to-redraw P95 ≤3 seconds, measured in browsers on real-scale and 2× datasets.
- Desktop, phone and tablet checks on company Wi-Fi: cold start, suspension, disconnection, process restart, reconnect and edit collisions.
- Daily off-host backups, 30 retained sets, clean restore drill, compatible application/schema rollback, and an assigned alert recipient.
- Separate security/IT production release decision. Unit tests, a successful build or health responses do not replace these gates.

## 11. Backup automation and clean restore drills

The optional operations profile uses PostgreSQL 15 clients and restic. It is tooling, not evidence that this installation has been backed up. A remote repository URL cannot prove a separate failure domain: IT must verify off-host storage, encryption-key custody, credentials, capacity, and operator ownership. Keep immutable API/proxy images and their release source off-host alongside the repository; a database dump does not contain application code.

### Operator provisioning (Linux/systemd)

1. Install the checkout at `/opt/choukai` and provision `/var/lib/choukai/recovery` with root-only access. Back up the current database before enabling new deployment automation.
2. Copy `deploy/recovery.env.example` to `/etc/choukai/recovery.env` (mode `0600`). Supply the backup database URL, immutable deployed revision, stable host/project identifiers and an off-host restic repository. Within the Compose network the source database hostname is `db`. Prefer a dedicated read-only `pg_read_all_data` account; include any required TLS options. Do not use the restore account for routine backups.
3. Create `/etc/choukai/recovery-secrets/restic-password` (mode `0600`) and mount only recovery secrets. S3 credentials belong in the protected environment file. For SFTP, add an operator Compose override mounting a read-only SSH config, key, and pinned `known_hosts` at `/root/.ssh`; set `BatchMode yes` and `StrictHostKeyChecking yes`. Never turn off host-key verification. Initialize a new repository once through restic under operator supervision. The backup job deliberately never initializes, repairs, or force-unlocks a repository.
4. Build the operations image: `docker compose -f docker-compose.yml -f deploy/recovery.compose.yml --profile operations build recovery`. The PostgreSQL client major must match the production database major (the supplied image targets PostgreSQL 15). Qualify another major before changing it.
5. Provide `/etc/choukai/alerts.env` with `ALERT_WEBHOOK_URL` (HTTPS webhook accepting JSON) and `ALERT_RECIPIENT` (assigned on-call routing identity). Protect the file with mode `0600`. The receiver must accept `service`, `recipient`, `severity`, `occurred_at`, and `message`. Keep webhook tokens in that file, never in the checkout.
6. Install the three `deploy/choukai-backup.service`, `deploy/choukai-backup.timer`, and `deploy/choukai-alert@.service` files into `/etc/systemd/system/`. Adapt the checkout location if needed, reload systemd, and test `choukai-alert@qualification.service`. Confirm actual receipt with the operator; an HTTP success alone does not establish ownership.
7. Run `systemctl start choukai-backup.service` once, inspect `/var/lib/choukai/recovery/latest-backup.json`, and confirm the snapshot independently in the off-host repository. Only then enable `choukai-backup.timer` with `systemctl enable --now choukai-backup.timer`.

The timer runs twice daily with a 10-minute jitter and catches missed runs after startup. This provides retry margin for the 24-hour RPO requirement. Systemd prevents overlapping scheduled invocations; do not run manual backups concurrently. Monitor the timer and last-success report from a separate host so a powered-off server, broken scheduler, or failed alert hook cannot silently stop protection.

A backup exports one read-only repeatable-read PostgreSQL snapshot, uses it for both the custom-format dump and all-table row-count/content fingerprints, and verifies each floor's published release artifact against the `floor_release_pointers` / `space_adjudications` rows read from that same snapshot. This includes audit history, imports, versions, and immutable shop IDs. Secrets/business values stay in the encrypted archive, not in the status report. Plaintext staging is private container tmpfs and disappears with the one-shot container; reports alone persist. Increase the tmpfs size only after measuring the dump/repository cache requirement.

Only a successful upload and repository check can advance last-success evidence. Retention keeps the latest **30 sets per stable host/tag group**, regardless of changing staging paths; fewer than 30 sets is reported as `retention_qualified: false`, never as a passed release gate. Old snapshots are forgotten, but storage pruning is a separate operator maintenance task after repository checking and retention verification. Do not rotate host/project identifiers casually, reduce retention, or prune concurrently with backup/restore jobs.

### Isolated restore drill

- Provision a separate PostgreSQL 15 host with a database named exactly `choukai_restore_control` and a narrowly scoped `CREATEDB` account. Set `RECOVERY_CONTROL_URL` in a protected drill environment file. No existing database is a valid restore target; the tool always creates `choukai_restore_<uuid>` from `template0`. Never run a restore drill on the production database host with production superuser credentials.
- Choose an explicit full 64-character snapshot ID from the latest verified backup. `latest` is deliberately rejected. Start the drill clock before provisioning the recovery host if measuring full incident RTO; the script's shorter database-stage duration alone is not the end-to-end RTO.
- On the isolated recovery host, run the recovery image with that environment file, recovery secret mount, and a private persistent evidence mount. For example, after provisioning those paths:

```bash
docker run --rm --env-file /etc/choukai/drill.env \
  -e RESTIC_PASSWORD_FILE=/run/recovery/restic-password \
  -e RESTIC_CACHE_DIR=/tmp/restic-cache \
  --mount type=bind,src=/etc/choukai/recovery-secrets,dst=/run/recovery,readonly \
  --mount type=bind,src=/var/lib/choukai/recovery,dst=/evidence \
  choukai-recovery:qualified drill --snapshot "$SNAPSHOT_ID" \
  --work-dir /evidence --report /evidence/drill-unique.json
```

Tag the built/qualified operations image as `choukai-recovery:qualified` before transferring it. The isolated database hostname must be reachable from that container; the drill environment must not contain the production source URL. The archive can contain executable SQL, so restore only trusted, integrity-checked snapshots on the isolated host.

The drill reads/checks repository data, restores files to a new directory, validates checksums, runs `pg_restore --single-transaction --exit-on-error --no-owner --no-privileges`, then compares all tables and row fingerprints before reporting `database_verified`. Failed databases are retained for diagnosis; nothing is overwritten or automatically removed. Evidence excludes credentials. Protect restored files as production-sensitive material.

The report explicitly leaves `application_verified: false`. Finish the drill by deploying the recorded compatible API/proxy images against the new database and restored SVGs, checking migration compatibility and readiness, logging in through the UI, and reconciling business counts/UIDs/audits. Capture screenshots and measure total incident-to-usable-service time. Acceptance requires **RPO ≤24 hours and total RTO ≤4 hours**, not merely successful `pg_restore`. Obtain business/operator sign-off and retain the evidence off-host.

Rehearse application rollback on this restored copy. Retain additive schema changes if the previous application is compatible; reject incompatible rollback. For a real incident, reconcile every write after the recovery point and approve a controlled cutover. Never restore an old backup over ongoing production work. Host monitoring, alert delivery, off-host retention, restore timing, and browser validation must be exercised on the actual target infrastructure.

## 12. Runtime monitoring and operator qualification

The optional `monitor` service in `deploy/recovery.compose.yml` runs read-only checks and writes `/var/lib/choukai/monitor/latest-monitor.json`. It does not repair data, retry imports, remove events, or initialize a database. Missing configuration, permissions, telemetry, or evidence fails closed. A nonzero exit invokes the same assigned-operator alert hook as backup failures.

Before enabling the timer:

1. Copy `deploy/monitor.env.example` to `/etc/choukai/monitor.env`, owned by root with mode `0600`. Supply an explicit PostgreSQL URL and an approved database-size budget in bytes. Use a dedicated non-superuser with database `CONNECT`, schema `public` `USAGE`, `SELECT` on `import_batches`, `outbox_events`, and `event_cursors`, and membership in `pg_read_all_stats`. Do not give this role mutation, schema ownership, or backup/restore privileges. Without statistics permission, query monitoring fails instead of silently overlooking other sessions.
2. Create `/var/lib/choukai/monitor` with root ownership and mode `0700`. The Compose profile mounts API/database volumes read-only for telemetry and filesystem-capacity checks; backup evidence is read-only, and only monitor reports are writable. No Docker socket is mounted. Treat the operations image and host operator as trusted because volume mounts can expose sensitive files even though the monitor only reads log aggregates and filesystem capacity.
3. Build both operations services. Run `docker compose -f docker-compose.yml -f deploy/recovery.compose.yml --profile operations run --rm --no-deps monitor` once and inspect every gate. The readiness URL goes through Nginx to the API. A newly provisioned installation is intentionally unqualified until valid backups and at least 30 retained sets exist.
4. Install `deploy/choukai-monitor.service` and `deploy/choukai-monitor.timer` alongside the backup/alert units in `/etc/systemd/system/`. Run `systemctl daemon-reload`, then `systemctl enable --now choukai-monitor.timer`. The minute timer is persistent and the one-shot check has a 55-second deadline. Confirm `systemctl list-timers` and the service journal; do not enable on production before operator approval.

The current gates are explicit operational alert thresholds, not browser acceptance results:

| Gate | Failure condition |
|---|---|
| Readiness | HTTP failure, malformed response, non-ready status, or any failed readiness check |
| Database capacity | Database size exceeds the operator-approved byte budget |
| Database queries | Active query over 3 seconds or idle-in-transaction session over 30 seconds |
| Imports | Queued over 5 minutes, expired running claim, or failed/interrupted within the last 5 minutes; missing required job timestamps also fail |
| Events | Replay cursor/count mismatch, orphan/out-of-range event, event older than 7 days + 2 hours, or over 300,000 retained events |
| Disk capacity | Any configured API/database/evidence filesystem has under 2 GiB or under 15% free |
| Request telemetry | No sample in 5 minutes, malformed complete records, unavailable logs, or timestamps more than 5 seconds in the future |
| Request errors/latency | Any HTTP 5xx or request over 3 seconds in the 5-minute window |
| Backup freshness/retention | Missing verified report, backup snapshot older than 24 hours/in the future, or fewer than 30 retained sets |

Request telemetry contains UTC timestamp, route **template**, status, duration, and stream flag only. It never records raw URL parameters, queries, credentials, bodies, or exception messages. Three rotating files are bounded to approximately 15 MiB total under the API data volume's `operations/` directory. Ordinary durations include response sending; SSE measures only connection handshake, not the lifetime of a healthy stream. The monitor computes a nearest-rank P95 internally, and reports only named boolean gates. This is not proof of committed-update-to-redraw or initial-display P95. Retained outbox count measures retention pressure/replay integrity, not individual browser acknowledgments.

On an isolated qualification deployment, exercise actual readiness loss, a controlled slow/failed request, expired job claims, stale backup evidence, and a low configured capacity budget; verify the corresponding gate, nonzero service result, delivered alert, recipient acknowledgment, and recovery to healthy. Do not inject these failures into production. Archive results and timestamps off-host. Monitor the timer/report freshness independently: an external host must alert if `checked_at` is older than 3 minutes, the public readiness URL is unreachable, or this server stops sending health evidence. An in-host timer cannot report power loss or a dead Docker daemon by itself. Configure host filesystem/inode, CPU/memory, Docker logging, and network monitoring through the company's infrastructure monitoring platform as well.

The operational gates do not replace the release requirements: 50 simultaneous real browsers, initial display and committed-update-to-redraw P95 ≤3 seconds on 97- and 194-shop qualification datasets; desktop/phone/tablet on company Wi-Fi; restart/suspend/disconnect/reconnect; clean restore with RPO ≤24 hours and total RTO ≤4 hours; operator, business, and security approval.

## 13. 目录索引

```
docker-compose.yml            # 三服务编排（仓库根）
.env.example                  # 环境变量模板
.dockerignore                 # 后端构建上下文过滤
app/backend/Dockerfile        # API 镜像
app/backend/docker-entrypoint.sh
app/frontend/Dockerfile       # 前端构建 + nginx 镜像
app/frontend/nginx.conf       # SPA + /api 反代
app/backend/app/bootstrap_release.py    # 上线前发布版转录（幂等，过发布闸）
app/backend/seed/seed.py      # 建库种子
```
