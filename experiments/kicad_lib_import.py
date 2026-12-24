"""License-isolated KiCad (.kicad_sym / .kicad_mod / STEP) converter & client on-demand single-part importer.

Two strictly separated compliance modes:
  1. `mode="third_party_kicad"` -> converts KiCad Official Library files into
     `library/third_party_kicad/devices/` preserving `CC-BY-SA-4.0 WITH KiCad-Library-Exception`,
     explicit attribution, STEP 3D model references, and `.sha256` digests without contaminating
     the AI-EDA core engine or certified CC0/datasheet library.
  2. `mode="local_import"` -> client-side on-demand import of user-supplied `.kicad_mod` /
     `.kicad_sym` into a workspace-local `AIEDA_PROVISIONAL_DIR` after pad/pin conflict checks.
     Never scrapes or bundles proprietary board-house libraries.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path
from typing import Any

from device_library import even_um, parse_sexpr, seal_device_card, _atom, _child, _children, _check_pad_overlaps, _sanitize_pin_name

KICAD_LICENSE = "CC-BY-SA-4.0 WITH KiCad-Library-Exception"
KICAD_NOTICE_TEXT = """# Third-Party KiCad Official Library Assets (License-Isolated)

Files in this directory were converted from KiCad Official Libraries (`kicad-symbols`,
`kicad-footprints`, `kicad-packages3D`) using `experiments/kicad_lib_import.py`.

