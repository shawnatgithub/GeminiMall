# 底图刷新与店铺编号裁决页 实施计划（Plan 3 / 工包 5）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让管理员在管理界面里完成「上传刷新包 → 逐分区人工裁决并指定店铺编号 → confirmed → published」，从而把 L2~L4 首次建库真正跑通。

**Architecture:** 后端只补两个**只读**端点（编号格式契约、候选底图），状态机、裁决校验、发布闸、资源位乐观锁全部复用 Plan 1 已交付的实现，不新增表、不新增服务。前端新增一个 Pinia store（`refresh.js`）承载"一次刷新"的会话状态，三个组件按职责分层：面板（选层/上传/版本列表）、候选底图（按 `zone_serial` 点选）、裁决工作台（四组待办 + 行内编号编辑）。裁决页交互模型的关键约束是：`adopted_suggestion` 要求建议编号在本层**已有在册铺位**，而 L2~L4 当前零 Space 行，所以首次建库的批量动作必须落 `new_space` 而不是 `adopted_suggestion` —— 这是本页最容易做错的一处，计划里逐任务给了判据与测试。

**Tech Stack:** Python 3.12 / FastAPI / SQLAlchemy 2.x / pytest；Vue 3 + Pinia + vitest + @vue/test-utils（`shallowMount`）。前端不引入任何第三方组件库，只扩 `src/components/md/` 手写 MD3 kit（项目既有约定）。

**Spec:** [docs/superpowers/specs/2026-11-22-plan-refresh-shop-code-adjudication-design.md](../specs/2026-11-22-plan-refresh-shop-code-adjudication-design.md) —— §3「确认页面与编号裁决」是本计划的直接依据，§2 状态机与 §1.2 拆铺子序号是约束来源。**本计划实现工包 5**；工包 6（导入主键改 uid + 面积/条件重算）、工包 7（登录提醒 + 多层编排）各成后续计划。Plan 1（[2026-11-22-plan-refresh-identity-substrate.md](2026-11-22-plan-refresh-identity-substrate.md)）已交付后端面，本计划不重做。

## Global Constraints

- 唯一身份是 `space_uid`；发布版 SVG 元素 id 由 uid 派生为 `space-{uid}`，`L{n}-ZONE-NN` 降级为 `data-zone-serial`，**不参与任何 join**（spec 决策 3）。
- 候选底图与发布底图的 id 语义**不同**：包内 `{floor}_base.svg` 的分区 id 就是 `L{n}-ZONE-NN`（`ZONE_ID_RX = id="([A-Z]\d-ZONE-\d+)"`），发布后才变 `space-{uid}`。裁决页必须按 serial 绑定点击。
- 编号格式契约全平台唯一定义处是 [app/backend/app/code_contract.py](../../app/backend/app/code_contract.py)：`SPACE_CODE_RE = ^(B[1-3]|L[1-5])-SHOP-\d{3}[A-Za-z]?$`、`LEASING_RE = ^[BL]\d{3}[A-Za-z]?$`。前端**不得**再抄一份字面量（见 Task 1 的理由）。
- 拆铺子序号一律**小写**（2026-12-06 用户裁定，覆盖 spec §3.1 里「拆铺用 A/B」的旧写法；Task 9 修 spec 文本）。
- 几何身份 100% 人工裁决，平台不做任何自动匹配（spec 决策 1）；距离/建议只能用于"先给管理员看哪几个"，永不写进裁决结果。
- 空间主数据三字段（`space_code` / `area_m2` / `business_format`）仅 admin 可写，且服务端强制（不只藏 UI）。
- 刷新包一经上传不可变；同一层同时只允许一个非终态 revision，由 `{floor}_refresh` 资源位串行化。
- 上传包来源固定为本机 `python scripts/run_level.py --level L4 --dxf <新图> --dry-run` 后再 `python scripts/revision_manifest.py -l L4 --sandbox output/_drift/L4 --dxf <新图> --packaged-by <姓名>`，产物 `output/_drift/L4_refresh.zip`（≤16 MB，`MAX_UPLOAD_BYTES`）。源 DXF 不上传。
- 单层底图 SVG 元素数上限 5000；背景层需 `pointer-events:none` 才不拦截分区命中。
- 每层刷新只处理本层；`L6` 不在范围（spec 决策 6）。
- 提交遵循仓库约定：Conventional Commits 英文标题 + 中文正文 + `Agent-Task` / `Agent-Model: qoder-agent` / `Agent-Decision` / `Agent-Limitation` 尾注。分支 `agent/commercial-reliability-upgrade`。

## 已核实的事实（写计划时逐条读过源码，执行者可直接依赖）

| 事实 | 出处 |
| --- | --- |
| 裁决四种结果 `("adopted_suggestion","manual_code","new_space","not_on_plan")`，可写状态 `("uploaded","adjudicating")` | `app/backend/app/adjudication.py:42-43` |
| `adopted_suggestion` 禁带 `space_uid`，且要求包内建议 `state=="unique"` **且** 建议编号在本层有在册铺位，否则 422 `SUGGESTION_NOT_ADOPTABLE` | `adjudication.py:209-222` |
| `manual_code` 禁带 proposal 字段（改号须走 `code-change` 审批），必填可认领的 `space_uid` | `adjudication.py:223-238` |
| `new_space` 禁带 `space_uid`（uid 由 confirm 生成），`proposed_space_code`/`proposed_leasing_code` 双双必填并过 §6.3 正则 | `adjudication.py:239-253` |
| `not_on_plan` 三字段（uid/两个 proposal）任一非空即 422 | `adjudication.py:254-259` |
| `outcome: null` 是**显式撤销**该分区判定，不是忽略 | `adjudication.py:284-286` |
| 一次提交内同一 `zone_serial` 出现两次 → 422 `DUPLICATE_SERIAL`；不在包内 → 422 `UNKNOWN_ZONE` | `adjudication.py:278-283` |
| 一个 uid 被两个 serial 认领 → 409 `UID_CLAIMED`；整批校验失败则一行都不写 | `adjudication.py:292-302` |
| `apply_adjudications` 返回 `{revision_id, floor, status, adjudicated_count, refresh_version}` | `adjudication.py:333-334` |
| `confirm_revision` 里 `new_space` 才建 Space，`area_m2` 留空待补录、`name=leasing_code`、`svg_element_id=serial` | `adjudication.py:436-458` |
| 分区未判齐 → 409 `ADJUDICATION_INCOMPLETE`，`details` 带 `zone_count`/`adjudicated`/`missing` | `adjudication.py:371-375` |
| `zone_view` 每行字段：`order,zone_serial,state,how,cad_text,auto,final,edit,check_msgs,suggested_space_code,suggested_space_uid,area_m2,cx_m,cy_m,adoptable,adjudication,previous_binding,code_drift` | `adjudication.py:169-189` |
| `zone_view` 顶层：`revision_id,floor,status,zone_count,adjudicated_count,refresh_version,provenance{source_dxf,dxf_sha256,drawn_date,packaged_by,code_rule},items[],pending_spaces[]` | `adjudication.py:190-197` |
| `pending_spaces` 元素 = `{space_uid,space_code,leasing_code,svg_element_id}`，即"库中有、图上无"，绝不自动归档 | `adjudication.py:143-152` |
| 映射表列名（→ 解析后键）：`最终招商编号`→`final`、`人工修改编号(可改)`→`edit`、`自动招商编号`→`auto`、`CAD设计编号`→`cad_text`、`空间编码`→`space_code`、`匹配方式`→`how`、`SVG分区ID`→`zone_serial` | `data/L4_shop_mapping.csv:1`、`app/backend/tests/refresh_fixture.py:36-41` |
| 未配状态由 `how` 推导：`分区内有`→`multi`、`在分区外`→`outside`、`未找到编号`→`none`，其余为 `unique` | `app/backend/app/revision_package.py:28` |
| 候选底图只在 **publish 时**才落盘（`write_base_svg` 仅被 `bootstrap_release` / `plan_publish` 调用），裁决期只存在于 zip 内 | `releases.py:37-49`、`bootstrap_release.py:136`、`plan_publish.py:46` |
| `RefreshPackage.text(name)` 可读包内件；`package_of(rev)` 已负责"同字节必同 id"复核 | `adjudication.py:51-66`、`bootstrap_release.py:136` |
| 现有刷新端点全集与鉴权：`POST /api/revisions/packages`（admin）、`GET /api/revisions`、`GET /api/revisions/{id}`、`GET /{id}/zones`（current_user）、`PUT /{id}/adjudications`、`POST /{id}/confirm`、`POST /{id}/publish`、`POST /{id}/abandon`（admin） | `app/backend/app/routers/revisions.py:81-241` |
| AdminView 现有 5 个 Tab = users/audit/visibility/signoff/catalog，第 6 个即 spec §3 规定的「底图刷新」 | `app/frontend/src/views/AdminView.vue:25-31` |
| `client.js` 的 multipart 先例 = `request('POST', path, { formData, query })`；无任何 `/revisions` 调用 | `app/frontend/src/api/client.js:141-144` |
| `ApiError` 已把 FastAPI 的 `{detail:{code,message,details}}` 摊平成 `err.code/err.message/err.details/err.status` | `client.js:16-29` |
| 前端无编号格式校验工具（`SPACE_CODE`/`LEASING` 零命中），Task 4 是新增而非重复 | 全 `app/frontend/src` grep |
| 测试夹具 `make_package(floor=...)` 造的底图含 `{floor}-ZONE-01/02` 两个分区，mapping 有 unique 与 multi 各一行 | `tests/refresh_fixture.py:20-79` |
| `meta.py` 的 router 前缀就是 `/api`，且已有 `@router.get("/layers")`（L40）可作为插入错位；`current_user` 已 import | `app/backend/app/routers/meta.py:15,40` |
| `revisions.py` 第 6 行 = `from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile`（需补 `Response`）；`_owned(db, project_id, revision_id)` 在 L55 | `app/backend/app/routers/revisions.py:6,55` |
| 包载入已强制 `{floor}_base.svg` 在场，缺它 `PackageError(MANIFEST_MISMATCH)` —— 所以下游 `pkg.text(name)` **不会** `KeyError`，不必加防御性 try/except | `revision_package.py:129-130,234-236` |
| `client.js` 的 `request()` 早已支持 `raw` 选项，现有先例 = 工作台取底图 `request('GET', '/map/svg/${floor}', { raw: true })` | `app/frontend/src/api/client.js:31,108` |
| `api`、`setToken`、`ApiError` 均为 `client.js` 的具名导出（Task 3 测试直接 `import { api, setToken }`） | `client.js:8,16,86` |
| 行内 `adjudication` 字典**含 `space_uid`**，所以 `manual_code` 能回显已认领的铺位 | `adjudication.py:178-183` |
| `adoptable = bool(uid) and state == "unique"` 就是服务端对 `SUGGESTION_NOT_ADOPTABLE` 的同一判据，前端优先用它 | `adjudication.py:177` |
| `pending_spaces` **不含 `version`**，而 `SpacePatch.version: int` 是必填（少了直接 422）；写 `status` 还会拿 `shop_structure` 项目资源锁 | `adjudication.py:150-152`、`routers/spaces.py:41,140-141,155` |
| `cad_code` 是留痕不是身份字段：`_bind` 对四种 outcome 都调 `_cad(raw, src)`，请求可覆盖否则取包内原文 | `adjudication.py:200-202,221,237,252,258` |
| spec §5 的两处硬编码（`readiness.py` 的 `!= 97`/`{L1,B1}`、`mapstate.py` 的 `floor not in ("L1","B1")`）**已由 Plan 1 移除**，改成按生效指针集合判定 —— 所以 publish L2 后工作台真能出图，本计划无需再动 | `readiness.py:63-79`、`routers/mapstate.py:107` |
| 状态色 token 实际叫 `--st-completed-fill` / `--st-warning-fill` / `--st-unconfigured` / `--st-na`；**`--st-*-bg` 不存在**（CSS 变量写错不报错、只静默无色） | `app/frontend/src/styles/tokens.css`、`utils/states.js:4-12` |
| MD kit 已有 `MdButton`/`MdTextField`/`MdSelect`/`MdIconButton`/`MdChip`/`MdTabs` 等 15 个组件，本计划不新增基础件；`components/admin/` 目录需新建 | `app/frontend/src/components/md/`、`utils/states.js:60` |

