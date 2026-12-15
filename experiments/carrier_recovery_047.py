"""From Chinese intent to alternate carrier, including independent DFT/CAM readback.
Runs the native compiler afresh. No saved candidate is ever used as the design input.
"""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
import json
import subprocess

import cam_022 as cam


def check(test, reason):
    if not test:
        raise AssertionError(reason)


def read(p):
    return json.loads(Path(p).read_bytes())


def save(p, obj):
    p.write_text(
        json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf8"
    )


def invoke(exe, request, out=None, reject=False):
    cmd = [str(exe), "hdi", "-"]
    if out:
        cmd += ["--out", str(out)]
    proc = subprocess.run(
        cmd, input=json.dumps(request).encode(), capture_output=True, timeout=900
    )
    check(proc.stdout, proc.stderr[:300])
    v = json.loads(proc.stdout)
    if reject:
        check("error" in v, v.keys())
        return v["error"]
    check(proc.returncode == 0 and "error" not in v, v.get("error"))
    return v


def authority(exe, src, root, detail):
    baseline = invoke(exe, src | dict(stage="compile"))
    ask = src | dict(stage="review", detail=detail, recover=True)
    r = invoke(exe, ask)
    check(r["spec_sha256"] == baseline["spec_sha256"], "changed original")
    check(
        r["ok"] is False and r["holds"] and r["acceptance"] == "unknown",
        "silent promotion",
    )
    rec = r["recovery"]
    check(
        rec["conditional_screen"] and not rec["accepted"] and not rec["qualified"],
        rec.get("error"),
    )
    check("candidate" in rec if detail else "candidate" not in rec, "detail")
    if not detail:
        return r
    check(
        r["spec"] == baseline["spec"]
        and r["interpretation"] == baseline["interpretation"],
        "changed intent",
    )
    before = r["design"]
    check(
        before["status"] == "screen_failed" and before["coupled"]["max_rise_k"] > 30,
        "original lost",
    )
    candidates = rec["history"]
    check(
        len(candidates) == rec["attempts"] == 2
        and not candidates[0]["conditional_screen"]
        and candidates[1]["conditional_screen"],
        "discarded trial",
    )
    check(
        [v["eta"] for v in candidates[0]["sweep"]] == [0.90, 0.85, 0.80]
        and candidates[0]["sweep"][-1]["rise_k"] > 30,
        "80% failure lost",
    )
    old = read(root / "output/v0.42.0/conversion/summary.json")
    hot = {v["name"]: v["coupled_k"] for v in old["cases"]}
    check(hot["85-direct-500"] > 30 and hot["90-star-500"] < 30, "old thermal inputs")
    for row in candidates:
        check(
            row["source"]
            == r["spec"]
            | dict(
                detail=True,
                buck_efficiency=0.8,
                local_pickup=True,
                converter_outer_um=row["outer_um"],
                package_revisions={"TCAN332DR": "D0008A-01"},
            ),
            "altered branch",
        )
        check(
            0 < len(row["trials"]) <= 4
            and all(v.get("expanded", 0) <= 350000 for v in row["trials"]),
            "budget",
        )
    return r


def readback(exe, c, lib, folder):
    d = invoke(exe, c["source"])
    u = c["design"]
    check(
        not d["ok"]
        and d["conditional_screen"]
        and d["conversion"]["loaded_accuracy"] is None,
        "unearned converter accuracy",
    )
    check(
        d["schematic"] == u["schematic"] and d["local_sense"] == u["local_sense"],
        "local pickup",
    )
    s = d["solution"]
    check(
        s["routes"] == u["solution"]["routes"] and s["board"] == u["solution"]["board"],
        "different copper on replay",
    )
    check(
        s["board"]["dielectric"] == [70, 1320, 70]
        and s["board"]["copper"] == [35] * 4
        and s["board"]["budget"] == 32000,
        "laminate or router changed",
    )
    check(
        len(d["local_sense"]["branches"]) == 4
        and d["request"]["placement"]["budget"] == 1200000,
        "placement or feedback",
    )
    q = dict(
        op="power_access",
        repair=True,
        detail=True,
        board=s["board"],
        routes=s["routes"],
    )
    a = invoke(exe, q, folder)
    check(a["ok"] and not a["open"] and a["key"] == c["access"]["key"], "DFT")
    check(
        a["board"] == c["access"]["board"] and a["routes"] == c["access"]["routes"],
        "DFT copper mismatch",
    )
    check(
        invoke(exe, dict(op="check", board=a["board"], routes=a["routes"]))["ok"], "DRC"
    )
    result = cam.verify(folder, a["board"], a["routes"], lib)
    return result, a


