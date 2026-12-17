"""Alternate two cold CPU executables on unchanged physical rail requests.

Inputs are public designs and optionally additional rail_audit requests, e.g.
those exported after the receiver modification. Never score a faster but
different response. Keep every timing, including the first cold processes.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import time


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def public(out):
    def rail(solution, conditions):
        return dict(op="rail_audit", board=solution["board"], routes=solution["routes"],
                    conditions=conditions, detail=True)
    sar = read(out / "v0.42.0/sar/selected.json")
    analog = sar["physical"]["cases"]
    multi = read(out / "v0.45.0/systems/all/result.json")
    system = {p["id"]: p["design"] for p in multi["materialized"]["boards"]}
    mcu = read(out / "v0.48.0/carrier48/carrier.json")
    p = read(out / "v0.47.0/field47/result.json")["recovery"]["candidate"]
    result = {
        "sar": rail(sar["solution"], analog[0]["conditions"]),
        "sensor": rail(system["sample"]["solution"], system["sample"]["recommended_conditions"]),
        "mcu": rail(mcu["review"]["candidate"], mcu["design"]["recommended_conditions"]),
        "field": rail(system["field"]["solution"], system["field"]["recommended_conditions"]),
        "buck": rail(p["access"], p["stress"][0]["conditions"]),
        "slices": rail(p["access"], p["stress"][1]["conditions"]),
        "fine": rail(p["access"], p["stress"][2]["conditions"]),
        "bga": rail(system["main"]["solution"], system["main"]["recommended_conditions"]),
    }
    for i, case in enumerate(analog[1:], 1):
        result["sar-alt" + str(i)] = rail(sar["solution"], case["conditions"])
    return result


def execute(exe, raw):
    start = time.perf_counter_ns()
    p = subprocess.run([str(exe), "hdi", "-"], input=raw, capture_output=True, timeout=600)
    ms = (time.perf_counter_ns() - start) / 1e6
    if p.returncode or not p.stdout:
        raise RuntimeError((p.returncode, p.stderr[:512], p.stdout[:512]))
    data = json.loads(p.stdout)
    if data.get("error") or data.get("converged") is not True:
        raise ValueError((exe.name, str(data)[:600]))
    return p.stdout, ms


def stats(times):
    return dict(samples_ms=times, p50_ms=statistics.median(times),
                p95_ms=sorted(times)[math.ceil(.95 * len(times))-1], worst_ms=max(times))


def run(args, test, q, archive=None):
    raw = json.dumps(q, sort_keys=True, allow_nan=False, ensure_ascii=False).encode()
    path = args.out / test
    path.mkdir()
    (path / "request.json").write_bytes(raw)
    executables = {"reference": args.reference, "candidate": args.candidate}
    elapsed = {k: [] for k in executables}
    reference = None
    for i in range(args.repeat):
        for key in list(executables)[::(-1 if i % 2 else 1)]:
            response, ms = execute(executables[key], raw)
            if i == 0:
                (path / (key + ".json")).write_bytes(response)
            if reference is None:
                reference = response
            if response != reference:
                (path / f"mismatch-{key}-{i}.json").write_bytes(response)
                raise ValueError(f"cold response changed {key} {test} {i}")
            elapsed[key].append(ms)
    data = json.loads(reference)
    stats_by_exec = {k: stats(v) for k, v in elapsed.items()}
    thermal = data["thermal"]
    electrical = [r["solver"] for r in data["conductors"]]
    item = {
        "request_sha256": digest(raw), "response_sha256": digest(reference),
        "responses_identical": True, "status": data["status"], "board": data["board"],
        "request_bytes": len(raw), "response_bytes": len(reference),
        "pitch_um": data["pitch_um"], "plane_refinement": data.get("plane_refinement", 1),
        "thermal_nodes": thermal["nodes"], "thermal_nz": thermal["nonzero"],
        "electrical_nodes": sum(i["nodes"] for i in electrical),
        "electrical_nz": sum(i["nonzero"] for i in electrical),
        "coupled_iterations": data["iterations"],
        "thermal_iterations": sum(x["iterations"] for x in data["iteration_log"]),
        "max_final_residual": max(a["residual_inf"] for a in [thermal, *electrical]),
        "max_rise_k": data["max_rise_k"], "balance_w": data["balance_w"],
        "timing": stats_by_exec,
        "speedup": stats_by_exec["reference"]["p50_ms"] / stats_by_exec["candidate"]["p50_ms"],
    }
    if archive is not None:
        import rail_archive
        item["replay"] = rail_archive.validate(q, rail_archive.parse(reference), *archive)
        if not item["replay"]["archive_equal"]:
            raise ValueError(f"archive response changed {test}")
    print(test, "p50", *(round(s["p50_ms"], 3) for s in stats_by_exec.values()),
          "ratio", round(item["speedup"], 3), "SHA", digest(reference)[:12], flush=True)
    return item


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--candidate", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--history", type=Path, default=Path("output"))
    p.add_argument("--repeat", type=int, default=5)
    p.add_argument("--only", nargs="+")
    p.add_argument("--extra", action="append", type=Path, default=[], help="Additional rail_audit request")
    p.add_argument("--extra-only", action="store_true")
    p.add_argument("--archive", type=Path, help="Archived MCU project with exposure and mesh records")
    args = p.parse_args()
    args.reference = args.reference.resolve(strict=True)
    args.candidate = args.candidate.resolve(strict=True)
    if args.reference == args.candidate or not 1 <= args.repeat <= 100:
        p.error("use distinct executables and 1..100 paired samples")
    evidence = {}
    source = None
    if args.archive:
        import rail_archive

        if args.extra or args.extra_only:
            p.error("archive cases cannot be mixed with external requests")
        source, rows = rail_archive.inputs(args.archive, ("slices-detail", "plane-detail", "fine"))
        cases = {k: q for k, (q, _) in rows.items()}
        evidence = {k: (answer, source["board"]) for k, (_, answer) in rows.items()}
    else:
        cases = {} if args.extra_only else public(args.history)
    if args.only:
        cases = {x: cases[x] for x in args.only}
    for source in args.extra:
        q = read(source)
        if q.get("op") != "rail_audit" or source.stem in cases:
            p.error("expected a rail_audit with unique filename")
        cases[source.stem] = dict(q, detail=True)
    if not cases:
        p.error("no cases")
    args.out.mkdir(parents=True, exist_ok=False)
    report = dict(cpu=platform.processor(), host=platform.system(), cores=os.cpu_count(),
                  repeat=args.repeat, serial=True,
                  methodology="Separate processes, alternating order, includes startup and JSON. P95 nearest rank.",
                  binaries={k: dict(bytes=e.stat().st_size, sha256=digest(e.read_bytes()))
                            for k, e in [("reference", args.reference), ("candidate", args.candidate)]},
                  cases={})
    if report["binaries"]["reference"]["sha256"] == report["binaries"]["candidate"]["sha256"]:
        p.error("same binary")
    if source:
        report["archive"] = source
    for key, q in cases.items():
        report["cases"][key] = run(args, key, q, evidence.get(key))
        for name, exe in (("reference", args.reference), ("candidate", args.candidate)):
            if digest(exe.read_bytes()) != report["binaries"][name]["sha256"]:
                raise ValueError(f"executable changed during replay: {name}")
        (args.out / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