## 本计划要新增的两处后端能力（其余全是前端）

1. `GET /api/code-contract` —— 把 §6.3 两条正则从后端唯一真源交给前端，避免第二份字面量。
2. `GET /api/revisions/{revision_id}/base-svg` —— 从**不可变包内**读候选底图。不落新文件、不查 `revisions/` 目录，因此对 `uploaded`/`adjudicating` 状态天然可用。

## 明确不在本计划内（deferred，勿顺手实现）

- **引导式沿走廊走（spec §3.1）**：用户 2026-12-06 裁定推迟到 L5 那一轮。它还需要一张不存在的 `floor_numbering_rules` 表（models.py 无此类）。L4 仅 7 个、L3 仅 1 个"图上无字"分区，行内手填成本可接受。
- 工包 6（导入主键 `space_code`→`space_uid`、面积与条件实例重算）、工包 7（登录提醒 + 多层批量编排）。
- 批量模式下的编号规则选择器：规则已在离线管线跑完并经 `provenance.code_rule` 随包送达，页面只读展示即可，spec §3「只允许选 CODE_RULES 已登记名」的约束由构造满足，无需新端点。

## File Structure

| 文件 | 动作 | 职责 |
| --- | --- | --- |
| `app/backend/app/routers/meta.py` | Modify | 暴露 `GET /api/code-contract`（转发自 `code_contract` 模块，不复制字面量） |
| `app/backend/app/routers/revisions.py` | Modify | 新增 `GET /{revision_id}/base-svg` |
| `app/backend/tests/test_code_contract.py` | Modify | 端点与唯一真源逐字一致的断言 |
| `app/backend/tests/test_revisions_api.py` | Modify | 候选底图端点的鉴权/状态/内容断言 |
| `app/frontend/src/api/client.js` | Modify | 8 个刷新接口的调用面 |
| `app/frontend/src/utils/codes.js` | Create | 契约缓存 + 行→请求体映射 + 默认裁决判据（纯函数，无 DOM） |
| `app/frontend/src/stores/refresh.js` | Create | 一次刷新会话的状态机：列表/上传/取分区/暂存/保存/确认/发布/放弃 |
| `app/frontend/src/components/admin/CandidateMap.vue` | Create | 注入候选底图、按 serial 点选、缩放平移、分组着色 |
| `app/frontend/src/components/admin/ZoneWorkbench.vue` | Create | 四组待办队列 + 行内编号编辑 + 批量暂存 + 未落图队列 |
| `app/frontend/src/components/admin/RefreshPanel.vue` | Create | 选层、上传、版本列表、进入裁决 |
| `app/frontend/src/views/AdminView.vue` | Modify | 第 6 个 Tab |
| 同名 `.test.js` | Create | 每个新文件一份；AdminView.test.js 追加 Tab 断言 |
| `docs/superpowers/specs/...design.md` | Modify | §3.1 拆铺后缀 A/B → a/b |

---

## Task 1: 暴露编号格式契约端点

裁决页要即时提示"这个编号合不合法"。若在 `utils/codes.js` 重抄 `^(B[1-3]|L[1-5])-SHOP-...`，就制造了 `code_contract.py` 明令消灭的第二份定义（该模块 docstring 记着教训：历史上三条各抄一份，放宽拆铺口径时漏改一处而静默拦合法号）。所以由后端把 pattern 发出去。

**Files:**
- Modify: `app/backend/app/routers/meta.py`（在 `@router.get("/layers")` 之前插入）
- Test: `app/backend/tests/test_code_contract.py`

**Interfaces:**
- Consumes: `app.code_contract.SPACE_CODE_RE` / `LEASING_RE`（`.pattern` 字符串）
- Produces: `GET /api/code-contract` → `{ "space_code": "^(B[1-3]|L[1-5])-SHOP-\\d{3}[A-Za-z]?$", "leasing_code": "^[BL]\\d{3}[A-Za-z]?$", "suffix_case": "lower" }`；Task 4 的 `loadCodeContract()` 依赖这三键。

注意 `meta.py` 的 router 前缀是 `/api`（`client.js` 用 `get('/health')` 命中 `@router.get("/health")`），故路径为 `/api/code-contract`，不要写成 `/api/meta/...`。

- [ ] **Step 1: 写失败测试**

追加到 `app/backend/tests/test_code_contract.py` 末尾（该文件已 `import` 了 `code_contract` 与 `select`；若缺 `client`/`admin` 夹具则从 `conftest.py` 取，两个夹具在该文件的 API 用例里已在用）：

```python
def test_endpoint_serves_the_same_pattern_as_the_single_definition(client, admin):
    """前端照此构造校验器: 端点与 code_contract 字面量必须逐字相等, 否则两套口径。

    这里刻意不断言具体正则文本 —— 改口径时只有 code_contract.py 需要动,
    本测试仍绿; 若把 pattern 抄进断言, 就又造了一处需要同步的副本。
    """
    from app import code_contract
    got = client.get("/api/code-contract", headers=admin).json()
    assert got["space_code"] == code_contract.SPACE_CODE_RE.pattern
    assert got["leasing_code"] == code_contract.LEASING_RE.pattern
    assert got["suffix_case"] == "lower"          # 2026-12-06 口径: 拆铺字母小写


def test_code_contract_endpoint_requires_login(client):
    assert client.get("/api/code-contract").status_code == 401
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_code_contract.py -k endpoint -v`（工作目录 `app/backend`）
Expected: 两条 FAIL —— `assert 404 == 200` / `KeyError: 'space_code'`（路由尚不存在时 GET 落到 401 之外的 404，或 405）

- [ ] **Step 3: 写实现**

在 `app/backend/app/routers/meta.py` 顶部 import 区补一行（与该文件现有 import 风格一致，`from ..` 相对导入）：

```python
from ..code_contract import LEASING_RE, SPACE_CODE_RE
```

在 `@router.get("/layers")` 之前插入：

```python
@router.get("/code-contract")
def code_contract_view(user=Depends(current_user)):
    """§6.3 编号格式契约的唯一真源转发 (Plan 3 Task 1)。

    裁决页要在浏览器里即时判合法, 但正则字面量绝不能再抄一份:
    code_contract 的 docstring 记着三条各抄一份时静默拦合法号的事故。
    `suffix_case` 是给前端写提示文案用的, 免得把"小写"二字硬编码进组件。
    """
    return {"space_code": SPACE_CODE_RE.pattern, "leasing_code": LEASING_RE.pattern,
            "suffix_case": "lower"}
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_code_contract.py -v`
Expected: 全部 PASS（含本任务新增 2 条）

- [ ] **Step 5: 提交**

```bash
git add app/backend/app/routers/meta.py app/backend/tests/test_code_contract.py
git commit -m "feat(api): expose the shop code format contract over HTTP"
```

正文用中文写明「前端裁决页需要即时校验，但不再抄第二份正则」+ 四条 Agent 尾注（用 `ai-git-version-control` 的 `generate-agent-commit.sh` 生成）。

---

## Task 2: 候选底图端点

`releases.write_base_svg()` 只在 publish/bootstrap 时调用，所以 `uploaded`/`adjudicating` 阶段磁盘上**没有**候选底图文件，只有 zip 里那份。spec §3 要求裁决页左侧渲染候选底图，因此必须从不可变包内读。

**Files:**
- Modify: `app/backend/app/routers/revisions.py:6`（`fastapi` import 加 `Response`）、文件末尾追加路由
- Test: `app/backend/tests/test_revisions_api.py`

**Interfaces:**
- Consumes: `adjudication.package_of(rev)` → `RefreshPackage`（`.text(name)` 返回包内件文本）；`_owned(db, project_id, revision_id)`（已存在，404 `REVISION_NOT_FOUND`）
- Produces: `GET /api/revisions/{revision_id}/base-svg` → `image/svg+xml`，body 含 `{floor}-ZONE-NN` 形式的分区 id；Task 6 的 `api.revisionBaseSvg(id)` 依赖它，并以 `raw: true` 取文本。

- [ ] **Step 1: 写失败测试**

追加到 `app/backend/tests/test_revisions_api.py`。该文件已有 `rev_env` 夹具与建包辅助（沿用文件内既有的上传方式；下面用 `client`/`admin`/`rev_env` 三个已在用的夹具，`make_package` 来自 `tests/refresh_fixture.py`）：

```python
def test_base_svg_serves_the_candidate_from_the_package(client, admin, rev_env):
    """裁决期磁盘上没有底图文件, 只能从不可变包里读 (Plan 3 Task 2)。

    断言点选所需的分区 id 在 body 里 —— 前端按 id="L3-ZONE-NN" 绑点击,
    这个属性缺失会让整页可看不可选, 属于必须钉住的接口契约。
    """
    rid = upload(client, admin, make_package(floor="L3"))
    r = client.get(f"/api/revisions/{rid}/base-svg", headers=admin)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("image/svg+xml")
    assert r.headers["cache-control"] == "no-cache"
    body = r.text
    assert 'id="L3-ZONE-01"' in body and 'id="L3-ZONE-02"' in body
    # 候选底图尚未发布, id 还是流水号而不是 space-{uid}
    assert "space-" not in body


def test_base_svg_unknown_revision(client, admin):
    r = client.get("/api/revisions/0000000000000000/base-svg", headers=admin)
    assert r.status_code == 404 and r.json()["detail"]["code"] == "REVISION_NOT_FOUND"


def test_base_svg_needs_login(client):
    assert client.get("/api/revisions/x/base-svg").status_code == 401
```

> 若本文件没有名为 `upload` 的辅助函数，用文件内既有的建包方式取 `revision_id`（`PUT`/`POST` 用例开头那段），**不要**为了测试改生产代码。

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_revisions_api.py -k base_svg -v`
Expected: FAIL with 404（路由不存在时 FastAPI 直接 404，且 detail 不是 `REVISION_NOT_FOUND` 字典，第一条断言 `200` 失败）

- [ ] **Step 3: 写实现**

`app/backend/app/routers/revisions.py` 第 6 行 import 补 `Response`：

```python
from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
```

文件末尾追加：

```python
@router.get("/{revision_id}/base-svg")
def get_base_svg(revision_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """候选底图: 从不可变包内读, 不依赖磁盘上是否已落过 `{floor}_base.svg`。

    底图在 publish 之前不会离开 zip (releases.write_base_svg 只被发布路径调用),
    而裁决页从 uploaded 那一刻起就要看图。`package_of` 已经复核过
    "同字节必同 revision_id", 所以这里读到的图与 revision_id 是绑死的。
    id 此刻仍是管线流水号 `L3-ZONE-07`; 发布构建才把它换成 space-{uid}
    —— 前端据此绑定点选, 不能复用工作台的 uid 选择器。
    鉴权取 `current_user` 与 `/zones` 同级: 裁决包是进行中的草稿, 不是发布物,
    现场工程师也要能看图核对。
    """
    rev = _owned(db, user.project_id, revision_id)
    svg = adjudication.package_of(rev).text(f"{rev.floor}_base.svg")
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "no-cache"})
```

- [ ] **Step 4: 跑整个后端刷新面确认无回归**

Run: `python -m pytest tests/test_revisions_api.py tests/test_adjudication.py tests/test_revision_package.py -v`
Expected: 全部 PASS（基线只增不减）

- [ ] **Step 5: 提交**

```bash
git add app/backend/app/routers/revisions.py app/backend/tests/test_revisions_api.py
git commit -m "feat(api): serve candidate base svg from the immutable package"
```

---

## Task 3: api client 刷新接口面

**Files:**
- Modify: `app/frontend/src/api/client.js`（在 `// 导入导出` 段之前插入新段）
- Test: `app/frontend/src/api/client.test.js`（若无此文件则新建）

