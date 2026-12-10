"""数据模型（PRD §4 + 附录 C）。

通用约定 DATA-05：核心业务表含 project_id / version（乐观锁）/ created_at / updated_at / updated_by。
日期 DATE、时间 TIMESTAMPTZ（SQLite 开发态以 UTC ISO 存储，业务时区 Asia/Shanghai 在计算层处理）。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (JSON, BigInteger, Boolean, Date, DateTime, ForeignKey, Integer,
                        Numeric, String, Text, UniqueConstraint)
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from .db import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class CommonMixin:
    @declared_attr.directive
    def __mapper_args__(cls):
        # Every ORM UPDATE/DELETE includes the originally loaded version in SQL.
        return {"version_id_col": cls.version, "version_id_generator": False}

    project_id: Mapped[str] = mapped_column(String(64), default="choukai-mvp", index=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)


class Space(CommonMixin, Base):
    __tablename__ = "spaces"
    space_uid: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    space_code: Mapped[str] = mapped_column(String(32), index=True)
    leasing_code: Mapped[str] = mapped_column(String(16))
    cad_code: Mapped[str | None] = mapped_column(String(32))
    floor: Mapped[str] = mapped_column(String(8), index=True)
    zone: Mapped[str] = mapped_column(String(16), default="租区")
    region: Mapped[str] = mapped_column(String(16), default="店铺")
    category: Mapped[str] = mapped_column(String(16), default="SHOP")
    template_code: Mapped[str] = mapped_column(String(16), default="SHOP")
    business_format: Mapped[str | None] = mapped_column(String(32), nullable=True)
    name: Mapped[str | None] = mapped_column(String(128))
    area_m2: Mapped[float | None] = mapped_column(Numeric(10, 2))
    area_drawn_m2: Mapped[float | None] = mapped_column(Numeric(10, 2))
    brand_name: Mapped[str | None] = mapped_column(String(128))
    tenant_name: Mapped[str | None] = mapped_column(String(128))
    primary_owner: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="active")
    svg_file: Mapped[str | None] = mapped_column(String(128))
    svg_element_id: Mapped[str | None] = mapped_column(String(32), index=True)
    cx_m: Mapped[float | None] = mapped_column(Numeric(10, 3), nullable=True)  # 形心（SVG 坐标系，徽标定位）
    cy_m: Mapped[float | None] = mapped_column(Numeric(10, 3), nullable=True)
    __table_args__ = (UniqueConstraint("project_id", "space_code", "status", name="uq_space_code_active"),)


class SpaceLineage(Base):
    """拆分/合铺血缘（§4.1 parent_space_uids）。"""
    __tablename__ = "space_lineage"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    child_space_uid: Mapped[str] = mapped_column(ForeignKey("spaces.space_uid"), index=True)
    parent_space_uid: Mapped[str] = mapped_column(ForeignKey("spaces.space_uid"))
    relation: Mapped[str] = mapped_column(String(16), default="split")  # split / merge
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Layer(Base):
    __tablename__ = "layers"
    layer_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    display_mode: Mapped[str] = mapped_column(String(16))  # stage/sequential/conditions/punchlist
    applicable_regions: Mapped[str] = mapped_column(String(64), default="租区-店铺")
    seq: Mapped[int] = mapped_column(Integer, default=0)


class NodeTemplate(Base):
    __tablename__ = "node_templates"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    template_code: Mapped[str] = mapped_column(String(16), default="SHOP")
    layer_id: Mapped[str] = mapped_column(String(16), index=True)
    node_key: Mapped[str] = mapped_column(String(32))
    node_name: Mapped[str] = mapped_column(String(64))
    abbr: Mapped[str] = mapped_column(String(8), default="")
    seq: Mapped[int] = mapped_column(Integer)
    is_checkpoint: Mapped[bool] = mapped_column(Boolean, default=False)
    applicable_condition: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {"formats": [...]}
    template_version: Mapped[str] = mapped_column(String(16), default="1")
    __table_args__ = (UniqueConstraint("template_code", "layer_id", "node_key", name="uq_node_tpl"),)


class NodeInstance(CommonMixin, Base):
    __tablename__ = "node_instances"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    space_uid: Mapped[str] = mapped_column(ForeignKey("spaces.space_uid"), index=True)
    layer_id: Mapped[str] = mapped_column(String(16))
    node_key: Mapped[str] = mapped_column(String(32))
    template_version: Mapped[str] = mapped_column(String(16), default="1")
    planned_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    actual_date: Mapped[object | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="not_started")  # not_started/in_progress/completed
    owner: Mapped[str | None] = mapped_column(String(64))
    remark: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("project_id", "space_uid", "layer_id", "node_key", name="uq_node_inst"),)


class User(CommonMixin, Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(16))  # admin/business_admin/patrol/viewer
    managed_layers: Mapped[list] = mapped_column(JSON, default=list)
    default_layer: Mapped[str | None] = mapped_column(String(16))
    default_floor: Mapped[str | None] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(16), default="active")
    password_hash: Mapped[str] = mapped_column(String(256))
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=True)


class AuditLog(Base):
    """关键变更不可物理删除（DATA-04）。"""
    __tablename__ = "audit_logs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(String(64), default="choukai-mvp", index=True)
    object_type: Mapped[str] = mapped_column(String(32))
    object_id: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(32))
    before: Mapped[dict | None] = mapped_column(JSON)
    after: Mapped[dict | None] = mapped_column(JSON)
    reason: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(16), default="ui")  # ui/import/system
    batch_id: Mapped[str | None] = mapped_column(String(36), index=True)
    operator: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class ProjectConfig(Base):
    __tablename__ = "project_config"
    project_id: Mapped[str] = mapped_column(String(64), primary_key=True, default="choukai-mvp")
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict | list | str | None] = mapped_column(JSON)
    updated_by: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class CheckpointRule(CommonMixin, Base):
    __tablename__ = "checkpoint_rules"
    rule_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    layer_id: Mapped[str] = mapped_column(String(16))
    applicable_filter: Mapped[dict | None] = mapped_column(JSON)
    target_type: Mapped[str] = mapped_column(String(16))  # stage/node/condition_group
    target_key: Mapped[str] = mapped_column(String(32))
    trigger_offset_days: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[str | None] = mapped_column(String(64))


class RectificationIssue(CommonMixin, Base):
    __tablename__ = "rectification_issues"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    space_uid: Mapped[str] = mapped_column(ForeignKey("spaces.space_uid"), index=True)
    issue_desc: Mapped[str] = mapped_column(Text)
    risk_level: Mapped[str] = mapped_column(String(8))  # 高/中/低
    raised_by: Mapped[str | None] = mapped_column(String(64))
    raised_at: Mapped[object | None] = mapped_column(Date)
    target_close_date: Mapped[object] = mapped_column(Date)  # 必填：事实深红依据
    closed_at: Mapped[object | None] = mapped_column(Date, nullable=True)
    closed_by: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="未整改")  # 未整改/整改中/已销项


class FieldVisibility(Base):
    __tablename__ = "field_visibility"
    field_name: Mapped[str] = mapped_column(String(64), primary_key=True)
    role: Mapped[str] = mapped_column(String(16), primary_key=True)
    visible: Mapped[bool] = mapped_column(Boolean, default=True)


class ConditionCatalog(CommonMixin, Base):
    __tablename__ = "condition_catalog"
    condition_key: Mapped[str] = mapped_column(String(32), primary_key=True)
    condition_name: Mapped[str] = mapped_column(String(64))
    value_type: Mapped[str] = mapped_column(String(16))  # numeric/enum/bool/formula
    operator: Mapped[str] = mapped_column(String(16))    # NUMERIC_GTE/FORMULA_GTE/ENUM_OR_BOOL
    unit: Mapped[str | None] = mapped_column(String(16))
    options: Mapped[list | None] = mapped_column(JSON)   # 有序规格等级（DN/电缆）
    formula_key: Mapped[str | None] = mapped_column(String(32))
    required_default: Mapped[bool] = mapped_column(Boolean, default=False)
    manual_review_required: Mapped[bool] = mapped_column(Boolean, default=False)


class SpaceCondition(CommonMixin, Base):
    __tablename__ = "space_conditions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    space_uid: Mapped[str] = mapped_column(ForeignKey("spaces.space_uid"), index=True)
    condition_key: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(16), default="standard")  # standard/custom
    required: Mapped[bool] = mapped_column(Boolean, default=False)
    standard_value: Mapped[str | None] = mapped_column(String(64))
    actual_value: Mapped[str | None] = mapped_column(String(64))
    planned_date: Mapped[object | None] = mapped_column(Date)
    ready_at: Mapped[object | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="未就绪")  # 未就绪/就绪
    is_applicable: Mapped[bool] = mapped_column(Boolean, default=True)
    value_source: Mapped[str] = mapped_column(String(16), default="business")  # business/recommended
    added_by: Mapped[str | None] = mapped_column(String(64))
    remark: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("project_id", "space_uid", "condition_key", name="uq_space_cond"),)


class FormatSpecMatrix(CommonMixin, Base):
    __tablename__ = "format_spec_matrix"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    business_format: Mapped[str] = mapped_column(String(32), index=True)
    area_min: Mapped[float] = mapped_column(Numeric(10, 2))
    area_max: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)  # 空=无上限
    condition_key: Mapped[str] = mapped_column(String(32))
    standard_value: Mapped[str | None] = mapped_column(String(64))
    unit: Mapped[str | None] = mapped_column(String(16))
    is_applicable: Mapped[bool] = mapped_column(Boolean, default=True)
    value_source: Mapped[str] = mapped_column(String(16), default="business")
    __table_args__ = (UniqueConstraint("project_id", "business_format", "area_min", "condition_key",
                                       name="uq_matrix_row"),)


class Attachment(Base):
    """仅预留表结构（FR-10 / §4.16），MVP 不建 API。"""
    __tablename__ = "attachments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    space_uid: Mapped[str] = mapped_column(String(36), index=True)
    node_key: Mapped[str | None] = mapped_column(String(32))
    uploader: Mapped[str | None] = mapped_column(String(64))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    file_url: Mapped[str | None] = mapped_column(String(512))


class ImportBatch(Base):
    __tablename__ = "import_batches"
    batch_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(String(64), default="choukai-mvp")
    template_version: Mapped[str] = mapped_column(String(16))
    file_hash: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="prechecked")
    # prechecked/running/done/failed/rolled_back
    stats: Mapped[dict | None] = mapped_column(JSON)
    snapshot: Mapped[dict | None] = mapped_column(JSON)   # 预检时行版本快照（冲突检测）
    payload: Mapped[dict | None] = mapped_column(JSON)    # 解析后的行数据（确认时重放）
    operator: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)
    submitted_by_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_id: Mapped[str | None] = mapped_column(String(64))
    claim_generation: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    claim_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    rollback_manifest: Mapped[dict | None] = mapped_column(JSON)
    __table_args__ = (UniqueConstraint("file_hash", "idempotency_key", name="uq_import_idem"),)


class ProjectResource(Base):
    """Short transaction coordination, separate from the final event cursor lock."""
    __tablename__ = "project_resources"
    project_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    resource: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")


class ShopLease(Base):
    __tablename__ = "shop_leases"
    project_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    space_uid: Mapped[str] = mapped_column(ForeignKey("spaces.space_uid"), primary_key=True)
    owner_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    edit_session_id: Mapped[str | None] = mapped_column(String(64))
    token_hash: Mapped[str | None] = mapped_column(String(64))
    generation: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ShopRevision(Base):
    __tablename__ = "shop_revisions"
    project_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    space_uid: Mapped[str] = mapped_column(ForeignKey("spaces.space_uid"), primary_key=True)
    revision: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")


class EventCursor(Base):
    __tablename__ = "event_cursors"
    project_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    cursor: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    data_revision: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    replay_floor: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    project_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    cursor: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    kind: Mapped[str] = mapped_column(String(32))
    space_uid: Mapped[str | None] = mapped_column(String(36))
    revision: Mapped[int | None] = mapped_column(BigInteger)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class ImportRowError(Base):
    __tablename__ = "import_row_errors"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    batch_id: Mapped[str] = mapped_column(String(36), index=True)
    sheet: Mapped[str] = mapped_column(String(32))
    row_no: Mapped[int] = mapped_column(Integer)
    field: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    raw: Mapped[dict | None] = mapped_column(JSON)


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
        # 同一 revision 内一个 uid 至多被一个 serial 认领; 等数换号的静默错配在这里就写不出来。
        # NULL 不参与唯一约束, 所以 not_on_plan 的多行 NULL space_uid 不会互撞 (方言无关行为)。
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