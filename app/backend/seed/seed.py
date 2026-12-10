"""首次建库种子（FLOW-01 / §7.4）：空间注册 + 编号归一 + 图层/模板/检查点/目录/矩阵 + 账号。

编号归一（DEC-SHOP-06 + 2026-12-05 小写口径）：
- L1：leasing NL-101A → L101a；space_code 后缀随之小写。
- B1：leasing B1-01 → B101（CAD 文字 B101 为准）；space_code B1-SHOP-01 → B1-SHOP-101。
- 拆铺字母后缀一律折叠为小写（PRD §6.3 / 决策 9），与 scripts/shop_codes.norm_code 同口径。
- cad_code 只读留痕；svg_element_id 冻结。

用法：python -m seed.seed [--reset] [--no-demo]
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from datetime import date
from pathlib import Path

from sqlalchemy import MetaData, Table, inspect

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import (CODED_SVG_DIR, DATA_DIR, DPGCTJ_XLSX, PROJECT_ID,  # noqa: E402
                        PROJECT_ROOT, SPACES_CSV_DIR)
from app import config  # noqa: E402
from app.business_config import seed_business_config  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import (CheckpointRule, EventCursor, Layer, NodeTemplate, ProjectConfig,  # noqa: E402
                        ShopLease, ShopRevision, Space, User)
from app.migrate import upgrade_database  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.conditions import seed_catalog_and_matrix  # noqa: E402

LAYERS = [
    ("leasing", "招商进度", "stage", 1),
    ("tc", "TC 租户协调", "sequential", 2),
    ("conditions", "店铺工程条件", "conditions", 3),
    ("punchlist", "查验整改", "punchlist", 4),
]

LEASING_NODES = [
    (1, "ls_vacant", "空置无备选", "空置", False),
    (2, "ls_intent", "品牌明确意向", "意向", False),
    (3, "ls_location", "品牌明确落位", "落位", False),
    (4, "ls_commercial", "品牌明确商务", "商务", False),
    (5, "ls_offline", "线下报店完成", "线下", False),
    (6, "ls_online", "线上报店完成", "线上", False),
    (7, "ls_contract", "租赁合同双签", "双签", True),
    (8, "ls_handover", "店铺移交 TC", "移交", True),
]

TC_NODES = [
    (1, "tc_drawing_first", "图纸初审", "初审", False, None),
    (2, "tc_drawing_review", "图纸复审", "复审", False, None),
    (3, "tc_handover", "进场交铺", "交铺", False, None),
    (4, "tc_concealed", "隐蔽工程", "隐蔽", True, None),
    (5, "tc_kitchen_water", "厨房闭水", "闭水", True,
     {"formats": ["餐饮-轻餐", "正餐-电餐", "正餐-燃气", "餐饮-美广"]}),
    (6, "tc_construction", "施工中", "施工", False, None),
    (7, "tc_shopfront", "门头验收", "门头", True, None),
    (8, "tc_completion", "竣工验收", "竣工", False, None),
]

USERS = [
    ("admin", "系统总控", "admin", ["leasing", "tc", "conditions", "punchlist"], "Admin@2026"),
    ("biz_leasing", "招商管理员", "business_admin", ["leasing"], "Biz@2026"),
    ("biz_tc", "TC管理员", "business_admin", ["tc", "conditions"], "Biz@2026"),
    ("patrol", "巡场员", "patrol", ["leasing", "tc", "conditions", "punchlist"], "Patrol@2026"),
    ("viewer", "只读访客", "viewer", [], "View@2026"),
]


def normalize_l1(leasing: str) -> str:
    """NL-101A / L101a → L101a（rename_rule("L", ("NL",), digits=3) 口径，后缀折叠小写）。

    新旧两种写法都吃：管线切到 "L" 规则后 spaces.csv 里直接就是 L101a，只认 NL- 前缀
    会让重新建库当场 ValueError（半迁移 round-trip 坑：输出不能被自己的解析器回吞）。
    """
    m = re.match(r"^(?:NL|L)-?(\d{3})([A-Za-z]?)$", leasing.strip(), re.I)
    if not m:
        raise ValueError(f"L1 招商编号无法归一: {leasing}")
    return f"L{m.group(1)}{m.group(2).lower()}"


def normalize_b1(leasing: str, cad_code: str) -> tuple[str, str]:
    """B1-01 → (leasing B101, space B1-SHOP-101)；以 CAD 文字 B101 为准；后缀折叠小写。"""
    m = re.match(r"^B(\d{3})([A-Za-z]?)$", cad_code.strip(), re.I)
    if not m:
        m2 = re.match(r"^B1-?(\d{1,3})([A-Za-z]?)$", leasing.strip(), re.I)
        if not m2:
            raise ValueError(f"B1 编号无法归一: leasing={leasing} cad={cad_code}")
        num, suffix = "1" + m2.group(1).zfill(2), m2.group(2).lower()  # B1 层：1 + 铺位号
    else:
        num, suffix = m.group(1), m.group(2).lower()
    return f"B{num}{suffix}", f"B1-SHOP-{num}{suffix}"


# 预建铺位只覆盖已交付 CSV 的两层；其余楼层的空间由平面图刷新流程建立（工包 3/4/7）。
SEED_SPACE_FLOORS = ("L1", "B1")


def load_spaces() -> list[dict]:
    out = []
    for floor in SEED_SPACE_FLOORS:
        cad_by_code = {}
        with open(SPACES_CSV_DIR / f"{floor}_shop_mapping.csv", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                cad_by_code[row["空间编码"]] = row["CAD设计编号"]
        with open(SPACES_CSV_DIR / f"{floor}_spaces.csv", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                old_code = row["space_code"]
                cad = cad_by_code.get(old_code, "")
                if floor == "L1":
                    leasing = normalize_l1(row["leasing_code"])
                    code = old_code
                else:
                    leasing, code = normalize_b1(row["leasing_code"], cad)
                area = float(row["area_m2"])
                out.append({
                    "space_code": code, "leasing_code": leasing, "cad_code": cad,
                    "floor": floor, "area_m2": area, "area_drawn_m2": area,
                    # svg_element_id 冻结的是上线前那次管线的分区序列号：bootstrap（工包 7）
                    # 首次转录时把它抄进 revision 当 data-zone-serial，此后不参与任何 join。
                    "svg_element_id": row["svg_zone_id"],
                    "svg_file": f"{floor}_release.svg",
                    "cx_m": float(row["cx_m"]), "cy_m": float(row["cy_m"]),
                })
    return out


def seed(reset: bool = False, demo: bool = False) -> dict:
    if demo and config.PRODUCTION:
        raise ValueError('Demo data is forbidden in production')
    business = seed_business_config(required=config.PRODUCTION)
    if reset:
        Base.metadata.drop_all(engine)
        with engine.begin() as connection:
            if inspect(connection).has_table("alembic_version"):
                Table("alembic_version", MetaData(), autoload_with=connection).drop(connection)
    upgrade_database(engine)
    db = SessionLocal()
    report = {}
    try:
        if db.query(Space).count() == 0:
            spaces = load_spaces()
            codes = [s["space_code"] for s in spaces]
            assert len(set(codes)) == len(codes) > 0, f"空间数/唯一性异常: {len(codes)}"
            for s in spaces:
                db.add(Space(**s, name=s["leasing_code"], project_id=PROJECT_ID,
                             status="active", updated_by="seed"))
            report["spaces"] = len(spaces)
        for lid, name, mode, seq in LAYERS:
            if not db.get(Layer, lid):
                db.add(Layer(layer_id=lid, name=name, display_mode=mode, seq=seq))
        for seq, key, name, abbr, cp in LEASING_NODES:
            if not db.query(NodeTemplate).filter_by(layer_id="leasing", node_key=key).first():
                db.add(NodeTemplate(layer_id="leasing", node_key=key, node_name=name,
                                    abbr=abbr, seq=seq, is_checkpoint=cp))
        for seq, key, name, abbr, cp, cond in TC_NODES:
            if not db.query(NodeTemplate).filter_by(layer_id="tc", node_key=key).first():
                db.add(NodeTemplate(layer_id="tc", node_key=key, node_name=name,
                                    abbr=abbr, seq=seq, is_checkpoint=cp, applicable_condition=cond))
        if db.query(CheckpointRule).count() == 0:
            db.add(CheckpointRule(layer_id="leasing", target_type="stage", target_key="ls_contract",
                                  trigger_offset_days=-90, created_by="seed"))
            db.add(CheckpointRule(layer_id="leasing", target_type="stage", target_key="ls_handover",
                                  trigger_offset_days=-45, created_by="seed"))
        if db.query(User).count() == 0:
            accounts = USERS
            if config.PRODUCTION:
                password = os.environ.get('BOOTSTRAP_ADMIN_PASSWORD', '')
                if len(password) < 12 or password in {row[4] for row in USERS}:
                    raise ValueError('BOOTSTRAP_ADMIN_PASSWORD must contain at least 12 characters')
                accounts = [('admin', 'System administrator', 'admin', [row[0] for row in LAYERS], password)]
            for username, name, role, layers, pwd in accounts:
                db.add(User(username=username, name=name, role=role, managed_layers=layers,
                            password_hash=hash_password(pwd), must_change_password=True,
                            default_layer=None, default_floor=None, updated_by="seed"))
            report["users"] = [u[0] for u in accounts]
        defaults = {**business, "demo_seeded": demo}
        if demo:
            defaults.update({
            "opening_date": "2027-02-06",          # NEW-03 待业务提供；演示默认值
            "milestones": {"一次消防验收": "2027-01-10", "竣工备案": "2027-01-20",
                           "二次消防验收": "2027-01-25", "食药监验收": "2027-01-28"},
            })
        for k, v in defaults.items():
            existing = db.get(ProjectConfig, (PROJECT_ID, k))
            if not existing:
                db.add(ProjectConfig(project_id=PROJECT_ID, key=k, value=v, updated_by="seed"))
            elif demo and (k == 'demo_seeded' or existing.value in (None, {})):
                existing.value = v
                existing.updated_by = 'seed'
        db.flush()
        if db.get(EventCursor, PROJECT_ID) is None:
            db.add(EventCursor(project_id=PROJECT_ID))
        for shop in db.query(Space).all():
            identity = (shop.project_id, shop.space_uid)
            if db.get(ShopLease, identity) is None:
                db.add(ShopLease(project_id=shop.project_id, space_uid=shop.space_uid))
            if db.get(ShopRevision, identity) is None:
                db.add(ShopRevision(project_id=shop.project_id, space_uid=shop.space_uid))
        report["matrix"] = seed_catalog_and_matrix(db, DPGCTJ_XLSX)

        if demo:
            from .demo import seed_demo
            report["demo"] = seed_demo(db)

        db.commit()

        # 发布构建注册表：uid ↔ 冻结元素 id ↔ 编码（RULE-CODE-01 权威源导出）
        registry = []
        for s in db.query(Space).filter_by(status="active").all():
            registry.append({"space_uid": s.space_uid, "space_code": s.space_code,
                             "leasing_code": s.leasing_code, "cad_code": s.cad_code,
                             "floor": s.floor, "svg_element_id": s.svg_element_id,
                             "area_m2": float(s.area_m2) if s.area_m2 else None,
                             "area_drawn_m2": float(s.area_drawn_m2) if s.area_drawn_m2 else None})
        out = DATA_DIR / "space_registry.json"
        out.write_text(json.dumps(registry, ensure_ascii=False, indent=1), encoding="utf-8")
        report["registry"] = str(out)
        return report
    finally:
        db.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="重建全部表（开发用）")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--no-demo", action="store_true", help="不注入演示业务数据")
    mode.add_argument("--demo", action="store_true", help="Explicitly seed development demo data")
    args = ap.parse_args()
    rep = seed(reset=args.reset, demo=args.demo)
    print(json.dumps(rep, ensure_ascii=False, indent=1))