**Interfaces:**
- Consumes: 文件内已有的 `get/post/put/request` 私有辅助、`BASE = '/api'`
- Produces: `api.codeContract()`、`api.revisions(query)`、`api.revision(id)`、`api.revisionZones(id)`、`api.revisionBaseSvg(id)`、`api.putAdjudications(id, body)`、`api.confirmRevision(id, body)`、`api.publishRevision(id, body)`、`api.abandonRevision(id, body)`、`api.uploadRevisionPackage(file)`。Task 5 全部依赖这些名字。

- [ ] **Step 1: 写失败测试**

新建 `app/frontend/src/api/client.test.js`（与现有 `vi.stubGlobal('fetch', ...)` 风格一致；本文件是 api 层唯一直接测 fetch 的地方）：

```js
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, setToken } from './client'

const json = (data, init = {}) => new Response(JSON.stringify(data),
  { status: 200, headers: { 'Content-Type': 'application/json' }, ...init })

beforeEach(() => { setToken('t'); vi.stubGlobal('fetch', vi.fn()) })
afterEach(() => { vi.unstubAllGlobals(); setToken('') })

it('lists and reads revisions under /api/revisions', async () => {
  fetch.mockResolvedValue(json({ items: [] }))
  await api.revisions({ floor: 'L2', status: 'adjudicating' })
  expect(fetch.mock.calls[0][0]).toBe('/api/revisions?floor=L2&status=adjudicating')
  await api.revisionZones('abc')
  expect(fetch.mock.calls[1][0]).toBe('/api/revisions/abc/zones')
})

it('puts adjudications with the CAS version in the body', async () => {
  fetch.mockResolvedValue(json({ refresh_version: 8 }))
  await api.putAdjudications('abc', { adjudications: [], expected_version: 7 })
  const [url, init] = fetch.mock.calls[0]
  expect(url).toBe('/api/revisions/abc/adjudications')
  expect(init.method).toBe('PUT')
  expect(JSON.parse(init.body)).toEqual({ adjudications: [], expected_version: 7 })
})

it('reads the candidate base svg as raw text without parsing json', async () => {
  fetch.mockResolvedValue(new Response('<svg/>', { status: 200,
    headers: { 'Content-Type': 'image/svg+xml' } }))
  const text = await api.revisionBaseSvg('abc')
  expect(fetch.mock.calls[0][0]).toBe('/api/revisions/abc/base-svg')
  expect(text).toBe('<svg/>')
})

it('uploads the refresh package as multipart', async () => {
  fetch.mockResolvedValue(json({ revision_id: 'abc' }))
  await api.uploadRevisionPackage(new File(['z'], 'L2_refresh.zip'))
  const [url, init] = fetch.mock.calls[0]
  expect(url).toBe('/api/revisions/packages')
  expect(init.body).toBeInstanceOf(FormData)
  expect(init.body.get('file').name).toBe('L2_refresh.zip')
})
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd app/frontend; npx vitest run src/api/client.test.js`
Expected: FAIL with `api.revisions is not a function`

- [ ] **Step 3: 写实现**

在 `app/frontend/src/api/client.js` 的 `// 导入导出` 注释段之前插入：

```js
  // 底图刷新与编号裁决 (spec §2/§3)
  codeContract: () => get('/code-contract'),
  revisions: (query) => get('/revisions', query),
  revision: (id) => get(`/revisions/${id}`),
  revisionZones: (id) => get(`/revisions/${id}/zones`),
  // raw: true —— 底图是 SVG 文本不是 JSON, 走 safeJson 会静默变 null 而画不出图
  revisionBaseSvg: (id) => request('GET', `/revisions/${id}/base-svg`, { raw: true })
    .then((res) => res.text()),
  uploadRevisionPackage: (file) => {
    const fd = new FormData()
    fd.append('file', file)
    return request('POST', '/revisions/packages', { formData: fd })
  },
  putAdjudications: (id, body) => put(`/revisions/${id}/adjudications`, body),
  confirmRevision: (id, body) => post(`/revisions/${id}/confirm`, body),
  publishRevision: (id, body) => post(`/revisions/${id}/publish`, body),
  abandonRevision: (id, body) => post(`/revisions/${id}/abandon`, body),
```

- [ ] **Step 4: 跑测试确认通过**

Run: `cd app/frontend; npx vitest run src/api/client.test.js`
Expected: 4 passed

- [ ] **Step 5: 提交**

```bash
git add app/frontend/src/api/client.js app/frontend/src/api/client.test.js
git commit -m "feat(frontend): add refresh-flow api client methods"
```

---

## Task 4: `utils/codes.js` —— 行模型与裁决语义的纯函数层

这一层承担本页最容易出错的两件事：**默认裁决结果**（有在册铺位才 `adopted_suggestion`，否则 `new_space`）与**行→请求体映射**（四种结果的必填/禁填矩阵，违反即整批 422）。做成无 DOM 的纯函数，是为了能在 vitest 里把矩阵逐格钉死，而不必挂载组件。

**Files:**
- Create: `app/frontend/src/utils/codes.js`
- Test: `app/frontend/src/utils/codes.test.js`

**Interfaces:**
- Consumes: `api.codeContract()`（Task 3 的 client 方法，端点由 Task 1 提供）
- Produces:
  - `loadCodeContract(force = false) → Promise<{space: RegExp|null, leasing: RegExp|null, suffixCase: string}>`（模块级缓存；端点不可达时 `space`/`leasing` 为 `null` 而不是抛错）
  - `GROUPS` = `['unique','multi','outside','none']`；`GROUP_LABEL`（组名 → spec §3 表格里的中文标题，Task 7 的组头用它）；`groupOf(item) → string`
  - `defaultOutcome(item) → 'adopted_suggestion' | 'new_space' | 'manual_code' | 'not_on_plan' | null`（已有裁决的行直接回读服务端结果，所以四种 outcome 都可能返回）
  - `buildRow(serial, outcome, form) → AdjudicationRow`
  - `validatePair(contract, spaceCode, leasingCode) → string | null`（返回中文错误，`null` 为合法）
  - `splitPair(spaceCode) → string`（`L4-SHOP-405a` → `L405a`；无法解析回 `''`）
  - `cadTokens(item) → string[]`（spec §3 组 2/3「从原文选一个」的候选，纯文本拆分，见下方为什么不做 NL→L 翻译）

- [ ] **Step 1: 写失败测试**

新建 `app/frontend/src/utils/codes.test.js`：

```js
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '@/api/client'
import { GROUPS, buildRow, cadTokens, defaultOutcome, groupOf, loadCodeContract, splitPair, validatePair } from './codes'

vi.mock('@/api/client', () => ({ api: { codeContract: vi.fn() } }))

const CONTRACT = { space_code: '^(B[1-3]|L[1-5])-SHOP-\\d{3}[A-Za-z]?$', leasing_code: '^[BL]\\d{3}[A-Za-z]?$', suffix_case: 'lower' }

beforeEach(() => { api.codeContract.mockResolvedValue(CONTRACT); loadCodeContract(true) })
afterEach(() => vi.restoreAllMocks())

describe('loadCodeContract', () => {
  it('fetches once and builds RegExp without duplicating the pattern literal', async () => {
    await loadCodeContract(true)
    const c = await loadCodeContract()
    expect(api.codeContract).toHaveBeenCalledTimes(1)   // 缓存生效, 不每行打一次
    expect(c.space.test('L4-SHOP-405a')).toBe(true)
    expect(c.space.test('L4-SHOP-405A')).toBe(true)     // 大小写都收, 入库才折叠
    expect(c.space.test('L4-SHOP-405-A')).toBe(false)
    expect(c.leasing.test('L405a')).toBe(true)
    expect(c.suffixCase).toBe('lower')
  })

  it('degrades to no-live-validation when the endpoint fails', async () => {
    api.codeContract.mockRejectedValue(Object.assign(new Error('x'), { code: 'HTTP_500' }))
    const c = await loadCodeContract(true)
    expect(c.space).toBeNull()
    expect(validatePair(c, 'anything', 'x')).toBeNull()  // 不拦, 交服务端 422 定夺
  })
})

describe('groupOf / defaultOutcome', () => {
  const item = (over) => ({
    zone_serial: 'L4-ZONE-01', state: 'unique', cad_text: 'NL401',
    suggested_space_code: 'L4-SHOP-401', suggested_space_uid: null, final: 'L401', ...over })

  it('keeps the four spec §3 groups in order', () => {
    expect(GROUPS).toEqual(['unique', 'multi', 'outside', 'none'])
    expect(groupOf(item({ state: 'outside' }))).toBe('outside')
    expect(groupOf(item({ state: 'nonsense' }))).toBe('none')
  })

  it('adopts only when the suggested code is already an on-floor space', () => {
    // L2~L4 首次建库: 零 Space 行 ⇒ suggested_space_uid 为 null ⇒ 只能新建。
    // 这条是本页最容易搞反的判据: 对没有主数据的层发 adopted_suggestion 会整批 422。
    expect(defaultOutcome(item({}))).toBe('new_space')
    expect(defaultOutcome(item({ suggested_space_uid: 'u1' }))).toBe('adopted_suggestion')
    expect(defaultOutcome(item({ state: 'multi' }))).toBeNull()
    expect(defaultOutcome(item({ state: 'none', suggested_space_code: '' }))).toBeNull()
    expect(defaultOutcome(item({ state: 'unique', suggested_space_code: '' }))).toBeNull()
  })

  it('keeps an already-recorded adjudication instead of re-guessing it', () => {
    expect(defaultOutcome(item({ adjudication: { outcome: 'not_on_plan' } }))).toBe('not_on_plan')
  })
})

describe('buildRow — 必填/禁填矩阵 (adjudication._bind)', () => {
  it('adopted_suggestion sends no uid and no proposal', () => {
    expect(buildRow('S', 'adopted_suggestion', {})).toEqual({ zone_serial: 'S', outcome: 'adopted_suggestion' })
  })
  it('manual_code carries only the uid', () => {
    expect(buildRow('S', 'manual_code', { space_uid: 'u9' })).toEqual({ zone_serial: 'S', outcome: 'manual_code', space_uid: 'u9' })
  })
  it('new_space carries both proposals and never a uid', () => {
    expect(buildRow('S', 'new_space', { space: 'L4-SHOP-405a', leasing: 'L405a' }))
      .toEqual({ zone_serial: 'S', outcome: 'new_space', proposed_space_code: 'L4-SHOP-405a', proposed_leasing_code: 'L405a' })
  })
  it('not_on_plan carries neither uid nor proposal', () => {
    expect(buildRow('S', 'not_on_plan', { space: 'L4-SHOP-401', space_uid: 'u1' }))
      .toEqual({ zone_serial: 'S', outcome: 'not_on_plan' })
  })
  it('a null outcome is an explicit retraction, not an omitted row', () => {
    expect(buildRow('S', null, {})).toEqual({ zone_serial: 'S', outcome: null })
  })
  it('preserves cad_code only when the admin overrode the drawing text', () => {
    expect(buildRow('S', 'not_on_plan', { cad_code: 'NL411-1' }).cad_code).toBe('NL411-1')
    expect('cad_code' in buildRow('S', 'new_space', { space: 'a', leasing: 'b', cad_code: '' })).toBe(false)
  })
})

describe('splitPair / validatePair', () => {
  it('derives the leasing form from the space form', () => {
    expect(splitPair('L4-SHOP-405a')).toBe('L405a')
    expect(splitPair('B1-SHOP-112a')).toBe('B112a')
    expect(splitPair('L1-SHOP-140')).toBe('L140')
    expect(splitPair('')).toBe('')
    expect(splitPair('L4-SHOP-405-A')).toBe('')   // 非法形状不猜
  })

  it('reports which of the two codes is wrong, in Chinese', async () => {
    const c = await loadCodeContract()
    expect(validatePair(c, 'L4-SHOP-405a', 'L405a')).toBeNull()
    expect(validatePair(c, 'L4-SHOP-405-A', 'L405a')).toMatch('空间编码')
    expect(validatePair(c, 'L4-SHOP-405a', 'NL405')).toMatch('招商编号')
    expect(validatePair(c, '', '')).toMatch('必填')
  })
})

describe('cadTokens — spec §3「从原文选一个」', () => {
  it('splits a multi-label cell into clickable candidates', () => {
    expect(cadTokens({ cad_text: 'NL203 / NL204' })).toEqual(['NL203', 'NL204'])
    expect(cadTokens({ cad_text: 'L405a、L405b;L405c' })).toEqual(['L405a', 'L405b', 'L405c'])
    expect(cadTokens({ cad_text: '' })).toEqual([])
    expect(cadTokens({})).toEqual([])
  })

  it('never invents a code: an NL token stays unfillable, an L token fills', () => {
    // 前端不做 NL→L 翻译, 那是管线 rename_rule 的事; 这里只确认判据可用。
    expect(splitPair('L4-SHOP-405a')).toBe('L405a')
    for (const t of cadTokens({ cad_text: 'NL203 / NL204' })) {
      expect(splitPair(t)).toBe('')          // 抄进编号框会被契约判非法, 只作阅读参照
    }
  })
})
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd app/frontend; npx vitest run src/utils/codes.test.js`
Expected: FAIL with `Failed to resolve import "./codes"`（文件还不存在）