- **License**: Creative Commons Attribution-ShareAlike 4.0 International (`CC-BY-SA-4.0`)
  with the **KiCad Library License Exception** (https://www.kicad.org/libraries/license/).
- **Isolation Policy**: These converted device cards are strictly isolated under
  `library/third_party_kicad/` and tagged `"library_tier": "third_party_kicad"`.
  They are NEVER mixed into AI-EDA's core Rust engine or `library/certified/devices/`.
"""

_KICAD_PIN_ROLE_MAP = {
    "power_in": "power_in",
    "power_out": "output",
    "input": "input",
    "output": "output",
    "bidirectional": "io",
    "tri_state": "io",
    "passive": "passive",
    "open_collector": "io",
    "open_emitter": "io",
    "no_connect": "nc",
    "unconnected": "nc",
    "free": "passive",
    "unspecified": "passive",
}


def parse_kicad_mod(text: str) -> dict[str, Any]:
    """Parse a KiCad 6/7/8/9 `.kicad_mod` footprint (or legacy `.mod` S-expr)."""
    roots = parse_sexpr(text)
    fp = next(
        (r for r in roots if isinstance(r, list) and r and r[0] in ("footprint", "module")),
        None,
    )
    if not fp:
        raise ValueError("Not a valid KiCad (footprint ...) or (module ...) S-expression")

    name = _atom(fp, 1)
    descr = _atom(_child(fp, "descr"))
    tags = _atom(_child(fp, "tags"))
    models: list[str] = []
    for m in _children(fp, "model"):
        mp = _atom(m, 1)
        if mp:
            models.append(mp)

    # Collect copper pads (ignore NPTH mounting holes for pin numbering, track them separately)
    raw_pads: list[dict[str, Any]] = []
    npth_holes: list[dict[str, Any]] = []
    for pad in _children(fp, "pad"):
        num = _atom(pad, 1)
        ptype = _atom(pad, 2)  # smd | thru_hole | np_thru_hole | connect
        shape = _atom(pad, 3)
        at = _child(pad, "at")
        size = _child(pad, "size")
        if not at or not size:
            continue
        x_mm = float(_atom(at, 1, "0"))
        # KiCad uses Y-down; AI-EDA uses Y-up (invert Y so footprint matches top-view X-right Y-up!)
        y_mm = -float(_atom(at, 2, "0"))
        rot = float(_atom(at, 3, "0"))
        w_mm = float(_atom(size, 1, "0"))
        h_mm = float(_atom(size, 2, "0"))
        if abs(rot % 180.0 - 90.0) < 1e-3:
            w_mm, h_mm = h_mm, w_mm
        drill_node = _child(pad, "drill")
        drill_mm = 0.0
        if drill_node:
            if _atom(drill_node, 1) == "oval":
                drill_mm = float(_atom(drill_node, 2, "0"))
            else:
                drill_mm = float(_atom(drill_node, 1, "0"))

        if ptype == "np_thru_hole" or not num.strip():
            npth_holes.append({"x_um": even_um(x_mm, -50000, 50000), "y_um": even_um(y_mm, -50000, 50000), "drill_um": even_um(drill_mm, 100, 20000)})
            continue

        raw_pads.append(
            {
                "pad_number": num.strip(),
                "type": ptype,
                "shape": shape,
                "x_um": even_um(x_mm, -50000, 50000),
                "y_um": even_um(y_mm, -50000, 50000),
                "w_um": even_um(w_mm),
                "h_um": even_um(h_mm),
                "drill_um": even_um(drill_mm, 0, 10000) if drill_mm > 0 else 0,
            }
        )

    if len(raw_pads) < 2:
        raise ValueError(f"KiCad footprint {name!r} has fewer than 2 electrical pads")

    # Detect duplicate electrical pad numbers (e.g. split thermal pad or shield)
    seen_nums: dict[str, int] = {}
    for p in raw_pads:
        seen_nums[p["pad_number"]] = seen_nums.get(p["pad_number"], 0) + 1
    duplicates = sorted(k for k, v in seen_nums.items() if v > 1)

    # Canonical numeric ordering first, then alphanumeric (e.g., A1..B12, SH1..SH4)
    def _pad_key(p: dict[str, Any]) -> tuple[int, int, str]:
        s = p["pad_number"]
        if s.isdigit():
            return (0, int(s), s)
        m = re.fullmatch(r"([A-Za-z]+)(\d+)", s)
        if m:
            return (1, int(m.group(2)), m.group(1).upper())
        return (2, 0, s.upper())

    raw_pads.sort(key=_pad_key)

    # Extract body envelope from F.Fab or F.CrtYd geometry if present, else pad bbox
    fab_xs: list[float] = []
    fab_ys: list[float] = []
    for tag in ("fp_rect", "fp_line"):
        for item in _children(fp, tag):
            layer = _atom(_child(item, "layer"))
            if layer in ("F.Fab", "F.CrtYd"):
                s = _child(item, "start")
                e = _child(item, "end")
                if s and e:
                    fab_xs.extend([float(_atom(s, 1, "0")), float(_atom(e, 1, "0"))])
                    fab_ys.extend([-float(_atom(s, 2, "0")), -float(_atom(e, 2, "0"))])

    min_x = min(p["x_um"] - p["w_um"] // 2 for p in raw_pads)
    max_x = max(p["x_um"] + p["w_um"] // 2 for p in raw_pads)
    min_y = min(p["y_um"] - p["h_um"] // 2 for p in raw_pads)
    max_y = max(p["y_um"] + p["h_um"] // 2 for p in raw_pads)
    pad_bw = (max_x - min_x) / 1000.0 + 0.2
    pad_bh = (max_y - min_y) / 1000.0 + 0.2
    if fab_xs and fab_ys:
        bw_mm = max(pad_bw, max(fab_xs) - min(fab_xs))
        bh_mm = max(pad_bh, max(fab_ys) - min(fab_ys))
    else:
        bw_mm, bh_mm = pad_bw, pad_bh

    return {
        "name": name,
        "description": descr,
        "tags": tags,
        "pads": raw_pads,
        "duplicate_pad_numbers": duplicates,
        "npth_holes": npth_holes,
        "body_um": [even_um(bw_mm, 200, 100000), even_um(bh_mm, 200, 100000)],
        "step_models": models,
    }


def parse_kicad_sym(text: str, symbol_name: str | None = None) -> dict[str, Any]:
    """Parse a KiCad 6/7/8/9 `.kicad_sym` symbol library and extract pins & properties."""
    roots = parse_sexpr(text)
    lib = next((r for r in roots if isinstance(r, list) and r and r[0] == "kicad_symbol_lib"), None)
    if not lib:
        raise ValueError("Not a valid KiCad (kicad_symbol_lib ...) S-expression")

    symbols = {
        _atom(sym, 1): sym
        for sym in _children(lib, "symbol")
        if _atom(sym, 1)
    }
    if not symbols:
        raise ValueError("No (symbol ...) found in .kicad_sym")

    target_name = symbol_name or next(iter(symbols))
    if target_name not in symbols:
        raise ValueError(f"Symbol {target_name!r} not found in .kicad_sym (available: {', '.join(list(symbols)[:8])})")

    def _collect(name: str, visited: set[str]) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
        if name in visited:
            raise ValueError(f"Cyclic (extends ...) inheritance at symbol {name!r}")
        visited.add(name)
        sym = symbols[name]
        props: dict[str, str] = {}
        pins: dict[str, dict[str, str]] = {}
        ext = _child(sym, "extends")
        if ext:
            base = _atom(ext, 1)
            if base not in symbols:
                raise ValueError(f"Symbol {name!r} extends missing symbol {base!r}")
            props, pins = _collect(base, visited)

        for prop in _children(sym, "property"):
            k = _atom(prop, 1)
            v = _atom(prop, 2)
            if k:
                props[k] = v

        def _scan_pins(node: list[Any]) -> None:
            for p in _children(node, "pin"):
                etype = _atom(p, 1, "passive")
                pname = _atom(_child(p, "name"), 1, "")
                pnum = _atom(_child(p, "number"), 1, "").strip()
                if not pnum:
                    continue
                if pnum in pins and pins[pnum]["name"] != pname and name == target_name:
                    raise ValueError(f"Conflicting pin number {pnum!r} in symbol {name!r}")
                pins[pnum] = {"number": pnum, "name": pname or f"P{pnum}", "electrical_type": etype}
            for sub in _children(node, "symbol"):
                _scan_pins(sub)

        _scan_pins(sym)
        return props, pins

    props, pins = _collect(target_name, set())
    if not pins:
        raise ValueError(f"Symbol {target_name!r} defines 0 pins")
    return {
        "name": target_name,
        "properties": props,
        "pins": pins,
    }


def _map_kicad_role(pin_name: str, etype: str) -> str:
    n = pin_name.upper().lstrip("~")
    if etype == "power_in":
        if n in ("GND", "VSS", "AGND", "PGND", "DGND", "EP", "SHIELD") or n.startswith(("GND", "VSS")):
            return "ground_in"
        return "power_in"
    if n in ("GND", "VSS", "AGND", "PGND", "DGND", "EP", "SHIELD") or n.startswith(("GND", "VSS")):
        return "ground_in"
    if n in ("NC", "DNC") or n.startswith("NC"):
        return "nc"
    return _KICAD_PIN_ROLE_MAP.get(etype, "passive")


def convert_kicad_to_card(
    *,
    mpn: str,
    manufacturer: str,
    kicad_mod_text: str,
    kicad_sym_text: str | None = None,
    symbol_name: str | None = None,
    pin_roles: dict[str, dict[str, str]] | None = None,
    height_um: int = 1600,
    supply_mv: list[int] | None = None,
    mode: str = "third_party_kicad",
    attribution: str = "KiCad Official Libraries (kicad-symbols / kicad-footprints / kicad-packages3D)",
    datasheet_url: str = "",
) -> dict[str, Any]:
    """Convert KiCad `.kicad_mod` (+ optional `.kicad_sym`) into an AI-EDA device card with strict conflict checking.

    `mode`:
      - `"third_party_kicad"`: KiCad Official Library conversion with CC-BY-SA-4.0 + KiCad Library Exception isolation.
      - `"local_import"`: Client on-demand single-part import into project provisional workspace.
    """
    if mode not in ("third_party_kicad", "local_import"):
        raise ValueError(f"Unsupported mode: {mode!r}")

    fp = parse_kicad_mod(kicad_mod_text)
    if fp["duplicate_pad_numbers"]:
        raise ValueError(
            f"Pad number conflict in footprint {fp['name']!r}: duplicate pad(s) {fp['duplicate_pad_numbers']}. "
            "Merge or disambiguate duplicate pad numbers before import."
        )
    pads = fp["pads"]
    _check_pad_overlaps([(p["x_um"], p["y_um"], p["w_um"], p["h_um"]) for p in pads])

    sym = parse_kicad_sym(kicad_sym_text, symbol_name=symbol_name) if kicad_sym_text else None
    if sym:
        pad_nums = {p["pad_number"] for p in pads}
        sym_nums = set(sym["pins"].keys())
        missing_in_fp = sorted(sym_nums - pad_nums)
        missing_in_sym = sorted(pad_nums - sym_nums)
        if missing_in_fp or missing_in_sym:
            raise ValueError(
                f"Symbol/Footprint pin mismatch for {mpn}: "
                f"in_symbol_only={missing_in_fp}, in_footprint_only={missing_in_sym}"
            )

    pins: list[dict[str, Any]] = []
    used_names: set[str] = set()
    for idx, pad in enumerate(pads, start=1):
        pnum = pad["pad_number"]
        if sym and pnum in sym["pins"]:
            sp = sym["pins"][pnum]
            raw_name = sp["name"]
            role = _map_kicad_role(raw_name, sp["electrical_type"])
        elif pin_roles and pnum in pin_roles:
            raw_name = pin_roles[pnum].get("name", f"P{pnum}")
            role = pin_roles[pnum].get("role", "passive")
        else:
            raw_name = f"P{pnum}"
            role = "passive"
        pname = _sanitize_pin_name(raw_name, idx)
        if pname in used_names:
            pname = f"{pname}_{idx}"
        used_names.add(pname)
        pins.append({"number": idx, "name": pname, "role": role})

    # Detect uniform PTH header vs general SMD lands(...)
    drills = [p["drill_um"] for p in pads]
    all_smd = all(d == 0 for d in drills)
    if all_smd:
        geometry = "lands(" + ", ".join(f"{p['x_um']} {p['y_um']} {p['w_um']} {p['h_um']}" for p in pads) + ")"
    else:
        # Check if regular 1-row PTH header, else reject mixed/unmodeled drill or use header(...)
        ys = {p["y_um"] for p in pads}
        xs = sorted(p["x_um"] for p in pads)
        unique_drills = set(drills)
        unique_dia = {(p["w_um"], p["h_um"]) for p in pads}
        if len(ys) == 1 and len(unique_drills) == 1 and len(unique_dia) == 1 and len(xs) >= 2:
            pitches = {xs[i + 1] - xs[i] for i in range(len(xs) - 1)}
            if len(pitches) == 1:
                pitch_um = next(iter(pitches))
                dia_um = pads[0]["w_um"]
                drill_um = drills[0]
                bw_um, bh_um = fp["body_um"]
                geometry = (
                    f"header(1,{len(pads)},{pitch_um/1000:.3f}mm,{dia_um/1000:.3f}mm,"
                    f"{drill_um/1000:.3f}mm,{bw_um/1000:.3f}mm,{bh_um/1000:.3f}mm)"
                )
            else:
                raise ValueError(f"Non-uniform PTH pitch in {fp['name']!r}; supply uniform pitch or SMD land pattern")
        else:
            raise ValueError(
                f"Mixed SMD/THT or non-rectangular multi-drill footprint {fp['name']!r} requires explicit land/drill review"
            )

    pkg_ident = re.sub(r"[^A-Za-z0-9_]", "_", fp["name"].split(":")[-1]).strip("_") or "KICAD_FP"
    if not pkg_ident[0].isalpha():
        pkg_ident = "K_" + pkg_ident
    ds = datasheet_url or (sym["properties"].get("Datasheet", "") if sym else "")
    sources = [s for s in [ds if ds and ds != "~" else "", f"kicad_footprint://{fp['name']}"] if s]
    if sym:
        sources.append(f"kicad_symbol://{sym['name']}")

    card: dict[str, Any] = {
        "format": 1,
        "mpn": mpn,
        "manufacturer": manufacturer,
        "revision": "kicad-1.0.0" if mode == "third_party_kicad" else "local-import-1",
        "package": pkg_ident[:32],
        "geometry": geometry,
        "body_um": fp["body_um"],
        "height_um": int(height_um),
        "pins": pins,
        "constraints": {"bypass": [], "tie": []},
        "sources": sources,
    }
    if fp["step_models"]:
        card["step_models"] = fp["step_models"]
    if any(p["role"] == "power_in" for p in pins):
        card["supply_mv"] = supply_mv or [3000, 3600]

    if mode == "third_party_kicad":
        card["library_tier"] = "third_party_kicad"
        card["license"] = KICAD_LICENSE
        card["attribution"] = attribution
    else:
        card["provisional"] = True
        card["import_source"] = "client_local_kicad_import"
    return card


def write_third_party_kicad_card(card: dict[str, Any], lib_root: Path) -> tuple[Path, str]:
    """Write a converted KiCad official card into isolated `library/third_party_kicad/devices/`."""
    tp_root = lib_root / "third_party_kicad"
    tp_root.mkdir(parents=True, exist_ok=True)
    notice = tp_root / "LICENSE_NOTICE.md"
    if not notice.exists():
        notice.write_text(KICAD_NOTICE_TEXT, encoding="utf-8")
    return seal_device_card(card, tp_root / "devices")


def import_local_single_part(
    *,
    mpn: str,
    manufacturer: str,
    workspace_dir: Path,
    kicad_mod_path: Path | None = None,
    kicad_sym_path: Path | None = None,
    librepcb_pkg_path: Path | None = None,
    librepcb_dev_path: Path | None = None,
    librepcb_cmp_path: Path | None = None,
    symbol_name: str | None = None,
    pin_roles: dict[str, dict[str, str]] | None = None,
    height_um: int = 1600,
    supply_mv: list[int] | None = None,
    datasheet_url: str = "",
) -> dict[str, Any]:
    """Client-side on-demand single-part importer into a project-local `AIEDA_PROVISIONAL_DIR`."""
    from device_library import import_librepcb_device

    if kicad_mod_path is not None:
        card = convert_kicad_to_card(
            mpn=mpn,
            manufacturer=manufacturer,
            kicad_mod_text=kicad_mod_path.read_text(encoding="utf-8"),
            kicad_sym_text=kicad_sym_path.read_text(encoding="utf-8") if kicad_sym_path else None,
            symbol_name=symbol_name,
            pin_roles=pin_roles,
            height_um=height_um,
            supply_mv=supply_mv,
            mode="local_import",
            datasheet_url=datasheet_url,
        )
    elif librepcb_pkg_path is not None:
        card = import_librepcb_device(
            mpn=mpn,
            manufacturer=manufacturer,
            package_lp=librepcb_pkg_path.read_text(encoding="utf-8"),
            device_lp=librepcb_dev_path.read_text(encoding="utf-8") if librepcb_dev_path else None,
            component_lp=librepcb_cmp_path.read_text(encoding="utf-8") if librepcb_cmp_path else None,
            height_um=height_um,
            datasheet_url=datasheet_url,
            supply_mv=supply_mv,
            verified=False,
        )
        card["import_source"] = "client_local_librepcb_import"
    else:
        raise ValueError("Provide either kicad_mod_path or librepcb_pkg_path for local single-part import")

    path, digest = seal_device_card(card, workspace_dir)
    return {
        "status": "ok",
        "mpn": mpn,
        "library_tier": "provisional",
        "card_path": str(path),
        "sha256": digest,
        "pin_count": len(card["pins"]),
        "package": card["package"],
        "geometry": card["geometry"],
        "activation_env": {"AIEDA_PROVISIONAL_DIR": str(workspace_dir)},
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Import KiCad (.kicad_mod/.kicad_sym) into AI-EDA.")
    ap.add_argument("--mpn", required=True)
    ap.add_argument("--manufacturer", required=True)
    ap.add_argument("--mod", required=True, type=Path, help="Path to .kicad_mod footprint")
    ap.add_argument("--sym", type=Path, default=None, help="Optional path to .kicad_sym symbol library")
    ap.add_argument("--symbol-name", default=None)
    ap.add_argument("--height-um", type=int, default=1600)
    ap.add_argument("--datasheet", default="")
    ap.add_argument("--mode", choices=("third_party_kicad", "local_import"), default="local_import")
    ap.add_argument("--out", required=True, type=Path, help="Library root (third_party_kicad) or workspace provisional dir (local_import)")
    args = ap.parse_args(argv)

    if args.mode == "third_party_kicad":
        card = convert_kicad_to_card(
            mpn=args.mpn,
            manufacturer=args.manufacturer,
            kicad_mod_text=args.mod.read_text(encoding="utf-8"),
            kicad_sym_text=args.sym.read_text(encoding="utf-8") if args.sym else None,
            symbol_name=args.symbol_name,
            height_um=args.height_um,
            mode="third_party_kicad",
            datasheet_url=args.datasheet,
        )
        path, digest = write_third_party_kicad_card(card, args.out)
        print(json.dumps({"status": "ok", "library_tier": "third_party_kicad", "path": str(path), "sha256": digest}, indent=2))
    else:
        res = import_local_single_part(
            mpn=args.mpn,
            manufacturer=args.manufacturer,
            workspace_dir=args.out,
            kicad_mod_path=args.mod,
            kicad_sym_path=args.sym,
            symbol_name=args.symbol_name,
            height_um=args.height_um,
            datasheet_url=args.datasheet,
        )
        print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
