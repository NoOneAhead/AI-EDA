"""Strict structural, topological, and schema tests for STEP AP214 & glTF 2.0 3D export."""

from __future__ import annotations

import json
import math
import re
import struct
import tempfile
import unittest
from pathlib import Path

import export_3d


def _sample_design() -> dict:
    """Self-contained stepped PCIe-like 8L 1.60mm design with BGA, RJ45, USB-C, CR2032, M.2 & NPTH."""
    return {
        "laminate": {"nominal_board_um": 1600, "entry": 8160},
        "board": {
            "size": [96000, 68000],
            "line": 120,
            "gap": 120,
            "copper": [35, 18, 18, 18, 18, 18, 18, 35],
            "dielectric": [120, 230, 230, 262, 230, 230, 120],
            "outline": [
                [0, 8400], [13600, 8400], [13600, 0], [26200, 0], [26200, 5400],
                [28000, 5400], [28000, 0], [50600, 0], [50600, 8400],
                [96000, 8400], [96000, 68000], [0, 68000],
            ],
            "npth": [
                [[5000, 14000], 3200],
                [[5000, 62000], 3200],
                [[91000, 14000], 3200],
                [[91000, 62000], 3200],
            ],
            "diff_pairs": [
                {"nets": ["PER0_P", "PER0_N"], "target_ohm": 85.0, "width_um": 140, "gap_um": 120, "max_skew_um": 500}
            ],
            "parts": [
                {
                    "id": "JPCIE_A", "mpn": "PCIE-X4-EDGE-A", "at": [32000, 3200], "rot": 0, "bottom": False,
                    "package": {
                        "kind": "PCIE_X4_EDGE", "body": [35200, 4600], "height": 100,
                        "source": {"connector_style": "edge_finger"},
                        "lands": {"g": {"size": [600, 3800]}},
                        "sites": [["1", "P1", "passive", [-16800, 0], "g"], ["2", "P2", "passive", [16800, 0], "g"]],
                    },
                },
                {
                    "id": "U_SOC", "mpn": "XC7A50T-1FTG256I", "at": [48000, 38000], "rot": 0, "bottom": False,
                    "package": {
                        "kind": "FTG256", "body": [17600, 17600], "height": 1800, "source": {},
                        "lands": {"b": {"size": [360, 360]}},
                        "sites": [[f"A{i}", f"P{i}", "io", [-7500 + (i % 16) * 1000, -7500 + (i // 16) * 1000], "b"] for i in range(128)],
                    },
                },
                {
                    "id": "J_ETH", "mpn": "RJ45-MAGJACK-SMD", "at": [8000, 48000], "rot": 270, "bottom": False,
                    "package": {
                        "kind": "RJ45_SMD", "body": [16000, 14000], "height": 11500,
                        "source": {"connector_style": "shielded_io"},
                        "lands": {"p": {"size": [700, 1800]}},
                        "sites": [["1", "TD_P", "passive", [0, 3000], "p"]],
                    },
                },
                {
                    "id": "J_USBC", "mpn": "USB4105-GF-A", "at": [6500, 26000], "rot": 270, "bottom": False,
                    "package": {
                        "kind": "USBC_SMD", "body": [9200, 11400], "height": 3200,
                        "source": {"connector_style": "shielded_io"},
                        "lands": {"p": {"size": [440, 1600]}},
                        "sites": [["1", "DP", "passive", [0, 4000], "p"]],
                    },
                },
                {
                    "id": "BT_RTC", "mpn": "CR2032-BS-7", "at": [78000, 46000], "rot": 0, "bottom": False,
                    "package": {
                        "kind": "CR2032_SMD", "body": [22000, 22000], "height": 5000, "source": {},
                        "lands": {"p": {"size": [2000, 2000]}},
                        "sites": [["1", "VBAT", "passive", [-10000, 0], "p"], ["2", "GND", "passive", [10000, 0], "p"]],
                    },
                },
                {
                    "id": "C_BOT1", "mpn": "C0603C104K5RACTU", "at": [48000, 38000], "rot": 90, "bottom": True,
                    "package": {
                        "kind": "C0603", "body": [2200, 1300], "height": 600, "source": {},
                        "lands": {"p": {"size": [800, 900]}},
                        "sites": [["1", "A", "passive", [-750, 0], "p"], ["2", "B", "passive", [750, 0], "p"]],
                    },
                },
            ],
        },
        "routes": [
            {"net": "PER0_P", "lines": [[[32000, 3200], [45000, 30000], 1]], "vias": []},
            {"net": "PER0_N", "lines": [[[33000, 3200], [46000, 30000], 1]], "vias": []},
        ],
    }


def _verify_step_integrity(step_text: str) -> dict:
    """Parse ISO 10303-21 STEP file, verify every #id reference, shell topology, and bounds."""
    lines = [ln.strip() for ln in step_text.splitlines() if ln.strip()]
    assert lines[0] == "ISO-10303-21;"
    assert lines[-1] == "END-ISO-10303-21;"
    assert "HEADER;" in lines and "DATA;" in lines
    assert any("AUTOMOTIVE_DESIGN" in ln for ln in lines[:10])

    data_idx = lines.index("DATA;")
    end_idx = len(lines) - 2
    assert lines[end_idx] == "ENDSEC;"
    defined: dict[int, str] = {}
    for ln in lines[data_idx + 1 : end_idx]:
        m = re.match(r"^#(\d+)=(.+);$", ln)
        assert m, f"Malformed STEP entity line: {ln[:80]}"
        eid = int(m.group(1))
        assert eid not in defined, f"Duplicate entity #{eid}"
        defined[eid] = m.group(2)

    # Every referenced #N must exist
    for eid, body in defined.items():
        for ref in re.findall(r"#(\d+)", body):
            rid = int(ref)
            assert rid in defined, f"Dangling reference #{rid} inside #{eid}"

    # Verify Cartesian point bounds and non-NaN numbers
    pts = []
    for body in defined.values():
        m = re.match(r"^CARTESIAN_POINT\('[^']*',\(([^)]+)\)\)$", body)
        if m:
            coords = [float(x) for x in m.group(1).split(",")]
            assert len(coords) == 3 and all(math.isfinite(c) for c in coords)
            pts.append(coords)

    solids = [eid for eid, b in defined.items() if b.startswith("MANIFOLD_SOLID_BREP(")]
    cyls = [eid for eid, b in defined.items() if b.startswith("CYLINDRICAL_SURFACE(")]
    styled = [eid for eid, b in defined.items() if b.startswith("STYLED_ITEM(")]
    assert len(solids) >= 1 and len(styled) == len(solids)

    # Check every CLOSED_SHELL has >= 4 faces and every EDGE_LOOP has >= 2 oriented edges
    for eid, body in defined.items():
        if body.startswith("CLOSED_SHELL("):
            face_refs = re.findall(r"#(\d+)", body)
            assert len(face_refs) >= 4, f"Degenerate CLOSED_SHELL #{eid}"
        if body.startswith("EDGE_LOOP("):
            oe_refs = re.findall(r"#(\d+)", body)
            assert len(oe_refs) >= 2, f"Degenerate EDGE_LOOP #{eid}"

    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    zs = [p[2] for p in pts]
    return {
        "entities": len(defined),
        "solids": len(solids),
        "cylinders": len(cyls),
        "bounds_mm": ([min(xs), min(ys), min(zs)], [max(xs), max(ys), max(zs)]),
    }


def _verify_glb_integrity(blob: bytes) -> dict:
    """Parse Khronos glTF 2.0 binary container and verify alignment, bounds, and triangles."""
    assert len(blob) >= 28
    magic, version, total_len = struct.unpack_from("<4sII", blob, 0)
    assert magic == b"glTF", f"Bad GLB magic: {magic!r}"
    assert version == 2
    assert total_len == len(blob) and total_len % 4 == 0

    j_len, j_type = struct.unpack_from("<II", blob, 12)
    assert j_type == 0x4E4F534A and j_len % 4 == 0
    doc = json.loads(blob[20 : 20 + j_len].decode("utf-8"))
    assert doc["asset"]["version"] == "2.0"

    b_off = 20 + j_len
    b_len, b_type = struct.unpack_from("<II", blob, b_off)
    assert b_type == 0x004E4942 and b_len % 4 == 0
    bin_data = blob[b_off + 8 : b_off + 8 + b_len]
    assert len(bin_data) == doc["buffers"][0]["byteLength"]

    total_tris = 0
    g_min = [math.inf, math.inf, math.inf]
    g_max = [-math.inf, -math.inf, -math.inf]
    for mesh in doc["meshes"]:
        for prim in mesh["primitives"]:
            pos_acc = doc["accessors"][prim["attributes"]["POSITION"]]
            idx_acc = doc["accessors"][prim["indices"]]
            bv_pos = doc["bufferViews"][pos_acc["bufferView"]]
            bv_idx = doc["bufferViews"][idx_acc["bufferView"]]
            verts = struct.unpack_from(
                f"<{pos_acc['count'] * 3}f", bin_data, bv_pos["byteOffset"]
            )
            indices = struct.unpack_from(
                f"<{idx_acc['count']}I", bin_data, bv_idx["byteOffset"]
            )
            assert all(math.isfinite(v) for v in verts)
            assert len(indices) % 3 == 0 and len(indices) > 0
            assert max(indices) < pos_acc["count"]
            total_tris += len(indices) // 3
            for k in range(3):
                g_min[k] = min(g_min[k], pos_acc["min"][k])
                g_max[k] = max(g_max[k], pos_acc["max"][k])

    return {
        "nodes": [n["name"] for n in doc["nodes"]],
        "materials": len(doc["materials"]),
        "triangles": total_tris,
        "bounds_m": (g_min, g_max),
    }


class Export3DTests(unittest.TestCase):
    def test_step_ap214_and_glb_roundtrip_stepped_pcb_with_holes_and_components(self):
        design = _sample_design()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            design_path = root / "design.json"
            design_path.write_text(json.dumps(design), encoding="utf-8")
            step_path = root / "board.step"
            glb_path = root / "board.glb"

            summary = export_3d.export_mechanical(
                design_path,
                step_out=step_path,
                glb_out=glb_path,
                name="test_pcie_8L",
                heatsink=True,
                bracket=True,
            )
            self.assertEqual(summary["board_mm"], [96.0, 68.0, 1.6])
            self.assertEqual(summary["outline_vertices"], 12)
            self.assertEqual(summary["npth_holes"], 4)
            self.assertEqual(summary["qualified"], False)
            self.assertEqual(summary["measured"], False)

            step_info = _verify_step_integrity(step_path.read_text(encoding="ascii"))
            # 4 NPTH bores + CR2032 coin battery cylinder = >=5 cylindrical surfaces
            self.assertGreaterEqual(step_info["cylinders"], 5)
            # PCB + BGA(substrate+die+TIM+base+10 fins) + RJ45 + USBC + CR2032 + cap + bracket strips
            self.assertGreaterEqual(step_info["solids"], 25)
            b_lo, b_hi = step_info["bounds_mm"]
            self.assertLessEqual(b_lo[0], -1.0)  # PCIe rear bracket at x=-1.15 mm
            self.assertAlmostEqual(b_hi[0], 96.0, places=2)
            self.assertGreaterEqual(b_hi[2], 14.0)  # Bracket / RJ45 height

            glb_info = _verify_glb_integrity(glb_path.read_bytes())
            self.assertIn("PCB_Substrate", glb_info["nodes"])
            self.assertIn("U_SOC", glb_info["nodes"])
            self.assertIn("J_ETH", glb_info["nodes"])
            self.assertIn("BT_RTC", glb_info["nodes"])
            self.assertIn("PCIe_Bracket", glb_info["nodes"])
            self.assertGreater(glb_info["triangles"], 400)
            # Board width in meters (~97.15 mm with bracket)
            span_x_m = glb_info["bounds_m"][1][0] - glb_info["bounds_m"][0][0]
            self.assertGreater(span_x_m, 0.095)
            self.assertLess(span_x_m, 0.105)

    def test_right_angle_tact_btn_horizontal_axes_and_vertical_compat(self):
        parts = [
            {
                "id": "SW_MX", "mpn": "PWR-BTN-TACT-SW", "at": [10000, 10000], "rot": 0, "bottom": False,
                "package": {
                    "kind": "TACT_BTN_RA_SMD", "body": [4400, 3400], "height": 2600,
                    "source": {"actuation_axis": "-x"},
                    "lands": {"p": {"size": [900, 900]}},
                    "sites": [["1", "A", "passive", [1400, -1150], "p"], ["2", "B", "passive", [1400, 1150], "p"]],
                },
            },
            {
                "id": "SW_PX", "mpn": "PWR-BTN-TACT-SW", "at": [20000, 10000], "rot": 0, "bottom": False,
                "package": {
                    "kind": "TACT_BTN_RA_SMD", "body": [4400, 3400], "height": 2600,
                    "source": {"actuation_axis": "+x"},
                    "lands": {"p": {"size": [900, 900]}},
                    "sites": [["1", "A", "passive", [-1400, -1150], "p"], ["2", "B", "passive", [-1400, 1150], "p"]],
                },
            },
            {
                "id": "SW_MY", "mpn": "PWR-BTN-TACT-SW", "at": [30000, 10000], "rot": 0, "bottom": False,
                "package": {
                    "kind": "TACT_BTN_SIDE_SMD", "body": [3400, 4400], "height": 2600,
                    "source": {"actuation_axis": "-y"},
                    "lands": {"p": {"size": [900, 900]}},
                    "sites": [["1", "A", "passive", [-1150, 1400], "p"], ["2", "B", "passive", [1150, 1400], "p"]],
                },
            },
            {
                "id": "SW_PY", "mpn": "PWR-BTN-TACT-SW", "at": [40000, 10000], "rot": 0, "bottom": False,
                "package": {
                    "kind": "TACT_BTN_SIDE_SMD", "body": [3400, 4400], "height": 2600,
                    "source": {"actuation_axis": "+y"},
                    "lands": {"p": {"size": [900, 900]}},
                    "sites": [["1", "A", "passive", [-1150, -1400], "p"], ["2", "B", "passive", [1150, -1400], "p"]],
                },
            },
            {
                "id": "SW_FALLBACK_RA", "mpn": "SW-RA", "at": [10000, 20000], "rot": 0, "bottom": False,
                "package": {
                    "kind": "TACT_BTN_RA_SMD", "body": [4400, 3400], "height": 2600,
                    "source": {},
                    "lands": {"p": {"size": [900, 900]}},
                    "sites": [["1", "A", "passive", [1400, -1150], "p"], ["2", "B", "passive", [1400, 1150], "p"]],
                },
            },
            {
                "id": "SW_VERT", "mpn": "PTS645", "at": [20000, 20000], "rot": 0, "bottom": False,
                "package": {
                    "kind": "TACT_BTN_SMD", "body": [4400, 3200], "height": 2600,
                    "source": {"actuation_axis": "+z"},
                    "lands": {"p": {"size": [900, 1200]}},
                    "sites": [["1", "A", "passive", [-1800, 0], "p"], ["2", "B", "passive", [1800, 0], "p"]],
                },
            },
        ]
        design = {
            "laminate": {"nominal_board_um": 1600, "entry": 8160},
            "board": {
                "size": [50000, 30000],
                "line": 120,
                "gap": 120,
                "copper": [35, 35],
                "dielectric": [1530],
                "npth": [],
                "parts": parts,
            },
            "routes": [],
        }
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dp = root / "design.json"
            dp.write_text(json.dumps(design), encoding="utf-8")
            sp = root / "tact.step"
            gp = root / "tact.glb"
            summary = export_3d.export_mechanical(
                dp, step_out=sp, glb_out=gp, name="tact_axes", heatsink=False, bracket=False
            )
            self.assertTrue(summary["envelope_check"]["ok"], summary["envelope_check"])
            self.assertEqual(summary["envelope_check"]["max_overhang_mm"], 0.0)
            step_text = sp.read_text(encoding="ascii")
            info = _verify_step_integrity(step_text)
            # Only SW_VERT (4 corner bosses + 1 top cylindrical cap = 5 cylinders); zero on RA switches
            self.assertEqual(info["cylinders"], 5)
            for pid in ("SW_MX", "SW_PX", "SW_MY", "SW_PY", "SW_FALLBACK_RA"):
                for sub in ("HOUSING", "SHIELD_TOP", "SHIELD_L", "SHIELD_R", "CAP_SIDE"):
                    self.assertIn(f"{pid} (", step_text)
                    self.assertRegex(step_text, rf"{pid} \([^)]+\)_{sub}")
                self.assertNotRegex(step_text, rf"{pid} \([^)]+\)_CAP'")
            self.assertRegex(step_text, r"SW_VERT \([^)]+\)_CAP'")
            glb_info = _verify_glb_integrity(gp.read_bytes())
            for pid in ("SW_MX", "SW_PX", "SW_MY", "SW_PY", "SW_FALLBACK_RA", "SW_VERT"):
                self.assertIn(pid, glb_info["nodes"])

    def test_hdmi_trapezoidal_and_usbc_stadium_profiles_and_cadquery_validity(self):
        parts = [
            {
                "id": "J_USBC", "mpn": "USB4110-GF-A", "at": [12400, 5000], "rot": 0, "bottom": False,
                "package": {
                    "kind": "USBC_16P_SMD", "body": [9800, 8600], "height": 3260,
                    "source": {"connector": True, "connector_style": "shielded_io"},
                    "lands": {"p": {"size": [350, 1200]}},
                    "sites": [["1", "VBUS1", "passive", [-3000, 3654], "p"], ["2", "GND1", "passive", [3000, 3654], "p"]],
                },
            },
            {
                "id": "J_HDMI0", "mpn": "MICRO-HDMI-D-SMD", "at": [26000, 5000], "rot": 0, "bottom": False,
                "package": {
                    "kind": "MICRO_HDMI_SMD", "body": [7400, 7400], "height": 3200,
                    "source": {"connector": True, "connector_style": "shielded_io"},
                    "lands": {"p": {"size": [420, 1400]}},
                    "sites": [["1", "CLK_P", "passive", [-2000, 2400], "p"], ["2", "CLK_N", "passive", [2000, 2400], "p"]],
                },
            },
            {
                "id": "J_HDMI_STD", "mpn": "HDMI-A-19P-SMD", "at": [44000, 7000], "rot": 90, "bottom": False,
                "package": {
                    "kind": "HDMI_A_SMD", "body": [15400, 11400], "height": 6200,
                    "source": {"connector": True, "connector_style": "shielded_io"},
                    "lands": {"p": {"size": [400, 1600]}},
                    "sites": [["1", "D0_P", "passive", [-4000, 4500], "p"], ["2", "D0_N", "passive", [4000, 4500], "p"]],
                },
            },
            {
                "id": "J_HDMI_BOT", "mpn": "MICRO-HDMI-D-SMD", "at": [26000, 20000], "rot": 180, "bottom": True,
                "package": {
                    "kind": "MICRO_HDMI_SMD", "body": [7400, 7400], "height": 3200,
                    "source": {"connector": True, "connector_style": "shielded_io"},
                    "lands": {"p": {"size": [420, 1400]}},
                    "sites": [["1", "CLK_P", "passive", [-2000, 2400], "p"], ["2", "CLK_N", "passive", [2000, 2400], "p"]],
                },
            },
            {
                "id": "J_XH4", "mpn": "B4B-XH-A", "at": [52000, 20000], "rot": 90, "bottom": False,
                "package": {
                    "kind": "JST_XH_4P", "body": [12400, 5800], "height": 7000,
                    "source": {},
                    "lands": {"p": {"size": [1500, 1500]}},
                    "sites": [
                        ["1", "P1", "passive", [-3750, 0], "p"],
                        ["2", "P2", "passive", [-1250, 0], "p"],
                        ["3", "P3", "passive", [1250, 0], "p"],
                        ["4", "P4", "passive", [3750, 0], "p"],
                    ],
                },
            },
            {
                "id": "J_XH4_RA", "mpn": "S4B-XH-A", "at": [50000, 7000], "rot": 90, "bottom": False,
                "package": {
                    "kind": "JST_XH_4P_RA", "body": [12400, 11500], "height": 6100,
                    "source": {"connector": True},
                    "lands": {"p": {"size": [1700, 1700]}},
                    "sites": [
                        ["1", "P1", "passive", [-3750, 3450], "p"],
                        ["2", "P2", "passive", [-1250, 3450], "p"],
                        ["3", "P3", "passive", [1250, 3450], "p"],
                        ["4", "P4", "passive", [3750, 3450], "p"],
                    ],
                },
            },
        ]
        design = {
            "laminate": {"nominal_board_um": 1600, "entry": 8160},
            "board": {
                "size": [60000, 30000],
                "line": 120,
                "gap": 120,
                "copper": [35, 35],
                "dielectric": [1530],
                "npth": [],
                "parts": parts,
            },
            "routes": [],
        }
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dp = root / "design.json"
            dp.write_text(json.dumps(design), encoding="utf-8")
            sp = root / "ports.step"
            gp = root / "ports.glb"
            summary = export_3d.export_mechanical(
                dp, step_out=sp, glb_out=gp, name="hdmi_usbc_profiles", heatsink=False, bracket=False
            )
            self.assertTrue(summary["envelope_check"]["ok"], summary["envelope_check"])
            self.assertEqual(summary["envelope_check"]["max_overhang_mm"], 0.0)

            step_text = sp.read_text(encoding="ascii")
            _verify_step_integrity(step_text)

            # Parse STEP solid points to verify exact geometric cross-sections
            defined: dict[int, str] = {}
            for ln in step_text.splitlines():
                m = re.match(r"^#(\d+)=(.+);$", ln.strip())
                if m:
                    defined[int(m.group(1))] = m.group(2)

            def _solid_pts(solid_eid: int) -> list[list[float]]:
                pts: list[list[float]] = []
                stack = [solid_eid]
                seen: set[int] = set()
                while stack:
                    cur = stack.pop()
                    if cur in seen:
                        continue
                    seen.add(cur)
                    body = defined[cur]
                    if body.startswith("CARTESIAN_POINT("):
                        pm = re.match(r"^CARTESIAN_POINT\('[^']*',\(([^)]+)\)\)$", body)
                        if pm:
                            pts.append([float(x) for x in pm.group(1).split(",")])
                    for ref in re.findall(r"#(\d+)", body):
                        stack.append(int(ref))
                return pts

            solids_by_name = {}
            for eid, body in defined.items():
                if body.startswith("MANIFOLD_SOLID_BREP("):
                    sname = body.split("'")[1]
                    solids_by_name[sname] = eid

            # Micro-HDMI: verify 6 wall segments + bottom clearly narrower than top + 45-deg bevel walls
            for wall_tag in ("WALL_BOT", "WALL_BR", "WALL_R", "WALL_TOP", "WALL_L", "WALL_BL"):
                self.assertIn(f"J_HDMI0 (MICRO-HDMI-D-SMD)_SHELL_{wall_tag}", solids_by_name)
            self.assertIn("J_HDMI0 (MICRO-HDMI-D-SMD)_SHELL_BACK", solids_by_name)
            self.assertIn("J_HDMI0 (MICRO-HDMI-D-SMD)_INSULATOR", solids_by_name)
            self.assertIn("J_HDMI0 (MICRO-HDMI-D-SMD)_TONGUE", solids_by_name)

            bot_pts = _solid_pts(solids_by_name["J_HDMI0 (MICRO-HDMI-D-SMD)_SHELL_WALL_BOT"])
            top_pts = _solid_pts(solids_by_name["J_HDMI0 (MICRO-HDMI-D-SMD)_SHELL_WALL_TOP"])
            bot_w = max(p[0] for p in bot_pts) - min(p[0] for p in bot_pts)
            top_w = max(p[0] for p in top_pts) - min(p[0] for p in top_pts)
            self.assertAlmostEqual(top_w, 6.45, places=2)
            self.assertAlmostEqual(bot_w, 6.45 - 2 * 0.85, places=2)
            self.assertLess(bot_w, top_w - 1.2)

            # Verify 45-degree bevel wall spans equal |dx| and |dz| on outer diagonal
            br_pts = _solid_pts(solids_by_name["J_HDMI0 (MICRO-HDMI-D-SMD)_SHELL_WALL_BR"])
            br_dx = max(p[0] for p in br_pts) - min(p[0] for p in br_pts)
            br_dz = max(p[2] for p in br_pts) - min(p[2] for p in br_pts)
            self.assertGreater(br_dx, 0.80)
            self.assertAlmostEqual(br_dx, br_dz, places=2)

            # Standard HDMI Type-A (rot=90 -> local U aligns with world Y)
            std_bot_pts = _solid_pts(solids_by_name["J_HDMI_STD (HDMI-A-19P-SMD)_SHELL_WALL_BOT"])
            std_top_pts = _solid_pts(solids_by_name["J_HDMI_STD (HDMI-A-19P-SMD)_SHELL_WALL_TOP"])
            std_bot_w = max(p[1] for p in std_bot_pts) - min(p[1] for p in std_bot_pts)
            std_top_w = max(p[1] for p in std_top_pts) - min(p[1] for p in std_top_pts)
            self.assertAlmostEqual(std_top_w, 14.8, places=2)
            self.assertLess(std_bot_w, std_top_w - 3.0)

            # USB-C: verify multi-segment rounded stadium wall (>8 walls), symmetric top/bottom, curved end span
            usbc_walls = [k for k in solids_by_name if k.startswith("J_USBC (USB4110-GF-A)_SHELL_WALL_")]
            self.assertGreaterEqual(len(usbc_walls), 12)
            self.assertIn("J_USBC (USB4110-GF-A)_SHELL_BACK", solids_by_name)
            self.assertIn("J_USBC (USB4110-GF-A)_TONGUE", solids_by_name)
            usbc_all_pts = [pt for k in usbc_walls for pt in _solid_pts(solids_by_name[k])]
            z_min_u = min(p[2] for p in usbc_all_pts)
            z_max_u = max(p[2] for p in usbc_all_pts)
            z_mid_u = 0.5 * (z_min_u + z_max_u)
            top_flat_xs = [p[0] for p in usbc_all_pts if abs(p[2] - z_max_u) < 0.02]
            bot_flat_xs = [p[0] for p in usbc_all_pts if abs(p[2] - z_min_u) < 0.02]
            mid_xs = [p[0] for p in usbc_all_pts if abs(p[2] - z_mid_u) < 0.35]
            top_flat_w = max(top_flat_xs) - min(top_flat_xs)
            bot_flat_w = max(bot_flat_xs) - min(bot_flat_xs)
            mid_full_w = max(mid_xs) - min(mid_xs)
            self.assertAlmostEqual(top_flat_w, bot_flat_w, places=2)
            self.assertAlmostEqual(mid_full_w, 8.94, places=2)
            self.assertLess(top_flat_w, mid_full_w - 2.0)  # Stadium ends visibly round inward at top & bottom

            # Verify det < 0 mirrored transform produces a valid watertight solid too
            mirror_step = export_3d.StepAP214Builder("mirror_test")
            mirror_xf = lambda u, v, z: (-u, v, z)
            prof = export_3d._hdmi_uz_profile(3.2, 0.2, 3.0, 0.8)
            mirror_step.add_xz_prism("MIRROR_HDMI", mirror_xf, prof, -3.0, 2.0, (0.7, 0.7, 0.7))
            mirror_path = root / "mirror.step"
            mirror_path.write_text(mirror_step.build(), encoding="ascii")
            _verify_step_integrity(mirror_path.read_text(encoding="ascii"))

            # Verify right-angle S4B-XH-A emits horizontal shroud + horizontal pins (dx >> dz) vs vertical B4B-XH-A (dz >> dx)
            for sub in ("BASE", "WALL_L", "WALL_R", "WALL_BACK", "TOP_REAR", "TOP_FL", "TOP_FR", "PIN0", "PIN3"):
                self.assertIn(f"J_XH4_RA (S4B-XH-A)_{sub}", solids_by_name)
            ra_pin0 = _solid_pts(solids_by_name["J_XH4_RA (S4B-XH-A)_PIN0"])
            ra_dx = max(p[0] for p in ra_pin0) - min(p[0] for p in ra_pin0)
            ra_dz = max(p[2] for p in ra_pin0) - min(p[2] for p in ra_pin0)
            self.assertGreater(ra_dx, 4.0)
            self.assertAlmostEqual(ra_dz, 0.64, places=2)
            v_pin0 = _solid_pts(solids_by_name["J_XH4 (B4B-XH-A)_PIN0"])
            v_dx = max(p[0] for p in v_pin0) - min(p[0] for p in v_pin0)
            v_dz = max(p[2] for p in v_pin0) - min(p[2] for p in v_pin0)
            self.assertAlmostEqual(v_dx, 0.64, places=2)
            self.assertGreater(v_dz, 4.0)

            glb_info = _verify_glb_integrity(gp.read_bytes())
            for pid in ("J_USBC", "J_HDMI0", "J_HDMI_STD", "J_HDMI_BOT", "J_XH4", "J_XH4_RA"):
                self.assertIn(pid, glb_info["nodes"])

            # Real OpenCASCADE / CadQuery B-Rep validity verification when CadQuery is available
            try:
                import cadquery as cq  # type: ignore
            except ImportError:
                cq = None
            if cq is not None:
                for step_file in (sp, mirror_path):
                    shape = cq.importers.importStep(str(step_file))
                    cq_solids = shape.solids().vals()
                    self.assertGreater(len(cq_solids), 0)
                    for solid in cq_solids:
                        self.assertTrue(solid.isValid(), f"Invalid OpenCASCADE solid in {step_file.name}")
                        self.assertGreater(solid.Volume(), 0.0, f"Inverted/zero volume solid in {step_file.name}")


if __name__ == "__main__":
    unittest.main()