- [ ] **Step 3: 写实现**

新建 `app/frontend/src/utils/codes.js`：

```js
/* 裁决页的编号语义层 (Plan 3 Task 4)。刻意不碰 DOM、不引组件。
   正则字面量不在这里 —— 由后端 code_contract 经 /api/code-contract 下发,
   这里只负责缓存与使用。历史上三条各抄一份导致放宽拆铺口径时漏改一处
   (app/backend/app/code_contract.py 的 docstring 记着), 前端不再重演。 */
import { api } from '@/api/client'

/* spec §3 的四个分组, 顺序即页面队列顺序 (建议唯一 → 需人工挑 → 存疑 → 无字)。
   键名照抄后端 revision_package.STATE_BY_HOW 推出的 state, 不另起中文名。 */
export const GROUPS = ['unique', 'multi', 'outside', 'none']
export const GROUP_LABEL = {
  unique: '编号文字在分区内',
  multi: '分区内有多个编号文字',
  outside: '编号文字在分区外',
  none: '未找到编号文字',
}

let contract = null

/** 取一次、缓一次。失败也缓存一个"无契约"对象, 免得每行输入都重试打后端。 */
export async function loadCodeContract(force = false) {
  if (contract && !force) return contract
  try {
    const c = await api.codeContract()
    contract = {
      space: new RegExp(c.space_code),
      leasing: new RegExp(c.leasing_code),
      suffixCase: c.suffix_case || 'lower',
    }
  } catch {
    contract = { space: null, leasing: null, suffixCase: 'lower' }
  }
  return contract
}

export function groupOf(item) {
  return GROUPS.includes(item.state) ? item.state : 'none'
}

/** 该分区默认落哪种裁决结果; null = 平台不替人决定, 必须管理员点。
   adopted_suggestion 在服务端要求"建议编号在本层有在册铺位"
   (adjudication._bind 的 SUGGESTION_NOT_ADOPTABLE), 所以判据是 uid 而不是 state。
   L2~L4 首次建库时 uid 恒为 null, 批量动作因此必须是 new_space。 */
export function defaultOutcome(item) {
  if (item.adjudication) return item.adjudication.outcome
  if (item.state !== 'unique') return null
  // adoptable 就是服务端对 SUGGESTION_NOT_ADOPTABLE 的同一判据 (adjudication.py:177),
  // 能用就别重推; 老包或漏字段时退回"有在册 uid 才可采纳"。
  const canAdopt = item.adoptable ?? !!item.suggested_space_uid
  if (canAdopt) return 'adopted_suggestion'
  return item.suggested_space_code ? 'new_space' : null
}

/** L4-SHOP-405a → L405a。楼层号即招商编号首位数字, 所以丢掉 `-SHOP-` 右侧的楼层 token。 */
export function splitPair(spaceCode) {
  const m = /^([BL])[1-5]-SHOP-(\d{3}[A-Za-z]?)$/.exec((spaceCode || '').trim())
  return m ? m[1] + m[2] : ''
}

export function validatePair(c, spaceCode, leasingCode) {
  if (!c || !c.space) return null
  const s = (spaceCode || '').trim()
  const l = (leasingCode || '').trim()
  if (!s || !l) return '空间编码与招商编号必填'
  if (!c.space.test(s)) return '空间编码格式不符（形如 L4-SHOP-405a）'
  if (!c.leasing.test(l)) return '招商编号格式不符（形如 L405a）'
  return null
}

/** 行模型 → PUT 请求体。四种 outcome 的必填/禁填矩阵逐格对齐 adjudication._bind。 */
export function buildRow(serial, outcome, form = {}) {
  if (!outcome) return { zone_serial: serial, outcome: null }
  const row = { zone_serial: serial, outcome }
  // cad_code 是留痕不是身份字段: _bind 对四种 outcome 都调 _cad(), 所以统一带上即可。
  const cad = (form.cad_code || '').trim()
  if (cad) row.cad_code = cad
  if (outcome === 'manual_code') {
    const uid = (form.space_uid || '').trim()
    if (uid) row.space_uid = uid   // 空 uid 交给服务端 422 UID_NOT_CLAIMABLE, 这里不假填
  } else if (outcome === 'new_space') {
    row.proposed_space_code = (form.space || '').trim()
    row.proposed_leasing_code = (form.leasing || '').trim()
  }
  // adopted_suggestion / not_on_plan 只带 zone_serial + outcome(+cad_code):
  // 多带 space_uid 或 proposal 会分别撞 ADOPTION_IS_SERVER_RESOLVED / NOT_ON_PLAN_TAKES_NO_CODE。
  return row
}

/** spec §3 组 2/3「从原文选一个」的候选来源。刻意只做纯文本拆分:
    图纸原文可能还是 NL 旧写法, 把 NL203 翻成 L203 是离线管线 rename_rule 的职责
    (scripts/shop_codes.py), 前端再抄一份前缀规则就成了第二定义点。
    所以这里只负责"让管理员看清有几个候选", 能不能一键填入由 Task 7 用
    splitPair() 判定 —— 它背后就是后端下发的那条契约。 */
export function cadTokens(item) {
  const seen = new Set()
  for (const t of (item.cad_text || '').split(/[/、,;；\s]+/)) {
    if (t.trim()) seen.add(t.trim())
  }
  return [...seen]
}
```

- [ ] **Step 4: 跑测试确认通过**

Run: `cd app/frontend; npx vitest run src/utils/codes.test.js`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add app/frontend/src/utils/codes.js app/frontend/src/utils/codes.test.js
git commit -m "feat(frontend): add adjudication row model and code contract helpers"
```

---

## Task 5: `stores/refresh.js` —— 一次刷新的会话状态

沿用 `stores/map.js` 的既有约定：`_reqSeq` 防迟到响应覆盖新状态、按 `err.code` 分错误分支而不是混进通用 error、`ui.ask()` 确认破坏性动作。CAS 用 `zone_view.refresh_version`，与服务端 `expected_version` 对应。

**Files:**
- Create: `app/frontend/src/stores/refresh.js`
- Test: `app/frontend/src/stores/refresh.test.js`

**Interfaces:**
- Consumes: Task 3 的 api 方法；Task 4 的 `buildRow`/`defaultOutcome`/`GROUPS`
- Produces store state `{ floor, items, revisions, revision, contract, status, dirty, refreshVersion, pendingSpaces, provenance, saving, error, svg, svgStatus, picked, zoneCount, _reqSeq }` 与 actions `setFloor`、`loadRevisions`、`upload(file)`、`open(revisionId)`、`close()`、`stage(serial, outcome, form)`、`stageAllDefaults(onlyGroup = null)`、`select(serial)`、`save()`、`confirm()`、`publish()`、`abandon()`；getters `grouped`、`undecidedCount`、`hasDirty`、`isEditable`、`adjudicatedOnServer`。Task 6/7/8 依赖这些名字。**整层批量与单组批量是同一个 action**（`stageAllDefaults('unique')` 只处理该组），不另设 `stageGroup` 同义名。`picked` 是底图与列表共用的唯一选中态（Task 6 emit、Task 7 高亮、Task 8 接线）。

- [ ] **Step 1: 写失败测试**

新建 `app/frontend/src/stores/refresh.test.js`：

```js
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { ApiError, api } from '@/api/client'
import { useUiStore } from '@/stores/ui'
import { useRefreshStore } from './refresh'

vi.mock('@/api/client', () => ({
  ApiError: class extends Error { constructor(s, p) { super(p?.message || 'x'); this.status = s; this.code = p?.detail?.code || p?.code } },
  api: { revisions: vi.fn(), revisionZones: vi.fn(), revisionBaseSvg: vi.fn(),
         putAdjudications: vi.fn(), confirmRevision: vi.fn(), publishRevision: vi.fn(),
         abandonRevision: vi.fn(), uploadRevisionPackage: vi.fn(), codeContract: vi.fn() },
}))
vi.mock('@/utils/codes', async () => {
  const real = await vi.importActual('@/utils/codes')
  return { ...real, loadCodeContract: vi.fn(async () => ({ space: null, leasing: null, suffixCase: 'lower' })) }
})

const zones = (items, over = {}) => ({
  revision_id: 'r1', floor: 'L2', status: 'uploaded', zone_count: items.length,
  adjudicated_count: 0, refresh_version: 5,
  provenance: { source_dxf: 'a.dxf', code_rule: 'L' }, pending_spaces: [], items, ...over,
})
const item = (over) => ({
  zone_serial: 'L2-ZONE-01', state: 'unique', cad_text: 'NL201', final: 'L201',
  suggested_space_code: 'L2-SHOP-201', suggested_space_uid: null, adjudication: null, ...over })

let r
beforeEach(() => {
  setActivePinia(createPinia())
  r = useRefreshStore()
  // open() 会把 base-svg 与 zones 并发拉; 默认的 vi.fn() 返回 undefined,
  // 对 undefined 调 .catch() 直接 TypeError, 每条 open 用例都会挂在同一处。
  api.revisionBaseSvg.mockResolvedValue('<svg xmlns="http://www.w3.org/2000/svg"/>')
  vi.spyOn(useUiStore(), 'ask').mockResolvedValue(true)
})
afterEach(() => vi.restoreAllMocks())

it('stages new_space (not adopted_suggestion) on a floor with no master data', async () => {
  api.revisionZones.mockResolvedValue(zones([item({})]))
  await r.open('r1')
  r.stageAllDefaults()
  expect(r.dirty['L2-ZONE-01'].outcome).toBe('new_space')
  expect(r.dirty['L2-ZONE-01'].form).toEqual({ space: 'L2-SHOP-201', leasing: 'L201' })
  expect(r.hasDirty).toBe(true)
})

it('stages adopted_suggestion when the code is already on the floor', async () => {
  api.revisionZones.mockResolvedValue(zones([item({ suggested_space_uid: 'u1' })]))
  await r.open('r1')
  r.stageAllDefaults()
  expect(r.dirty['L2-ZONE-01'].outcome).toBe('adopted_suggestion')
})

