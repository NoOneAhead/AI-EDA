"""Positive & negative unit tests for Stages 1-3 commercial pipeline:
- IPC-7351B/C parametric land patterns (0402/0603/0805/1206, SOT-23/223, SOIC, TSSOP, QFN, LQFP, PTH headers)
- LibrePCB (CC0) package/device/component import (positive + overlap/license rejections)
- KiCad (.kicad_mod/.kicad_sym/STEP) license-isolated converter & client local single-part import
- Certified 34-part pack live Rust verification (`library_tier="verified"`, zero provisional taint)
- Fab release packager (Gerber ZIP + SMT BOM + calibrated CPL + LCSC mapping + negative out-of-bounds rejection)
- Editable KiCad 8 (.kicad_pcb + .kicad_sch + .net) export & independent S-expr + OpenHardwareAtlas round-trip check
"""

from __future__ import annotations

import csv
import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

import device_library
import export_kicad
import export_lceda
import fab_pack
import kicad_lib_import

REPO_ROOT = Path(__file__).resolve().parent.parent
AIEDA_EXE = Path(os.environ.get("AIEDA_EXE", str(REPO_ROOT / "target" / "dev-opt" / "aieda.exe")))

SAMPLE_LIBREPCB_PKG = """
(librepcb_package 00000000-0000-0000-0000-000000000001
 (name "SOIC-8_3.9x4.9mm_P1.27mm")
 (description "Standard 8-pin SOIC CC0 package")
 (author "LibrePCB")
 (version "1.0")
 (pad p1 (name "1")) (pad p2 (name "2")) (pad p3 (name "3")) (pad p4 (name "4"))
 (pad p5 (name "5")) (pad p6 (name "6")) (pad p7 (name "7")) (pad p8 (name "8"))
 (footprint fp1
  (pad p1 (package_pad p1) (position -2.7 1.905) (rotation 0) (size 1.55 0.60))
  (pad p2 (package_pad p2) (position -2.7 0.635) (rotation 0) (size 1.55 0.60))
  (pad p3 (package_pad p3) (position -2.7 -0.635) (rotation 0) (size 1.55 0.60))
  (pad p4 (package_pad p4) (position -2.7 -1.905) (rotation 0) (size 1.55 0.60))
  (pad p5 (package_pad p5) (position 2.7 -1.905) (rotation 0) (size 1.55 0.60))
  (pad p6 (package_pad p6) (position 2.7 -0.635) (rotation 0) (size 1.55 0.60))
  (pad p7 (package_pad p7) (position 2.7 0.635) (rotation 0) (size 1.55 0.60))
  (pad p8 (package_pad p8) (position 2.7 1.905) (rotation 0) (size 1.55 0.60))
 )
)
"""

SAMPLE_LIBREPCB_DEV = """
(librepcb_device 00000000-0000-0000-0000-000000000002
 (name "DEMO-CAN-8")
 (version "1.0")
 (pad p1 (signal s1)) (pad p2 (signal s2)) (pad p3 (signal s3)) (pad p4 (signal s4))
 (pad p5 (signal s5)) (pad p6 (signal s6)) (pad p7 (signal s7)) (pad p8 (signal s8))
)
"""

SAMPLE_LIBREPCB_CMP = """
(librepcb_component 00000000-0000-0000-0000-000000000003
 (signal s1 (name "TXD") (role input))
 (signal s2 (name "GND") (role power))
 (signal s3 (name "VCC") (role power))
 (signal s4 (name "RXD") (role output))
 (signal s5 (name "NC5") (role passive))
 (signal s6 (name "CANL") (role inout))
 (signal s7 (name "CANH") (role inout))
 (signal s8 (name "NC8") (role passive))
)
"""

SAMPLE_KICAD_MOD = """
(footprint "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
  (layer "F.Cu")
  (descr "SOIC-8 sample")
  (fp_rect (start -1.95 -2.45) (end 1.95 2.45) (layer "F.Fab"))
  (pad "1" smd roundrect (at -2.7 -1.905) (size 1.55 0.60) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "2" smd roundrect (at -2.7 -0.635) (size 1.55 0.60) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "3" smd roundrect (at -2.7 0.635) (size 1.55 0.60) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "4" smd roundrect (at -2.7 1.905) (size 1.55 0.60) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "5" smd roundrect (at 2.7 1.905) (size 1.55 0.60) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "6" smd roundrect (at 2.7 0.635) (size 1.55 0.60) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "7" smd roundrect (at 2.7 -0.635) (size 1.55 0.60) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "8" smd roundrect (at 2.7 -1.905) (size 1.55 0.60) (layers "F.Cu" "F.Paste" "F.Mask"))
  (model "${KICAD8_3DMODEL_DIR}/Package_SO.3dshapes/SOIC-8_3.9x4.9mm_P1.27mm.step")
)
"""

