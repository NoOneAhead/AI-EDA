"""Offline, additive land evidence. Original and hypothetical MPNs never share credit."""

import argparse
import json
import os
import re
import subprocess
from collections import Counter
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from catalog_029 import BASE, nominal
from common_024 import EXE, enc, read, run, save, sha
from device_030 import candidate, physical

ORIGINAL = Path("library/qualification/parts.json")
COVERAGE = Path("library/coverage/lands.json")


def checked(path):
    if sha(path) != path.with_suffix(".sha256").read_text().strip():
        raise ValueError(f"invalid evidence checksum {path}")
    return read(path)


def projection(root):
    extra, book = checked(COVERAGE), checked(ORIGINAL)
    assert extra["schema"] == "LandCoverage/1" and extra["units"] == "um"
    assert extra["axes"] == ["inner_gap", "axial_pad_length", "transverse_pad_width"]
    assert extra["process"] == "reflow"
    assert extra["qualification_sha256"] == sha(ORIGINAL)
    docs, alternatives = {}, {}
    for d in extra["documents"]:
        assert d["basis"] == "manufacturer_family" and d["source"].startswith(
            "https://"
        )
        for name in d["mpns"]:
            item = book["parts"][name]
            assert name not in docs and not item.get("identity_unknown")
            assert (item["maker"], item["package"]) == (d["maker"], d["package"])
            assert item["mount"] == "smt" and not item.get("land_um")
            docs[name] = d
            if d["model"] == "kelvin":
                lo, hi = d["r_ohm"]
                assert item["count"] == 4 and lo <= item["parameters"]["r_ohm"] <= hi
                continue
            assert d["model"] == "symmetric" and item["count"] == 2
            limits = d["land_um"]
            assert len(limits) == 3
            for lo, hi in limits:
                assert lo is not None or hi is not None
                assert all(type(v) is int and v > 0 for v in (lo, hi) if v is not None)
                assert lo is None or hi is None or lo <= hi
            # No synthetic upper or lower bound in the legacy two-sided schema.
            if any(None in ends for ends in limits):
                continue
            item.update(land_um=limits, body_max_um=d["body_max_um"])
            item["scope"] = " ".join(
                [item.get("scope", ""), d["source"], d["locator"], d["scope"]]
            ).strip()
    for lead in extra["unverified"]:
        old, new = lead["mpn"], lead["proposal"]
        assert lead["basis"] == "secondary" and new["basis"] == "manufacturer_mpn"
        assert book["parts"][old]["identity_unknown"] and old not in docs
        target = book["parts"][new["mpn"]]
        assert target["url"] == new["source"] and not target.get("identity_unknown")
        for k in ("maker", "package", "parameters", "stress", "land_um", "body_max_um"):
            assert target[k] == new[k]
        assert old not in alternatives
        alternatives[old] = new
    path = root / "qualification/parts.json"
    save(path, book)
    path.with_suffix(".sha256").write_bytes(sha(path).encode() + b"\n")
    return docs, alternatives


def review(root, system):
    data = enc(dict(system, op="qualify_parts", detail=True, repair_lands=True))
    proc = subprocess.run(
        [EXE, "hdi", "-"],
        input=data,
        capture_output=True,
        timeout=120,
        env=dict(
            os.environ,
            AIEDA_LIBRARY=str(root.resolve()),
            AIEDA_COMPONENTS=str(Path("library/components/index.sqlite").resolve()),
        ),
    )
    result = json.loads(proc.stdout)
    assert not proc.returncode and "error" not in result, str(result)[:300]
    assert result["summary"]["qualification_sha256"] == sha(
        root / "qualification/parts.json"
    )
    assert not result["summary"]["qualified"]
    return result


def bounds(values, limits):
    return all(
        (lo is None or n >= lo) and (hi is None or n <= hi)
        for n, (lo, hi) in zip(values, limits, strict=True)
    )


