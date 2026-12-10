"""serial↔uid 人工裁决的读写与分区视图 (spec §1 决策 1 / §3 / §3.2)。

除 Task 10 的 bootstrap（转录平台上线前已由人确认的既有事实）之外, 铺位身份只能从这里进入
系统: 本模块是 `space_adjudications` 的唯一 ORM 写入者, 也是"刷新流程不做任何几何自动匹配"
这条红线的执行处。服务函数不 commit —— 事务边界留在路由层, 与本仓库其它 router 一致。

四条取舍 (`_bind` 的必填/禁填矩阵与 `apply_adjudications` 的结构都源自这里):

1. `adopted_suggestion` 的 uid 由服务端按建议 `space_code` 解析 (大小写不敏感 → 本层 active
   Space → uid); 请求里出现 `space_uid` 直接 422 ADOPTION_IS_SERVER_RESOLVED。允许客户端塞 uid
   就等于开一条"名义采纳、实际改身份"的旁路; 建议必须落在已有主数据行上, 保证"建议"不能凭空造
   身份 (spec 决策 1)。库里无对应铺位则采纳失败并提示改走"新建铺位" —— 那正是 L2–L5 首次建库实况。
2. 整批校验通过后才落库: 校验与写入分两个循环, 任何 422/409 抛出时 ORM 一行未动。半途失败会留下
   "部分已判、部分未判"的表, 而 Task 8 的零悬挂闸只比行数与分区数, 会把半成品误读成"判完了"。
3. CAS 用 `plan_refresh:{floor}` 资源位, 与 Task 6 上传同一个: 锁在读校验之前取, 两个管理员同判
   一层时后提交者拿 VERSION_CONFLICT 而非静默覆盖。主数据改号走 `shop_structure` (不同锁), 该竞态
   留给 Task 8 confirm 闸与 Task 9 发布闸兜底 —— 裁决可以错, 发布不能错。
4. `outcome=None` 是显式撤销, 不在本次请求里的 serial 保持原状: 引导式沿走廊 (§3.1) 要反复改判同一
   分区, "整表覆盖"会静默清掉并发页面上他人的判定, "只增不删"又让改判无处可去。
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import releases
from .audit import snapshot, write_audit
from .code_contract import norm_code, valid_leasing_code, valid_space_code
from .collaboration import (advance_project_resource, finish_shop_mutations, initialize_shop,
                           lock_project_resource, publish_event, publish_shop_change,
                           reserve_shops, resource_version)
from .common import bump_version
from .models import FloorBaseline, PlanRevision, Space, SpaceAdjudication
from .release_build import ZoneIdentity        # 只借数据结构, 不在此调用构建器
from .revision_package import (PackageError, RefreshPackage, load_package, parse_suggestions,
                               zone_serials)

OUTCOMES = ("adopted_suggestion", "manual_code", "new_space", "not_on_plan")
EDITABLE_STATES = ("uploaded", "adjudicating")
MAX_CAD_CODE = 64                                      # 与 SpaceAdjudication.cad_code 长度一致


def _err(http_status: int, code: str, message: str, **details):
    raise HTTPException(http_status, detail={"code": code, "message": message, "details": details})


def package_of(rev: PlanRevision) -> RefreshPackage:
    """重读落盘包。内容寻址 ⇒ 同字节必同 id, 对不上就说明文件被动过。"""
    try:
        data = Path(rev.package_path).read_bytes()
    except OSError as exc:
        _err(409, "PACKAGE_LOST", "刷新包落盘文件不可读，请重新上传同一份包",
             package_path=rev.package_path, error=type(exc).__name__)
    try:                                   # 落盘字节事后损坏/被非包内容污染: load_package 抛 PackageError,
        pkg = load_package(data)           # 读写面只接 409/422 (spec §7.2), 不泄 500 ⇒ 归为 PACKAGE_DRIFT。
    except PackageError as exc:
        _err(409, "PACKAGE_DRIFT", "落盘包内容已损坏或不可解析，请重新上传同一份包",
             revision_id=rev.revision_id, cause=exc.code)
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


def _project_code_index(db: Session, project_id: str) -> dict[str, str]:
    """全项目 active 铺位的 `space_code`(小写) → uid。confirm 的撞号查重必须用这个而非
    逐层的 `_code_index`: `uq_space_code_active` 是 `(project_id, space_code, status)` 全项目
    唯一 (与 `create_space` / `code_change` 同口径), 只看本层会绕过应用层校验、在 flush 时撞 DB
    唯一约束泄 500。
    """
    rows = db.execute(select(func.lower(Space.space_code), Space.space_uid).where(
        Space.project_id == project_id, Space.status == "active")).all()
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
        # 先 strip 再 norm_code: 末位字母后若还跟着空格, _SUFFIX_RE 就捕不到而要漏折叠。
        psc = norm_code((raw.get("proposed_space_code") or "").strip())
        plc = norm_code((raw.get("proposed_leasing_code") or "").strip())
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
    # 先删光本次触及的旧行、一次 flush, 再插入全部新行。逐分区"删一条插一条"会在中途撞
    # uq_adj_uid: 合法对调 A→uid1,B→uid2 ⇒ A→uid2,B→uid1 时, 插 A→uid2 那刻旧 B→uid2 仍在库里。
    for serial, _built in prepared:
        old = claims.get(serial)
        if old is not None:
            db.delete(old)
    db.flush()                                     # 删除先全部落库, 同 uid 的新行才不会被唯一约束撞掉
    written = retracted = 0
    for serial, built in prepared:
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
    codes = _project_code_index(db, user.project_id)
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
            # 重折叠一次: 口径切换前落库的裁决行里可能存的是大写编号,
            # 不折叠就会把大写直接带进下面的 Space 写入与发布版 SVG 属性。
            proposals[serial] = (norm_code(adj.proposed_space_code or ""),
                                 norm_code(adj.proposed_leasing_code or ""))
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
        if hit is not None:                       # 全项目同名 active 铺位占用: 认领不释放编号 (取舍 3),
            _err(409, "CODE_EXISTS", "该编号已被一个在册铺位占用",   # 不分是否参与本次认领一律拒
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
