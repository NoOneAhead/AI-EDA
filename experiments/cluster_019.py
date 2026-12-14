"""Derive search exclusions from measured copper interruptions. Never inject routes."""

import concurrent.futures
import json
import re
import time
from pathlib import Path

from common_019 import CFG, TMP, A, encode, physics, read, save

root = TMP / "branches"


def baseline():
    return [
        p
        for p in read(Path("output/v0.18.0/returns.json"))["current"]["cuts"]
        if p["action"] == "check_reroute"
    ]


def disks(cuts, diameter=200):
    return [
        [
            p["net"],
            p["layer"],
            *[(x + y) // 2 for x, y in zip(p["a"], p["b"])],
            diameter,
        ]
        for p in cuts
    ]


def variant(name, cuts=(), diameter=200, stack="A", move=None):
    source = A.read_text()
    pre, part = source.rsplit("\npartition ", 1)
    content = json.loads(part)
    if stack != "A":
        pre = pre.replace(
            "dielectric L3 thickness=0.50mm", "dielectric L3 thickness=0.53mm"
        )
    if stack == "C":
        pre = pre.replace(
            "layer L4 ground net=GND\nlayer L5 power net=N0_VCC",
            "layer L4 power net=N0_VCC\nlayer L5 ground net=GND",
        )
        pre = re.sub(r"(zone \S+) L5 ", r"\1 L4 ", pre)
    if move:
        cap, dx, dy = move

        def shift(code, pattern):
            def f(m):
                return m[1] + f"{float(m[2]) + dx:.3f}mm,{float(m[3]) + dy:.3f}mm,"

            code, n = re.subn(
                r"(pose " + pattern + r" = )([0-9.]+)mm,([0-9.]+)mm,", f, code
            )
            assert n > 0
            return code

        pre = shift(pre, r"N[0-9]+_" + cap)
        poses = [
            x.replace("pose N0_", "pose ", 1)
            for x in pre.splitlines()
            if x.startswith("pose N0_")
        ]
        content["source"] += "\n" + "\n".join(poses) + "\n"
    if cuts:
        content["avoid"] = disks(cuts, diameter)
    root.mkdir(parents=True, exist_ok=True)
    file = root / (name + ".board")
    file.write_text(
        pre + "\npartition " + encode(content).decode() + "\n", newline="\n"
    )
    return file


def trial(args):
    start = time.perf_counter()
    f = variant(*args)
    r = physics(f, dict(op="return_path", pitch_um=200, detail=True), False)
    cuts = r.get("cuts", [])
    row = dict(
        name=args[0],
        args=args[2:],
        seconds=time.perf_counter() - start,
        count=len(cuts),
        reroute=sum(x["action"] == "check_reroute" for x in cuts),
        adc=sum("_ADC" in x["net"] for x in cuts),
        extra=sum(x.get("excess_um", 0) for x in cuts),
        error=r.get("error"),
        hash=r.get("trace", {}).get("copper"),
    )
    print(
        row["name"],
        row["count"],
        row["reroute"],
        row["adc"],
        round(row["extra"]),
        row["error"],
        round(row["seconds"], 1),
        flush=True,
    )
    save(f.with_suffix(".json"), r)
    return row


def sweep(jobs, key):
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(trial, jobs))
    save(root / (key + ".json"), results)
    return results


if __name__ == "__main__":
    cuts = baseline()
    sweep(
        [
            ("B", [], 0, "B"),
            ("C", [], 0, "C"),
            ("D", cuts),
            ("Dsmall", cuts, 20),
            ("Dlarge", cuts, 500),
            ("Dadc", [x for x in cuts if "ADC" in x["net"]]),
            ("D0", cuts[:3]),
            ("D1", [x for x in cuts if "ADC7" in x["net"]]),
        ],
        "trial",
    )


def emquery():
    return dict(
        op="emc",
        hz=CFG["reference_hz"],
        ground="GND",
        budget_ohm=1.0,
        pitch_um=200,
        detail=True,
        temp_c=40,
        bypass=dict(esr_ohm=0.03, esl_h=0.7e-9, mount_h=1.5e-9, fraction=0.7),
    )


def candidates():
    cuts = baseline()
    jobs = [
        ("B", [], 0, "B"),
        ("C", [], 0, "C"),
        ("D", cuts),
        ("Dsmall", cuts, 20),
        ("Dlarge", cuts, 500),
        ("Dadc", [x for x in cuts if "ADC" in x["net"]]),
        ("D1", [x for x in cuts if "ADC7" in x["net"]]),
        ("D0", cuts[:3]),
    ]
    jobs.extend(
        [
            ("M" + str(i), cuts, 200, "C", m)
            for i, m in enumerate(
                [
                    ("C1", -0.125, 0),
                    ("C4", 0, 0.125),
                    ("C2", 0, -0.125),
                    ("C3", 0.25, 0),
                    ("C5", 0.125, 0),
                    ("C6", 0, 0.25),
                ]
            )
        ]
    )
    for j, m in enumerate(
        [("C5", 0.125, 0), ("C5", 0, 0.125), ("C5", 0.25, 0), ("C5", 0, -0.125)]
    ):
        jobs.extend(
            [
                ("P" + str(j), [], 0, "C", m),
                ("Q" + str(j), cuts, 200, "B", m),
                ("L" + str(j), cuts, 200, "A", m),
            ]
        )
    results = sweep(jobs, "search")
    return results
