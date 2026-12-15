"""Replay the public complete boards without changing costs or bus constraints."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
from statistics import median

import ddr_parts_039 as ref

MEMORY = Path("output/v0.39.0/memory")
POLICIES = ("original", "escape", "distributed", "balanced", "fanout")
POSE = {"at", "rot", "bottom"}


def write(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2)
        + "\n",
        encoding="utf-8",
    )


def call(exe, req, *, negative=False):
    cmd = subprocess.run(
        [str(exe.resolve()), "hdi", "-"],
        input=json.dumps(req, allow_nan=False).encode(),
        capture_output=True,
        check=False,
    )
    ref.require(cmd.stdout, "empty CLI response", cmd.stderr[:180])
    out = ref.loads(cmd.stdout)
    rejected = isinstance(out.get("error"), str)
    if negative:
        ref.require(
            rejected and out["error"].startswith("E_HDI"),
            "accepted invalid policy",
            req,
        )
    else:
        ref.require(cmd.returncode == 0 and not rejected, "CLI error", out.get("error"))
    return out


def reference():
    book = ref.reference(Path("library/ddr/parts.json"))
    ext = ref.reference(Path("library/bga/parts.json"))
    records = book["parts"].copy()
    for code in book["interfaces"]["imports"]["bga"]:
        ref.require(code not in records, "duplicate import", code)
        records[code] = ext["parts"][code]
    expected = {
        m: ref.reference(Path(f"knowledge/data22/oracle-{m}.json"), h)
        for m, h in ref.ORACLES.items()
    }
    ref.oracle_check(book, expected)
    ref.parts_check(book)
    return book, records, expected


def protocol_faults(exe, spec):
    bad = [
        {"placement_policy": "unknown"},
        {"coupon": "lane"},
        {"stage": "netlist"},
        {"bypass_retreat_um": -400},
        {"bypass_retreat_um": 100},
        {"bypass_retreat_um": 2800},
        {"bypass_retreat_um": 400, "placement_policy": "escape"},
        {"termination_exit": "far", "aligned_termination": False},
        {"termination_exit": "wrong", "aligned_termination": True},
        {
            "termination_exit": "gap_in",
            "placement_policy": None,
            "aligned_termination": True,
        },
    ]
    q = spec | {"placement_policy": "fanout"}
    return [call(exe, q | d, negative=True)["error"] for d in bad]


def compare(baseline, actual, reference_data):
    for key in (
        "schematic",
        "bypass",
        "conditions",
        "hard_failures",
        "selected",
        "screen",
    ):
        ref.require(actual[key] == baseline[key], "nongeometric change", key)
    ref.require(
        (actual["parts"], actual["nets"]) == (173, 110)
        and actual["strict_length_rules"]
        and not any(actual[k] for k in ("ok", "routed", "qualified", "measured"))
        and actual["hard_failures"] == ["MPU_FMAX_CORNER", "DDR_CL6_CWL5_CORNER"],
        "engineering status",
    )
    a, b = baseline["request"], actual["request"]
    old, r = a["board"], b["board"]
    ref.require(
        a | {"board": r} == b and old | {"parts": r["parts"]} == r, "solver/stack/rules"
    )
    ref.require(
        b["board_limit"] == 1_500_000
        and r["budget"] == 30_000
        and len(r["pairs"]) == 90
        and len(r["coupled"]) == 3,
        "frozen budget",
    )
    for p, q in zip(old["parts"], r["parts"], strict=True):
        mutable = POSE
        if (
            p["id"] in r["rules"].get("fixed", [])
            or set(p["bind"].values()).intersection(r.get("locked", []))
            or p["id"] in ("U1", "U2")
        ):
            mutable = set()
        ref.require(
            p | {k: q[k] for k in mutable if k in q} == q,
            "changed binding or frozen pose",
            p["id"],
        )
    ref.net_check(actual, *reference_data)
    geometry = ref.geometry_check(actual, *reference_data)
    ref.require(
        geometry["nearby_bypass"] == 32
        and not geometry["over_nearest_limit"]
        and geometry["over_assigned_limit"] == 0
        and geometry["mpu_under_body"] >= 3
        and actual["hs_center_screen"]["ok"]
        and geometry["mpu_under_body"] == actual["hs_center_screen"]["mpu_under"]
        and not actual["hs_center_screen"]["via_lengths_verified"],
        "assigned supply and ground proximity",
    )
    return geometry


def replay(exe, request, folder, routed):
    board = request["board"]
    solution = call(exe, request) if routed else {"routes": []}
    cold = call(exe, {"op": "check", "board": board, "routes": solution["routes"]})
    ref.require(cold["geometry_drc"] and not cold["qualified"], "cold DRC")
    if not routed:
        ref.require(len(cold["open"]) == 110, "empty copper")
        return {"geometry_drc": True, "route_attempted": False}
    ref.require(
        cold["open"] == solution["open"]
        and solution["erc"]
        and solution["geometry_drc"]
        and solution["expanded"] <= request["board_limit"]
        and solution["connected"] == 110 - len(cold["open"]),
        "cold copper disagreement",
    )
    write(folder / "solution.json", solution)
    write(folder / "cold.json", cold)
    return {
        k: solution[k]
        for k in ("geometry_drc", "connected", "expanded", "open", "errors", "key")
    }


def diagnostics(seed):
    # Frozen exploratory lineage. Never added to the historical denominator.
    # Compare relocation after launch vias blocked supply/return by the receiver.
    if seed["candidate"] != 73:
        return
    options = (
        {"R": "far", "I": "gap_in", "O": "gap_out"}
        if seed["aligned_termination"]
        else {"D": None}
    )
    for policy in ("balanced", "distributed", "fanout"):
        for key, exit_name in options.items():
            for margin in (0, 400, 800) if exit_name else (400, 800):
                req = seed | {"placement_policy": policy, "bypass_retreat_um": margin}
                if exit_name:
                    req["termination_exit"] = exit_name
                yield (
                    f"{policy}-{seed['candidate']:02}-{int(seed['aligned_termination'])}-{key}{margin}",
                    req,
                )


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--route-exe", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--placements-only", action="store_true")
    parser.add_argument("--diagnostics", action="store_true")
    parser.add_argument("--extensions", nargs="*", type=Path, default=[])
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    spec = ref.loads((MEMORY / "buffered-precision.source.json").read_bytes())
    historic = ref.loads((MEMORY / "summary.json").read_bytes())["variants"]
    ref.require(len(historic) == 8, "historical denominator")
    refs = reference()
    rejects = protocol_faults(args.exe, spec)
    extra = [ref.loads(p.read_bytes()) for p in args.extensions]
    rows, extensions = [], []
    for index, case in enumerate(historic):
        seed = spec | {
            "candidate": case["ordinal"],
            "aligned_termination": case["aligned"],
        }
        baseline = call(args.exe, seed)
        if index == 0:
            rejects.extend(ref.negative_nets(baseline, *refs))
        group = [
            (k, seed | ({"placement_policy": k} if k != "original" else {}))
            for k in POLICIES
        ]
        extra_trials = list(diagnostics(seed)) if args.diagnostics else []
        for i, x in enumerate(extra):
            if all(x.get(k) == v for k, v in seed.items()):
                extra_trials.append((f"extension-{i:03}", x))
        for label, source in [*group, *extra_trials]:
            is_extension = label not in POLICIES
            name = (
                label
                if is_extension
                else f"{label}-{case['ordinal']:02}-{int(case['aligned'])}"
            )
            policy = source.get("placement_policy", "original")
            folder = args.out / name
            folder.mkdir(exist_ok=True)
            write(folder / "source.json", source)
            actual = (
                call(args.exe, source)
                if is_extension or policy != "original"
                else baseline
            )
            geometry = compare(baseline, actual, refs)
            request = actual["request"]
            write(folder / "assembly.json", actual)
            write(folder / "request.json", request)
            copper = replay(
                args.route_exe or args.exe, request, folder, not args.placements_only
            )
            targets = actual["placement"]["targets"]
            caps = {p["part"] for p in actual["bypass"]}
            worst = max(
                (t for t in targets if t["part"] in caps), key=lambda t: t["center_um"]
            )
            item = {
                "name": name,
                "policy": policy,
                "historical_connected": case["connected"],
                "hs": geometry,
                "longest_bypass_center": worst,
                "cluster": actual["layout"].get("cluster"),
                "engineering_failures": actual["hard_failures"],
                **copper,
            }
            (extensions if is_extension else rows).append(item)
            print(name, copper.get("connected", "placement"), flush=True)
    ref.require(
        len(extensions) == len(extra) + (33 if args.diagnostics else 0),
        "unmatched extension",
    )
    summary = {}
    for k in POLICIES:
        values = [x["connected"] for x in rows if x["policy"] == k and "connected" in x]
        if values:
            summary[k] = {
                "all": values,
                "median": median(values),
                "min": min(values),
                "max": max(values),
            }
    result = {
        "qualified": False,
        "measured": False,
        "placement_binary_sha256": hashlib.sha256(args.exe.read_bytes()).hexdigest(),
        "copper_binary_sha256": hashlib.sha256(
            (args.route_exe or args.exe).read_bytes()
        ).hexdigest(),
        "per_policy_n": len(historic),
        "faults": rejects,
        "by_policy": summary,
        "cases": rows,
        "exploratory": extensions,
    }
    write(args.out / "summary.json", result)
    print(json.dumps(summary))


if __name__ == "__main__":
    run()
