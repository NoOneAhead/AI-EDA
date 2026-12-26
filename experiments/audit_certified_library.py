"""Commercial Coverage Auditor for AI-EDA Certified Device Library & Built Project BOMs.

Scans `library/certified/devices/*.json` against verified public MPN -> LCSC
mappings in `experiments/fab_pack.py` (`DEFAULT_SMT_MAP`), and optionally audits
any built project's `fab_release/BOM_SMT.csv` (+ `design.json` parity).

Honesty policy:
  - Never guesses, interpolates, or fabricates LCSC order codes.
  - Unmapped certified devices and unmapped BOM entries are listed verbatim for
    procurement / library verification against official distributor catalogs.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

EXP_DIR = Path(__file__).resolve().parent
REPO_ROOT = EXP_DIR.parent
if str(EXP_DIR) not in sys.path:
    sys.path.insert(0, str(EXP_DIR))

import fab_pack


def classify_certified_card(card: dict[str, Any]) -> str:
    """Classify a certified device card into a commercial procurement category."""
    mpn = str(card.get("mpn") or "").upper()
    pkg = str(card.get("package") or "").upper()
    params = card.get("parameters") if isinstance(card.get("parameters"), dict) else {}
    ptype = str(params.get("type") or "").lower()
    iface = str(params.get("interface") or "").upper()

    # 1. Passives (resistors, capacitors, inductors, ferrite beads)
    if ptype in ("inductor", "ferrite_bead") or re.match(
        r"^(?:R0\d|R1\d|R2\d|C0\d|C1\d|C2\d|IND|FB0)", pkg
    ):
        return "passive"

    # 2. Connectors & electro-mechanical switches
    if ptype in ("connector", "tact_switch", "socket", "switch") or re.search(
        r"PHOENIX|JST_XH|TSW|USBC|RJ45|MICROSD|DC_JACK|TACT", pkg
    ):
        return "connector_electromech"

    # 3. MCUs & wireless SoC modules
    if "core" in params or "wireless" in params or re.match(r"^(?:STM32|RP2040|ESP32)", mpn):
        return "mcu_wireless"

    # 4. Protection, ESD, discrete semiconductors, LEDs
    if (
        "esd_kv" in params
        or "vwm_v" in params
        or "pppm_w" in params
        or ptype in ("esd_diode", "nmos", "pmos", "schottky", "switching_diode", "dual_series_schottky")
        or pkg.startswith("LED")
        or "ESD" in iface
    ):
        return "protection_discrete"

    # 5. LDOs & voltage references / shunt regulators
    if (
        "vout_mv" in params
        or "vref_mv" in params
        or ptype == "shunt_regulator"
        or re.match(r"^(?:AP2112|AMS1117|LM1117|XC6206|TLV755|REF30|TL431)", mpn)
    ):
        return "ldo_vref"

    # 6. Switching PMICs, battery chargers, isolated DC-DC, gate drivers
    if (
        "fsw_khz" in params
        or "ichg_max_ma" in params
        or "isolation_vdc" in params
        or ptype == "low_side_gate_driver"
        or re.match(r"^(?:TPS54|TPS56|TPS62|MP23|LMR5|BQ24|TP4056|B0505|UCC27)", mpn)
    ):
        return "pmic_power"

    # 7. Memory, crystals, MEMS oscillators, RTCs
    if (
        "freq_mhz" in params
        or "freq_khz" in params
        or "capacity_mbit" in params
        or "capacity_kbit" in params
        or ptype == "mems_oscillator"
        or iface in ("QSPI_FLASH", "I2C_EEPROM", "I2C_RTC")
        or pkg.startswith(("XTAL", "OSC"))
    ):
        return "memory_clock_rtc"

    # 8. Sensors, op-amps, ADCs, power monitors
    if (
        "sensor" in params
        or "gbw_khz" in params
        or "vos_max_uv" in params
        or "vbus_max_v" in params
        or ("bits" in params and "channels" in params)
    ):
        return "sensor_analog"

    # 9. Communication interfaces & galvanic isolators
    if (
        iface in ("USB_UART", "CAN", "CAN_FD", "ISO_CAN_FD", "RS485", "RS232", "SPI_CAN", "RMII_100M")
        or "isolation_vrms" in params
        or ptype == "optocoupler"
    ):
        return "interface_isolation"

    return "other"


def _lookup_lcsc(
    mpn: str,
    stem: str,
    order_mpn: str | None,
    smt_map: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    for key in (mpn, order_mpn or "", stem):
        if key and key in smt_map:
            entry = smt_map[key]
            if isinstance(entry, dict) and str(entry.get("lcsc") or "").strip():
                return entry
    return None


def audit_certified_library(
    devices_dir: Path | None = None,
    smt_map: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Audit all JSON device cards in `library/certified/devices` against verified LCSC mappings."""
    dev_dir = devices_dir or (REPO_ROOT / "library" / "certified" / "devices")
    mapping = fab_pack.DEFAULT_SMT_MAP if smt_map is None else smt_map
    if not dev_dir.is_dir():
        raise FileNotFoundError(f"Certified devices directory not found: {dev_dir}")

    card_files = sorted(dev_dir.glob("*.json"))
    cat_stats: dict[str, dict[str, int]] = defaultdict(
        lambda: {"total": 0, "lcsc_mapped": 0, "lcsc_unmapped": 0, "lcsc_basic": 0, "lcsc_extended": 0}
    )

    mapped_count = 0
    basic_count = 0
    extended_count = 0
    sha_ok = 0
    sha_missing = 0
    sha_mismatch: list[str] = []
    unmapped_devices: list[dict[str, Any]] = []

    for path in card_files:
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        sha_file = path.with_suffix(".sha256")
        if sha_file.is_file():
            expected = sha_file.read_text(encoding="utf-8").strip().split()[0].lower()
            if expected == digest:
                sha_ok += 1
            else:
                sha_mismatch.append(path.stem)
        else:
            sha_missing += 1

        card = json.loads(raw.decode("utf-8"))
        mpn = str(card.get("mpn") or path.stem)
        params = card.get("parameters") if isinstance(card.get("parameters"), dict) else {}
        order_mpn = str(params.get("order_mpn") or "") or None
        category = classify_certified_card(card)

        cat_stats[category]["total"] += 1
        hit = _lookup_lcsc(mpn, path.stem, order_mpn, mapping)
        if hit is not None:
            mapped_count += 1
            cat_stats[category]["lcsc_mapped"] += 1
            if hit.get("basic"):
                basic_count += 1
                cat_stats[category]["lcsc_basic"] += 1
            else:
                extended_count += 1
                cat_stats[category]["lcsc_extended"] += 1
        else:
            cat_stats[category]["lcsc_unmapped"] += 1
            unmapped_devices.append(
                {
                    "mpn": mpn,
                    "file": path.name,
                    "manufacturer": str(card.get("manufacturer") or ""),
                    "package": str(card.get("package") or ""),
                    "category": category,
                    "parameters": params,
                }
            )

    total = len(card_files)
    by_category: dict[str, dict[str, Any]] = {}
    for cat in sorted(cat_stats):
        st = cat_stats[cat]
        pct = round(100.0 * st["lcsc_mapped"] / st["total"], 2) if st["total"] else 0.0
        by_category[cat] = {
            "total": st["total"],
            "lcsc_mapped": st["lcsc_mapped"],
            "lcsc_unmapped": st["lcsc_unmapped"],
            "lcsc_mapped_pct": pct,
            "lcsc_basic": st["lcsc_basic"],
            "lcsc_extended": st["lcsc_extended"],
        }

    return {
        "schema": "CertifiedLibraryCoverageAudit/1",
        "devices_dir": str(dev_dir),
        "total_certified_devices": total,
        "sha256_integrity": {
            "verified": sha_ok,
            "missing_sidecar": sha_missing,
            "mismatch_count": len(sha_mismatch),
            "mismatches": sha_mismatch,
        },
        "lcsc_mapping": {
            "mapped_count": mapped_count,
            "unmapped_count": len(unmapped_devices),
            "mapped_pct": round(100.0 * mapped_count / total, 2) if total else 0.0,
            "basic_count": basic_count,
            "extended_count": extended_count,
        },
        "by_category": by_category,
        "unmapped_certified_devices": unmapped_devices,
        "honesty_notice": (
            "Counts only verified MPN->LCSC entries present in DEFAULT_SMT_MAP; "
            "never guesses or fabricates unverified LCSC order codes."
        ),
    }