def cases(exe, candidate, access):
    def audit(x):
        op = dict(
            op="rail_audit",
            board=access["board"],
            routes=access["routes"],
            conditions=x["conditions"],
        )
        a = invoke(exe, op)
        check(
            a["board"] == access["key"]
            and a["ok"]
            and a["converged"]
            and abs(a["balance_w"]) < 1e-7,
            "audit",
        )
        check(
            abs(a["max_rise_k"] - x["audit"]["max_rise_k"]) < 1e-6,
            "thermal replay mismatch",
        )
        return a

    legacy = []
    check(
        [x["efficiency_assumed"] for x in candidate["sensitivity"]]
        == [0.90, 0.85, 0.8],
        "efficiency scenarios",
    )
    for v in candidate["sensitivity"]:
        q = v["conditions"]
        exported = 0.11 * 3.432 / v["efficiency_assumed"]
        check(
            abs(q["loads"][0]["amps"] * 5.25 - exported) < 1e-10
            and abs(sum(q["watts"].values()) - exported) < 1e-10,
            "conversion loss duplication",
        )
        legacy.append(audit(v)["max_rise_k"])
    probes = []
    check(
        [
            (x["conditions"]["pitch_um"], x["conditions"]["heat_model"])
            for x in candidate["stress"]
        ]
        == [(500, "point"), (500, "slices"), (250, "point")],
        "thermal models",
    )
    for v in candidate["stress"]:
        q = v["conditions"]
        a = audit(v)
        feed, *devices = a["terminals"]
        loads = q["loads"]
        watts = q["watts"]
        check(
            not set(candidate["design"]["schematic"]["nc"]).intersection(watts),
            "heat at NC",
        )
        bias = 3.432 / (4700 * 0.99 * (1 - 55e-4))
        check(
            [z["sink"] for z in loads]
            == [
                ["UP.2", "UP.1"],
                ["UC.3", "UC.2"],
                ["UR.8", "UR.5"],
                ["RPC.1", "JLC.1"],
                ["RPR.1", "JLR.1"],
            ],
            "sinks",
        )
        check(
            all(
                abs(x["amps"] - i) < 1e-12
                for x, i in zip(loads[1:], [0.06, 0.05, bias, bias], strict=True)
            ),
            "altered stress",
        )
        target = (0.11 + 2 * bias) * 3.432 / 0.8
        check(
            abs(feed["actual_v"] * loads[0]["amps"] - target) < 1e-7
            and abs(watts["UP.9"] - 0.2 * target) < 1e-7,
            "converter input or loss",
        )
        check(
            abs(v["external_dir_w"] - bias * 3.432) < 1e-8
            and abs(
                4.75 * loads[0]["amps"]
                + 3.432 * bias
                - a["copper_w"]
                - sum(watts.values())
            )
            < 1e-7,
            "source imbalance",
        )
        check(v["headroom_margin_v"] > 0 and v["device_margin_v"] > 0, "DC proxy")
        for id_, row, current in zip(
            ("UC", "UR", "RPC", "RPR"), devices, loads[1:], strict=True
        ):
            power = sum(w for k, w in watts.items() if k.startswith(id_ + "."))
            check(abs(power - current["amps"] * row["actual_v"]) < 1e-7, "device power")
        probes.append(
            dict(
                rise_k=a["max_rise_k"],
                residual_w=v["residual_w"],
                feed_v=feed["actual_v"],
                model=q["heat_model"],
                pitch_um=q["pitch_um"],
            )
        )
    return dict(sweep_k=legacy, stresses=probes)


def negative(exe, q, c, a):
    bad = {}

    def denied(k, v):
        bad[k] = invoke(exe, v, reject=True)

    for k, v in dict(
        stage="design",
        portfolio={"buck_efficiency": 0.9},
        package_revisions={"TCAN332DR": "D0008A-01"},
    ).items():
        denied("recover_" + k, q | {k: v})
    src = c["source"]
    for k, v in dict(
        converter_outer_um=720,
        buck_efficiency=0.4,
        can_bps=1000001,
        termination_tolerance=0.0001,
        local_pickup=False,
        package_revisions={"TCAN332DR": "D0008A-forged"},
    ).items():
        denied(k, src | {k: v})
    broken = deepcopy(a["board"])
    next(p for p in broken["parts"] if p["id"] == "UC")["package"]["height"] -= 10
    denied("stale_revision", dict(op="check", board=broken, routes=a["routes"]))
    cond = deepcopy(c["stress"][0]["conditions"])
    cond["loads"][1]["sink"].reverse()
    denied(
        "reverse_power",
        dict(op="rail_audit", board=a["board"], routes=a["routes"], conditions=cond),
    )
    check(
        not invoke(
            exe,
            dict(
                op="check",
                board=a["board"],
                routes=[x for x in a["routes"] if x["net"] != "SW"],
            ),
        )["ok"],
        "SW open",
    )
    bad["missing_switch_copper"] = "open"
    return bad


def main():
    ap = ArgumentParser(description=__doc__)
    ap.add_argument("--exe", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument(
        "--short",
        action="store_true",
        help="Repeat the full search in compact response mode.",
    )
    args = ap.parse_args()
    root, exe, dst = args.root.resolve(), args.exe.resolve(), args.out.resolve()
    dst.mkdir(parents=True, exist_ok=False)
    x = next(
        z
        for z in read(root / "examples/acceptance/public.json")["projects"]
        if z["id"] == 6
    )
    q = dict(
        op="hardware_brief",
        text=x["requirement"],
        size_mm=x["size_mm"],
        layers=x["layers"],
    )
    request = q | dict(recover=True, stage="review", detail=True)
    save(dst / "request.json", request)
    r = authority(exe, q, root, True)
    save(dst / "result.json", r)
    c = r["recovery"]["candidate"]
    for key in ("source", "design", "access"):
        save(dst / (key + ".json"), c[key])
    lib = read(root / "library/hdi/index.json")["entries"] | read(
        root / "library/hdi/parts23.json"
    )
    mapping, access = readback(exe, c, lib, dst / "CAM")
    tests = negative(exe, request, c, access)
    report = cases(exe, c, access) | dict(
        cam=mapping,
        rejected=tests,
        original_k=r["design"]["coupled"]["max_rise_k"],
        key=access["key"],
    )
    if args.short:
        short = authority(exe, q, root, False)
        check(
            all(
                v == r["recovery"][k]
                for k, v in short["recovery"].items()
                if k != "elapsed_us"
            ),
            "summary disagreement",
        )
        save(dst / "compact.json", short)
    save(dst / "summary.json", report)
    print(
        json.dumps(
            dict(
                key=access["key"],
                faults=len(tests),
                sweep=report["sweep_k"],
                stresses=report["stresses"],
            )
        )
    )


if __name__ == "__main__":
    main()
