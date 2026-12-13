# 平面图刷新后的店铺编号确认与主数据变更流程 · 设计

## 背景与依据

- 权威需求：[购物中心开业筹备期空间数字化管理平台_店铺区域MVP_产品开发文档_v1.0.md](file:///d:/Codex/ChoukaiManager/购物中心开业筹备期空间数字化管理平台_店铺区域MVP_产品开发文档_v1.0.md) §4.1 / §6.3 / §7.2 / §7.3 / §8。
- 触发事实：2026-11-22 底图显示文字改为白名单且清单为空（PRD §7.2 第 1 条），**底图不再携带任何 CAD 文字**，因此"店铺编号从图上一眼读出来"这条隐含前提消失，编号的确权必须由平台侧的显式流程承担。
- 现状缺陷（已核实，非推测）：
  - [dxf_to_svg.py#L197-L202](file:///d:/Codex/ChoukaiManager/scripts/dxf_to_svg.py#L197-L202) 按"北→南、同排西→东"排序生成 `L1-ZONE-NN`，**插入一个分区会使其后所有序号整体位移**；PRD §6.3 承诺的"永久冻结外键"在实现上并不成立。
  - [build_release_svg.py#L157](file:///d:/Codex/ChoukaiManager/app/backend/scripts/build_release_svg.py#L157) 仅以该字符串做 registry↔SVG join。分区数变化会响亮失败，但**等数换号会让编号/uid/面积静默挂到错误的多边形上且全部校验闸通过**。
  - [seed.py#L136-L139](file:///d:/Codex/ChoukaiManager/app/backend/seed/seed.py#L136-L139) 仅在 `Space.count() == 0` 时插数据并断言恰好 97；`space_registry.json` 只在种子时写一次。**除 `--reset`（会毁掉业务状态）外不存在任何更新路径。**
  - [excelio.py#L174-L176](file:///d:/Codex/ChoukaiManager/app/backend/app/excelio.py#L174-L176) 导入只更新不新建，且 join 键是可变的 `space_code`。
  - 多楼层被三处硬编码挡死：[readiness.py#L22](file:///d:/Codex/ChoukaiManager/app/backend/app/readiness.py#L22)、[mapstate.py#L105](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/mapstate.py#L105)、[seed.py#L139](file:///d:/Codex/ChoukaiManager/app/backend/seed/seed.py#L139)。
  - "刷新完成前维持原状"今天成立**只是巧合**：release SVG 是单个可变文件，只有人重跑构建才会变；没有"当前生效版本"的记录，也没有回滚目标。

本设计不授权实现，仅确立目标决策与切分。

## 已由用户确认的决策

1. **几何身份 100% 人工裁决**：平台不执行任何自动几何匹配。`shop_codes.match()` 的自动编号建议可以显示，但**永不作为身份依据**；每个多边形都进入待标记队列。
2. **管线留在平台外**：管理员本机跑 `run_level.py --dry-run`，上传 `output/_drift/{楼层}/` 刷新包（实测单层约 2.3 MB）。平台不装 `ezdxf`，docker-compose 保持 db/api/proxy 三服务。源 DXF（单层 11.7–71.4 MB，`CADFiles/` 已 gitignore）**不上传**，仅 sha256 进清单。
3. **发布版元素 id 由 uid 派生**：`id = "space-{space_uid}"`；`L1-ZONE-NN` 降级为 `data-zone-serial` 标签。
4. **待确认包只锁刷新流程自身**：业务读写全部照常，线上仍是上一已发布版；登录弹窗只做提醒与跳转。
5. **图上有/库中无、库中有/图上无，均由管理员显式裁决**，平台不自动新建、不自动 archive。
6. **楼层范围 = L1 + L2 + L3 + L4 + L5 + B1（220 分区）**；L6 排除（实测 18 个分区全部无编号文字、合计仅 733.4 ㎡，非租区形态）。
7. **顺时针编号规则**（主入口旁铺位为起点）做成"引导式沿走廊走"的半自动填充，结果仍是提案，管理员可逐处改；本层走向存为配置。
8. **本轮只做红线图基准版 + 几何快照 + 调改差异自动列出**；发起方与成本归属台账作为紧随其后的独立工包。
9. **拆铺不做自动化**，由管理员在裁决页人工指定；子序号形态 = 「本铺编号数字部分 + 小写字母」（`140` 拆为 `140a` / `140b`）。该形态与现行三处校验冲突，取舍见 §1.2。
10. **不做旧数据迁移**：含 B1/L1 在内的全部楼层主数据，由用户在确认发布后通过「导出 → 填写 → 导入」全量重新提供。由此导入主键改 uid 一事需要提前告知用户（见 §6）。
11. **L5 的 16 个无编号分区沿用决策 7 的沿走廊走填充**，无专门编号规则。

## 1. 身份模型

唯一身份 = `space_uid`（UUID，首次建铺生成，永不变更）。

| 载体 | 内容 | 说明 |
| --- | --- | --- |
| 发布版 SVG `id` | `space-{space_uid}` | 发布构建时写入，由 uid 派生 |
| 发布版 SVG `data-zone-serial` | `L1-ZONE-07` | 管线流水号，给人看，不参与任何 join |
| 发布版 SVG `<title>` | `L1-ZONE-07 · 136.4㎡` | 改用 serial（PRD §7.2 第 3 条"仅保留图形流水号"语义不变） |
| `spaces.svg_element_id` | 当前生效版的 serial | **退出 join**，只读留痕 |

新表 `space_adjudications`（承载人工裁决结果，绑定关系的唯一真相）：

`revision_id` / `zone_serial` / `space_uid`(FK) / `cad_code`(图纸原文留痕) / `outcome`(adopted-suggestion / manual-code / new-space / not-on-plan) / `adjudicated_by` / `adjudicated_at`。

管线产出的几何**不再携带任何平台身份**，身份完全是平台侧的决定。`build_release_svg.py` 按流水号 join 的那段作废，改按 `zone_serial → space_uid` 取裁决结果。等数换号导致的静默错配在结构上不可表达。

### 1.1 红线图基准与调改快照

业务口径：商业、设计、工程、设计院共同确定一版商场红线图（通常是报外审版施工图）作为最初底图，此后相对该底图的修改统称**商业调改**，成本按发起方归口。基准几何必须挂在 `space_uid` 上才站得住——挂在流水号上会随图纸改版错位，这正是决策 3 的直接收益。

- `floor_baselines(floor, revision_id, confirmed_by, confirmed_at, note)`：每层**唯一**基准版。一经指定不可改指向，只能"另立基准"并写原因入审计。
- 各 revision 几何**永久留存**（决策来自 §2 的不可变包），因此任一版本中任一 uid 的多边形都可取回。
- 调改差异**自动列出**：同一 uid 在基准版与当前版的多边形比对，写入新表 `space_adjustments`，产出 `change_type` 候选 = 边界移动 / 面积增减 / 新增 / 取消，并给 `area_delta_m2`。拆分与合铺**复用现有** [`SpaceLineage`](file:///d:/Codex/ChoukaiManager/app/backend/app/models.py#L65-L73)，不新造关系表。
- `space_adjustments.initiated_by`（商业/设计/工程/其他）、`cost_bearer`、`change_order_no` 三个字段本轮**建表但不录入、不展示**，留给下一工包回填。
- 面积三口径：`area_m2` = 业务台账（权威，§7.5）；`area_drawn_m2` = 当前版多边形；基准版面积 = 第三个值，用于算 `area_delta_m2`。

### 1.2 拆铺子序号形态（已确认，但三处校验与它冲突）

业务规则：拆铺**不自动化**。当本铺的前后邻铺编号已定时，在**本铺编号的数字部分后加小写字母**区分。例：某铺 `140`（邻铺 `142`）拆为两间后编为 `140a` 与 `140b`，对应库内招商编号 `L140a` / `L140b`。与 RULE-CODE-01 相容：数字部分不变、只变字母段，历史可追溯。

实测三处与这个写法冲突，**不解决则管理员在裁决页的人工输入直接被拒**：

| 位置 | 现行规则 | 输入 `L140a` 的结果 |
| --- | --- | --- |
| [routers/spaces.py#L26](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/spaces.py#L26) `LEASING_RE` | `^[BL]\d{3}[A-Z]?$`（区分大小写） | **422 拒**，只收大写 |
| [shop_codes.py#L133](file:///d:/Codex/ChoukaiManager/scripts/shop_codes.py#L133) `CODE_RX` | `RULE["rx"]` 以 `re.I` 编译 | **可解析**（大小写都吃），但看下一行 |
| [shop_codes.py#L163-L167](file:///d:/Codex/ChoukaiManager/scripts/shop_codes.py#L163-L167) `norm_code` | `f"{RULE['head']}{数字}{后缀.upper()}"` | 映射表里折叠成大写 `NL-140A`，[space_code 随之](file:///d:/Codex/ChoukaiManager/scripts/shop_codes.py#L320-L321) 成 `L1-SHOP-140A` |
| [build_release_svg.py#L39-L40](file:///d:/Codex/ChoukaiManager/app/backend/scripts/build_release_svg.py#L39-L40) | 复制了 backend 那两条正则 | 发布闸同样只认大写后缀 |

本设计的取舍：以业务实际写法为准——**放宽平台侧两条正则（`routers/spaces.py` 与发布构建那份）为同时接受大小写字母后缀**，输入按原样存储、不做大小写折叠；为防 `L140a` 与历史值 `L140A` 变成同一铺位两条 active 记录，**`space_code` 唯一性改为大小写不敏感比对**。管线侧 `norm_code` 的大写折叠**不改**：自决策 1 与决策 3 起，包内编号文字只是 `cad_code` 留痕，编号与身份一律来自裁决表，管线产出的 code 不再进任何 join。PRD §6.3「拆铺子序号不采纳」需同步改写为「采纳字母后缀形态（大小写均合法），不采纳 `-1` 数字后缀」。已有大写后缀历史值（如 `L101A`）继续合法且不批量改写。内部 `space_code`（`L1-SHOP-01A`）的 `[A-Z]?` 也要一并放宽为 `[A-Za-z]?`，否则小写后缀铺位的内部编码过不了发布闸。

### 1.3 后缀大小写口径修订（2026-12-05 / 12-06 用户裁定，覆盖本文 §1.2 的三条取舍）

§1.2 当时签的是「管线侧 `norm_code` 的大写折叠不改」、「输入按原样存储、不做大小写折叠」与「已有大写后缀历史值（如 `L101A`）继续合法且不批量改写」。2026-12-05 业务重申拆铺写法为 `LXXXa/b/c` 后，用户裁定**贯彻小写**；2026-12-06 进一步明确小写要**延伸到平台输入边界**，本文那三句作废：

- `scripts/shop_codes.py::norm_code` 的 `.upper()` 改为 `.lower()`。注意不是改成"按原样保留"—— CAD 文字同层大小写混用（`NL101a` 与 `NL-101A` 并存），保留原样会让 `shop_codes.py` 第 316 行按精确字符串计数的 `Counter(r["final"])` 重复号检查失明；折叠到小写同时满足业务写法与查重成立。
- 同步改为小写折叠的还有：`scripts/build_space_registry.py` 自备的 `norm_code`、`app/backend/seed/seed.py::normalize_l1` / `normalize_b1`。后者还必须把解析侧从 `^NL-?` 放宽为 `^(?:NL|L)-?`，否则 L1 切 "L" 规则后 `data/L1_spaces.csv` 里就是 `L101a`，`normalize_l1` 当场 ValueError，连 conftest 建库都跑不起来（半迁移 round-trip 坑）。
- 格式闸同步：`scripts/check_level_output.py` 的 `{level}-SHOP-\d+[A-Z]?` 放宽为 `[A-Za-z]?`（与 `code_contract.SPACE_CODE_RE` 同 pattern），并补一条大小写不敏感唯一性检查；`test_code_rules.py` 的全规则 round-trip 总查从 `^\d+[A-Z]?$` **收紧**为 `^\d+[a-z]?$`，让闸本身保证小写。
- **存量迁移**：L1 的 4 条 `L101A/L101B/L134A/L134B` 连同 `space_code` 一并转小写，`app/backend/data/space_registry.json` 同步。业务状态挂在 `space_uid` 上，不靠 code  Join，因此迁移不断链。
- **L2~L5 不手写迁移，直接重导管线**（2026-12-06）：这四层库里零 Space 行，存量全在 `data/{L2..L5}_*.csv` 与 `output/shop_codes/**`，所以用 `run_level.py --from codes` 重跑即可。实测 L4 的 `L4-SHOP-405A/405B` 折叠为 `405a/405b`，四层几何逐字节不变。
- **平台输入边界也折叠**（2026-12-06 用户裁定，推翻 §1.2 的「输入按原样存储、不做大小写折叠」）：大小写仍然都收，但写库前一律过 `code_contract.norm_code` 折成小写。覆盖的四个写入点：`routers/spaces.py::create_space` / `::code_change`、`adjudication.py` 的 `new_space` 录入与 confirm 读回、`excelio.py` 的导入 join。先 strip 再 norm：末位字母后还跟着空白时 `_SUFFIX_RE` 会捕不到。`code_contract.py` 的模块 docstring 已同步改写，原句「平台不改写管理员输入的写法」已作废。
- **不变的部分**：两条正则保持 `[A-Za-z]?`，历史大写行仍可读可改；`space_code` 查重仍走 `func.lower` 大小写不敏感（写入侧虽已恒为小写，库里存量不一定是）；`release_build.py` 只做校验不做折叠，以免改动产物字节。管理员手输 `L401A` 现在**会**被改写成 `L401a`。
- **半迁移窗口靠 `excelio` 两侧同步**：`space_code` 是导入唯一的 join 键且从不在可写字段清单里，所以库里转小写后，旧写法（大写）的手工表会被大小写敏感的字典查找静默判为“空间编码不存在”——不报错、只丢行。预检与执行两处 dict 必须一起改，只改一侧会得到“预检过、执行时反而匹配不上”的新 bug。

## 2. 刷新包与 revision 生命周期

包内容沿用 `run_level.py --dry-run` 沙箱（已自包含）：`{楼层}_base.svg`、`convert_report.json`、`zones_mapping.csv`、`mapping/{楼层}_shop_mapping.csv`（含人工修改列）、`mapping/{楼层}_spaces.csv`、`mapping/{楼层}_base_coded.svg`、`mapping/shop_codes_preview.html`、`1_probe.txt … 5_drift.txt`。新增 `revision.json`：源 DXF 文件名 + sha256 + 出图日期 + 跑管线的人 + 包内各文件 hash。

落盘 `DATA_DIR/revisions/{楼层}/{revision_id}/`。依据 [docker-compose.yml#L37-L40](file:///d:/Codex/ChoukaiManager/docker-compose.yml#L37-L40)，`DATA_DIR` 即 `api_data` 具名 volume；`.dockerignore` 已排除 `app/backend/data`，不会被烤进镜像。

> **备份覆盖修正（全分支终审）**：先前此处断言「`choukai-backup.service` 已覆盖 [整卷]，零新增基建」经代码核对为**误**。`create_bundle` 只快照 `database.dump` + 每层**当前生效指针**所指产物，`upload_bundle` restic 的是这个 bundle 目录，**不含整卷 `revisions/`**。灾后恢复因此能复原线上底图，但 `superseded` 版本（§5 取舍 2 的回滚通道，`PUBLISHABLE_STATES` 含 `superseded`）的 `package.zip`/旧产物不在快照内——发布经 `package_of` 读旧包字节，整卷丢失后回滚会撞 `PACKAGE_LOST`。把「回滚宇宙」纳入备份是 DR 工包的决策（restic 整卷 `api_data`，或把每个 `{published,superseded}` 包并入 bundle），需先定历史保留策略并做真机 restic 演练；§8 工作包 1–8 未含此工包，**列为已识别的待办缺口，不在本 Plan 里臆测实现**。

**不可变产物 + 指针**：`revisions/` 下包一经上传永不修改；`floor_release_pointers(floor, revision_id, published_at)` 记录当前生效版。`/api/map/svg/{floor}` 按指针读文件，不再拼固定文件名。

`revision_id` **取包内全部文件规范化内容的 sha256 前 16 位**：内容寻址使不可变性自证（改一个字节就换 id），且重复上传天然幂等。

状态机（作用域**单层**；批量 = 多个独立单层 revision，不做跨层原子性）：

```
uploaded → adjudicating → confirmed → published → superseded
                ↓ 放弃/作废 → abandoned（不影响已发布版）
```

- `uploaded`：包内 hash 实算一致；`convert_report.json` 的 `data-source` 与 DXF 文件名一致。
- `adjudicating`：线上仍是上一版，所有人读写如常（决策 4）。
- `confirmed`：包内**每个多边形都有裁决**（零悬挂）+ 编号过 §6.3 正则 + 本层无重复号 + 每个 uid 至多被一个 serial 认领。
- `published`：发布构建全闸通过，指针前移。
- 同一层同时只允许一个非终态 revision，复用现有 `ProjectResource`（`{floor}_refresh`）乐观锁，不新造锁机制。

**包去重闸**：上传时把包内 `{楼层}_base.svg` 的 `layer-zones` 里每个分区的多边形 path **规范化（坐标保留 3 位小数、环起点与绕向统一）后逐个取 hash，构成一个集合**与当前生效版的集合比对；两集合完全相等则拒收（"本包与生效版几何一致，无需确认"）。几何取自 base SVG 而非 `zones_mapping.csv` —— 实测该表只有 [`svg_element_id / space_code(待填) / area_m2 / cx_m / cy_m / source_layer` 六列](file:///d:/Codex/ChoukaiManager/scripts/dxf_to_svg.py#L313-L318)，不含任何 path。这是包级去重、只判"整层几何有没有任何变化"，不做单铺位之间的配对，因此不是坐标匹配，不违反决策 1。

## 3. 确认页面与编号裁决

入口 = [AdminView.vue](file:///d:/Codex/ChoukaiManager/app/frontend/src/views/AdminView.vue#L25-L31) 第 6 个 Tab「底图刷新」（现有 users/audit/visibility/signoff/catalog），与 §2 权限表"总控 Admin：导入；空间维护；编号变更审批"对齐。登录弹窗只提醒、只跳转，**不作唯一入口**，否则形成"只有被弹窗那个人能救场"的单点。

现离线核对页是**只读**的（改要回 Excel 重跑脚本），故本页是新增能力而非搬运。左侧渲染候选底图（缩放/点选），右侧按 [shop_codes 现成的未配状态](file:///d:/Codex/ChoukaiManager/scripts/shop_codes.py#L212-L244) 分组，沿用其名称：

| 组 | 页面动作 |
| --- | --- |
| 编号文字在分区内（建议唯一） | 采纳建议 / 改号 / 指定归属到已有铺位 |
| 分区内有 N 个编号文字 | 从原文选一个，或手填 |
| 编号文字在分区外 X m | 同上，标黄提示存疑 |
| 未找到编号文字 | 手填，或"这是新铺位" |

两种模式（对应用户方案第 3 条）：**图上逐个点选标记** / **按登记规则批量采纳建议后局部调整**。规则入口**只允许选 `CODE_RULES` 已登记名，不提供自由正则**——`rename_rule()` 的 alternation 与位数假设是 round-trip 安全的前提。

### 3.1 引导式沿走廊走（顺时针编号）

1. 管理员点起点铺位（主入口旁那间），设起始号（如 101）、步长 1、后缀规则（拆铺用 A/B）。
2. 平台按**形心欧氏距离**高亮最近的 3 个未编号分区（距离仅用于决定"先给管理员看哪三个"，不写进任何裁决结果），管理员点一个 → 自动填下一个号 → 循环。
3. 每步都由人点击（符合决策 1），但工作量从"打 220 个字"降到"点 220 下"，且顺序天然跟随动线。
4. 本层走向（起点 uid、方向、起始号、步长）存 `floor_numbering_rules`，下次刷新提示"沿用本层既定走向"，**只作建议，不作身份依据**。

明确不做"贪心最近邻一次性生成全层编号"：环形动线（本层中间是共享中庭 void）+ 内排铺位 + 底部独立区域会让角度排序与贪心链在复杂处跳错，而**跳错的编号比没编号更坏**。L4 的 5 个"分区内有 2 个编号文字"正是这类位置。

### 3.2 两种边界情况的裁决

- 图上有、库中无 → 管理员点"新建铺位"，平台生成 uid，`space_code`/`leasing_code` 必填并过 §6.3 正则；节点与条件**默认不继承**（沿用 §4.1 现写法）。
- 库中有、图上无 → **不自动 archive**。挂入"本层有库内铺位未落图"队列，管理员显式选：archive（`status=archived` + 血缘）/ 或判定"图纸漏画"并中止本次 `confirmed`。

## 4. 主数据补录与下游重算

- 页面填：`PATCH /api/spaces/{uid}` + [`assert_master_data_write`](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/spaces.py#L142) 已把 `space_code`/`area_m2`/`business_format` 锁到 admin，无需改。
- 导出填表导回：两处要改。① 导入主键由 `space_code` 改为 `space_uid`，`space_code` 降级为显示列（否则改一次号，先前导出的工作簿全部失效）；② 允许新建行，但**新建只能来自 §3.2 的裁决入口**，Excel 不得旁路人工判定直接建铺。
- **确认发布后的收尾动作**：对受影响铺位重算面积并回写 `data-area-m2`。面积是"业态 + 面积段"查表主键，跨段为阶跃（实测轻餐铺 136.4 ㎡ 落 `(100,150]` 给水 DN40，挪至 152 ㎡ 跳 `(150,300]` DN50）；漏掉表现为工程条件静默沿用上一档标准值。跨段铺位列入"需重算条件实例"清单。

## 5. 校验闸与硬编码解除

新增/替换的闸：

1. `revision.json` hash 与包内文件实算一致；`data-source` 与 DXF 文件名一致。
2. `confirmed` 前置：分区数 == 裁决数（零悬挂）；uid 无重复分配；**每个 uid 至多被一个 serial 认领**（防重复认领，代替坐标匹配）。
3. 发布构建：`data-space-uid` 非空且与 id 派生一致；保留 `element_budget`/`size_budget`/`text_whitelist` 等现有闸。
4. 逐铺 `area_drawn_m2` 与 `area_m2` 对账 ±5%（§7.5）。
5. 发布写审计 `source=pipeline`，记 `revision_id`。

| 位置 | 现状 | 改为 |
| --- | --- | --- |
| [readiness.py#L22](file:///d:/Codex/ChoukaiManager/app/backend/app/readiness.py#L22) | `!= 97` / `{L1,B1}` 否则拒绝起服务 | 与当前生效版指针集合比对，不写死数 |
| [mapstate.py#L105](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/mapstate.py#L105) | `floor not in ("L1","B1")` → 404 | 查 `floor_release_pointers` |
| [seed.py#L136-L139](file:///d:/Codex/ChoukaiManager/app/backend/seed/seed.py#L136-L139) | `count==0` 才插 + `assert 97` | 种子只留图层/模板/检查点/条件目录/规格矩阵/账号；空间数据一律走 revision |
| 前端 FLOORS 列表 | 仅 L1/B1 | 放开到 6 层 |
| [run_level.py#L98](file:///d:/Codex/ChoukaiManager/scripts/run_level.py#L98) | `--dxf` 一次一层 | **保持**（沙箱按层各一份是正确的）；批量编排在平台侧 |

## 6. 楼层范围与首次建库

实测各层现状（`data/{楼层}_shop_mapping.csv`）：

| 层 | 分区 | 已有编号 | 待人工裁决 | 待裁决性质 | 面积合计 ㎡ |
| --- | --- | --- | --- | --- | --- |
| L1 | 42 | 42 | 0 | — | 7,091.0 |
| L2 | 37 | 35 | 2 | 分区内有 2 个编号文字 | 6,331.4 |
| L3 | 37 | 36 | 1 | 分区内有 2 个编号文字 | 6,707.0 |
| L4 | 27 | 20 | 7 | 5 个多编号 + 2 个图上无字 | 8,580.6 |
| L5 | 22 | 6 | **16** | 16 个图上根本没有编号文字 | 3,741.3 |
| B1 | 55 | 55 | 2 | 编号文字在分区外 1.1 / 1.4 m | 10,810.2 |
| L6 | 18 | 0 | 18 | 全部图上无字 | **733.4** |

合计目标范围 **220 分区**。其中 **28 项**是现有离线管线已标记的"必须现场判断"项（自动建议为空、或一个分区里有多个编号文字、或编号落在分区外）；其余 **192 项**有唯一自动建议，管理员做的是**确认**而非填写。但按决策 1，**220 项全部要过一遍人工裁决**，192 项只是过得快。PRD §7.1 记载的缺口"L3 1 区、L4 7 区、L5 16 区"与实测逐字吻合，说明缺口源于图纸本身没写字，不是数据坏了。

**首次把 L2–L5 建库与后续刷新是同一条路径**：上传该层第一个刷新包 → 人工裁决全部分区 → confirmed → published → 该 revision 自动成为该层基准版。不需要为"建库"另做一套机制。

**主数据来源（已确认）**：不做旧数据迁移。六层首次发布后，包括 B1/L1 在内的全部主数据由用户通过导出→填写→导入全量重新提供。

一个必须提前告知用户的后果：导出/导入主键由 `space_code` 改为 `space_uid`（§4），因此**导出模板会新增一个 uid 列且成为必填**，用户现有以 `space_code` 为键的工作簿不能直接复用，需先跑一次新版导出拿带 uid 的模板。旧 `space_code` 键工作簿在兼容期内仍可用，但新铺无 code 可用，首次全量重供必须走 uid 模板。

下面三项曾标为"必须提前打招呼"，本轮已全部拿到裁决：

- L2–L5 建库后 `business_format` 全空，按 §5.1 前端会一次出现 123 个 **UNCONFIGURED 浅灰斜纹**铺位，工程条件也不生成（§4.15）。这是正确行为，不是 bug。**裁决：接受，主数据由用户全量重供（决策 10）。**
- L5 的 16 个、以及任何"图上无字"分区，自动建议为空，**§3.1 的引导式沿走廊走是唯一可行入口**，不是优化项。**裁决：确认沿用，无专门规则（决策 11）。**
- 拆铺子序号形态。**裁决：采纳小写字母后缀（决策 9）；但三处正则与 `normalize_code` 需按 §1.2 放宽，否则 L4 那 5 个"分区内有 2 个编号文字"在裁决页无处可填。**

## 7. 测试计划（TDD，先写失败测试）

1. **静默错配回归**：构造 serial 重排但分区数相同的两个包，断言发布后每个 uid 的几何与裁决前一致。这条正是现在会静默错配的场景，必须先红。
2. **状态机**：uploaded 不切指针；confirmed 要求零悬挂；abandoned 不影响线上；并发第二包被 `{floor}_refresh` 资源锁拒。
3. **包去重闸**：同几何二次上传被拒收。
4. **人工判定完整性**：漏一个多边形 → confirmed 失败；一个 uid 被两个 serial 认领 → 失败。
5. **基准与调改**：基准版指定后不可改指向；几何一致时不得生成调改候选（防空台账）；拆分/合铺走 `SpaceLineage` 而非新表。
6. **主数据**：新建铺位不继承节点与条件；未落图铺位不自动 archive；导入主键改 uid 后旧 `space_code` 工作簿在兼容期内仍可导。
7. **拆铺子序号**（§1.2）：`L140a` / `L140b` 在裁决页、`POST /api/spaces`、`code-change` 三个入口均被接受；`normalize_code` 不再把字母后缀改写为连字符；已有大写后缀 `L101A` 与连字符历史值读取不变；拆后两铺 `space_code` 唯一性仍成立。
8. **面积重算**：跨面积段铺位发布后条件实例标准值已换档。
9. **引导式编号**：起点 + 步长 + 方向生成序列正确；候选只给最近 3 个；改号后不污染后续序列。
10. **端到端首次建库**：L2–L5 上传→裁决→发布→基准版自动成立；`/api/map/svg/{floor}` 元素 id 全为 `space-{uid}`、serial 在 `data-zone-serial`。
11. **全量重供**：六层空库 → 首次发布 → 新版导出带 uid 模板 → 填写回导 → 主数据完整；用旧 `space_code` 键工作簿导入时得到可读错误而非静默丢行。
12. **回归**：L1 逐字节基线在 id 改写后重排基线（需用户授权，同 2026-11-22 白名单那次）。

## 8. 工作包切分（每片可独立验收）

1. `revision.json` 清单 + 包上传校验（管线侧只加清单，不动逻辑）
2. `space_adjudications` / `floor_release_pointers` / `floor_baselines` 三表 + 迁移 + readiness/seed 硬编码解除
3. **基准版与调改差异快照**（只依赖不可变 revision，不依赖页面）
4. 发布构建改按裁决表注入 + id 由 uid 派生 + 闸改造（含 L1 重基线）
5. 确认页面（点选 / 批量两种模式 + 四种未配状态 + 新建与未落图裁决 + 引导式沿走廊走）
6. 主数据补录：导入主键改 uid + 未落图队列 + 面积与条件实例重算接线
7. 登录提醒（只读 pending 状态）+ 单层/批量刷新编排
8. 六层首次建库 + 全量主数据重供与业务验收（含 §1.2 的 code 校验放宽；前置：台账面积来源与基准版权限落点）

## 9. 本轮明确不做

- 平台侧 CAD 解析（不装 `ezdxf`，不加第 4 个服务）。
- 任何自动几何身份匹配（含 `ANCHOR_TOL_M` / `TOL_POS` 的沿用）。
- 调改发起方与成本归属的录入、统计与报表（下一工包）。
- 源 DXF 原件入库。
- 拆铺的自动识别与自动编号（仅放宽 code 校验以支持人工输入，见 §1.2）。
- 旧主数据到新模型的迁移脚本（改为全量重供，见决策 10）。
- L6 建库。
- 跨楼层原子发布。

## 10. 已裁决与待签事项

**本轮已裁决（用户 2026-11-22）**：拆铺子序号形态（→ 决策 9 与 §1.2）；主数据路线（→ 决策 10 与 §6）；L5 编号规则（→ 决策 11）。

尚待其他方：

| 事项 | 阻塞点 | 需要谁 |
| --- | --- | --- |
| `L140a` 小写后缀收编进 PRD §6.3（连带三处正则放宽） | 工作包 5 裁决页上线前必须关闭，否则人工输入被拒 | 业务（已定口径）+ 平台 |
| 台账面积来源与提供日期（§7.5 现为【待签】） | 面积三口径对账无法闭环 | 招商 / TC |
| 基准版由谁指定、另立基准的审批人 | `floor_baselines` 权限落点 | Admin 治理 |
| L6 定性（非租区）是否写进 PRD | 范围表述一致性 | 业务 |
| 全量重供的数据准备完成时间 | 工作包 8 验收 | 业务 |
