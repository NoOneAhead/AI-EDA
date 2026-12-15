"""Independent passive verification. Never modify the historical board or old placeholder set."""

import argparse
import csv
import itertools
import json
import math
import re
import subprocess
from copy import deepcopy
from pathlib import Path

from common_024 import EXE, enc, read, run, save, sha

BASE = Path("output/v0.28.0/F/revised")


def nominal(value):
    match = re.fullmatch(r"([\d.]+)([kpnu]?)(?: (\d+)V)?", value)
    assert match, value
    n, suffix, v = match.groups()
    scales = {"": 1, "k": 1000, "u": 1e-6, "n": 1e-9, "p": 1e-12}
    return float(n) * scales[suffix], float(v or 0)


def resolve(out, verify):
    system = read(BASE / "system.json")
    old = {(b, k) for b, k, _ in read(BASE / "mechanical.json")["placeholder_values"]}
    with (BASE / "bom.csv").open(encoding="utf8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    numeric = {
        (r["board"], r["ref"]): r for r in rows if r["value_or_mpn"][0].isdigit()
    }
    assert old <= numeric.keys()
    fields = list(rows[0])
    req = dict(system, op="resolve_bom", update_lands=True, detail=True)
    answer = run(req)
    assert answer["ok"] and not answer["summary"]["qualified"]
    selected = {(r["board"], r["ref"]): r for r in answer["rows"]}
    assert numeric.keys() == selected.keys()
    assert answer["summary"]["total"] == len(rows)
    assert answer["summary"]["selection_sha256"] == sha(
        "library/selection/passives.json"
    )
    mapped = deepcopy(system)
    for cand, board in zip(answer["boards"], mapped["boards"], strict=True):
        assert board["id"] == cand["id"] and cand["pins"] == len(board["expected"])
        for ref, prev in board["bom"].items():
            key = board["id"], ref
            if key not in numeric:
                assert cand["bom"][ref] == prev
                continue
            row = selected[key]
            assert prev == row["requested"] == numeric[key]["value_or_mpn"]
            assert row["terminals"] == [board["expected"][f"{ref}.{i}"] for i in (1, 2)]
            mpn = row["mpn"]
            assert cand["bom"][ref] == mpn
            part = answer["devices"][mpn]
            spec = answer["profiles"][part["profile"]]
            assert spec["package"] == numeric[key]["footprint"]
            value, volts = nominal(prev)
            assert math.isclose(part["value"], value, rel_tol=1e-12)
            assert part["rated_v"] >= volts
            assert part["source"].startswith("https://") and spec["manufacturer"]
            assert f'part("Sel_{part["profile"]}", "{mpn}")' in cand["text"]
            assert (
                f"footprint Sel_{part['profile']} = {spec['geometry']}" in cand["text"]
            )
            numeric[key].update(value_or_mpn=mpn, footprint="Sel_" + part["profile"])
        board.update(text=cand["text"], bom=cand["bom"])
    assert not run(
        dict(req, boards=[dict(req["boards"][0], expected={})]), strict=False
    ).get("ok")
    assert not run(
        dict(req, boards=[dict(req["boards"][0], bom={})]), strict=False
    ).get("ok")
    overloaded = deepcopy(req)
    first = next(k for b, k in numeric if b == overloaded["boards"][0]["id"])
    overloaded["boards"][0]["limits"] = {first: {"min_voltage_v": 1e4}}
    rejected = run(overloaded)
    assert not rejected["ok"] and rejected["summary"]["unresolved"] == 1
    compact = run(dict(req, detail=False))
    assert compact["summary"] == answer["summary"] and len(enc(compact)) < 2048
    save(out / "selection.json", answer)
    save(out / "candidate.json", mapped)
    with (out / "bom.csv").open("w", encoding="utf8", newline="") as f:
        w = csv.DictWriter(f, fields)
        w.writeheader()
        w.writerows(rows)
    status = dict(
        answer["summary"],
        historical=len(old),
        extra=sorted(numeric.keys() - old),
        source_sha256=sha(BASE / "system.json"),
        compact_bytes=len(enc(compact)),
    )
    if verify:
        check = run(mapped, strict=False)
        save(out / "hardware.json", check)
        assert check.get("ok") and not check["failures"], str(check)[:300]
        status.update(
            required=sum(b["required"] for b in check["boards"]),
            nc=sum(b["nc"] for b in check["boards"]),
            links=sum(m["pins"] for m in check["links"]),
        )
    return status