def audit_project_bom(project_dir: Path) -> dict[str, Any]:
    """Audit a built project's `fab_release/BOM_SMT.csv` for certification and LCSC mapping rates."""
    bom_path = project_dir / "fab_release" / "BOM_SMT.csv"
    if not bom_path.is_file():
        raise FileNotFoundError(f"Missing BOM_SMT.csv at {bom_path}")

    with bom_path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))

    placements_total = 0
    smt_placements = 0
    tht_placements = 0
    tier_counts: dict[str, int] = defaultdict(int)
    lcsc_mapped = 0
    lcsc_basic = 0
    lcsc_extended = 0
    unmapped_items: list[dict[str, Any]] = []
    provisional_items: list[dict[str, Any]] = []

    for row in rows:
        qty = int(row.get("Quantity") or 0)
        mpn = str(row.get("MPN") or "").strip()
        designators = str(row.get("Designator") or "").strip()
        mount = str(row.get("Mount") or "").strip().upper()
        lib_tier = str(row.get("Library Tier") or "unknown").strip().lower()
        lcsc_code = str(row.get("LCSC Part #") or "").strip()
        lcsc_tier = str(row.get("LCSC Library Tier") or "").strip()

        placements_total += qty
        if mount == "THT":
            tht_placements += qty
        else:
            smt_placements += qty
        tier_counts[lib_tier] += qty

        if lib_tier == "provisional":
            provisional_items.append(
                {"mpn": mpn, "designators": designators, "quantity": qty, "lcsc": lcsc_code or None}
            )

        if lcsc_code:
            lcsc_mapped += qty
            if lcsc_tier.lower() == "basic":
                lcsc_basic += qty
            else:
                lcsc_extended += qty
        else:
            unmapped_items.append(
                {
                    "mpn": mpn,
                    "designators": designators,
                    "quantity": qty,
                    "mount": mount,
                    "library_tier": lib_tier,
                }
            )

    certified_non_prov = tier_counts.get("verified", 0) + tier_counts.get("core", 0)
    design_path = project_dir / "design.json"
    design_parts_total: int | None = None
    design_sha256: str | None = None
    design_parity_ok: bool | None = None
    if design_path.is_file():
        d_raw = design_path.read_bytes()
        design_sha256 = hashlib.sha256(d_raw).hexdigest()
        d_obj = json.loads(d_raw.decode("utf-8"))
        design_parts_total = len((d_obj.get("board") or {}).get("parts") or [])
        design_parity_ok = design_parts_total == placements_total

    return {
        "schema": "ProjectBomCommercialAudit/1",
        "project_dir": str(project_dir),
        "bom_csv": str(bom_path),
        "design_sha256": design_sha256,
        "design_parts_total": design_parts_total,
        "design_parity_ok": design_parity_ok,
        "bom_lines_total": len(rows),
        "placements_total": placements_total,
        "smt_placements": smt_placements,
        "tht_placements": tht_placements,
        "library_tier_placements": dict(sorted(tier_counts.items())),
        "certified_non_provisional_placements": certified_non_prov,
        "certified_non_provisional_pct": round(100.0 * certified_non_prov / placements_total, 2)
        if placements_total
        else 0.0,
        "provisional_placements": tier_counts.get("provisional", 0),
        "lcsc_mapped_placements": lcsc_mapped,
        "lcsc_unmapped_placements": placements_total - lcsc_mapped,
        "lcsc_mapped_pct": round(100.0 * lcsc_mapped / placements_total, 2) if placements_total else 0.0,
        "lcsc_basic_placements": lcsc_basic,
        "lcsc_extended_placements": lcsc_extended,
        "unmapped_bom_items": unmapped_items,
        "provisional_bom_items": provisional_items,
    }


