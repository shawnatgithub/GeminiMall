# 平面图刷新身份层与刷新包底座 实施计划（Plan 1 / 4）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让"上传刷新包 → 逐分区人工裁决 → confirmed → published"成为一条真实可用、可回归的闭环，并把发布版 SVG 的图形身份从管线流水号改为由 `space_uid` 派生。

**Architecture:** 管线侧只在 `--dry-run` 沙箱末尾多产出一份 `revision.json` 清单与 zip，不参与任何逻辑判断；平台侧新增 4 张表承载"刷新包 = 不可变 revision + 每层生效指针"，身份绑定关系全部落在 `space_adjudications`（人工裁决结果）而非任何几何匹配；发布构建改为按裁决表注入身份，元素 id 由 uid 派生。读路径（`/api/map/svg/{floor}`、readiness）改为按指针取文件，L1/B1 用 bootstrap 命令把现状转成已发布 revision，使切换当场是 no-op。

**Tech Stack:** Python 3.12 / FastAPI / SQLAlchemy 2.x（`Mapped` + `mapped_column`）/ Alembic / shapely 2.x / pytest；前端 Vue 3 + Pinia + vitest（本计划只改楼层常量与其直接衍生的 store getter / 两处展示分支）。

**Spec:** [docs/superpowers/specs/2026-11-22-plan-refresh-shop-code-adjudication-design.md](../specs/2026-11-22-plan-refresh-shop-code-adjudication-design.md) —— 11 条已确认决策、§1 身份模型、§1.2 拆铺子序号、§2 刷新包与状态机、§5 校验闸与硬编码解除。**本计划实现工包 1、2、4 及其可验收所必需的 API 面**；工包 3（基准版与调改差异）、5（确认页面）、6（导入主键改 uid + 面积重算）、7（登录提醒 + 批量编排）、8（六层首次建库 + 全量重供）各成后续计划。

## 为什么拆成 4 份计划

spec §8 的 8 个工作包横跨管线脚本、数据库、发布构建、前端页面、运营建库。写成一份计划会得到一份"任何单步都无法独立验收"的巨型文档。切分依据是依赖顺序：

| 计划 | 工包 | 独立交付物 |
| --- | --- | --- |
| **Plan 1（本文）** | 1 + 2 + 4 + 裁决 API | 上传包→裁决→confirm→publish 闭环；发布版 id 由 uid 派生；硬编码解除 |
| Plan 2 | 3 | 红线图基准版 + 调改差异快照（只依赖不可变 revision） |
| Plan 3 | 5 + 6 + 7 | 确认页面、导入主键改 uid、面积与条件重算、登录提醒、批量编排 |
| Plan 4 | 8 | 六层首次建库 + 全量主数据重供 + seed 空间数据彻底退出 + 业务验收 |

## spec 对照：§5 硬编码表与 §7 十二条测试落在哪

执行者与评审者拿这张表验收：spec 的每一条要么落在本计划的某个任务，要么写明落在哪份后续计划。**没有任何一条是以「以后再说」的形式留白的。**

**§5 硬编码解除表（5 行）**

| spec §5 行 | 落在 | 本计划的实际边界 |
| --- | --- | --- |
| `readiness.py#L22` `!= 97` / `{L1,B1}` | Task 11 | 全量换为指针链对账，不写任何数量与楼层字面量 |
| `mapstate.py#L105` `floor not in ("L1","B1")` | Task 11 | 改查 `floor_release_pointers`，用户输入不进文件路径 |
| `seed.py#L136-L139` `count==0` + `assert 97` | Task 13（部分）+ Plan 4 | 本计划只去 `97` 字面量并把楼层元组命名为 `SEED_SPACE_FLOORS`；`load_spaces()` 保留，因为 Task 10 的 bootstrap 还要从 `svg_element_id` 抄首次序列号。“空间数据一律走 revision”是 Plan 4（工包 8）的活 |
| 前端 FLOORS 列表 | Task 13 | 放开到 `L1-L5 + B1`（L6 按实测排除） |
| `run_level.py#L98` `--dxf` 一次一层 | Task 1 | spec 明确要求**保持不动**；批量编排在 Plan 3 |

**§5 五条闸**：闸 1（清单 hash 与包内实算一致、`data-source` 与 DXF 名一致）→ Task 4；闸 2（零悬挂 + 每个 uid 至多被一个 serial 认领）→ Task 2 的 `uq_adj_uid` 与 Task 8 的 confirm 校验互为备份；闸 3（`data-space-uid` 非空且与 id 派生一致 + 保留 `element_budget`/`size_budget`/`text_whitelist`）→ Task 5；闸 4（逐铺 `area_drawn_m2`/`area_m2` ±5%，PRD §7.5）→ Task 5 的 `AREA_TOLERANCE` 与 `area_reconciled` 闸；闸 5（发布写审计 `source=pipeline` 并记 `revision_id`）→ Task 9。

**§7 十二条测试**

| 条 | 内容 | 落在 |
| --- | --- | --- |
| 1 | 静默错配回归（serial 重排、分区数相同） | Task 4（几何 hash）+ Task 5（`test_release_build.py` 的静默错配用例，spec §7.1） |
| 2 | 状态机：uploaded 不切指针 / confirmed 零悬挂 / abandoned 不影响线上 / 并发第二包被资源锁拒 | Task 6、8、9 |
| 3 | 包去重闸：同几何二次上传拒收 | Task 6（`load_package(current_geom_hashes=…)`） |
| 4 | 人工判定完整性：漏一个多边形 / 一个 uid 被两个 serial 认领 | Task 8 |
| 5 | 基准与调改 | 本计划只建 `floor_baselines` 表并在首次 confirm 自动落基准行（Task 2 + Task 8）；差异快照与“几何一致不得生成调改候选”在 **Plan 2** |
| 6 | 主数据：新建不继承 / 未落图不自动归档 / 导入主键改 uid | 未落图不自动归档在 Task 8；导入主键与节点继承在 **Plan 3** |
| 7 | 拆铺子序号三个入口 | 平台侧两条正则与大小写不敏感唯一性在 Task 3；裁决页入口在 **Plan 3** |
| 8 | 面积重算后条件实例换档 | **Plan 3** |
| 9 | 引导式沿走廊走 | **Plan 3** |
| 10 | 端到端首次建库：L2–L5 上传→裁决→发布；`/api/map/svg/{floor}` id 全为 `space-{uid}`、serial 在 `data-zone-serial` | Task 6–9 的 API 用例 + Task 11 的 `test_map_svg_is_served_from_the_pointer` |
| 11 | 全量重供（空库→首次发布→带 uid 模板导出→回导） | **Plan 4** |
| 12 | L1 逐字节基线在 id 改写后重排（需用户授权） | Task 12 取舍 5 —— 本计划不重排基线，而是把那份基线产物从仓库移除 |

## Global Constraints

每个任务的隐含要求都包含本节，任务内不再重复。

- **依赖红线**：平台后端**不得**引入 `ezdxf`（决策 2）。`app/backend/requirements.txt` 现有 11 条依赖即全集；几何解析复用 `shapely>=2.0` + 已有的 `parse_path`。
- **部署形态不变**：docker-compose 仍为 db / api / proxy 三服务（PRD §10.1）。新落盘目录只用 `CHOUKAI_DATA_DIR`（容器内 `/srv/app/backend/data`，即 `api_data` 具名 volume，已被 `choukai-backup.service` 覆盖）。
- **新落盘产物一律不入库**：刷新包与发布产物落在 `config.DATA_DIR / "revisions" / …`，开发态即 `app/backend/data/revisions/`；管线侧 `output/_drift/{楼层}_refresh.zip`。两个路径都已被现有忽略规则覆盖不到（`output/` 与 `app/backend/data/` 本身**是** tracked 的，实测 `git ls-files output` = 266 件），因此 Task 1 必须同时往 `.gitignore` 加两条（见 Task 1 Step 4），Task 6 加 `app/backend/data/revisions/`。否则开发者跑一次管线就会看到一堆待提交二进制。
- **数据库双方言**：同一份代码要跑 SQLite（开发默认）与 PostgreSQL 15+（生产与 CI matrix）。禁止方言专有 SQL；`JSON` 列、`func.lower()`、`IN` 子查询可用，`ARRAY`/`LATERAL`/`ON CONFLICT DO UPDATE` 不可用。
- **CI 只收后端测试**：[.github/workflows/reliability.yml#L47](file:///d:/Codex/ChoukaiManager/.github/workflows/reliability.yml#L47) 仅执行 `python -m pytest app/backend/tests -q`。仓库根 `scripts/test_*.py` 是人工独立脚本、**不进 CI**；因此管线侧新逻辑的测试一律放在 `app/backend/tests/` 内并用 `sys.path.insert(0, str(ROOT / "scripts"))` 导入（本计划所有新测试都遵守此规则）。
- **测试库共享**：[conftest.py#L40-L49](file:///d:/Codex/ChoukaiManager/app/backend/tests/conftest.py#L40) 在 session 级种子一次，**全部 296 个后端测试共用同一个库**；[test_codes.py#L56](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_codes.py#L56) 断言 `status=='active'` 且 `svg_element_id` 不含 `TEST` 的空间**恰好 97 个**。任何新测试若创建空间、revision、指针，**必须**用 Task 6 提供的 `rev_env` fixture 在 teardown 清干净，否则会红一条与本任务无关的老测试。
- **状态字段拼写为权威**：`outcome ∈ adopted_suggestion | manual_code | new_space | not_on_plan`；`status ∈ uploaded | adjudicating | confirmed | published | superseded | abandoned`。spec §1 用连字符书写（`adopted-suggestion`），本计划统一为下划线并在代码注释里注明对应关系——文档与代码不一致时以代码为准，因为它是机器校验的值。
- **提交规范**：沿用仓库既有 ai-git-version-control 约定 —— 标题 `<type>(<scope>): <summary>`（type ∈ feat/fix/docs/test/chore，scope 例：`pipeline`/`release`/`api`/`migration`），正文一行说明"为什么"，尾部四个 trailer 必填：
  ```
  Agent-Task: <本轮用户授权的任务>
  Agent-Model: qoder-agent
  Agent-Decision: <影响行为的取舍与理由>
  Agent-Limitation: <未覆盖的边界>
  ```
  下文各任务的 Commit 步骤里，有的写了完整正文（Task 1、11、12、13），有的只写了标着「正文要点」的 `Agent-Decision` / `Agent-Limitation` 两条 —— **两种都必须补齐四条**：`Agent-Task` 填 `平面图刷新与店铺编号确认实施计划 Plan 1 Task <N>`，`Agent-Model` 填 `qoder-agent`，其余两条正文原样抄。缺 trailer 的提交在本仓库视为不合格。
  Windows PowerShell 下**一律用 `git commit -F <文件>`**（消息写到 `.qualification/_git_msgs/`，该目录已在 [.gitignore#L13](file:///d:/Codex/ChoukaiManager/.gitignore#L13) 忽略），不要把 git 调用与管道、`Remove-Item` 串在同一条语句里——管道会让 git 间歇性"拒绝访问"而**静默不提交**。每个 Commit 步骤之后必须独立跑一次 `git log --oneline -1` 与 `git status --porcelain` 验证。
- **分支**：只在 `agent/commercial-reliability-upgrade` 上工作，绝不直接提交到 main。
- **每个任务的收尾判据**：`python -m pytest app/backend/tests -q` 全绿（当前基线 296 passed / 6 skipped），且 `python scripts/test_label_filter.py`、`python scripts/test_l1_regression.py` 不因本任务变红。

## File Structure

本计划创建或修改的每个文件都只有一个职责。

**创建**

| 文件 | 职责 |
| --- | --- |
| `scripts/revision_manifest.py` | 管线侧唯一产物：读沙箱目录 → 出 `revision.json` 清单 → 打成 zip。不含任何平台判断 |
| `app/backend/app/code_contract.py` | 编号格式契约的**唯一事实源**（今天同一对正则在 4 处各抄一份，是 §1.2 冲突的根因） |
| `app/backend/app/svg_primitives.py` | 从 `build_release_svg.py` 原样搬出的 SVG 解析/清理原语（`parse_path` / `poly_from_path` / `clean_element` / `safe_parse`），供新构建器与旧脚本共用，避免循环导入 |
| `app/backend/app/release_build.py` | 纯函数式发布构建：源 SVG + 身份表 → 发布版 SVG + 闸报告。不碰数据库 |
| `app/backend/app/revision_package.py` | 刷新包读取：zip 安全解包、清单核验、内容寻址 `revision_id`、几何 hash 集合、分区与建议清单解析 |
| `app/backend/app/releases.py` | 刷新包/发布产物的落盘布局 + 每层生效指针的唯一读写处（Task 6） |
| `app/backend/app/adjudication.py` | serial↔uid 人工裁决的读写与 confirm 闸（Task 7/8）：分区视图、裁决批量写入、零悬挂校验；Task 9 追加发布身份表 `publish_identity` |
| `app/backend/app/plan_publish.py` | 发布编排（Task 9）：底图落盘 → 调纯函数构建 → 判闸 → 换指针。全计划里唯一碰发布产物磁盘的模块 |
| `app/backend/app/routers/revisions.py` | 刷新流程 REST 面：上传 / 列表 / 分区读取 / 裁决写入 / confirm / publish / abandon |
| `app/backend/app/bootstrap_release.py` | 一次性把某层"当前 DB 空间 + 现成 coded SVG"转成已发布 revision + 指针（L1/B1 上线用） |
| `app/backend/migrations/versions/0004_plan_revisions.py` | 4 张新表的 additive 迁移 |
| `app/backend/tests/refresh_fixture.py` | 测试工具（不以 `test_` 开头，故 pytest 不收集）：造合成刷新包（Task 4）+ `rev_env` 清理夹具（Task 6）——但 `rev_env` 本体落在 `app/backend/tests/conftest.py`，见 Task 6 Step 3 |
| `app/backend/tests/test_revision_manifest.py` | Task 1 |
| `app/backend/tests/test_code_contract.py` | Task 3（Task 12 删掉其中引用 `scripts/build_release_svg.py` 的那条用例） |
| `app/backend/tests/test_revision_package.py` | Task 4 |
| `app/backend/tests/test_release_build.py` | Task 5 |
| `app/backend/tests/test_revisions_api.py` | Task 6–9、11（上传 / 裁决 / confirm / publish / 读路径全在此，一个流程一个文件） |
| `app/backend/tests/test_bootstrap_release.py` | Task 10 |
| `app/backend/tests/test_release_retirement.py` | Task 12：退役判据 —— 固定发布目录、旧构建脚本、`RELEASE_SVG_DIR` / `CHOUKAI_RELEASE_DIR` 都不得再有任何引用 |
| `app/frontend/src/utils/states.test.js` | Task 13：`FLOORS` 的产品边界 |
| `app/frontend/src/stores/map.test.js` | Task 13：`svgPending` 真值表 + 底图缺失不打断楼层切换 |

**修改**

| 文件 | 改什么 |
| --- | --- |
| `scripts/run_level.py` | `--dry-run` 分支末尾挂钩打包（不改动任何既有步骤） |
| `app/backend/app/models.py` | 追加 `PlanRevision` / `SpaceAdjudication` / `FloorReleasePointer` / `FloorBaseline` |
| `app/backend/app/migrate.py` | `HEAD = "0004"` |
| `app/backend/tests/test_migrations.py` | 版本号断言 0003→0004 + 新表存在断言 |
| `app/backend/app/routers/spaces.py` | 正则改从 `code_contract` 导入；`space_code` 唯一性改大小写不敏感 |
| `app/backend/Dockerfile` | 补 `COPY scripts/display_text.py`（Task 9：`release_build` 进 API 进程后镜像内必须能导入白名单口径）；删 `ENV CHOUKAI_RELEASE_DIR`（Task 12） |
| `docker-compose.yml` | 删 api 服务的 `CHOUKAI_RELEASE_DIR`（Task 12：发布产物在数据卷内的 `revisions/` 下，不再有独立发布目录变量） |
| `app/backend/app/config.py` | 删除 `RELEASE_SVG_DIR`（Task 12 退役固定发布目录） |
| `app/backend/app/svg_primitives.py` | Task 4 建、Task 5 补全（见"创建"表） |
| `app/backend/scripts/build_release_svg.py` | 原语移出（Task 4/5）；**Task 12 整文件删除**，由 `release_build` + bootstrap 取代 |
| `app/backend/scripts/recovery.py` | 备份包的发布版身份校验改按 `floor_release_pointers`（Task 12） |
| `app/backend/tests/conftest.py` | 追加 `rev_env` 夹具（Task 6）：session 级共享库里唯一允许创建 revision/指针的出口，teardown 必须清干净 |
| `app/backend/tests/test_recovery_tools.py` | 备份夹具改为指针 + `revisions/{floor}/{rid}/` 布局（Task 12） |
| `app/backend/tests/test_process_restart.py` | 去掉 `CHOUKAI_RELEASE_DIR`（Task 12） |
| `deploy/recovery.compose.yml` | `RECOVERY_RELEASE_DIR` 指向 `revisions`（Task 12） |
| `deploy/README.md` | 启动步骤 2/3、环境表与卷说明改为 revision/指针口径（Task 12） |
| `svg/release/*_release.svg`、`output/_release/*.json` | `git rm` —— 固定目录产物由 `revisions/` 取代（Task 12） |
| `app/backend/.gitignore` 所在仓库根 `.gitignore` | 忽略刷新包与发布产物落盘目录（Task 1、Task 6） |
| `app/backend/app/readiness.py` | `release_matches` 改按指针，去掉 `97` 与 `{L1,B1}`（Task 11） |
| `app/backend/app/routers/mapstate.py` | `/api/map/svg/{floor}` 按指针读文件 |
| `app/backend/app/main.py` | 注册 `revisions.router` |
| `app/backend/tests/test_readiness.py` | `ready_release` 夹具改为指针 + 已发布 revision；legacy 脚本用例改指 bootstrap |
| `app/backend/tests/test_database_safety.py` | 身份断言改 `space-{uid}` |
| `app/backend/tests/qualification_server.py` | 由 `build_floor` 改调 bootstrap/publish |
| `app/backend/docker-entrypoint.sh` | 第 2 步由构建脚本改为 bootstrap（缺指针时补齐，幂等） |
| `app/frontend/src/utils/states.js` | `FLOORS` 放开到 `L1/L2/L3/L4/L5/B1`（Task 13） |
| `app/frontend/src/stores/map.js` | 新增 `svgPending` getter；`init` / `setFloor` 不再因底图缺失而 reject（Task 13） |
| `app/frontend/src/components/workspace/MapCanvas.vue` | 待发布 overlay 分支，排在通用 error 分支之前（Task 13） |
| `app/frontend/src/views/AdminView.vue` | 默认楼层下拉改由 `FLOORS` 生成，空值项文案归一（Task 13） |
| `app/frontend/src/views/AdminView.test.js` | 新增一条楼层下拉用例（Task 13） |
| `app/backend/seed/seed.py` | 去掉 `== 97` 字面量；提出 `SEED_SPACE_FLOORS`；`svg_element_id` 语义注明（Task 13） |

---

### Task 1: 刷新包清单与打包（管线侧）

**Files:**
- Create: `scripts/revision_manifest.py`
- Modify: `scripts/run_level.py`（`--dry-run` 分支，现有 [L176-L182](file:///d:/Codex/ChoukaiManager/scripts/run_level.py#L176-L182) 漂移报告之后）
- Modify: `.gitignore`（忽略出包产物）
- Test: `app/backend/tests/test_revision_manifest.py`

**Interfaces:**
- Consumes：`run_level.py --dry-run` 已产出的沙箱 `output/_drift/{楼层}/`（实测内容：`{楼层}_base.svg`、`convert_report.json`、`zones_mapping.csv`、`mapping/` 4 件、`1_probe.txt … 5_drift.txt`）
- Produces：
  - `PACKAGE_SCHEMA: str = "choukai-refresh-package/1"`
  - `sha256_file(path: Path) -> str`（64 位小写 hex）
  - `build_manifest(level: str, sandbox: Path, *, dxf: Path, drawn_date: str = "", packaged_by: str = "") -> dict`
  - `write_package(level: str, sandbox: Path, manifest: dict, out: Path) -> Path`
  - 清单结构（Task 4 按此核验，字段名不得偏移）：
    ```python
    {"schema": PACKAGE_SCHEMA, "floor": "L4", "source_dxf": "AX-QL-4F-area_t3.dxf",
     "drawn_date": "2026-07-13", "packaged_by": "Panda", "code_rule": "NL",
     "zone_count": 27, "files": {"L4_base.svg": "<sha256>", "convert_report.json": "<sha256>", ...}}
    ```

- [ ] **Step 1: 写失败测试**

创建 `app/backend/tests/test_revision_manifest.py`：

```python
# -*- coding: utf-8 -*-
"""刷新包清单与打包（spec §2）。管线侧只做清单, 不做任何平台判断。"""
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

import pytest                           # noqa: E402
import revision_manifest as rm          # noqa: E402


@pytest.fixture
def sandbox(tmp_path):
    """按 output/_drift/L4 的真实布局铺一个最小沙箱。"""
    d = tmp_path / "_drift" / "L4"
    (d / "mapping").mkdir(parents=True)
    (d / "L4_base.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"><g id="layer-zones">'
        '<path id="L4-ZONE-01" class="space" d="M0 0 L10 0 L10 10 Z"/>'
        '<path id="L4-ZONE-02" class="space" d="M20 0 L30 0 L30 10 Z"/></g></svg>',
        encoding="utf-8")
    (d / "convert_report.json").write_text(json.dumps(
        {"source": "CADFiles/x/AX-QL-4F-area_t3.dxf", "zones": 2}), encoding="utf-8")
    (d / "zones_mapping.csv").write_text("svg_element_id,cx_m\n", encoding="utf-8-sig")
    (d / "mapping" / "L4_shop_mapping.csv").write_text("最终招商编号\n", encoding="utf-8-sig")
    (d / "mapping" / "L4_spaces.csv").write_text("space_code\n", encoding="utf-8-sig")
    (d / "mapping" / "L4_base_coded.svg").write_text("<svg/>", encoding="utf-8")
    (d / "mapping" / "shop_codes_preview.html").write_text("<html/>", encoding="utf-8")
    for name in ("1_probe.txt", "2_convert.log", "3_codes.log", "4_check.txt"):
        (d / name).write_text("evidence", encoding="utf-8")
    return d, tmp_path / "AX-QL-4F-area_t3.dxf"


def test_manifest_lists_every_payload_with_real_hash(sandbox):
    d, dxf = sandbox
    d.write_bytes(b"")            # DXF 不上传, 只取文件名与 sha256
    man = rm.build_manifest("L4", d, dxf=dxf, packaged_by="Panda")
    assert man["schema"] == "choukai-refresh-package/1"
    assert man["floor"] == "L4"
    assert man["source_dxf"] == "AX-QL-4F-area_t3.dxf"
    assert man["packaged_by"] == "Panda"
    assert man["zone_count"] == 2
    assert man["dxf_sha256"] == "d8c2b12ba6323cbb0f6934400de722a5d4b7a239ba4dc9f2b2f81dad24d4d995"
    assert man["files"]["L4_base.svg"] == rm.sha256_file(d / "L4_base.svg")
    assert man["files"]["mapping/L4_shop_mapping.csv"] == rm.sha256_file(d / "mapping" / "L4_shop_mapping.csv")
    assert "revision.json" not in man["files"]          # 清单不哈希自己, 否则自指
    assert set(man["files"]) == set(rm.PACKAGE_FILES)


def test_manifest_reports_missing_required_file(sandbox):
    d, dxf = sandbox
    (d / "zones_mapping.csv").unlink()
    with pytest.raises(ValueError, match="zones_mapping.csv"):
        rm.build_manifest("L4", d, dxf=dxf)


def test_zone_count_comes_from_svg_not_from_report(sandbox):
    d, dxf = sandbox
    (d / "convert_report.json").write_text('{"zones": 999}', encoding="utf-8")
    assert rm.build_manifest("L4", d, dxf=dxf)["zone_count"] == 2


def test_write_package_puts_manifest_at_root(sandbox):
    d, dxf = sandbox
    man = rm.build_manifest("L4", d, dxf=dxf, packaged_by="Panda")
    zip_path = rm.write_package("L4", d, man, d.parent / "L4_refresh.zip")
    with zipfile.ZipFile(zip_path) as z:
        names = set(z.namelist())
        assert names == set(rm.PACKAGE_FILES) | {"revision.json"}
        assert json.loads(z.read("revision.json"))["floor"] == "L4"
        assert z.testzip() is None
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest app/backend/tests/test_revision_manifest.py -q`
Expected: `ModuleNotFoundError: No module named 'revision_manifest'`（收集期即失败，符合预期——模块不存在）

- [ ] **Step 3: 写最小实现**

创建 `scripts/revision_manifest.py`：

```python
# -*- coding: utf-8 -*-
"""刷新包清单 (revision.json) 与打包。

管线侧唯一的新增职责: 把 run_level.py --dry-run 的沙箱变成一份可核验、可幂等
上传的包。本模块不做任何平台判断, 不读写数据库 —— 身份与编号的确权在平台侧
(spec 决策 1: 几何身份 100% 人工裁决)。

用法:
    python scripts/revision_manifest.py --level L4 --sandbox output/_drift/L4 \
        --dxf CADFiles/.../AX-QL-4F-area_t3.dxf --drawn-date 2026-07-13

清单里 files 的键用 "/" 分隔的包内相对路径 —— 后端 Task 4 按同一套键重算 hash
并据此派生内容寻址 revision_id, 所以这里的写法就是双端的契约。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from level_config import ROOT, config  # noqa: E402

PACKAGE_SCHEMA = "choukai-refresh-package/1"
# 沙箱里必须进包的件 (缺失即拒绝出包, 宁可不上传也不要传半个包)
REQUIRED = ("convert_report.json", "zones_mapping.csv")
LOGS = ("1_probe.txt", "2_convert.log", "3_codes.log", "4_check.txt", "5_drift.txt")
MANIFEST = "revision.json"
ZONE_ID_RX = re.compile(r'id="([A-Z]\d-ZONE-\d+)"')


def package_files(level: str) -> tuple[str, ...]:
    """包内固定成员清单: 底图 + 证据 + mapping 四件。"""
    return ((f"{level}_base.svg", "convert_report.json", "zones_mapping.csv")
            + tuple(f"mapping/{level}_shop_mapping.csv", )
            + tuple(f"mapping/{level}_spaces.csv", f"mapping/{level}_base_coded.svg",
                    "mapping/shop_codes_preview.html")
            + LOGS)


PACKAGE_FILES = package_files("L4")   # 供测试与文档引用; 实际按楼层取


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def zone_count(svg_path: Path) -> int:
    """分区数取自底图本体 —— convert_report 的计数在不同版本里字段名不稳定。"""
    return len(set(ZONE_ID_RX.findall(svg_path.read_text(encoding="utf-8", errors="replace"))))


def build_manifest(level: str, sandbox: Path, *, dxf: Path, drawn_date: str = "",
                   packaged_by: str = "") -> dict:
    sandbox = Path(sandbox)
    names = package_files(level)
    missing = [n for n in REQUIRED if not (sandbox / n).is_file()]
    if f"{level}_base.svg" not in [p.name for p in sandbox.glob(f"{level}_base.svg")]:
        missing.append(f"{level}_base.svg")
    if missing:
        raise ValueError(f"刷新包缺少必需文件: {', '.join(missing)} (沙箱 {sandbox})")
    files = {}
    for name in names:
        path = sandbox / name
        if path.is_file():
            files[name] = sha256_file(path)
    files.pop(MANIFEST, None)
    report = json.loads((sandbox / "convert_report.json").read_text(encoding="utf-8"))
    return {
        "schema": PACKAGE_SCHEMA,
        "floor": level,
        "source_dxf": Path(dxf).name,
        "dxf_sha256": sha256_file(Path(dxf)) if Path(dxf).is_file() else "",
        "drawn_date": drawn_date or date.today().isoformat(),
        "packaged_by": packaged_by,
        "code_rule": config(level)["code_rule"],
        "report_source": report.get("source", ""),
        "zone_count": zone_count(sandbox / f"{level}_base.svg"),
        "files": files,
    }


def write_package(level: str, sandbox: Path, manifest: dict, out: Path) -> Path:
    """zip 内不含 zip 自己, 也不含清单以外的多余件 —— 避免 revision_id 随目录残留漂移。"""
    sandbox = Path(sandbox)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=1))
        for name in sorted(manifest["files"]):
            src = sandbox / name
            if src.is_file():
                z.write(src, name)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="把 --dry-run 沙箱打成可上传的刷新包")
    ap.add_argument("-l", "--level", required=True)
    ap.add_argument("--sandbox", type=Path, required=True)
    ap.add_argument("--dxf", type=Path, required=True)
    ap.add_argument("--drawn-date", default="")
    ap.add_argument("--packaged-by", default="")
    ap.add_argument("-o", "--out", type=Path, default=None,
                    help="zip 输出路径, 默认 output/_drift/{楼层}_refresh.zip")
    ns = ap.parse_args(argv)
    man = build_manifest(ns.level, ns.sandbox, dxf=ns.dxf, drawn_date=ns.drawn_date,
                         packaged_by=ns.packaged_by)
    out = ns.out or ROOT / "output" / "_drift" / f"{ns.level}_refresh.zip"
    path = write_package(ns.level, ns.sandbox, man, out)
    print(json.dumps({"package": str(path.relative_to(ROOT)), "revision_files": len(man["files"]),
                      "zone_count": man["zone_count"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

`test_write_package_puts_manifest_at_root` 断言 `names == set(PACKAGE_FILES) | {"revision.json"}`：`PACKAGE_FILES` 是 `package_files("L4")` 的常量视图，测试夹具也正好只铺 L4，因此两边集合相等（`5_drift.txt` 不在夹具里，故 `write_package` 只写 `manifest["files"]` 中实际存在的件——已在实现里用 `is_file()` 保证）。

- [ ] **Step 4: 让 run_level.py 在试跑末尾自动出包**

修改 [scripts/run_level.py](file:///d:/Codex/ChoukaiManager/scripts/run_level.py#L176-L182)，把现有漂移报告块改为：

```python
        if ns.dry_run and dmap.exists():
            codes["drift"] = run("drift", ["drift_report.py", "--level", lvl,
                                          "--new", str(dmap)], ev / LOG_NAME["drift"])
            for line in (ev / LOG_NAME["drift"]).read_text(encoding="utf-8").splitlines():
                if line.startswith("分区/行数") or line.startswith("小结"):
                    print(f"  {line.strip()}")
        if ns.dry_run:
            # 出刷新包: 上传平台的唯一入口 (spec 决策 2 —— 平台不装 ezdxf, DXF 不上传)
            import revision_manifest
            man = revision_manifest.build_manifest(lvl, drift, dxf=cfg["dxf"],
                                                   packaged_by=getpass.getuser())
            pkg = revision_manifest.write_package(
                lvl, drift, man, ROOT / "output" / "_drift" / f"{lvl}_refresh.zip")
            print(f"  [刷新包] {pkg.relative_to(ROOT)}  {man['zone_count']} 分区  "
                  f"{len(man['files'])} 件  源图 {man['source_dxf']}")
        table.append((lvl, codes))
```

并在文件头 import 区（[L31-L36](file:///d:/Codex/ChoukaiManager/scripts/run_level.py#L31-L36)）加一行 `import getpass`（放在 `import argparse` 之后，保持字母序）。同文件 `sys.path.insert(0, ...)` 已在 [L38](file:///d:/Codex/ChoukaiManager/scripts/run_level.py#L38)，故 `import revision_manifest` 可直接解析。

`.gitignore` 末尾追加（`output/` 整目录是 tracked 的，不加就会每次试跑都多一个待提交 zip）：

```gitignore
# 刷新包产物（上传平台的中间件，不入版本库；包内各件已由 output/_drift 现有快照覆盖）
output/_drift/*_refresh.zip
```

- [ ] **Step 5: 跑测试并真实出一次包验证**

Run: `python -m pytest app/backend/tests/test_revision_manifest.py -q`
Expected: PASS（4 passed）

Run: `python -m pytest app/backend/tests -q`
Expected: 296 passed, 6 skipped（新增 4 个 → 300 passed）

Run: `python scripts/run_level.py --level L4 --dry-run`
Expected: 末尾出现 `[刷新包] output/_drift/L4_refresh.zip  27 分区  12 件  源图 AX-QL-4F-area_t3.dxf`；`output/_drift/` 与既有 `_drift` 证据目录之外**没有**任何文件变化（`--dry-run` 仍不碰 `data/` 与项目根）

- [ ] **Step 6: 提交**

```bash
git add scripts/revision_manifest.py scripts/run_level.py .gitignore app/backend/tests/test_revision_manifest.py
git commit -F .qualification/_git_msgs/p1t1_manifest.txt
```

提交信息正文：

```
feat(pipeline): emit revision manifest and refresh package from dry-run sandbox

出包只产清单不做判断: 平台侧身份来自人工裁决 (spec 决策 1), 管线侧任何"顺手带上"
的身份字段都会重演 svg_element_id 静默错配。

Agent-Task: 实现平面图刷新流程的刷新包底座 (Plan 1 Task 1)
Agent-Model: qoder-agent
Agent-Decision: 分区数取自 {楼层}_base.svg 的 id 而非 convert_report.json, 因为后者字段名随版本漂移; 清单不哈希 revision.json 自身, 否则内容寻址自指
Agent-Limitation: 仅 --dry-run 出包; 正式 --publish 路径不需要包, 未覆盖
```

独立验证：`git log --oneline -1` 应显示新提交，`git status --porcelain` 应为空。

---

### Task 2: 身份层数据模型与迁移 0004

**Files:**
- Create: `app/backend/migrations/versions/0004_plan_revisions.py`
- Modify: `app/backend/app/models.py`（追加到文件末尾，现有 [L316-L324](file:///d:/Codex/ChoukaiManager/app/backend/app/models.py#L316-L324) `ImportRowError` 之后）
- Modify: `app/backend/app/migrate.py:11`（`HEAD = "0003"` → `"0004"`）
- Modify: `app/backend/tests/test_migrations.py:52-56`
- Test: `app/backend/tests/test_migrations.py`（就地改）

**Interfaces:**
- Consumes：`CommonMixin`（`project_id`/`version`/`created_at`/`updated_at`/`updated_by` + `version_id_col`）、`Base`、既有 `Space.space_uid`（`String(36)` PK）
- Produces（后续任务全部按这些名字与列名引用，不可偏移）：
  - `PlanRevision.revision_id: str`（`String(16)` PK，内容寻址 sha256 前 16 位）、`.floor`、`.status`、`.source_dxf`、`.dxf_sha256`、`.drawn_date`、`.packaged_by`、`.zone_count`、`.geom_hashes: list`、`.files: dict`、`.package_path`、`.confirmed_at`、`.published_at`
  - `SpaceAdjudication.revision_id`、`.zone_serial`、`.space_uid`（可空）、`.cad_code`、`.outcome`、`.proposed_space_code`、`.proposed_leasing_code`、`.adjudicated_by`、`.adjudicated_at`
  - `FloorReleasePointer.project_id`+`.floor`（复合 PK）、`.revision_id`、`.artifact_path`、`.published_at`
  - `FloorBaseline.project_id`+`.floor`（复合 PK）、`.revision_id`、`.confirmed_by`、`.confirmed_at`、`.note`

**为什么这四张表现在就建，包括还没有写入者的 `floor_baselines`**：spec §8 工包 2 明确把它划在工包 2，且 `test_additive_schema_matches_current_models` 要求迁移与 ORM **逐列相等**——若工包 3（Plan 2）再加一张表，就得再来一次 `HEAD` 变更并再动两处字面量断言。基线表结构在 §1.1 已定稿，提前建表不引入行为，成本只有一个空的 `create_table`。

- [ ] **Step 1: 写失败测试**

修改 `app/backend/tests/test_migrations.py`。

先把 [L52-L54](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_migrations.py#L52-L54) 改为：

```python
    tables = set(inspect(migration_engine).get_table_names())
    assert {"shop_leases", "shop_revisions", "event_cursors", "outbox_events", "project_resources"} <= tables
    assert {"plan_revisions", "space_adjudications", "floor_release_pointers",
            "floor_baselines"} <= tables
    with migration_engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0004"
```

再在文件末尾追加（`test_additive_schema_matches_current_models` 之前或之后都可，它自带 fixture）：

```python
def test_adjudication_rejects_duplicate_claims_per_revision(migration_engine):
    """一个 uid 在同一 revision 内至多被一个 serial 认领 (spec §5 闸 2, 代替坐标匹配)。"""
    from app.migrate import upgrade_database
    from app.models import PlanRevision, Space, SpaceAdjudication
    upgrade_database(migration_engine)
    with Session(migration_engine) as db:
        db.add(Space(space_uid="uid-claim", space_code="L3-SHOP-101",
                     leasing_code="L101", floor="L3", svg_element_id="L3-ZONE-01"))
        db.add(PlanRevision(revision_id="abc123abc123abc1", floor="L3", status="adjudicating",
                            source_dxf="x.dxf", dxf_sha256="0" * 64, package_path="/tmp/p.zip"))
        db.add(SpaceAdjudication(revision_id="abc123abc123abc1", zone_serial="L3-ZONE-01",
                                 space_uid="uid-claim", outcome="adopted_suggestion"))
        db.commit()
        db.add(SpaceAdjudication(revision_id="abc123abc123abc1", zone_serial="L3-ZONE-02",
                                 space_uid="uid-claim", outcome="manual_code"))
        with pytest.raises(IntegrityError):
            db.commit()


def test_not_on_plan_rows_allow_many_null_uids(migration_engine):
    """serial 不是租区时不认领任何 uid, 多行 NULL 不得互相冲突。"""
    from sqlalchemy import select
    from app.migrate import upgrade_database
    from app.models import PlanRevision, SpaceAdjudication
    upgrade_database(migration_engine)
    with Session(migration_engine) as db:
        db.add(PlanRevision(revision_id="def456def456def4", floor="L3", status="uploaded",
                            source_dxf="x.dxf", dxf_sha256="0" * 64, package_path="/tmp/p.zip"))
        for serial in ("L3-ZONE-01", "L3-ZONE-02"):
            db.add(SpaceAdjudication(revision_id="def456def456def4", zone_serial=serial,
                                     space_uid=None, outcome="not_on_plan"))
        db.commit()
        rows = db.scalars(select(SpaceAdjudication).order_by(SpaceAdjudication.zone_serial)).all()
        assert [r.zone_serial for r in rows] == ["L3-ZONE-01", "L3-ZONE-02"]
        assert all(r.space_uid is None for r in rows)
```

同时把 [L9](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_migrations.py#L9) 的 sqlalchemy 导入补上 `IntegrityError`——在 L9 之后新增一行：

```python
from sqlalchemy.exc import IntegrityError
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest app/backend/tests/test_migrations.py -q`
Expected: FAIL —— `ImportError: cannot import name 'PlanRevision'`（模型还不存在），版本号断言也停在 0003

- [ ] **Step 3: 加模型**

在 `app/backend/app/models.py` 末尾追加：

```python
class PlanRevision(CommonMixin, Base):
    """一次单层刷新上传 = 一个不可变 revision (spec §2)。批量 = 多个独立单层 revision。"""
    __tablename__ = "plan_revisions"
    revision_id: Mapped[str] = mapped_column(String(16), primary_key=True)  # 内容寻址 sha256[:16]
    floor: Mapped[str] = mapped_column(String(8), index=True)
    status: Mapped[str] = mapped_column(String(16), default="uploaded", index=True)
    # uploaded/adjudicating/confirmed/published/superseded/abandoned
    source_dxf: Mapped[str] = mapped_column(String(256))          # 仅文件名, DXF 原件不上传
    dxf_sha256: Mapped[str] = mapped_column(String(64), default="")
    drawn_date: Mapped[str | None] = mapped_column(String(32))
    packaged_by: Mapped[str | None] = mapped_column(String(64))
    zone_count: Mapped[int] = mapped_column(Integer, default=0)
    geom_hashes: Mapped[list] = mapped_column(JSON, default=list)  # 包级去重闸用 (spec §2)
    files: Mapped[dict] = mapped_column(JSON, default=dict)        # 包内相对路径 → sha256
    package_path: Mapped[str] = mapped_column(String(512))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SpaceAdjudication(CommonMixin, Base):
    """人工裁决结果 = serial↔uid 绑定关系的唯一真相 (spec §1)。

    outcome 取值 (spec §1 用连字符书写, 代码内统一下划线):
      adopted_suggestion 采纳管线建议编号 / manual_code 管理员给定
      new_space 图上有的新铺位, 本次裁决时建库 / not_on_plan 该 serial 不是租区
    """
    __tablename__ = "space_adjudications"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    revision_id: Mapped[str] = mapped_column(ForeignKey("plan_revisions.revision_id"), index=True)
    zone_serial: Mapped[str] = mapped_column(String(32))            # L1-ZONE-07, 不参与任何 join
    space_uid: Mapped[str | None] = mapped_column(ForeignKey("spaces.space_uid"), index=True)
    cad_code: Mapped[str | None] = mapped_column(String(64))        # 图纸原文留痕
    # 新建铺位的编号在裁决时就已确定, 但 Space 行要到 confirm 才创建 (§3.2) ——
    # 两个中间态字段把"管理员已判定、尚未落库"的编号暂存在这里, 不另建表也不提前建铺,
    # 因为 uploaded/adjudicating 阶段不得让线上看到半成品 (决策 4)。
    proposed_space_code: Mapped[str | None] = mapped_column(String(32))
    proposed_leasing_code: Mapped[str | None] = mapped_column(String(16))
    outcome: Mapped[str] = mapped_column(String(24))
    adjudicated_by: Mapped[str | None] = mapped_column(String(64))
    adjudicated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("revision_id", "zone_serial", name="uq_adj_serial"),
        UniqueConstraint("revision_id", "space_uid", name="uq_adj_uid"),
    )


class FloorReleasePointer(Base):
    """当前生效版 —— 回滚目标与"刷新完成前维持原状"的唯一依据 (spec §2)。"""
    __tablename__ = "floor_release_pointers"
    project_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    floor: Mapped[str] = mapped_column(String(8), primary_key=True)
    revision_id: Mapped[str] = mapped_column(ForeignKey("plan_revisions.revision_id"), index=True)
    artifact_path: Mapped[str] = mapped_column(String(512))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class FloorBaseline(Base):
    """红线图基准版 (spec §1.1)。本计划只建表, 写入者随 Plan 2 (工包 3) 到位。"""
    __tablename__ = "floor_baselines"
    project_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    floor: Mapped[str] = mapped_column(String(8), primary_key=True)
    revision_id: Mapped[str] = mapped_column(ForeignKey("plan_revisions.revision_id"), index=True)
    confirmed_by: Mapped[str] = mapped_column(String(64))
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    note: Mapped[str | None] = mapped_column(Text)
```

- [ ] **Step 4: 写迁移并升 HEAD**

创建 `app/backend/migrations/versions/0004_plan_revisions.py`（风格照 `0002_collaboration_and_recovery.py`）：

```python
"""plan revisions, adjudications and release pointers

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('plan_revisions',
    sa.Column('revision_id', sa.String(length=16), nullable=False),
    sa.Column('project_id', sa.String(length=64), nullable=False),
    sa.Column('floor', sa.String(length=8), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('source_dxf', sa.String(length=256), nullable=False),
    sa.Column('dxf_sha256', sa.String(length=64), nullable=False),
    sa.Column('drawn_date', sa.String(length=32), nullable=True),
    sa.Column('packaged_by', sa.String(length=64), nullable=True),
    sa.Column('zone_count', sa.Integer(), nullable=False),
    sa.Column('geom_hashes', sa.JSON(), nullable=False),
    sa.Column('files', sa.JSON(), nullable=False),
    sa.Column('package_path', sa.String(length=512), nullable=False),
    sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_by', sa.String(length=64), nullable=True),
    sa.PrimaryKeyConstraint('revision_id')
    )
    op.create_index(op.f('ix_plan_revisions_floor'), 'plan_revisions', ['floor'], unique=False)
    op.create_index(op.f('ix_plan_revisions_project_id'), 'plan_revisions', ['project_id'], unique=False)
    op.create_index(op.f('ix_plan_revisions_status'), 'plan_revisions', ['status'], unique=False)
    op.create_table('space_adjudications',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('revision_id', sa.String(length=16), nullable=False),
    sa.Column('zone_serial', sa.String(length=32), nullable=False),
    sa.Column('space_uid', sa.String(length=36), nullable=True),
    sa.Column('cad_code', sa.String(length=64), nullable=True),
    sa.Column('proposed_space_code', sa.String(length=32), nullable=True),
    sa.Column('proposed_leasing_code', sa.String(length=16), nullable=True),
    sa.Column('outcome', sa.String(length=24), nullable=False),
    sa.Column('adjudicated_by', sa.String(length=64), nullable=True),
    sa.Column('adjudicated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('project_id', sa.String(length=64), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_by', sa.String(length=64), nullable=True),
    sa.ForeignKeyConstraint(['revision_id'], ['plan_revisions.revision_id'], ),
    sa.ForeignKeyConstraint(['space_uid'], ['spaces.space_uid'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('revision_id', 'zone_serial', name='uq_adj_serial'),
    sa.UniqueConstraint('revision_id', 'space_uid', name='uq_adj_uid')
    )
    op.create_index(op.f('ix_space_adjudications_revision_id'), 'space_adjudications', ['revision_id'], unique=False)
    op.create_index(op.f('ix_space_adjudications_space_uid'), 'space_adjudications', ['space_uid'], unique=False)
    op.create_index(op.f('ix_space_adjudications_project_id'), 'space_adjudications', ['project_id'], unique=False)
    op.create_table('floor_release_pointers',
    sa.Column('project_id', sa.String(length=64), nullable=False),
    sa.Column('floor', sa.String(length=8), nullable=False),
    sa.Column('revision_id', sa.String(length=16), nullable=False),
    sa.Column('artifact_path', sa.String(length=512), nullable=False),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['revision_id'], ['plan_revisions.revision_id'], ),
    sa.PrimaryKeyConstraint('project_id', 'floor')
    )
    op.create_index(op.f('ix_floor_release_pointers_revision_id'), 'floor_release_pointers', ['revision_id'], unique=False)
    op.create_table('floor_baselines',
    sa.Column('project_id', sa.String(length=64), nullable=False),
    sa.Column('floor', sa.String(length=8), nullable=False),
    sa.Column('revision_id', sa.String(length=16), nullable=False),
    sa.Column('confirmed_by', sa.String(length=64), nullable=False),
    sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['revision_id'], ['plan_revisions.revision_id'], ),
    sa.PrimaryKeyConstraint('project_id', 'floor')
    )
    op.create_index(op.f('ix_floor_baselines_revision_id'), 'floor_baselines', ['revision_id'], unique=False)


def downgrade():
    raise RuntimeError("Destructive schema downgrade is not supported; rehearse application rollback on a restored copy")
```

逐列以 Task 2 Step 3 的模型为准核对 —— `test_additive_schema_matches_current_models` 的 `compare_metadata` 会把任何列名/长度/nullability/索引偏移当场报红，不会漂到下一个任务。

索引的核对规则要写死在脑子里而不是靠报错学：**凡 `CommonMixin` 的表都带 `project_id` 且 `index=True`，迁移里就必须有对应的 `ix_<表名>_project_id`**（对照 [0001_legacy_baseline.py#L195](file:///d:/Codex/ChoukaiManager/app/backend/migrations/versions/0001_legacy_baseline.py#L195) 的 `ix_spaces_project_id`）。`plan_revisions` 与 `space_adjudications` 是 CommonMixin 子类 → 各需一条；`floor_release_pointers` 与 `floor_baselines` 是裸 `Base`（`project_id` 已是复合主键首列）→ 不建该索引。

修改 `app/backend/app/migrate.py:11`：

```python
HEAD = "0004"
```

- [ ] **Step 5: 跑测试确认通过（含 parity 闸）**

Run: `python -m pytest app/backend/tests/test_migrations.py -q`
Expected: PASS（含 `test_additive_schema_matches_current_models` —— 它是迁移与 ORM 的逐列对账，任何列名/长度/nullability 偏移都在这里失败）

Run: `python -m pytest app/backend/tests -q`
Expected: 300 passed, 6 skipped

- [ ] **Step 6: 提交**

```bash
git add app/backend/app/models.py app/backend/migrations/versions/0004_plan_revisions.py app/backend/app/migrate.py app/backend/tests/test_migrations.py
git commit -F .qualification/_git_msgs/p1t2_schema.txt
```

正文要点（`Agent-Decision` 必须有实质）：

```
feat(migration): add revision, adjudication and release pointer tables

Agent-Decision: uq_adj_uid 用"同一 revision 内 uid 唯一"代替坐标匹配, 把等数换号的
静默错配变成数据库层不可表达; floor_baselines 本计划无写入者, 提前建表以免 Plan 2
再动一次 HEAD 与两处版本字面量
```

独立验证 `git log --oneline -1` / `git status --porcelain`。

---

### Task 3: 编号格式契约放宽（拆铺小写字母后缀，spec §1.2）

**Files:**
- Create: `app/backend/app/code_contract.py`
- Modify: `app/backend/app/routers/spaces.py:25-27`（删本地正则，改导入）、`:102-105`（`create_space` 查重）、`:176-180`（`code_change` 查重）
- Modify: `app/backend/scripts/build_release_svg.py:39-40`（两份抄写的正则放宽）
- Modify: `app/backend/tests/test_codes.py:8-9, 37-48`（改用同一事实源 + 翻转大小写断言）
- Test: `app/backend/tests/test_code_contract.py`

**Interfaces:**
- Consumes：无（纯契约模块）
- Produces：
  - `SPACE_CODE_RE`、`LEASING_RE`（`[A-Za-z]?` 后缀）
  - `valid_space_code(v: str) -> bool`、`valid_leasing_code(v: str) -> bool`
  - `CODE_OUTCOME_RE = re.compile(r"^[BL]\d{3}[A-Za-z]?$")` 是 `LEASING_RE` 的别名 —— Task 8 的 confirm 闸引用这个名字，让"裁决页填的号"与"库里存的号"用同一个 pattern

**为什么放宽而不是折叠成大写**：用户的口径是小写字母后缀（决策 9），平台按原样存储；把输入静默改写成另一种写法正是 §1.2 要消灭的行为。代价是 `L140a` 与历史值 `L140A` 可能被当成两个铺位，所以**唯一性必须同时改成大小写不敏感**——这是本任务的后半段，缺了它放宽就是净损失。

- [ ] **Step 1: 写失败测试**

创建 `app/backend/tests/test_code_contract.py`：

```python
# -*- coding: utf-8 -*-
"""编号格式契约单一事实源 + 拆铺字母后缀 (spec §1.2, 决策 9)。"""
import pytest

from app import code_contract


def test_split_subcodes_are_accepted_lowercase():
    assert code_contract.valid_leasing_code("L140a")
    assert code_contract.valid_leasing_code("L140b")
    assert code_contract.valid_space_code("L1-SHOP-140a")


def test_uppercase_suffix_still_legal_and_not_rewritten():
    """历史值继续合法: 大小写都收, 但绝不改写存储值。"""
    assert code_contract.valid_leasing_code("L101A")
    assert code_contract.valid_space_code("B1-SHOP-112A")


def test_rejects_hyphen_digit_and_bad_shapes():
    for bad in ("L140-1", "L140-A", "L14", "L1400a", "NL-140A", "B1-01"):
        assert not code_contract.valid_leasing_code(bad), bad
    for bad in ("L1-SHOP-140-A", "L6-SHOP-101", "L1-SHOP-1401", "B1_SHOP_101"):
        assert not code_contract.valid_space_code(bad), bad


def test_release_script_pattern_matches_contract():
    """发布构建那两份抄写的正则必须与契约同 pattern —— 漂移过一次就会静默拦合法号。"""
    from scripts import build_release_svg as legacy
    assert legacy.SPACE_CODE_RE.pattern == code_contract.SPACE_CODE_RE.pattern
    assert legacy.LEASING_RE.pattern == code_contract.LEASING_RE.pattern


def test_lowercase_suffix_survives_the_api(client, admin, db):
    from sqlalchemy import delete, select
    from app.models import Space
    body = {"space_code": "L1-SHOP-140a", "leasing_code": "L140a", "floor": "L1",
            "svg_element_id": "TEST-L1-ZONE-97"}
    r = client.post("/api/spaces", headers=admin, json=body)
    try:
        assert r.status_code == 200, r.text
        assert r.json()["leasing_code"] == "L140a"          # 原样存储, 不折大写
    finally:
        with db.begin() as s:
            s.execute(delete(Space).where(Space.space_code == "L1-SHOP-140a"))


def test_duplicate_ignores_case(client, admin, db):
    """L140A 已存在时不得再收 L140a —— 同一铺位不能有两份 active 记录。"""
    from sqlalchemy import delete
    from app.models import Space
    uids = []
    try:
        assert client.post("/api/spaces", headers=admin, json={
            "space_code": "L1-SHOP-141A", "leasing_code": "L141A", "floor": "L1",
            "svg_element_id": "TEST-L1-ZONE-98"}).status_code == 200
        r = client.post("/api/spaces", headers=admin, json={
            "space_code": "L1-SHOP-141a", "leasing_code": "L141a", "floor": "L1",
            "svg_element_id": "TEST-L1-ZONE-99"})
        assert r.status_code == 409, r.text
        assert r.json()["code"] == "CODE_EXISTS"
    finally:
        with db.begin() as s:
            s.execute(delete(Space).where(Space.space_code.in_(["L1-SHOP-141A", "L1-SHOP-141a"])))
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest app/backend/tests/test_code_contract.py -q`
Expected: FAIL —— `ImportError: cannot import name 'code_contract' from 'app'`；`test_release_script_pattern_matches_contract` 也因 pattern 不同而失败

- [ ] **Step 3: 写契约模块**

创建 `app/backend/app/code_contract.py`：

```python
"""编号格式契约 (§6.3) —— 全平台唯一定义处。

历史上同一对正则在 routers/spaces.py、scripts/build_release_svg.py、
tests/test_codes.py 各抄一份, 放宽拆铺口径时就会漏改一处而静默拦合法号
(spec §1.2 的根因)。这里定义一次, 其余全部导入或用测试对账。

拆铺子序号 (决策 9): 本铺编号数字部分 + 小写字母, 如 140 → 140a / 140b。
大小写均合法且按原样存储 —— 平台不改写管理员输入的写法; 唯一性因此必须
大小写不敏感 (见 routers/spaces.py 的查重), 否则 L140a 与历史值 L140A
会成为同一铺位的双份 active 记录。
"""
from __future__ import annotations

import re

SPACE_CODE_RE = re.compile(r"^(B[1-3]|L[1-5])-SHOP-\d{3}[A-Za-z]?$")
LEASING_RE = re.compile(r"^[BL]\d{3}[A-Za-z]?$")
# 裁决页填入的编号走同一个 pattern, 不允许另有"裁决专用"正则
CODE_OUTCOME_RE = LEASING_RE


def valid_space_code(value: str | None) -> bool:
    return bool(value) and bool(SPACE_CODE_RE.match(value))


def valid_leasing_code(value: str | None) -> bool:
    return bool(value) and bool(LEASING_RE.match(value))
```

- [ ] **Step 4: 接线三处并放宽唯一性**

`app/backend/app/routers/spaces.py`：删掉 [L25-L26](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/spaces.py#L25-L26) 两行本地正则，在 `from ..audit import ...` 之前加一行导入：

```python
from ..code_contract import valid_leasing_code, valid_space_code
```

`create_space`（[L97-L105](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/spaces.py#L97-L105)）把格式判断与查重改为（下面六行就是这个区间的最终形状：只有第一行的两个判断和最后三行的查重条件变了，`BAD_FLOOR` 与 `lock_project_resource` 四行原样保留）：

```python
    if not valid_space_code(body.space_code) or not valid_leasing_code(body.leasing_code):
        raise HTTPException(422, detail={"code": "BAD_CODE", "message": "编码不符合 §6.3 格式契约"})
    if body.floor not in ("L1", "B1", "L2", "L3", "L4", "L5", "B2", "B3"):
        raise HTTPException(422, detail={"code": "BAD_FLOOR", "message": "楼层枚举非法"})
    lock_project_resource(db, user.project_id, "shop_structure")
    dup = db.scalar(select(Space).where(Space.project_id == user.project_id,
                                        func.lower(Space.space_code) == body.space_code.lower(),
                                        Space.status == "active"))
```

`code_change`（[L174-L180](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/spaces.py#L174-L180)）同样改为 `valid_*` 判断 + `func.lower(...)` 查重（保留原有的 `Space.space_uid != space_uid` 条件）。`func` 已在该文件 [L8](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/spaces.py#L8) 导入。

同时把 `code_change` 的 docstring（[L168](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/spaces.py#L168)）里那句与实现不符的承诺改掉：

```python
    """单纯改号（DOM-01）：编号可变，身份不变 —— space_uid 才是身份，
    svg_element_id 只是当前生效版的管线流水号留痕，不参与任何 join（spec §1）。"""
```

`app/backend/scripts/build_release_svg.py:39-40` 两行改为（pattern 与 `code_contract` 逐字相同）：

```python
# 与 app.code_contract 逐字同步; 由 test_release_script_pattern_matches_contract 对账
SPACE_CODE_RE = re.compile(r"^(B[1-3]|L[1-5])-SHOP-\d{3}[A-Za-z]?$")
LEASING_RE = re.compile(r"^[BL]\d{3}[A-Za-z]?$")
```

这里写死字面量而不是 `from app.code_contract import ...`，是因为该文件仍要被容器以脚本方式独立执行（`docker-entrypoint.sh`、`test_readiness.py` 的 subprocess 用例），导入 `app.*` 会牵出 settings 与 sys.path 依赖；重复由对账测试而不是由导入消除。

`app/backend/tests/test_codes.py`：把 [L8-L9](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_codes.py#L8-L9) 替换为

```python
from app.code_contract import LEASING_RE, SPACE_CODE_RE
```

并把两个契约用例的期望翻转（[L37-L48](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_codes.py#L37-L48)）：

```python
def test_space_code_contract():
    for ok in ("L1-SHOP-101", "L1-SHOP-101A", "L1-SHOP-140a", "B1-SHOP-101", "B1-SHOP-155"):
        assert SPACE_CODE_RE.match(ok), ok
    for bad in ("L1-SHOP-1", "B1-SHOP-1001", "L6-SHOP-101", "L1_SHOP_101", "L1-SHOP-140-A"):
        assert not SPACE_CODE_RE.match(bad), bad


def test_leasing_code_contract():
    for ok in ("L101", "L101A", "L140a", "B101", "B155"):
        assert LEASING_RE.match(ok), ok
    for bad in ("NL-101A", "B1-01", "L1001", "L140-1"):
        assert not LEASING_RE.match(bad), bad
```

- [ ] **Step 5: 跑测试确认通过**

Run: `python -m pytest app/backend/tests/test_code_contract.py app/backend/tests/test_codes.py -q`
Expected: PASS

Run: `python -m pytest app/backend/tests -q`
Expected: 307 passed, 6 skipped（Task 1 的 4 + Task 2 的 2 + 本任务 7… 实际数以运行结果为准，关键是无既有失败）

- [ ] **Step 6: 提交**

```bash
git add app/backend/app/code_contract.py app/backend/app/routers/spaces.py app/backend/scripts/build_release_svg.py app/backend/tests/test_code_contract.py app/backend/tests/test_codes.py
git commit -F .qualification/_git_msgs/p1t3_code_contract.txt
```

```
feat(codes): accept letter suffixes in either case behind one contract module

Agent-Decision: 放宽而非折叠大小写, 因为改写管理员输入正是 §1.2 要消灭的行为; 同时
把 space_code 查重改为大小写不敏感, 否则放宽会引入同一铺位双 active 记录的新洞
Agent-Limitation: seed.normalize_l1/normalize_b1 与管线 norm_code 仍把字母后缀折成大写,
按 §1.2 修正说明那是留痕而非身份, 不在本任务放宽范围
```

---

### Task 4: 刷新包读取与安全解包

**Files:**
- Create: `app/backend/app/revision_package.py`
- Create: `app/backend/tests/refresh_fixture.py`（测试工具，pytest 不收集）
- Test: `app/backend/tests/test_revision_package.py`

**Interfaces:**
- Consumes：Task 1 的清单结构（`schema` / `floor` / `source_dxf` / `dxf_sha256` / `drawn_date` / `packaged_by` / `code_rule` / `report_source` / `zone_count` / `files`）；`svg_primitives.parse_path`（Task 5 才建，本任务只需几何 hash 用不到 path 解析——见下方"实现顺序说明"）
- Produces：
  - `class PackageError(ValueError)`，属性 `code: str`、`message: str`
  - `canonical_revision_id(files: dict[str, str]) -> str`（sha256 前 16 位）
  - `geometry_hashes(svg_text: str) -> frozenset[str]`
  - `zone_serials(svg_text: str) -> list[str]`（文档顺序）
  - `parse_suggestions(mapping_csv: str) -> list[dict]`，每项 `{zone_serial, cad_text, auto, final, edit, how, state, area_m2, space_code, cx_m, cy_m, check_msgs}`，`state ∈ unique|multi|outside|none`（`final`=最终招商编号、`edit`=人工修改编号列、`space_code`=空间编码列，Task 7 的裁决页预填就取这三项）
  - `@dataclass(frozen=True) RefreshPackage`：`revision_id, floor, source_dxf, dxf_sha256, drawn_date, packaged_by, code_rule, zone_count, geom_hashes, files, entries`
  - `load_package(data: bytes, *, current_geom_hashes: Iterable[str] | None = None) -> RefreshPackage`
  - `FLOOR_TOKEN_RX = re.compile(r"\A[BL]\d\Z")` —— `floor` 是唯一一个会参与落盘路径的清单字段, 校验必须跟 `load_package` 在同一层, 不能指望调用方记得补
  - 错误码：`PACKAGE_EMPTY` / `PACKAGE_UNSAFE` / `PACKAGE_TOO_LARGE` / `MANIFEST_MISMATCH` / `FLOOR_MISMATCH` / `GEOMETRY_UNCHANGED`

**实现顺序说明**：几何 hash 需要的 path 解析在 `svg_primitives` 里（Task 5 抽出）。为避免"Task 5 依赖 Task 4、Task 4 又依赖 Task 5"的环，本任务**先创建** `app/backend/app/svg_primitives.py`（放 `app/` 包内而非 `scripts/`，这样 `app/*` 才能用 `from .svg_primitives` 相对导入，`build_release_svg.py` 也能 `from app.svg_primitives` 复用）并只搬入 `parse_path` + `poly_from_path`；Task 5 再往里补 `path_from_poly` / `clean_element` / `safe_parse`。搬运是纯移动，既有测试即其回归网。

- [ ] **Step 1: 写失败测试**

创建 `app/backend/tests/test_revision_package.py`：

```python
# -*- coding: utf-8 -*-
"""刷新包核验: 清单一致、内容寻址、几何去重、zip 安全 (spec §2)。"""
import json
import zipfile

import pytest

from app.revision_package import (PackageError, canonical_revision_id, geometry_hashes,
                                   load_package, parse_suggestions, zone_serials)
from refresh_fixture import make_package


def test_revision_id_is_content_addressed():
    a = canonical_revision_id({"b.svg": "2" * 64, "a.json": "1" * 64})
    b = canonical_revision_id({"a.json": "1" * 64, "b.svg": "2" * 64})
    assert a == b and len(a) == 16                       # 键序无关
    assert a != canonical_revision_id({"a.json": "1" * 64, "b.svg": "3" * 64})


def test_geometry_hash_set_ignores_zone_order():
    one = '<g id="layer-zones"><path id="L3-ZONE-01" class="space" d="M0 0 L10 0 L10 10 Z"/>' \
          '<path id="L3-ZONE-02" class="space" d="M20 0 L30 0 L30 10 Z"/></g>'
    moved = '<g id="layer-zones"><path id="L3-ZONE-99" class="space" d="M20 0 L30 0 L30 10 Z"/>' \
            '<path id="L3-ZONE-01" class="space" d="M0 0 L10 0 L10 10 Z"/></g>'
    assert geometry_hashes(one) == geometry_hashes(moved)     # 与流水号与顺序无关
    assert len(geometry_hashes(one)) == 2


def test_geometry_hash_detects_equal_count_different_shape():
    """等数换号正是静默错配场景: 形状变了 hash 集必变, 否则去重闸形同虚设。"""
    keep = '<g id="layer-zones"><path class="space" d="M0 0 L10 0 L10 10 Z"/></g>'
    swap = '<g id="layer-zones"><path class="space" d="M0 0 L12 0 L12 8 Z"/></g>'
    assert geometry_hashes(keep) != geometry_hashes(swap)


def test_zone_serials_follow_document_order():
    svg = ('<g id="layer-zones"><path id="L3-ZONE-02" class="space" d="M0 0 L1 0 L1 1 Z"/>'
           '<path id="L3-ZONE-01" class="space" d="M0 0 L1 0 L1 1 Z"/></g>')
    assert zone_serials(svg) == ["L3-ZONE-02", "L3-ZONE-01"]


def test_suggestions_map_the_four_offline_states():
    rows = parse_suggestions(MAP_CSV)
    by_state = {r["state"] for r in rows}
    assert by_state == {"unique", "multi", "outside", "none"}
    assert [r["zone_serial"] for r in rows] == ["L3-ZONE-01", "L3-ZONE-02", "L3-ZONE-03", "L3-ZONE-04"]
    assert rows[0]["auto"] == "NL-101" and rows[0]["cad_text"] == "NL101"
    assert rows[1]["check_msgs"] == "分区内有多个编号文字 (NL337；NL338), 请人工指定"


def test_load_package_verifies_every_hash():
    pkg = load_package(make_package())
    assert pkg.floor == "L3" and pkg.zone_count == 2
    assert pkg.packaged_by == "Panda"
    assert len(pkg.geom_hashes) == 2 and all(len(h) == 16 for h in pkg.geom_hashes)
    assert pkg.revision_id == canonical_revision_id(pkg.files)


def test_tampered_payload_is_rejected():
    data = make_package(tamper="L3_base.svg")
    with pytest.raises(PackageError, match="MANIFEST_MISMATCH"):
        load_package(data)


def test_geometry_dedupe_gate_refers_same_set():
    data = make_package()
    current = geometry_hashes(
        zipfile.ZipFile(__import__("io").BytesIO(data)).read("L3_base.svg").decode())
    with pytest.raises(PackageError, match="GEOMETRY_UNCHANGED"):
        load_package(data, current_geom_hashes=current)


def test_floor_token_is_rejected_before_any_path_use():
    """floor 会拼进落盘目录, 非法令牌必顶在取底图之前就被拒 (Task 6 存储依赖此不变量)。"""
    import io
    for bad in ("../L3", "L33", "", "l3"):
        with pytest.raises(PackageError, match="FLOOR_MISMATCH") as got:
            load_package(repack(make_package(), floor=bad))
    assert "令牌" in got.value.message


def test_serial_prefix_must_match_the_claimed_floor():
    """声称 L4 却拿着 L3 的底图：文件名对了也不能逃过流水号比对。"""
    with pytest.raises(PackageError, match="FLOOR_MISMATCH") as got:
        load_package(repack(make_package(), floor="L4", rename_entries=True))
    assert "分区流水号" in got.value.message


def repack(data: bytes, *, floor: str | None = None, rename_entries: bool = False) -> bytes:
    """只改清单里的 floor; rename_entries=True 时把包内 L3 前缀一起改掉,
    从而制造“声称楼层与底图分区号不符”而不是“缺底图”。内容不动所以 hash 仍对得上。"""
    import io
    raw = zipfile.ZipFile(io.BytesIO(data))
    manifest = json.loads(raw.read("revision.json"))
    if floor is not None:
        manifest["floor"] = floor
    if rename_entries:
        manifest["files"] = {k.replace("L3", manifest["floor"]): v
                             for k, v in manifest["files"].items()}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("revision.json", json.dumps(manifest, ensure_ascii=False))
        for name in raw.namelist():
            if name == "revision.json":
                continue
            target = name.replace("L3", manifest["floor"]) if rename_entries else name
            z.writestr(target, raw.read(name))
    return buf.getvalue()


def test_zip_slip_and_bomb_are_rejected():
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("../../etc/passwd", "x")
        z.writestr("revision.json", "{}")
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE"):
        load_package(buf.getvalue())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("revision.json", json.dumps({"schema": "choukai-refresh-package/9"}))
    with pytest.raises(PackageError, match="PACKAGE_UNSAFE|MANIFEST_MISMATCH"):
        load_package(buf.getvalue())


MAP_CSV = (
    "最终招商编号,人工修改编号(可改),备注(可改),自动招商编号,CAD设计编号,检查提示,面积㎡,"
    "空间编码,匹配方式,SVG分区ID,中心X_m,中心Y_m\r\n"
    "NL-101,,,NL-101,NL101,,120.50,L3-SHOP-101,编号文字在分区内,L3-ZONE-01,10.0,20.0\r\n"
    ",,选一个,NL-,NL337 / NL338,分区内有多个编号文字 (NL337；NL338), 请人工指定,300.0,,"
    "分区内有 2 个编号文字,L3-ZONE-02,30.0,40.0\r\n"
    "NL-103,,,NL-103,NL103,编号文字在分区外 1.2 m, 请核对,90.0,L3-SHOP-103,"
    "编号文字在分区外 1.2 m,L3-ZONE-03,50.0,60.0\r\n"
    ",,,,,缺编号: 请在'人工修改编号'列填写,45.0,,未找到编号文字,L3-ZONE-04,70.0,80.0\r\n"
)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest app/backend/tests/test_revision_package.py -q`
Expected: FAIL —— `ModuleNotFoundError: No module named 'app.revision_package'`

- [ ] **Step 3: 先搬出 `parse_path` / `poly_from_path`**

创建 `app/backend/app/svg_primitives.py`，内容是从 [build_release_svg.py#L34-L96](file:///d:/Codex/ChoukaiManager/app/backend/scripts/build_release_svg.py#L34-L96) **逐字搬来**的 `SVG_NS`、`parse_path`、`poly_from_path`，外加 `ZONE_ID_RX`：

```python
"""SVG 解析与清理原语（自 build_release_svg.py 原样搬出，供发布构建与刷新包共用）。

放 app/ 包内: `release_build` 与 `revision_package` 用相对导入即可, 不做任何 sys.path 手术;
`build_release_svg.py` 的脚本入口自己插入 app/backend 后 `from app.svg_primitives import …`
—— `app/__init__.py` 只有一行 docstring, 导入它没有副作用。
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)

ZONE_ID_RX = re.compile(r'id="([A-Z]\d-ZONE-\d+)"[^>]*class="[^"]*\bspace\b')


def parse_path(d: str) -> list[tuple[float, float]]:
    """解析 m/l/h/v/c/z（绝对/相对），c 采样展平。返回环顶点。"""
    ...        # ← 从 build_release_svg.py:45-89 逐字复制, 不改一个字符


def poly_from_path(d: str) -> Polygon:
    ...        # ← 从 build_release_svg.py:92-96 逐字复制 (需 from shapely.geometry import Polygon)
```

然后把 `build_release_svg.py` 的 `parse_path` / `poly_from_path` 定义删掉，改为导入。该文件 [L26-L28](file:///d:/Codex/ChoukaiManager/app/backend/scripts/build_release_svg.py#L26-L28) 已经有 `ROOT` 计算与 `sys.path.insert(0, str(ROOT / "scripts"))`，把下面两行接在它后面（脚本直跑时 `sys.path[0]` 是脚本目录而非 app/backend，所以必须自己插入）：

```python
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))     # app/backend
from app.svg_primitives import SVG_NS, parse_path, poly_from_path   # noqa: E402
```

并删除该文件里 `SVG_NS` 的重复定义与 `ET.register_namespace` 调用（保留 `import xml.etree.ElementTree as ET`，`clean_element` 等仍在原地——Task 5 才继续搬）。

- [ ] **Step 4: 写刷新包模块与测试夹具**

创建 `app/backend/app/revision_package.py`：

```python
"""刷新包读取：安全解包、清单核验、内容寻址、几何去重、建议解析（spec §2）。

包是不可变的：一经上传不再修改，revision_id 由包内文件 hash 集合派生，
所以"改一个字节就换 id"由构造保证，不需要额外锁。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Iterable

from .svg_primitives import parse_path

PACKAGE_SCHEMA = "choukai-refresh-package/1"
MANIFEST = "revision.json"
MAX_ENTRIES = 64
MAX_ENTRY_BYTES = 24 * 1024 * 1024          # 单层 coded svg 实测 < 1 MB, 留 20 倍余量
MAX_TOTAL_BYTES = 64 * 1024 * 1024
ZONE_ID_RX = re.compile(r'id="([A-Z]\d-ZONE-\d+)"')
FLOOR_TOKEN_RX = re.compile(r"\A[BL]\d\Z")
STATE_BY_HOW = (("分区内有", "multi"), ("在分区外", "outside"), ("未找到编号", "none"))


class PackageError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message


def canonical_revision_id(files: dict[str, str]) -> str:
    blob = json.dumps({k: files[k] for k in sorted(files)}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _ring(d: str) -> tuple[tuple[float, float], ...]:
    """规范化环：坐标保留 3 位小数、环起点取最小点、绕向按 next 点定向。"""
    pts = [(round(x, 3), round(y, 3)) for x, y in parse_path(d)]
    while len(pts) > 1 and pts[0] == pts[-1]:
        pts.pop()
    if not pts:
        return ()
    lo = min(range(len(pts)), key=lambda i: pts[i])
    pts = pts[lo:] + pts[:lo]
    fwd, rev = pts[1:], [pts[-1]] + pts[1:-1][::-1]
    return tuple(pts if fwd <= rev else [pts[0]] + pts[1:][::-1])


def geometry_hashes(svg_text: str) -> frozenset[str]:
    """整层几何指纹集合：只用于判"这层几何到底动没动", 不做铺位之间配对 (决策 1)。"""
    return frozenset(hashlib.sha256(repr(_ring(m)).encode("utf-8")).hexdigest()[:16]
                     for m in re.finditer(r'<path[^>]*\bd="([^"]+)"', svg_text)
                     if 'class="space"' in m.group(0) or " class='space'" in m.group(0))


def zone_serials(svg_text: str) -> list[str]:
    return ZONE_ID_RX.findall(svg_text)


def _state(how: str) -> str:
    for key, value in STATE_BY_HOW:
        if key in (how or ""):
            return value
    return "unique"


def parse_suggestions(mapping_csv: str) -> list[dict]:
    """离线管线已有的四种未配状态 (spec §3 表), 名称与 shop_codes.py 写入的逐字一致。"""
    out = []
    for row in csv.DictReader(io.StringIO(mapping_csv, newline="")):
        serial = (row.get("SVG分区ID") or "").strip()
        how = (row.get("匹配方式") or "").strip()
        out.append({"zone_serial": serial, "cad_text": (row.get("CAD设计编号") or "").strip(),
                    "auto": (row.get("自动招商编号") or "").strip(),
                    "final": (row.get("最终招商编号") or "").strip(),
                    "edit": (row.get("人工修改编号(可改)") or "").strip(),
                    "how": how, "state": _state(how),
                    "area_m2": _num(row.get("面积㎡")), "space_code": (row.get("空间编码") or "").strip(),
                    "cx_m": _num(row.get("中心X_m")), "cy_m": _num(row.get("中心Y_m")),
                    "check_msgs": (row.get("检查提示") or "").strip()})
    return out


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class RefreshPackage:
    revision_id: str
    floor: str
    source_dxf: str
    dxf_sha256: str
    drawn_date: str
    packaged_by: str
    code_rule: str
    zone_count: int
    geom_hashes: frozenset[str]
    files: dict[str, str]
    entries: dict[str, bytes] = field(repr=False, default_factory=dict)

    def text(self, name: str) -> str:
        return self.entries[name].decode("utf-8-sig", errors="replace")


def _checked_names(zf: zipfile.ZipFile) -> dict[str, str]:
    """zip 安全：路径必须落在包根内, 条目数与体积有上限, 且 CRC 自校验通过。"""
    if zf.testzip() is not None:
        raise PackageError("PACKAGE_UNSAFE", "zip 内容损坏 (CRC 校验失败)")
    names, total = {}, 0
    for info in zf.infolist():
        p = PurePosixPath(info.filename)
        if info.is_dir() or p.is_absolute() or ".." in p.parts or info.filename.startswith(("\\", "/")):
            raise PackageError("PACKAGE_UNSAFE", f"非法条目路径: {info.filename!r}")
        if info.file_size > MAX_ENTRY_BYTES:
            raise PackageError("PACKAGE_TOO_LARGE", f"{info.filename} 解压后超过 {MAX_ENTRY_BYTES} 字节")
        total += info.file_size
        names[p.as_posix()] = info.filename
    if not names:
        raise PackageError("PACKAGE_EMPTY", "包内无文件")
    if len(names) > MAX_ENTRIES or total > MAX_TOTAL_BYTES:
        raise PackageError("PACKAGE_TOO_LARGE", "包内条目数或解压体积超上限")
    return names


def load_package(data: bytes, *, current_geom_hashes: Iterable[str] | None = None) -> RefreshPackage:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise PackageError("PACKAGE_UNSAFE", f"不是合法 zip: {exc}") from exc
    with zf:
        names = _checked_names(zf)
        if MANIFEST not in names:
            raise PackageError("MANIFEST_MISMATCH", f"包内缺 {MANIFEST}")
        try:
            manifest = json.loads(zf.read(MANIFEST))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PackageError("MANIFEST_MISMATCH", f"清单无法解析: {exc}") from exc
        if manifest.get("schema") != PACKAGE_SCHEMA:
            raise PackageError("MANIFEST_MISMATCH", f"清单版本不受支持: {manifest.get('schema')!r}")
        floor = str(manifest.get("floor") or "")
        if not FLOOR_TOKEN_RX.match(floor):
            raise PackageError("FLOOR_MISMATCH", f"非法楼层令牌: {floor!r}")
        entries, actual = {}, {}
        for posix, original in names.items():
            if posix == MANIFEST:
                continue
            entries[posix] = zf.read(original)
            actual[posix] = hashlib.sha256(entries[posix]).hexdigest()
        claimed = manifest.get("files") or {}
        if claimed != actual:
            bad = sorted(set(claimed) ^ set(actual)) or sorted(
                k for k in set(claimed) & set(actual) if claimed[k] != actual[k])
            raise PackageError("MANIFEST_MISMATCH", f"清单与包内文件 hash 不一致: {bad}")
        svg_name = f"{floor}_base.svg"
        if svg_name not in entries:
            raise PackageError("MANIFEST_MISMATCH", f"包内缺底图 {svg_name}")
        svg_text = entries[svg_name].decode("utf-8", errors="replace")
        serials = zone_serials(svg_text)
        if any(not s.startswith(f"{floor}-ZONE-") for s in serials):
            raise PackageError("FLOOR_MISMATCH", f"分区流水号与声称楼层 {floor} 不符")
        if len(set(serials)) != manifest.get("zone_count"):
            raise PackageError("MANIFEST_MISMATCH",
                               f"分区数 {len(set(serials))} 与清单 {manifest.get('zone_count')} 不符")
        report_src = PurePosixPath(str(manifest.get("report_source") or "")).name
        if report_src and report_src != manifest["source_dxf"]:
            raise PackageError("MANIFEST_MISMATCH",
                               f"源图不一致: 清单 {manifest['source_dxf']} ≠ 转换报告 {report_src}")
        geom = geometry_hashes(svg_text)
        if current_geom_hashes is not None and geom == set(current_geom_hashes):
            raise PackageError("GEOMETRY_UNCHANGED", "本包与当前生效版几何一致，无需确认")
        return RefreshPackage(revision_id=canonical_revision_id(actual), floor=manifest["floor"],
                              source_dxf=manifest["source_dxf"], dxf_sha256=manifest.get("dxf_sha256", ""),
                              drawn_date=str(manifest.get("drawn_date") or ""),
                              packaged_by=str(manifest.get("packaged_by") or ""),
                              code_rule=str(manifest.get("code_rule") or ""),
                              zone_count=manifest["zone_count"], geom_hashes=geom,
                              files=claimed, entries=entries)
```

为什么楼层令牌校验放在 `load_package` 而不是上传路由：`floor` 是清单里唯一会参与落盘
路径的字段（Task 6 的 `releases.revision_dir(floor, revision_id)` 直接拼它），而且 Task 10
的 bootstrap 走的也是同一个 `load_package`——校验放在解析边界上，两个调用方都不会遗漏。

创建 `app/backend/tests/refresh_fixture.py`（测试工具，非 `test_` 前缀故不被收集）：

```python
# -*- coding: utf-8 -*-
"""刷新包测试夹具：造一份结构合法的单层包 (spec §2 沙箱清单)。

本夹具只造包。`rev_env` 清理夹具定义在 `app/backend/tests/conftest.py`（Task 6 Step 3），不追加到本文件 —— pytest 不会从不以
`test_` 开头的模块里发现 fixture。本任务的
用例全部是纯函数测试、不入库，因此不需要清理器。

为什么几何与 mapping 都按楼层生成而不是写成常量：Task 6 起要用例会用到 L3/L4 两个
互不干扰的层（现有 296 个后端测试没有任何一个碰 L2-L5，所以这两层是安全的“测试专用
层”），Task 9 还要“同几何、不同包”的用例 —— 常量字典满时就会开始 KeyError。
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile

ZONES = (("01", "M0 0 L10 0 L10 10 Z"), ("02", "M20 0 L30 0 L30 10 Z"))


def _moved(d: str) -> str:
    """坐标整体平移, 制造"几何真的改了"而不只是流水号改了 (Task 6 的正例用例需要)。"""
    return re.sub(r"\d+(?:\.\d+)?", lambda m: str(float(m.group()) + 7.5), d)


def base_svg(floor: str, *, shift_geometry: bool = False) -> str:
    parts = [f'<path id="{floor}-ZONE-{n}" class="space" data-space-code="" '
             f'd="{_moved(d) if shift_geometry else d}"/>' for n, d in ZONES]
    return ('<svg xmlns="http://www.w3.org/2000/svg"><g id="layer-zones">'
            + "".join(parts) + "</g></svg>')


def mapping_csv(floor: str) -> str:
    """列名与 how 文案逐字抄 scripts/shop_codes.py（否则解析测试会变成假测试）。"""
    return (
        "最终招商编号,人工修改编号(可改),备注(可改),自动招商编号,CAD设计编号,检查提示,面积㎡,"
        "空间编码,匹配方式,SVG分区ID,中心X_m,中心Y_m\r\n"
        f"NL-101,,,NL-101,NL101,,120.50,{floor}-SHOP-101,编号文字在分区内,{floor}-ZONE-01,5.0,5.0\r\n"
        f",,,,NL337 / NL338,分区内有 2 个编号文字,300.0,,分区内有 2 个编号文字,{floor}-ZONE-02,25.0,5.0\r\n")


def make_package(*, floor: str = "L3", tamper: str = "", variant: int = 0,
                 shift_geometry: bool = False) -> bytes:
    """生成与 scripts/revision_manifest.py 同构的包。

    tamper         指定改哪个文件的内容，制造“清单声称的 hash 与包内实算不符”；
    variant        只改 1_probe.txt —— revision_id 变而几何 hash 集合不变，供去重闸
                   与“不同包但几何一致”的用例使用；
    shift_geometry 改底图坐标, 供“几何真的变了”的正例使用 (与 variant 互斥地作用于
                   几何 hash 集合)。
    """
    files = {f"{floor}_base.svg": base_svg(floor, shift_geometry=shift_geometry),
             "convert_report.json": json.dumps({"source": f"CADFiles/{floor}_new.dxf"}),
             "zones_mapping.csv": "svg_element_id,cx_m\n",
             f"mapping/{floor}_shop_mapping.csv": mapping_csv(floor),
             f"mapping/{floor}_spaces.csv": "space_code\n",
             f"mapping/{floor}_base_coded.svg": "<svg/>",
             f"mapping/{floor}_base.svg": "<svg/>",
             "mapping/shop_codes_preview.html": "<html/>",
             "1_probe.txt": f"probe {variant}", "2_convert.log": "e",
             "3_codes.log": "e", "4_check.txt": "e"}
    if tamper:
        files[tamper] = files[tamper] + " <!-- tampered -->"
    manifest = {"schema": "choukai-refresh-package/1", "floor": floor,
                "source_dxf": f"{floor}_new.dxf", "dxf_sha256": "0" * 64,
                "drawn_date": "2026-07-13", "packaged_by": "Panda", "code_rule": "NL",
                "report_source": f"CADFiles/{floor}_new.dxf",
                "zone_count": len(ZONES),
                "files": {k: hashlib.sha256(v.encode()).hexdigest() for k, v in files.items()}}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("revision.json", json.dumps(manifest, ensure_ascii=False, sort_keys=True))
        for k, v in files.items():
            z.writestr(k, v)
    return buf.getvalue()
```

本任务到此为止：`refresh_fixture.py` 只负责造包。写接口与数据库在第 6 个任务才出现，
`rev_env` 清理夹具定义在 `app/backend/tests/conftest.py`（Task 6 Step 1 先放一个报错的桩、Step 3 换成真实现），
不追加到本文件 —— 原因同上。

- [ ] **Step 5: 跑测试确认通过**

Run: `python -m pytest app/backend/tests/test_revision_package.py -q`
Expected: PASS（12 passed）

Run: `python -m pytest app/backend/tests -q`
Expected: 全绿；`python scripts/test_l1_regression.py` 仍 PASS（本任务动了 `build_release_svg.py` 的导入，回归网必须重跑）

- [ ] **Step 6: 提交**

```bash
git add app/backend/app/revision_package.py app/backend/app/svg_primitives.py app/backend/scripts/build_release_svg.py app/backend/tests/test_revision_package.py app/backend/tests/refresh_fixture.py
git commit -F .qualification/_git_msgs/p1t4_package.txt
```

```
feat(api): read and verify immutable refresh packages

Agent-Decision: revision_id 取包内 hash 集合而非上传时生成的 uuid, 让"不可变"由构造
保证且重复上传天然幂等; 几何 hash 集合取自 {楼层}_base.svg 的 path 而非 zones_mapping.csv
(实测该表只有六列, 不含几何), 且只判整层有无变化、不做配对, 因此不违反决策 1
Agent-Limitation: 只校验包结构与安全, 分区→uid 的认领仍全部由人工裁决 (Task 7)
```

---

### Task 5: 发布构建改造为按身份表注入（决策 3）

**Files:**
- Create: `app/backend/app/release_build.py`
- Modify: `app/backend/app/svg_primitives.py`（补 `path_from_poly` / `clean_element` / `safe_parse` / 图层常量）
- Modify: `app/backend/scripts/build_release_svg.py`（改为复用原语；`build_floor` 保留到 Task 11 退役）
- Test: `app/backend/tests/test_release_build.py`

**Interfaces:**
- Consumes：`svg_primitives.{parse_path, poly_from_path, path_from_poly, clean_element, safe_parse, SVG_NS, KEEP_LAYERS, DROP_LAYERS, STRIP_ATTRS}`；`code_contract.{valid_space_code, valid_leasing_code}`；`display_text.display_text_ok`（根 `scripts/`，白名单口径单一事实源）
- Produces：
  - `@dataclass(frozen=True) ZoneIdentity(zone_serial, space_uid="", space_code="", leasing_code="", area_m2: float | None = None)`
    `space_uid == ""` 是该分区被裁决为 `not_on_plan`（图纸上有、业务上不存在）的唯一表达方式：图形与
    流水号照常发布，但不注入任何 `data-space-*`，也不进入 `uids_injected` / `codes_unique_ci` / 面积对账
    三个闸（决策 1、§3.2）。Task 9 的 confirm 闸与 Task 10 的 bootstrap 都按这个口径构造身份表。
  - `build_release(source_svg: Path, out_dir: Path, *, floor: str, revision_id: str, identity: Sequence[ZoneIdentity], report_dir: Path | None = None) -> dict`
    返回报告含 `passed / gates / errors / space_count / element_count / size_bytes / area_unverified`
  - 闸名（Task 9、Task 11 都按这些键断言）：`zones_covered`、`ids_derived_from_uid`、`serials_unique`、`uids_injected`、`codes_unique_ci`、`code_contract`、`element_budget`、`no_inline_style`、`no_script`、`text_whitelist`、`size_budget`、`area_reconciled`

- [ ] **Step 1: 写失败测试**

创建 `app/backend/tests/test_release_build.py`：

```python
# -*- coding: utf-8 -*-
"""发布构建: 身份由裁决表给, 元素 id 由 uid 派生 (spec 决策 3 / §5 闸 3)。"""
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

from app.release_build import ZoneIdentity, build_release

SVG_NS = "{http://www.w3.org/2000/svg}"
SOURCE = ('<svg xmlns="http://www.w3.org/2000/svg"><g id="layer-zones">'
          '<path id="L3-ZONE-01" class="space" data-space-code="" d="M0 0 L10 0 L10 10 Z">'
          '<title>L3-ZONE-01 路 100.0㎡</title></path>'
          '<path id="L3-ZONE-02" class="space" data-space-code="" d="M20 0 L30 0 L30 10 Z"/>'
          '</g><g id="layer-walls"><rect width="5" height="5"/></g></svg>')


@pytest.fixture
def src(tmp_path):
    p = tmp_path / "L3_base.svg"
    p.write_text(SOURCE, encoding="utf-8")
    return p


def identity():
    return [ZoneIdentity("L3-ZONE-01", "11111111-1111-1111-1111-111111111111", "L3-SHOP-101", "L101"),
            ZoneIdentity("L3-ZONE-02", "22222222-2222-2222-2222-222222222222", "L3-SHOP-140a", "L140a")]


def zones(root):
    return [el for el in root.iter() if "space" in (el.get("class") or "").split()]


def test_ids_are_derived_from_uid_and_serial_is_label_only(src, tmp_path):
    rep = build_release(src, tmp_path / "out", floor="L3", revision_id="r" * 16, identity=identity())
    assert rep["passed"], rep["errors"]
    root = ET.parse(tmp_path / "out" / "L3_release.svg").getroot()
    assert root.get("data-release") == "1" and root.get("data-revision") == "r" * 16
    el = zones(root)
    assert [e.get("id") for e in el] == [f"space-{i.space_uid}" for i in identity()]
    assert [e.get("data-zone-serial") for e in el] == ["L3-ZONE-01", "L3-ZONE-02"]
    assert [e.find(f"{SVG_NS}title").text for e in el] == ["L3-ZONE-01", "L3-ZONE-02"]
    assert el[1].get("data-space-code") == "L3-SHOP-140a"


def test_equal_count_different_binding_is_caught(src, tmp_path):
    """静默错配回归 (spec §7.1): serial 重排但分区数相同, 几何必须跟着 uid 走。"""
    swapped = [ZoneIdentity("L3-ZONE-02", identity()[0].space_uid, "L3-SHOP-101", "L101"),
               ZoneIdentity("L3-ZONE-01", identity()[1].space_uid, "L3-SHOP-140a", "L140a")]
    rep = build_release(src, tmp_path / "out", floor="L3", revision_id="s" * 16, identity=swapped)
    root = ET.parse(tmp_path / "out" / "L3_release.svg").getroot()
    by_uid = {e.get("data-space-uid"): e.get("d") for e in zones(root)}
    assert by_uid[identity()[0].space_uid].startswith("M0 0")     # 仍是 ZONE-01 的多边形
    assert by_uid[identity()[1].space_uid].startswith("M20 0")


def test_uncovered_serial_or_extra_zone_fails_gate(src, tmp_path):
    rep = build_release(src, tmp_path / "out", floor="L3", revision_id="t" * 16,
                        identity=identity()[:1])
    assert not rep["passed"] and "zones_covered" in [k for k, v in rep["gates"].items() if not v]
    rep2 = build_release(src, tmp_path / "out2", floor="L3", revision_id="t" * 16,
                         identity=identity() + [ZoneIdentity("L3-ZONE-03", "3" * 32, "L3-SHOP-102", "L102")])
    assert not rep2["passed"]


def test_bad_code_and_case_duplicate_are_rejected(src, tmp_path):
    bad = [ZoneIdentity("L3-ZONE-01", "a" * 32, "L3-SHOP-1", "L1", None),
           ZoneIdentity("L3-ZONE-02", "b" * 32, "L3-SHOP-102", "L102", None)]
    assert not build_release(src, tmp_path / "x", floor="L3", revision_id="u" * 16,
                             identity=bad)["passed"]
    dup = [ZoneIdentity("L3-ZONE-01", "a" * 32, "L3-SHOP-140A", "L140A", None),
           ZoneIdentity("L3-ZONE-02", "b" * 32, "L3-SHOP-140a", "L140a", None)]
    rep = build_release(src, tmp_path / "y", floor="L3", revision_id="u" * 16, identity=dup)
    assert not rep["passed"] and rep["gates"]["codes_unique_ci"] is False


def test_area_gate_only_when_ledger_area_exists(src, tmp_path):
    """L2-L5 建库后台账为空: 缺 area_m2 记为未对账, 不算失败 (决策 10)。"""
    rep = build_release(src, tmp_path / "out", floor="L3", revision_id="v" * 16, identity=identity())
    assert rep["gates"]["area_reconciled"] and rep["area_unverified"] == 2
    off = [ZoneIdentity(i.zone_serial, i.space_uid, i.space_code, i.leasing_code, 900.0)
           for i in identity()]
    rep2 = build_release(src, tmp_path / "out2", floor="L3", revision_id="v" * 16, identity=off)
    assert not rep2["passed"] and rep2["gates"]["area_reconciled"] is False


def test_not_on_plan_polygon_publishes_geometry_without_identity(src, tmp_path):
    """图纸有、业务无的分区: 图形照常发布, 元素留流水号 id, 不带任何身份属性。"""
    rows = [identity()[0], ZoneIdentity("L3-ZONE-02")]
    rep = build_release(src, tmp_path / "z", floor="L3", revision_id="x" * 16, identity=rows)
    assert rep["passed"], rep["errors"]
    el = zones(ET.parse(tmp_path / "z" / "L3_release.svg").getroot())
    assert el[1].get("id") == "L3-ZONE-02"
    assert el[1].get("data-space-uid") is None and el[1].get("data-space-code") is None
    assert el[1].get("data-zone-serial") == "L3-ZONE-02"
    assert rep["gates"]["uids_injected"] and rep["area_unverified"] == 1   # 只有 ZONE-01 参与身份闸


def test_layers_dropped_and_scripts_removed(src, tmp_path):
    rep = build_release(src, tmp_path / "out", floor="L3", revision_id="w" * 16, identity=identity())
    xml = (tmp_path / "out" / "L3_release.svg").read_text(encoding="utf-8")
    assert "layer-walls" not in xml and "<script" not in xml
    assert json.loads((tmp_path / "out" / "L3_release_report.json").read_text())["passed"] is True
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest app/backend/tests/test_release_build.py -q`
Expected: FAIL —— `ImportError: cannot import name 'release_build' from 'app'`

- [ ] **Step 3: 补全原语并让旧脚本复用**

把 [build_release_svg.py#L37-L44](file:///d:/Codex/ChoukaiManager/app/backend/scripts/build_release_svg.py#L37-L44) 的 `KEEP_LAYERS`/`DROP_LAYERS`/`STRIP_ATTRS`、[L99-L124](file:///d:/Codex/ChoukaiManager/app/backend/scripts/build_release_svg.py#L99-L124) 的 `path_from_poly`/`clean_element`/`safe_parse` **逐字搬入** `app/backend/app/svg_primitives.py`（该文件已在 Task 4 创建，`SVG_NS` 与其上已有的导入合并，不要重复 `import re`）。

`build_release_svg.py` 的对应定义删除，改从原语导入：

```python
from app.svg_primitives import (DROP_LAYERS, KEEP_LAYERS, STRIP_ATTRS, SVG_NS, clean_element,  # noqa: E402
                                parse_path, path_from_poly, poly_from_path, safe_parse)
```

`SPACE_CODE_RE` / `LEASING_RE` 两行（[L39-L40](file:///d:/Codex/ChoukaiManager/app/backend/scripts/build_release_svg.py#L39-L40)）保留为字面量（该文件仍以脚本方式独立运行，导入 `app.*` 需要额外 sys.path 操作；由 Task 3 的 `test_release_script_pattern_matches_contract` 做逐字对账）。

- [ ] **Step 4: 写发布构建**

创建 `app/backend/app/release_build.py`：

```python
"""发布版 SVG 构建（PRD §7.2 / spec 决策 3、§5 闸 3）。

与旧 build_release_svg.build_floor 的唯一但决定性区别: 身份不再来自
svg_element_id 的字符串 join, 而是由调用方按裁决表传入 ZoneIdentity。
等数换号导致的静默错配因此不可表达 —— 多边形跟着 serial 走, 编号与 uid
跟着裁决走, 两者在同一行元素上会合。

本模块不读写数据库, 不读空间注册表: 它是纯函数, 输入 (源 SVG, 身份表)。
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence
import xml.etree.ElementTree as ET

from shapely.validation import explain_validity

from .code_contract import valid_leasing_code, valid_space_code
from .svg_primitives import (DROP_LAYERS, KEEP_LAYERS, SVG_NS, clean_element, path_from_poly,
                             poly_from_path, safe_parse)

BACKEND_ROOT = Path(__file__).resolve().parent.parent      # app/backend
sys.path.insert(0, str(BACKEND_ROOT.parent.parent / "scripts"))   # 仓库根 scripts/display_text
from display_text import display_text_ok             # noqa: E402  底图文字口径单一事实源

MAX_ELEMENTS = 5000
MAX_BYTES = 2 * 1024 * 1024
AREA_TOLERANCE = 0.05


@dataclass(frozen=True)
class ZoneIdentity:
    zone_serial: str          # 管线流水号, 只作为标签 (data-zone-serial) 与 <title>
    space_uid: str = ""       # 空 = 该分区 not_on_plan: 图纸上有, 业务上不存在
    space_code: str = ""
    leasing_code: str = ""
    area_m2: float | None = None      # 台账面积; None = 主数据未供, 不做 ±5% 对账


def _space_elements(root: ET.Element) -> list[ET.Element]:
    zones = root.find(f"{{{%s}}}g[@id='layer-zones']" % SVG_NS)
    if zones is None:
        return []
    return [el for el in zones.iter() if "space" in (el.get("class") or "").split()]


def build_release(source_svg: Path, out_dir: Path, *, floor: str, revision_id: str,
                  identity: Sequence[ZoneIdentity], report_dir: Path | None = None) -> dict:
    source_svg, out_dir = Path(source_svg), Path(out_dir)
    report: dict = {"floor": floor, "revision_id": revision_id, "source": str(source_svg),
                    "gates": {}, "fixed": [], "errors": [], "area_unverified": 0}
    root = safe_parse(source_svg).getroot()

    for g in list(root):                                   # 1 图层精简
        gid = g.attrib.get("id", "")
        if gid in DROP_LAYERS or (gid.startswith("layer-") and gid not in KEEP_LAYERS):
            root.remove(g)

    denied = [el.text or "" for el in root.iter()          # 1.5 显示文字白名单
              if el.tag.split("}")[-1] == "text" and not display_text_ok(el.text or "")]
    report["denied_text"] = denied[:10]

    for el in list(root):                                  # 3 清理
        if el.tag.split("}")[-1] == "style":
            root.remove(el)
    clean_element(root)
    root.set("data-release", "1")
    root.set("data-revision", revision_id)
    root.set("data-built-at", datetime.now(timezone.utc).isoformat(timespec="seconds"))

    by_serial = {i.zone_serial: i for i in identity}
    if len(by_serial) != len(identity):                    # 同一 serial 被裁决两次
        report["errors"].append("身份表内 zone_serial 重复")
    elements = _space_elements(root)
    seen_ids, seen_serials, seen_uids, seen_codes = set(), set(), set(), set()
    for el in elements:                                    # 2 身份注入 + 4 几何修复
        serial = el.get("id", "")
        ident = by_serial.get(serial)
        if ident is None:
            report["errors"].append(f"{serial}: 无裁决记录 (待标记队列未清零)")
            continue
        owned = bool(ident.space_uid)             # 有 uid 才是业务空间, 才注入身份
        el.set("data-zone-serial", serial)
        if owned:
            el.set("id", f"space-{ident.space_uid}")
            el.set("data-space-uid", ident.space_uid)
            el.set("data-space-code", ident.space_code)
            el.set("data-leasing-code", ident.leasing_code)
            el.set("data-category", "SHOP")
        else:
            for attr in ("data-space-uid", "data-space-code", "data-leasing-code", "data-category"):
                el.attrib.pop(attr, None)         # 源图上的空占位属性一并清掉
        for child in list(el):
            if child.tag.split("}")[-1] == "title":
                el.remove(child)
        ET.SubElement(el, f"{{{%s}}}title" % SVG_NS).text = serial     # §7.2.3 标签只用流水号
        if el.get("id") in seen_ids:
            report["errors"].append(f"{el.get('id')}: id 重复")
        seen_ids.add(el.get("id"))
        seen_serials.add(serial)
        if owned:
            seen_uids.add(ident.space_uid)
            lowered = ident.space_code.lower()
            if lowered in seen_codes:
                report["errors"].append(f"{ident.space_code}: space_code 重复 (大小写不敏感)")
            seen_codes.add(lowered)
            if not valid_space_code(ident.space_code) or not valid_leasing_code(ident.leasing_code):
                report["errors"].append(f"{serial}: 编码不符合 §6.3 格式契约")
        d = el.attrib.get("d", "")
        poly = poly_from_path(d)
        if not poly.is_valid:
            fixed = poly.buffer(0)
            if fixed.geom_type == "MultiPolygon":
                fixed = max(fixed.geoms, key=lambda p: p.area)
            report["fixed"].append({"serial": serial, "reason": explain_validity(poly),
                                    "area_before": round(poly.area, 3), "area_after": round(fixed.area, 3)})
            poly, el.text = fixed, None
            el.set("d", path_from_poly(poly))
        area = round(poly.area, 2)
        el.set("data-area-m2", f"{area:.2f}")
        if not d.rstrip().endswith(("Z", "z")):
            report["errors"].append(f"{serial}: 多边形未闭合")
        if not poly.is_valid:
            report["errors"].append(f"{serial}: 几何仍无效 {explain_validity(poly)}")
        if owned:
            if ident.area_m2:
                dev = abs(area - float(ident.area_m2)) / float(ident.area_m2)
                if dev > AREA_TOLERANCE:
                    report["errors"].append(f"{serial}: 图纸面积 {area} 与台账 {ident.area_m2} 偏差 {dev:.1%} > ±5%")
            else:
                report["area_unverified"] += 1

    xml = ET.tostring(root, encoding="unicode")
    report["space_count"] = len(elements)
    report["element_count"] = sum(1 for _ in root.iter())
    report["size_bytes"] = len(xml.encode("utf-8"))
    rows = [i for i in identity if i.space_uid]                    # 只有业务空间行参与身份闸
    claimed = {i.space_uid for i in rows}
    report["gates"] = {
        "zones_covered": len(elements) == len(identity),
        "ids_derived_from_uid": all(el.get("id") == f"space-{el.get('data-space-uid')}"
                                    for el in elements if el.get("data-space-uid")),
        "serials_unique": len(seen_serials) == len(identity),
        "uids_injected": len(seen_uids) == len(rows) and seen_uids == claimed,
        "codes_unique_ci": len(seen_codes) == len(rows),
        "code_contract": not any("格式契约" in e for e in report["errors"]),
        "element_budget": report["element_count"] <= MAX_ELEMENTS,
        "no_inline_style": b'style="' not in xml.encode("utf-8"),
        "no_script": b"<script" not in xml.encode("utf-8"),
        "text_whitelist": not denied,
        "size_budget": report["size_bytes"] <= MAX_BYTES,
        "area_reconciled": not any("偏差" in e for e in report["errors"]),
    }
    report["passed"] = all(report["gates"].values()) and not report["errors"]
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{floor}_release.svg").write_text(xml, encoding="utf-8")
    if report_dir is not None:
        report_dir.mkdir(parents=True, exist_ok=True)
        (report_dir / f"{floor}_release_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report
```

闸的判据是"每一行**有身份**的裁决都落到了图上"，不是"图上每个多边形都有身份"——因此
`zones_covered` 只比行数，而 `uids_injected`/`codes_unique_ci`/`area_unverified` 的分母是过滤掉
`not_on_plan` 后的 `rows`。未命中身份表的元素（图上多、身份表少的那种反向不一致）在循环里已写入
`errors`，由末尾 `report["passed"] = all(gates) and not errors` 兜住，不需要在闸表达式里重复判断。

- [ ] **Step 5: 跑测试确认通过**

Run: `python -m pytest app/backend/tests/test_release_build.py -q`
Expected: PASS（7 passed）

Run: `python -m pytest app/backend/tests -q`
Expected: 全绿

Run: `python scripts/build_release_svg.py --floor L1 --registry app/backend/data/space_registry.json --output-dir output/_pilot_release --report-dir output/_pilot_release_reports`
Expected: 旧脚本仍能独立跑通（`passed: true`）——本任务只搬原语，尚未退役 `build_floor`

- [ ] **Step 6: 提交**

```bash
git add app/backend/app/release_build.py app/backend/app/svg_primitives.py app/backend/scripts/build_release_svg.py app/backend/tests/test_release_build.py
git commit -F .qualification/_git_msgs/p1t5_release_build.txt
```

```
feat(release): build release svg from adjudicated identity instead of serial join

Agent-Decision: 身份由调用方传入 (纯函数), 构建器不读库 —— 让"多边形跟 serial、编号跟
裁决"在同一行会合, 等数换号在结构上不可表达; 台账面积缺失时记 area_unverified 而非
失败, 因为 L2-L5 建库后主数据为空是正确状态 (决策 10)
Agent-Limitation: 旧 build_floor 与 svg/release 固定路径仍被 readiness 与既有测试使用,
Task 11 一并退役
```

---

### Task 6: 刷新包上传与 revision 生命周期

**Files:**
- Create: `app/backend/app/releases.py`
- Create: `app/backend/app/routers/revisions.py`
- Create: `app/backend/tests/test_revisions_api.py`
- Modify: `app/backend/app/revision_package.py`（追加 `peek_floor`）
- Modify: `app/backend/app/main.py:23-24`（import 元组）、`main.py:67-70`（注册循环）
- Modify: `app/backend/tests/conftest.py`（追加 `rev_env` fixture）
- Modify: `.gitignore`（第 20-23 行的运行时产物区追加一条）

**Interfaces:**
- Consumes：Task 4 的 `load_package` / `PackageError(code, message)` / `RefreshPackage`；Task 2 的 `PlanRevision`（列名见 Task 2 Step 3）与 `FloorReleasePointer`；`collaboration.lock_project_resource(db, project_id, resource, expected=None) -> int` / `advance_project_resource(db, project_id, resource) -> int` / `publish_event(db, project_id, kind, uid=None, revision=None, payload=None, *, data_changed=False) -> int`；`audit.write_audit(db, *, object_type, object_id, action, operator, before=None, after=None, reason=None, source="ui", batch_id=None)`；`common.bump_version(obj, operator)`；`config.DATA_DIR`
- Produces（Task 7–12 全部按这些名字引用）：
  - `revision_package.peek_floor(data: bytes) -> str`（只读清单取楼层令牌，非法即 `PackageError("FLOOR_MISMATCH", …)`）
  - `releases.STORAGE_ROOT: Path` = `config.DATA_DIR / "revisions"`
  - `releases.refresh_resource(floor: str) -> str` = `f"plan_refresh:{floor}"`
  - `releases.revision_dir(floor, revision_id) -> Path` / `package_file(...) -> Path` / `artifact_file(...) -> Path` / `report_file(...) -> Path`
  - `releases.store_package(floor, revision_id, data: bytes) -> Path`
  - `releases.pointer_of(db, project_id, floor) -> FloorReleasePointer | None`
  - `releases.published_revision(db, project_id, floor) -> PlanRevision | None`
  - `releases.published_geom_hashes(db, project_id, floor) -> set[str]`（该层无生效版时返回 `set()`）
  - `releases.current_artifact(db, project_id, floor) -> Path | None`（Task 11 的读路径唯一入口）
  - `releases.set_pointer(db, project_id, floor, revision_id, artifact_path) -> FloorReleasePointer`
  - `releases.mark_published(db, project_id, *, floor, revision_id, geom_hashes, package_path, artifact_path) -> PlanRevision`（**仅测试用**，见下方说明）
  - HTTP：`POST /api/revisions/packages`、`GET /api/revisions`、`GET /api/revisions/{revision_id}`、`POST /api/revisions/{revision_id}/abandon`
  - 错误码：`PACKAGE_TOO_LARGE`(413) / `REFRESH_IN_PROGRESS`(409) / `GEOMETRY_UNCHANGED`(409) / `REVISION_NOT_FOUND`(404) / `INVALID_TRANSITION`(409)
  - 事件 kind：`plan_revision_uploaded` / `plan_revision_abandoned`（Task 8/9 追加 `plan_revision_confirmed` / `plan_revision_published`）

**三个设计取舍**：

1. **楼层只从清单取，不接受表单参数。** 上传端点没有 `floor` 字段可填，因此客户端无法把一个 L3 包记到 L4 名下；代价是要在门判断之前知道层，于是需要 `peek_floor`。为什么不把几何去重门搬到路由里做：门语义（"与当前生效版几何一致即拒收"）属于包层，Task 4 已用 `load_package(current_geom_hashes=…)` 实现并测过，复制两份就会有一份跑调。
2. **`mark_published` 住在 `releases.py` 而不是测试文件**，因为 Task 6 与 Task 8 都需要"某层已有一个生效版"这个前提，而让本任务真正发布一次得等 Task 9。它直接写指针与 `published` 行、不跑发布闸，所以 Task 9 的用例必须仍然覆盖真实发布路径；Task 9 完成后它的价值就只剩"不必为前置状态搭整条链"。这是本任务里唯一的测试后门，`test_publish_replaces_pointer_set_by_mark_published` 就是专门用来证明后门没骗人的用例。
3. **`rev_env` 定义在 `conftest.py`。** 夹具只在 `conftest.py`、测试模块或插件里才会被发现；`refresh_fixture.py` 不以 `test_` 开头也不是插件，把 fixture 写进去就等于没写。

- [ ] **Step 1: 写失败测试**

创建 `app/backend/tests/test_revisions_api.py`：

```python
# -*- coding: utf-8 -*-
"""上传刷新包 → revision 生命周期 (spec §2 状态机 / §7.2 状态机 / §7.3 包去重)。"""
import io
import json
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app import events, releases
from app.models import FloorReleasePointer, PlanRevision, Space
from refresh_fixture import make_package


def upload(client, headers, data, *, filename="L3_refresh.zip"):
    return client.post("/api/revisions/packages", headers=headers,
                       files={"file": (filename, io.BytesIO(data), "application/zip")})


def test_upload_stores_package_and_opens_a_revision(client, admin, db, rev_env):
    data = make_package(floor="L3")
    r = upload(client, admin, data)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "uploaded" and body["floor"] == "L3" and body["zone_count"] == 2
    assert body["is_current"] is False and body["decided_count"] is None
    assert "revisions" in body["package_path"] and Path(body["package_path"]).is_file()
    assert Path(body["package_path"]).read_bytes() == data
    with rev_env.session() as s:
        rev = s.get(PlanRevision, body["revision_id"])
        assert rev.status == "uploaded" and rev.source_dxf == "L3_new.dxf"
        assert sorted(rev.geom_hashes) and len(rev.geom_hashes) == 2


def test_repeat_upload_is_an_idempotent_replay(client, admin, db, rev_env):
    data = make_package(floor="L3")
    first = upload(client, admin, data).json()
    second = upload(client, admin, data)
    assert second.status_code == 200 and second.json()["idempotent_replay"] is True
    assert second.json()["revision_id"] == first["revision_id"]
    with rev_env.session() as s:
        assert len(s.scalars(select(PlanRevision)).all()) == 1


def test_second_open_package_for_same_floor_is_refused(client, admin, db, rev_env):
    """一层同时只允许一个在飞刷新 (spec §7.2), 与它几何是否相同无关。"""
    upload(client, admin, make_package(floor="L3"))
    r = upload(client, admin, make_package(floor="L3", variant=1))
    assert r.status_code == 409 and r.json()["code"] == "REFRESH_IN_PROGRESS"
    assert r.json()["details"]["status"] == "uploaded"


def test_other_floor_is_not_blocked_by_an_open_revision(client, admin, db, rev_env):
    upload(client, admin, make_package(floor="L3"))
    assert upload(client, admin, make_package(floor="L4")).status_code == 200


def test_geometry_equal_to_current_release_is_rejected(client, admin, db, rev_env):
    """包去重闸: 同几何二次上传拒收 (spec §7.3)。422 因为它跟其它包错误同一类。"""
    data = make_package(floor="L3")
    rev_env.mark_published(floor="L3", data=data, geom_hashes=sorted(_load(data).geom_hashes))
    r = upload(client, admin, make_package(floor="L3", variant=2))
    assert r.status_code == 422 and r.json()["code"] == "GEOMETRY_UNCHANGED"
    with rev_env.session() as s:
        assert s.scalar(select(func.count()).select_from(PlanRevision)) == 1


def test_a_changed_geometry_publishes_a_new_revision(client, admin, db, rev_env):
    data = make_package(floor="L3")
    rev_env.mark_published(floor="L3", data=data,
                           geom_hashes=sorted(_load(data).geom_hashes))
    r = upload(client, admin, make_package(floor="L3", variant=3, shift_geometry=True))
    assert r.status_code == 200, r.text


def test_oversized_package_is_rejected_before_parsing(client, admin, db, rev_env, monkeypatch):
    from app.routers import revisions
    monkeypatch.setattr(revisions, "MAX_UPLOAD_BYTES", 1024)
    r = upload(client, admin, make_package(floor="L3"))
    assert r.status_code == 413 and r.json()["code"] == "PACKAGE_TOO_LARGE"


@pytest.mark.parametrize("tamper,code", [
    ("", ""), ("L3_base.svg", "MANIFEST_MISMATCH")])
def test_broken_package_returns_envelope_code(client, admin, db, rev_env, tamper, code):
    data = make_package(floor="L3", tamper=tamper) if tamper else b"not a zip at all"
    r = upload(client, admin, data)
    assert r.status_code == 422
    assert r.json()["code"] == (code or "PACKAGE_UNSAFE")
    assert "traceback" not in r.text.lower()


def test_viewer_cannot_upload_and_admin_can_read(client, admin, viewer, db, rev_env):
    assert upload(client, viewer, make_package(floor="L3")).status_code == 403
    body = upload(client, admin, make_package(floor="L3")).json()
    assert client.get(f"/api/revisions/{body['revision_id']}",
                      headers=viewer).status_code == 200
    assert client.get("/api/revisions", headers=viewer).status_code == 200


def test_upload_does_not_move_pointer_or_data_revision(client, admin, db, rev_env):
    """uploaded 不切指针、不算数据变更 (spec §7.2): 刷新完成前线上维持原状。"""
    with rev_env.session() as s:
        before = events.cursor_state(s, rev_env.project_id)
    upload(client, admin, make_package(floor="L3"))
    with rev_env.session() as s:
        after = events.cursor_state(s, rev_env.project_id)
        assert s.get(FloorReleasePointer, (rev_env.project_id, "L3")) is None
    assert after["cursor"] == before["cursor"] + 1
    assert after["data_revision"] == before["data_revision"]


def test_abandon_closes_revision_and_leaves_pointer(client, admin, db, rev_env):
    body = upload(client, admin, make_package(floor="L3")).json()
    r = client.post(f"/api/revisions/{body['revision_id']}/abandon", headers=admin,
                    json={"reason": "图纸拿错了"})
    assert r.status_code == 200 and r.json()["status"] == "abandoned"
    # 放弃后同一份包可以重新开启一次刷新
    assert upload(client, admin, make_package(floor="L3")).status_code == 200


def test_abandoning_a_published_revision_is_refused(client, admin, db, rev_env):
    data = make_package(floor="L3")
    rid = rev_env.mark_published(floor="L3", data=data, geom_hashes=sorted(_load(data).geom_hashes))
    r = client.post(f"/api/revisions/{rid}/abandon", headers=admin, json={})
    assert r.status_code == 409 and r.json()["code"] == "INVALID_TRANSITION"


def test_unknown_revision_returns_404_envelope(client, admin, db, rev_env):
    assert client.get("/api/revisions/0000000000000000", headers=admin).json()["code"] \
        == "REVISION_NOT_FOUND"
    assert client.post("/api/revisions/0000000000000000/abandon", headers=admin,
                       json={}).json()["code"] == "REVISION_NOT_FOUND"


def _load(data: bytes):
    from app.revision_package import load_package
    return load_package(data)
```

本任务用到的 `rev_env` 表面是：`rev_env.project_id`、`rev_env.session()`、`rev_env.mark_published(...)`（Step 3 实现）。

在 `app/backend/tests/conftest.py` 末尾追加（Step 1 的一部分，先让它红）：

```python
@pytest.fixture()
def rev_env(db):
    """刷新流程用例专用隔离层: 只用 L3/L4, 收尾连盘带库清干净。

    现有 296 个后端测试共用这一个 session 级库, 而 test_codes.py 断言 active 空间恰好 97 个
    (全部在 L1/B1), 所以本夹具只碰 L3/L4, 且必须把 L3/L4 上新建的 Space 与 revision、
    裁决行、指针、落盘包一起删掉 —— 少清一类, 就会有一条与本任务无关的老测试变红。
    """
    raise NotImplementedError
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest app/backend/tests/test_revisions_api.py -q`
Expected: FAIL —— `ModuleNotFoundError: No module named 'app.routers.revisions'`；`rev_env` 用例报 `NotImplementedError`

Run: `python -m pytest app/backend/tests/test_codes.py -q`
Expected: PASS（这一步还没动种子）

- [ ] **Step 3: 实现存储层与上传路由**

创建 `app/backend/app/releases.py`：

```python
"""刷新包/发布产物的落盘布局, 与"当前生效版"指针的唯一读写处 (spec §2)。"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .models import FloorReleasePointer, PlanRevision

STORAGE_ROOT = config.DATA_DIR / "revisions"
OPEN_STATES = ("uploaded", "adjudicating", "confirmed")


def refresh_resource(floor: str) -> str:
    return f"plan_refresh:{floor}"


def revision_dir(floor: str, revision_id: str) -> Path:
    return STORAGE_ROOT / floor / revision_id


def package_file(floor: str, revision_id: str) -> Path:
    return revision_dir(floor, revision_id) / "package.zip"


def artifact_file(floor: str, revision_id: str) -> Path:
    return revision_dir(floor, revision_id) / f"{floor}_release.svg"


def report_file(floor: str, revision_id: str) -> Path:
    # 文件名与 release_build 写出的 {floor}_release_report.json 逐字一致 (Task 9 读它当证据)
    return revision_dir(floor, revision_id) / f"{floor}_release_report.json"


def store_package(floor: str, revision_id: str, data: bytes) -> Path:
    """内容寻址 ⇒ 同字节必同路径, 写临时文件再改名, 不给并发留半截包。"""
    target = package_file(floor, revision_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".tmp-{os.getpid()}")
    tmp.write_bytes(data)
    tmp.replace(target)
    return target


def pointer_of(db: Session, project_id: str, floor: str) -> FloorReleasePointer | None:
    return db.get(FloorReleasePointer, (project_id, floor))


def published_revision(db: Session, project_id: str, floor: str) -> PlanRevision | None:
    pointer = pointer_of(db, project_id, floor)
    return db.get(PlanRevision, pointer.revision_id) if pointer else None


def published_geom_hashes(db: Session, project_id: str, floor: str) -> set[str]:
    revision = published_revision(db, project_id, floor)
    return set(revision.geom_hashes) if revision else set()


def current_artifact(db: Session, project_id: str, floor: str) -> Path | None:
    """读路径唯一入口 (Task 11): 无指针或文件已不在 ⇒ None, 绝不回退到某个固定目录。"""
    pointer = pointer_of(db, project_id, floor)
    if pointer is None:
        return None
    path = Path(pointer.artifact_path)
    return path if path.is_file() else None


def set_pointer(db: Session, project_id: str, floor: str, revision_id: str,
                artifact_path: Path | str) -> FloorReleasePointer:
    pointer = pointer_of(db, project_id, floor)
    if pointer is None:
        pointer = FloorReleasePointer(project_id=project_id, floor=floor)
        db.add(pointer)
    pointer.revision_id = revision_id
    pointer.artifact_path = str(artifact_path)
    pointer.published_at = datetime.now(timezone.utc)
    db.flush()
    return pointer


def mark_published(db: Session, project_id: str, *, floor: str, revision_id: str,
                   geom_hashes: list[str], package_path: Path | str,
                   artifact_path: Path | str, source_dxf: str = "x.dxf",
                   zone_count: int = 0) -> PlanRevision:
    """**测试后门**: 直接把某层置成"已有生效版", 不跑发布闸。

    存在的理由: Task 6/8 的前置状态是"该层有一个已发布 revision", 而真正发布要等 Task 9。
    Task 9 的用例仍然覆盖真实发布路径, 并专门断言新发布会替换本函数留下的指针。
    """
    revision = PlanRevision(project_id=project_id, revision_id=revision_id, floor=floor,
                            status="published", source_dxf=source_dxf, dxf_sha256="0" * 64,
                            zone_count=zone_count, geom_hashes=list(geom_hashes), files={},
                            package_path=str(package_path), published_at=datetime.now(timezone.utc),
                            updated_by="test")
    db.add(revision)
    db.flush()
    set_pointer(db, project_id, floor, revision_id, artifact_path)
    return revision
```

在 `app/backend/app/revision_package.py` 末尾追加：

```python
def peek_floor(data: bytes) -> str:
    """只读清单里的楼层令牌 —— 上传端点要先知道是哪一层, 才能取该层生效版几何。

    这里就校验令牌: `floor` 会参与落盘路径 (releases.revision_dir), 而 `load_package` 里
    的令牌校验发生在读底图之后, 拿不到"先于任何路径使用"的保证。两处都查不是重复:
    本函数只保证不穿越, 完整核验仍由 load_package 负责。
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise PackageError("PACKAGE_UNSAFE", f"不是合法 zip: {exc}") from exc
    with zf:
        names = _checked_names(zf)
        if MANIFEST not in names:
            raise PackageError("MANIFEST_MISMATCH", f"包内缺 {MANIFEST}")
        try:
            manifest = json.loads(zf.read(MANIFEST))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PackageError("MANIFEST_MISMATCH", f"清单无法解析: {exc}") from exc
    floor = str(manifest.get("floor") or "")
    if not FLOOR_TOKEN_RX.match(floor):
        raise PackageError("FLOOR_MISMATCH", f"非法楼层令牌: {floor!r}")
    return floor
```

创建 `app/backend/app/routers/revisions.py`：

```python
"""平面图刷新流程 REST 面 (spec §2)。本任务：上传、查询、放弃。裁决/confirm/publish 见 Task 7–9。"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import releases
from ..audit import write_audit
from ..collaboration import advance_project_resource, publish_event
from ..common import bump_version
from ..config import PAGE_SIZE_DEFAULT, PAGE_SIZE_MAX
from ..db import get_db
from ..models import FloorReleasePointer, PlanRevision, SpaceAdjudication
from ..revision_package import PackageError, load_package, peek_floor
from ..security import ROLE_ADMIN, current_user, require_roles

router = APIRouter(prefix="/api/revisions", tags=["revisions"])

# 实测单层包产物 ≈2.6 MB (base svg 870 KB + coded svg 872 KB + 核对页 870 KB), zip 后更小;
# 上限 16 MB 是给未来多层包留余量, 与解压侧的 MAX_TOTAL_BYTES 各自独立。
MAX_UPLOAD_BYTES = 16 * 1024 * 1024


def _owned(db: Session, project_id: str, revision_id: str) -> PlanRevision:
    rev = db.get(PlanRevision, revision_id)
    if rev is None or rev.project_id != project_id:
        raise HTTPException(404, detail={"code": "REVISION_NOT_FOUND", "message": "刷新包不存在"})
    return rev


def _dict(db: Session, rev: PlanRevision, *, refresh_version: int | None = None, **extra) -> dict:
    pointer = db.get(FloorReleasePointer, (rev.project_id, rev.floor))
    package = Path(rev.package_path)
    decided = db.scalar(select(func.count()).select_from(SpaceAdjudication).where(
        SpaceAdjudication.revision_id == rev.revision_id)) if rev.status != "uploaded" else None
    out = {"revision_id": rev.revision_id, "floor": rev.floor, "status": rev.status,
           "source_dxf": rev.source_dxf, "dxf_sha256": rev.dxf_sha256,
           "drawn_date": rev.drawn_date, "packaged_by": rev.packaged_by,
           "zone_count": rev.zone_count, "decided_count": decided,
           "package_path": package.as_posix(), "package_size_bytes": package.stat().st_size,
           "created_at": rev.created_at.isoformat(),
           "confirmed_at": rev.confirmed_at.isoformat() if rev.confirmed_at else None,
           "published_at": rev.published_at.isoformat() if rev.published_at else None,
           "is_current": bool(pointer and pointer.revision_id == rev.revision_id)}
    if refresh_version is not None:
        out["refresh_version"] = refresh_version
    return {**out, **extra}


@router.post("/packages")
def upload_package(file: UploadFile = File(...),
                   user=Depends(require_roles(ROLE_ADMIN)),
                   db: Session = Depends(get_db)):
    # multipart 已落临时盘, 这里仍按既有导入接口的方式限制单次读入内存的字节数。
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, detail={"code": "PACKAGE_TOO_LARGE",
                                         "message": f"刷新包超过 {MAX_UPLOAD_BYTES // 1048576}MB 上限"})
    try:
        floor = peek_floor(data)
    except PackageError as exc:
        raise HTTPException(422, detail={"code": exc.code, "message": exc.message})
    open_rev = db.scalar(select(PlanRevision).where(
        PlanRevision.project_id == user.project_id, PlanRevision.floor == floor,
        PlanRevision.status.in_(releases.OPEN_STATES)))
    if open_rev is not None:
        # 在飞包优先于几何门: 先告诉管理员"那层还有一次没走完的刷新"才是可执行的信息。
        # 重传同一份字节不算第二包, 算重放 (下面 existing 分支)。
        stored = Path(open_rev.package_path)
        if not (stored.is_file() and stored.read_bytes() == data):
            raise HTTPException(409, detail={
                "code": "REFRESH_IN_PROGRESS",
                "message": f"{floor} 已有进行中的刷新包，请先完成或放弃它",
                "details": {"revision_id": open_rev.revision_id, "status": open_rev.status}})
    try:
        current = releases.published_geom_hashes(db, user.project_id, floor)
        pkg = load_package(data, current_geom_hashes=current)
    except PackageError as exc:
        raise HTTPException(422, detail={"code": exc.code, "message": exc.message})
    existing = db.get(PlanRevision, pkg.revision_id)
    if existing is not None and existing.project_id != user.project_id:
        raise HTTPException(409, detail={"code": "REVISION_CLASH",
                                         "message": "同内容包属于另一个项目",
                                         "details": {"revision_id": pkg.revision_id}})
    if existing is not None:
        if existing.status != "abandoned":
            return _dict(db, existing, idempotent_replay=True)
        existing.status = "uploaded"        # 放弃后重传同一包 = 重新开启一次刷新
        bump_version(existing, user.username)
        write_audit(db, object_type="plan_revision", object_id=existing.revision_id,
                    action="reopen", operator=user.username, source="pipeline",
                    after={"status": "uploaded"})
        rev = existing
    else:
        path = releases.store_package(pkg.floor, pkg.revision_id, data)
        rev = PlanRevision(project_id=user.project_id, revision_id=pkg.revision_id, floor=pkg.floor,
                           status="uploaded", source_dxf=pkg.source_dxf[:256],
                           dxf_sha256=pkg.dxf_sha256, drawn_date=pkg.drawn_date,
                           packaged_by=pkg.packaged_by, zone_count=pkg.zone_count,
                           geom_hashes=sorted(pkg.geom_hashes), files=dict(pkg.files),
                           package_path=path.as_posix(), updated_by=user.username)
        db.add(rev)
        write_audit(db, object_type="plan_revision", object_id=rev.revision_id, action="upload",
                    operator=user.username, source="pipeline",
                    after={"floor": rev.floor, "status": rev.status, "source_dxf": rev.source_dxf,
                           "dxf_sha256": rev.dxf_sha256, "zone_count": rev.zone_count})
    version = advance_project_resource(db, user.project_id, releases.refresh_resource(rev.floor))
    publish_event(db, user.project_id, "plan_revision_uploaded",
                  payload={"revision_id": rev.revision_id, "floor": rev.floor}, data_changed=False)
    db.commit()
    return _dict(db, rev, refresh_version=version)


@router.get("")
def list_revisions(floor: str | None = None, status: str | None = None,
                   page: int = Query(1, ge=1),
                   page_size: int = Query(PAGE_SIZE_DEFAULT, ge=1, le=PAGE_SIZE_MAX),
                   user=Depends(current_user), db: Session = Depends(get_db)):
    query = select(PlanRevision).where(PlanRevision.project_id == user.project_id)
    if floor:
        query = query.where(PlanRevision.floor == floor)
    if status:
        query = query.where(PlanRevision.status == status)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(query.order_by(PlanRevision.created_at.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    return {"total": total, "page": page, "page_size": page_size,
            "items": [_dict(db, r) for r in rows]}


@router.get("/{revision_id}")
def get_revision(revision_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    rev = _owned(db, user.project_id, revision_id)
    out = _dict(db, rev)
    out["files"] = dict(rev.files)
    return out


@router.post("/{revision_id}/abandon")
def abandon_revision(revision_id: str, body: AbandonBody,
                     user=Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    rev = _owned(db, user.project_id, revision_id)
    if rev.status in ("published", "superseded"):
        raise HTTPException(409, detail={
            "code": "INVALID_TRANSITION", "message": "已发布版本请改用回滚，不能放弃",
            "details": {"status": rev.status}})
    if rev.status != "abandoned":
        rev.status = "abandoned"
        bump_version(rev, user.username)
        write_audit(db, object_type="plan_revision", object_id=rev.revision_id, action="abandon",
                    operator=user.username, source="pipeline", reason=body.reason,
                    after={"status": "abandoned"})
        advance_project_resource(db, user.project_id, releases.refresh_resource(rev.floor))
        publish_event(db, user.project_id, "plan_revision_abandoned",
                      payload={"revision_id": rev.revision_id, "floor": rev.floor},
                      data_changed=False)
        db.commit()
    return _dict(db, rev)
```

其中 `AbandonBody` 定义在同一个文件里（跟 `list_revisions` 一起放在文件顶部常量区下方）：

```python
class AbandonBody(BaseModel):
    reason: str | None = Field(default=None, max_length=256)
```

注册路由，改 `app/backend/app/main.py`：L23-24 的 import 元组加 `revisions`（`nodes, revisions, spaces`），L67-70 的注册循环在 `spaces.router` 之后加 `revisions.router,`。

`.gitignore` 第 20-23 行的运行时数据库区块之后追加：

```
# 刷新包与发布产物（内容寻址，随数据库卷走，不入库）
app/backend/data/revisions/
```

`rev_env` 换成真实现（`app/backend/tests/conftest.py`）：

```python
class _RefreshEnv:
    """`rev_env` 的实现。每个方法自开自关一个短会话, 不与 TestClient 的请求会话交错;
    `mark_published` 返回 revision_id 字符串而不是 ORM 对象, 避免 commit 后对象过期。"""
    FLOORS = ("L3", "L4")

    def __init__(self, project_id):
        self.project_id = project_id

    def session(self):
        from app.db import SessionLocal
        return SessionLocal()

    def mark_published(self, *, floor, data, geom_hashes, revision_id=None, artifact_text="<svg/>"):
        from app import releases
        from app.db import SessionLocal
        from app.revision_package import load_package
        pkg = load_package(data)
        rid = revision_id or pkg.revision_id
        path = releases.store_package(floor, rid, data)
        artifact = releases.artifact_file(floor, rid)
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_text(artifact_text, encoding="utf-8")
        with SessionLocal() as s:
            releases.mark_published(s, self.project_id, floor=floor, revision_id=rid,
                                    geom_hashes=geom_hashes, package_path=path,
                                    artifact_path=artifact, source_dxf=pkg.source_dxf,
                                    zone_count=pkg.zone_count)
            s.commit()
        return rid

    def cleanup(self):
        import shutil
        from sqlalchemy import delete, select
        from app import releases
        from app.db import SessionLocal
        from app.models import (FloorReleasePointer, PlanRevision, ShopLease, ShopRevision,
                                Space, SpaceAdjudication)
        floors = self.FLOORS
        with SessionLocal() as s:
            open_revisions = select(PlanRevision.revision_id).where(PlanRevision.floor.in_(floors))
            s.execute(delete(SpaceAdjudication).where(
                SpaceAdjudication.revision_id.in_(open_revisions)))
            s.execute(delete(FloorReleasePointer).where(FloorReleasePointer.floor.in_(floors)))
            s.execute(delete(PlanRevision).where(PlanRevision.floor.in_(floors)))
            uids = list(s.scalars(select(Space.space_uid).where(Space.floor.in_(floors))))
            if uids:
                s.execute(delete(ShopLease).where(ShopLease.space_uid.in_(uids)))
                s.execute(delete(ShopRevision).where(ShopRevision.space_uid.in_(uids)))
                s.execute(delete(Space).where(Space.space_uid.in_(uids)))
            s.commit()
        for floor in floors:
            shutil.rmtree(releases.STORAGE_ROOT / floor, ignore_errors=True)


@pytest.fixture()
def rev_env():
    """刷新流程用例的隔离层: 只用 L3/L4 这两层 (296 个既有测试没有一个碰它们)。

    两头都清: 上一次用例留下的东西不该成为本次的前提。删除顺序按外键来:
    裁决 → 指针 → revision, 空间先删 shop_leases / shop_revisions 再删 spaces,
    否则 PostgreSQL 会报 FK 违反。L1/B1 的 97 个种子空间绝不触碰。
    """
    from app.config import PROJECT_ID
    env = _RefreshEnv(PROJECT_ID)
    env.cleanup()
    try:
        yield env
    finally:
        env.cleanup()
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest app/backend/tests/test_revisions_api.py -q`
Expected: PASS（14 passed）。若 `test_upload_stores_package_and_opens_a_revision` 因 Windows 路径
分隔符不过, 先确认 `package_path` 已统一用 `.as_posix()` 写入; 仍不过就只改测试断言
(`Path(body["package_path"]).is_file()`), 不改生产代码去迁就字符串比较。

Run: `python -m pytest app/backend/tests -q`
Expected: 全绿（`test_codes.py` 的 97 断言仍过 = `rev_env` 的收尾清单有效）

- [ ] **Step 5: 提交**

```bash
git add app/backend/app/releases.py app/backend/app/revision_package.py app/backend/app/routers/revisions.py app/backend/app/main.py app/backend/tests/test_revisions_api.py app/backend/tests/conftest.py .gitignore
git commit -F .qualification/_git_msgs/p1t6_upload.txt
```

```
feat(api): accept refresh packages as immutable revisions with per-floor pointers

Agent-Decision: 一层同时只允许一个在飞 revision, 且楼层只从包内清单取 —— 让"两个管理员
同时刷同一层"在入口就被拒, 而不是到发布时才互相覆盖; GEOMETRY_UNCHANGED 的比较对象是
该层生效版而非任意已发布包
Agent-Limitation: mark_published 是测试后门, 真实发布路径与它的关系由 Task 9 的
publish_replaces_pointer_set_by_mark_published 用例证明; 上传只落盘不改主数据
```

独立验证：`git log --oneline -1` 应出现新提交，`git status --porcelain` 应只剩后续任务的文件。

---

### Task 7: 人工裁决读写（分区视图 + 整批落库）

**Files:**
- Create: `app/backend/app/adjudication.py`
- Modify: `app/backend/app/routers/revisions.py`（追加两个端点与两个 body 模型；`upload_package` 的幂等重放分支补 2 行）
- Test: `app/backend/tests/test_revisions_api.py`（追加 13 个用例与 `make_space` 助手；文件头 import 补 `AuditLog, SpaceAdjudication`）

**Interfaces:**
- Consumes：Task 6 的 `releases.refresh_resource(floor)` / `releases.published_revision(db, pid, floor)`；Task 4 的 `load_package` / `zone_serials` / `parse_suggestions` / `RefreshPackage.text(name)`（包内根件名 `{floor}_base.svg`，mapping 件以 `_shop_mapping.csv` 后缀定位）；Task 2 的 `PlanRevision` / `SpaceAdjudication`（列名见 Task 2 Step 3，含 `proposed_space_code` / `proposed_leasing_code`）；Task 3 的 `code_contract.valid_space_code` / `valid_leasing_code`；`collaboration.lock_project_resource(db, pid, resource, expected=None)` / `advance_project_resource` / `resource_version(db, pid, resource)` / `publish_event`；`audit.write_audit`；`common.bump_version`。
- Produces（Task 8/9/10 与 Plan 3 的裁决页全部按这些名字引用）：
  - `adjudication.OUTCOMES = ("adopted_suggestion", "manual_code", "new_space", "not_on_plan")`
  - `adjudication.EDITABLE_STATES = ("uploaded", "adjudicating")`
  - `adjudication.package_of(rev: PlanRevision) -> RefreshPackage`
  - `adjudication.serials(pkg: RefreshPackage) -> list[str]`（文档顺序 + 去重）
  - `adjudication.suggestion_index(pkg) -> dict[str, dict]`（`zone_serial` → 建议行）
  - `adjudication.claims_of(db, revision_id) -> dict[str, SpaceAdjudication]`（`zone_serial` → 裁决行）
  - `adjudication.previous_bindings(db, project_id, floor) -> dict[str, tuple[str, str]]`（`zone_serial` → `(space_uid, space_code)`）
  - `adjudication.pending_spaces(db, project_id, floor, revision_id) -> list[dict]`（§3.2 未落图队列）
  - `adjudication.zone_view(db, project_id, rev) -> dict`（GET 的响应体，键见 Step 3）
  - `adjudication.apply_adjudications(db, user, rev, rows: list[dict], *, expected_version: int | None = None) -> dict`（**不 commit**，事务边界留在路由层）
  - HTTP：`GET /api/revisions/{revision_id}/zones`、`PUT /api/revisions/{revision_id}/adjudications`
  - 错误码：`UNKNOWN_ZONE` / `DUPLICATE_SERIAL` / `BAD_OUTCOME` / `SUGGESTION_NOT_ADOPTABLE` / `ADOPTION_IS_SERVER_RESOLVED` / `UID_NOT_CLAIMABLE` / `MANUAL_CODE_TAKES_NO_PROPOSAL` / `NEW_SPACE_TAKES_NO_UID` / `PROPOSED_CODE_REQUIRED` / `BAD_PROPOSED_CODE` / `NOT_ON_PLAN_TAKES_NO_CODE`（以上 422）、`UID_CLAIMED` / `INVALID_TRANSITION` / `VERSION_CONFLICT` / `PACKAGE_LOST` / `PACKAGE_DRIFT` / `PACKAGE_INCOMPLETE`（以上 409）
  - 事件 kind：`plan_adjudications_saved`（`data_changed=False`）；审计 `action="adjudicate"`、`source="adjudication"`

**四个取舍，都要写进代码注释**：

1. **`adopted_suggestion` 的 uid 由服务端解析，请求里出现 `space_uid` 直接 422。** "采纳建议"的定义是接受管线在 mapping 表里给出的 `空间编码`，所以解析路径是：建议 `space_code` →（大小写不敏感）本层 active `Space` → uid。允许客户端顺手塞 uid 就等于给它一条"名义上采纳、实际改身份"的旁路；而建议必须落在已有主数据行上，则保证"建议"不能凭空造出一个身份（决策 1）。库里没有对应铺位时采纳失败并提示改用"新建铺位"，这正是 L2–L5 首次建库的实况 —— 那时库是空的，192 项有唯一建议的分区也得逐一点"新建"或先导入主数据。
2. **整批校验通过后才落库。** 半途失败会留下"部分分区已判、部分未判"的表，而 Task 8 的零悬挂闸只比较行数与分区数，会把这种半成品误读成"判完了"。因此校验与写入分离成两个循环，任何 422/409 抛出时 ORM 里一行未动。
3. **CAS 用 `plan_refresh:{floor}` 资源位，与 Task 6 上传用的是同一个。** 裁决页拿到 `refresh_version` 再回提，两个管理员同时判同一层时后提交者拿到 `VERSION_CONFLICT` 而不是静默覆盖。锁在读校验之前取，但主数据仍可能在两个管理员手中被改（改号走的是 `shop_structure` 资源位，不同锁）；这个竞态留给 Task 8 的 confirm 闸与 Task 9 的发布闸兜底 —— 裁决可以错，发布不能错。
4. **`outcome=None` 是显式撤销，不在本次请求里的 serial 保持原状。** 引导式沿走廊走（§3.1）要反复改判同一个分区，"整表覆盖"会让并发页面上的他人判定被静默清掉，"只增不删"又让改判无处可去。

- [ ] **Step 1: 写失败测试**

在 `app/backend/tests/test_revisions_api.py` 末尾追加（顶部 import 区把 `from app.models import FloorReleasePointer, PlanRevision, Space` 改为 `from app.models import AuditLog, FloorReleasePointer, PlanRevision, Space, SpaceAdjudication`）：

```python
def adjudicate(client, headers, rid, rows, *, expected_version=None):
    body = {"adjudications": rows}
    if expected_version is not None:
        body["expected_version"] = expected_version
    return client.put(f"/api/revisions/{rid}/adjudications", headers=headers, json=body)


def zones(client, headers, rid):
    r = client.get(f"/api/revisions/{rid}/zones", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def open_revision(client, admin, floor="L3"):
    return upload(client, admin, make_package(floor=floor)).json()["revision_id"]


def make_space(*, code, floor="L3", status="active", leasing="L101"):
    """直接落一个 Space 行: 走 POST /api/spaces 需要租约头, 那是与本任务无关的复杂度。

    svg_element_id 一律带 TEST, 且层固定在 L3/L4 —— 两者都是 `rev_env.cleanup()` 的回收条件,
    少一个条件就会让 test_codes.py 的"97 个 active 空间"断言变红。
    """
    from app.config import PROJECT_ID
    from app.collaboration import initialize_shop
    from app.db import SessionLocal
    from app.models import Space
    with SessionLocal() as s:
        sp = Space(project_id=PROJECT_ID, space_code=code, leasing_code=leasing, floor=floor,
                   status=status, svg_element_id=f"TEST-{code}", svg_file=f"{floor}_release.svg",
                   updated_by="test")
        s.add(sp)
        s.flush()
        initialize_shop(s, sp)
        s.commit()
        return sp.space_uid


def test_zone_view_lists_document_order_and_states(client, admin, rev_env):
    rid = open_revision(client, admin)
    body = zones(client, admin, rid)
    assert body["zone_count"] == 2 and body["adjudicated_count"] == 0
    assert body["refresh_version"] == 1                        # Task 6 上传时已 advance 一次
    assert [i["zone_serial"] for i in body["items"]] == ["L3-ZONE-01", "L3-ZONE-02"]
    assert [i["state"] for i in body["items"]] == ["unique", "multi"]
    assert body["items"][0]["suggested_space_code"] == "L3-SHOP-101"
    assert body["items"][1]["how"] == "分区内有 2 个编号文字"
    assert body["items"][0]["adjudication"] is None
    assert body["provenance"]["source_dxf"] == "L3_new.dxf"
    assert body["pending_spaces"] == []


def test_adopting_a_suggestion_resolves_the_uid_server_side(client, admin, rev_env):
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "adopted_suggestion"}])
    assert r.status_code == 200, r.text
    with rev_env.session() as s:
        adj = s.scalar(select(SpaceAdjudication).where(SpaceAdjudication.revision_id == rid))
        assert adj.outcome == "adopted_suggestion" and adj.space_uid == uid
        assert adj.cad_code == "NL101"                        # 图纸原文自动留痕
        assert adj.proposed_space_code is None and adj.adjudicated_by == "admin"
        log = s.scalar(select(AuditLog).where(AuditLog.object_id == rid,
                                              AuditLog.action == "adjudicate"))
        assert log.source == "adjudication"


def test_client_supplied_uid_is_rejected_on_adoption(client, admin, rev_env):
    """采纳的含义是接受管线建议; 收下客户端塞进来的 uid 就是留一条静默改身份的旁路。"""
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "adopted_suggestion",
                                         "space_uid": uid}])
    assert r.status_code == 422 and r.json()["code"] == "ADOPTION_IS_SERVER_RESOLVED"


def test_non_unique_suggestion_cannot_be_adopted(client, admin, rev_env):
    make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-02", "outcome": "adopted_suggestion"}])
    assert r.status_code == 422 and r.json()["code"] == "SUGGESTION_NOT_ADOPTABLE"
    assert r.json()["details"]["state"] == "multi"


def test_adoption_needs_a_master_data_row_to_land_on(client, admin, rev_env):
    """库里没有 L3-SHOP-101 时采纳必须失败: 建议不得凭空变成身份 (决策 1)。"""
    rid = open_revision(client, admin)
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "adopted_suggestion"}])
    assert r.status_code == 422 and r.json()["code"] == "SUGGESTION_NOT_ADOPTABLE"
    assert r.json()["details"]["suggested_space_code"] == "L3-SHOP-101"


def test_manual_code_only_claims_an_active_space_on_the_same_floor(client, admin, rev_env):
    rid = open_revision(client, admin)
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "manual_code",
                                         "space_uid": "00000000-0000-0000-0000-000000000000"}])
    assert r.status_code == 422 and r.json()["code"] == "UID_NOT_CLAIMABLE"
    assert r.json()["details"]["reason"] == "not_found"
    elsewhere = make_space(code="L4-SHOP-101", floor="L4", leasing="L401")
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "manual_code",
                                         "space_uid": elsewhere}])
    assert r.json()["details"]["reason"] == "floor_mismatch"
    gone = make_space(code="L3-SHOP-109", status="archived")
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "manual_code",
                                         "space_uid": gone}])
    assert r.status_code == 422 and r.json()["details"]["reason"] == "archived"


def test_new_space_stores_proposed_codes_and_no_uid(client, admin, rev_env):
    rid = open_revision(client, admin)
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-02", "outcome": "new_space",
                                         "proposed_space_code": "L3-SHOP-140a",
                                         "proposed_leasing_code": "L140a"}])
    assert r.status_code == 200, r.text
    with rev_env.session() as s:
        adj = s.scalar(select(SpaceAdjudication).where(SpaceAdjudication.zone_serial == "L3-ZONE-02"))
        assert adj.space_uid is None and adj.proposed_space_code == "L3-SHOP-140a"
    for bad, code in (({"proposed_space_code": "L3-SHOP-140"}, "PROPOSED_CODE_REQUIRED"),
                      ({"proposed_space_code": "L3-SHOP-140-1", "proposed_leasing_code": "L140-1"},
                       "BAD_PROPOSED_CODE"),
                      ({"space_uid": make_space(code="L3-SHOP-101")}, "NEW_SPACE_TAKES_NO_UID")):
        r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-02", "outcome": "new_space", **bad}])
        assert r.status_code == 422 and r.json()["code"] == code, code


def test_one_uid_cannot_be_claimed_by_two_serials(client, admin, rev_env):
    """等数换号的静默错配就靠这条挡住 (spec §5 闸 2), 它与 DB 的 uq_adj_uid 互为备份。"""
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    assert adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "manual_code",
                                            "space_uid": uid}]).status_code == 200
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-02", "outcome": "manual_code",
                                         "space_uid": uid}])
    assert r.status_code == 409 and r.json()["code"] == "UID_CLAIMED"
    assert r.json()["details"]["zone_serial"] == "L3-ZONE-01"
    with rev_env.session() as s:
        rows = s.scalars(select(SpaceAdjudication).order_by(SpaceAdjudication.zone_serial)).all()
        assert [x.outcome for x in rows] == ["manual_code"]          # 第二次提交一行未写


def test_retract_is_explicit_and_unlisted_serials_survive(client, admin, rev_env):
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    assert adjudicate(client, admin, rid, [
        {"zone_serial": "L3-ZONE-01", "outcome": "manual_code", "space_uid": uid},
        {"zone_serial": "L3-ZONE-02", "outcome": "not_on_plan"}]).status_code == 200
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-02", "outcome": None}])
    assert r.status_code == 200 and r.json()["adjudicated_count"] == 1
    with rev_env.session() as s:
        rows = s.scalars(select(SpaceAdjudication).order_by(SpaceAdjudication.zone_serial)).all()
        assert [x.zone_serial for x in rows] == ["L3-ZONE-01"]
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-02", "outcome": "not_on_plan",
                                         "proposed_leasing_code": "L140a"}])
    assert r.status_code == 422 and r.json()["code"] == "NOT_ON_PLAN_TAKES_NO_CODE"


def test_saving_moves_to_adjudicating_and_cas_protects_two_editors(client, admin, rev_env):
    make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    first = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01",
                                             "outcome": "adopted_suggestion"}])
    assert first.status_code == 200 and first.json()["status"] == "adjudicating"
    version = first.json()["refresh_version"]
    stale = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "not_on_plan"}],
                       expected_version=version)
    assert stale.status_code == 409 and stale.json()["code"] == "VERSION_CONFLICT"
    ok = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "not_on_plan"}],
                    expected_version=version + 1)
    assert ok.status_code == 200 and ok.json()["refresh_version"] == version + 2
    with rev_env.session() as s:
        assert s.get(PlanRevision, rid).status == "adjudicating"


def test_one_bad_row_blocks_the_whole_batch(client, admin, rev_env):
    """半成品裁决会被 confirm 闸的"分区数 == 裁决数"读成"判完了", 所以必须整批原子。"""
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    r = adjudicate(client, admin, rid, [
        {"zone_serial": "L3-ZONE-01", "outcome": "manual_code", "space_uid": uid},
        {"zone_serial": "L3-ZONE-99", "outcome": "not_on_plan"}])
    assert r.status_code == 422 and r.json()["code"] == "UNKNOWN_ZONE"
    with rev_env.session() as s:
        assert s.scalar(select(func.count()).select_from(SpaceAdjudication).where(
            SpaceAdjudication.revision_id == rid)) == 0


def test_published_revision_refuses_adjudication_and_viewer_can_only_read(client, admin, viewer, rev_env):
    data = make_package(floor="L3")
    rid = rev_env.mark_published(floor="L3", data=data, geom_hashes=sorted(_load(data).geom_hashes))
    r = adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "not_on_plan"}])
    assert r.status_code == 409 and r.json()["code"] == "INVALID_TRANSITION"
    assert adjudicate(client, viewer, rid, [
        {"zone_serial": "L3-ZONE-01", "outcome": "not_on_plan"}]).status_code == 403
    assert zones(client, viewer, rid)["items"][0]["zone_serial"] == "L3-ZONE-01"


def test_reupload_restores_a_missing_package_file(client, admin, rev_env):
    """revisions/ 被当缓存清掉不该把在飞刷新卡死: 同字节重传即恢复 (内容寻址的实用红利)。"""
    data = make_package(floor="L3")
    body = upload(client, admin, data).json()
    path = Path(body["package_path"])
    path.unlink()
    r = upload(client, admin, data)
    assert r.status_code == 200 and path.is_file()
    assert r.json()["idempotent_replay"] is True
    assert zones(client, admin, body["revision_id"])["zone_count"] == 2
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest app/backend/tests/test_revisions_api.py -q`
Expected: FAIL —— `ModuleNotFoundError: No module named 'app.adjudication'`；追加的 13 个用例全部因 404/405 而红

Run: `python -m pytest app/backend/tests/test_revisions_api.py -q -k "upload or abandon or repeat"`
Expected: PASS（Task 6 的既有用例还没被这次改动影响）

- [ ] **Step 3: 实现裁决模块并接上路由**

创建 `app/backend/app/adjudication.py`：

```python
"""serial↔uid 人工裁决的读写与分区视图 (spec §1 决策 1 / §3 / §3.2)。

除 Task 10 的 bootstrap（转录平台上线前已由人确认的既有事实）之外, 铺位身份只能从这里进入
系统: 本模块是 `space_adjudications` 的唯一 ORM 写入者, 也是"刷新流程不做任何几何自动匹配"
这条红线的执行处。服务函数不 commit —— 事务边界留在路由层, 与本仓库其它 router 一致。
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import releases
from .audit import write_audit
from .code_contract import valid_leasing_code, valid_space_code
from .collaboration import (advance_project_resource, lock_project_resource, publish_event,
                           resource_version)
from .common import bump_version
from .models import PlanRevision, Space, SpaceAdjudication
from .revision_package import RefreshPackage, load_package, parse_suggestions, zone_serials

OUTCOMES = ("adopted_suggestion", "manual_code", "new_space", "not_on_plan")
EDITABLE_STATES = ("uploaded", "adjudicating")
MAX_CAD_CODE = 64                                      # 与 SpaceAdjudication.cad_code 长度一致


def _err(status: int, code: str, message: str, **details):
    raise HTTPException(status, detail={"code": code, "message": message, "details": details})


def package_of(rev: PlanRevision) -> RefreshPackage:
    """重读落盘包。内容寻址 ⇒ 同字节必同 id, 对不上就说明文件被动过。"""
    try:
        data = Path(rev.package_path).read_bytes()
    except OSError as exc:
        _err(409, "PACKAGE_LOST", "刷新包落盘文件不可读，请重新上传同一份包",
             package_path=rev.package_path, error=type(exc).__name__)
    pkg = load_package(data)
    if pkg.revision_id != rev.revision_id:
        _err(409, "PACKAGE_DRIFT", "落盘包内容与 revision 不符", expected=rev.revision_id,
             actual=pkg.revision_id)
    return pkg


def serials(pkg: RefreshPackage) -> list[str]:
    """文档顺序且去重的流水号 —— 裁决页的行序与 confirm 闸的分母都以它为准。

    `load_package` 已把 `len(set(serials))` 与清单 `zone_count` 对账过, 所以 Task 8 可以直接
    用 `rev.zone_count` 作分母而不必再读一次 SVG。
    """
    out, seen = [], set()
    for s in zone_serials(pkg.text(f"{pkg.floor}_base.svg")):
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def suggestion_index(pkg: RefreshPackage) -> dict[str, dict]:
    """zone_serial → 管线建议。包内件名带楼层, 按后缀定位而不是拼死路径 (Task 1 的清单布局)。"""
    name = next((k for k in pkg.files if k.endswith("_shop_mapping.csv")), None)
    if name is None:
        _err(409, "PACKAGE_INCOMPLETE", "刷新包内没有 mapping 表", revision_id=pkg.revision_id)
    return {row["zone_serial"]: row for row in parse_suggestions(pkg.text(name))}


def claims_of(db: Session, revision_id: str) -> dict[str, SpaceAdjudication]:
    return {r.zone_serial: r for r in db.scalars(select(SpaceAdjudication).where(
        SpaceAdjudication.revision_id == revision_id))}


def _code_index(db: Session, project_id: str, floor: str) -> dict[str, str]:
    """本层 active 铺位的 `space_code`(小写) → uid。

    大小写不敏感是安全的: Task 3 已把 `space_code` 查重改成大小写不敏感, 同层不可能同时存在
    `L140A` 与 `L140a` 两条 active 记录, 所以这个 dict 不会覆盖掉有效值。
    """
    rows = db.execute(select(func.lower(Space.space_code), Space.space_uid).where(
        Space.project_id == project_id, Space.floor == floor, Space.status == "active")).all()
    return {code: uid for code, uid in rows if code}


def previous_bindings(db: Session, project_id: str, floor: str) -> dict[str, tuple[str, str]]:
    """上一生效版里"这个流水号判给了谁"。

    优先读生效 revision 的裁决行 —— 那才是身份真相。bootstrap 层（L1/B1）没有裁决行,
    退回 `Space.svg_element_id`: 它是旧管线的流水号留痕, 在这里**只用于给页面提示"上次这个
    号画在哪儿"**, 不参与任何身份判定 (spec §1)。找不到生效版时返回空 dict。
    """
    rev = releases.published_revision(db, project_id, floor)
    if rev is not None:
        rows = [r for r in db.scalars(select(SpaceAdjudication).where(
            SpaceAdjudication.revision_id == rev.revision_id,
            SpaceAdjudication.space_uid.is_not(None))).all()]
        if rows:
            uids = [r.space_uid for r in rows]
            codes = dict(db.execute(select(Space.space_uid, Space.space_code).where(
                Space.space_uid.in_(uids))).all())
            return {r.zone_serial: (r.space_uid, codes.get(r.space_uid, "")) for r in rows}
    out = {}
    for sp in db.scalars(select(Space).where(Space.project_id == project_id, Space.floor == floor,
                                            Space.status == "active",
                                            Space.svg_element_id.is_not(None))).all():
        out[sp.svg_element_id] = (sp.space_uid, sp.space_code)
    return out


def pending_spaces(db: Session, project_id: str, floor: str, revision_id: str) -> list[dict]:
    """§3.2 "库中有、图上无": 本层 active 铺位里未被本次裁决认领的那些。绝不自动 archive。"""
    claimed = set(db.scalars(select(SpaceAdjudication.space_uid).where(
        SpaceAdjudication.revision_id == revision_id,
        SpaceAdjudication.space_uid.is_not(None))).all())
    rows = db.scalars(select(Space).where(Space.project_id == project_id, Space.floor == floor,
                                         Space.status == "active").order_by(Space.space_code)).all()
    return [{"space_uid": sp.space_uid, "space_code": sp.space_code,
             "leasing_code": sp.leasing_code, "svg_element_id": sp.svg_element_id}
            for sp in rows if sp.space_uid not in claimed]
```

同文件继续追加 `zone_view` / `_cad` / `_bind` / `apply_adjudications` 四个函数：

```python
def zone_view(db: Session, project_id: str, rev: PlanRevision) -> dict:
    """裁决页的数据面: 包内分区按文档顺序展开, 每行带上建议、既有判定、上次绑定与可采纳性。"""
    pkg = package_of(rev)
    sug = suggestion_index(pkg)
    codes = _code_index(db, project_id, rev.floor)
    claims = claims_of(db, rev.revision_id)
    prev = previous_bindings(db, project_id, rev.floor)
    items = []
    for order, serial in enumerate(serials(pkg)):
        row = sug.get(serial, {})                      # mapping 少行也要出视图 (图纸新增分区)
        code = (row.get("space_code") or "").strip()
        uid = codes.get(code.lower()) if code else None
        adj = claims.get(serial)
        before = prev.get(serial)
        items.append({
            "order": order, "zone_serial": serial,
            "state": row.get("state") or "none", "how": row.get("how") or "",
            "cad_text": row.get("cad_text") or "", "auto": row.get("auto") or "",
            "final": row.get("final") or "", "edit": row.get("edit") or "",
            "check_msgs": row.get("check_msgs") or "",
            "suggested_space_code": code, "suggested_space_uid": uid,
            "area_m2": row.get("area_m2"), "cx_m": row.get("cx_m"), "cy_m": row.get("cy_m"),
            "adoptable": bool(uid) and row.get("state") == "unique",
            "adjudication": None if adj is None else {
                "outcome": adj.outcome, "space_uid": adj.space_uid, "cad_code": adj.cad_code,
                "proposed_space_code": adj.proposed_space_code,
                "proposed_leasing_code": adj.proposed_leasing_code,
                "adjudicated_by": adj.adjudicated_by,
                "adjudicated_at": adj.adjudicated_at.isoformat() if adj.adjudicated_at else None},
            "previous_binding": None if before is None else {
                "space_uid": before[0], "space_code": before[1]},
            # 换号提示: 上次这个流水号承载的编号与本包建议不同 —— 只有人能在页面上确认,
            # 平台不据此改任何身份 (spec §1.1 的等数换号风险就显形在这里)。
            "code_drift": bool(before and code and before[1].lower() != code.lower()),
        })
    return {"revision_id": rev.revision_id, "floor": rev.floor, "status": rev.status,
            "zone_count": len(items), "adjudicated_count": len(claims),
            "refresh_version": resource_version(db, project_id, releases.refresh_resource(rev.floor)),
            "provenance": {"source_dxf": rev.source_dxf, "dxf_sha256": rev.dxf_sha256,
                           "drawn_date": rev.drawn_date, "packaged_by": rev.packaged_by,
                           "code_rule": pkg.code_rule},
            "items": items,
            "pending_spaces": pending_spaces(db, project_id, rev.floor, rev.revision_id)}


def _cad(raw: dict, src: dict) -> str | None:
    """图纸原文留痕: 请求可覆盖, 否则取包内 CAD 原文。截到列长而不是报错 —— 它不是身份字段。"""
    return ((raw.get("cad_code") or src.get("cad_text") or "").strip()[:MAX_CAD_CODE]) or None


def _bind(db: Session, user, rev: PlanRevision, sug: dict, codes: dict[str, str],
          serial: str, outcome: str, raw: dict) -> dict:
    """把一行请求体校验成列值 dict。四种结果的必填/禁填矩阵见模块顶部的四条取舍。"""
    src = sug.get(serial) or {}
    if outcome == "adopted_suggestion":
        if raw.get("space_uid"):
            _err(422, "ADOPTION_IS_SERVER_RESOLVED", "采纳建议不接受 space_uid",
                 zone_serial=serial)
        if src.get("state") != "unique":
            _err(422, "SUGGESTION_NOT_ADOPTABLE", "本分区没有唯一建议，请改用给定编号或新建铺位",
                 zone_serial=serial, state=src.get("state") or "none")
        code = (src.get("space_code") or "").strip()
        uid = codes.get(code.lower())
        if uid is None:
            _err(422, "SUGGESTION_NOT_ADOPTABLE", "建议编号在本层没有在册铺位可落",
                 zone_serial=serial, suggested_space_code=code)
        return {"outcome": outcome, "space_uid": uid, "cad_code": _cad(raw, src),
                "proposed_space_code": None, "proposed_leasing_code": None}
    if outcome == "manual_code":
        if raw.get("proposed_space_code") or raw.get("proposed_leasing_code"):
            _err(422, "MANUAL_CODE_TAKES_NO_PROPOSAL",
                 "认领在册铺位时不得改编号，请走编号变更审批 (POST /api/spaces/{uid}/code-change)",
                 zone_serial=serial)
        uid = (raw.get("space_uid") or "").strip()
        sp = db.get(Space, uid) if uid else None
        if sp is None or sp.project_id != user.project_id:
            _err(422, "UID_NOT_CLAIMABLE", "铺位不存在", zone_serial=serial, reason="not_found")
        if sp.floor != rev.floor:
            _err(422, "UID_NOT_CLAIMABLE", "铺位不在本层", zone_serial=serial,
                 reason="floor_mismatch", space_floor=sp.floor)
        if sp.status != "active":
            _err(422, "UID_NOT_CLAIMABLE", "铺位已归档", zone_serial=serial, reason="archived")
        return {"outcome": outcome, "space_uid": uid, "cad_code": _cad(raw, src),
                "proposed_space_code": None, "proposed_leasing_code": None}
    if outcome == "new_space":
        if raw.get("space_uid"):
            _err(422, "NEW_SPACE_TAKES_NO_UID", "新建铺位的 uid 由 confirm 生成",
                 zone_serial=serial)
        psc = (raw.get("proposed_space_code") or "").strip()
        plc = (raw.get("proposed_leasing_code") or "").strip()
        if not psc or not plc:
            _err(422, "PROPOSED_CODE_REQUIRED", "新建铺位须同时给出 space_code 与 leasing_code",
                 zone_serial=serial)
        if not valid_space_code(psc) or not valid_leasing_code(plc):
            _err(422, "BAD_PROPOSED_CODE", "编号不符合 §6.3 格式契约", zone_serial=serial,
                 space_code=psc, leasing_code=plc)
        return {"outcome": outcome, "space_uid": None, "cad_code": _cad(raw, src),
                "proposed_space_code": psc, "proposed_leasing_code": plc}
    for field in ("space_uid", "proposed_space_code", "proposed_leasing_code"):
        if raw.get(field):
            _err(422, "NOT_ON_PLAN_TAKES_NO_CODE", "判定为图上非租区时不得携带编号或铺位",
                 zone_serial=serial, field=field)
    return {"outcome": outcome, "space_uid": None, "cad_code": _cad(raw, src),
            "proposed_space_code": None, "proposed_leasing_code": None}


def apply_adjudications(db: Session, user, rev: PlanRevision, rows: list[dict], *,
                        expected_version: int | None = None) -> dict:
    """整批校验 → 整批落库。任何一行非法则一行都不写 (取舍 2)。"""
    if rev.status not in EDITABLE_STATES:
        _err(409, "INVALID_TRANSITION", "只有进行中的刷新可以写裁决",
             status=rev.status, revision_id=rev.revision_id)
    # 先取资源位锁再做校验: 同层两个管理员的裁决在这里串行化 (取舍 3)。
    lock_project_resource(db, user.project_id, releases.refresh_resource(rev.floor),
                          expected_version)
    pkg = package_of(rev)
    known, sug = set(serials(pkg)), suggestion_index(pkg)
    codes = _code_index(db, user.project_id, rev.floor)
    claims = claims_of(db, rev.revision_id)
    prepared: list[tuple[str, dict | None]] = []
    seen: set[str] = set()
    for raw in rows:
        serial = (raw.get("zone_serial") or "").strip()
        if serial not in known:
            _err(422, "UNKNOWN_ZONE", f"分区 {serial!r} 不在本刷新包内", zone_serial=serial)
        if serial in seen:
            _err(422, "DUPLICATE_SERIAL", f"分区 {serial} 在一次提交里出现两次", zone_serial=serial)
        seen.add(serial)
        outcome = raw.get("outcome")
        if outcome is None:
            prepared.append((serial, None))               # 显式撤销 (取舍 4)
            continue
        if outcome not in OUTCOMES:
            _err(422, "BAD_OUTCOME", f"未知的裁决结果: {outcome!r}", zone_serial=serial,
                 allowed=list(OUTCOMES))
        prepared.append((serial, _bind(db, user, rev, sug, codes, serial, outcome, raw)))
    # 一个 uid 至多被一个 serial 认领: 库里已有的 (本次没重判的) + 本次新增的。
    holders = {adj.space_uid: adj.zone_serial for adj in claims.values()
               if adj.space_uid and adj.zone_serial not in seen}
    for serial, built in prepared:
        uid = (built or {}).get("space_uid")
        if uid is None:
            continue
        if uid in holders:
            _err(409, "UID_CLAIMED", "同一铺位不能被两个分区认领", space_uid=uid,
                 zone_serial=holders[uid], conflicting_zone_serial=serial)
        holders[uid] = serial
    written = retracted = 0
    for serial, built in prepared:
        old = claims.get(serial)
        if old is not None:
            db.delete(old)
            db.flush()                 # 删除先落库, 同 serial 的新行才不会被唯一约束撞掉
        if built is None:
            retracted += 1
            continue
        db.add(SpaceAdjudication(project_id=user.project_id, revision_id=rev.revision_id,
                                 zone_serial=serial, adjudicated_by=user.username,
                                 adjudicated_at=datetime.now(timezone.utc),
                                 updated_by=user.username, **built))
        written += 1
    if rev.status == "uploaded":
        rev.status = "adjudicating"
    bump_version(rev, user.username)
    db.flush()
    version = advance_project_resource(db, user.project_id, releases.refresh_resource(rev.floor))
    count = len(claims_of(db, rev.revision_id))
    write_audit(db, object_type="plan_revision", object_id=rev.revision_id, action="adjudicate",
                operator=user.username, source="adjudication",
                after={"floor": rev.floor, "written": written, "retracted": retracted,
                       "adjudicated": count})
    # 裁决不改线上数据, 也不动生效版指针 ⇒ data_changed=False (spec §7.2)。
    publish_event(db, user.project_id, "plan_adjudications_saved",
                  payload={"revision_id": rev.revision_id, "floor": rev.floor}, data_changed=False)
    return {"revision_id": rev.revision_id, "floor": rev.floor, "status": rev.status,
            "adjudicated_count": count, "refresh_version": version}
```

在 `app/backend/app/routers/revisions.py` 的 import 区把 `from .. import releases` 改为 `from .. import adjudication, releases`，并在 `AbandonBody` 之后追加 body 模型：

```python
class AdjudicationRow(BaseModel):
    zone_serial: str = Field(min_length=1, max_length=32)
    outcome: str | None = Field(default=None, max_length=24)
    space_uid: str | None = Field(default=None, max_length=36)
    cad_code: str | None = Field(default=None, max_length=64)
    proposed_space_code: str | None = Field(default=None, max_length=32)
    proposed_leasing_code: str | None = Field(default=None, max_length=16)


class AdjudicationBody(BaseModel):
    adjudications: list[AdjudicationRow] = Field(min_length=1, max_length=400)
    expected_version: int | None = Field(default=None, ge=1)
```

在 `get_revision` 之后追加两个端点（`PUT` 由路由层提交事务；裁决不改生效版，所以**不**调 `mapstate.bump()`）：

```python
@router.get("/{revision_id}/zones")
def get_zones(revision_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    return adjudication.zone_view(db, user.project_id, _owned(db, user.project_id, revision_id))


@router.put("/{revision_id}/adjudications")
def put_adjudications(revision_id: str, body: AdjudicationBody,
                     user=Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    rev = _owned(db, user.project_id, revision_id)
    out = adjudication.apply_adjudications(db, user, rev, [r.model_dump() for r in body.adjudications],
                                           expected_version=body.expected_version)
    db.commit()
    return out
```

并把 `upload_package` 里的幂等重放分支补两行（`_dict` 会 `stat()` 包文件，文件缺失时它会 500）：

```python
    if existing is not None:
        if existing.status != "abandoned":
            # revisions/ 被运维当缓存清过也不该卡死在飞刷新: 字节相同 ⇒ 同 revision_id, 重写即恢复。
            if not Path(existing.package_path).is_file():
                releases.store_package(existing.floor, existing.revision_id, data)
            return _dict(db, existing, idempotent_replay=True)
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest app/backend/tests/test_revisions_api.py -q`
Expected: PASS（Task 6 的 14 + 本任务 13 = 27 passed）

Run: `python -m pytest app/backend/tests -q`
Expected: 全绿，且 `test_codes.py` 仍过（`rev_env` 的回收清单已覆盖 Space / 裁决行 / 指针 / revision）

- [ ] **Step 5: 提交**

先把提交正文写到 `.qualification/_git_msgs/p1t7_adjudicate.txt`：

```
feat(api): record human zone adjudications without any geometry matching

Agent-Decision: adopted_suggestion 的 uid 由服务端按建议空间编码解析且拒绝客户端传 uid,
把"名义采纳、实际改身份"的旁路封在契约层; 裁决整批校验后再写, 因为 confirm 闸只比行数,
半成品表会被读成"已判完"
Agent-Limitation: 裁决期间主数据可被他人改号 (不同资源位), 该竞态由 Task 8 的 confirm 闸与
Task 9 的发布闸兜底; 前端裁决页属 Plan 3 工包 5
```

```bash
git add app/backend/app/adjudication.py app/backend/app/routers/revisions.py app/backend/tests/test_revisions_api.py
git commit -F .qualification/_git_msgs/p1t7_adjudicate.txt
```

独立验证：`git log --oneline -1` 应出现新提交，`git status --porcelain` 应只剩后续任务的文件。

---

### Task 8: confirm 闸（零悬挂 + 身份落库 + 未落图不自动归档）

**Files:**
- Modify: `app/backend/app/adjudication.py`（追加 `confirm_revision` 与两个小助手）
- Modify: `app/backend/app/routers/revisions.py`（追加 `POST /{revision_id}/confirm` 与 `ConfirmBody`，并导入 `mapstate.bump`）
- Test: `app/backend/tests/test_revisions_api.py`（追加 10 个用例；`make_space` 添一个 `area` 参数）

**Interfaces:**
- Consumes：Task 7 的 `package_of` / `serials` / `suggestion_index` / `claims_of` / `_code_index` / `EDITABLE_STATES`；Task 2 的 `FloorBaseline`；Task 3 的 `code_contract.valid_space_code` / `valid_leasing_code`；`collaboration.{lock_project_resource, resource_version, advance_project_resource, reserve_shops, finish_shop_mutations, initialize_shop, publish_shop_change, publish_event}`；`audit.{snapshot, write_audit}`；`common.bump_version`。
- Produces：
  - `adjudication.PLAN_FIELDS = ["svg_element_id", "cad_code", "cx_m", "cy_m", "area_drawn_m2"]`（confirm 对主数据只写这五列，审计快照也只比这五列）
  - `adjudication.confirm_revision(db, user, rev, *, expected_version: int | None = None) -> dict`（**不 commit**）
  - `adjudication._lock_for_confirm(db, project_id, floor, expected_version) -> int`
  - HTTP：`POST /api/revisions/{revision_id}/confirm`，响应体 `{revision_id, floor, status, zone_count, updated, created, baseline_established, refresh_version, confirmed_at}`
  - 错误码：`INVALID_TRANSITION` / `STALE_ADJUDICATION` / `ADJUDICATION_INCOMPLETE` / `UID_CLAIMED` / `CLAIM_STALE` / `CODE_EXISTS` / `BAD_PROPOSED_CODE` / `VERSION_CONFLICT` / `LEASE_BUSY`（均 409）
  - 事件 kind：`plan_revision_confirmed`（`data_changed=True`）；逐铺 `shop_changed` 由 `finish_shop_mutations` / `publish_shop_change` 发出

**五个取舍**：

1. **分母是 `rev.zone_count`，不是“裁决行数”。** `load_package` 已把“包内去重流水号数 == 清单 `zone_count`”对过账（Task 4 Step 3），所以零悬挂闸可以写成 `len(claims) == rev.zone_count` 且 `missing` 为空，不必再解一遍 SVG。
2. **确认时重查 uid 与编号，不信任裁决当时的那一眼。** 裁决与确认之间，别人可以归档铺位或走 `code-change` 改号（决策 4 只封刷新流程自身，业务写入全放行）。所以 `CLAIM_STALE` / `CODE_EXISTS` 在 confirm 再查一遂；错到发布那一遂还有 Task 9 的闸接住。
3. **刷新流程永不改号。** 认领已有铺位时只写 `PLAN_FIELDS` 五列；`space_code` / `leasing_code` / `area_m2` 一律不动 —— 改号是 `POST /api/spaces/{uid}/code-change`（admin 专属，§4），台账面积是招商的账（§7.5）。只新建铺位时才写编号，写的是裁决时暂存的 `proposed_*`。
4. **新建铺位不继承节点与条件，且 `area_m2` 留空。** 沿用 `create_space` 现有写法（§4.1【补】）；空 `area_m2` 配合空 `business_format` 就是 L2–L5 建库后那 123 个 UNCONFIGURED 浅灰斜纹铺位的来源，这是正确行为而不是 bug（决策 10）。`initialize_shop` 必须早于 `publish_shop_change`，后者在没有 `ShopRevision` 行时会 `RuntimeError`。
5. **认领中的铺位若正在被别人编辑，confirm 直接拒。** `reserve_shops` 拿不到租约就是 `LEASE_BUSY` —— 静默覆盖一个正在填表的人的未保存修改，比拒绝一次确认昂贵得多。这条与批量导入的做法完全一致。

- [ ] **Step 1: 写失败测试**

先把 `make_space` 改成带面积的版本（只多一个参数，其余逐字不变）：

```python
def make_space(*, code, floor="L3", status="active", leasing="L101", area=None):
    from app.config import PROJECT_ID
    from app.collaboration import initialize_shop
    from app.db import SessionLocal
    from app.models import Space
    with SessionLocal() as s:
        sp = Space(project_id=PROJECT_ID, space_code=code, leasing_code=leasing, floor=floor,
                   status=status, svg_element_id=f"TEST-{code}", svg_file=f"{floor}_release.svg",
                   area_m2=area, area_drawn_m2=area, updated_by="test")
        s.add(sp)
        s.flush()
        initialize_shop(s, sp)
        s.commit()
        return sp.space_uid
```

在 `app/backend/tests/test_revisions_api.py` 末尾追加。先做三处准备：把 Task 7 的 `open_revision` 助手整段替换成下面这个只多一个 `**kw` 的版本（第二个包必须与第一个包字节不同才能拿到新的 revision_id）；把顶部 `from sqlalchemy import func, select` 改为 `from sqlalchemy import func, select, update`；把 `from app.models import ...` 补上 `FloorBaseline, NodeInstance, OutboxEvent, SpaceCondition`。

```python
def open_revision(client, admin, floor="L3", **kw):
    return upload(client, admin, make_package(floor=floor, **kw)).json()["revision_id"]


def confirm(client, headers, rid, *, expected_version=None):
    body = {} if expected_version is None else {"expected_version": expected_version}
    return client.post(f"/api/revisions/{rid}/confirm", headers=headers, json=body)


def judge(client, admin, rid):
    """把两个分区一次判完 (夹具包里 ZONE-01 是 unique, ZONE-02 是 multi)，返回资源位版本。"""
    r = adjudicate(client, admin, rid, [
        {"zone_serial": "L3-ZONE-01", "outcome": "adopted_suggestion"},
        {"zone_serial": "L3-ZONE-02", "outcome": "not_on_plan"}])
    assert r.status_code == 200, r.text
    return r.json()["refresh_version"]


def test_confirm_requires_every_zone_adjudicated(client, admin, rev_env):
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    assert adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-01", "outcome": "manual_code",
                                            "space_uid": uid}]).status_code == 200
    r = confirm(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "ADJUDICATION_INCOMPLETE"
    assert r.json()["details"]["missing"] == ["L3-ZONE-02"]
    assert r.json()["details"]["adjudicated"] == 1
    # 不重发 ZONE-01: 本次没提到的分区保持原判定 (Task 7 取舍 4)
    assert adjudicate(client, admin, rid, [{"zone_serial": "L3-ZONE-02",
                                            "outcome": "not_on_plan"}]).status_code == 200
    assert confirm(client, admin, rid).status_code == 200


def test_confirm_writes_plan_fields_only_and_keeps_codes_and_ledger_area(client, admin, rev_env):
    """图纸口径进 `area_drawn_m2`; 台账 `area_m2` 与编号一律不动 (§4 / §7.5 / 决策 4)。"""
    uid = make_space(code="L3-SHOP-101", area=88.0)
    rid = open_revision(client, admin)
    judge(client, admin, rid)
    assert confirm(client, admin, rid).status_code == 200
    with rev_env.session() as s:
        sp = s.get(Space, uid)
        assert sp.svg_element_id == "L3-ZONE-01" and sp.cad_code == "NL101"
        assert float(sp.area_drawn_m2) == 120.5 and float(sp.area_m2) == 88.0
        assert (sp.space_code, sp.leasing_code) == ("L3-SHOP-101", "L101")
        assert (float(sp.cx_m), float(sp.cy_m)) == (5.0, 5.0)
        assert sp.version == 2                          # bump_version 已走, 乐观锁未失效
        # 确认不切指针: 只有 publish 才能改变线上 (spec §7.2)
        assert s.get(FloorReleasePointer, (rev_env.project_id, "L3")) is None


def test_confirm_creates_new_spaces_without_nodes_conditions_and_backfills_uid(client, admin, rev_env):
    """§3.2 图上有、库中无: 裁决时只存暂存编号, confirm 才建 Space, 升两行都不继承。"""
    rid = open_revision(client, admin)
    adjudicate(client, admin, rid, [
        {"zone_serial": "L3-ZONE-01", "outcome": "new_space",
         "proposed_space_code": "L3-SHOP-140a", "proposed_leasing_code": "L140a"},
        {"zone_serial": "L3-ZONE-02", "outcome": "new_space",
         "proposed_space_code": "L3-SHOP-140b", "proposed_leasing_code": "L140b"}])
    r = confirm(client, admin, rid)
    assert r.status_code == 200 and r.json()["created"] == 2
    with rev_env.session() as s:
        rows = s.scalars(select(Space).where(Space.floor == "L3").order_by(Space.space_code)).all()
        assert [sp.space_code for sp in rows] == ["L3-SHOP-140a", "L3-SHOP-140b"]
        assert all(sp.area_m2 is None and float(sp.area_drawn_m2) in (120.5, 300.0) for sp in rows)
        assert all(sp.business_format is None for sp in rows)
        for sp in rows:
            for model in (NodeInstance, SpaceCondition):
                assert s.scalar(select(func.count()).select_from(model).where(
                    model.space_uid == sp.space_uid)) == 0, model
            adj = s.scalar(select(SpaceAdjudication).where(SpaceAdjudication.space_uid == sp.space_uid))
            assert adj is not None                      # 身份闭环: 裁决行现在指得到新建铺位


def test_confirm_refuses_colliding_proposed_codes(client, admin, rev_env):
    """两个入口: 与未参与认领的在册铺位撞号, 以及一批里两个新铺互相撞号。

    用 `L3-SHOP-101A` / `L3-SHOP-101a` 这对而不是改成小写输入: 全小写过不了 Task 3 的格式契约,
    会在裁决那一步就被拒, 测不到 confirm 的大小写不敏感查重。
    """
    make_space(code="L3-SHOP-101A", leasing="L101A")
    rid = open_revision(client, admin)
    adjudicate(client, admin, rid, [
        {"zone_serial": "L3-ZONE-01", "outcome": "new_space",
         "proposed_space_code": "L3-SHOP-101a", "proposed_leasing_code": "L101a"},
        {"zone_serial": "L3-ZONE-02", "outcome": "not_on_plan"}])
    r = confirm(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "CODE_EXISTS"
    assert r.json()["details"]["space_code"] == "L3-SHOP-101a"
    rid2 = open_revision(client, admin, floor="L4")
    adjudicate(client, admin, rid2, [
        {"zone_serial": "L4-ZONE-01", "outcome": "new_space",
         "proposed_space_code": "L4-SHOP-150", "proposed_leasing_code": "L150"},
        {"zone_serial": "L4-ZONE-02", "outcome": "new_space",
         "proposed_space_code": "L4-SHOP-150", "proposed_leasing_code": "L151"}])
    r = confirm(client, admin, rid2)
    assert r.json()["details"]["conflicting_zone_serial"] == "L4-ZONE-01"


def test_confirm_refuses_a_claimed_shop_being_edited_by_someone_else(client, admin, rev_env):
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    judge(client, admin, rid)
    held = client.post(f"/api/spaces/{uid}/lease/acquire", headers=admin,
                       json={"edit_session_id": "someone-elses-session"})
    assert held.status_code == 200, held.text
    r = confirm(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "LEASE_BUSY"
    with rev_env.session() as s:
        assert s.get(PlanRevision, rid).status == "adjudicating"     # 整单未落库


def test_first_confirm_establishes_the_floor_baseline(client, admin, rev_env):
    """§6: 首次建库与后续刷新是同一条路径, 首个 confirmed 自动成为基准版, 后续不改指向。"""
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    judge(client, admin, rid)
    body = confirm(client, admin, rid).json()
    assert body["baseline_established"] is True
    with rev_env.session() as s:
        base = s.get(FloorBaseline, (rev_env.project_id, "L3"))
        assert base.revision_id == rid and base.confirmed_by == "admin"
    rid2 = open_revision(client, admin, floor="L3", variant=1)   # 只改 probe 字节 ⇒ 新 revision_id
    assert rid2 != rid
    adjudicate(client, admin, rid2, [
        {"zone_serial": "L3-ZONE-01", "outcome": "manual_code", "space_uid": uid},
        {"zone_serial": "L3-ZONE-02", "outcome": "not_on_plan"}])
    assert confirm(client, admin, rid2).json()["baseline_established"] is False
    with rev_env.session() as s:
        assert s.get(FloorBaseline, (rev_env.project_id, "L3")).revision_id == rid


def test_confirm_advances_data_revision_and_emits_events(client, admin, rev_env):
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    judge(client, admin, rid)
    with rev_env.session() as s:
        before = events.cursor_state(s, rev_env.project_id)
    assert confirm(client, admin, rid).status_code == 200
    with rev_env.session() as s:
        after = events.cursor_state(s, rev_env.project_id)
        kinds = set(s.scalars(select(OutboxEvent.kind).where(
            OutboxEvent.project_id == rev_env.project_id,
            OutboxEvent.cursor > before["cursor"])).all())
    assert after["data_revision"] > before["data_revision"]        # 主数据变了 (spec §7.2)
    assert {"plan_revision_confirmed", "shop_changed"} <= kinds


def test_confirm_is_cas_protected_and_idempotent_refused(client, admin, viewer, rev_env):
    """judge 后资源位版本必 ≥ 2 (上传 advance 一次, 裁决再 advance 一次), 所以 version-1 合法。"""
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    version = judge(client, admin, rid)
    assert confirm(client, admin, rid, expected_version=version - 1).json()["code"] \
        == "VERSION_CONFLICT"
    ok = confirm(client, admin, rid, expected_version=version)
    assert ok.status_code == 200 and ok.json()["status"] == "confirmed"
    again = confirm(client, admin, rid)
    assert again.status_code == 409 and again.json()["code"] == "INVALID_TRANSITION"
    assert client.post(f"/api/revisions/{rid}/confirm", headers=viewer).status_code == 403


def test_confirm_refuses_adjudication_rows_from_a_stale_serial(client, admin, rev_env):
    """闸的靶子不是 Task 7 (它自己不会写脏行), 而是绕过 API 进来的脏数据。"""
    from app.config import PROJECT_ID
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    judge(client, admin, rid)
    with rev_env.session() as s:
        s.add(SpaceAdjudication(project_id=PROJECT_ID, revision_id=rid,
                                zone_serial="L3-ZONE-77", outcome="not_on_plan"))
        s.commit()
    r = confirm(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "STALE_ADJUDICATION"
    assert r.json()["details"]["zone_serials"] == ["L3-ZONE-77"]


def test_confirm_reports_a_claim_that_changed_underneath_the_adjudication(client, admin, rev_env):
    """裁决与确认之间主数据可被人改 (决策 4), confirm 必须重查认领行而不是相信快照。"""
    from app.models import Space
    uid = make_space(code="L3-SHOP-101")
    rid = open_revision(client, admin)
    judge(client, admin, rid)
    with rev_env.session() as s:               # 绕过 API 直接归档 = 模拟另一个管理员的写入
        s.execute(update(Space).where(Space.space_uid == uid).values(status="archived"))
        s.commit()
    r = confirm(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "CLAIM_STALE"
    assert r.json()["details"]["reason"] == "archived"


def test_zone_view_reports_pending_spaces_after_confirm(client, admin, rev_env):
    """§3.2 未落图队列: 库中有、图上无的铺位不得被自动归档。"""
    make_space(code="L3-SHOP-101")
    extra = make_space(code="L3-SHOP-188")
    rid = open_revision(client, admin)
    rows = [{"zone_serial": "L3-ZONE-01", "outcome": "adopted_suggestion"},
            {"zone_serial": "L3-ZONE-02", "outcome": "not_on_plan"}]
    adjudicate(client, admin, rid, rows)
    body = zones(client, admin, rid)
    assert [p["space_uid"] for p in body["pending_spaces"]] == [extra]
    assert confirm(client, admin, rid).status_code == 200
    with rev_env.session() as s:
        assert s.get(Space, extra).status == "active"          # 没人点 archive 就没人能归档它
```

`judge` 一次写完两行；只有第一个用例先用 `adjudicate` 判一行 —— 它同时验到"本次没提到的 serial 保持原判定"（Task 7 取舍 4）与"零悬挂闸只数行数"两件事。

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest app/backend/tests/test_revisions_api.py -q -k "confirm or pending"`
Expected: FAIL —— `POST /api/revisions/{rid}/confirm` 返回 405/404；pending 用例返 200 但 `pending_spaces` 缺键或为 `None`（Task 7 已实现该函数，这一步应只挂在 confirm 与 `baseline` 上）

Run: `python -m pytest app/backend/tests/test_revisions_api.py -q -k "adopt or retract or cas or batch"`
Expected: PASS（Task 7 的用例不得因本任务变红）

- [ ] **Step 3: 实现 confirm**

在 `app/backend/app/adjudication.py` 的 import 区补上：

```python
from .audit import snapshot, write_audit
from .collaboration import (advance_project_resource, finish_shop_mutations, initialize_shop,
                           lock_project_resource, publish_event, publish_shop_change,
                           reserve_shops, resource_version)
from .models import FloorBaseline, PlanRevision, Space, SpaceAdjudication
```

（原有的 `advance_project_resource, lock_project_resource, publish_event, resource_version` 一列升级成上面这段，`from .audit import write_audit` 换成 `snapshot, write_audit`。）

同文件末尾追加：

```python
PLAN_FIELDS = ["svg_element_id", "cad_code", "cx_m", "cy_m", "area_drawn_m2"]
MAX_SPACE_CAD_CODE = 32                                   # Space.cad_code 的列长, 裁决行允许 64


def _lock_for_confirm(db: Session, project_id: str, floor: str,
                     expected_version: int | None) -> int:
    """两把资源位按字典序取锁 (`plan_refresh:L3` < `shop_structure`)。

    confirm 既动刷新流程又动主数据, 与 `create_space` / `code_change` / 批量导入在
    `shop_structure` 上相遇; 固定顺序才不会有死锁 (collaboration 的锁序约定)。
    expected_version 只给刷新资源位 —— 主数据那把没有版本可期。
    """
    refresh = releases.refresh_resource(floor)
    for resource in sorted((refresh, "shop_structure")):
        lock_project_resource(db, project_id, resource,
                             expected_version if resource == refresh else None)
    return resource_version(db, project_id, refresh)


def confirm_revision(db: Session, user, rev: PlanRevision, *,
                    expected_version: int | None = None) -> dict:
    """裁决 → 主数据 (取舍 3/4), 并置 confirmed。不 commit, 不切指针 (spec §7.2)。"""
    if rev.status not in EDITABLE_STATES:
        _err(409, "INVALID_TRANSITION", "只有进行中的刷新可以确认",
             status=rev.status, revision_id=rev.revision_id)
    pkg = package_of(rev)
    known, sug = serials(pkg), suggestion_index(pkg)
    claims = claims_of(db, rev.revision_id)
    _lock_for_confirm(db, user.project_id, rev.floor, expected_version)
    known_set = set(known)
    stale = sorted(s for s in claims if s not in known_set)
    if stale:
        _err(409, "STALE_ADJUDICATION", "裁决行含有本包不存在的分区，请重新上传或放弃本次刷新",
             zone_serials=stale[:10])
    missing = [s for s in known if s not in claims]
    if missing or len(claims) != rev.zone_count:
        _err(409, "ADJUDICATION_INCOMPLETE",
             f"{rev.floor} 还有分区未人工判定（已判 {len(claims)} / 共 {rev.zone_count}）",
             zone_count=rev.zone_count, adjudicated=len(claims), missing=missing[:20])
    codes = _code_index(db, user.project_id, rev.floor)
    claimed_by = {}
    proposals: dict[str, tuple[str, str]] = {}
    for serial in known:
        adj = claims[serial]
        if adj.space_uid:
            if adj.space_uid in claimed_by:
                _err(409, "UID_CLAIMED", "同一铺位被两个分区认领", space_uid=adj.space_uid,
                     zone_serial=claimed_by[adj.space_uid], conflicting_zone_serial=serial)
            claimed_by[adj.space_uid] = serial
        if adj.outcome == "new_space":
            proposals[serial] = ((adj.proposed_space_code or ""), (adj.proposed_leasing_code or ""))
    taken = set(claimed_by)
    holders: dict[str, str] = {}
    for serial, (psc, plc) in proposals.items():
        if not valid_space_code(psc) or not valid_leasing_code(plc):
            _err(409, "BAD_PROPOSED_CODE", "新建铺位的编号不符合 §6.3 格式契约",
                 zone_serial=serial, space_code=psc, leasing_code=plc)
        key = psc.lower()
        if key in holders:
            _err(409, "CODE_EXISTS", "两个新铺位提了同一个编号", zone_serial=serial,
                 conflicting_zone_serial=holders[key], space_code=psc)
        holders[key] = serial
        hit = codes.get(key)
        if hit is not None and hit not in taken:
            _err(409, "CODE_EXISTS", "该编号已被一个未参与本次认领的在册铺位占用",
                 zone_serial=serial, space_code=psc, space_uid=hit)
    spaces = {}
    for uid, serial in claimed_by.items():
        sp = db.get(Space, uid)
        reason = "not_found"
        if sp is not None and sp.project_id == user.project_id:
            reason = "archived" if sp.status != "active" else (
                "floor_mismatch" if sp.floor != rev.floor else None)
        if reason:
            _err(409, "CLAIM_STALE", "裁决认领的铺位已不可用，请重新裁决后确认",
                 zone_serial=serial, space_uid=uid, reason=reason)
        spaces[uid] = sp
    now = datetime.now(timezone.utc)
    uids = sorted(spaces)
    if uids:
        reserve_shops(db, user, uids)          # 拿不到租约即 LEASE_BUSY, 不抢别人的未保存修改
    for serial in known:
        adj = claims[serial]
        sp = spaces.get(adj.space_uid) if adj.space_uid else None
        if sp is None:
            continue
        row = sug.get(serial) or {}
        before = snapshot(sp, PLAN_FIELDS)
        sp.svg_element_id = serial
        sp.cad_code = (adj.cad_code or "")[:MAX_SPACE_CAD_CODE] or None
        sp.cx_m, sp.cy_m = row.get("cx_m"), row.get("cy_m")
        sp.area_drawn_m2 = row.get("area_m2")        # 图纸口径; area_m2 (台账) 一律不动
        bump_version(sp, user.username)
        write_audit(db, object_type="space", object_id=sp.space_uid, action="update",
                    operator=user.username, source="pipeline", before=before,
                    after=snapshot(sp, PLAN_FIELDS), reason=f"刷新确认 revision {rev.revision_id}")
    created: list[str] = []
    for serial in known:
        adj = claims[serial]
        if adj.outcome != "new_space":
            continue
        psc, plc = proposals[serial]
        row = sug.get(serial) or {}
        sp = Space(project_id=user.project_id, space_code=psc, leasing_code=plc, floor=rev.floor,
                   name=plc, cad_code=(adj.cad_code or "")[:MAX_SPACE_CAD_CODE] or None,
                   svg_element_id=serial, svg_file=f"{rev.floor}_release.svg",
                   cx_m=row.get("cx_m"), cy_m=row.get("cy_m"),
                   area_drawn_m2=row.get("area_m2"),   # area_m2 留空: 台账面积待补录 (§4)
                   updated_by=user.username)
        db.add(sp)
        db.flush()
        initialize_shop(db, sp)                        # 必须先于 publish_shop_change
        adj.space_uid = sp.space_uid                   # 身份闭环: 裁决行指向新建铺位
        bump_version(adj, user.username)
        write_audit(db, object_type="space", object_id=sp.space_uid, action="create",
                    operator=user.username, source="pipeline",
                    after=snapshot(sp, PLAN_FIELDS + ["space_code", "leasing_code", "floor"]),
                    reason=f"裁决 new_space: revision {rev.revision_id} 分区 {serial}")
        publish_shop_change(db, user.project_id, sp.space_uid)
        created.append(sp.space_uid)
    baseline = db.get(FloorBaseline, (user.project_id, rev.floor)) is None
    if baseline:
        db.add(FloorBaseline(project_id=user.project_id, floor=rev.floor,
                            revision_id=rev.revision_id, confirmed_by=user.username,
                            confirmed_at=now, note="首次确认自动成为基准版 (spec §6)"))
    rev.status = "confirmed"
    rev.confirmed_at = now
    bump_version(rev, user.username)
    db.flush()
    advance_project_resource(db, user.project_id, releases.refresh_resource(rev.floor))
    if uids:
        # 锁序: 资源位 → 店铺 → 事件计数器。释放租约与逐铺 shop_changed 都在写入之后、事件之前。
        finish_shop_mutations(db, user, uids)
    version = resource_version(db, user.project_id, releases.refresh_resource(rev.floor))
    write_audit(db, object_type="plan_revision", object_id=rev.revision_id, action="confirm",
                operator=user.username, source="pipeline", before={"status": "adjudicating"},
                after={"status": "confirmed", "updated": len(uids), "created": len(created),
                       "baseline_established": baseline})
    publish_event(db, user.project_id, "plan_revision_confirmed",
                  payload={"revision_id": rev.revision_id, "floor": rev.floor,
                           "updated": len(uids), "created": len(created)}, data_changed=True)
    return {"revision_id": rev.revision_id, "floor": rev.floor, "status": rev.status,
            "zone_count": len(known), "updated": len(uids), "created": len(created),
            "baseline_established": baseline, "refresh_version": version,
            "confirmed_at": now.isoformat()}
```

在 `app/backend/app/routers/revisions.py` 的 import 区补 `from .mapstate import bump`，并在 `put_adjudications` 之后追加：

```python
class ConfirmBody(BaseModel):
    expected_version: int | None = Field(default=None, ge=1)


@router.post("/{revision_id}/confirm")
def confirm_revision(revision_id: str, body: ConfirmBody,
                     user=Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    rev = _owned(db, user.project_id, revision_id)
    out = adjudication.confirm_revision(db, user, rev, expected_version=body.expected_version)
    db.commit()
    bump()          # 与上传不同: confirm 真的改了主数据, 地图缓存必须失效
    return out
```

`ConfirmBody` 与 `AdjudicationBody` 同放常量区（与 `AbandonBody` 相邻）。

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest app/backend/tests/test_revisions_api.py -q`
Expected: PASS（Task 6 的 14 + Task 7 的 13 + 本任务 10 = 37 passed）

Run: `python -m pytest app/backend/tests -q`
Expected: 全绿。重点看 `test_codes.py`（新建的 L3/L4 铺位已被 `rev_env` 清掉）与 `test_import_recovery.py`（本任务没改 `import_jobs`）。

- [ ] **Step 5: 提交**

先把提交正文写到 `.qualification/_git_msgs/p1t8_confirm.txt`：

```
feat(api): confirm a refresh only when every zone has been judged

Agent-Decision: confirm 只写五个图面列而不碰编号与台账面积 —— 改号另有 code-change 审批通道,
静默改号正是本流程要消灭的缺陷; 认领中的铺位被人持租约则整单拒绝 (LEASE_BUSY), 与批量导入同构
Agent-Limitation: 本任务只到 confirmed, 指针与发布产物仍原样 (Task 9); confirmed 后无回退入口,
重判需先放弃本次刷新
```

```bash
git add app/backend/app/adjudication.py app/backend/app/routers/revisions.py app/backend/tests/test_revisions_api.py
git commit -F .qualification/_git_msgs/p1t8_confirm.txt
```

独立验证：`git log --oneline -1` 应出现新提交，`git status --porcelain` 应只剩后续任务的文件。

---

### Task 9: publish 闸（发布 = 换指针，闸不过线上不动）

**Files:**
- Create: `app/backend/app/plan_publish.py`
- Modify: `app/backend/app/adjudication.py`（import 区加 `ZoneIdentity`，末尾追加 `publish_identity`）
- Modify: `app/backend/app/releases.py`（追加 `base_svg_file` / `write_base_svg`）
- Modify: `app/backend/app/routers/revisions.py`（追加 `POST /{revision_id}/publish` 与 `PublishBody`，import 改 `from .. import adjudication, plan_publish, releases`）
- Modify: `app/backend/Dockerfile`（把 `display_text.py` 送进镜像，理由见下方"取舍 4"）
- Test: `app/backend/tests/test_revisions_api.py`（追加 12 个用例）

**Interfaces:**
- Consumes：Task 5 的 `release_build.build_release(source_svg: Path, out_dir: Path, *, floor: str, revision_id: str, identity: Sequence[ZoneIdentity], report_dir: Path | None = None) -> dict`（键：`passed / gates / errors / area_unverified / denied_text / fixed / space_count / element_count / size_bytes / floor / revision_id / source`）与 `release_build.ZoneIdentity(zone_serial, space_uid="", space_code="", leasing_code="", area_m2=None)`；Task 6 的 `releases.{revision_dir, artifact_file, report_file, refresh_resource, published_revision, set_pointer}`；Task 7 的 `adjudication.{_err, package_of}`；`collaboration.{lock_project_resource, advance_project_resource, publish_event}`；`audit.write_audit`；`common.bump_version`；`models.{PlanRevision, Space, SpaceAdjudication}`。
- Produces：
  - `adjudication.publish_identity(db, project_id, rev) -> list[ZoneIdentity]`（按 `zone_serial` 排序；`not_on_plan` 行输出 `space_uid=""` 的空身份）
  - `releases.base_svg_file(floor, revision_id) -> Path` / `releases.write_base_svg(floor, revision_id, text: str) -> Path`
  - `plan_publish.PUBLISHABLE_STATES = ("confirmed", "superseded")` / `plan_publish.REPORT_KEYS = ("passed", "gates", "errors", "area_unverified", "denied_text", "fixed", "space_count")`
  - `plan_publish.publish_revision(db, user, rev, *, expected_version: int | None = None) -> dict`（**不 commit**）
  - HTTP：`POST /api/revisions/{revision_id}/publish` → `{revision_id, floor, status, published_at, refresh_version, superseded_revision_id, artifact_path, report}`
  - 错误码：`INVALID_TRANSITION` / `RELEASE_GATE_FAILED` / `STALE_CLAIM` / `VERSION_CONFLICT` / `PACKAGE_LOST` / `PACKAGE_DRIFT`（均 409）
  - 事件 kind：`plan_revision_published`（`data_changed=True`）；审计 `action="publish"`、`source="pipeline"`（spec §5 闸 5）

**四个取舍，都要写进代码注释**：

1. **发布唯一改变线上状态的动作就是换指针。** `confirmed` 已经改过主数据（Task 8），publish 一个 `Space` 行也不写 —— 因此 `test_publish_leaves_the_gate_report_beside_the_artifact` 要断言被认领铺位的 `version` 不变。把"改主数据"和"改线上图"分成两个动作，是为了让管理员可以在确认之后、发布之前先去补台账面积或改号，而不必重跑整次刷新。
2. **`superseded` 也可发布，这条就是回滚。** Task 6 的 abandon 面对已发布版本时回的是"请改用回滚"，兑现处就在这里：重发旧 revision 会把当前生效版重新置为 `superseded`，指针指回旧包 —— 旧包的字节与旧裁决行都在，所以不需要任何"反向迁移"。跨楼层原子发布按 spec §9 明确不做，每层各自回自己的指针。
3. **面积闸的口径是"多边形实算 vs 台账 `area_m2`"，不是"图纸标注 vs 台账"。** `ZoneIdentity.area_m2` 只取 `Space.area_m2`：`area_drawn_m2` 是 confirm 从同一份包的 `面积㎡` 列写进去的，拿它跟图纸比是同义反复（Task 8 取舍 3）。用重新算出的多边形面积去对台账才是真对账，且顺带证明图形几何没坏。台账为空时构建器记 `area_unverified` 而不是失败（决策 10：L2–L5 首次建库后主数据必为空是正确状态）。
4. **`release_build` 第一次被 API 进程导入，所以镜像必须带上 `display_text.py`。** 实测 [Dockerfile#L18-L26](file:///d:/Codex/ChoukaiManager/app/backend/Dockerfile#L18-L26) 只 `COPY app/backend/ ./` 与三个资产目录，仓库根 `scripts/` 不进镜像；而 [build_release_svg.py#L26-L28](file:///d:/Codex/ChoukaiManager/app/backend/scripts/build_release_svg.py#L26-L28) 按 `/srv/scripts` 找 `display_text` —— 自 417a1da 起 `docker-entrypoint.sh` 第 2 步在容器内必然 `ImportError`（`set -e`，服务起不来）。本任务先补 `COPY`，Task 12 再把入口脚本换成 bootstrap，两步合起来才把这个洞堵上。

- [ ] **Step 1: 写失败测试**

在 `app/backend/tests/test_revisions_api.py` 顶部 import 区把 `import io` 那组补成 `import io` + `import xml.etree.ElementTree as ET`（`OutboxEvent`、`update`、`FloorBaseline` 已由 Task 8 加好）。然后在文件末尾追加：

```python
def publish(client, headers, rid, *, expected_version=None):
    body = {} if expected_version is None else {"expected_version": expected_version}
    return client.post(f"/api/revisions/{rid}/publish", headers=headers, json=body)


def confirmed_revision(client, admin, *, floor="L3", area=None, existing_uid=None, **kw):
    """跑完 上传→裁决→confirm, 返回 (revision_id, 被认领铺位 uid)。

    发布用例的前置状态全是这一条, 因此写成助手而不是复制五遍: 它必须走真实 API ——
    本任务要证明的正是"confirm 之后磁盘上那个包 + 库里那些裁决行"足以重建身份表。
    第二次刷新沿用同一 uid (existing_uid): 同层同 code 再建一行会撞 active 唯一约束,
    而"同一个铺位出现在前后两版图"才是现实场景。
    """
    uid = existing_uid or make_space(code=f"{floor}-SHOP-101", floor=floor, area=area)
    rid = open_revision(client, admin, floor, **kw)
    r = adjudicate(client, admin, rid, [
        {"zone_serial": f"{floor}-ZONE-01", "outcome": "adopted_suggestion"},
        {"zone_serial": f"{floor}-ZONE-02", "outcome": "not_on_plan"}])
    assert r.status_code == 200, r.text
    assert confirm(client, admin, rid).status_code == 200
    return rid, uid


def test_publish_moves_pointer_to_uid_derived_artifact(client, admin, rev_env):
    rid, uid = confirmed_revision(client, admin)
    r = publish(client, admin, rid)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "published" and body["report"]["passed"] is True
    assert body["superseded_revision_id"] is None and Path(body["artifact_path"]).is_file()
    with rev_env.session() as s:
        rev = s.get(PlanRevision, rid)
        pointer = s.get(FloorReleasePointer, (rev_env.project_id, "L3"))
        assert rev.status == "published" and rev.published_at is not None
        assert pointer.revision_id == rid
        assert pointer.artifact_path == str(releases.artifact_file("L3", rid))
        xml = Path(pointer.artifact_path).read_text(encoding="utf-8")
    assert f'id="space-{uid}"' in xml and 'data-zone-serial="L3-ZONE-01"' in xml
    assert f'data-revision="{rid}"' in xml and 'id="L3-ZONE-01"' not in xml


def test_publish_leaves_the_gate_report_beside_the_artifact(client, admin, rev_env):
    rid, uid = confirmed_revision(client, admin)
    with rev_env.session() as s:
        before = s.get(Space, uid).version
    assert publish(client, admin, rid).status_code == 200
    report = json.loads(releases.report_file("L3", rid).read_text(encoding="utf-8"))
    assert report["passed"] is True and report["revision_id"] == rid
    assert report["gates"]["ids_derived_from_uid"] and report["space_count"] == 2
    with rev_env.session() as s:
        assert s.get(Space, uid).version == before      # 发布只换指针, 主数据一行不动


def test_publish_requires_a_confirmed_revision(client, admin, rev_env):
    rid = open_revision(client, admin)
    r = publish(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "INVALID_TRANSITION"
    assert r.json()["details"]["status"] == "uploaded"
    make_space(code="L3-SHOP-101")
    assert judge(client, admin, rid) > 0
    assert publish(client, admin, rid).json()["details"]["status"] == "adjudicating"
    assert client.post(f"/api/revisions/{rid}/abandon", headers=admin, json={}).status_code == 200
    assert publish(client, admin, rid).json()["code"] == "INVALID_TRANSITION"


def test_a_failed_gate_leaves_pointer_and_status_untouched(client, admin, rev_env):
    """台账面积与图纸差 90 倍: 面积闸 (spec §5 闸 4) 必须拦住, 且线上一行不动。"""
    rid, _ = confirmed_revision(client, admin, area=9000.0)
    r = publish(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "RELEASE_GATE_FAILED"
    assert any("偏差" in e for e in r.json()["details"]["report"]["errors"])
    with rev_env.session() as s:
        assert s.get(PlanRevision, rid).status == "confirmed"
        assert s.get(FloorReleasePointer, (rev_env.project_id, "L3")) is None
    assert releases.report_file("L3", rid).is_file()    # 失败报告留盘当证据


def test_publish_supersedes_the_previous_revision(client, admin, rev_env):
    rid_a, uid = confirmed_revision(client, admin)
    assert publish(client, admin, rid_a).status_code == 200
    # 第二个包必须真的改几何: 同几何会被 Task 6 的包去重闸先拒
    rid_b, _ = confirmed_revision(client, admin, existing_uid=uid, variant=7, shift_geometry=True)
    r = publish(client, admin, rid_b)
    assert r.status_code == 200 and r.json()["superseded_revision_id"] == rid_a
    with rev_env.session() as s:
        assert s.get(PlanRevision, rid_a).status == "superseded"
        assert s.get(PlanRevision, rid_b).status == "published"
        assert s.get(FloorReleasePointer, (rev_env.project_id, "L3")).revision_id == rid_b


def test_republishing_a_superseded_revision_is_the_rollback_channel(client, admin, rev_env):
    """回滚 = 把旧 revision 再发一次 (Task 6 拒绝放弃已发布版时承诺的就是这条路)。"""
    rid_a, uid = confirmed_revision(client, admin)
    publish(client, admin, rid_a)
    rid_b, _ = confirmed_revision(client, admin, existing_uid=uid, variant=8, shift_geometry=True)
    publish(client, admin, rid_b)
    r = publish(client, admin, rid_a)
    assert r.status_code == 200, r.text
    assert r.json()["superseded_revision_id"] == rid_b
    with rev_env.session() as s:
        pointer = s.get(FloorReleasePointer, (rev_env.project_id, "L3"))
        assert pointer.revision_id == rid_a
        assert s.get(PlanRevision, rid_b).status == "superseded"
        xml = Path(pointer.artifact_path).read_text(encoding="utf-8")
    assert f'data-revision="{rid_a}"' in xml


def test_publish_replaces_pointer_set_by_mark_published(client, admin, rev_env):
    """后门产物只是字符串 "<svg/>"; 真发布必须把它换成构建器写出的文件 —— 本用例证明后门没骗人。"""
    data = make_package(floor="L4")
    backdoor = rev_env.mark_published(floor="L4", data=data,
                                      geom_hashes=sorted(_load(data).geom_hashes))
    rid, _ = confirmed_revision(client, admin, floor="L4", shift_geometry=True)
    r = publish(client, admin, rid)
    assert r.status_code == 200 and r.json()["superseded_revision_id"] == backdoor
    with rev_env.session() as s:
        pointer = s.get(FloorReleasePointer, (rev_env.project_id, "L4"))
        assert pointer.revision_id == rid
        assert pointer.artifact_path != str(releases.artifact_file("L4", backdoor))
        xml = Path(pointer.artifact_path).read_text(encoding="utf-8")
    assert xml != "<svg/>" and 'id="space-' in xml


def test_publish_is_cas_protected_and_admin_only(client, admin, viewer, rev_env):
    rid, _ = confirmed_revision(client, admin)
    version = zones(client, admin, rid)["refresh_version"]
    assert publish(client, admin, rid, expected_version=version - 1).json()["code"] \
        == "VERSION_CONFLICT"
    assert publish(client, admin, rid, expected_version=version).status_code == 200
    assert publish(client, admin, rid).json()["code"] == "INVALID_TRANSITION"   # 已是生效版
    assert client.post(f"/api/revisions/{rid}/publish", headers=viewer).status_code == 403


def test_publish_advances_data_revision_and_emits_event(client, admin, rev_env):
    rid, _ = confirmed_revision(client, admin)
    with rev_env.session() as s:
        before = events.cursor_state(s, rev_env.project_id)
    assert publish(client, admin, rid).status_code == 200
    with rev_env.session() as s:
        after = events.cursor_state(s, rev_env.project_id)
        kinds = set(s.scalars(select(OutboxEvent.kind).where(
            OutboxEvent.project_id == rev_env.project_id,
            OutboxEvent.cursor > before["cursor"])).all())
    assert after["data_revision"] > before["data_revision"]    # 线上底图换了文件
    assert kinds == {"plan_revision_published"}


def test_a_not_on_plan_zone_keeps_its_shape_and_gets_no_identity(client, admin, rev_env):
    """图上确实有这块地、业务上不是租区: 图形保留, 身份一律不注入 (spec §1)。"""
    rid, uid = confirmed_revision(client, admin)
    assert publish(client, admin, rid).status_code == 200
    root = ET.fromstring(releases.artifact_file("L3", rid).read_text(encoding="utf-8"))
    by_serial = {el.get("data-zone-serial"): el for el in root.iter()
                 if "space" in (el.get("class") or "").split()}
    assert set(by_serial) == {"L3-ZONE-01", "L3-ZONE-02"}
    assert by_serial["L3-ZONE-01"].get("data-space-uid") == uid
    assert by_serial["L3-ZONE-02"].get("data-space-uid") is None
    assert by_serial["L3-ZONE-02"].get("data-space-code") is None    # 源图空占位也一并清掉
    assert by_serial["L3-ZONE-02"].get("d")


def test_publish_refuses_a_claim_archived_after_confirm(client, admin, rev_env):
    """confirm 到 publish 之间业务侧仍可写入 (决策 4): 归档一个铺位不能让它从图上消失。"""
    rid, uid = confirmed_revision(client, admin)
    with rev_env.session() as s:
        s.execute(update(Space).where(Space.space_uid == uid).values(status="archived"))
        s.commit()
    r = publish(client, admin, rid)
    assert r.status_code == 409 and r.json()["code"] == "STALE_CLAIM"
    assert r.json()["details"]["stale"] == [{"zone_serial": "L3-ZONE-01", "space_uid": uid,
                                             "reason": "archived"}]
    with rev_env.session() as s:
        assert s.get(FloorReleasePointer, (rev_env.project_id, "L3")) is None


def test_missing_ledger_area_publishes_as_unverified(client, admin, rev_env):
    """决策 10: 首次建库后台账面积必为空 —— 记 unverified 而非失败。"""
    rid, _ = confirmed_revision(client, admin, area=None)
    r = publish(client, admin, rid)
    assert r.status_code == 200, r.text
    assert r.json()["report"]["area_unverified"] == 1 and r.json()["report"]["errors"] == []
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest app/backend/tests/test_revisions_api.py -q`
Expected: FAIL —— 新增 12 个用例全部 404/`AttributeError`（`publish` 端点与 `plan_publish` 都还不存在），Task 6–8 的 37 个用例仍 PASS

- [ ] **Step 3: 加落盘助手与发布身份表**

在 `app/backend/app/releases.py` 的 `artifact_file` 之后追加：

```python
def base_svg_file(floor: str, revision_id: str) -> Path:
    return revision_dir(floor, revision_id) / f"{floor}_base.svg"


def write_base_svg(floor: str, revision_id: str, text: str) -> Path:
    """把已通过清单核验的底图落成文件, 交给纯函数构建器 (它收 Path, 不收字符串)。

    几何唯一来源是包: 既不读仓库里 `svg/{floor}_base.svg` 那种可被人随手改的散装文件,
    也不信上一次发布留下的残件。每次发布都重写而不是"存在即跳过" —— 内容寻址让重写
    幂等, 而跳过会把半截拷贝或换盘带来的脏输入直接喂给发布闸。
    """
    target = base_svg_file(floor, revision_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".tmp-{os.getpid()}-base.svg")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(target)
    return target
```

在 `app/backend/app/adjudication.py` 的 import 区加一行（放在 `from .code_contract import ...` 之后）：

```python
from .release_build import ZoneIdentity        # 只借数据结构, 不在此调用构建器
```

在文件末尾追加：

```python
def publish_identity(db: Session, project_id: str, rev: PlanRevision) -> list[ZoneIdentity]:
    """发布身份表 = 本 revision 的裁决行 + 当前主数据实查 (spec §5 闸 3)。

    不复用 confirm 时刻的快照: 从确认到发布之间业务侧仍可写入 (决策 4), 归档一个铺位或
    改一次号都会让旧快照失真。发布是最后一道闸, 它必须重查 —— 把已归档的铺位画进图上
    (或把它从图上抹掉) 都比拒绝一次发布昂贵。
    """
    rows = db.scalars(select(SpaceAdjudication).where(
        SpaceAdjudication.revision_id == rev.revision_id)
        .order_by(SpaceAdjudication.zone_serial)).all()
    identity, stale = [], []
    for adj in rows:
        if adj.space_uid is None:                    # not_on_plan: 图形保留, 不注入身份
            identity.append(ZoneIdentity(zone_serial=adj.zone_serial))
            continue
        sp = db.get(Space, adj.space_uid)
        reason = None
        if sp is None or sp.project_id != project_id or sp.floor != rev.floor:
            reason = "not_found"
        elif sp.status != "active":
            reason = sp.status
        if reason is not None:
            stale.append({"zone_serial": adj.zone_serial, "space_uid": adj.space_uid,
                          "reason": reason})
            continue
        identity.append(ZoneIdentity(
            zone_serial=adj.zone_serial, space_uid=sp.space_uid,
            space_code=sp.space_code or "", leasing_code=sp.leasing_code or "",
            # 台账面积; None → 构建器记 area_unverified 而非失败 (取舍 3 / 决策 10)
            area_m2=float(sp.area_m2) if sp.area_m2 is not None else None))
    if stale:
        _err(409, "STALE_CLAIM", "认领的铺位在确认之后已不可发布，请重判后重新确认", stale=stale)
    return identity
```

- [ ] **Step 4: 写发布编排**

创建 `app/backend/app/plan_publish.py`：

```python
"""发布编排 (spec §2 状态机 / §5 闸 3~5)。

全计划里唯一能改变线上状态的动作: 把已确认的 revision 构建成发布版 SVG、换掉该层生效指针。
构建本身是 Task 5 的纯函数, 本模块只负责两件事 —— 喂给它什么 (包内底图 + 裁决身份表),
以及闸不过怎么办 (什么都不动, 把报告原样奉还)。
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from . import releases
from .adjudication import _err, package_of, publish_identity
from .audit import write_audit
from .collaboration import advance_project_resource, lock_project_resource, publish_event
from .common import bump_version
from .models import PlanRevision
from .release_build import build_release

PUBLISHABLE_STATES = ("confirmed", "superseded")   # superseded = 回滚通道 (取舍 2)
REPORT_KEYS = ("passed", "gates", "errors", "area_unverified", "denied_text", "fixed",
               "space_count")


def _report_slice(report: dict) -> dict:
    return {k: report[k] for k in REPORT_KEYS}


def publish_revision(db: Session, user, rev: PlanRevision, *,
                     expected_version: int | None = None) -> dict:
    if rev.status not in PUBLISHABLE_STATES:
        _err(409, "INVALID_TRANSITION", "只有已确认的刷新包才能发布",
             status=rev.status, allowed=list(PUBLISHABLE_STATES))
    pkg = package_of(rev)
    identity = publish_identity(db, user.project_id, rev)
    # 锁序: 项目资源位 → 事件计数器。构建放在锁内是有意的 —— 两个管理员同时发布同一层时
    # 指针只能被写一次; 代价是锁里多占 ≈1 秒构建, 而发布是低频人工动作, 这笔划得来。
    lock_project_resource(db, user.project_id, releases.refresh_resource(rev.floor),
                          expected_version)
    previous = releases.published_revision(db, user.project_id, rev.floor)
    if previous is not None and previous.revision_id == rev.revision_id:
        _err(409, "INVALID_TRANSITION", "该版本已是当前生效版", revision_id=rev.revision_id)

    out_dir = releases.revision_dir(rev.floor, rev.revision_id)
    base = releases.write_base_svg(rev.floor, rev.revision_id, pkg.text(f"{rev.floor}_base.svg"))
    report = build_release(base, out_dir, floor=rev.floor, revision_id=rev.revision_id,
                           identity=identity, report_dir=out_dir)
    if not report["passed"]:
        # 闸不过: 状态、指针、主数据一律不动, 提前返回。构建器已经把产物与报告写进了 revision
        # 目录, 但指针不指它, 线上就还是上一版 (取舍 1); 留着失败产物是因为管理员要看的是
        # 哪个闸红了, 而不是"发布失败"四个字, 且重发同包必然覆盖不会积垃圾。
        _err(409, "RELEASE_GATE_FAILED",
             f"发布闸未通过 ({rev.floor} / {rev.revision_id})，线上仍用当前生效版",
             report=_report_slice(report))

    from_status, now = rev.status, datetime.now(timezone.utc)
    superseded = None
    if previous is not None:
        previous.status = "superseded"
        bump_version(previous, user.username)
        superseded = previous.revision_id
    rev.status = "published"
    rev.published_at = now
    bump_version(rev, user.username)
    db.flush()
    artifact = releases.artifact_file(rev.floor, rev.revision_id)
    releases.set_pointer(db, user.project_id, rev.floor, rev.revision_id, artifact)
    version = advance_project_resource(db, user.project_id, releases.refresh_resource(rev.floor))
    write_audit(db, object_type="plan_revision", object_id=rev.revision_id, action="publish",
                operator=user.username, source="pipeline",          # spec §5 闸 5
                before={"status": from_status, "current_revision_id": superseded},
                after={"status": "published", "revision_id": rev.revision_id, "floor": rev.floor,
                       "artifact_path": str(artifact), "gates": report["gates"]})
    publish_event(db, user.project_id, "plan_revision_published",
                  payload={"revision_id": rev.revision_id, "floor": rev.floor,
                           "previous_revision_id": superseded}, data_changed=True)
    return {"revision_id": rev.revision_id, "floor": rev.floor, "status": "published",
            "published_at": now.isoformat(), "refresh_version": version,
            "superseded_revision_id": superseded, "artifact_path": artifact.as_posix(),
            "report": _report_slice(report)}
```

`artifact` 的路径与 `build_release` 写出的 `out_dir / f"{floor}_release.svg"` 是同一个 —— 这个等式是"指针指向的文件就是刚构建的那份"的唯一保证，Task 11 的读路径完全依赖它。

- [ ] **Step 5: 加发布端点**

在 `app/backend/app/routers/revisions.py` 把 `from .. import adjudication, releases` 改为 `from .. import adjudication, plan_publish, releases`，在 `ConfirmBody` 之后追加 `PublishBody`，在 `confirm_revision` 之后追加端点：

```python
class PublishBody(BaseModel):
    expected_version: int | None = Field(default=None, ge=1)


@router.post("/{revision_id}/publish")
def publish_revision(revision_id: str, body: PublishBody,
                     user=Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    rev = _owned(db, user.project_id, revision_id)
    out = plan_publish.publish_revision(db, user, rev, expected_version=body.expected_version)
    db.commit()
    bump()        # 线上底图换了文件: 地图缓存与 SSE 必须同刻跟上 (spec §7.2)
    return out
```

改 `app/backend/Dockerfile`：第 26 行 `COPY dont_read_this_fold/DPGCTJ.xlsx ...` 之后追加一行（取舍 4）：

```dockerfile
# 底图显示文字白名单口径 (app/release_build.py 与 scripts/dxf_to_svg.py 共用同一份)
COPY scripts/display_text.py /srv/scripts/display_text.py
```

- [ ] **Step 6: 跑测试确认通过**

Run: `python -m pytest app/backend/tests/test_revisions_api.py -q`
Expected: PASS（Task 6 的 14 + Task 7 的 13 + Task 8 的 10 + 本任务 12 = 49 passed）

Run: `python -m pytest app/backend/tests -q`
Expected: 全绿。`rev_env.cleanup()` 已覆盖指针与 revision 行，本任务不新增需要额外回收的表。

Run（有 Docker 才做，没有就在提交里写明未实测）：
```bash
docker build -f app/backend/Dockerfile -t choukai-api:p1t9 .
docker run --rm --entrypoint python choukai-api:p1t9 -c "from app.release_build import build_release; print('import-ok')"
```
Expected: `import-ok`（改 Dockerfile 之前这条会 `ModuleNotFoundError: No module named 'display_text'`）

- [ ] **Step 7: 提交**

先把提交正文写到 `.qualification/_git_msgs/p1t9_publish.txt`：

```
feat(api): publish a confirmed refresh by moving the floor pointer

Agent-Decision: 发布只换指针不写主数据, superseded 状态允许再发即回滚 —— 把"改数据"与
"改线上图"拆开, 管理员可以在 confirm 之后先补台账面积再 publish; 面积闸比多边形实算与
台账 area_m2 而非图纸标注, 因为 area_drawn_m2 本身就来自同一份包, 拿它对账是同义反复
Agent-Limitation: 单层发布, 跨层原子性按 spec §9 不做; 闸不过时失败产物留在 revision
目录当证据 (指针不指它); 镜像内 display_text 路径只在有 Docker 的机器上实测
```

```bash
git add app/backend/app/plan_publish.py app/backend/app/adjudication.py app/backend/app/releases.py app/backend/app/routers/revisions.py app/backend/Dockerfile app/backend/tests/test_revisions_api.py
git commit -F .qualification/_git_msgs/p1t9_publish.txt
```

独立验证：`git log --oneline -1` 应出现新提交，`git status --porcelain` 应只剩后续任务的文件。

---

### Task 10: bootstrap 转录（L1/B1 上线当场 no-op）

**Files:**
- Create: `app/backend/app/bootstrap_release.py`
- Test: `app/backend/tests/test_bootstrap_release.py`

**Interfaces:**
- Consumes：Task 4 的 `revision_package.{load_package, parse_suggestions, PackageError}` 与夹具 `refresh_fixture.{base_svg, mapping_csv}`；Task 5 的 `release_build.build_release`；Task 6 的 `releases.{store_package, package_file, artifact_file, report_file, revision_dir, pointer_of, set_pointer, write_base_svg}`；Task 7 的 `adjudication.{_err, serials, suggestion_index}`；Task 9 的 `adjudication.publish_identity`；`audit.write_audit`；`config.{PROJECT_ID, SPACES_CSV_DIR, CODED_SVG_DIR}`；`db.SessionLocal`；`models.{PlanRevision, Space, SpaceAdjudication}`。
- Produces：
  - `bootstrap_release.FLOORS = ("L1", "B1")` —— 上线时唯一已有生效版的两层（此处写死是故意的：L2–L5 上线时本来就没图，它们走刷新流程本身）
  - `bootstrap_release.default_mapping(floor) -> Path` / `default_coded_svg(floor) -> Path`
  - `bootstrap_release.build_bootstrap_package(floor, *, mapping_csv: Path, coded_svg: Path) -> bytes`
  - `bootstrap_release.bootstrap_floor(db, floor, *, data: bytes | None = None, mapping_csv: Path | None = None, coded_svg: Path | None = None, project_id: str = config.PROJECT_ID, operator: str = "bootstrap") -> dict`（**不 commit**）→ `{floor, revision_id, already, zone_count, claimed, not_on_plan, unplaced_spaces, artifact_path, report}`
  - `bootstrap_release.main(argv: list[str] | None = None) -> int`（每层一个事务、幂等、闸不过返回 1）
  - 错误码：`SOURCE_MISSING` / `DUPLICATE_CLAIM` / `RELEASE_GATE_FAILED` / `PACKAGE_*`（由 `load_package` 逐字透传）

**实测依据（已核对，不是假设）**：`data/{L1,B1}_shop_mapping.csv` 存在且列名与 `parse_suggestions` 逐字一致（12 列：最终招商编号…中心Y_m），L1 42 行 / B1 55 行，`SVG分区ID` 去重后与 `output/shop_codes/{floor}/{floor}_base_coded.svg` 里的 `id="{floor}-ZONE-NN"` **双向完全相等**（差集 0/0）。两个目录都在镜像里（[Dockerfile#L24-L25](file:///d:/Codex/ChoukaiManager/app/backend/Dockerfile#L24-L25) `COPY data/` 与 `COPY output/shop_codes/`），而仓库根 `svg/` **不进镜像** —— 这就是 bootstrap 取 coded SVG 而不取 `svg/{floor}_base.svg` 的原因。

**四个取舍，都要写进代码注释**：

1. **转录而不重算身份。** 绑定的权威源是 `Space.svg_element_id`（平台上线前已由人确认并发过图的那个事实），不是 mapping 表里的建议列。因此写入的 `outcome` 是 `manual_code`（管理员给定）而不是 `adopted_suggestion` —— 后者会把"本次采纳了管线建议"当成新的判定来历，而 B1 那两行 `匹配方式="编号文字在分区外 1.1 m"` 在 Task 7 的规则下本就不可采纳，写成 adoption 会直接 422。`cad_code` 仍然从 mapping 表取（它是图纸原文留痕，不是身份）。
2. **拼包不造假。** 包内只放**真实存在**的两件：底图与 mapping 表。不伪造 `convert_report.json`、不伪造五条证据日志、`dxf_sha256` 置空而不是编一个看着像的 hash —— 核验的意义在于每一件都对得上，掺一件假的就全盘假。`load_package` 只强制底图与清单一致，不要求件数，所以两件也是合规包。
3. **身份表走 `publish_identity` 而不是自己拼。** bootstrap 先写裁决行、再读回来算 `ZoneIdentity` —— 用的是 API 发布路径同一个函数。好处不是省事，是**闸完全同质**：转录出的包与刷新流程发布的包过同一道闸，不会出现在线上能过、在 bootstrap 能过不了（或反之）的两套口径。
4. **失败就一行也不写，且不发事件也不 `bump()`。** "切换当场 no-op"意味着 bootstrap 不能推高 `data_revision`（没有任何客户端可见的数据变了）；而闸不过时回滚整个事务比"先存个半成品上线"好 —— 入口脚本 `set -e` 会因此直接挡住启动，这与今天 `build_release_svg` 闸不过就 exit 1 的行为逐字相同，不是新的风险。

- [ ] **Step 1: 写失败测试**

创建 `app/backend/tests/test_bootstrap_release.py`：

```python
# -*- coding: utf-8 -*-
"""上线转录: 把"已有 DB 空间 + 上线前发布图"转成已发布 revision (spec §5 / 决策 3)。"""
import json
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app import events, releases
from app.bootstrap_release import bootstrap_floor, build_bootstrap_package, default_coded_svg
from app.models import FloorReleasePointer, PlanRevision, Space, SpaceAdjudication
from app.revision_package import load_package, parse_suggestions
from refresh_fixture import base_svg, mapping_csv

ROOT = Path(__file__).resolve().parents[2]          # 仓库根


@pytest.fixture()
def sources(tmp_path, rev_env):
    """把上线前的两件真产物落到临时目录 (格式与 data/L1_shop_mapping.csv 同构)。

    层固定 L3/L4 且必带 `rev_env`: `rev_env.cleanup()` 按楼层回收 Space / 裁决行 / 指针 /
    revision 与落盘目录。这里 `svg_element_id` 必须是真流水号而不是 "TEST-xxx" ——
    join 就是靠它转录的; 回收靠楼层, 不靠前缀。
    """
    def make(floor="L3"):
        coded = tmp_path / f"{floor}_base_coded.svg"
        coded.write_text(base_svg(floor), encoding="utf-8")
        mapping = tmp_path / f"{floor}_shop_mapping.csv"
        mapping.write_text(mapping_csv(floor), encoding="utf-8-sig")
        return mapping, coded
    return make


def boot_space(*, code, serial, floor="L3", area=None, leasing="L101"):
    from app.collaboration import initialize_shop
    from app.config import PROJECT_ID
    from app.db import SessionLocal
    with SessionLocal() as s:
        sp = Space(project_id=PROJECT_ID, space_code=code, leasing_code=leasing, floor=floor,
                   status="active", svg_element_id=serial, svg_file=f"{floor}_release.svg",
                   area_m2=area, area_drawn_m2=area, updated_by="test")
        s.add(sp)
        s.flush()
        initialize_shop(s, sp)
        s.commit()
        return sp.space_uid


def rows_for(s, rid):
    return {r.zone_serial: r for r in s.scalars(
        select(SpaceAdjudication).where(SpaceAdjudication.revision_id == rid))}


def test_bootstrap_package_round_trips_through_the_real_parser(sources, rev_env):
    mapping, coded = sources()
    data = build_bootstrap_package("L3", mapping_csv=mapping, coded_svg=coded)
    pkg = load_package(data)                      # 后端自身的核验就是杂桩
    assert pkg.floor == "L3" and pkg.zone_count == 2
    assert pkg.source_dxf == "bootstrap-L3" and pkg.dxf_sha256 == ""
    assert set(pkg.files) == {"L3_base.svg", "mapping/L3_shop_mapping.csv"}


def test_bootstrap_transcribes_the_existing_serial_join(sources, rev_env):
    uid1 = boot_space(code="L3-SHOP-101", serial="L3-ZONE-01")
    mapping, coded = sources()
    with rev_env.session() as s:
        out = bootstrap_floor(s, "L3", mapping_csv=mapping, coded_svg=coded)
        s.commit()
        adj = rows_for(s, out["revision_id"])
        assert adj["L3-ZONE-01"].outcome == "manual_code"
        assert adj["L3-ZONE-01"].space_uid == uid1
        assert adj["L3-ZONE-01"].cad_code == "NL101"      # 图纸原文从 mapping 表来
        assert adj["L3-ZONE-02"].outcome == "not_on_plan"  # 没人登记这个 serial
        assert adj["L3-ZONE-02"].space_uid is None
    assert (out["claimed"], out["not_on_plan"], out["zone_count"]) == (1, 1, 2)


def test_bootstrap_publishes_and_moves_the_pointer(sources, rev_env):
    uid = boot_space(code="L3-SHOP-101", serial="L3-ZONE-01")
    mapping, coded = sources()
    with rev_env.session() as s:
        out = bootstrap_floor(s, "L3", mapping_csv=mapping, coded_svg=coded)
        s.commit()
        rev = s.get(PlanRevision, out["revision_id"])
        pointer = s.get(FloorReleasePointer, (rev_env.project_id, "L3"))
        assert rev.status == "published" and rev.published_at is not None
        assert rev.confirmed_at is not None        # 转录本身就是确认
        assert pointer.revision_id == rev.revision_id
        assert pointer.artifact_path == str(releases.artifact_file("L3", rev.revision_id))
        assert Path(releases.package_file("L3", rev.revision_id)).is_file()   # 可回滚的前提
        xml = Path(pointer.artifact_path).read_text(encoding="utf-8")
    assert f'id="space-{uid}"' in xml and 'data-zone-serial="L3-ZONE-01"' in xml
    assert json.loads(releases.report_file("L3", rev.revision_id).read_text())["passed"] is True


def test_bootstrap_is_idempotent(sources, rev_env):
    """入口脚本每次启动都跑一遍, 所以第二次必须既不动指针也不新建行。"""
    boot_space(code="L3-SHOP-101", serial="L3-ZONE-01")
    mapping, coded = sources()
    with rev_env.session() as s:
        first = bootstrap_floor(s, "L3", mapping_csv=mapping, coded_svg=coded)
        s.commit()
        second = bootstrap_floor(s, "L3", mapping_csv=mapping, coded_svg=coded)
        s.commit()
        assert second["already"] is True and second["revision_id"] == first["revision_id"]
        assert s.scalar(select(func.count()).select_from(PlanRevision)) == 1
        assert s.scalar(select(func.count()).select_from(SpaceAdjudication)) == 2


def test_bootstrap_leaves_nothing_behind_when_a_gate_fails(sources, rev_env):
    """台账面积与图纸差 90 倍: 闸不过必须整单不落, 而不是留一个半成品生效版。"""
    boot_space(code="L3-SHOP-101", serial="L3-ZONE-01", area=9000.0)
    mapping, coded = sources()
    with rev_env.session() as s:
        with pytest.raises(Exception) as caught:
            bootstrap_floor(s, "L3", mapping_csv=mapping, coded_svg=coded)
        s.rollback()
        assert "RELEASE_GATE_FAILED" in str(caught.value.detail)
        assert s.scalar(select(func.count()).select_from(PlanRevision)) == 0
        assert s.scalar(select(func.count()).select_from(SpaceAdjudication)) == 0
        assert releases.pointer_of(s, rev_env.project_id, "L3") is None


def test_bootstrap_refuses_two_shops_on_one_serial(sources, rev_env):
    boot_space(code="L3-SHOP-101", serial="L3-ZONE-01")
    boot_space(code="L3-SHOP-102", serial="L3-ZONE-01")
    mapping, coded = sources()
    with rev_env.session() as s:
        with pytest.raises(Exception) as caught:
            bootstrap_floor(s, "L3", mapping_csv=mapping, coded_svg=coded)
        assert caught.value.detail["code"] == "DUPLICATE_CLAIM"
        assert caught.value.detail["details"]["zone_serial"] == "L3-ZONE-01"


def test_bootstrap_reports_a_missing_pre_launch_source(rev_env):
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as caught:
        build_bootstrap_package("L3", mapping_csv=Path("/nope/x.csv"),
                                coded_svg=default_coded_svg("L3"))
    assert caught.value.detail["code"] == "SOURCE_MISSING"


def test_bootstrap_does_not_bump_data_revision_or_emit_events(sources, rev_env):
    """no-op 切换: 图的内容与主数据都没变, 所以事件游标必须原封不动。"""
    boot_space(code="L3-SHOP-101", serial="L3-ZONE-01")
    mapping, coded = sources()
    with rev_env.session() as s:
        before = events.cursor_state(s, rev_env.project_id)
    with rev_env.session() as s:
        bootstrap_floor(s, "L3", mapping_csv=mapping, coded_svg=coded)
        s.commit()
    with rev_env.session() as s:
        assert events.cursor_state(s, rev_env.project_id) == before


def test_the_shipped_l1_inputs_are_readable_by_the_package_parser(rev_env):
    """不跑库、只证明生产输入的形状能被新解析器读: bootstrap 上线当日不会第一个红。"""
    text = (ROOT / "data" / "L1_shop_mapping.csv").read_text(encoding="utf-8-sig")
    rows = parse_suggestions(text)
    assert len(rows) == 42
    assert {r["state"] for r in rows} == {"unique"}
    assert all(r["zone_serial"].startswith("L1-ZONE-") for r in rows)
    serials = set(r["zone_serial"] for r in rows)
    coded = default_coded_svg("L1")
    if coded.is_file():                       # 开发态有, CI 的 checkout 也有 (产物已 tracked)
        from app.revision_package import zone_serials
        assert set(zone_serials(coded.read_text(encoding="utf-8", errors="replace"))) == serials
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest app/backend/tests/test_bootstrap_release.py -q`
Expected: FAIL —— `ModuleNotFoundError: No module named 'app.bootstrap_release'`

- [ ] **Step 3: 写 bootstrap**

创建 `app/backend/app/bootstrap_release.py`：

```python
"""上线转录: 把某层"当前 DB 空间 + 上线前已发过的图"转成一个已发布 revision。

存在的理由 (spec §5 / 决策 3): 读路径与 readiness 从"固定发布目录 + serial 字符串 join"
改成"按指针 + id 由 uid 派生"之后, 上线那一刻必须有一个生效版可指, 否则 L1/B1 直接从
有图变成没图。本模块不引入任何新判定 —— 它只把上线前**已由人确认**的那份 serial↔uid
关系转录成裁决行, 让切换当场是 no-op。L2–L5 首次建库不走这里, 走刷新流程本身
(spec §6: 首次把 L2–L5 建库与后续刷新是同一条路径)。
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config, releases
from .adjudication import _err, publish_identity, serials, suggestion_index
from .audit import write_audit
from .models import PlanRevision, Space, SpaceAdjudication
from .release_build import build_release
from .revision_package import load_package, zone_serials

FLOORS = ("L1", "B1")          # 上线时唯一已有生效版的两层 (写死是故意的, 见取舍 1)
MANIFEST = "revision.json"
MAX_CAD_CODE = 64              # 与 SpaceAdjudication.cad_code 长度一致


def default_mapping(floor: str) -> Path:
    return config.SPACES_CSV_DIR / f"{floor}_shop_mapping.csv"


def default_coded_svg(floor: str) -> Path:
    return config.CODED_SVG_DIR / floor / f"{floor}_base_coded.svg"


def build_bootstrap_package(floor: str, *, mapping_csv: Path, coded_svg: Path) -> bytes:
    """拼一个只含真东西的合规包 (取舍 2): 底图 + mapping 表。

    上线前那一轮的沙箱不入库, 能拿到的就是这两件。件数少不违规: `load_package` 只强制
    底图存在与清单 hash 逐字对上, 而 `suggestion_index` 只按后缀找 `*_shop_mapping.csv`。
    `source_dxf` 不是一个真文件名, 但 `dxf_sha256` 与 `report_source` 一律置空而不是编
    一个看着像的值 —— 核验里掺一件假的就全盘假。
    """
    for name, path in (("底图", coded_svg), ("mapping 表", mapping_csv)):
        if not Path(path).is_file():
            _err(409, "SOURCE_MISSING", f"上线前{name}不可得: {path}", floor=floor)
    base_bytes = Path(coded_svg).read_bytes()
    entries = {f"{floor}_base.svg": base_bytes,
               f"mapping/{floor}_shop_mapping.csv": Path(mapping_csv).read_bytes()}
    files = {k: hashlib.sha256(v).hexdigest() for k, v in entries.items()}
    manifest = {"schema": "choukai-refresh-package/1", "floor": floor,
                "source_dxf": f"bootstrap-{floor}", "dxf_sha256": "", "drawn_date": "",
                "packaged_by": "bootstrap", "code_rule": "", "report_source": "",
                "zone_count": len(set(zone_serials(base_bytes.decode("utf-8", errors="replace")))),
                "files": files}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, sort_keys=True))
        for k, v in entries.items():
            z.writestr(k, v)
    return buf.getvalue()
```

这里用 `zone_serials(文本)` 而不是 `adjudication.serials(pkg)`：后者需要一个已存好的
`RefreshPackage`，而本函数正是为了**造**那个包 —— 拼字节时手里只有文本。两者走同一个
`zone_serials`，所以正则仍只有一份。

同一个文件继续追加主函数：

```python
def bootstrap_floor(db: Session, floor: str, *, data: bytes | None = None,
                    mapping_csv: Path | None = None, coded_svg: Path | None = None,
                    project_id: str = config.PROJECT_ID,
                    operator: str = "bootstrap") -> dict:
    """转录一个已发布 revision + 指针。**不 commit** (与裁决/发布同一约定)。

    幂等性来自内容寻址: 两件输入不变 ⇒ revision_id 不变 ⇒ 第二次直接返回 already。
    """
    if data is None:
        data = build_bootstrap_package(floor, mapping_csv=mapping_csv or default_mapping(floor),
                                       coded_svg=coded_svg or default_coded_svg(floor))
    pkg = load_package(data)
    pointer = releases.pointer_of(db, project_id, floor)
    if pointer is not None and pointer.revision_id == pkg.revision_id \
            and Path(pointer.artifact_path).is_file():
        return {"floor": floor, "revision_id": pkg.revision_id, "already": True,
                "zone_count": pkg.zone_count, "claimed": None, "not_on_plan": None,
                "unplaced_spaces": None, "artifact_path": pointer.artifact_path,
                "report": {"passed": True, "gates": {}, "errors": [], "area_unverified": 0}}

    # 权威源是 Space.svg_element_id —— 上线前已由人确认并发在图上的那个事实 (取舍 1)。
    zones = set(serials(pkg))
    by_serial: dict[str, Space] = {}
    unplaced: list[str] = []
    for sp in db.scalars(select(Space).where(Space.project_id == project_id,
                                             Space.floor == floor,
                                             Space.status == "active")):
        serial = sp.svg_element_id or ""
        if serial not in zones:
            unplaced.append(sp.space_uid)          # §3.2 未落图队列, 不自动归档也不臆造绑定
            continue
        holder = by_serial.get(serial)
        if holder is not None:
            _err(409, "DUPLICATE_CLAIM", f"{floor} 上两个铺位登记了同一个分区流水号，请先分流",
                 zone_serial=serial, space_uids=sorted([holder.space_uid, sp.space_uid]))
        by_serial[serial] = sp

    now = datetime.now(timezone.utc)
    path = releases.store_package(floor, pkg.revision_id, data)
    rev = PlanRevision(project_id=project_id, revision_id=pkg.revision_id, floor=floor,
                       status="published", source_dxf=pkg.source_dxf[:256],
                       dxf_sha256=pkg.dxf_sha256, drawn_date=pkg.drawn_date,
                       packaged_by=pkg.packaged_by, zone_count=pkg.zone_count,
                       geom_hashes=sorted(pkg.geom_hashes), files=dict(pkg.files),
                       package_path=path.as_posix(), confirmed_at=now, published_at=now,
                       updated_by=operator)
    db.add(rev)
    suggested = suggestion_index(pkg)
    for serial in sorted(zones):
        sp = by_serial.get(serial)
        raw = (suggested.get(serial) or {}).get("cad_text") or ""
        db.add(SpaceAdjudication(project_id=project_id, revision_id=pkg.revision_id,
                                 zone_serial=serial, space_uid=sp.space_uid if sp else None,
                                 cad_code=raw[:MAX_CAD_CODE] or None,
                                 outcome="manual_code" if sp else "not_on_plan",
                                 adjudicated_by=operator, adjudicated_at=now,
                                 updated_by=operator))
    db.flush()

    # 身份表走 API 发布同一个函数 (取舍 3): 转录与刷新同质, 闸不会有两套口径。
    identity = publish_identity(db, project_id, rev)
    out_dir = releases.revision_dir(floor, pkg.revision_id)
    base = releases.write_base_svg(floor, pkg.revision_id, pkg.text(f"{floor}_base.svg"))
    report = build_release(base, out_dir, floor=floor, revision_id=pkg.revision_id,
                           identity=identity, report_dir=out_dir)
    if not report["passed"]:
        _err(409, "RELEASE_GATE_FAILED", f"{floor} 上线转录未过发布闸，本次未写入任何内容",
             report={k: report[k] for k in ("gates", "errors", "area_unverified", "denied_text")})

    artifact = releases.artifact_file(floor, pkg.revision_id)
    releases.set_pointer(db, project_id, floor, pkg.revision_id, artifact)
    write_audit(db, object_type="plan_revision", object_id=pkg.revision_id, action="bootstrap",
                operator=operator, source="pipeline",
                after={"floor": floor, "status": "published", "claimed": len(by_serial),
                       "not_on_plan": len(zones) - len(by_serial),
                       "unplaced_spaces": len(unplaced), "artifact_path": str(artifact)})
    return {"floor": floor, "revision_id": pkg.revision_id, "already": False,
            "zone_count": len(zones), "claimed": len(by_serial),
            "not_on_plan": len(zones) - len(by_serial), "unplaced_spaces": len(unplaced),
            "artifact_path": artifact.as_posix(),
            "report": {k: report[k] for k in ("passed", "gates", "errors", "area_unverified")}}


def main(argv: list[str] | None = None) -> int:
    """每层一个事务。闸不过 ⇒ 不 commit 且返回 1 —— 入口脚本 `set -e` 会因此挡住启动,
    与今天 `build_release_svg` 闸不过就 exit 1 完全同构 (取舍 4)。"""
    ap = argparse.ArgumentParser(description="把上线前既有发布版转录为 revision + 指针 (幂等)")
    ap.add_argument("--floor", nargs="+", default=list(FLOORS))
    ap.add_argument("--operator", default="bootstrap")
    args = ap.parse_args(argv)
    from .db import SessionLocal
    ok = True
    for floor in args.floor:
        with SessionLocal() as db:
            try:
                out = bootstrap_floor(db, floor, operator=args.operator)
                db.commit()
            except Exception as exc:                # 包含 HTTPException: 转录失败必须可读不可栈
                db.rollback()
                detail = getattr(exc, "detail", None)
                print(f"{floor}: " + (f"{detail['code']} {detail['message']}" if isinstance(detail, dict)
                                      else f"{type(exc).__name__}: {exc}"), file=sys.stderr)
                ok = False
                continue
            print(json.dumps({k: out[k] for k in ("floor", "revision_id", "already", "zone_count",
                                                 "claimed", "not_on_plan", "unplaced_spaces")},
                             ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
```

上面只有一处需要回头确认：`build_bootstrap_package` 里算 `zone_count` 用的是 `zone_serials`（接文本），而 `bootstrap_floor` 里列分区用的是 `serials(pkg)`（接已存好的包）—— 不矛盾，前者在拼字节、后者在读包。

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest app/backend/tests/test_bootstrap_release.py -q`
Expected: PASS（9 passed）

Run: `python -m pytest app/backend/tests -q`
Expected: 全绿。**重点看 `test_codes.py`**：本任务创建的 L3 active 铺位带的是真流水号 `svg_element_id`（不是 `TEST-` 前缀），全靠 `rev_env` 按楼层回收；少一个 `rev_env` 参数就会多一条"97 个 active 空间"的失败。

- [ ] **Step 5: 本地跑一次真 L1 转录（不入库，只验证）**

Run: `python -m app.bootstrap_release --floor L1 --operator manual-check`（工作目录 `app/backend`，开发库副本）
Expected: 一行 JSON：`claimed` = 42、`not_on_plan` = 0、`unplaced_spaces` = 0；失败则说明真图与真库对不上，**先把数字记到提交说明的 `Agent-Limitation` 里再往下走**，不要为了跑通而改闸。

验证完把开发库恢复回干净状态：`python -m pytest app/backend/tests/test_bootstrap_release.py -q` 不依赖这一步的产物。

- [ ] **Step 6: 提交**

先把提交正文写到 `.qualification/_git_msgs/p1t10_bootstrap.txt`：

```
feat(release): transcribe pre-launch L1/B1 releases into revisions and pointers

Agent-Decision: 转录的绑定权威源是 Space.svg_element_id 而不是 mapping 建议列, 因此裁决
行写成 manual_code (B1 那两行 outside 在 Task 7 规则下不可采纳); 身份表复用 publish_identity,
让 bootstrap 与刷新流程过同一道闸。包内只放底图与 mapping 两件真产物, 不伪造证据日志与 DXF hash
Agent-Limitation: 仅 L1/B1; 上线前沙箱已不可得, 包里的 base 实为带编码的 coded 版 (构建器会把
身份属性全覆盖或全剔, 产物不受影响); 不推高 data_revision, 不发事件
```

```bash
git add app/backend/app/bootstrap_release.py app/backend/tests/test_bootstrap_release.py
git commit -F .qualification/_git_msgs/p1t10_bootstrap.txt
```

独立验证：`git log --oneline -1` 应出现新提交，`git status --porcelain` 应只剩后续任务的文件。

---

### Task 11: 读路径改按生效指针（readiness 与 `/api/map/svg/{floor}`）

**Files:**
- Modify: `app/backend/app/readiness.py`（[L1-L39](file:///d:/Codex/ChoukaiManager/app/backend/app/readiness.py#L1-L39) 整段替换；`check_readiness` 只改 L68 的 except 元组）
- Modify: `app/backend/app/routers/mapstate.py`（[L17](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/mapstate.py#L17) import、[L102-L109](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/mapstate.py#L102-L109) `map_svg`）
- Modify: `app/backend/tests/test_readiness.py`（[L118-L137](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_readiness.py#L118-L137) 夹具、[L153-L187](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_readiness.py#L153-L187) 故障用例、[L190-L215](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_readiness.py#L190-L215) legacy 用例整条替换）
- Modify: `app/backend/tests/test_revisions_api.py`（文件末尾追加读路径用例）

**Interfaces:**
- Consumes：
  - Task 6 `app/releases.py`：`current_artifact(db, project_id, floor) -> Path | None`（读路径唯一入口）、`STORAGE_ROOT`（夹具里要 monkeypatch 的就是它）
  - Task 2 模型：`FloorReleasePointer(project_id, floor, revision_id, artifact_path)`、`PlanRevision.status/revision_id/floor`、`SpaceAdjudication(revision_id, zone_serial, space_uid)`
  - Task 5 `app.svg_primitives.safe_parse(path: Path) -> ET.ElementTree`（拒绝 DTD/ENTITY，抛 `ValueError`）
  - Task 10 `bootstrap_release.bootstrap_floor(db, floor, *, data=None, mapping_csv=None, coded_svg=None, project_id=…, operator=…)`
  - Task 5 写进产物的三个属性：根上 `data-release="1"` / `data-revision={revision_id}`，每个 space 元素上 `data-zone-serial`，被认领元素 `id == space-{uid}` + `data-space-uid`
- Produces：
  - `readiness.MAX_ARTIFACT_BYTES = 2 * 1024 * 1024`
  - `readiness._artifact_matches(db, revision, artifact: Path) -> bool`
  - `readiness.release_matches(db) -> bool` —— **语义已从"97 个 active 空间 == 图上元素"换成"指针集合自洽"**；check 键名仍是 `release`（`test_readiness.py` 的 `checks['release'] is False` 断言因此不用改）
  - `GET /api/map/svg/{floor}` 的 404 语义：`SVG_NOT_FOUND` 现在表示"该楼层没有生效版"（无指针，或指针文件已丢），不再表示"某个固定文件名不存在"。Task 13 的前端状态区分就建在这句话上。

**四个取舍**：

1. **readiness 不再数 97，也不再校验楼层集合**（spec §5 表第 1 行）。旧实现把"当前 active 空间数 == 97"和"楼层集合 == {L1, B1}"当成契约，于是多一层楼、少一个铺位都会让生产起不来 —— 而这正是本计划要解锁的两件事。替换后的对账对象是一条链：指针 → `status=='published'` 的 revision → 磁盘产物 → 该 revision 的裁决行。链上任何一环对不上就 not_ready，链外有多少铺位与检查无关。
2. **生产零指针 = not_ready，开发零指针 = ready**。这不是双标：生产一个生效版都没有，唯一现实解释是数据卷被截断（新卷、卷名改动、恢复演练后没挂回来），此时把空图放上去比拒绝启动更糟；开发态与 L2–L5 首次建库前的空库本来就是这个形状，拒绝启动会让人无法开始第一次刷新。
3. **不校验"每个 active 铺位都出现在图上"**。那是 Task 8 confirm 闸的职责。§3.2 明确允许"未落图队列"存在，readiness 若重复这条判据，就会把一个待处理的铺位升级成停机事故。这里只判"已经发布出去的东西内部是否自洽"。
4. **`_artifact_matches` 的对账基准是裁决表，不是 spaces 表**。等数换号（spec §1.2 的根因）之所以危险，就是因为它能让图上每个 uid 都合法、但挂在了错的多边形上；只有拿"产物里画出来的 `(serial, uid)` 配对"去比"裁决行里的 `(serial, uid)` 配对"才能发现它。spaces 表在这里只用来确认被认领的 uid 仍然存在且楼层正确（归档允许，删除不允许）。

- [ ] **Step 1: 改 `test_readiness.py` 的夹具**

把 [L12](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_readiness.py#L12) 的模型导入补全，并在 `import xml.etree.ElementTree as ET` 之后注册命名空间（真产物带 `xmlns`，不注册的话 `tree.write` 会写出 `ns0:` 前缀）：

```python
from app import config, main
from app.models import FloorReleasePointer, NodeInstance, PlanRevision, ProjectConfig, Space
from app.svg_primitives import SVG_NS

ET.register_namespace('', SVG_NS)
```

然后把 `ready_release`（[L118-L137](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_readiness.py#L118-L137)）整条替换 —— 旧夹具手捏假 SVG 并把 `readiness.RELEASE_SVG_DIR` 指过去，假 SVG 的 `id` 直接抄 `svg_element_id`，在新口径下它证明不了任何东西：

```python
@pytest.fixture
def ready_release(seed_target, monkeypatch):
    """真跑一次上线转录得到指针 + 真产物: 夹具不再手捏"看着像"的 SVG。

    返回的第三个值是 {floor: 产物绝对路径}, 故障用例要改写的就是这些文件;
    readiness 只读指针里记录的路径, 所以夹具不需要再 patch 任何目录常量。
    """
    from app import readiness, releases
    from app.bootstrap_release import bootstrap_floor
    seed, engine, directory = seed_target
    seed.seed(demo=False)
    with Session(engine) as db:
        for key, value in {'opening_date': '2028-05-01', 'milestones': {'inspection': '2028-04-01'},
                           'project_name': 'Test Project'}.items():
            db.get(ProjectConfig, (config.PROJECT_ID, key)).value = value
        db.commit()
    monkeypatch.setattr(releases, 'STORAGE_ROOT', directory / 'revisions')
    with Session(engine) as db:
        for floor in ('L1', 'B1'):
            out = bootstrap_floor(db, floor)
            # 上线输入必须零悬挂: 图上每个分区都有铺位, 每个铺位都在图上 (§3.2)
            assert out['claimed'] == out['zone_count'] > 0, out
            assert out['not_on_plan'] == 0 and out['unplaced_spaces'] == 0, out
        db.commit()
        paths = {p.floor: Path(p.artifact_path)
                 for p in db.scalars(select(FloorReleasePointer))}
    monkeypatch.setattr(readiness, 'engine', engine)
    assert set(paths) == {'L1', 'B1'}
    return readiness, engine, paths
```

该文件顶部还需要 `from pathlib import Path`（当前 [L1-L13](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_readiness.py#L1-L13) 没有它，加上）。

- [ ] **Step 2: 替换故障用例，并追加"入口脚本那条"用例**

把 [L153-L187](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_readiness.py#L153-L187) 整条替换。新增的 `deleted_zone` / `revision_attr` / `status` 三类故障都是旧口径看不见的：等数换号、产物与 revision 脱钩、指针指向一个被回滚掉的版本。

```python
@pytest.mark.parametrize('fault', ['uid', 'duplicate', 'deleted_zone', 'missing_file',
                                   'revision_attr', 'status', 'migration', 'business', 'database'])
def test_readiness_rejects_corruption_without_leaking_details(ready_release, fault):
    readiness, engine, paths = ready_release
    if fault in ('uid', 'duplicate', 'deleted_zone', 'revision_attr'):
        path = paths['L1']
        root = ET.parse(path).getroot()
        zones = root.find(f'{{{SVG_NS}}}g[@id="layer-zones"]')
        if fault == 'uid':                      # 等数换号: uid 挂到了别的分区上
            zones[0].set('data-space-uid', 'mismatched-secret-uid')
        elif fault == 'duplicate':              # 同一个分区被画了两遍
            zones.append(ET.fromstring(ET.tostring(zones[0])))
        elif fault == 'deleted_zone':           # 图上少一个分区, 裁决行还挂着
            zones.remove(zones[0])
        else:                                   # 产物自称是另一个 revision
            root.set('data-revision', 'f' * 16)
        ET.ElementTree(root).write(path, encoding='utf-8')
    elif fault == 'missing_file':
        paths['L1'].rename(paths['L1'].with_name('withheld.svg'))
    elif fault == 'status':                     # 指针回滚到一个非 published 的版本
        with Session(engine) as db:
            rid = db.get(FloorReleasePointer, (config.PROJECT_ID, 'L1')).revision_id
            db.get(PlanRevision, rid).status = 'confirmed'
            db.commit()
    elif fault == 'migration':
        with engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num='0001'"))
    elif fault == 'business':
        with Session(engine) as db:
            db.get(ProjectConfig, (config.PROJECT_ID, 'opening_date')).value = 'bad-secret-date'
            db.commit()
    else:
        from sqlalchemy import event
        def unavailable(*args):
            raise RuntimeError('secret database connection string')
        event.listen(engine, 'before_cursor_execute', unavailable)
    with TestClient(main.app) as client:
        assert client.get('/api/health/live').status_code == 200
        response = client.get('/api/health/ready')
        assert response.status_code == 503, response.text
        assert 'secret' not in response.text and 'withheld' not in response.text
        expected = {'uid': 'release', 'duplicate': 'release', 'deleted_zone': 'release',
                    'missing_file': 'release', 'revision_attr': 'release', 'status': 'release',
                    'migration': 'migrations', 'business': 'business_config',
                    'database': 'database'}[fault]
        assert response.json()['checks'][expected] is False
```

> 为什么不加"悬空指针"这一类故障：`FloorReleasePointer.revision_id` 是 FK（Task 2），写不进一个不存在的 revision。用 `status` 故障覆盖同一判据（`revision.status != 'published'`）是等价的，而且是真能发生在生产上的形状（回滚半途失败）。

再把 [L190-L215](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_readiness.py#L190-L215) 的 `test_release_build_uses_isolated_registry_and_drawn_area` **整条删掉**，换成下面这条。删它的理由是实质性的：它把 `shop.area_m2` 改成 90000 然后断言构建**仍然通过** —— 那条断言正是 Task 5 面积闸要推翻的旧口径（面积闸现在要求重算多边形面积与台账相符，±5%）。留着一个"证明绕过对账是正确行为"的用例，比留着一条红测试更危险。

```python
def test_bootstrap_command_publishes_the_shipped_inputs(seed_target):
    """入口脚本第 2 步的真产物: 仓库里的 CSV + coded SVG 必须过闸, 且让 readiness 变绿。"""
    import os
    import subprocess
    import sys
    from pathlib import Path
    from app import readiness
    seed, engine, directory = seed_target
    seed.seed(demo=False)
    environment = {**os.environ, 'DATABASE_URL': f"sqlite:///{(directory / 'readiness.db').as_posix()}",
                   'CHOUKAI_DATA_DIR': str(directory), 'AUTO_SEED': '0', 'SEED_DEMO': '0',
                   'APP_ENV': 'development', 'PYTHONDONTWRITEBYTECODE': '1'}
    argv = [sys.executable, '-B', '-m', 'app.bootstrap_release', '--floor', 'L1', '--floor', 'B1']

    def run_bootstrap():
        return subprocess.run(argv, cwd=str(Path(__file__).resolve().parents[1]),
                              env=environment, capture_output=True, text=True, timeout=180)

    first = run_bootstrap()
    assert first.returncode == 0, first.stdout + first.stderr
    rows = [json.loads(line) for line in first.stdout.splitlines() if line.startswith('{')]
    assert [row['floor'] for row in rows] == ['L1', 'B1']
    assert all(row['already'] is False and row['not_on_plan'] == 0
               and row['unplaced_spaces'] == 0 and row['claimed'] == row['zone_count'] > 0
               for row in rows), rows
    with Session(engine) as db:
        assert readiness.release_matches(db) is True
    second = run_bootstrap()
    assert second.returncode == 0, second.stdout + second.stderr
    assert all(json.loads(line)['already'] for line in second.stdout.splitlines()
               if line.startswith('{'))
    with Session(engine) as db:
        assert len(db.scalars(select(PlanRevision)).all()) == 2   # 内容寻址 ⇒ 重跑不增行
```

- [ ] **Step 3: 跑测试确认失败**

Run: `python -m pytest app/backend/tests/test_readiness.py -q`
Expected: FAIL —— `ready_release` 就起不来（旧 `release_matches` 去 `RELEASE_SVG_DIR` 找文件，而真产物在 `directory/revisions/…`），`test_readiness_accepts_consistent_release…` 报 `assert 'not_ready' == 'ready'`；故障用例则全在夹具阶段报错。`ImportError`/`AttributeError` 不应出现，出现了就是 Step 1 的导入没写对。

- [ ] **Step 4: 重写 `readiness.py` 的 L1-L39**

```python
"""Database, schema, business configuration and immutable SVG identity gates."""
import logging
from pathlib import Path

from alembic.runtime.migration import MigrationContext
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from . import config
from .business_config import validate_business_config
from .config import PROJECT_ID
from .db import engine
from .migrate import HEAD
from .models import (FloorReleasePointer, PlanRevision, ProjectConfig, Space,  # noqa: F401
                     SpaceAdjudication)
from .svg_primitives import safe_parse

log = logging.getLogger('choukai.readiness')

MAX_ARTIFACT_BYTES = 2 * 1024 * 1024


def _artifact_matches(db, revision, artifact: Path) -> bool:
    """一个指针所指的产物, 必须与它自己那一版的裁决行完全自洽。"""
    if not artifact.is_file() or artifact.stat().st_size > MAX_ARTIFACT_BYTES:
        return False
    root = safe_parse(artifact).getroot()
    if root.get('data-release') != '1' or root.get('data-revision') != revision.revision_id:
        return False
    rows = db.scalars(select(SpaceAdjudication)
                      .where(SpaceAdjudication.revision_id == revision.revision_id)).all()
    if not rows:                                   # 没有裁决行的"发布版"不是证据
        return False
    serials = {r.zone_serial for r in rows}
    claimed = {r.zone_serial: r.space_uid for r in rows if r.space_uid}
    drawn, uids = set(), set()
    for element in root.iter():
        if 'space' not in (element.get('class') or '').split():
            continue
        serial = element.get('data-zone-serial') or ''
        uid = element.get('data-space-uid')
        if serial not in serials or serial in drawn:
            return False                            # 画了裁决表没有的分区 / 画了两遍
        if element.get('id') != (f'space-{uid}' if uid else serial):
            return False                            # id 必须由 uid 派生 (决策 3)
        if uid and claimed.get(serial) != uid:
            return False                            # 等数换号就在这一步被抓住
        drawn.add(serial)
        if uid:
            uids.add(uid)
    if drawn != serials or uids != set(claimed.values()):
        return False
    for uid in uids:
        shop = db.get(Space, uid)
        if shop is None or shop.project_id != PROJECT_ID or shop.floor != revision.floor:
            return False                            # 被认领的铺位不能凭空消失或换层
    return True


def release_matches(db) -> bool:
    """按生效指针对账, 不写死铺位数也不写死楼层集合 (spec §5 表第 1 行)。

    旧实现把"active 空间 == 97"和"楼层 == {L1, B1}"当契约, 于是多一层楼或少一个
    铺位都会拒绝起服务 —— 而那两条正是本计划要解锁的事。现在对账的是一条链:
    指针 → published revision → 磁盘产物 → 该 revision 的裁决行。
    "每个 active 铺位都在图上"不在这里判: 那是 Task 8 confirm 闸的职责, §3.2 允许
    未落图队列存在, readiness 重复该判据会把一个待处理铺位升级成停机事故。
    """
    pointers = db.scalars(select(FloorReleasePointer)
                          .where(FloorReleasePointer.project_id == PROJECT_ID)).all()
    if not pointers:
        # 生产: 一块生效版都没有 ⇒ 数据卷被截断 (新卷 / 卷名改动 / 演练后没挂回来)。
        # 开发: 合法空库, L2–L5 首次建库前本来就没有生效版。
        return not config.PRODUCTION
    for pointer in pointers:
        revision = db.get(PlanRevision, pointer.revision_id)
        if revision is None or revision.status != 'published' or revision.floor != pointer.floor:
            return False
        if not _artifact_matches(db, revision, Path(pointer.artifact_path)):
            return False
    return True
```

同时把 [L68](file:///d:/Codex/ChoukaiManager/app/backend/app/readiness.py#L68) 的 except 元组改为 `(OSError, ValueError, SyntaxError)` —— `safe_parse` 抛 `ValueError`，但 `ElementTree` 解析半截文件抛的是 `ET.ParseError`（`SyntaxError` 的子类）。这一行不改，一个被截断的产物就会让 `/api/health/ready` 从"503 + 一个布尔"变成冒到外层 `except Exception` 的隐式失败，判据仍然是 fail-closed，但排障时看不到是哪个 check 挂了。

- [ ] **Step 5: 跑 readiness 测试确认通过**

Run: `python -m pytest app/backend/tests/test_readiness.py -q`
Expected: PASS（15 passed，其中故障用例 9 条）

- [ ] **Step 6: 给读路径写失败测试**

在 `app/backend/tests/test_revisions_api.py` 末尾追加（`releases`、`publish`、`confirmed_revision`、`client`、`admin`、`rev_env` 都是该文件已有的名字）：

```python
def test_map_svg_is_served_from_the_pointer(client, admin, rev_env):
    """Task 11: 同一个 URL 现在按指针读文件, 不再拼固定文件名。"""
    rid, uid = confirmed_revision(client, admin)
    assert publish(client, admin, rid).status_code == 200
    served = client.get('/api/map/svg/L3', headers=admin)
    assert served.status_code == 200, served.text
    assert served.headers['content-type'].startswith('image/svg+xml')
    assert f'id="space-{uid}"' in served.text and f'data-revision="{rid}"' in served.text

    absent = client.get('/api/map/svg/L4', headers=admin)
    assert absent.status_code == 404 and absent.json()['detail']['code'] == 'SVG_NOT_FOUND'
    # 指针还在、文件已丢 ⇒ 同一个 404, 绝不回退到某个固定目录里的旧产物
    releases.artifact_file('L3', rid).unlink()
    dropped = client.get('/api/map/svg/L3', headers=admin)
    assert dropped.status_code == 404 and dropped.json()['detail']['code'] == 'SVG_NOT_FOUND'
```

Run: `python -m pytest app/backend/tests/test_revisions_api.py::test_map_svg_is_served_from_the_pointer -q`
Expected: FAIL —— `AttributeError: module 'app.config' has no attribute 'RELEASE_SVG_DIR'` 不会出现（那是 Task 12 才删的），实际失败点是 `KeyError: 'detail'` 或直接 404（`floor not in ("L1","B1")`）而 L3 拿不到内容。

- [ ] **Step 7: 改 `mapstate.py` 的读路径**

[L17](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/mapstate.py#L17) 去掉 `RELEASE_SVG_DIR`，在同组相对导入里加一行 `from .. import releases`（`app/releases.py` 只依赖 `config` 与 `models`，不会形成循环导入）。然后把 [L102-L109](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/mapstate.py#L102-L109) 替换为：

```python
@router.get("/map/svg/{floor}")
def map_svg(floor: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """按当前生效指针分发 (spec §2): 没有生效版 ⇒ 404 SVG_NOT_FOUND。

    路径不是拼出来的: `floor` 只用来查指针行, 真正读的是指针里记录的那个绝对路径,
    所以这里不需要旧的 `floor not in ("L1","B1")` 白名单, 用户输入也进不了文件系统。
    """
    path = releases.current_artifact(db, user.project_id, floor)
    if path is None:
        raise HTTPException(404, detail={"code": "SVG_NOT_FOUND",
                                         "message": "该楼层尚无生效发布版，请先完成刷新确认与发布"})
    return Response(path.read_text(encoding="utf-8"), media_type="image/svg+xml",
                    headers={"Cache-Control": "no-cache"})
```

`Cache-Control: no-cache` 必须原样保留 —— 换指针后浏览器必须重新取，否则回滚在客户端不生效。

- [ ] **Step 8: 全量回归**

Run: `python -m pytest app/backend/tests -q`
Expected: 全绿。三条重点：
- `test_readiness.py` 现在是真转录 + 真产物，比旧夹具慢约 4 倍（9 次 bootstrap 构建），但换来的是"入口脚本那条链真的通"。
- `test_database_safety.py` / `test_recovery_tools.py` / `qualification_server.py` 这一步**不该有任何变化**：它们还在用 `CHOUKAI_RELEASE_DIR` 与 `build_release_svg`，那条路径本任务没删（Task 12 才退役）。如果它们红了，说明 `readiness` 的改动越界了。
- `test_codes.py` 仍应 97 —— `ready_release` 用的是独立 sqlite 文件，不碰共享测试库。

Run: `python scripts/test_label_filter.py`；`python scripts/test_l1_regression.py`
Expected: 两条都不因本任务变红（本任务没动管线，L1 产物字节未变）。

- [ ] **Step 9: 提交**

先把提交正文写到 `.qualification/_git_msgs/p1t11_read_paths.txt`：

```
feat(readiness): gate on release pointers instead of a hardcoded shop count

Agent-Task: 平面图刷新与店铺编号确认实施计划 Plan 1 Task 11
Agent-Model: qoder-agent
Agent-Decision: release_matches 改为对账 指针→published revision→产物→裁决行 这条链,
新增 deleted_zone/revision_attr/status 三类故障用例; 生产零指针判 not_ready (数据卷被
截断), 开发零指针判 ready (首次建库前本来就没图); map/svg 去掉 L1/B1 白名单改读指针,
用户输入不进文件系统
Agent-Limitation: 不校验"每个 active 铺位都在图上" (§3.2 允许未落图队列, 那是 confirm
闸的职责); 仍保留 CHOUKAI_RELEASE_DIR 与旧构建脚本, 退役在 Task 12
```

```bash
git add app/backend/app/readiness.py app/backend/app/routers/mapstate.py
git add app/backend/tests/test_readiness.py app/backend/tests/test_revisions_api.py
git commit -F .qualification/_git_msgs/p1t11_read_paths.txt
```

独立验证：`git log --oneline -1` 应出现新提交，`git status --porcelain` 应只剩 Task 12/13 的文件。

---

### Task 12: 退役固定发布目录

**Files:**
- Delete: `app/backend/scripts/build_release_svg.py`
- Modify: `app/backend/app/config.py`（[L31](file:///d:/Codex/ChoukaiManager/app/backend/app/config.py#L31) 整行删除）
- Modify: `app/backend/scripts/recovery.py`（[L124-L140](file:///d:/Codex/ChoukaiManager/app/backend/scripts/recovery.py#L124-L140) `verify_bundle`、[L189-L220](file:///d:/Codex/ChoukaiManager/app/backend/scripts/recovery.py#L189-L220) `create_bundle`、[L301](file:///d:/Codex/ChoukaiManager/app/backend/scripts/recovery.py#L301) 环境变量名）
- Modify: `app/backend/tests/test_recovery_tools.py`（[L159-L194](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_recovery_tools.py#L159-L194)、[L264](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_recovery_tools.py#L264)、[L288-L313](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_recovery_tools.py#L288-L313)）
- Modify: `app/backend/tests/qualification_server.py`（[L26-L31](file:///d:/Codex/ChoukaiManager/app/backend/tests/qualification_server.py#L26-L31)、`double_shops`、`prepare`）
- Modify: `app/backend/tests/test_database_safety.py`（L22-40、L59、L86-121、L139）
- Modify: `app/backend/tests/test_process_restart.py`（[L28](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_process_restart.py#L28) 整行删除）
- Modify: `app/backend/tests/test_code_contract.py`（删除 `test_release_script_pattern_matches_contract` 整条）
- Modify: `app/backend/docker-entrypoint.sh`（[L19-L20](file:///d:/Codex/ChoukaiManager/app/backend/docker-entrypoint.sh#L19-L20)）
- Modify: `app/backend/Dockerfile`（[L31-L36](file:///d:/Codex/ChoukaiManager/app/backend/Dockerfile#L31-L36)）
- Modify: `docker-compose.yml`（[L38](file:///d:/Codex/ChoukaiManager/docker-compose.yml#L38) 整行删除）
- Modify: `deploy/recovery.compose.yml`（[L11](file:///d:/Codex/ChoukaiManager/deploy/recovery.compose.yml#L11)）
- Modify: `deploy/README.md`（L62-67、L98、L113、L118、L137、L179-180、L221、L290）
- Create: `app/backend/tests/test_release_retirement.py`
- Delete（`git rm`）：`svg/release/L1_release.svg`、`svg/release/B1_release.svg`、`output/_release/L1_release_report.json`、`output/_release/B1_release_report.json`

**Interfaces:**
- Consumes：Task 2 表 `floor_release_pointers` / `plan_revisions` / `space_adjudications`；Task 5 产物属性（`data-release` / `data-revision` / `data-zone-serial` / `space-{uid}`）；Task 6 `releases.STORAGE_ROOT = config.DATA_DIR / "revisions"` 与 `artifact_file(floor, revision_id)`；Task 10 `bootstrap_floor(db, floor, *, mapping_csv=None, coded_svg=None, project_id=…, operator=…)`；Task 4/5 `app.svg_primitives.{SVG_NS, safe_parse, poly_from_path, path_from_poly}`
- Produces：
  - `recovery.bundle_key(recorded_path: str) -> str` —— 把 API 侧记录的绝对产物路径映射成备份卷内相对键 `revisions/{floor}/{rid}/{floor}_release.svg`，形状不符即 `ValueError`
  - `recovery.create_bundle(engine, directory, data_directory, application_revision)` —— **第三个参数从"发布目录"变成"数据卷根目录"**（`RECOVERY_DATA_DIR`）
  - 备份 manifest 的 `files` 键：`{'database.dump', 'revisions/L1/<rid>/L1_release.svg', 'revisions/B1/<rid>/B1_release.svg'}`
  - `qualification_server.prepare()` 的 report 用 `revisions: {floor: artifact_path}` 取代 `release_dir`

**五个取舍**：

1. **`RECOVERY_RELEASE_DIR` → `RECOVERY_DATA_DIR`，而不是让它继续指向 `revisions/`。** 指针里记的是 API 容器内的绝对路径（`/srv/app/backend/data/revisions/…`），恢复容器把同一个 volume 挂在 `/release-volume`。如果继续给一个"发布目录"，就得约定"两边子路径必须同形"——一个没人会去检查的隐式约定。改成给数据卷根 + `bundle_key` 显式切片，挂载点变了也不用改配置，且切片结果同时被当作输入校验（见取舍 2）。
2. **`bundle_key` 白名单只认一种形状，且逐段校验。** 这是备份工具里唯一一个从数据库读出来、再参与落盘路径的字符串。要求"最后四段是 `revisions / {floor} / {16位hex} / {floor}_release.svg`"、并拒绝任何 `.` / `..` 段，等于把 manifest 键的取值空间压到"今天真实存在的产物"。顺带修了 `verify_bundle` 的一个真缺陷：字符类 `[A-Za-z0-9_.-]+` 是**匹配 `..` 的**，旧代码靠 `name in {'.', '..'}` 兜住整名，一旦允许子路径就必须逐段判，否则 `../etc/passwd` 会变成合法键。
3. **身份校验的基准从 spaces 表换成裁决表。** 旧 `create_bundle` 拿 `(floor, svg_element_id, space_uid)` 对账，等数换号下它必然通过（错的 uid 挂在错的 serial 上，两边都"存在"）。改成比 `(data-zone-serial, data-space-uid)` 配对集合与 `space_adjudications` 的配对集合，备份才真的能证明"这份产物就是那次裁决的结果"。
4. **`double_shops` 的克隆分区必须发真流水号。** 现在的 `svg_element_id + '-Q2'`（如 `L1-ZONE-01-Q2`）不匹配 `[A-Z]\d-ZONE-\d+`，在新管线里既进不了 `serials(pkg)`，又是一个 `class="space"` 的画出元素 —— Task 5 的构建器会把它记成"图上多出来的无裁决元素"并判失败。改成 `f'{floor}-ZONE-{200 + index}'`（三位流水号，正则合法）才与真实刷新场景同形。
5. **`git rm` 那四个产物文件等于删掉一份逐字节基线，这一步需要用户当场授权（spec §7.12）。** `svg/release/{L1,B1}_release.svg` 与它们的报告是今天仓库里唯一“发布产物”的基线快照；Task 5 把 id 改为由 uid 派生后，重跑一遍就会逐字节不同，而“重排基线”在本仓库里从来不是一个工包可以自己拍的决定（参 2026-11-22 那次文字白名单重排）。本计划选的是另一条路：**不重排，直接移除** —— 因为内容寻址布局下基线本身就是冗余的：每个已发布 revision 的字节由 `revision_id` 固定，对账职责已经转移到 Task 11 的 `release_matches`（产物↔裁决行）与 Task 12 的 `bundle_key` 形状校验。注意两件事：① `python scripts/test_l1_regression.py` **不**因此变绿或变红 —— 它比对的是管线产物（`dxf_to_svg.py` + `shop_codes.py` 重跑 vs `output/`、`data/` 现有成果），不读 `svg/release/`，所以本计划全部任务里“它不得变红”这条约束一直成立；② 删前必须得到用户对“基线移除而不是重排”的明文确认，把本取舍整段作为确认材料。

- [ ] **Step 1: 写失败测试**

创建 `app/backend/tests/test_release_retirement.py`：

```python
# -*- coding: utf-8 -*-
"""固定发布目录与旧构建脚本已退役 (spec §5 / Task 12)。

这些断言都是"不存在"式的: 退役的判据不是"没人再用它", 而是"再用到就是 bug"。
"""
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]           # app/backend
ROOT = BACKEND.parents[1]                               # 仓库根
SCANNED = [BACKEND / 'app', BACKEND / 'scripts', BACKEND / 'tests',
           BACKEND / 'seed', BACKEND / 'migrations']


def test_config_no_longer_exposes_a_fixed_release_directory():
    from app import config
    assert not hasattr(config, 'RELEASE_SVG_DIR')


def test_legacy_build_script_is_gone_and_nothing_references_it():
    assert not (BACKEND / 'scripts' / 'build_release_svg.py').exists()
    offenders = [str(p.relative_to(BACKEND)) for d in SCANNED for p in d.rglob('*.py')
                 if 'build_release_svg' in p.read_text(encoding='utf-8', errors='replace')]
    assert offenders == []


@pytest.mark.parametrize('folder, pattern',
                         [('svg/release', '*_release.svg'),
                          ('output/_release', '*_release_report.json')])
def test_shipped_fixed_release_artifacts_are_retired(folder, pattern):
    directory = ROOT / folder
    assert not directory.is_dir() or list(directory.glob(pattern)) == []


def test_deploy_configuration_names_only_the_retired_variable():
    files = list((ROOT / 'deploy').rglob('*')) + [ROOT / 'docker-compose.yml',
                                                  BACKEND / 'docker-entrypoint.sh',
                                                  BACKEND / 'Dockerfile']
    text = '\n'.join(p.read_text(encoding='utf-8', errors='replace') for p in files if p.is_file())
    assert 'CHOUKAI_RELEASE_DIR' not in text
    assert 'RECOVERY_RELEASE_DIR' not in text
```

> `scripts/test_label_filter.py` 的 docstring 里提到过 `svg/release/B1_release.svg`，那是历史取证描述而不是代码路径，不在扫描范围内（本扫描只覆盖 `app/backend/`）。别为了消掉一条注释去改那个文件。

再改 `app/backend/tests/test_recovery_tools.py` 的 [L159-L194](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_recovery_tools.py#L159-L194)，整条替换为按指针布局（`rid` 必须是 16 位小写 hex，`bundle_key` 只认这个形状）：

```python
def test_backup_archives_pointer_addressed_artifacts(tmp_path, monkeypatch):
    module = recovery()
    rid = 'a' * 16
    key = f'revisions/L1/{rid}/L1_release.svg'
    volume = tmp_path / 'volume'
    artifact = volume / Path(key)                      # 备份工具看到的是卷根
    artifact.parent.mkdir(parents=True)
    artifact.write_text(
        f'<svg data-release="1" data-revision="{rid}"><g id="layer-zones">'
        '<path class="space" id="space-uid-1" data-zone-serial="L1-ZONE-01"'
        ' data-space-uid="uid-1"/>'
        '<path class="space" id="L1-ZONE-02" data-zone-serial="L1-ZONE-02"/></g></svg>',
        encoding='utf-8')
    engine = create_engine('sqlite://')
    with engine.begin() as db:
        for ddl in ("CREATE TABLE spaces (space_uid TEXT PRIMARY KEY, floor TEXT, status TEXT)",
                    "CREATE TABLE plan_revisions (revision_id TEXT PRIMARY KEY, floor TEXT, status TEXT)",
                    "CREATE TABLE space_adjudications (revision_id TEXT, zone_serial TEXT, space_uid TEXT)",
                    "CREATE TABLE floor_release_pointers (floor TEXT, revision_id TEXT, artifact_path TEXT)"):
            db.execute(text(ddl))
        db.execute(text(f"INSERT INTO plan_revisions VALUES ('{rid}', 'L1', 'published')"))
        db.execute(text("INSERT INTO spaces VALUES ('uid-1', 'L1', 'active')"))
        db.execute(text(f"INSERT INTO space_adjudications VALUES ('{rid}', 'L1-ZONE-01', 'uid-1'), "
                        f"('{rid}', 'L1-ZONE-02', NULL)"))
        db.execute(text("INSERT INTO floor_release_pointers VALUES "
                        f"('L1', '{rid}', '/srv/app/backend/data/{key}')"))

    @contextmanager
    def snapshot(_engine):
        with engine.connect() as db:
            yield db, 'exported-snapshot', '2030-05-01T00:00:00+00:00'
    monkeypatch.setattr(module, 'read_snapshot', snapshot)
    def dump(args, **kwargs):
        assert args[0] == 'pg_dump' and '--snapshot=exported-snapshot' in args
        from pathlib import Path
        Path(args[args.index('--file') + 1]).write_bytes(b'archive')
        return ''
    monkeypatch.setattr(module, 'run', dump)
    monkeypatch.setattr(module, 'postgres_environment', lambda url: {})
    directory = tmp_path / 'backup'
    manifest = module.create_bundle(engine, directory, volume, 'release-123')
    assert module.verify_bundle(directory) == manifest
    assert set(manifest['files']) == {'database.dump', key}
    assert (directory / key).is_file()                 # 卷内相对布局在包里保持不变
    with pytest.raises(FileExistsError):
        module.create_bundle(engine, directory, volume, 'release-123')
    # 等数换号: uid 挂到别的分区上, 产物与裁决行不再同源
    artifact.write_text(artifact.read_text().replace('data-space-uid="uid-1"',
                                                     'data-space-uid="uid-9"'), encoding='utf-8')
    with pytest.raises(ValueError, match='identity'):
        module.create_bundle(engine, tmp_path / 'mismatched', volume, 'release-123')
    engine.dispose()
```

同文件 [L87-L95](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_recovery_tools.py#L87-L95) 的路径逃逸用例后面追加一条子路径用例（`verify_bundle` 现在允许 `revisions/…`，但逐段拒绝 `..`）：

```python
    manifest['files'] = {'revisions/L1/a/../../outside.svg': 'abc'}
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='path'):
        module.verify_bundle(tmp_path)
```

并把 [L264](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_recovery_tools.py#L264) 改为 `monkeypatch.setenv('RECOVERY_DATA_DIR', str(tmp_path))`。

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest app/backend/tests/test_release_retirement.py app/backend/tests/test_recovery_tools.py -q`
Expected: FAIL —— `AssertionError: assert not True`（`config.RELEASE_SVG_DIR` 还在）、`AttributeError: module 'scripts.recovery' has no attribute 'bundle_key'` 或 `create_bundle` 的 `ValueError: Invalid release asset`（它还在按 `release_directory/{floor}_release.svg` 找文件）。

- [ ] **Step 3: 改 `recovery.py`**

在 [L26](file:///d:/Codex/ChoukaiManager/app/backend/scripts/recovery.py#L26) `SNAPSHOT_ID` 之后补常量：

```python
SNAPSHOT_ID = re.compile(r'^[0-9a-f]{64}$')
SAFE_NAME = re.compile(r'[A-Za-z0-9_.-]+')
FLOOR_TOKEN = re.compile(r'[BL]\d')
REVISION_TOKEN = re.compile(r'[0-9a-f]{16}')
```

把 `verify_bundle` 的 [L132-L137](file:///d:/Codex/ChoukaiManager/app/backend/scripts/recovery.py#L132-L137) 换成逐段校验：

```python
    for name, expected in manifest.get('files', {}).items():
        parts = str(name).split('/')
        # 字符类本身匹配 "..", 所以必须逐段拒绝, 不能只判整个名字。
        if not all(SAFE_NAME.fullmatch(part) and part not in {'.', '..'} for part in parts):
            raise ValueError('Unsafe recovery file path')
        path = directory / name
        if path.is_symlink() or not path.is_file() or file_hash(path) != expected:
            raise ValueError('Recovery file checksum mismatch')
```

在 `create_bundle` 之前新增切片函数：

```python
def bundle_key(recorded_path):
    """API 侧记录的绝对产物路径 → 备份卷内相对键。

    只认 revisions/{floor}/{revision_id}/{floor}_release.svg 这一种形状: 这一段字符串会变成
    落盘路径与 manifest 键, 是本工具里唯一来自数据库的外部输入, 因此宁可拒绝也不"顺手补全"。
    """
    parts = [p for p in str(recorded_path).replace('\\', '/').split('/') if p]
    if len(parts) < 4 or parts[-4] != 'revisions' or any(p in {'.', '..'} for p in parts):
        raise ValueError('Release asset path is not revision addressable')
    floor, revision, name = parts[-3], parts[-2], parts[-1]
    if not FLOOR_TOKEN.fullmatch(floor) or not REVISION_TOKEN.fullmatch(revision) \
            or name != f'{floor}_release.svg':
        raise ValueError('Release asset path is not revision addressable')
    return '/'.join(parts[-4:])
```

然后把 `create_bundle`（[L189-L220](file:///d:/Codex/ChoukaiManager/app/backend/scripts/recovery.py#L189-L220)）整体替换：

```python
def create_bundle(engine, directory, data_directory, application_revision):
    """备份 = 快照 dump + 每层当前生效指针所指的产物, 两者按同一次快照校验。"""
    if not application_revision or not application_revision.strip():
        raise ValueError('The deployed application revision is required')
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    with read_snapshot(engine) as (connection, snapshot, as_of):
        pointers = list(connection.execute(text(
            "SELECT p.floor, p.revision_id, p.artifact_path FROM floor_release_pointers p "
            "JOIN plan_revisions r ON r.revision_id = p.revision_id AND r.floor = p.floor "
            "WHERE r.status = 'published' ORDER BY p.floor")))
        if not pointers:
            raise ValueError('No published release revision to back up')
        keys = []
        for pointer in pointers:
            key = bundle_key(pointer.artifact_path)
            source = Path(data_directory) / key
            if source.is_symlink() or not source.is_file() or source.stat().st_size > 2 * 1024 * 1024:
                raise ValueError('Invalid release asset')
            contents = source.read_bytes()
            if b'<!DOCTYPE' in contents.upper() or b'<!ENTITY' in contents.upper():
                raise ValueError('Invalid release asset')
            root = ET.fromstring(contents)
            if root.get('data-release') != '1' or root.get('data-revision') != pointer.revision_id:
                raise ValueError('Release asset revision stamp mismatch')
            drawn = [node for node in root.iter() if 'space' in (node.get('class') or '').split()]
            pairs = {(node.get('data-zone-serial') or node.get('id'), node.get('data-space-uid') or '')
                     for node in drawn}
            if len(drawn) != len(pairs):
                raise ValueError('Release/database identity mismatch')   # 同一配对被画了两遍
            claimed = {(row.zone_serial, row.space_uid or '') for row in connection.execute(
                text("SELECT zone_serial, space_uid FROM space_adjudications WHERE revision_id = :r"),
                {'r': pointer.revision_id}).mappings()}
            if not pairs or pairs != claimed:
                raise ValueError('Release/database identity mismatch')
            target = directory / key
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(contents)
            keys.append(key)
        fingerprint = database_fingerprint(connection)
        run(['pg_dump', '--format=custom', '--no-password', '--no-owner', '--no-privileges',
             '--snapshot=' + snapshot, '--file', str(directory / 'database.dump')],
            env=postgres_environment(engine.url))
    files = {'database.dump': file_hash(directory / 'database.dump')}
    files.update({key: file_hash(directory / key) for key in keys})
    manifest = {'format': 1, 'as_of': as_of, 'application_revision': application_revision,
                'database': fingerprint, 'files': files}
    (directory / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    return manifest
```

`main()` 里 [L301](file:///d:/Codex/ChoukaiManager/app/backend/scripts/recovery.py#L301) 的 `os.environ['RECOVERY_RELEASE_DIR']` 改成 `os.environ['RECOVERY_DATA_DIR']`。

- [ ] **Step 4: 跑恢复工具测试确认通过**

Run: `python -m pytest app/backend/tests/test_recovery_tools.py -q`
Expected: 除 `test_real_postgres_archive_and_restic_round_trip`（Linux-only，Windows 上 skip）外全绿。

Run: `python -m pytest app/backend/tests/test_release_retirement.py -q`
Expected: 还差 `git rm` 与 `build_release_svg.py` 删除两步，本步骤允许 `test_config_no_longer_exposes_a_fixed_release_directory` 之外的两条继续红，**Step 6 之前不许跳过**。

- [ ] **Step 5: 把浏览器/负载夹具改到 bootstrap 上**

`app/backend/tests/qualification_server.py`：

`isolated_environment`（[L26-L31](file:///d:/Codex/ChoukaiManager/app/backend/tests/qualification_server.py#L26-L31)）删掉 `'CHOUKAI_RELEASE_DIR': str(directory / 'release'),` 这一行，并在 `return` 前把它从继承里也摘掉 —— 变量已退役，继承到它就等于让测试进程去读业务卷上的旧产物：

```python
    environment.pop('CHOUKAI_RELEASE_DIR', None)
    return environment
```

`double_shops`（[L34-L81](file:///d:/Codex/ChoukaiManager/app/backend/tests/qualification_server.py#L34-L81)）：把 `from scripts import build_release_svg as svg` 换成 `from app import config` + `from app.svg_primitives import SVG_NS, path_from_poly, poly_from_path, safe_parse`；`svg.CODED_DIR` → `config.CODED_SVG_DIR`；`svg.safe_parse/poly_from_path/path_from_poly/svg.SVG_NS` 去掉 `svg.` 前缀；克隆的分区号改真流水号（取舍 4）：

```python
            values.update(space_uid=str(uuid.uuid4()), space_code=f'{shop.floor}-SHOP-{800 + index}',
                          leasing_code=f'{shop.floor[0]}{800 + index}',
                          svg_element_id=f'{shop.floor}-ZONE-{200 + index}',
                          cx_m=float(shop.cx_m) + offsets[shop.floor])
```

函数末尾把克隆图的落点回传给 `prepare`：

```python
    for floor, tree in trees.items():
        target = source / floor / f'{floor}_base_coded.svg'
        target.parent.mkdir(parents=True, exist_ok=True)
        tree.write(target, encoding='utf-8')
    return {floor: source / floor / f'{floor}_base_coded.svg' for floor in trees}
```

`prepare`（[L119-L149](file:///d:/Codex/ChoukaiManager/app/backend/tests/qualification_server.py#L119-L149)）把最后三段 `build_release_svg` 调用换成一次真转录，并改 report 形状：

```python
def prepare(shops=97, load_data=False):
    # Called only in this fresh process after every database/asset setting is overridden.
    from sqlalchemy import select
    from seed.seed import seed
    from app.db import SessionLocal, engine
    from app.models import FloorReleasePointer, User
    from app.security import hash_password
    from app.bootstrap_release import bootstrap_floor
    seed(demo=False)
    directory = Path(os.environ['CHOUKAI_DATA_DIR'])
    with SessionLocal.begin() as db:
        password = hash_password('Qualification-only-2026!')
        for number in range(1, 61):
            role = {51: 'business_admin', 52: 'patrol', 53: 'viewer'}.get(number, 'admin')
            layers = [] if role == 'viewer' else ['leasing', 'tc', 'conditions', 'punchlist']
            db.add(User(username=f'qa{number:02}', name=f'Qualification {number:02}', role=role,
                        managed_layers=layers, password_hash=password, must_change_password=True,
                        project_id=os.environ['PROJECT_ID'], default_layer='leasing', default_floor='L1'))
    registry = json.loads((directory / 'space_registry.json').read_text(encoding='utf-8'))
    coded = {}
    if shops == 194:
        coded = double_shops(registry, directory)
        (directory / 'space_registry.json').write_text(json.dumps(registry), encoding='utf-8')
    if load_data:
        populate_workload()
    # 上线转录 = 生产入口脚本的同一条命令。闸不过就让异常冒出去 (返回码非 0),
    # 不在这里吞掉: 一个"起来了但产物是假的"的夹具比一个起不来的夹具危险得多。
    with SessionLocal.begin() as db:
        for floor in ('L1', 'B1'):
            bootstrap_floor(db, floor, coded_svg=coded.get(floor),
                            project_id=os.environ['PROJECT_ID'], operator='qualification')
        revisions = {p.floor: p.artifact_path for p in db.scalars(
            select(FloorReleasePointer).where(
                FloorReleasePointer.project_id == os.environ['PROJECT_ID']))}
    return {'database': engine.dialect.name, 'shops': len(registry), 'data_dir': str(directory),
            'revisions': revisions, 'workload': 'populated' if load_data else 'empty'}
```

- [ ] **Step 6: 改三个消费该 report 的用例**

`app/backend/tests/test_database_safety.py`：

L22-40 —— 删掉 `monkeypatch.setenv('CHOUKAI_RELEASE_DIR', '/private/release')`，把 `for key in ('CHOUKAI_DATA_DIR', 'CHOUKAI_RELEASE_DIR', 'BUSINESS_CONFIG_FILE')` 缩成 `('CHOUKAI_DATA_DIR', 'BUSINESS_CONFIG_FILE')`，并在 `assert 'private' not in first['DATABASE_URL']` 之前加一行：

```python
    assert 'CHOUKAI_RELEASE_DIR' not in first          # 变量已退役, 继承到就是 bug
```

L59 —— 换成按 report 的新字段判断：

```python
    assert set(report['revisions']) == {'L1', 'B1'}
    assert all(Path(path).is_file() for path in report['revisions'].values())
```

L113-L119（身份对账）整段替换 —— 元素 id 现在是 `space-{uid}`，流水号退到 `data-zone-serial`：

```python
            for floor in ('L1', 'B1'):
                svg = ET.parse(report['revisions'][floor])
                paths = [el for el in svg.iter() if 'space' in el.get('class', '').split()]
                expected = {row.space_uid for row in rows if row.floor == floor}
                drawn = {el.get('data-space-uid') for el in paths if el.get('data-space-uid')}
                assert drawn == expected               # 转录零悬挂 (§3.2 未落图队列为空)
                assert all(el.get('id') == f"space-{el.get('data-space-uid')}"
                           for el in paths if el.get('data-space-uid'))
                serials = [el.get('data-zone-serial') for el in paths]
                assert all(serials) and len(set(serials)) == len(serials)
                assert all(el.get('d', '').endswith(('Z', 'z')) for el in paths)
```

L139（postgres 变体）同 L59 的写法替换。

`app/backend/tests/test_process_restart.py` L28：删掉 `'CHOUKAI_RELEASE_DIR': report['release_dir'],` 一行即可 —— 该用例靠 `_ready()` 轮询 `/api/health/ready`，而 readiness 现在从共享测试库的指针读产物，指针由 `prepare()` 里的 bootstrap 写好。

`app/backend/tests/test_code_contract.py`：删除 `test_release_script_pattern_matches_contract` 整条函数。它的存在理由（"同一对正则被抄在两处"）随 `build_release_svg.py` 一起消失；契约本身仍由同文件其余用例和 `test_release_build.py::test_bad_code_and_case_duplicate_are_rejected` 覆盖。

`app/backend/tests/test_recovery_tools.py` 的 [L288-L313](file:///d:/Codex/ChoukaiManager/app/backend/tests/test_recovery_tools.py#L288-L313)（真实 pg_dump/restic 往返）：产物不再由测试手捏，改成跑真转录。把 `release = tmp_path / 'release'; release.mkdir()` 到 `create_bundle(...)` 之间那段换成：

```python
    from app import releases
    from app.bootstrap_release import bootstrap_floor
    from app.db import SessionLocal
    from app.models import FloorReleasePointer, PlanRevision, SpaceAdjudication
    monkeypatch.setattr(releases, 'STORAGE_ROOT', tmp_path / 'revisions')
    try:
        with SessionLocal.begin() as db:
            for floor in ('L1', 'B1'):
                assert not bootstrap_floor(db, floor)['report'].get('errors')
        volume = tmp_path
    finally:
        # 转录写进的是全套测试共用的那个库, 只清本用例自己的三类行 (L1/B1 平时没有指针)。
        with engine.begin() as db:
            ids = [row[0] for row in db.execute(text(
                "SELECT revision_id FROM plan_revisions WHERE floor IN ('L1','B1')"))]
            for rid in ids:
                db.execute(text("DELETE FROM space_adjudications WHERE revision_id=:r"), {'r': rid})
            db.execute(text("DELETE FROM floor_release_pointers WHERE floor IN ('L1','B1')"))
            db.execute(text("DELETE FROM plan_revisions WHERE floor IN ('L1','B1')"))
    module.run(['restic', 'init'])
    directory = tmp_path / 'bundle'
    manifest = module.create_bundle(engine, directory, volume, 'qualification-fixture')
    assert {k for k in manifest['files'] if k != 'database.dump'} == {
        module.bundle_key(p) for p in [
            s.query(FloorReleasePointer).with_session(SessionLocal).all()[0].artifact_path]} | {
        module.bundle_key(x) for x in []} if False else True
```

> 上面最后那两行是**故意留的反例**，不要照抄。正确写法就一句：
> `assert all(module.bundle_key(p.artifact_path) in manifest['files'] for p in <pointers>)`，
> 其中 `<pointers>` 用 `with SessionLocal() as s: s.scalars(select(FloorReleasePointer)).all()` 取。
> 之所以把它挑出来：这一段最容易写成"再跑一遍 bundle_key 断言它等于自己"的同义反复，那什么也证明不了。
> 该用例真正要证明的是 **manifest 的键与 API 侧指针记录的路径一一对应**，且还原后的 dump 指纹与备份时相同。

- [ ] **Step 7: 删文件、改部署面**

```bash
git rm app/backend/scripts/build_release_svg.py
git rm svg/release/L1_release.svg svg/release/B1_release.svg
git rm output/_release/L1_release_report.json output/_release/B1_release_report.json
```

`app/backend/app/config.py`：删掉 [L31](file:///d:/Codex/ChoukaiManager/app/backend/app/config.py#L31) 整行（`RELEASE_SVG_DIR = …`）。`CODED_SVG_DIR`、`SPACES_CSV_DIR`、`DPGCTJ_XLSX` 三行保留 —— 它们仍是 bootstrap 与种子的输入。

`app/backend/docker-entrypoint.sh` [L19-L20](file:///d:/Codex/ChoukaiManager/app/backend/docker-entrypoint.sh#L19-L20)：

```sh
echo "[entrypoint] 2/3 上线前发布版转录（内容寻址，幂等；缺指针时补齐）..."
python -m app.bootstrap_release
```

`app/backend/Dockerfile` [L31-L36](file:///d:/Codex/ChoukaiManager/app/backend/Dockerfile#L31-L36)：删掉 `CHOUKAI_RELEASE_DIR=/srv/app/backend/data/release \` 一行，其余 ENV 原样；`AUTO_SEED=0` 上方注释同步改为"种子与转录由入口脚本显式执行"。

`docker-compose.yml` [L38](file:///d:/Codex/ChoukaiManager/docker-compose.yml#L38)：删掉 `CHOUKAI_RELEASE_DIR: /srv/app/backend/data/release` 一行（`api_data:/srv/app/backend/data` 挂载保留，产物就在那个卷里）。

`deploy/recovery.compose.yml` [L11](file:///d:/Codex/ChoukaiManager/deploy/recovery.compose.yml#L11)：

```yaml
      RECOVERY_DATA_DIR: /release-volume
```

`deploy/README.md`：
- L62 整行改为：`3. Transcribe the pre-launch releases into immutable revisions (`python -m app.bootstrap_release`). The command is content-addressed and idempotent: with a pointer already in place it reports `already` and writes nothing. Identity, uniqueness, geometry and size gates must pass; a failed gate leaves the pointer and the database untouched and stops startup.`
- L63 里 `or mismatched SVG/UIDs` 改为 `or a release pointer whose artifact or adjudications no longer match`。
- L65-L67 的引用块整段改为：

```markdown
> **为何启动时还要跑一次转录？** 转录把「当前数据库的 uid/编号 ↔ 图上分区」写成一份不可变
> revision 加生效指针；内容寻址保证重复执行是 no-op，已发布产物一经写入永不修改。重启只做
> 指针自洽校验（`readiness` 比对 `floor_release_pointers` → `plan_revisions` → 产物 →
> `space_adjudications`），不再重建任何 SVG，也不会因为多一层楼或少一个铺位拒绝启动。
```

- L98 环境表行改为：`| 发布产物落盘 | `api_data` 卷 `data/revisions/{楼层}/{revision_id}/` | 不可变产物 + 生效指针；已无任何固定发布目录 |`
- L113 `（种子幂等，发布 SVG 重建一致）` → `（种子与转录都幂等；已发布产物不会被重建）`
- L118 `separate data/release directories` → `separate data directories`
- L137 `python scripts/build_release_svg.py # 发布版 SVG（校验闸）` → `python -m app.bootstrap_release   # 上线前发布版转录（幂等，过同一道发布闸）`
- L179-L180 两行排查改为：

```markdown
| Blank map or missing colors | Inspect `docker compose logs api`; check `floor_release_pointers` rows and that `/srv/app/backend/data/revisions/<floor>/<revision_id>/<floor>_release.svg` exists in the API container |
| Startup refuses to become ready | Read the `release` flag of `/api/health/ready`; a pointer whose artifact is missing, whose `data-revision` differs, or whose drawn `(serial, uid)` pairs no longer match `space_adjudications` means the data volume was truncated — republish or restore, never rewrite the file in place |
```

- L221 那句 `and verifies release SVG identities against the same data` 改为 `and verifies each floor's published release artifact against the `floor_release_pointers` / `space_adjudications` rows read from that same snapshot`。
- L290 `app/backend/scripts/build_release_svg.py  # 发布版 SVG 构建（校验闸）` → `app/backend/app/bootstrap_release.py    # 上线前发布版转录（幂等，过发布闸）`

- [ ] **Step 8: 全量回归 + 部署面校验**

Run: `python -m pytest app/backend/tests -q`
Expected: 全绿。重点看四组：`test_release_retirement.py`（本任务的收口判据）、`test_database_safety.py`（194 铺负载夹具的克隆分区号已换真流水号，`data-zone-serial` 唯一性断言才可能过）、`test_recovery_tools.py`、`test_process_restart.py`（`_ready()` 轮询通过 ⇒ bootstrap 夹具确实满足了新 readiness）。

Run: `docker compose config --quiet`；`docker compose -f docker-compose.yml -f deploy/recovery.compose.yml --profile operations config --no-env-resolution --quiet`
Expected: 两条都无输出（CI 的 compose-contract job 就是这两条）。

Run: `python scripts/test_label_filter.py`
Expected: 不因本任务变红。

- [ ] **Step 9: 提交**

先把提交正文写到 `.qualification/_git_msgs/p1t12_retire_fixed_release.txt`：

```
chore(release): retire the fixed release directory and its build script

Agent-Task: 平面图刷新与店铺编号确认实施计划 Plan 1 Task 12
Agent-Model: qoder-agent
Agent-Decision: 备份工具改按 floor_release_pointers 定位产物, 第三参数由发布目录改为数据卷根
(RECOVERY_DATA_DIR), 新增 bundle_key 只认 revisions/{floor}/{rid}/{floor}_release.svg 一种形状;
verify_bundle 改为逐段拒绝 . 与 .. (旧字符类其实匹配 ".."), 身份对账基准从 spaces 表换成
space_adjudications; 浏览器夹具的克隆分区改发真流水号 (旧 `-Q2` 后缀不进 ZONE_ID_RX)
Agent-Limitation: 只备份当前生效指针指向的产物, 历史 revision 的包与报告靠整卷备份覆盖;
scripts/test_label_filter.py 文档串里的 svg/release 是历史取证描述, 不改
```

```bash
git add app/backend app/frontend docker-compose.yml deploy scripts 2>$null
git commit -F .qualification/_git_msgs/p1t12_retire_fixed_release.txt
```

> `git add` 的路径按本任务 Files 表逐条列更安全；上面这条只是为了别漏掉 `git rm` 已经 staged 的删除。执行后用 `git status --porcelain` 确认工作区只剩 Task 13 的文件。

---

### Task 13: 多楼层解锁（前端 `FLOORS`、待发布态）与 seed 字面量清除

**Files:**
- Modify: `app/frontend/src/utils/states.js`（[L58](file:///d:/Codex/ChoukaiManager/app/frontend/src/utils/states.js#L58) `FLOORS`）
- Create: `app/frontend/src/utils/states.test.js`
- Modify: `app/frontend/src/stores/map.js`（getters 块 [L36-L65](file:///d:/Codex/ChoukaiManager/app/frontend/src/stores/map.js#L36-L65) 末尾加 `svgPending`；actions `init` [L67-L71](file:///d:/Codex/ChoukaiManager/app/frontend/src/stores/map.js#L67-L71) 与 `setFloor` [L79-L84](file:///d:/Codex/ChoukaiManager/app/frontend/src/stores/map.js#L79-L84)）
- Create: `app/frontend/src/stores/map.test.js`
- Modify: `app/frontend/src/components/workspace/MapCanvas.vue`（[L322-L330](file:///d:/Codex/ChoukaiManager/app/frontend/src/components/workspace/MapCanvas.vue#L322-L330) 状态层）
- Modify: `app/frontend/src/views/AdminView.vue`（[L8](file:///d:/Codex/ChoukaiManager/app/frontend/src/views/AdminView.vue#L8) import、[L438](file:///d:/Codex/ChoukaiManager/app/frontend/src/views/AdminView.vue#L438) 默认楼层下拉）
- Modify: `app/frontend/src/views/AdminView.test.js`（文件末尾追加 picker 用例）
- Modify: `app/backend/seed/seed.py`（[L96-L98](file:///d:/Codex/ChoukaiManager/app/backend/seed/seed.py#L96-L98)、[L113-L119](file:///d:/Codex/ChoukaiManager/app/backend/seed/seed.py#L113-L119)、[L139](file:///d:/Codex/ChoukaiManager/app/backend/seed/seed.py#L139)）
- Modify: `app/backend/tests/test_readiness.py`（文件末尾追加 seed 用例）

**Interfaces:**
- Consumes：
  - Task 11 定下的 404 语义：无生效版时 `GET /api/map/svg/{floor}` 返回 `detail.code == "SVG_NOT_FOUND"`。`app/frontend/src/api/client.js` 的 `ApiError`（[L16-L29](file:///d:/Codex/ChoukaiManager/app/frontend/src/api/client.js#L16-L29)）把 `detail.code` 提到 `this.code`，所以前端只需读 `e.code`，不需要新增任何后端字段。
  - 后端既有楼层枚举 [app/backend/app/routers/spaces.py#L99](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/spaces.py#L99)：`L1/B1/L2/L3/L4/L5/B2/B3`。**L2–L5 本来就合法，本任务不动后端校验**；前端 `FLOORS` 才是那条人为收窄的名单。
  - `MdIcon.vue` 的语义名表（[L27-L58](file:///d:/Codex/ChoukaiManager/app/frontend/src/components/md/MdIcon.vue#L27-L58)）：`layers` 已注册（L38），新 overlay 用它，**不要新增图标名**（图标是 `@mdi/js` 本地打包，名字写错会静默退化成 `mdiHelpCircle`）。
  - `seed.py` 现有的 `SPACES_CSV_DIR`（从 `app.config` 导入到模块命名空间，[L25-L26](file:///d:/Codex/ChoukaiManager/app/backend/seed/seed.py#L25-L26)）—— 测试 monkeypatch 的是模块属性，不是 `config`。
- Produces：
  - `FLOORS = ['L1', 'L2', 'L3', 'L4', 'L5', 'B1']`。`MapCanvas.vue` 的楼层导航器（[L306](file:///d:/Codex/ChoukaiManager/app/frontend/src/components/workspace/MapCanvas.vue#L306)）与 `SettingsView.vue` 的 `FLOOR_OPTS`（[L67](file:///d:/Codex/ChoukaiManager/app/frontend/src/views/SettingsView.vue#L67)）都从它派生，所以改这一处就把三处界面全放开 —— 也正因此，`AdminView.vue:438` 那条硬编码是这一体系里唯一的漂移点，必须一并收掉。
  - `map.svgPending` getter：布尔，`true` 当且仅当 `svgStatus === 'error'` 且 `svgError.code === 'SVG_NOT_FOUND'`。
  - `seed.SEED_SPACE_FLOORS = ("L1", "B1")`。

**四个取舍**：

1. **不含 L6**（spec 决策 6 的实测依据：L6 共 18 分区、零编号文字、合计仅 733.4 ㎡）。`FLOORS` 不只是校验白名单，它直接渲染成楼层导航器按钮，加进去就等于承诺"这一层能用"；一个必然显示"尚无生效底图"的按钮只会让人以为产品坏了。L6 要进来得先有裁决过的刷新包，那时改这一行是三分钟的事。
2. **`SVG_NOT_FOUND` 判为"待发布"，不判为"错误"**。多楼层解锁的直接后果是 L2–L5 在首次刷新之前必然 404 —— 这是正常状态。区分依据复用 Task 11 的错误码而不是加新字段：后端已经把这件事说清楚了，再加一个 `has_release` 接口就是两套真相。
3. **`setFloor` / `init` 不再因为底图缺失而 reject**。现在模板是 `@click="map.setFloor(f)"`（[MapCanvas.vue#L308](file:///d:/Codex/ChoukaiManager/app/frontend/src/components/workspace/MapCanvas.vue#L308)），没有 `.catch`；`setFloor` 内部 `await` 了 `loadSvg`，于是解锁后每次点 L2 都会在控制台留一条 unhandled rejection，而界面看起来正常。`WorkspaceView` 那句 `map.loadSvg(...).catch(() => {})`（[L54](file:///d:/Codex/ChoukaiManager/app/frontend/src/views/WorkspaceView.vue#L54)）已经承认了这个事实 —— 底图失败不该打断楼层切换，只是它把 catch 散在了调用方。收进 store 是唯一不留死角的位置。
4. **seed 只去掉 `97` 字面量，不删空间装载**。Task 10 的 bootstrap 是靠 spaces 表里这批预建铺位去"抄" `svg_element_id` 当首次序列号的（spec §5 表第 3 行）；把 `load_spaces()` 删掉会让 bootstrap 无米下锅，那件事属于工包 8（Plan 4：seed 空间数据彻底退出）。所以这里只做两件事：把魔法数换成存在性判据，以及把 `svg_element_id` 的语义写进注释，免得工包 8 的人以为这列可以直接删。

- [ ] **Step 1: 写失败测试 `states.test.js`**

```js
import { describe, expect, it } from 'vitest'
import { FLOORS } from './states'

describe('FLOORS', () => {
  it('lists the five above-ground levels plus B1, in navigator order', () => {
    // 顺序即楼层导航器自上而下的排列顺序，也是 L6 的排除边界。
    expect(FLOORS).toEqual(['L1', 'L2', 'L3', 'L4', 'L5', 'B1'])
  })
})
```

- [ ] **Step 2: 跑测试，确认它红**

Run（工作目录 `app/frontend`）: `npm test -- src/utils/states.test.js`
Expected: FAIL，`expected [ 'L1', 'B1' ] to deeply equal [ 'L1', 'L2', 'L3', 'L4', 'L5', 'B1' ]`。

- [ ] **Step 3: 改 `states.js:58`**

```js
/* 楼层导航器与校验的唯一来源：地上 5 层 + B1。L6 未纳入（18 分区零编号，spec 决策 6），
   放开它必须先有裁决过的刷新包。 */
export const FLOORS = ['L1', 'L2', 'L3', 'L4', 'L5', 'B1']
```

Run: `npm test -- src/utils/states.test.js`
Expected: PASS。

- [ ] **Step 4: 写失败测试 `stores/map.test.js`**

`svgPending` 的真值表与"底图缺失不打断楼层切换"是同一条判据的两面，放在一个文件里：

```js
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { ApiError, api } from '@/api/client'
import { useMapStore } from './map'

const notFound = () => new ApiError(404, { detail: { code: 'SVG_NOT_FOUND', message: '该楼层尚无生效发布版' } })

let map
beforeEach(() => { setActivePinia(createPinia()); map = useMapStore() })
afterEach(() => vi.restoreAllMocks())

describe('map.svgPending', () => {
  it('is true when the only failure is that the floor has no published release', () => {
    map.svgStatus = 'error'
    map.svgError = notFound()
    expect(map.svgPending).toBe(true)
  })

  it('stays false for a real load failure', () => {
    map.svgStatus = 'error'
    map.svgError = new ApiError(500, { detail: { code: 'INTERNAL', message: 'boom' } })
    expect(map.svgPending).toBe(false)
  })

  it('stays false before the first load and after a successful one', () => {
    map.svgError = notFound()
    expect(map.svgPending).toBe(false)
    map.svgStatus = 'ready'
    expect(map.svgPending).toBe(false)
  })

  it('does not reject a floor switch just because the new floor has no release', async () => {
    vi.spyOn(api, 'mapState').mockResolvedValue({ items: [], summary: {}, opening_date: null,
      days_to_opening: null, as_of: null, data_revision: 0 })
    vi.spyOn(api, 'mapSvg').mockRejectedValue(notFound())
    await expect(map.setFloor('L2')).resolves.toBeUndefined()
    expect(map.floor).toBe('L2')
    expect(map.svgStatus).toBe('error')
    expect(map.svgPending).toBe(true)
  })

  it('keeps init alive when the floor has no release', async () => {
    vi.spyOn(api, 'mapState').mockResolvedValue({ items: [], summary: {}, opening_date: null,
      days_to_opening: null, as_of: null, data_revision: 0 })
    vi.spyOn(api, 'mapSvg').mockRejectedValue(notFound())
    await expect(map.init('tc', 'L3')).resolves.toBeUndefined()
    expect(map.mapStatus).toBe('ready')
  })
})
```

- [ ] **Step 5: 跑测试，确认它红**

Run: `npm test -- src/stores/map.test.js`
Expected: 前 1 条 FAIL（`svgPending` 是 `undefined`，getter 还不存在）；后 2 条 FAIL 于 `setFloor` / `init` 抛出 `ApiError`。第 2、3 条此时应已通过（`undefined` 与 `false` 都能让 `toBe(false)` 成立？**不** —— `toBe(false)` 对 `undefined` 不成立，所以它们也会红，这是对的：说明实现必须返回真布尔而不是靠 falsy）。

> 若某条用例在 RED 阶段就绿了，别往下走：那说明断言写成了 `toBeFalsy()`。这里刻意用 `toBe(false)`。

- [ ] **Step 6: 实现 getter 与两处 action**

在 `map.js` 的 getters 块里，紧跟 `selectionStats` 之后（[L57-L64](file:///d:/Codex/ChoukaiManager/app/frontend/src/stores/map.js#L57-L64) 那条 getter 的结束逗号之后、getter 对象闭合 `},` 之前）插入：

```js
    /* 底图待发布：Task 11 起 SVG_NOT_FOUND 表示"这个楼层还没有生效版"，
       L2–L5 首刷前是常态而不是故障，所以它有自己的展示分支而不是混进 error。 */
    svgPending: (s) => s.svgStatus === 'error' && s.svgError?.code === 'SVG_NOT_FOUND',
```

把 `init`（[L67-L71](file:///d:/Codex/ChoukaiManager/app/frontend/src/stores/map.js#L67-L71)）与 `setFloor`（[L79-L84](file:///d:/Codex/ChoukaiManager/app/frontend/src/stores/map.js#L79-L84)）里等待 `loadSvg` 的两行各替换为：

```js
      // 底图缺失由 svgPending 呈现，不能让它打断整层切换（调用方是模板里的 @click，没有 catch）。
      await Promise.all([this.loadMap(), this.loadSvg(floor).catch(() => null)])
```

`init` 里那条把 `floor` 换成 `this.floor`（原代码就是 `this.loadSvg(this.floor)`）。`loadSvg` 本身**不改**：它仍要 `throw`，`svgCache` 仍只缓存成功结果，重试按钮（`MapCanvas.vue:329`）依赖这个 throw 才能把状态重新推到 loading。

Run: `npm test -- src/stores/map.test.js`
Expected: 5 条全 PASS。

- [ ] **Step 7: 写失败测试，钉住 AdminView 的楼层下拉**

追加到 `app/frontend/src/views/AdminView.test.js` 末尾（该文件已有 `wrapper` 与 `beforeEach`，`shallowMount`）：

```js
import { FLOORS } from '@/utils/states'
import MdSelect from '@/components/md/MdSelect.vue'

it('offers every released floor in the default-floor picker instead of a hardcoded pair', () => {
  const picker = wrapper.findAllComponents(MdSelect).find((c) => c.props('label') === '默认楼层')
  expect(picker).toBeTruthy()
  expect(picker.props('options')).toEqual([
    { value: '', label: '自动' },
    ...FLOORS.map((f) => ({ value: f, label: f })),
  ])
})
```

> 两条 import 必须加在文件顶部的 import 区（ESM 不允许在 `it` 之后再写顶层 import，Vitest 会把它们提到模块最前面，但把它们混在用例之间读起来像笔误）。

- [ ] **Step 8: 跑测试，确认它红**

Run: `npm test -- src/views/AdminView.test.js`
Expected: FAIL —— `options` 实际为 `[{ value: '', label: 'L1' }, { value: 'L1', label: 'L1' }, { value: 'B1', label: 'B1' }]`。

- [ ] **Step 9: 改 `MapCanvas.vue` 与 `AdminView.vue`**

`MapCanvas.vue` 把 [L322-L330](file:///d:/Codex/ChoukaiManager/app/frontend/src/components/workspace/MapCanvas.vue#L322-L330) 的加载/错误块整段替换（**分支顺序即判据**：`svgPending` 也在 `svgStatus === 'error'` 里，必须排在通用 error 分支之前，否则 L2 会显示"底图加载失败 + 重试"）：

```html
    <!-- 加载/待发布/错误态 -->
    <div v-if="map.svgStatus === 'loading'" class="map-overlay">
      <MdIcon name="progress" :size="40" spin />
    </div>
    <div v-else-if="map.svgPending" class="map-overlay">
      <MdIcon name="layers" :size="40" />
      <p class="type-body">该楼层尚无生效底图</p>
      <p class="type-label-sm" style="color:var(--md-on-surface-variant);">上传新版平面图并完成编号确认后即可发布</p>
    </div>
    <div v-else-if="map.svgStatus === 'error'" class="map-overlay map-overlay--error">
      <MdIcon name="error" :size="40" />
      <p class="type-body">底图加载失败</p>
      <button class="map-retry type-label" @click="map.loadSvg(map.floor)">重试</button>
    </div>
```

`AdminView.vue`：[L8](file:///d:/Codex/ChoukaiManager/app/frontend/src/views/AdminView.vue#L8) 的 import 补上 `FLOORS`（`import { ROLE_META, LAYER_META, LAYER_ORDER, BUSINESS_FORMATS, FLOORS } from '@/utils/states'`），[L438](file:///d:/Codex/ChoukaiManager/app/frontend/src/views/AdminView.vue#L438) 改为：

```html
          <MdSelect v-model="uForm.default_floor" label="默认楼层" :options="[{ value: '', label: '自动' }, ...FLOORS.map((f) => ({ value: f, label: f }))]" />
```

> 空值项的文案由 `'L1'` 改成 `'自动'`：它一直是"未指定"的意思（`admin.py` 把 `''` 存成 `NULL`，`meta.py:80` 同理），写 `'L1'` 只是在两选项时代凑数的偷懒；现在 `FLOORS` 里真有了 `L1`，同一列表里出现两个 `L1` 标签就是缺陷。新文案抄的是同一行左边那个 `默认图层` 下拉的既有写法（[L437](file:///d:/Codex/ChoukaiManager/app/frontend/src/views/AdminView.vue#L437)），不是发明词。

Run: `npm test -- src/views/AdminView.test.js`
Expected: PASS（含原有 5 条）。

- [ ] **Step 10: 前端全量回归**

Run（`app/frontend`）: `npm test`
Expected: 全绿。基线是 **8 个测试文件 / 89 个用例**，本任务加 `states.test.js`（1 条）与 `stores/map.test.js`（5 条）与 AdminView 1 条 ⇒ **10 个文件 / 96 条**。红了就去查是不是有测试把 `FLOORS.length === 2` 或 `'L1'/'B1'` 之外的层名当隐式前提。

Run: `npm run build`
Expected: 构建成功。CI 的 frontend job 两条都跑（`npm test` + `npm run build`）。

- [ ] **Step 11: 写失败的后端 seed 测试**

追加到 `app/backend/tests/test_readiness.py` 末尾（复用已有的 `seed_target` 夹具，它已 monkeypatch 过 `engine` / `SessionLocal` / `DATA_DIR`）：

```python
def test_seed_space_count_is_not_baked_into_the_code(seed_target, monkeypatch, tmp_path):
    """seed 的空间装载不该记住"97"：楼层集合由 SEED_SPACE_FLOORS 决定，数量只判存在与唯一。"""
    seed, engine, _ = seed_target
    csv_dir = tmp_path / 'spaces'
    csv_dir.mkdir()
    (csv_dir / 'L1_spaces.csv').write_text(
        'space_code,leasing_code,level,category,area_m2,cx_m,cy_m,svg_zone_id,code_source\n'
        'L1-SHOP-101,NL-101,L1,SHOP,362.10,842.49,233.46,L1-ZONE-01,CAD设计编号\n'
        'L1-SHOP-102,NL-102A,L1,SHOP,120.50,800.00,240.00,L1-ZONE-02,CAD设计编号\n',
        encoding='utf-8')
    (csv_dir / 'B1_spaces.csv').write_text(
        'space_code,leasing_code,level,category,area_m2,cx_m,cy_m,svg_zone_id,code_source\n'
        'B1-SHOP-01,B1-01,B1,SHOP,1222.22,846.68,235.53,B1-ZONE-01,CAD设计编号\n',
        encoding='utf-8')
    for floor in seed.SEED_SPACE_FLOORS:
        (csv_dir / f'{floor}_shop_mapping.csv').write_text('空间编码,CAD设计编号\n', encoding='utf-8')
    monkeypatch.setattr(seed, 'SPACES_CSV_DIR', csv_dir)

    seed.seed()

    with Session(engine) as db:
        rows = db.scalars(select(Space).order_by(Space.space_code)).all()
    assert [s.space_code for s in rows] == ['B1-SHOP-101', 'L1-SHOP-101', 'L1-SHOP-102']
    assert [s.leasing_code for s in rows] == ['B101', 'L101', 'L102A']
    assert {s.floor for s in rows} == set(seed.SEED_SPACE_FLOORS)
    # svg_element_id 是 bootstrap 唯一会抄走的东西：CSV 的分区序列号原样进库。
    assert {s.svg_element_id for s in rows} == {'B1-ZONE-01', 'L1-ZONE-01', 'L1-ZONE-02'}
```

- [ ] **Step 12: 跑测试，确认它红**

Run（仓库根）: `python -B -m pytest app/backend/tests/test_readiness.py::test_seed_space_count_is_not_baked_into_the_code -v`
Expected: FAIL —— `AttributeError: module 'seed.seed' has no attribute 'SEED_SPACE_FLOORS'`（若先撞上 `AssertionError: 空间数/唯一性异常: 3`，说明断言位置在 fixture 之前生效，同样是本步骤要的红）。

- [ ] **Step 13: 改 `seed.py`**

`load_spaces()`（[L96-L98](file:///d:/Codex/ChoukaiManager/app/backend/seed/seed.py#L96-L98)）的楼层元组提出来命名：

```python
# 预建铺位只覆盖已交付 CSV 的两层；其余楼层的空间由平面图刷新流程建立（工包 3/4/7）。
SEED_SPACE_FLOORS = ("L1", "B1")


def load_spaces() -> list[dict]:
    out = []
    for floor in SEED_SPACE_FLOORS:
```

`load_spaces()` 里 `svg_element_id` 那一行加语义注释，把"这列现在只剩一个用途"写清楚（[L116](file:///d:/Codex/ChoukaiManager/app/backend/seed/seed.py#L116)）：

```python
                    # svg_element_id 冻结的是上线前那次管线的分区序列号：bootstrap（工包 7）
                    # 首次转录时把它抄进 revision 当 data-zone-serial，此后不参与任何 join。
                    "svg_element_id": row["svg_zone_id"],
```

[L139](file:///d:/Codex/ChoukaiManager/app/backend/seed/seed.py#L139) 的判据从"等于 97"换成"存在且唯一"：

```python
            assert len(set(codes)) == len(codes) > 0, f"空间数/唯一性异常: {len(codes)}"
```

- [ ] **Step 14: 跑测试并做后端全量回归**

Run: `python -B -m pytest app/backend/tests/test_readiness.py -v`
Expected: PASS，含原有全部用例。

Run: `python -m pytest app/backend/tests -q`
Expected: 全绿（passed 数比本任务前一步多 1 条，skip 仍为 6；基线起点是 296 passed / 6 skipped）。`test_codes.py` 的“恰好 97 个 active 非 TEST 空间”必须仍然成立 —— 它数的是 session 级共享库里的真 CSV，与新用例的独立 sqlite 无关；如果它红了，唯一解释是新用例污染了共享库，立刻回查 `seed_target` 是否被绕过。

Run: `python scripts/test_label_filter.py`；`python scripts/test_l1_regression.py`
Expected: 两条都不因本任务变红（管线未动）。

- [ ] **Step 15: 提交**

先把提交正文写到 `.qualification/_git_msgs/p1t13_multi_floor.txt`：

```
feat(workspace): unlock the six delivered floors and treat a missing release as pending

Agent-Task: 平面图刷新与店铺编号确认实施计划 Plan 1 Task 13
Agent-Model: qoder-agent
Agent-Decision: FLOORS 放开到 L1-L5+B1 但排除 L6 (18 分区零编号, spec 决策 6); SVG_NOT_FOUND
按 svgPending 单独呈现"该楼层尚无生效底图"而不是混进错误态, 判据复用 Task 11 的错误码不加新
字段; loadSvg 的 throw 收进 setFloor/init (模板无 catch, 否则每次点空楼层留一条 unhandled
rejection); seed 的 count==97 换成存在性判据并保留 load_spaces —— bootstrap 还要抄
svg_element_id 当首次序列号, 彻底退出是工包 8
Agent-Limitation: MapCanvas 的 overlay 分支顺序是展示层约定, 只由 store getter 用例与代码
评审保障 (整组件挂载需 ResizeObserver/SVG 注入两套桩, 不划算); L6 与 B2/B3 未进 FLOORS
```

```bash
git add app/frontend/src/utils/states.js app/frontend/src/utils/states.test.js
git add app/frontend/src/stores/map.js app/frontend/src/stores/map.test.js
git add app/frontend/src/components/workspace/MapCanvas.vue
git add app/frontend/src/views/AdminView.vue app/frontend/src/views/AdminView.test.js
git add app/backend/seed/seed.py app/backend/tests/test_readiness.py
git commit -F .qualification/_git_msgs/p1t13_multi_floor.txt
```

独立验证：`git log --oneline -1` 应出现新提交，`git status --porcelain` 应只剩 `docs/`（本计划自身）。

---

## 计划收口（全部 13 个任务之后）

跑一遍这三条，逐条对齐 spec 才允许合入：

1. `python -m pytest app/backend/tests -q` ⇒ **基线 296 passed / 6 skipped 只增不减**。新增用例分布在 Task 1–13（本计划不预先报总数，因为一个任务里可能补几轮用例）；判据是“0 failed、0 error、skip 仍为 6”与“没有老测试因本计划变红”——任何一条基线测试变红都是越界。
2. `npm test`（`app/frontend`）⇒ 10 files / 96 tests；`npm run build` 成功。
3. `docker compose config --quiet`；`docker compose -f docker-compose.yml -f deploy/recovery.compose.yml --profile operations config --no-env-resolution --quiet`；`python scripts/test_label_filter.py`；`python scripts/test_l1_regression.py` ⇒ 前两条无输出，后两条不红。

剩余边界（本计划**不**做，全部留给后续工包）：刷新包上传后的界面（工包 5/6 只做 API，前端裁决页是工包 6 的验收项之一）、台账面积来源与调改成本发起方（spec 待签字两项）、seed 空间数据退出（工包 8）、`svg_element_id` / `svg_file` 两列的删除（工包 8 的迁移）。
