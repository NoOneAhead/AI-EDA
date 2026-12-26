"""Bridge OpenHardwareAtlas component observations into AI-EDA provisional & verified device cards.

Workflow (strictly two-stage, compliance-first):
  Stage 1 (`build_provisional_card_from_atlas`):
      Consumes an OpenHardwareAtlas `draft_device_card` / `find_components` observation and
      IPC-7351B/C parametric package inputs to emit an honest `provisional` AI-EDA card
      (`library_tier: "provisional"`, `provisional: true`) carrying full Atlas provenance
      (`source_projects`, `pin_observations`). NEVER auto-marks a part as `verified`.

  Stage 2 (`promote_to_verified`):
      Applies a strict datasheet verification gate matching Rust `src/catalog.rs`, `src/lang.rs`,
      `src/erc.rs`, and `src/footprint.rs` rules (https:// manufacturer datasheet, non-CC-BY-SA
      license, exact pin/pad count parity, valid roles/supply range/envelope) and seals canonical
      LF UTF-8 `<MPN>.json` + `<MPN>.sha256` via `device_library.seal_device_card`.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Any

from device_library import ipc7351_footprint, seal_device_card

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ATLAS_ROOT = Path(
    os.environ.get("OPENHARDWARE_ATLAS_ROOT")
    or os.environ.get("OPENHARDWAREATLAS_ROOT")
    or str(REPO_ROOT.parent / "OpenHardwareAtlas")
)

_MPN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,39}$")
_IDENT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,31}$")
_VALID_ROLES = {
    "input",
    "output",
    "open_drain",
    "io",
    "passive",
    "power_in",
    "ground_in",
    "ground",
    "nc",
    "cap_out",
}
_SOURCE_ROLE_RE = re.compile(r"^source\((\d+)(?:\.(\d{1,3}))?V\)$")


def _find_aieda_exe() -> Path | None:
    for rel in (
        Path("target/dev-opt/aieda.exe"),
        Path("target/release/aieda.exe"),
        Path("target/debug/aieda.exe"),
        Path("target/dev-opt/aieda"),
        Path("target/release/aieda"),
        Path("target/debug/aieda"),
    ):
        cand = REPO_ROOT / rel
        if cand.is_file():
            return cand
    return None


def _import_atlas(atlas_root: Path | None = None):
    root = atlas_root or DEFAULT_ATLAS_ROOT
    if not (root / "atlas").is_dir():
        raise FileNotFoundError(f"OpenHardwareAtlas package not found at {root}")
    s_root = str(root)
    if s_root not in sys.path:
        sys.path.insert(0, s_root)
    from atlas import bridge, database, devices, parts

    return bridge, database, devices, parts


def find_atlas_components(
    query: str,
    *,
    limit: int = 5,
    footprint: str = "",
    atlas_root: Path | None = None,
) -> dict[str, Any]:
    """Query OpenHardwareAtlas `parts.search` (backing `find_components`) + family evidence."""
    _, database, devices, parts = _import_atlas(atlas_root)
    with closing(database.open_db()) as db:
        res = parts.search(db, query, footprint=footprint, limit=limit)
        fam = devices.DEFAULT.find(query, query)
    return {"search": res, "family_reference": fam}


def fetch_atlas_draft(
    board_id: str,
    *,
    ref: str = "",
    index: int | None = None,
    atlas_root: Path | None = None,
) -> dict[str, Any]:
    """Call OpenHardwareAtlas `bridge.draft_device_card` on a parsed board component."""
    bridge, database, _, _ = _import_atlas(atlas_root)
    with closing(database.open_db()) as db:
        return bridge.draft_device_card(db, board_id, ref=ref, index=index)


def _sanitize_ident(raw: str, fallback_prefix: str = "P", idx: int | None = None) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", str(raw or "").strip().lstrip("~")).strip("_")
    cleaned = re.sub(r"_+", "_", cleaned)
    if not cleaned or not cleaned[0].isalpha():
        suffix = f"_{cleaned}" if cleaned else ""
        cleaned = f"{fallback_prefix}{idx if idx is not None else ''}{suffix}"
    return cleaned[:32]


def _sanitize_mpn(raw: str) -> str:
    s = str(raw or "").strip().replace("/", "_")
    s = re.sub(r"[^A-Za-z0-9._+-]", "_", s)
    if not s or not s[0].isalnum():
        raise ValueError(f"Cannot derive valid AI-EDA MPN from {raw!r}")
    return s[:40]


def _is_valid_role(role: str, mpn: str, mux_dir: Path | None = None) -> bool:
    if role in _VALID_ROLES:
        return True
    if role == "gpio":
        mdir = mux_dir or (REPO_ROOT / "library" / "mux")
        return (mdir / f"{mpn}.json").is_file()
    m = _SOURCE_ROLE_RE.fullmatch(role)
    if m:
        whole = int(m.group(1))
        frac = (m.group(2) or "").ljust(3, "0")
        mv = whole * 1000 + int(frac)
        return 1 <= mv <= 60000
    return False


def _geometry_pad_count(geometry: str, aieda_exe: Path | None = None) -> int:
    exe = aieda_exe if aieda_exe is not None else _find_aieda_exe()
    if exe is not None and exe.is_file():
        proc = subprocess.run([str(exe), "footprint", geometry, "0"], capture_output=True, text=True)
        if proc.returncode != 0:
            raise ValueError(f"Invalid footprint geometry {geometry!r}: {(proc.stdout or proc.stderr).strip()}")
        parsed = json.loads(proc.stdout)
        if parsed.get("status") != "ok":
            raise ValueError(f"Footprint geometry rejected: {parsed}")
        return len(parsed.get("pads", []))

    # Pure-Python fallback parser matching src/footprint.rs
    spec = geometry.strip()
    if spec.endswith(" reverse"):
        spec = spec[: -len(" reverse")]
    if "(" not in spec or not spec.endswith(")"):
        raise ValueError(f"Invalid geometry syntax: {geometry!r}")
    fam, body = spec[:-1].split("(", 1)
    args = [a.strip() for a in body.split(",") if a.strip()]
    if fam == "lands":
        return len(args)
    if fam in ("chip", "sod", "power_l", "polar"):
        return 2
    if fam in ("dpak", "d2pak", "tab"):
        return 3
    if fam in ("header", "to", "bga"):
        return int(args[0]) * int(args[1])
    if fam in ("dual", "soic", "tssop", "ssop", "sop", "dfn", "quad", "lqfp", "qfn", "qfp", "sot"):
        base = int(args[0])
        return base + (1 if len(args) == 6 else 0)
    raise ValueError(f"Unsupported geometry family in {geometry!r}")


def build_provisional_card_from_atlas(
    atlas_draft: dict[str, Any],
    *,
    ipc_params: dict[str, Any] | None = None,
    geometry_override: dict[str, Any] | None = None,
    mpn: str | None = None,
    manufacturer: str | None = None,
    package: str | None = None,
    pin_names: dict[int | str, str] | None = None,
    pin_roles: dict[int | str, str] | None = None,
    supply_mv: list[int] | None = None,
    bypass: list[dict[str, Any]] | None = None,
    tie: list[list[str]] | None = None,
    parameters: dict[str, Any] | None = None,
    extra_projects: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Convert an OpenHardwareAtlas `ProvisionalDevice/1` draft + IPC-7351 params into a provisional AI-EDA card.

    This function ALWAYS produces `library_tier: "provisional"` and `provisional: true`.
    It NEVER auto-promotes an Atlas draft to `verified`.
    """
    draft_card = atlas_draft.get("card_draft") or {}
    src = atlas_draft.get("source") or {}
    fam_ref = atlas_draft.get("family_reference") or {}

    raw_mpn = mpn or draft_card.get("mpn") or ""
    clean_mpn = _sanitize_mpn(raw_mpn)
    clean_maker = str(manufacturer or draft_card.get("manufacturer") or fam_ref.get("vendor") or "UNKNOWN_VENDOR").strip()
    raw_pkg = package or draft_card.get("package") or (ipc_params or {}).get("family") or "CUSTOM_PKG"
    clean_pkg = _sanitize_ident(raw_pkg.split(":")[-1], fallback_prefix="PKG")

    if geometry_override is not None:
        fp = geometry_override
    elif ipc_params is not None:
        fp = ipc7351_footprint(**ipc_params)
    else:
        raise ValueError("build_provisional_card_from_atlas requires either ipc_params or geometry_override")

    draft_pins = draft_card.get("pins") or []
    if not draft_pins:
        raise ValueError(f"{clean_mpn}: Atlas draft has no pins")

    pad_count = _geometry_pad_count(fp["geometry"])
    if len(draft_pins) != pad_count:
        raise ValueError(
            f"{clean_mpn}: Atlas draft has {len(draft_pins)} pins but IPC-7351 geometry has {pad_count} pads"
        )

    pin_names = pin_names or {}
    pin_roles = pin_roles or {}
    pins: list[dict[str, Any]] = []
    pin_observations: list[dict[str, Any]] = []
    used_names: set[str] = set()

    for idx, dp in enumerate(draft_pins, start=1):
        pad_id = str(dp.get("pad") or idx)
        raw_name = (
            pin_names.get(idx)
            or pin_names.get(str(idx))
            or pin_names.get(pad_id)
            or dp.get("name")
            or f"PAD_{pad_id}"
        )
        pname = _sanitize_ident(raw_name, fallback_prefix="P", idx=idx)
        if pname in used_names:
            pname = f"{pname[:28]}_{idx}"
        used_names.add(pname)

        role = (
            pin_roles.get(idx)
            or pin_roles.get(str(idx))
            or pin_roles.get(pad_id)
            or pin_roles.get(pname)
            or "passive"
        )
        if not _is_valid_role(role, clean_mpn):
            raise ValueError(f"{clean_mpn}: invalid role {role!r} on pin #{idx} ({pname})")

        pins.append({"number": idx, "name": pname, "role": role})
        pin_observations.append(
            {
                "ordinal": idx,
                "pad": pad_id,
                "draft_name": dp.get("name"),
                "name_verified": bool(dp.get("name_verified", False)),
                "observed_pcb_nets": list(dp.get("observed_pcb_nets") or []),
                "observed_schematic_hint": dp.get("observed_schematic_hint"),
            }
        )

    source_projects: list[dict[str, Any]] = []
    if src:
        source_projects.append(
            {
                "id": src.get("id"),
                "repo": src.get("repo"),
                "revision": src.get("revision"),
                "path": src.get("path"),
                "sha256": src.get("sha256"),
                "ref": src.get("ref"),
                "bom_state": src.get("bom_state"),
                "license_signal": src.get("license_signal"),
                "paired_schematic": src.get("paired_schematic"),
            }
        )
    if extra_projects:
        for proj in extra_projects:
            if proj not in source_projects:
                source_projects.append(proj)

    sources = [s for s in (draft_card.get("sources") or []) if isinstance(s, str) and s.strip()]
    if not sources:
        sources = [f"openhardwareatlas://draft/{clean_mpn}"]
    if fam_ref.get("source") and fam_ref["source"] not in sources:
        sources.append(str(fam_ref["source"]))

    card: dict[str, Any] = {
        "format": 1,
        "provisional": True,
        "library_tier": "provisional",
        "mpn": clean_mpn,
        "manufacturer": clean_maker,
        "revision": "provisional-1",
        "package": clean_pkg,
        "geometry": fp["geometry"],
        "body_um": [int(fp["body_um"][0]), int(fp["body_um"][1])],
        "height_um": int(fp["height_um"]),
        "pins": pins,
        "constraints": {"bypass": list(bypass or []), "tie": list(tie or [])},
        "sources": sources,
        "atlas_provenance": {
            "schema": "AtlasProvenance/1",
            "mpn_basis": atlas_draft.get("mpn_basis", "unknown"),
            "source_projects": source_projects,
            "pin_observations": pin_observations,
            "family_reference": fam_ref or None,
            "package_formula": fp.get("standard", "explicit"),
            "notice": "Provisional card derived from OpenHardwareAtlas PCB observations; requires manufacturer datasheet review via promote_to_verified() before certified use.",
        },
    }
    if any(p["role"] == "power_in" for p in pins):
        if supply_mv is None:
            raise ValueError(f"{clean_mpn}: pins include power_in so supply_mv=[lo_mv, hi_mv] must be supplied")
        card["supply_mv"] = [int(supply_mv[0]), int(supply_mv[1])]
    elif supply_mv is not None:
        card["supply_mv"] = [int(supply_mv[0]), int(supply_mv[1])]

    if parameters:
        card["parameters"] = dict(parameters)
    return card


