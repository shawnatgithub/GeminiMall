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

ROOT = Path(__file__).resolve().parents[3]          # 仓库根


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


def test_bootstrap_stays_a_noop_after_a_newer_revision_goes_live(sources, rev_env):
    """入口脚本每次启动都跑: 本层一旦有生效版 (哪怕指针已被之后的刷新推进到更新的 revision),
    转录必须既不动指针也不重建 —— 不能把线上刷新的生效版回滚到上线前基线, 更不能因重复主键
    在第二次启动时 IntegrityError (让 `set -e` 挡住启动)。"""
    boot_space(code="L3-SHOP-101", serial="L3-ZONE-01")
    mapping, coded = sources()
    data1 = build_bootstrap_package("L3", mapping_csv=mapping, coded_svg=coded)
    with rev_env.session() as s:
        first = bootstrap_floor(s, "L3", data=data1)
        s.commit()
        assert first["already"] is False
    # 模拟之后一次刷新发布把该层生效指针推进到更新的 revision (基线行保留)
    coded.write_text(coded.read_text(encoding="utf-8") + "<!-- v2 -->", encoding="utf-8")
    data2 = build_bootstrap_package("L3", mapping_csv=mapping, coded_svg=coded)
    backdoor = rev_env.mark_published(floor="L3", data=data2,
                                      geom_hashes=sorted(load_package(data2).geom_hashes))
    assert backdoor != first["revision_id"]
    with rev_env.session() as s:
        assert releases.pointer_of(s, rev_env.project_id, "L3").revision_id == backdoor
        # 重启: 用回上线前那两件原始输入再转录一次 —— 必须是纯 no-op, 不回滚指针、不重插主键
        third = bootstrap_floor(s, "L3", data=data1)
        s.commit()
        assert third["already"] is True
        assert releases.pointer_of(s, rev_env.project_id, "L3").revision_id == backdoor
        assert s.scalar(select(func.count()).select_from(PlanRevision)) == 2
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