def _run_self_test() -> dict[str, Any]:
    # 1. Live certified library scan
    lib_rep = audit_certified_library()
    assert lib_rep["total_certified_devices"] >= 100
    assert lib_rep["sha256_integrity"]["mismatch_count"] == 0, lib_rep["sha256_integrity"]
    assert lib_rep["sha256_integrity"]["missing_sidecar"] == 0, lib_rep["sha256_integrity"]
    assert sum(v["total"] for v in lib_rep["by_category"].values()) == lib_rep["total_certified_devices"]
    assert "other" not in lib_rep["by_category"], f"Unclassified devices: {lib_rep['by_category']}"
    assert (
        lib_rep["lcsc_mapping"]["mapped_count"] + lib_rep["lcsc_mapping"]["unmapped_count"]
        == lib_rep["total_certified_devices"]
    )

    # 2. Synthetic positive + negative test for unmapped device & BOM audit (zero fabricated LCSC)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        dev_dir = root / "devices"
        dev_dir.mkdir()
        c_mapped = {
            "mpn": "RC0603FR-0710KL",
            "manufacturer": "YAGEO",
            "package": "R0603",
            "parameters": {"value": "10k"},
        }
        c_unmapped = {
            "mpn": "UNMAPPED-NEW-IC-1",
            "manufacturer": "TestSemi",
            "package": "QFN24",
            "parameters": {"interface": "CAN_FD"},
        }
        for card in (c_mapped, c_unmapped):
            p = dev_dir / f"{card['mpn']}.json"
            raw = json.dumps(card).encode("utf-8")
            p.write_bytes(raw)
            p.with_suffix(".sha256").write_text(hashlib.sha256(raw).hexdigest() + "\n", encoding="utf-8")

        syn_lib = audit_certified_library(devices_dir=dev_dir)
        assert syn_lib["total_certified_devices"] == 2
        assert syn_lib["lcsc_mapping"]["mapped_count"] == 1
        assert syn_lib["lcsc_mapping"]["unmapped_count"] == 1
        assert syn_lib["lcsc_mapping"]["mapped_pct"] == 50.0
        assert [u["mpn"] for u in syn_lib["unmapped_certified_devices"]] == ["UNMAPPED-NEW-IC-1"]

        proj = root / "proj"
        (proj / "fab_release").mkdir(parents=True)
        (proj / "fab_release" / "BOM_SMT.csv").write_text(
            "Comment,Designator,Footprint,MPN,Manufacturer,LCSC Part #,Quantity,Mount,Library Tier,LCSC Library Tier\n"
            "10k,\"R1,R2\",R0603,RC0603FR-0710KL,YAGEO,C25804,2,SMT,verified,Basic\n"
            "NEW,U1,QFN24,UNMAPPED-NEW-IC-1,TestSemi,,1,SMT,provisional,\n",
            encoding="utf-8",
        )
        (proj / "design.json").write_text(
            json.dumps({"board": {"parts": [{"id": "R1"}, {"id": "R2"}, {"id": "U1"}]}}),
            encoding="utf-8",
        )
        syn_bom = audit_project_bom(proj)
        assert syn_bom["design_parity_ok"] is True
        assert syn_bom["placements_total"] == 3
        assert syn_bom["certified_non_provisional_placements"] == 2
        assert syn_bom["provisional_placements"] == 1
        assert syn_bom["lcsc_mapped_placements"] == 2
        assert syn_bom["lcsc_unmapped_placements"] == 1
        assert [u["mpn"] for u in syn_bom["unmapped_bom_items"]] == ["UNMAPPED-NEW-IC-1"]

    return {
        "self_test": "PASS",
        "live_certified_devices": lib_rep["total_certified_devices"],
        "live_lcsc_mapped_pct": lib_rep["lcsc_mapping"]["mapped_pct"],
        "live_unmapped_count": lib_rep["lcsc_mapping"]["unmapped_count"],
        "categories": sorted(lib_rep["by_category"].keys()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--devices-dir", type=Path, default=None, help="Override certified devices directory")
    parser.add_argument("--project", type=Path, action="append", default=[], help="Built project directory to audit BOM_SMT.csv")
    parser.add_argument("--out", type=Path, default=None, help="Optional output JSON report path")
    parser.add_argument("--self-test", action="store_true", help="Run built-in positive and negative unit assertions")
    args = parser.parse_args(argv)

    if args.self_test:
        print(json.dumps(_run_self_test(), indent=2))
        return 0

    report: dict[str, Any] = {"certified_library": audit_certified_library(devices_dir=args.devices_dir)}
    if args.project:
        report["projects"] = {p.name: audit_project_bom(p) for p in args.project}

    text = json.dumps(report, indent=2) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