def kelvin(pads, dimensions):
    # In top view, +Y up. Use doubled edge coordinates without rounding.
    if len(pads) != 4 or any(len(p) != 4 or min(p[2:]) <= 0 for p in pads):
        return False
    pairs = []
    for sign in (-1, 1):
        side = [p for p in pads if p[0] * sign > 0]
        if len(side) != 2:
            return False
        force, sense = sorted(side, key=lambda p: -p[3])
        x, y, a, h = force
        u, v, e, c = sense
        delta = 2 * sign * (v - y) - h - c
        if delta <= 0 or delta % 2 or abs(2 * (x - u)) > a - e:
            return False
        d = delta // 2
        if dict(a=a, b=h + d + c, c=c, d=d, e=e, l=2 * abs(x) - a) != dimensions:
            return False
        pairs.append([sign * x, sign * y, sign * u, sign * v])
    return pairs[0] == pairs[1]


def footprint(text, ref, mpn):
    part = re.search(
        rf'^{re.escape(ref)}\s*=\s*part\("([^"]+)",\s*"([^"]+)"\)', text, re.M
    )
    assert part and part[2] == mpn
    pat = re.search(rf"^footprint {re.escape(part[1])}\s*=\s*(.+)$", text, re.M)
    if not pat:
        # Built-in C0805 dimensions in the frozen v0.30 footprint backend.
        assert part[1] == "C0805"
        return "chip(2mm,1.2mm,1.4mm,3.6mm,1.8mm)"
    return pat[1].strip()


def measure(spec, d):
    if d["model"] == "kelvin":
        match = re.fullmatch(r"lands\(([^)]+)\)", spec)
        assert match
        pads = [list(map(int, p.split())) for p in match[1].split(",")]
        ok = kelvin(pads, d["dimensions_um"])
        return {"status": "PARTIAL" if ok else "FAIL", "pads_um": pads}
    match = re.fullmatch(r"chip\(([^)]+)\)", spec)
    assert match
    tokens = [s.strip() for s in match[1].split(",")]
    assert all(s.endswith("mm") for s in tokens)
    args = [Decimal(n.removesuffix("mm")) * 1000 for n in tokens]
    assert all(u == int(u) and u > 0 for u in args)
    pitch, axial, across, x, y = map(int, args)
    metric = [pitch - axial, axial, across]
    fits = x >= d["body_max_um"][0] and y >= d["body_max_um"][1]
    land = metric[0] > 0 and bounds(metric, d["land_um"])
    return dict(
        status="PASS" if land and fits else "FAIL",
        land_um=metric,
        body_um=[x, y],
        body_fits=fits,
        land_fits=land,
    )


def replace_mpn(system, alternatives):
    branch = deepcopy(system)
    edits = []
    for board in branch["boards"]:
        for ref, old in board["bom"].items():
            if old not in alternatives:
                continue
            new = alternatives[old]["mpn"]
            expr = rf'^({re.escape(ref)}\s*=\s*part\("[^"]+",\s*)"{re.escape(old)}"(\))'
            text, count = re.subn(expr, rf'\1"{new}"\2', board["text"], flags=re.M)
            assert count == 1
            board["text"] = text
            board["bom"][ref] = new
            edits.append([board["id"], ref, old, new])
    return branch, edits


def audit(system, selected, docs, alternatives, native):
    boards = {b["id"]: b for b in system["boards"]}
    rows = {(r["board"], r["ref"]): r for r in native["rows"]}
    evidence = []
    for r in selected:
        k = r["board"], r["ref"]
        b = boards[k[0]]
        name = b["bom"][k[1]]
        assert name == rows[k]["mpn"]
        if name == r["mpn"]:
            d = docs.get(name)
        else:
            d = alternatives[r["mpn"]]
            assert d["mpn"] == name
        spec = footprint(b["text"], k[1], name)
        if d:
            check = measure(spec, d)
            if d["model"] == "symmetric" and not any(None in v for v in d["land_um"]):
                assert rows[k]["geometry"] == ("PASS" if check["land_fits"] else "FAIL")
            else:
                assert rows[k]["geometry"] == "UNKNOWN"
            basis = d["basis"]
        else:
            assert name in alternatives and rows[k]["identity"] == "UNKNOWN"
            assert rows[k]["geometry"] == "UNKNOWN"
            check = dict(status="UNKNOWN")
            basis = "secondary"
        evidence.append(
            dict(board=k[0], ref=k[1], mpn=name, basis=basis, spec=spec, **check)
        )
    return evidence