def validate_verified_card(
    card: dict[str, Any],
    *,
    aieda_exe: Path | None = None,
    mux_dir: Path | None = None,
) -> None:
    """Strictly validate all Rust `src/catalog.rs`, `src/lang.rs`, `src/erc.rs`, and `src/footprint.rs` rules."""
    if card.get("format") != 1:
        raise ValueError("Verified card requires format == 1")
    mpn = str(card.get("mpn") or "").strip()
    if not _MPN_RE.fullmatch(mpn):
        raise ValueError(f"Invalid AI-EDA MPN: {mpn!r}")
    if card.get("library_tier") != "verified" or card.get("provisional") is True:
        raise ValueError(f"{mpn}: verified card must set library_tier='verified' and must not set provisional=true")

    for req_field in ("manufacturer", "revision", "package", "geometry"):
        val = card.get(req_field)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"{mpn}: missing required string field {req_field!r}")
    if not _IDENT_RE.fullmatch(card["package"]):
        raise ValueError(f"{mpn}: invalid package identifier {card['package']!r}")

    body = card.get("body_um")
    if not isinstance(body, list) or len(body) != 2 or not all(isinstance(d, int) and 200 <= d <= 100000 for d in body):
        raise ValueError(f"{mpn}: body_um must be [w, h] with 200..=100000")
    height = card.get("height_um")
    if not isinstance(height, int) or not (100 <= height <= 50000):
        raise ValueError(f"{mpn}: height_um must be int in 100..=50000")

    sources = card.get("sources")
    if not isinstance(sources, list) or not sources or any(not isinstance(s, str) or not s.strip() for s in sources):
        raise ValueError(f"{mpn}: sources must be a non-empty list of non-empty strings")

    ver = card.get("verification")
    if not isinstance(ver, dict):
        raise ValueError(f"{mpn}: verified card requires verification object")
    ds_url = str(ver.get("datasheet_url") or "").strip()
    if not ds_url.startswith("https://"):
        raise ValueError(f"{mpn}: verification.datasheet_url must start with https:// (got {ds_url!r})")
    if not str(ver.get("package_source") or "").strip():
        raise ValueError(f"{mpn}: verification.package_source is required")
    lic = str(ver.get("license") or "").strip()
    if not lic or "CC-BY-SA" in lic.upper():
        raise ValueError(f"{mpn}: verification.license must be non-empty and must not contain CC-BY-SA (got {lic!r})")
    if ver.get("pinout_verified") is not True or ver.get("dimensions_verified") is not True:
        raise ValueError(f"{mpn}: verification requires pinout_verified=true and dimensions_verified=true")
    if ver.get("simplified_pins") is True:
        raise ValueError(f"{mpn}: verified card cannot set simplified_pins=true")

    pins = card.get("pins")
    if not isinstance(pins, list) or len(pins) < 2:
        raise ValueError(f"{mpn}: pins must be a list of at least 2 pins")
    seen_names: set[str] = set()
    pin_role_map: dict[str, str] = {}
    for idx, p in enumerate(pins, start=1):
        if not isinstance(p, dict) or p.get("number") != idx:
            raise ValueError(f"{mpn}: pins must have consecutive 1-based numbers (failed at #{idx})")
        pname = str(p.get("name") or "")
        if not _IDENT_RE.fullmatch(pname):
            raise ValueError(f"{mpn}: invalid pin identifier {pname!r} at #{idx}")
        if pname in seen_names:
            raise ValueError(f"{mpn}: duplicate pin name {pname!r}")
        seen_names.add(pname)
        role = str(p.get("role") or "")
        if not _is_valid_role(role, mpn, mux_dir=mux_dir):
            raise ValueError(f"{mpn}: invalid or unsupported role {role!r} on pin {pname!r}")
        pin_role_map[pname] = role

    if ver.get("verified_pin_count") != len(pins):
        raise ValueError(
            f"{mpn}: verification.verified_pin_count ({ver.get('verified_pin_count')}) != len(pins) ({len(pins)})"
        )

    pad_count = _geometry_pad_count(card["geometry"], aieda_exe=aieda_exe)
    if pad_count != len(pins):
        raise ValueError(f"{mpn}: pin count ({len(pins)}) != footprint pad count ({pad_count})")

    has_power_in = any(r == "power_in" for r in pin_role_map.values())
    supply_mv = card.get("supply_mv")
    if supply_mv is not None:
        if (
            not isinstance(supply_mv, list)
            or len(supply_mv) != 2
            or not all(isinstance(v, int) and 1 <= v <= 60000 for v in supply_mv)
            or supply_mv[0] > supply_mv[1]
        ):
            raise ValueError(f"{mpn}: invalid supply_mv {supply_mv!r}")
    elif has_power_in:
        raise ValueError(f"{mpn}: power_in pins require supply_mv=[lo_mv, hi_mv]")

    constraints = card.get("constraints")
    if not isinstance(constraints, dict):
        raise ValueError(f"{mpn}: constraints must be an object")
    for k, items in constraints.items():
        if k not in ("bypass", "tie") or not isinstance(items, list):
            raise ValueError(f"{mpn}: unsupported constraint {k!r}")
        if k == "bypass":
            for b in items:
                p_pin = b.get("pin")
                r_pin = b.get("return")
                pr = pin_role_map.get(p_pin, "")
                rr = pin_role_map.get(r_pin, "")
                if not (pr in ("power_in", "cap_out") or pr.startswith("source(")) or rr != "ground_in":
                    raise ValueError(f"{mpn}: invalid bypass constraint {b!r}")
                if not str(b.get("value") or "").strip():
                    raise ValueError(f"{mpn}: bypass constraint missing value")
                if not (isinstance(b.get("center_um"), int) and 1 <= b["center_um"] <= 50000):
                    raise ValueError(f"{mpn}: invalid bypass center_um")
                if not (isinstance(b.get("trace_um"), int) and 1 <= b["trace_um"] <= 100000):
                    raise ValueError(f"{mpn}: invalid bypass trace_um")
        elif k == "tie":
            for pair in items:
                if not isinstance(pair, list) or len(pair) != 2 or any(p not in seen_names for p in pair):
                    raise ValueError(f"{mpn}: invalid tie constraint {pair!r}")


