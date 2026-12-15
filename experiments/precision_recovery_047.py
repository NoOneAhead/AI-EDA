"""Rebuild a precision ADC from the public brief, audit every branch and read CAM."""
from argparse import ArgumentParser
from pathlib import Path
import json
import math
import subprocess
import cam_022


def check(test, label):
    if not test:
        raise AssertionError(label)


def read(p):
    return json.loads(p.read_bytes())


def save(p, value):
    p.write_text(json.dumps(value, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def run(exe, q, out=None, reject=False):
    proc = subprocess.run(
        [exe, "hdi", "-"] + (["--out", out] if out else []),
        input=json.dumps(q).encode(),
        capture_output=True,
        timeout=1500,
    )
    check(proc.stdout, proc.stderr[:500])
    v = json.loads(proc.stdout)
    if reject:
        check("error" in v, tuple(v))
        return v["error"]
    # The CLI deliberately exits 1 for a solved but failed engineering screen.
    # Protocol errors, missing JSON and other exit codes are still fatal.
    expected = 1 if v.get("status") == "fail" and v.get("ok") is False else 0
    check(proc.returncode == expected and "error" not in v,
          (proc.returncode, v.get("status"), v.get("error")))
    return v


def audit(a, c, pairs):
    r = a["recovery"]
    rows = r["rows"]
    check(len(rows) == 3 * (1 + len(pairs)) == r["tried"], "full portfolio")
    check(len({json.dumps(t["front_end"], sort_keys=True) for t in rows}) == len(rows), "duplicate")
    check(not r["accepted"] and not r["qualified"] and not r["ripple_verified"], "scope")
    check(r["conditions"] == c, "conditions changed")
    check(a["ok"] == (a["baseline_review_ok"] and r["baseline_conditional"]), "upstream status")
    check(rows[0]["key"] == a["design"]["key"], "upstream candidate changed")
    check(r["cost"]["audit_attempts"] <= r["cost"]["audit_cap"], "post check budget")
    scores = []
    for i, row in enumerate(rows):
        check(i == row["index"], "order")
        check(all(t.get("expanded", 0) <= 350000 for t in row.get("trials", [])), "work")
        if "assessment" not in row:
            check(row["status"] not in ("conditional", "fail"), "missing assessment")
            continue
        p = row["assessment"]
        check(p["board"] == row["key"] == row["fabrication"]["board"], "mixed copper")
        check(row["fabrication"]["ok"] and row["sense_direct_um"] > 0, "reference")
        check(p["extra_leak_na"] == c.get("extra_leak_na", 0), "leak")
        check(p["extra_ref_ppm"] == c.get("extra_ref_ppm", 0), "reference ppm")
        check(not p["ripple_verified"] and not p["qualified"], "claims")
        if "pulse" in c:
            check(p["pulse_mv_pp"] >= c["pulse"]["other_pp_mv"], "pulse envelope")
        if row["status"] == "conditional":
            check(p["ok"] and p["worst_mv"] <= p["limit_mv"], "budget")
            check(row["filter"]["within_nominal_odr_to_10x"] and row["host_margin_us"] >= 0, "timing")
            scores.append((p["worst_mv"], row["length_um"], row["vias"], i))
    check(bool(scores) == r["conditional_screen"], "admission")
    if scores:
        check(min(scores)[-1] == r["selected"], "ranking")
        check(r["candidate"]["key"] == r["key"] == r["replay"]["preview_key"], "candidate binding")
        check(r["replay"]["preview_conditions"] == c, "replay conditions")
        check(r["source"] == a["spec"] | {"detail": True} | (
            {} if not r["selected"] else {"front_end": rows[r["selected"]]["front_end"]}
        ), "changed requirement")
    else:
        check("candidate" not in r and "replay" not in r, "failed recovery exported")
    return dict(status=r["status"], selected=r.get("selected"), cost=r["cost"],
                baseline=r["baseline"], best=r.get("worst_mv"), remaining_na=r.get("remaining_na"),
                states=[t["status"] for t in rows])


def main():
    ap = ArgumentParser()
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--exe", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--short", action="store_true", help="only leakage stress plus negative input and CAM")
    ap.add_argument("--width-study", action="store_true", help="single pose and solve per width, no post-approval")
    args = ap.parse_args()
    exe, dst, root = args.exe.resolve(), args.out, args.root
    dst.mkdir(parents=True, exist_ok=False)
    p = next(x for x in read(root / "examples/acceptance/public.json")["projects"] if x["id"] == 3)
    brief = dict(op="hardware_brief", text=p["requirement"], size_mm=p["size_mm"], layers=p["layers"],
                 stage="review", recover=True, detail=True)
    pulse = dict(source_mohm=50, effective_nf=[3300, 80], esr_mohm=[20, 80], delta_ma=.4,
                 on_us=2, period_us=1000, other_pp_mv=.1)
    cases = {"leak": dict(extra_leak_na=8, pulse=pulse)}
    if not args.short:
        cases |= {"baseline": {}, "hysteresis": dict(extra_ref_ppm=45),
                  "ripple": dict(pulse=pulse | {"other_pp_mv": .6})}
    lib = read(root / "library/hdi/index.json")["entries"] | read(root / "library/hdi/parts23.json")
    pairs = read(root / "library/precision_rc/parts.json")["interfaces"]["pairs"]
    report = {}
    for label, c in cases.items():
        q = brief | {"precision_conditions": c}
        save(dst / (label + ".source.json"), q)
        a = run(exe, q)
        save(dst / (label + ".json"), a)
        report[label] = audit(a, c, pairs)
        if label in ("hysteresis", "ripple"):
            check(not a["ok"] and not a["recovery"]["conditional_screen"], label)
        if label != "leak":
            continue
        check(not a["ok"] and a["recovery"]["conditional_screen"], "leakage feedback required")
        s = a["recovery"]["replay"]
        save(dst / "replay.source.json", s)
        z = run(exe, s, dst / "CAM")
        save(dst / "replay.json", z)
        check(z["ok"] and z["artifact"]["status"] == "review_export", "CAM")
        check(math.isclose(z["worst_mv"], a["recovery"]["worst_mv"], abs_tol=1e-9), "cold metric")
        design = z["design"]
        sol = design["solution"]
        check(sol["routes"] == a["recovery"]["candidate"]["solution"]["routes"], "cold route")
        check(run(exe, dict(op="check", board=sol["board"], routes=sol["routes"]))["ok"], "DRC")
        report["cam"] = cam_022.verify(dst / "CAM", sol["board"], sol["routes"], lib)
        invalid = [
            brief | {"precision_conditions": {k: v}}
            for k, v in (("detail", True), ("matrices", False), ("extra_leak_na", -1),
                         ("extra_ref_ppm", -1), ("pulse", None), ("pulse", pulse | {"on_us": 1200}))
        ]
        invalid += [brief | {"stage": "compile"}, brief | {"recover": False, "precision_conditions": c},
                    s | {"stage": "place"}, s | {"preview_conditions": {"detail": True}},
                    s | {"front_end": pairs[0] | {"reference": "unknown"}},
                    s | {"front_end": pairs[0] | {"filter": pairs[-1]["filter"], "reference": "standard"}}]
        report["rejected"] = [run(exe, value, reject=True) for value in invalid]
        if not args.short:
            for name, bad in (("key", s | {"preview_key": "0"*64}),
                              ("drift", s | {"preview_conditions": {"extra_ref_ppm": 45}})):
                folder = dst / ("invalid-" + name)
                blocked = run(exe, bad, folder)
                check(not blocked["ok"] and not folder.exists(), "CAM emitted for " + name)
                save(dst / (name + ".json"), blocked)
        if args.width_study:
            report["widths"] = study(exe, dst, a["spec"], a["recovery"]["rows"])
    save(dst / "report.json", report)
    print(json.dumps(report, ensure_ascii=False))


def study(exe, dst, spec, rows):
    history = []
    for row in rows:
        f = row["front_end"]
        if f["reference"] == "paired":
            continue
        q = spec | dict(stage="netlist", detail=True, front_end=f)
        plan = run(exe, q)["request"]
        for width in [180, 200, 250]:
            plan["board"]["line"] = width
            plan["board"]["rules"]["priority"] = {}
            placed = run(exe, plan)
            src = dict(op="solve", solver="quality", board=placed["board"], detail=True, board_limit=350000)
            result = run(exe, src)
            save(dst / f"width-{row['index']}-{width}.json", dict(source=src, result=result))
            history.append(dict(index=row["index"], width_um=width, connected=result["connected"],
                                open=result["open"], expanded=result["expanded"]))
    return history


if __name__ == "__main__":
    main()