it('saves only dirty rows with the CAS version, then advances it', async () => {
  api.revisionZones.mockResolvedValue(zones([item({})]))
  await r.open('r1')
  r.stage('L2-ZONE-01', 'not_on_plan', {})
  api.putAdjudications.mockResolvedValue({ status: 'adjudicating', adjudicated_count: 1, refresh_version: 6 })
  await r.save()
  const [id, body] = api.putAdjudications.mock.calls[0]
  expect(id).toBe('r1')
  expect(body.expected_version).toBe(5)
  expect(body.adjudications).toEqual([{ zone_serial: 'L2-ZONE-01', outcome: 'not_on_plan' }])
  expect(r.refreshVersion).toBe(6)
  expect(r.hasDirty).toBe(false)
})

it('keeps the draft on a version conflict instead of clobbering it', async () => {
  api.revisionZones.mockResolvedValue(zones([item({})]))
  await r.open('r1')
  r.stage('L2-ZONE-01', 'not_on_plan', {})
  api.putAdjudications.mockRejectedValue(new ApiError(409, { detail: { code: 'VERSION_CONFLICT' } }))
  await r.save()
  expect(r.hasDirty).toBe(true)              // 未落库的暂存必须留着
  expect(r.error.code).toBe('VERSION_CONFLICT')
})

it('reloads the server view after a successful save', async () => {
  api.revisionZones.mockResolvedValue(zones([item({})]))
  await r.open('r1')
  r.stage('L2-ZONE-01', 'not_on_plan', {})
  api.putAdjudications.mockResolvedValue({ status: 'adjudicating', adjudicated_count: 1, refresh_version: 6 })
  api.revisionZones.mockResolvedValue(zones([item({ adjudication: { outcome: 'not_on_plan' } })]))
  await r.save()
  await vi.waitFor(() => expect(r.items[0].adjudication.outcome).toBe('not_on_plan'))
})

it('surfaces ADJUDICATION_INCOMPLETE with the server count instead of a generic error', async () => {
  // 一行已落库、一行未判: 客户端算出的未决数与服务端 details.adjudicated 必须一致,
  // 否则页面显示"还差 1 个"而点确认永远 409。
  api.revisionZones.mockResolvedValue(zones([
    item({}), item({ zone_serial: 'L2-ZONE-02', adjudication: { outcome: 'not_on_plan' } })]))
  await r.open('r1')
  api.confirmRevision.mockRejectedValue(new ApiError(409, {
    detail: { code: 'ADJUDICATION_INCOMPLETE', message: '还有分区未人工判定', details: { zone_count: 2, adjudicated: 1, missing: ['L2-ZONE-01'] } } }))
  await r.confirm()
  expect(r.error.code).toBe('ADJUDICATION_INCOMPLETE')
  expect(r.undecidedCount).toBe(1)
  expect(r.error.details.missing).toEqual(['L2-ZONE-01'])   // 能直接把那一行滚到眼前
  expect(r.status).toBe('uploaded')           // 没确认成功就不假装换态
})

it('shares one selection between the candidate map and the list', async () => {
  // spec §3 的"图上逐个点选"模式: 点图与点行必须落到同一个状态, 否则图能看不能联动。
  api.revisionZones.mockResolvedValue(zones([item({}), item({ zone_serial: 'L2-ZONE-02' })]))
  await r.open('r1')
  r.select('L2-ZONE-02')
  expect(r.picked).toBe('L2-ZONE-02')
  r.select('L2-ZONE-02')                      // 再点一次收起
  expect(r.picked).toBe('')
  expect(r.items).toHaveLength(2)             // 取消选中不得顺手清数据
})

it('lands on error instead of spinning when the package cannot be read', async () => {
  api.revisionZones.mockRejectedValue(new ApiError(409, { detail: { code: 'REFRESH_IN_PROGRESS' } }))
  await r.open('r1')
  expect(r.status).toBe('error')
  expect(r.error.code).toBe('REFRESH_IN_PROGRESS')
  expect(r.items).toEqual([])
})

it('publishes then drops the floor out of the editable window', async () => {
  api.revisionZones.mockResolvedValue(zones([item({})], { status: 'confirmed' }))
  await r.open('r1')
  api.publishRevision.mockResolvedValue({ status: 'published', is_current: true })
  await r.publish()
  expect(r.status).toBe('published')
  expect(r.isEditable).toBe(false)            // 已发布的包不可再写裁决
})

it('ignores a late zones response that lost the race', async () => {
  let resolveLate
  api.revisionZones.mockReturnValueOnce(new Promise((res) => { resolveLate = res }))
  const first = r.open('r1')
  api.revisionZones.mockResolvedValue(zones([item({ zone_serial: 'L2-ZONE-99' })], { revision_id: 'r2' }))
  await first
  r.revision = { revision_id: 'r1' }
  resolveLate(zones([item({ zone_serial: 'L2-ZONE-01' })], { revision_id: 'r1' }))
  await vi.waitFor(() => expect(r.items[0].zone_serial).toBe('L2-ZONE-99'))
})

it('abandons and closes', async () => {
  api.revisionZones.mockResolvedValue(zones([item({})]))
  await r.open('r1')
  api.abandonRevision.mockResolvedValue({ status: 'abandoned' })
  await r.abandon()
  expect(r.revision).toBeNull()
  expect(r.items).toEqual([])
})
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd app/frontend; npx vitest run src/stores/refresh.test.js`
Expected: FAIL with `Failed to resolve import "./refresh"`

- [ ] **Step 3: 写实现**

新建 `app/frontend/src/stores/refresh.js`：

```js
/* 底图刷新会话状态 (Plan 3 Task 5, spec §2/§3)。
   与 map store 同构的两条约定必须守住: 迟到响应不得覆盖新状态 (_reqSeq),
   以及按 err.code 分支而不是把业务码揉进通用 error —— ADJUDICATION_INCOMPLETE
   是"还有 3 个分区没判"的可执行提示, 显示成"加载失败"就废了。 */
import { defineStore } from 'pinia'
import { api } from '@/api/client'
import { buildRow, defaultOutcome, GROUPS, loadCodeContract } from '@/utils/codes'

const EMPTY = () => ({
  floor: 'L1', revisions: [], revision: null, items: [], pendingSpaces: [],
  provenance: {}, contract: null, status: 'idle', error: null, svg: '', svgStatus: 'idle',
  dirty: {}, refreshVersion: 0, saving: false, picked: '', zoneCount: 0,
  // _reqSeq 必须在这里声明: 未初始化时 ++undefined = NaN, 而 NaN !== NaN 恒真,
  // open() 里的过期响应判断会把每次加载都当"迟到"丢弃, 页面永远空着。
  // 沿用 stores/map.js:34 的写法。
  _reqSeq: 0,
})

export const useRefreshStore = defineStore('refresh', {
  state: EMPTY,
  getters: {
    isEditable: (s) => ['uploaded', 'adjudicating'].includes(s.status),
    hasDirty: (s) => Object.keys(s.dirty).length > 0,
    // 已判 = 服务端已落库的 + 本次暂存的; 未决数要含暂存, 否则 confirm 前显示 0 而服务端 409。
    undecidedCount: (s) => Math.max(0, s.items.length - s.adjudicatedOnServer - Object.keys(s.dirty).length),
    adjudicatedOnServer: (s) => s.items.filter((i) => i.adjudication).length,
    grouped: (s) => {
      const out = Object.fromEntries(GROUPS.map((g) => [g, []]))
      for (const it of s.items) out[GROUPS.includes(it.state) ? it.state : 'none'].push(it)
      return out
    },
  },
  actions: {
    async setFloor(floor) {
      if (this.floor === floor) return
      this.floor = floor
      await this.loadRevisions()
    },
    async loadRevisions() {
      try {
        const res = await api.revisions({ floor: this.floor })
        this.revisions = res.items
      } catch (e) { this.error = e }
    },
    async upload(file) {
      this.saving = true; this.error = null
      try {
        const rev = await api.uploadRevisionPackage(file)
        await this.open(rev.revision_id)
        await this.loadRevisions()
        return rev
      } catch (e) {
        // REFRESH_IN_PROGRESS 的 details 里带着那个在飞包的 id, 直接递进去比让管理员翻列表快。
        this.error = e
        return null
      } finally { this.saving = false }
    },
    async open(revisionId) {
      const seq = ++this._reqSeq
      this.status = 'loading'; this.error = null; this.dirty = {}; this.picked = ''
      this.contract = this.contract || await loadCodeContract()
      let z, svg
      try {
        [z, svg] = await Promise.all([
          api.revisionZones(revisionId),
          api.revisionBaseSvg(revisionId).catch(() => ''),   // 底图缺位不阻断裁决, 列表仍可用
        ])
      } catch (e) {
        // zones 拉不到就没有可裁决的行, 停在 loading 会转圈; 只有仍是最新请求才落错
        if (seq === this._reqSeq) { this.error = e; this.status = 'error' }
        return
      }
      if (seq !== this._reqSeq) return        // 迟到的包不得盖掉当前包
      this.revision = { revision_id: revisionId }
      this.items = z.items
      this.pendingSpaces = z.pending_spaces
      this.provenance = z.provenance
      this.status = z.status
      this.refreshVersion = z.refresh_version
      this.zoneCount = z.zone_count
      this.svg = svg
      this.svgStatus = svg ? 'ready' : 'error'
    },
    /** 底图点选与列表行点选共用一个状态 (spec §3「图上逐个点选」模式)。 */
    select(serial) { this.picked = this.picked === serial ? '' : serial },
    stage(serial, outcome, form) {
      this.dirty = { ...this.dirty, [serial]: { outcome, form: { ...form } } }
    },
    /** 只填还没判过的行; 已有裁决不动 (服务端已落库的判定优先于批量建议)。 */
    stageAllDefaults(onlyGroup = null) {
      for (const it of this.items) {
        if (it.adjudication || this.dirty[it.zone_serial]) continue
        if (onlyGroup && (GROUPS.includes(it.state) ? it.state : 'none') !== onlyGroup) continue
        const outcome = defaultOutcome(it)
        if (!outcome) continue
        this.stage(it.zone_serial, outcome, outcome === 'new_space'
          ? { space: it.suggested_space_code, leasing: it.final || '' } : {})
      }
    },
    async save() {
      if (!this.hasDirty) return true
      this.saving = true; this.error = null
      const rows = Object.entries(this.dirty).map(([serial, d]) => buildRow(serial, d.outcome, d.form))
      try {
        const res = await api.putAdjudications(this.revision.revision_id,
          { adjudications: rows, expected_version: this.refreshVersion || undefined })
        this.refreshVersion = res.refresh_version
        this.status = res.status
        this.dirty = {}
        await this.open(this.revision.revision_id)   // 用服务端回读覆盖乐观视图
        return true
      } catch (e) {
        this.error = e                 // 冲突/校验失败: 暂存留着让管理员改完再存
        return false
      } finally { this.saving = false }
    },
    async confirm() {
      this.saving = true; this.error = null
      try {
        const res = await api.confirmRevision(this.revision.revision_id,
          { expected_version: this.refreshVersion || undefined })
        this.status = res.status || 'confirmed'
        this.refreshVersion = res.refresh_version ?? this.refreshVersion
        await this.loadRevisions()
        return true
      } catch (e) { this.error = e; return false } finally { this.saving = false }
    },
    async publish() {
      if (!(await this.$ui_ask(`确认把 ${this.floor} 的这份底图设为生效版？线上工作台会立即换图。`))) return false
      this.saving = true; this.error = null
      try {
        const res = await api.publishRevision(this.revision.revision_id,
          { expected_version: this.refreshVersion || undefined })
        this.status = res.status || 'published'
        this.refreshVersion = res.refresh_version ?? this.refreshVersion
        await this.loadRevisions()
        return true
      } catch (e) { this.error = e; return false } finally { this.saving = false }
    },
    async abandon() {
      if (!(await this.$ui_ask('放弃本次刷新？已录入的裁决会丢，线上仍是生效版。'))) return false
      this.error = null
      try {
        await api.abandonRevision(this.revision.revision_id, {})
        Object.assign(this, EMPTY())
        await this.loadRevisions()
        return true
      } catch (e) { this.error = e; return false }
    },
    close() { Object.assign(this, EMPTY()) },
    async $ui_ask(msg) {
      const { useUiStore } = await import('@/stores/ui')
      return useUiStore().ask(msg)
    },
  },
})
```

- [ ] **Step 4: 跑测试确认通过**

Run: `cd app/frontend; npx vitest run src/stores/refresh.test.js`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add app/frontend/src/stores/refresh.js app/frontend/src/stores/refresh.test.js
git commit -m "feat(frontend): add refresh store with CAS-guarded adjudication staging"
```

