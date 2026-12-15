"""Independent part screens and pitch repair. Historical sources remain immutable."""

import argparse
from collections import Counter
from copy import deepcopy
from hashlib import sha256
from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory

from catalog_029 import BASE, nominal
from common_024 import EXE, enc, read, run, save, sha


def item_checks():
    resistor = dict(
        id="R",
        mpn="CRCW080510K0FKEA",
        geometry="chip(1.95mm,0.95mm,1.45mm,2.2mm,1.4mm)",
        parameters={"r_ohm": 10000},
        stress={"voltage_v": 5, "power_w": 0.003},
    )
    caps = dict(
        id="C",
        mpn="EEUFR1E470",
        geometry="header(1,2,2mm,1.8mm,1mm,5.5mm,5.5mm)",
        parameters={"c_f": 47e-6},
        stress={"voltage_v": 10},
        pin_functions={"1": "+", "2": "-"},
    )
    items = [
        resistor,
        dict(resistor, id="bad_r", parameters={"r_ohm": 1000}),
        dict(resistor, id="hot", stress={"voltage_v": 50, "power_w": 0.01}),
        caps,
        dict(caps, id="reverse", pin_functions={"1": "-", "2": "+"}),
        dict(caps, id="small", geometry="header(1,2,2mm,1.8mm,1mm)"),
        dict(caps, id="low", stress={"voltage_v": 26}),
        dict(caps, id="wide", geometry="header(1,2,5mm,1.8mm,1mm)"),
        dict(id="missing", mpn="TBD"),
        dict(id="bare", mpn="CSD18540Q5B"),
    ]
    result = run(dict(op="qualify_parts", items=items, detail=True))
    checks = {r["ref"]: r for r in result["rows"]}
    assert all(checks[k]["status"] == "PASS" for k in ("R", "C"))
    assert checks["R"]["legacy_blocked"] and not result["summary"]["qualified"]
    assert all(
        checks[k]["status"] == "FAIL"
        for k in ("bad_r", "hot", "reverse", "small", "low", "wide")
    )
    assert checks["missing"]["status"] == "UNSUPPORTED"
    assert checks["bare"]["status"] == "UNKNOWN"
    for bad in ([resistor, resistor], [dict(caps, power=3)]):
        assert "error" in run(dict(op="qualify_parts", items=bad), strict=False)
    return result["summary"]


def candidate(out, lands):
    raw = read(BASE / "system.json")
    first = run(dict(raw, op="resolve_bom", update_lands=True, detail=True))
    assert first["ok"]
    chosen = {(x["board"], x["ref"]): x for x in first["rows"]}
    next_system = deepcopy(raw)
    for b, change in zip(next_system["boards"], first["boards"], strict=True):
        assert b["id"] == change["id"]
        b.update(text=change["text"], bom=change["bom"])
        audit = {}
        for ref in b["bom"]:
            entry = chosen.get((b["id"], ref))
            if entry:
                value, _ = nominal(entry["requested"])
                key = "r_ohm" if entry["package"].startswith("R") else "c_f"
                audit[ref] = dict(parameters={key: value})
        b["audit"] = audit
    query = dict(
        next_system,
        op="qualify_parts",
        repair_pitch=True,
        repair_lands=lands,
        detail=True,
    )
    before = run(query)
    save(out / "before.json", before)
    assert before["summary"]["qualification_sha256"] == sha(
        "library/qualification/parts.json"
    )
    assert len(enc(run(dict(query, detail=False)))) <= 2048
    issues = {(r["board"], r["ref"]): r for r in before["rows"]}
    named = [r for k, r in issues.items() if k not in chosen]
    old = [issues[k] for k, row in chosen.items() if row["legacy_projection_blocked"]]
    additional = [
        issues[k]
        for k, row in chosen.items()
        if not row["legacy_projection_blocked"] and issues[k]["legacy_blocked"]
    ]
    assert len(issues) == sum(len(b["bom"]) for b in raw["boards"])
    for entry in old:
        assert entry["legacy_blocked"]
        assert all(
            entry[k] == "PASS"
            for k in ("identity", "parameters", "mapping", "geometry")
        )
        assert entry["ratings"] == "UNKNOWN"
    assert len(old) == 42 and len(named) == 94
    assert before["branches"]
    candidate = deepcopy(next_system)
    for change in before["branches"]:
        b = next(b for b in candidate["boards"] if b["id"] == change["id"])
        assert sha256(b["text"].encode()).hexdigest() == change["before_sha256"]
        b["text"] = change["text"]
        assert sha256(b["text"].encode()).hexdigest() == change["after_sha256"]
    revised = run(
        dict(candidate, op="qualify_parts", repair_pitch=True, repair_lands=lands)
    )
    assert not revised["branches"]
    assert not revised["summary"]["issues"].get("pitch_um")
    assert not revised["summary"]["issues"].get("body_envelope_um")
    if lands:
        assert not revised["summary"]["issues"].get("reflow_recommendation_um")
    else:
        assert (
            revised["summary"]["issues"]["reflow_recommendation_um"]
            == before["summary"]["issues"]["reflow_recommendation_um"]
        )
    assert (
        revised["summary"]["counts"]["identity"]
        == before["summary"]["counts"]["identity"]
    )
    save(out / "after.json", revised)
    for b in candidate["boards"]:
        del b["audit"]
    save(out / "candidate.json", candidate)
    return candidate, {
        "repair_lands": lands,
        "prior_projection_blocked": len(old),
        "additional_index_blocked": Counter(r["mpn"] for r in additional),
        "retained": {
            axis: Counter(r[axis] for r in named)
            for axis in ("identity", "parameters", "ratings", "mapping", "geometry")
        },
        "before": before["summary"],
        "after": revised["summary"],
    }


