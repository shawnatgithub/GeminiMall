"""Focused shops-only regression tests; all generated files stay in scratch."""
from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import ezdxf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dxf_to_svg
import level_config
import run_level

SVG = "{http://www.w3.org/2000/svg}"
ROOT = Path(__file__).resolve().parent.parent


class ShopsOnlyConversionTests(unittest.TestCase):
    def setUp(self):
        scratch = ROOT / ".qualification"
        scratch.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="shops_only_", dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "fixture.dxf"
        self.root_patch = patch.object(level_config, "ROOT", self.root)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)
        self.make_dxf()

    def make_dxf(self, *, duplicate=False, empty=False):
        doc = ezdxf.new("R2010")
        doc.units = 4
        for layer in (level_config.SHOP_LAYER, "A-WALL", "A-HOLE", "S-0-COLS", "A-ANNO-TEXT"):
            doc.layers.new(layer)
        msp = doc.modelspace()
        shop = {"layer": level_config.SHOP_LAYER}
        if not empty:
            rectangle = [(10000, 20000), (20000, 20000), (20000, 28000), (10000, 28000)]
            msp.add_lwpolyline(rectangle, close=True, dxfattribs=shop)
            if duplicate:
                msp.add_lwpolyline(rectangle, close=True, dxfattribs=shop)
            # A nested block exercises the real recursive CAD decomposition.
            block = doc.blocks.new("SHOP_BLOCK")
            block.add_lwpolyline([(0, 0), (4000, 0), (4000, 4000), (0, 4000)],
                                 close=True, dxfattribs=shop)
            msp.add_blockref("SHOP_BLOCK", (30000, 20000))
            for text, point in (("NL201", (15000, 24000)), ("NL202", (32000, 22000))):
                msp.add_text(text, dxfattribs={"layer": "A-ANNO-TEXT", "insert": point, "height": 300})
        msp.add_lwpolyline([(11000, 21000), (11500, 21000), (11500, 21500), (11000, 21500)],
                          close=True, dxfattribs=shop)
        msp.add_lwpolyline([(12000, 21000), (12000, 27000)], dxfattribs=shop)
        for layer in ("A-WALL", "A-HOLE", "S-0-COLS", "A-ANNO-TEXT"):
            msp.add_lwpolyline([(14000, 22000), (16000, 22000), (16000, 25000), (14000, 25000)],
                              close=True, dxfattribs={"layer": layer})
        doc.saveas(self.source)

    def invoke(self, *flags, output="converted"):
        out = self.root / output
        argv = ["dxf_to_svg.py", "--level", "L2", "--dxf", str(self.source), "--out", str(out), *flags]
        console = io.StringIO()
        with patch.object(sys, "argv", argv), contextlib.redirect_stdout(console), contextlib.redirect_stderr(console):
            try:
                dxf_to_svg.main()
            except SystemExit as exc:
                return exc.code, console.getvalue(), out
        return 0, console.getvalue(), out

    def convert(self, *flags, output="converted"):
        code, log, out = self.invoke(*flags, output=output)
        self.assertEqual(code, 0, log)
        svg = ET.parse(out / "L2_base.svg").getroot()
        report = json.loads((out / "convert_report.json").read_text(encoding="utf-8"))
        return svg, report, out

    def test_only_recognized_shops_survive_even_when_background_is_inside_shops(self):
        svg, report, _ = self.convert("--shops-only", "--no-root")
        self.assertEqual([g.get("id") for g in svg.findall(f"{SVG}g")], ["layer-zones"])
        paths = svg.findall(f".//{SVG}path")
        self.assertEqual(len(paths), 2)
        self.assertTrue(all(p.get("class") == "space" and p.get("data-category") == "SHOP" for p in paths))
        self.assertEqual(svg.findall(f".//{SVG}text"), [])
        self.assertEqual(report["kept_entities"], {"zones": 2})
        self.assertEqual(report["render_mode"], "shops-only")

    def test_geometry_metadata_and_transform_origin_are_unchanged(self):
        legacy, legacy_report, legacy_out = self.convert("--no-root", output="legacy")
        clean, report, clean_out = self.convert("--shops-only", "--no-root")
        legacy_paths = legacy.findall(f".//{SVG}path[@class='space']")
        paths = clean.findall(f".//{SVG}path")
        self.assertEqual([p.attrib for p in paths], [p.attrib for p in legacy_paths])
        self.assertEqual(paths[0].get("d"), "M15 23 L25 23 L25 15 L15 15 L15 23 Z")
        self.assertEqual(paths[0].get("id"), "L2-ZONE-01")
        self.assertEqual(float(paths[0].get("data-area-m2")), 80)
        self.assertEqual(report["crop_bbox_mm"], [-5000, 5000, 49000, 43000])
        self.assertEqual(report["crop_bbox_mm"], legacy_report["crop_bbox_mm"])
        self.assertEqual(report["zones"], legacy_report["zones"])
        self.assertEqual((clean_out / "zones_mapping.csv").read_bytes(),
                         (legacy_out / "zones_mapping.csv").read_bytes())

    def test_standalone_shop_outlines_do_not_require_css_support(self):
        svg, _, _ = self.convert("--shops-only", "--no-root")
        group = svg.find(f"{SVG}g[@id='layer-zones']")
        self.assertIsNotNone(group.get("fill"))
        self.assertIsNotNone(group.get("stroke"))
        self.assertNotEqual(group.get("fill"), group.get("stroke"))
        self.assertGreater(float(group.get("stroke-width", "0")), 0)

    def test_canvas_is_tight_without_translating_shop_coordinates(self):
        svg, report, _ = self.convert("--shops-only", "--no-root")
        self.assertEqual(list(map(float, svg.get("viewBox").split())), [13, 13, 28, 12])
        self.assertEqual(report["svg_viewbox_m"], [13, 13, 28, 12])
        self.assertEqual(report["svg_size_m"], [28, 12])
        self.assertEqual(svg.get("data-units"), "m")

    def test_no_root_neither_creates_nor_overwrites_a_delivery_svg(self):
        root_svg = self.root / "L2_base.svg"
        self.convert("--shops-only", "--no-root")
        self.assertFalse(root_svg.exists())
        root_svg.write_text("existing delivery", encoding="utf-8")
        self.convert("--shops-only", "--no-root")
        self.assertEqual(root_svg.read_text(encoding="utf-8"), "existing delivery")

    def test_no_root_conflicts_with_explicit_publishing(self):
        code, log, _ = self.invoke("--no-root", "--force-root")
        self.assertNotEqual(code, 0)
        self.assertIn("not allowed with argument", log)
        self.assertFalse((self.root / "L2_base.svg").exists())

    def test_default_conversion_keeps_legacy_background_and_initial_delivery(self):
        svg, report, out = self.convert()
        self.assertEqual(list(map(float, svg.get("viewBox").split())), [0, 0, 54, 38])
        self.assertIn("layer-columns", [g.get("id") for g in svg.findall(f"{SVG}g")])
        self.assertEqual(len(svg.findall(f"{SVG}g[@id='layer-zones']/{SVG}path")), 4)
        self.assertNotIn("render_mode", report)
        self.assertEqual((self.root / "L2_base.svg").read_bytes(), (out / "L2_base.svg").read_bytes())

    def test_coincident_shop_deduplication_remains_intact(self):
        self.make_dxf(duplicate=True)
        svg, report, _ = self.convert("--shops-only", "--no-root")
        self.assertEqual(len(svg.findall(f".//{SVG}path")), 2)
        self.assertEqual(report["zone_coincident_dupes_dropped"], 1)

    def test_no_recognized_shops_fails_clearly_without_output_svg(self):
        self.make_dxf(empty=True)
        code, _, out = self.invoke("--shops-only", "--no-root")
        self.assertIn("No recognized shop polygons", str(code))
        self.assertFalse((out / "L2_base.svg").exists())

    def run_script(self, args):
        console = io.StringIO()
        with patch.object(sys, "argv", args), contextlib.redirect_stdout(console), contextlib.redirect_stderr(console):
            try:
                runpy.run_path(str(ROOT / "scripts" / args[0]), run_name="__main__")
            except SystemExit as exc:
                return exc.code, console.getvalue()
            except OSError as exc:
                return 99, str(exc)
        return 0, console.getvalue()

    def coded_outputs(self, out):
        mapping = out / "mapping" / "L2_shop_mapping.csv"
        code, log = self.run_script(["shop_codes.py", "--level", "L2", "--dxf", str(self.source),
                                    "--out", str(out), "--base-svg", str(out / "L2_base.svg"),
                                    "--mapping", str(mapping)])
        self.assertEqual(code, 0, log)
        return mapping

    def check_outputs(self, out):
        return self.run_script(["check_level_output.py", "--level", "L2", "--dxf", str(self.source),
                                "--shops-only", "--conv-out", str(out),
                                "--base-svg", str(out / "L2_base.svg"),
                                "--mapping", str(out / "mapping" / "L2_shop_mapping.csv")])

    def test_business_code_mapping_survives_tight_canvas(self):
        _, _, legacy = self.convert("--no-root", output="legacy")
        _, _, clean = self.convert("--shops-only", "--no-root")
        old_map = self.coded_outputs(legacy)
        new_map = self.coded_outputs(clean)
        self.assertEqual(new_map.read_bytes(), old_map.read_bytes())
        self.assertEqual((new_map.parent / "L2_spaces.csv").read_bytes(),
                         (old_map.parent / "L2_spaces.csv").read_bytes())
        coded = ET.parse(new_map.parent / "L2_base_coded.svg").getroot()
        self.assertEqual([p.get("data-space-code") for p in coded.findall(f".//{SVG}path")],
                         ["L2-SHOP-201", "L2-SHOP-202"])

    def test_shops_only_acceptance_passes_clean_artifacts(self):
        _, _, out = self.convert("--shops-only", "--no-root")
        self.coded_outputs(out)
        code, log = self.check_outputs(out)
        self.assertEqual(code, 0, log)
        self.assertIn("base shops-only structure: OK", log)
        self.assertIn("coded shops-only structure: OK", log)

    def test_shops_only_acceptance_rejects_background_and_stray_shop_layer_paths(self):
        _, _, out = self.convert("--shops-only", "--no-root")
        self.coded_outputs(out)
        base_path = out / "L2_base.svg"
        original = base_path.read_text(encoding="utf-8")
        cases = [
            ("</svg>", '<g id="layer-columns"><path d="M16 16 L17 16 L17 17 Z"/></g>'),
            ("</g>", '<path d="M16 16 L17 16 L17 17 Z"/>'),
            ("</g>", '<text x="16" y="16">noise</text>'),
            ("</svg>", '<rect x="16" y="16" width="1" height="1"/>'),
            ("</svg>", '<use href="#L2-ZONE-01"/>'),
        ]
        for closing, extra in cases:
            with self.subTest(extra=extra):
                base_path.write_text(original.replace(closing, extra + closing), encoding="utf-8")
                code, log = self.check_outputs(out)
                self.assertEqual(code, 1, log)
                self.assertIn("[FAIL] base shops-only structure:", log)

    def test_acceptance_rejects_geometry_changes_in_coded_svg(self):
        _, _, out = self.convert("--shops-only", "--no-root")
        mapping = self.coded_outputs(out)
        coded = mapping.parent / "L2_base_coded.svg"
        coded.write_text(coded.read_text(encoding="utf-8").replace("M15 23", "M16 23"), encoding="utf-8")
        code, log = self.check_outputs(out)
        self.assertEqual(code, 1, log)
        self.assertIn("[FAIL] Shop geometry matches between base and coded SVG", log)

    def test_acceptance_rejects_canvas_clipping(self):
        _, _, out = self.convert("--shops-only", "--no-root")
        self.coded_outputs(out)
        base = out / "L2_base.svg"
        base.write_text(base.read_text(encoding="utf-8").replace('viewBox="13 13 28 12"',
                                                               'viewBox="13 13 5 5"'), encoding="utf-8")
        code, log = self.check_outputs(out)
        self.assertEqual(code, 1, log)
        self.assertIn("outside viewBox", log)

    def test_no_root_rejects_output_aliasing_the_delivery_path(self):
        code, _, _ = self.invoke("--no-root", output=".")
        self.assertNotEqual(code, 0)
        self.assertFalse((self.root / "L2_base.svg").exists())

    def test_probe_honors_explicit_source_path(self):
        code, log = self.run_script(["probe_zone_texts.py", "--level", "L2", "--dxf", str(self.source)])
        self.assertEqual(code, 0, log)
        self.assertIn(str(self.source), log)
        self.assertIn("NL201", log)

    def pipeline(self, *flags):
        # Execute the real CLI stages in-process so the scratch-root override is
        # inherited. Only the subprocess transport is replaced, not any stage.
        def transport(cmd, **kwargs):
            code, log = self.run_script([Path(cmd[1]).name, *cmd[2:]])
            return subprocess.CompletedProcess(cmd, code, log, "")

        argv = ["run_level.py", "--level", "L2", "--dxf", str(self.source), *flags]
        console = io.StringIO()
        with (patch.object(run_level, "ROOT", self.root),
              patch.object(subprocess, "run", side_effect=transport),
              patch.object(sys, "argv", argv),
              contextlib.redirect_stdout(console), contextlib.redirect_stderr(console)):
            try:
                code = run_level.main()
            except SystemExit as exc:
                code = exc.code
        return code, console.getvalue()

    def test_pipeline_shops_only_runs_all_stages_without_touching_deliveries(self):
        _, _, seed = self.convert("--no-root", output="seed")
        seed_map = self.coded_outputs(seed)
        data = self.root / "data"
        data.mkdir()
        original_map = seed_map.read_bytes()
        (data / "L2_shop_mapping.csv").write_bytes(original_map)
        code, log = self.pipeline("--shops-only", "--dry-run")
        self.assertEqual(code, 0, log)
        drift = self.root / "output" / "_drift" / "L2"
        self.assertEqual(len(ET.parse(drift / "L2_base.svg").findall(f".//{SVG}path")), 2)
        self.assertIn("base shops-only structure: OK", (drift / "4_check.txt").read_text(encoding="utf-8"))
        self.assertIn(str(self.source), (drift / "1_probe.txt").read_text(encoding="utf-8"))
        self.assertFalse((self.root / "L2_base.svg").exists())
        self.assertFalse((self.root / "output" / "_final_check").exists())
        self.assertEqual((data / "L2_shop_mapping.csv").read_bytes(), original_map)

    def test_pipeline_shops_only_requires_dry_run(self):
        for flags in (("--shops-only",), ("--shops-only", "--publish")):
            with self.subTest(flags=flags):
                code, log = self.pipeline(*flags)
                self.assertEqual(code, 2)
                self.assertIn("--shops-only requires --dry-run", log)
                self.assertFalse((self.root / "output").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