---

## Task 6: `CandidateMap.vue` —— 按流水号点选的候选底图

**Files:**
- Create: `app/frontend/src/components/admin/CandidateMap.vue`
- Test: `app/frontend/src/components/admin/CandidateMap.test.js`

**Interfaces:**
- Consumes: 仅 props，**不读 store**（实现里只 import `vue` 与 `MdIconButton`）；调用方负责把 store 的 `svg` / `picked` / 由 `grouped` 压平出的 `states` 传进来
- Produces: props `{ svg: String, states: Object, picked: String }`（`zone_serial → 'unique'|'multi'|'outside'|'none'`）；emits `pick(zoneSerial)`。Task 8 负责把 `pick` 写回 `store.select()`、把 `store.picked` 传回来，完成图↔列表联动。

关键约束：**不复用 `MapCanvas.vue`**。工作台的 overlay 绑定按 `data-space-uid`（发布版才有），候选包里只有流水号 id，照搬会得到一张能看不能点的图。本组件只做"注入 + 命中 + 缩放"，不碰业务状态。

- [ ] **Step 1: 写失败测试**

```js
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import CandidateMap from './CandidateMap.vue'

const SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
  + '<g id="layer-zones">'
  + '<path id="L2-ZONE-01" d="M0 0 L10 0 L10 10 Z"/><path id="L2-ZONE-02" d="M20 0 L30 0 L30 10 Z"/>'
  + '</g></svg>'

let wrapper
beforeEach(() => { wrapper = mount(CandidateMap, { props: { svg: SVG, states: { 'L2-ZONE-01': 'none', 'L2-ZONE-02': 'multi' } } }) })
afterEach(() => wrapper.unmount())

it('mounts the candidate svg inline so zones stay clickable', () => {
  // 用 <img src> 注入会让分区不可点 —— 这是本组件存在的理由, 必须钉住。
  expect(wrapper.find('#L2-ZONE-01').exists()).toBe(true)
})

it('emits the zone serial on click', async () => {
  await wrapper.find('#L2-ZONE-02').trigger('click')
  expect(wrapper.emitted('pick')[0]).toEqual(['L2-ZONE-02'])
})

it('tags each zone with its adjudication group for coloring', () => {
  expect(wrapper.find('#L2-ZONE-01').attributes('data-refresh-state')).toBe('none')
  expect(wrapper.find('#L2-ZONE-02').attributes('data-refresh-state')).toBe('multi')
})

it('marks the picked zone without re-rendering the whole svg', async () => {
  // toggleAttribute 落下的是空值属性, 断言 toBe('1') 永远过不了; 按存在性断言。
  await wrapper.setProps({ picked: 'L2-ZONE-01' })
  expect(wrapper.find('#L2-ZONE-01').attributes('data-picked')).toBe('L2-ZONE-01')
  expect(wrapper.find('#L2-ZONE-02').attributes('data-picked')).toBeUndefined()
})

it('emits once per click even after the states change', async () => {
  // tint() 会随 states/picked 反复重跑; 若监听器绑在分区节点上就会累积,
  // 点一次 emit 多次。改成宿主上一个委托监听器, 这条就是它的回归。
  await wrapper.setProps({ states: { 'L2-ZONE-01': 'unique', 'L2-ZONE-02': 'multi' } })
  await wrapper.setProps({ states: { 'L2-ZONE-01': 'none', 'L2-ZONE-02': 'outside' } })
  await wrapper.find('#L2-ZONE-02').trigger('click')
  expect(wrapper.emitted('pick')).toHaveLength(1)
})

it('re-tints when the svg arrives after the states', async () => {
  // svg 与 zones 是两个并发请求, 到达顺序不确定; 只在一处打标会把后到那份的分区全染成未判。
  const w = mount(CandidateMap, { props: { svg: '', states: {} } })
  await w.setProps({ states: { 'L2-ZONE-01': 'outside' } })
  await w.setProps({ svg: SVG })
  expect(w.find('#L2-ZONE-01').attributes('data-refresh-state')).toBe('outside')
  w.unmount()
})

it('shows a pending overlay instead of an empty frame when svg is missing', () => {
  const w = mount(CandidateMap, { props: { svg: '', states: {} } })
  expect(w.text()).toContain('候选底图')
  w.unmount()
})
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd app/frontend; npx vitest run src/components/admin/CandidateMap.test.js`
Expected: FAIL with `Failed to resolve import "./CandidateMap.vue"`

- [ ] **Step 3: 写实现**

```vue
<script setup>
/* 候选底图预览 (Plan 3 Task 6)。分区 id 是管线流水号, 发布版才是 space-{uid},
   所以点选一律按 zone_serial, 不复用 MapCanvas。 */
import { nextTick, ref, watch } from 'vue'
import MdIconButton from '@/components/md/MdIconButton.vue'

const props = defineProps({
  svg: { type: String, default: '' },
  states: { type: Object, default: () => ({}) },
  picked: { type: String, default: '' },
})
const emit = defineEmits(['pick'])

const host = ref(null)
const scale = ref(1)

// 是不是可裁决分区, 看它在不在 states 里 —— states 由 Task 8 从 store.grouped 构造,
// 覆盖包内每一个分区。不在这里重抄一份 `[A-Z]\d-ZONE-\d+` 字面量:
// 那是管线 ZONE_ID_RX 的形状, 抄过来就成了第二定义点。
function isZone(id) { return !!id && Object.prototype.hasOwnProperty.call(props.states, id) }

/** 注入后统一打标记: 状态色与选中态都走属性 + CSS, 不写行内样式。
    svg 与 states 是并发到达的两个请求, 谁先到都得重跑一次, 否则后到的那份染不上色。 */
function tint() {
  const root = host.value
  if (!root) return
  for (const el of root.querySelectorAll('[id]')) {
    if (!isZone(el.id)) continue
    el.setAttribute('data-refresh-state', props.states[el.id] || 'pending')
    if (el.id === props.picked) el.setAttribute('data-picked', el.id)
    else el.removeAttribute('data-picked')
    el.style.pointerEvents = 'auto'          // 背景层默认 none, 分区必须自己开命中
  }
}

/** 宿主上一个委托监听器: tint() 会反复重跑, 绑在分区节点上会累积成
    "点一次 emit 多次"; 而且 v-html 重建节点后旧监听器也会全丢。 */
function onClick(ev) {
  const el = ev.target?.closest?.('[id]')
  if (el && isZone(el.id)) emit('pick', el.id)
}

// 整段 svg 原样注入, 不能剥根标签: 浏览器只在碰到 <svg> 时才建 SVG 命名空间,
// 剥掉后 <g>/<path> 会被当成未知 HTML 元素, 图根本不渲染（viewBox 也没了）。
// 同理不用 DOMParser + appendChild: 那条路会丢 <style> 与命名空间。
watch(() => [props.svg, props.states, props.picked], () => nextTick(tint), { deep: true })
</script>

<template>
  <div class="cand">
    <div class="cand__bar">
      <span class="type-label-sm">候选底图</span>
      <MdIconButton name="zoom_out" label="缩小" @click="scale = Math.max(0.5, scale - 0.25)" />
      <MdIconButton name="zoom_in" label="放大" @click="scale = Math.min(4, scale + 0.25)" />
    </div>
    <div v-if="!svg" class="cand__empty type-label-sm">候选底图不可得，请改用右侧列表裁决</div>
    <div v-else ref="host" class="cand__canvas" :style="{ zoom: scale }" v-html="svg" @click="onClick" />
  </div>
</template>

<style scoped>
.cand { display: flex; flex-direction: column; gap: 8px; min-height: 0; }
.cand__bar { display: flex; align-items: center; gap: 4px; color: var(--md-on-surface-variant); }
.cand__empty { padding: 32px; text-align: center; border: 1px dashed var(--md-outline); border-radius: var(--shape-md); }
.cand__canvas { flex: 1; min-height: 0; overflow: auto; }
/* 分组色沿用五个业务状态"色+形+字"三重编码里的色。token 名是 `--st-*-fill`（浅底）而**不是**
   `--st-*-bg`（后者不存在，填错不会报错、只会静默无色）。未判用 unconfigured 灰而不是
   把整块置透, 免得看着像禁用。 */
.cand__canvas :deep([data-refresh-state="unique"]) { fill: var(--st-completed-fill); }
.cand__canvas :deep([data-refresh-state="multi"]),
.cand__canvas :deep([data-refresh-state="outside"]) { fill: var(--st-warning-fill); }
.cand__canvas :deep([data-refresh-state="none"]) { fill: var(--st-unconfigured); }
.cand__canvas :deep([data-refresh-state="pending"]) { fill: var(--st-na); }
.cand__canvas :deep([data-picked]) { stroke: var(--md-primary); stroke-width: 3; }
@media (prefers-reduced-motion: reduce) { .cand__canvas { transition: none; } }
</style>
```

> 以上 CSS 里的 `--st-*-fill` / `--st-na` / `--md-primary` 均为 `src/styles/tokens.css` 已定义变量（本次写计划时逐个核过），**不要新造色值**，也不要把 `-fill` 写成 `-bg`。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd app/frontend; npx vitest run src/components/admin/CandidateMap.test.js`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add app/frontend/src/components/admin/CandidateMap.vue app/frontend/src/components/admin/CandidateMap.test.js
git commit -m "feat(frontend): add candidate base-map preview with zone-serial picking"
```

---

## Task 7: `ZoneWorkbench.vue` —— 四组队列与行内编号编辑

**Files:**
- Create: `app/frontend/src/components/admin/ZoneWorkbench.vue`
- Test: `app/frontend/src/components/admin/ZoneWorkbench.test.js`

**Interfaces:**
- Consumes: store `grouped`、`dirty`、`items`、`isEditable`、`contract`、`picked`、`select()`、`stage()`、`stageAllDefaults(group)`、`pendingSpaces`；Task 4 的 `defaultOutcome`/`GROUP_LABEL`/`GROUPS`/`validatePair`/`splitPair`/`cadTokens`
- Produces: props `{ }` 直接读 store（与 `DetailPanel.vue` 现有风格一致）；不对外 emit —— 图↔列表联动走 `store.picked` 这个单一状态，Task 8 不需要在本组件与 `CandidateMap` 之间搬事件。

- [ ] **Step 1: 写失败测试**