def physical(candidate, out):
    from cam_024 import read_drills
    from cam_028 import inspect

    check = run(candidate, strict=False)
    save(out / "hardware.json", check)
    if not check.get("ok"):
        return {"status": "FAIL", "error": check.get("error") or check["failures"]}
    assert not check["failures"]
    reviewed = {}
    for board, verified in zip(candidate["boards"], check["boards"], strict=True):
        name = board["id"]
        cfg = read(BASE / name / "thermal-request.json")
        request = {k: cfg[k] for k in ("op", "plating_um", "mounting")}
        request.update(text=board["text"], detail=True)
        with TemporaryDirectory(dir=out) as temp:
            cam = Path(temp) / "cam"
            result = run(request, cam)
            assert result["ok"] and verified["revision"] == result["revision"]
            geometry = read(cam / "physical.json")
            assert geometry == result["ir"]
            assert board["expected"] == {row[0]: row[1] for row in geometry["pads"]}
            audit = inspect(cam, request["mounting"]["tht_bottom"])
            pins = {tuple(h[3:5]) for h in read_drills(cam) if h[0] != "NPTH"}
            measured = {}
            # Independent expected nominal pitches from the two manufacturer model sheets.
            for ref, mpn in board["bom"].items():
                pitch = {"EEUFR1E470": 2000, "EEUFR1H221": 5000}.get(mpn)
                if pitch:
                    sites = [
                        tuple(row[2])
                        for row in geometry["pads"]
                        if row[0].startswith(ref + ".")
                    ]
                    assert len(sites) == 2 and set(sites) <= pins
                    measured[ref] = dist(*sites)
                    assert measured[ref] == pitch
            reviewed[name] = dict(
                revision=verified["revision"],
                required=verified["required"],
                nc=verified["nc"],
                pitch_um=measured,
                cam=audit,
            )
    save(out / "readback.json", reviewed)
    return {
        "status": "PASS",
        "required": sum(r["required"] for r in reviewed.values()),
        "nc": sum(r["nc"] for r in reviewed.values()),
        "links": sum(m["pins"] for m in check["links"]),
        "pitch_um": {k: v["pitch_um"] for k, v in reviewed.items()},
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("build/s30/catalog/check"))
    ap.add_argument("--system", action="store_true")
    ap.add_argument("--pitch-only", action="store_true")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    item_checks()
    system, report = candidate(args.out, not args.pitch_only)
    report["engine"] = sha(EXE)
    if args.system:
        report["readback"] = physical(system, args.out)
    save(args.out / "summary.json", report)
    print(enc(report).decode())
    if args.system and report["readback"]["status"] != "PASS":
        raise SystemExit(1)