def reference(board, req, values, hz):
    # Independent conductance reduction by eliminating MID, then closed-form 2x2 solve.
    m = [[0j] * 3 for _ in range(3)]
    nodes = {"IN": 0, "OUT": 1, "MID": 2}
    m[0][0] += 1 / req["source_ohm"]
    m[1][1] += 1 / req["load_ohm"]
    for part, value in zip(board["parts"], values, strict=True):
        a, b = part["pins"]
        y = 1 / value if part["ref"][0] == "R" else 2j * math.pi * hz * value
        i = nodes[a]
        m[i][i] += y
        if b != "GND":
            j = nodes[b]
            m[j][j] += y
            m[i][j] -= y
            m[j][i] -= y
    if m[2][2]:
        for i, j in itertools.product(range(2), repeat=2):
            m[i][j] -= m[i][2] * m[2][j] / m[2][2]
    det = m[0][0] * m[1][1] - m[0][1] * m[1][0]
    return abs(-m[1][0] / req["source_ohm"] / det)


def inverse(out):
    pool = [
        dict(package=p, value=x)
        for p, x in [
            ("R0805", "1k"),
            ("R0805", "10k"),
            ("C0805", "100n"),
            ("C0805", "1n"),
        ]
    ]
    req = dict(
        op="passive_synthesize",
        pool=pool,
        width="28mm",
        height="19mm",
        max_parts=3,
        source_peak_v=3.3,
        source_ohm=50,
        load_ohm=1e6,
        targets=[
            dict(hz=100, min_gain=0.90, max_gain=1.03),
            dict(hz=100000, min_gain=0, max_gain=0.05),
        ],
    )
    save(out / "intent.json", req)
    compact = run(req)
    assert compact["ok"] and len(enc(compact)) < 2048
    ans = run(dict(req, detail=True))
    save(out / "alternatives.json", ans)
    stock = {s["mpn"]: s for s in ans["pool"]}
    worst = 0
    routed = []
    for index, cand in enumerate(ans["candidates"]):
        parts = [stock[p["mpn"]] for p in cand["parts"]]
        for goal, nominal_gain in zip(req["targets"], cand["gain"], strict=True):
            ref = reference(cand, req, [p["value"] for p in parts], goal["hz"])
            worst = max(worst, abs(ref - nominal_gain))
            for corner in itertools.product((-1, 1), repeat=len(parts)):
                values = [
                    p["value"] * (1 + k * p["tolerance_pct"] / 100)
                    for k, p in zip(corner, parts, strict=True)
                ]
                gain = reference(cand, req, values, goal["hz"])
                assert goal["min_gain"] <= gain <= goal["max_gain"]
        path = out / f"filter{index}.board"
        assert "at(" not in cand["text"]
        path.write_text(cand["text"], encoding="utf8", newline="\n")
        erc, routed_board = [
            json.loads(subprocess.check_output([EXE, op, path]))
            for op in ("erc", "eval")
        ]
        assert erc["status"] == "pass" and routed_board["constraints"]["hard"] == "pass"
        routed.append(
            [routed_board["nets"], routed_board["length_um"], routed_board["vias"]]
        )
    assert worst < 1e-9 and len(routed) > 1
    assert ans["summary"]["tested"] == ans["summary"]["accepted"] + sum(
        ans["summary"]["rejections"].values()
    )
    stress = run(dict(req, source_peak_v=1e5))
    assert not stress["ok"] and stress["summary"]["rejections"]["peak_voltage"] > 0
    short = run(dict(req, budget=1))
    assert short["summary"]["truncated"] and short["summary"]["tested"] == 1
    return dict(
        ans["summary"],
        reference_abs=worst,
        routed=routed,
        compact_bytes=len(enc(compact)),
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("build/s29/catalog/check"))
    ap.add_argument("--system", action="store_true")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    result = dict(components=resolve(args.out, args.system), graphs=inverse(args.out))
    save(args.out / "summary.json", result)
    print(enc(result).decode())