```js
import { beforeEach, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { api } from '@/api/client'
import ZoneWorkbench from './ZoneWorkbench.vue'
import { useRefreshStore } from '@/stores/refresh'

vi.mock('@/api/client', () => ({ api: {
  revisionZones: vi.fn(), revisionBaseSvg: vi.fn(), putAdjudications: vi.fn(),
  codeContract: vi.fn(), confirmRevision: vi.fn(), publishRevision: vi.fn(),
  revisions: vi.fn(), abandonRevision: vi.fn(), uploadRevisionPackage: vi.fn(),
  space: vi.fn(), patchSpace: vi.fn(),          // archivePending 要这两个
}}) })

const VIEW = {
  revision_id: 'r1', floor: 'L2', status: 'uploaded', zone_count: 4, adjudicated_count: 1,
  refresh_version: 5, provenance: { code_rule: 'L', source_dxf: 'a.dxf' }, pending_spaces: [],
  items: [
    { zone_serial: 'L2-ZONE-01', state: 'unique', final: 'L201', suggested_space_code: 'L2-SHOP-201', suggested_space_uid: null, adjudication: null, cad_text: 'NL201' },
    { zone_serial: 'L2-ZONE-02', state: 'unique', final: 'L202', suggested_space_code: 'L2-SHOP-202', suggested_space_uid: 'u2', adjudication: null, cad_text: 'NL202' },
    { zone_serial: 'L2-ZONE-03', state: 'multi', final: '', suggested_space_code: '', suggested_space_uid: null, adjudication: null, cad_text: 'NL203 / NL204' },
    { zone_serial: 'L2-ZONE-04', state: 'none', final: '', suggested_space_code: '', suggested_space_uid: null, adjudication: { outcome: 'not_on_plan' }, cad_text: '' },
  ],
}

let store, wrapper
beforeEach(async () => {
  setActivePinia(createPinia())
  api.codeContract.mockResolvedValue({ space_code: '^(B[1-3]|L[1-5])-SHOP-\\d{3}[A-Za-z]?$', leasing_code: '^[BL]\\d{3}[A-Za-z]?$', suffix_case: 'lower' })
  api.revisionZones.mockResolvedValue(VIEW)
  api.revisionBaseSvg.mockResolvedValue('<svg/>')
  store = useRefreshStore()
  await store.open('r1')
  wrapper = mount(ZoneWorkbench)
  await flushPromises()
})

it('renders the four spec §3 groups and drops empty ones', () => {
  const heads = wrapper.findAll('.zw__group h4').map((h) => h.text())
  expect(heads).toHaveLength(3)                       // none 组只有一行且已判, 仍显示
  expect(heads.join('|')).toContain('编号文字在分区内')
  expect(heads.join('|')).toContain('分区内有多个编号文字')
})

it('labels the first row new_space and the second adopted_suggestion', () => {
  // 同一 state=unique 却是两种裁决, 差别只在本层有没有在册铺位 —— 本页最反直觉处
  expect(wrapper.find('[data-serial="L2-ZONE-01"]').attributes('data-suggested-outcome')).toBe('new_space')
  expect(wrapper.find('[data-serial="L2-ZONE-02"]').attributes('data-suggested-outcome')).toBe('adopted_suggestion')
})

it('shows the already-saved judgement and never as a pending input', () => {
  const row = wrapper.find('[data-serial="L2-ZONE-04"]')
  expect(row.attributes('data-outcome')).toBe('not_on_plan')
  expect(row.text()).toContain('非租区')
})

it('batch-stages only rows that are undecided', async () => {
  await wrapper.find('[data-act="stage-unique"]').trigger('click')
  expect(Object.keys(store.dirty).sort()).toEqual(['L2-ZONE-01', 'L2-ZONE-02'])
  expect(store.dirty['L2-ZONE-04']).toBeUndefined()   // 服务端已判的不得被批量覆盖
})

it('validates the typed pair before staging and refuses an illegal code', async () => {
  await wrapper.find('[data-serial="L2-ZONE-03"]').find('[data-act="manual"]').trigger('click')
  const space = wrapper.find('[data-serial="L2-ZONE-03"] [data-field="space"]')
  await space.setValue('L2-SHOP-405-A')
  expect(wrapper.find('[data-serial="L2-ZONE-03"] .zw__err').text()).toContain('空间编码')
  expect(store.dirty['L2-ZONE-03']).toBeUndefined()
  await space.setValue('L2-SHOP-405a')
  await wrapper.find('[data-serial="L2-ZONE-03"] [data-field="leasing"]').setValue('L405a')
  await wrapper.find('[data-serial="L2-ZONE-03"] [data-act="apply"]').trigger('click')
  expect(store.dirty['L2-ZONE-03'].outcome).toBe('new_space')
})

it('flags code_drift so the admin sees a renumber, not a silent swap', async () => {
  api.revisionZones.mockResolvedValue({ ...VIEW, items: [{ ...VIEW.items[0], code_drift: true,
    previous_binding: { space_uid: 'uX', space_code: 'L2-SHOP-199' } }] })
  await store.open('r1')
  const w2 = mount(ZoneWorkbench)
  await flushPromises()
  expect(w2.find('[data-serial="L2-ZONE-01"]').text()).toContain('改号')
  w2.unmount()
})

it('follows the map selection and drives it back', async () => {
  // 图→列表: store.picked 一变, 对应行必须标上选中态。
  store.select('L2-ZONE-03')
  await flushPromises()
  expect(wrapper.find('[data-serial="L2-ZONE-03"]').attributes('data-picked')).toBe('1')
  expect(wrapper.find('[data-serial="L2-ZONE-01"]').attributes('data-picked')).toBeUndefined()
  // 列表→图: 点行反向写 store, 两侧共用一个状态而不是各自维护一份。
  await wrapper.find('[data-serial="L2-ZONE-01"]').trigger('click')
  expect(store.picked).toBe('L2-ZONE-01')
})

it('gives manual_code a claimable uid instead of hiding the outcome', async () => {
  // _bind 要求 manual_code 带可认领的 space_uid; 页面给不出就等于这个结果永远选不了。
  await wrapper.find('[data-serial="L2-ZONE-02"]').find('[data-act="claim"]').trigger('click')
  await wrapper.find('[data-serial="L2-ZONE-02"]').find('[data-act="apply"]').trigger('click')
  expect(store.dirty['L2-ZONE-02'].outcome).toBe('manual_code')
  expect(store.dirty['L2-ZONE-02'].form.space_uid).toBe('u2')
})

it('archives an unmapped space with its version, fetched first', async () => {
  // pending_spaces 不带 version, 而 SpacePatch.version 是必填 int。
  api.revisionZones.mockResolvedValue({ ...VIEW, pending_spaces: [
    { space_uid: 'u9', space_code: 'L2-SHOP-199', leasing_code: 'L199', svg_element_id: 'L2-ZONE-77' }] })
  await store.open('r1')
  const w3 = mount(ZoneWorkbench)
  await flushPromises()
  api.space.mockResolvedValue({ space_uid: 'u9', version: 7 })
  api.patchSpace.mockResolvedValue({ space_uid: 'u9', status: 'archived', version: 8 })
  await w3.find('[data-pending="u9"] [data-act="archive"]').trigger('click')
  await flushPromises()
  expect(api.space).toHaveBeenCalledWith('u9')
  expect(api.patchSpace).toHaveBeenCalledWith('u9', { status: 'archived', version: 7 })
  expect(api.revisionZones).toHaveBeenCalledTimes(3)   // 归档后重读 zone_view
  w3.unmount()
})
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd app/frontend; npx vitest run src/components/admin/ZoneWorkbench.test.js`
Expected: FAIL `Failed to resolve import "./ZoneWorkbench.vue"`

- [ ] **Step 3: 写实现**

组件要点（完整实现按此结构写，每个分区一行，`data-serial` 定位）：

```vue
<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { useRefreshStore } from '@/stores/refresh'
import { cadTokens, defaultOutcome, GROUP_LABEL, GROUPS, validatePair } from '@/utils/codes'
import MdButton from '@/components/md/MdButton.vue'
import MdTextField from '@/components/md/MdTextField.vue'
import MdSelect from '@/components/md/MdSelect.vue'

const OUTCOME_OPTS = [
  { value: 'new_space', label: '新建铺位' },
  { value: 'adopted_suggestion', label: '采纳建议' },
  { value: 'manual_code', label: '归属在册铺位' },
  { value: 'not_on_plan', label: '非租区' },
]
const store = useRefreshStore()
const open = ref({})          // zone_serial -> { outcome, space, leasing, space_uid, error }

// space_uid 必须一起带. _bind 对 manual_code 要一个可认领的 uid (226-238),
// 不填就等于这个 outcome 在页面上永远选不了 —— 四个结果只剩下三个。
function formOf(it) {
  const staged = store.dirty[it.zone_serial]
  if (staged) return { space: '', leasing: '', space_uid: '', error: '', ...staged.form, outcome: staged.outcome }
  const a = it.adjudication
  if (a) return { outcome: a.outcome, space: a.proposed_space_code || '', leasing: a.proposed_leasing_code || '',
                  space_uid: a.space_uid || '', error: '' }
  const d = defaultOutcome(it)
  const isNew = d === 'new_space'
  return { outcome: d,
           space: isNew ? (it.suggested_space_code || '') : '',
           leasing: isNew ? (it.final || '') : '',
           space_uid: it.suggested_space_uid || '', error: '' }
}
function set(zone_serial, patch) { open.value[zone_serial] = { ...formOf(find(zone_serial)), ...patch } }
function find(zone_serial) { return store.items.find((i) => i.zone_serial === zone_serial) }
function apply(it) {
  const f = open.value[it.zone_serial] || formOf(it)
  if (!f.outcome) return
  const err = f.outcome === 'new_space' ? validatePair(store.contract, f.space, f.leasing) : ''
  if (err) { set(it.zone_serial, { error: err }); return }
  store.stage(it.zone_serial, f.outcome, { space: f.space, leasing: f.leasing, space_uid: f.space_uid })
}
/** spec §3 组 2/3「从原文选一个」。token 本身已经能拼出合法编号对就直接填入;
    拼不出就只当参照显示。刻意不提 "NL" 这个前缀: 把旧写法翻成新写法是
    离线管线 rename_rule 的职责, 前端一旦写死这个前缀就成了第二定义点。 */
function pickToken(it, token) {
  const floor = store.floor || ''
  const space = `${floor}-SHOP-${token.replace(/^[BL]/, '')}`    // L203a → L2-SHOP-203a
  if (!floor || validatePair(store.contract, space, token) !== null) return
  set(it.zone_serial, { outcome: 'new_space', space, leasing: token })
}
const sections = computed(() => GROUPS
  .map((g) => ({ group: g, label: GROUP_LABEL[g], rows: store.grouped[g] }))
  .filter((s) => s.rows.length))

// 图↔列表联动: 点中分区时把对应行滚进视野, 否则 L4 这 27 行选完根本看不见该改哪行。
watch(() => store.picked, (serial) => {
  if (!serial) return
  nextTick(() => document.querySelector(`[data-serial="${serial}"]`)?.scrollIntoView({ block: 'center', behavior: 'smooth' }))
})
</script>
```

归档动作的真实调用（写入实现时逐字照搬）：

```js
// pending_spaces 只有 {space_uid, space_code, leasing_code, svg_element_id}, 没有 version;
// 而 SpacePatch.version 是必填 int (routers/spaces.py:41), 少了它直接 422。
// 所以先读一次拿 version, 再写。status 属于主数据三字段, 服务端会拿
// shop_structure 资源锁, 被别人占着时 409 得原样透出来而不是静默失败。
async function archivePending(uid) {
  const sp = await api.space(uid)
  try {
    await api.patchSpace(uid, { status: 'archived', version: sp.version })
    await store.open(store.revision.revision_id)   // 重读 zone_view, pending_spaces 会短一条
  } catch (e) { store.error = e }           // VERSION_CONFLICT / RESOURCE_LOCKED 都走既有错误条
}
```