def exercise(docs):
    assert not bounds([50, 100], [[None, 49], [100, None]])
    assert not bounds([20, 99], [[None, 49], [100, None]])
    assert bounds([49, 100], [[None, 49], [100, None]])
    d = next(x for x in docs.values() if x["model"] == "kelvin")
    pads = [
        [-2985, 635, 2290, 2030],
        [2985, -635, 2290, 2030],
        [-2985, -1270, 1700, 760],
        [2985, 1270, 1700, 760],
    ]
    assert kelvin(pads, d["dimensions_um"])
    for i in range(4):
        for j in range(4):
            mutated = deepcopy(pads)
            mutated[i][j] += 1
            assert not kelvin(mutated, d["dimensions_um"])
    assert not kelvin([[x, -y, w, h] for x, y, w, h in pads], d["dimensions_um"])


def check_branch(out, root, system, selected, docs, alternatives, verify):
    out.mkdir(parents=True, exist_ok=True)
    before = review(root, system)
    source = audit(system, selected, docs, alternatives, before)
    revised = deepcopy(system)
    for change in before["branches"]:
        b = next(b for b in revised["boards"] if b["id"] == change["id"])
        assert sha256(b["text"].encode()).hexdigest() == change["before_sha256"]
        b["text"] = change["text"]
        assert sha256(b["text"].encode()).hexdigest() == change["after_sha256"]
    after = review(root, revised)
    assert not after["branches"]
    target = audit(revised, selected, docs, alternatives, after)
    assert not after["summary"]["counts"]["geometry"].get("FAIL")
    for a, b in zip(source, target, strict=True):
        assert (a["spec"] != b["spec"]) == (a["status"] == "FAIL")
    for name, packet, checks in [("before", before, source), ("after", after, target)]:
        save(out / f"{name}.json", packet)
        save(out / f"{name}-independent.json", checks)
    result = dict(
        before=before["summary"],
        after=after["summary"],
        basis=Counter(t["basis"] for t in target),
        original_geometry=Counter(t["status"] for t in source),
        revised_geometry=Counter(t["status"] for t in target),
    )
    assert not result["revised_geometry"]["FAIL"]
    assert all(r["ratings"] == "UNKNOWN" for r in after["rows"])
    for board in revised["boards"]:
        del board["audit"]
    save(out / "candidate.json", revised)
    if verify:
        result["cam"] = physical(revised, out)
    return result


def main(out, verify):
    baseline = out / "baseline"
    baseline.mkdir(parents=True, exist_ok=True)
    system, _ = candidate(baseline, True)
    previous = read(baseline / "after.json")
    selected = [r for r in previous["rows"] if r["geometry"] == "UNKNOWN"]
    assert len(selected) == 25
    raw = read(BASE / "system.json")
    rows = run(dict(raw, op="resolve_bom", update_lands=True, detail=True))["rows"]
    for board in system["boards"]:
        board["audit"] = {}
        for r in rows:
            if r["board"] == board["id"]:
                key = "r_ohm" if r["package"].startswith("R") else "c_f"
                board["audit"][r["ref"]] = {
                    "parameters": {key: nominal(r["requested"])[0]}
                }
    root = out / "overlay"
    docs, alternatives = projection(root)
    exercise(docs)
    trial, substitutions = replace_mpn(system, alternatives)
    assert len(substitutions) == sum(r["identity"] == "UNKNOWN" for r in selected)
    result = dict(
        baseline=previous["summary"],
        evidence_sha256=sha(COVERAGE),
        substitutions=substitutions,
        physical_validation=False,
        approved=False,
    )
    for label, q in [("original", system), ("alternative", trial)]:
        result[label] = check_branch(
            out / label, root, q, selected, docs, alternatives, verify
        )
        assert (
            result[label]["after"]["counts"]["parameters"]
            == result["baseline"]["counts"]["parameters"]
        )
    assert (
        result["original"]["after"]["counts"]["identity"]
        == result["baseline"]["counts"]["identity"]
    )
    save(out / "summary.json", result)
    print(enc(result).decode())
    if verify and any(
        result[k]["cam"]["status"] != "PASS" for k in ("original", "alternative")
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("build/s31/catalog/check"))
    ap.add_argument(
        "--system", action="store_true", help="regenerate both branches and audit CAM"
    )
    args = ap.parse_args()
    if not __debug__:
        raise SystemExit("run without python -O")
    main(args.out, args.system)