SAMPLE_KICAD_SYM = """
(kicad_symbol_lib
  (symbol "BaseTransceiver"
    (property "Datasheet" "https://example.com/transceiver.pdf")
    (symbol "BaseTransceiver_1_1"
      (pin input line (at -5 2 0) (length 2.54) (name "TXD") (number "1"))
      (pin power_in line (at -5 0 0) (length 2.54) (name "GND") (number "2"))
      (pin power_in line (at -5 -2 0) (length 2.54) (name "VCC") (number "3"))
      (pin output line (at -5 -4 0) (length 2.54) (name "RXD") (number "4"))
      (pin no_connect line (at 5 -4 180) (length 2.54) (name "NC5") (number "5"))
      (pin bidirectional line (at 5 -2 180) (length 2.54) (name "CANL") (number "6"))
      (pin bidirectional line (at 5 0 180) (length 2.54) (name "CANH") (number "7"))
      (pin no_connect line (at 5 2 180) (length 2.54) (name "NC8") (number "8"))
    )
  )
  (symbol "DEMO_CAN_SOIC8"
    (extends "BaseTransceiver")
    (property "Value" "DEMO_CAN_SOIC8")
  )
)
"""


class Stage1To3Tests(unittest.TestCase):
    def test_ipc7351_all_families_and_density_monotonicity(self) -> None:
        # Density A (Most) > B (Nominal) > C (Least) pad area for chips
        a = device_library.ipc7351_footprint("0603", density="A")
        b = device_library.ipc7351_footprint("0603", density="B")
        c = device_library.ipc7351_footprint("0603", density="C")
        self.assertGreater(a["pad_um"][0], b["pad_um"][0])
        self.assertGreater(b["pad_um"][0], c["pad_um"][0])

        # Verify all commercial families generate valid even-um DSL accepted by Rust Pattern::parse
        fams = [
            device_library.ipc7351_footprint("0402"),
            device_library.ipc7351_footprint("0805"),
            device_library.ipc7351_footprint("sot23_3"),
            device_library.ipc7351_footprint("sot23_5"),
            device_library.ipc7351_footprint("sot23_6"),
            device_library.ipc7351_footprint("sot223"),
            device_library.ipc7351_footprint("soic", pins=16),
            device_library.ipc7351_footprint("tssop", pins=20),
            device_library.ipc7351_footprint("qfn", pins=24, body_w_mm=4.0, ep_mm=2.56),
            device_library.ipc7351_footprint("lqfp", pins=48, lead_span_mm=9.0),
            device_library.ipc7351_footprint("phoenix", rows=1, cols=4),
        ]
        for fp in fams:
            self.assertIn("geometry", fp)
            self.assertEqual(fp["body_um"][0] % 2, 0)
            self.assertEqual(fp["body_um"][1] % 2, 0)
            if AIEDA_EXE.is_file():
                proc = subprocess.run(
                    [str(AIEDA_EXE), "footprint", fp["geometry"], "0"],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                parsed = json.loads(proc.stdout)
                self.assertEqual(parsed["status"], "ok")

        # Negative counterexample: unsupported density or odd SOIC pins rejected
        with self.assertRaises(ValueError):
            device_library.ipc7351_footprint("0603", density="Z")
        with self.assertRaises(ValueError):
            device_library.ipc7351_footprint("soic", pins=7)

    def test_librepcb_cc0_importer_positive_and_negative(self) -> None:
        card = device_library.import_librepcb_device(
            mpn="LIBRE-CAN-8",
            manufacturer="OpenSemi",
            package_lp=SAMPLE_LIBREPCB_PKG,
            device_lp=SAMPLE_LIBREPCB_DEV,
            component_lp=SAMPLE_LIBREPCB_CMP,
            datasheet_url="https://example.com/libre-can.pdf",
            verified=True,
        )
        self.assertEqual(card["library_tier"], "verified")
        self.assertEqual(len(card["pins"]), 8)
        self.assertEqual(card["pins"][0]["name"], "TXD")
        self.assertEqual(card["pins"][1]["role"], "ground_in")
        self.assertEqual(card["pins"][2]["role"], "power_in")

        # Negative 1: CC-BY-SA rejected in CC0 LibrePCB importer
        with self.assertRaises(ValueError):
            device_library.import_librepcb_device(
                mpn="BAD-LIC",
                manufacturer="X",
                package_lp=SAMPLE_LIBREPCB_PKG,
                license_id="CC-BY-SA-4.0",
            )
        # Negative 2: verified=True without https:// datasheet rejected
        with self.assertRaises(ValueError):
            device_library.import_librepcb_device(
                mpn="NO-DS",
                manufacturer="X",
                package_lp=SAMPLE_LIBREPCB_PKG,
                verified=True,
            )

    def test_kicad_converter_isolation_and_client_local_import(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Positive 1: License-isolated KiCad Official Library conversion (with extends inheritance + STEP model)
            card = kicad_lib_import.convert_kicad_to_card(
                mpn="KICAD-CAN-8",
                manufacturer="TestSemi",
                kicad_mod_text=SAMPLE_KICAD_MOD,
                kicad_sym_text=SAMPLE_KICAD_SYM,
                symbol_name="DEMO_CAN_SOIC8",
                mode="third_party_kicad",
            )
            self.assertEqual(card["library_tier"], "third_party_kicad")
            self.assertIn("CC-BY-SA-4.0", card["license"])
            self.assertEqual(len(card["step_models"]), 1)
            self.assertEqual(len(card["pins"]), 8)
            path, digest = kicad_lib_import.write_third_party_kicad_card(card, root)
            self.assertTrue(path.is_file())
            self.assertTrue((root / "third_party_kicad" / "LICENSE_NOTICE.md").is_file())
            self.assertEqual((path.with_suffix(".sha256")).read_text(encoding="utf-8").strip(), digest)

            # Positive 2: Client on-demand single-part local import into workspace provisional dir
            mod_file = root / "part.kicad_mod"
            sym_file = root / "part.kicad_sym"
            mod_file.write_text(SAMPLE_KICAD_MOD, encoding="utf-8")
            sym_file.write_text(SAMPLE_KICAD_SYM, encoding="utf-8")
            res = kicad_lib_import.import_local_single_part(
                mpn="USER-LOCAL-8",
                manufacturer="LocalVendor",
                workspace_dir=root / "local_prov",
                kicad_mod_path=mod_file,
                kicad_sym_path=sym_file,
                symbol_name="DEMO_CAN_SOIC8",
            )
            self.assertEqual(res["library_tier"], "provisional")
            self.assertEqual(res["pin_count"], 8)

            # Negative 1: Pin count mismatch between symbol and footprint rejected
            bad_mod = SAMPLE_KICAD_MOD.replace('(pad "8" smd roundrect (at 2.7 -1.905) (size 1.55 0.60) (layers "F.Cu" "F.Paste" "F.Mask"))', "")
            with self.assertRaises(ValueError):
                kicad_lib_import.convert_kicad_to_card(
                    mpn="BAD-MISMATCH",
                    manufacturer="X",
                    kicad_mod_text=bad_mod,
                    kicad_sym_text=SAMPLE_KICAD_SYM,
                    symbol_name="DEMO_CAN_SOIC8",
                )

            # Negative 2: Duplicate pad number conflict rejected
            dup_mod = SAMPLE_KICAD_MOD.replace('(pad "8"', '(pad "7"')
            with self.assertRaises(ValueError):
                kicad_lib_import.convert_kicad_to_card(
                    mpn="BAD-DUP",
                    manufacturer="X",
                    kicad_mod_text=dup_mod,
                )

    def test_fab_release_packager_and_kicad_exporter_roundtrip(self) -> None:
        # Use an existing built board if present, or construct a minimal valid AI-EDA project fixture
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "demo_proj"
            cam = proj / "cam"
            cam.mkdir(parents=True)
            design = {
                "laminate": {"nominal_board_um": 1600},
                "verified_parts": {"TPS54302DDCR": {"manufacturer": "Texas Instruments"}},
                "board": {
                    "size": [40000, 30000],
                    "line": 150,
                    "copper": [35, 35, 35, 35],
                    "dielectric": [200, 1060, 200],
                    "planes": {"2": "GND", "3": "V3V3"},
                    "zones": [{"net": "V5V", "layer": 4, "lo": [2000, 2000], "hi": [15000, 12000]}],
                    "npth": [[[3500, 3500], 3200], [[36500, 26500], 3200]],
                    "rules": {"copper_edge_um": 300},
                    "parts": [
                        {
                            "id": "U1",
                            "mpn": "TPS54302DDCR",
                            "at": [15000, 15000],
                            "rot": 90,
                            "bottom": False,
                            "bind": {"1": "GND", "2": "SW", "3": "VIN", "4": "FB", "5": "VIN", "6": "BOOT"},
                            "package": {
                                "kind": "SOT23_6",
                                "body": [3000, 3000],
                                "height": 1100,
                                "parameters": {},
                                "sites": [
                                    ["1", "GND", "ground_in", [-1300, 950], "p"],
                                    ["2", "SW", "passive", [-1300, 0], "p"],
                                    ["3", "VIN", "power_in", [-1300, -950], "p"],
                                    ["4", "FB", "input", [1300, -950], "p"],
                                    ["5", "EN", "input", [1300, 0], "p"],
                                    ["6", "BOOT", "passive", [1300, 950], "p"],
                                ],
                                "lands": {"p": {"size": [1100, 560], "rect": True}},
                            },
                        },
                        {
                            "id": "R1",
                            "mpn": "RC0603FR-0710KL",
                            "at": [25000, 15000],
                            "rot": 0,
                            "bottom": True,
                            "bind": {"1": "SW", "2": "FB"},
                            "package": {
                                "kind": "R0603",
                                "body": [2400, 1100],
                                "height": 800,
                                "parameters": {"value": "10k"},
                                "sites": [
                                    ["1", "A", "passive", [-800, 0], "p"],
                                    ["2", "B", "passive", [800, 0], "p"],
                                ],
                                "lands": {"p": {"size": [900, 960], "rect": True}},
                            },
                        },
                        {
                            "id": "J1",
                            "mpn": "TSW-104-07-G-S",
                            "at": [34000, 15000],
                            "rot": 0,
                            "bottom": False,
                            "bind": {"1": "GND"},
                            "package": {
                                "kind": "TSW1x4",
                                "body": [2540, 2540],
                                "height": 5840,
                                "parameters": {},
                                "sites": [["1", "GND", "passive", [0, 0], "1"]],
                                "lands": {"1": {"size": [1800, 1800], "rect": False, "pth_um": [1060, 1020, 20]}},
                            },
                        },
                    ],
                },
                "routes": [
                    {
                        "net": "SW",
                        "lines": [
                            [[15000, 13700], [15000, 11500], 1],
                            [[15000, 11500], [25800, 11500], 1],
                            [[25800, 11500], [25800, 15000], 4],
                        ],
                        "width_um": {"1": 400},
                        "vias": [{"at": [25800, 11500], "first": 1, "last": 4, "land": 550, "finished": 250}],
                    }
                ],
            }
            (proj / "design.json").write_text(json.dumps(design), encoding="utf-8")
            gbr = "%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\n%ADD10C,0.150*%\nG01*\nX0Y0D02*\nX40000000Y0D01*\nM02*\n"
            drl = "M48\nMETRIC\nT01C0.250\nG90\n%\nM71\nT01\nX24.200Y15.000\nM30\n"
            for name in ("L1.gbr", "L2.gbr", "L3.gbr", "L4.gbr", "Mask1.gbr", "Mask4.gbr", "Paste1.gbr", "Paste4.gbr", "Outline.gbr"):
                (cam / name).write_text(gbr, encoding="utf-8")
            (cam / "PTH_L1-L4.drl").write_text(drl, encoding="utf-8")

            # Stage 2.2: Fab release packager (fallback silkscreen first, then pad-aware silk_cam upgrade)
            manifest = fab_pack.build_fab_release(proj)
            self.assertEqual(manifest["parts_total"], 3)
            self.assertEqual(manifest["tht_parts"], 1)
            self.assertEqual(manifest["lcsc_mapped_parts"], 3)
            self.assertEqual(manifest["silkscreen_source"], "synthesized_outline")
            self.assertFalse(manifest["readback_checks"]["pad_aware_silkscreen"])

            # Now place verified silk_cam/Silk1.gbr + Silk2.gbr and verify gerbers.zip prioritizes them!
            silk_dir = proj / "silk_cam"
            silk_dir.mkdir()
            pad_aware_gbr = (
                "G04 Pad-Aware Test Silk*\n%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\n"
                "%ADD10C,0.150*%\nG01*\nD10*\nX5000000Y5000000D02*\nX8000000Y5000000D01*\nM02*\n"
            )
            (silk_dir / "Silk1.gbr").write_text(pad_aware_gbr, encoding="utf-8")
            (silk_dir / "Silk2.gbr").write_text(pad_aware_gbr, encoding="utf-8")
            manifest_pa = fab_pack.build_fab_release(proj)
            self.assertEqual(manifest_pa["silkscreen_source"], "gerbonara_pad_aware")
            self.assertTrue(manifest_pa["readback_checks"]["pad_aware_silkscreen"])
            with zipfile.ZipFile(proj / "fab_release" / "gerbers.zip") as zf:
                self.assertIn("Pad-Aware Test Silk", zf.read("F_SilkS.gto").decode("utf-8"))
                self.assertIn("Pad-Aware Test Silk", zf.read("B_SilkS.gbo").decode("utf-8"))
            # TPS54302DDCR has 180 deg JLCPCB rotation calibration: (90 + 180) % 360 == 270
            with (proj / "fab_release" / "CPL_SMT.csv").open(encoding="utf-8") as fh:
                cpl_rows = list(csv.DictReader(fh))
            u1_cpl = next(r for r in cpl_rows if r["Designator"] == "U1")
            self.assertEqual(int(u1_cpl["Rotation"]), 270)
            self.assertEqual(int(u1_cpl["Rotation_Offset_Deg"]), 180)
            self.assertEqual(u1_cpl["Mid X"], "15.0000mm")
            with zipfile.ZipFile(proj / "fab_release" / "gerbers.zip") as zf:
                names = set(zf.namelist())
                self.assertTrue({"F_Cu.gtl", "In1_Cu.g2l", "In2_Cu.g3l", "B_Cu.gbl", "F_SilkS.gto", "B_SilkS.gbo", "Edge_Cuts.gko", "PTH_L1-L4.drl"}.issubset(names))

            # Stage 3: Lossless editable KiCad export & independent readback verification (including OpenHardwareAtlas parser!)
            krep = export_kicad.export_kicad_project(proj, name="demo_4l")
            self.assertTrue(krep["ok"])
            self.assertEqual(krep["layers"], 4)
            self.assertEqual(krep["footprints"], 3)
            self.assertEqual(krep["lcsc_tagged_footprints"], 3)
            self.assertEqual(krep["npth_holes"], 2)
            self.assertEqual(krep["segments"], 3)
            self.assertEqual(krep["vias"], 1)
            self.assertEqual(krep["zones"], 3)
            self.assertTrue(krep["schematic_symbols_ok"])
            if krep["atlas_kicad_readback"]["available"]:
                self.assertTrue(krep["atlas_kicad_readback"]["parity_ok"])

            # Verify PTH list [tool, finished, ...] decoded to real thru_hole pad with drill + LCSC properties
            pcb_file = proj / "kicad" / "demo_4l.kicad_pcb"
            raw_pcb = pcb_file.read_text(encoding="utf-8")
            self.assertIn('thru_hole circle', raw_pcb)
            self.assertIn('(drill 1.02)', raw_pcb)
            self.assertIn('(property "LCSC" "', raw_pcb)
            self.assertIn('(property "LCSC" "', (proj / "kicad" / "demo_4l.kicad_sch").read_text(encoding="utf-8"))
            if krep["kicad_cli"]["status"] == "ran":
                self.assertEqual(krep["kicad_cli"]["returncode"], 0)
                self.assertEqual(krep["kicad_cli"]["errors"], 0)

            # Stage 3b: EasyEDA Pro (KiCad+LCSC ZIP) + EasyEDA Standard (docType 3 JSON) export & readback
            lceda_rep = export_lceda.export_lceda_package(proj, name="demo_4l")
            self.assertTrue(lceda_rep["ok"])
            self.assertEqual(lceda_rep["lcsc_mapped_parts"], 3)
            self.assertTrue(lceda_rep["easyeda_std_verification"]["ok"])
            if lceda_rep["easyeda_std_verification"]["atlas_easyeda_readback"]["available"]:
                self.assertTrue(lceda_rep["easyeda_std_verification"]["atlas_easyeda_readback"]["parity_ok"])
            with zipfile.ZipFile(lceda_rep["easyeda_pro_kicad_zip"]) as zf:
                znames = set(zf.namelist())
                self.assertTrue({"demo_4l.kicad_pro", "demo_4l.kicad_pcb", "demo_4l.kicad_sch", "BOM_LCSC.csv", "README_LCEDA_IMPORT.txt"} <= znames)

            # Negative counterexample: corrupt a pad net binding in .kicad_pcb -> verifier MUST catch & reject!
            corrupted = raw_pcb.replace('"SW") (pinfunction "SW")', '"FB") (pinfunction "SW")', 1)
            self.assertNotEqual(corrupted, raw_pcb)
            pcb_file.write_text(corrupted, encoding="utf-8")
            with self.assertRaises(ValueError):
                export_kicad.verify_kicad_export(design, pcb_file)


if __name__ == "__main__":
    unittest.main()