def promote_to_verified(
    card: dict[str, Any],
    datasheet_url: str,
    package_source: str,
    *,
    pinout_verified: bool = True,
    dimensions_verified: bool = True,
    license_id: str = "CC0-1.0 / Manufacturer Datasheet Facts",
    revision: str = "1.0.0",
    out_dir: Path | None = None,
    aieda_exe: Path | None = None,
) -> tuple[dict[str, Any], Path | None, str]:
    """Promote a reviewed provisional card to `verified`, enforcing all Rust `src/catalog.rs` rules.

    If `out_dir` is provided, writes canonical LF UTF-8 `<MPN>.json` + `<MPN>.sha256` via `seal_device_card`.
    """
    promoted = copy.deepcopy(card)
    promoted.pop("provisional", None)
    promoted["library_tier"] = "verified"
    promoted["revision"] = revision

    ds_clean = str(datasheet_url or "").strip()
    sources = [s for s in (promoted.get("sources") or []) if isinstance(s, str) and s.strip()]
    if ds_clean and ds_clean not in sources:
        sources.insert(0, ds_clean)
    promoted["sources"] = sources

    promoted["verification"] = {
        "datasheet_url": ds_clean,
        "package_source": str(package_source or "").strip(),
        "pinout_verified": bool(pinout_verified),
        "dimensions_verified": bool(dimensions_verified),
        "verified_pin_count": len(promoted.get("pins") or []),
        "license": str(license_id or "").strip(),
    }

    validate_verified_card(promoted, aieda_exe=aieda_exe)

    if out_dir is not None:
        json_path, digest = seal_device_card(promoted, out_dir)
        return promoted, json_path, digest

    raw = (json.dumps(promoted, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    return promoted, None, hashlib.sha256(raw).hexdigest()


def run_self_test() -> dict[str, Any]:
    """Verify positive Atlas -> provisional -> verified promotion + live Rust check + negative rejections."""
    exe = _find_aieda_exe()
    atlas_live = False
    atlas_draft: dict[str, Any] | None = None
    extra_projects: list[dict[str, Any]] = []

    try:
        found = find_atlas_components("ADS1115", limit=2)
        items = (found.get("search") or {}).get("items") or []
        if items and items[0].get("examples"):
            ex0 = items[0]["examples"][0]
            atlas_draft = fetch_atlas_draft(ex0["id"], ref=ex0["ref"])
            for ex in items[0]["examples"][1:3]:
                extra_projects.append({"id": ex.get("id"), "repo": ex.get("repo"), "revision": ex.get("revision"), "ref": ex.get("ref")})
            atlas_live = True
    except Exception:
        atlas_draft = None

    if atlas_draft is None:
        # Offline deterministic fallback mirroring exact Atlas ProvisionalDevice/1 shape
        atlas_draft = {
            "schema": "ProvisionalDevice/1",
            "mpn_basis": "pcb_value_unconfirmed",
            "source": {
                "id": "synthetic_board_001",
                "repo": "example/ads1115-daq",
                "revision": "0000000000000000000000000000000000000001",
                "path": "hw/daq.kicad_pcb",
                "sha256": "a" * 64,
                "ref": "U1",
                "bom_state": "value",
                "license_signal": "MIT",
                "paired_schematic": "synthetic_sch_001",
            },
            "family_reference": {"family": "ADS1115", "vendor": "Texas Instruments", "source": "https://www.ti.com/product/ADS1115"},
            "card_draft": {
                "format": 1,
                "provisional": True,
                "mpn": "ADS1115-BRIDGE-TEST",
                "manufacturer": "",
                "package": "Package_SO:TSSOP-10_3x3mm_P0.5mm",
                "pins": [
                    {"ordinal": i, "pad": str(i), "name": f"PAD_{i}", "name_verified": False, "role": "UNKNOWN", "observed_pcb_nets": [f"NET_{i}"]}
                    for i in range(1, 11)
                ],
                "sources": ["openhardwareatlas://example/ads1115-daq@0001/hw/daq.kicad_pcb#U1"],
            },
        }

    # Use a distinct synthetic MPN so live Rust check proves loading from temp provisional & certified dirs
    test_mpn = "ADS1115-ATLAS-TEST"
    ads1115_pin_names = {
        1: "ADDR", 2: "ALERT_RDY", 3: "GND", 4: "AIN0", 5: "AIN1",
        6: "AIN2", 7: "AIN3", 8: "VDD", 9: "SDA", 10: "SCL",
    }
    ads1115_pin_roles = {
        1: "input", 2: "open_drain", 3: "ground_in", 4: "input", 5: "input",
        6: "input", 7: "input", 8: "power_in", 9: "io", 10: "input",
    }
    ipc_vssop10 = {
        "family": "tssop",
        "pins": 10,
        "pitch_mm": 0.50,
        "lead_span_mm": 4.90,
        "body_w_mm": 3.00,
        "body_h_mm": 3.00,
        "height_mm": 1.10,
        "lead_len_mm": 0.55,
        "lead_w_mm": 0.22,
    }

    # Positive 1: Build honest provisional card from Atlas observation
    prov = build_provisional_card_from_atlas(
        atlas_draft,
        ipc_params=ipc_vssop10,
        mpn=test_mpn,
        manufacturer="Texas Instruments",
        package="VSSOP10",
        pin_names=ads1115_pin_names,
        pin_roles=ads1115_pin_roles,
        supply_mv=[2000, 5500],
        bypass=[{"pin": "VDD", "return": "GND", "value": "100nF", "center_um": 7000, "trace_um": 14000}],
        extra_projects=extra_projects,
    )
    assert prov["provisional"] is True
    assert prov["library_tier"] == "provisional"
    assert "verification" not in prov
    assert len(prov["atlas_provenance"]["source_projects"]) >= 1
    assert len(prov["atlas_provenance"]["pin_observations"]) == 10

    rust_provisional_ok = False
    rust_verified_ok = False

    with tempfile.TemporaryDirectory() as td:
        tmp_root = Path(td)
        prov_dir = tmp_root / "provisional"
        cert_lib = tmp_root / "lib"
        cert_dir = cert_lib / "certified" / "devices"

        p_path, p_sha = seal_device_card(prov, prov_dir)
        assert p_path.is_file() and (p_path.with_suffix(".sha256")).read_text(encoding="utf-8").strip() == p_sha

        # Positive 2: Promote provisional -> verified and seal
        ver_card, v_path, v_sha = promote_to_verified(
            prov,
            datasheet_url="https://www.ti.com/lit/ds/symlink/ads1115.pdf",
            package_source="IPC-7351B-Density-B TI DGS0010A VSSOP-10 0.5mm pitch (SBAS444D)",
            pinout_verified=True,
            dimensions_verified=True,
            out_dir=cert_dir,
            aieda_exe=exe,
        )
        assert ver_card["library_tier"] == "verified"
        assert "provisional" not in ver_card
        assert v_path is not None and v_path.is_file()
        assert (v_path.with_suffix(".sha256")).read_text(encoding="utf-8").strip() == v_sha

        # Live Rust `aieda.exe` round-trip check for BOTH provisional and verified tiers!
        if exe is not None:
            env_prov = dict(os.environ)
            env_prov["AIEDA_PROVISIONAL_DIR"] = str(prov_dir)
            req = json.dumps({"op": "module_catalog", "parts": [test_mpn]})
            p_proc = subprocess.run([str(exe), "hdi", "-"], input=req, capture_output=True, text=True, env=env_prov, check=True)
            p_row = json.loads(p_proc.stdout)["parts"][0]
            assert p_row["available"] is True and p_row["library_tier"] == "provisional", f"Unexpected provisional row: {p_row}"
            rust_provisional_ok = True

            env_ver = dict(os.environ)
            env_ver["AIEDA_LIBRARY"] = str(cert_lib)
            env_ver.pop("AIEDA_PROVISIONAL_DIR", None)
            v_proc = subprocess.run([str(exe), "catalog", test_mpn], capture_output=True, text=True, env=env_ver, check=True)
            v_row = json.loads(v_proc.stdout)
            assert v_row["mpn"] == test_mpn and v_row["library_tier"] == "verified", f"Unexpected verified catalog row: {v_row}"
            assert v_row["sha256"] == v_sha, f"SHA-256 mismatch: {v_row['sha256']} != {v_sha}"
            rust_verified_ok = True

    # Negative counterexamples (MUST all raise ValueError)
    neg_checks = {}

    def _expect_reject(name: str, fn) -> None:
        try:
            fn()
        except ValueError as exc:
            neg_checks[name] = f"rejected ({exc})"
            return
        raise AssertionError(f"Negative test {name!r} unexpectedly succeeded!")

    _expect_reject(
        "missing_https_datasheet",
        lambda: promote_to_verified(prov, datasheet_url="http://www.ti.com/ads1115.pdf", package_source="IPC-7351B"),
    )
    _expect_reject(
        "cc_by_sa_license",
        lambda: promote_to_verified(
            prov,
            datasheet_url="https://www.ti.com/lit/ds/symlink/ads1115.pdf",
            package_source="IPC-7351B",
            license_id="CC-BY-SA-4.0",
        ),
    )
    bad_pin_card = copy.deepcopy(prov)
    bad_pin_card["pins"] = bad_pin_card["pins"][:-1]
    _expect_reject(
        "pin_count_mismatch",
        lambda: promote_to_verified(
            bad_pin_card,
            datasheet_url="https://www.ti.com/lit/ds/symlink/ads1115.pdf",
            package_source="IPC-7351B",
        ),
    )
    _expect_reject(
        "unverified_pinout_flag",
        lambda: promote_to_verified(
            prov,
            datasheet_url="https://www.ti.com/lit/ds/symlink/ads1115.pdf",
            package_source="IPC-7351B",
            pinout_verified=False,
        ),
    )
    bad_role_card = copy.deepcopy(prov)
    bad_role_card["pins"][0]["role"] = "UNKNOWN"
    _expect_reject(
        "unknown_pin_role",
        lambda: promote_to_verified(
            bad_role_card,
            datasheet_url="https://www.ti.com/lit/ds/symlink/ads1115.pdf",
            package_source="IPC-7351B",
        ),
    )
    bad_gpio_card = copy.deepcopy(prov)
    bad_gpio_card["pins"][0]["role"] = "gpio"
    _expect_reject(
        "gpio_without_mux",
        lambda: promote_to_verified(
            bad_gpio_card,
            datasheet_url="https://www.ti.com/lit/ds/symlink/ads1115.pdf",
            package_source="IPC-7351B",
        ),
    )
    no_supply_card = copy.deepcopy(prov)
    no_supply_card.pop("supply_mv", None)
    _expect_reject(
        "power_in_without_supply_mv",
        lambda: promote_to_verified(
            no_supply_card,
            datasheet_url="https://www.ti.com/lit/ds/symlink/ads1115.pdf",
            package_source="IPC-7351B",
        ),
    )

    return {
        "status": "ok",
        "atlas_live_db_used": atlas_live,
        "provisional_tier": prov["library_tier"],
        "provisional_source_projects": len(prov["atlas_provenance"]["source_projects"]),
        "provisional_pin_observations": len(prov["atlas_provenance"]["pin_observations"]),
        "verified_tier": ver_card["library_tier"],
        "rust_live_provisional_ok": rust_provisional_ok,
        "rust_live_verified_ok": rust_verified_ok,
        "negative_checks_passed": len(neg_checks),
        "negative_checks": neg_checks,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="OpenHardwareAtlas -> AI-EDA provisional & verified device card bridge.")
    ap.add_argument("--self-test", action="store_true", help="Run positive & negative end-to-end self-test.")
    ap.add_argument("--query", type=str, default="", help="Query OpenHardwareAtlas components by MPN/prefix.")
    ap.add_argument("--limit", type=int, default=3)
    args = ap.parse_args(argv)
    if args.self_test:
        rep = run_self_test()
        print(json.dumps(rep, indent=2, ensure_ascii=False))
        return 0
    if args.query:
        res = find_atlas_components(args.query, limit=args.limit)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