模板要点，逐条对应测试：
- 每个 `sections` 项渲染 `<section class="zw__group"><h4>{{ label }}</h4>` + 行。
- 行根元素带 `:data-serial="it.zone_serial"`、`:data-outcome="formOf(it).outcome"`、`:data-suggested-outcome="defaultOutcome(it)"`；`store.picked === it.zone_serial` 时加 `data-picked="1"` 并给它一个描边样式（与 CandidateMap 的 `--md-primary` 同色）。
- 行本体点击调 `store.select(it.zone_serial)` —— 列表→图的同一根线。
- `it.code_drift` 为真时行内加 `改号` 徽标并显示 `previous_binding.space_code` → `suggested_space_code`。
- `not_on_plan` 行显示文本「非租区」，不显示输入框。
- 组头按钮 `<MdButton data-act="stage-unique" @click="store.stageAllDefaults('unique')">批量采纳本组</MdButton>`。
- 每行 `[data-act="manual"]` 切 outcome 为 `new_space` 并展开两个 `MdTextField`（`data-field="space"` / `data-field="leasing"`），`[data-act="apply"]` 调 `apply(it)`。
- 切为 `manual_code` 用 `[data-act="claim"]`（默认值取 `it.suggested_space_uid`），并渲染 `[data-field="space-uid"]` 的 `MdSelect`，候选 = 本层在册铺位 + `store.pendingSpaces`（把"库中有、图上无"认领回来，这是 §3.2 的正解）。
- `state` 为 `multi`/`outside` 的行渲染 `[data-act="use-cad"]` 小片，数据源 `cadTokens(it)`，点击调 `pickToken(it, token)`；不可填入的 token 置灰仅作参照。
- 校验错误渲染在 `<p class="zw__err">`。
- 未落图队列 `store.pendingSpaces` 单独一段，每行根元素带 `:data-pending="p.space_uid"`，给「归档」（`[data-act="archive"]` → `archivePending`）与「图纸漏画」（`[data-act="missing"]` → 提示中止 confirm）两个动作 —— 对应 spec §3.2「不自动 archive，管理员显式选」。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd app/frontend; npx vitest run src/components/admin/ZoneWorkbench.test.js`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add app/frontend/src/components/admin/ZoneWorkbench.vue app/frontend/src/components/admin/ZoneWorkbench.test.js
git commit -m "feat(frontend): add zone adjudication workbench with four-group queue"
```

---

## Task 8: `RefreshPanel.vue` 与 AdminView 第 6 个 Tab

**Files:**
- Create: `app/frontend/src/components/admin/RefreshPanel.vue`
- Create: `app/frontend/src/components/admin/RefreshPanel.test.js`
- Modify: `app/frontend/src/views/AdminView.vue:25-31`（tabs 数组）+ 模板对应 pane + `onMounted` 加载分支

**Interfaces:**
- Consumes: store 全部；`FLOORS`（`utils/states.js`）
- Produces: Tab 值 `'refresh'`，标签「底图刷新」，图标 `map`；它也是图↔列表唯一接线点（`@pick="store.select"` + `:picked="store.picked"`）。

- [ ] **Step 1: 写失败测试（AdminView 的 Tab 断言）**

在 `app/frontend/src/views/AdminView.test.js` 追加：

```js
it('offers the base-map refresh tab that spec §3 puts on admin console', () => {
  const tabs = wrapper.findAllComponents(MdTabs)[0]
  const items = tabs.props('items')
  expect(items.map((t) => t.value)).toContain('refresh')
  expect(items.find((t) => t.value === 'refresh').label).toBe('底图刷新')
  // 六个 Tab 是 spec §3 写死的位置; 少一个说明合并时丢了 pane
  expect(items).toHaveLength(6)
})
```

新建 `RefreshPanel.test.js`：断言「选层后调 `api.revisions({floor})`」「点未决包进入裁决（store.open 被调用）」「REFRESH_IN_PROGRESS 时给出可点进在飞包的提示」。

```js
import { beforeEach, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { api } from '@/api/client'
import RefreshPanel from './RefreshPanel.vue'
import { useRefreshStore } from '@/stores/refresh'

vi.mock('@/api/client', () => ({ api: {
  revisions: vi.fn(), uploadRevisionPackage: vi.fn(), codeContract: vi.fn(),
  revisionZones: vi.fn(), revisionBaseSvg: vi.fn(),
}}))
// 联动用例需要直接 emit, 所以真组件而不是 stub。
import CandidateMap from './CandidateMap.vue'

beforeEach(() => {
  setActivePinia(createPinia())
  api.revisions.mockResolvedValue({ items: [{ revision_id: 'r1', floor: 'L2', status: 'adjudicating', zone_count: 22, decided_count: 7, is_current: false }] })
})

it('loads this floor’s revisions on mount', async () => {
  const w = mount(RefreshPanel)
  await flushPromises()
  expect(api.revisions).toHaveBeenCalledWith(expect.objectContaining({ floor: 'L2' }))
  expect(w.text()).toContain('r1')
  w.unmount()
})

it('offers only undecided packages for adjudication', async () => {
  const w = mount(RefreshPanel)
  await flushPromises()
  expect(w.find('[data-rev="r1"]').find('[data-act="open"]').exists()).toBe(true)
  w.unmount()
})

it('wires map clicks back into the shared selection state', async () => {
  // 这根线断掉的症状是"底图能看不能选": CandidateMap emit 了但没人接。
  api.revisionZones.mockResolvedValue({
    revision_id: 'r1', floor: 'L2', status: 'uploaded', zone_count: 1, adjudicated_count: 0,
    refresh_version: 3, provenance: {}, pending_spaces: [],
    items: [{ zone_serial: 'L2-ZONE-01', state: 'unique', cad_text: 'L201', final: 'L201',
              suggested_space_code: 'L2-SHOP-201', suggested_space_uid: null, adjudication: null }],
  })
  api.revisionBaseSvg.mockResolvedValue('<svg xmlns="http://www.w3.org/2000/svg"><path id="L2-ZONE-01"/></svg>')
  const store = useRefreshStore()
  const w = mount(RefreshPanel)
  await flushPromises()
  await store.open('r1')          // 没进入包时面板根本不渲染底图
  await flushPromises()
  w.findComponent(CandidateMap).vm.$emit('pick', 'L2-ZONE-01')
  expect(store.picked).toBe('L2-ZONE-01')
  expect(w.findComponent(CandidateMap).props('picked')).toBe('L2-ZONE-01')
  w.unmount()
})
```

> 默认层取 `auth.default_floor || 'L1'`；测试里若默认层不是 L2，则先 `store.setFloor('L2')` 再断言。

- [ ] **Step 2: 跑测试确认失败**

Run: `cd app/frontend; npx vitest run src/views/AdminView.test.js src/components/admin/RefreshPanel.test.js`
Expected: FAIL（Tab 数组只有 5 项 / 组件不存在）

- [ ] **Step 3: 写实现**

`AdminView.vue` 的 tabs 数组追加第 6 项，并加对应 pane：

```js
const tabs = [
  { value: 'users', label: '用户管理', icon: 'group' },
  { value: 'audit', label: '审计日志', icon: 'audit' },
  { value: 'visibility', label: '字段可见性', icon: 'visibility' },
  { value: 'signoff', label: '推荐值转签', icon: 'gavel' },
  { value: 'catalog', label: '条件 / 矩阵', icon: 'database' },
  { value: 'refresh', label: '底图刷新', icon: 'map' },
]
```

`RefreshPanel.vue` 结构：楼层 `MdSelect`（来源 `FLOORS`）→ 上传区（沿用 `ImportExportView.vue` 的 dropzone 交互，限 `.zip`）→ 包列表（状态徽标 + 已判/总数 + `进入裁决` / `放弃`）→ 选中包后渲染 `CandidateMap` + `ZoneWorkbench` 双栏 + 底部 `保存裁决` / `确认` / `发布` 三键（分别绑 `store.save/confirm/publish`，`isEditable` 为假时禁用前两者）。`error.code === 'REFRESH_IN_PROGRESS'` 时把 `details.revision_id` 渲染成可点链接。

图↔列表联动就在这一层接上（Task 6 只 emit，Task 7 只读 store，两者不直接通信）：

```js
// states 从 store.grouped 压平, CandidateMap 靠它认分区兼底色。
const states = computed(() => Object.fromEntries(
  Object.entries(store.grouped).flatMap(([g, rows]) => rows.map((it) => [it.zone_serial, g]))))
```

```vue
<CandidateMap :svg="store.svg" :states="states" :picked="store.picked" @pick="store.select" />
<ZoneWorkbench />
```

`store.open()` 后若 `store.status === 'error'`，整块裁决面替换成错误条（带 `store.error.code` 与重试按钮），不得同屏出现空列表与"加载失败"。

- [ ] **Step 4: 跑前端全量确认无回归**

Run: `cd app/frontend; npx vitest run`
Expected: 全部 PASS（基线 104 passed，本计划新增用例只增不减）

- [ ] **Step 5: 提交**

```bash
git add app/frontend/src/components/admin/RefreshPanel.vue app/frontend/src/components/admin/RefreshPanel.test.js app/frontend/src/views/AdminView.vue app/frontend/src/views/AdminView.test.js
git commit -m "feat(frontend): wire base-map refresh tab into the admin console"
```

---

## Task 9: 文档对账与收尾验收

**Files:**
- Modify: `docs/superpowers/specs/2026-11-22-plan-refresh-shop-code-adjudication-design.md`（§3.1 第 1 条）
- Modify: `购物中心开业筹备期空间数字化管理平台_店铺区域MVP_产品开发文档_v1.0.md`（§7.2 刷新流程补一段界面说明）

- [ ] **Step 1: 修 spec 与已裁定口径冲突的一处**

spec §3.1 第 1 条现在写「后缀规则（拆铺用 A/B）」，与 2026-12-06 用户裁定（一律小写）矛盾，改为「后缀规则（拆铺用小写 a/b，输成大写在保存时自动折叠）」。

- [ ] **Step 2: 跑三套闸**

```bash
cd app/backend; python -m pytest -q
cd app/frontend; npx vitest run
python scripts/test_code_rules.py; echo "exit=$LASTEXITCODE"
python scripts/test_l1_regression.py --no-run; echo "exit=$LASTEXITCODE"
```
Expected: 后端 ≥434 passed / 6 skipped；前端全绿；两条脚本 exit=0（L4 的 `NL411-1` 仍应被判红，那是图纸本身形态，不放宽过滤器）。

- [ ] **Step 3: 手工端到端一次（用户在场时）**

```bash
python scripts/run_level.py --level L2 --dry-run          # 产 output/_drift/L2/
python scripts/revision_manifest.py -l L2 --sandbox output/_drift/L2 --dxf <2F图> --packaged-by <你>
```
在管理界面「底图刷新」上传 `output/_drift/L2_refresh.zip` → 批量采纳 → 补 `none`/`multi` 行 → 保存 → 确认 → 发布，然后切到工作台看 L2 是否出图。

- [ ] **Step 4: 提交**

```bash
git add docs/superpowers/specs/2026-11-22-plan-refresh-shop-code-adjudication-design.md 购物中心开业筹备期空间数字化管理平台_店铺区域MVP_产品开发文档_v1.0.md
git commit -m "docs(spec): align split-parcel suffix casing with the 2026-12-06 ruling"
```

---

## 验收清单（评审者按此逐条打分）

- [ ] L2~L4 能从"无 Space 行"走到"工作台出图"，全程不碰数据库、不跑脚本。
- [ ] 底图与列表共用一个选中态：点分区能高亮行，点行能高亮分区（Task 5 `picked`/`select`、Task 6 emit、Task 7 回写、Task 8 接线）。
- [ ] 四种 outcome 在页面上都真能提交：`manual_code` 拿得到可认领的 `space_uid`，不会只剩三种。
- [ ] 批量动作对没有在册铺位的层落 `new_space`，对有的层落 `adopted_suggestion`；两者不会互换（Task 4/5/7 各钉了一条）。
- [ ] 任何 `PUT /adjudications` 都带 `expected_version`；版本冲突时暂存不丢。
- [ ] 点选走 `zone_serial`，页面代码里不出现 `space-` 前缀 id 假设。
- [ ] 前端不存在第二条编号正则字面量（包括 `[A-Z]\d-ZONE-\d+` 这种分区 id 形状）。
- [ ] 归档未落图铺位时带 `version`（先读 `api.space`），不靠 422 反推。
- [ ] 已发布的 revision 不可再写裁决；`abandoned` 不影响线上生效版。
- [ ] 「库中有、图上无」不自动归档，管理员显式选择。
