"""End-to-end MCP measurements, all trials, no excluded warmups."""

from pathlib import Path
import os, sys, time, tempfile, platform, json, statistics, math, subprocess
from bench_040 import Probe
from boards_012 import ROOT, OUT, b, save, load, sealed, analog, task, DESIGNS
from faults_012 import SOURCE, DC


def stats(rows):
    keys = ["ms", "server_us", "in_bytes", "out_bytes"]

    def dist(k):
        x = sorted(r[k] for r in rows)
        return dict(
            p50=statistics.median(x), p95=x[math.ceil(0.95 * len(x)) - 1], worst=x[-1]
        )

    return dict(n=len(rows), **{k: dist(k) for k in keys}, raw=rows)


def size(exe):
    return dict(
        version=subprocess.check_output([exe, "-V"]).decode().strip(),
        bytes=exe.stat().st_size,
    )


def call(p, **q):
    d, row = p.call("inspect", topic="design_job", query=q)
    assert row["ok"], d
    return d, row


def historical(exe):
    p = Probe(exe)
    try:
        fixed = []
        independent = []
        base = {}
        for _ in range(7):
            data, ev = p.call("eval", code=task("mcu")["source"], **base)
            base = dict(base=data["rev"])
            check, c = p.call(
                "inspect", topic="manufacturing", query=dict(profile="economy")
            )
            answer, m = p.call(
                "inspect",
                topic="manufacturing",
                query=dict(profile="economy", op="manufacturing_repair"),
            )
            assert ev["ok"] and c["ok"] and m["ok"]
            for dest, items, value in [
                (independent, [ev, c], check),
                (fixed, [ev, c, m], answer),
            ]:
                row = {
                    k: sum(z[k] for z in items)
                    for k in ["ms", "server_us", "in_bytes", "out_bytes"]
                }
                row.update(steps=len(items), dfa=value["dfa"]["counts"].get("error", 0))
                dest.append(row)
        return dict(
            **size(exe),
            inspect=stats(independent),
            fixed=stats(fixed),
            peak_bytes=p.rss,
        )
    finally:
        p.close()


def interaction(path):
    p = Probe(b.EXE)
    result = {}
    try:
        for op, q in [
            ("inspect", {}),
            ("diagnose", {}),
            ("preflight", dict(query=dict(DC, set={"R3": "47.1kOhm"}))),
        ]:
            rows = []
            for j in range(31):
                data, r = call(p, dir=str(path), op=op, **q)
                if op == "preflight":
                    assert data["status"] == "pass" and "v:OUT" in data["metrics"]
                rows.append(r)
            result[op] = stats(rows)
        result["peak_bytes"] = p.rss
        return result
    finally:
        p.close()


def workflow(scenario, mode, i):
    with tempfile.TemporaryDirectory() as folder:
        d = Path(folder) / "task"
        p = Probe(b.EXE)
        try:
            inputs = dict(
                scenario,
                strategy="fifo" if mode == "fifo" else "best_first",
                experience=mode != "disabled",
            )

            def issue(**request):
                return call(p, dir=str(d), run=True, first=True, **request)

            if mode in ("learned", "disabled"):
                prior, history = issue(op="create", input=inputs)
                assert prior.get("candidate")
                h, _, _ = sealed(d)
                q = dict(op="branch", state=h["states"][0]["id"])
                start = len(h["states"])
            else:
                q = dict(op="create", input=inputs)
                start = 0
                history = None
            cpu = lambda: sum(p.monitor.cpu_times()[:2])
            before = cpu()
            reply, row = issue(**q)
            end = cpu()
            h, _, e = sealed(d)
            new = h["states"][start:]
            row.update(
                index=i,
                trial_cpu_s=end - before,
                peak_bytes=p.rss,
                first_action_ms=h["first_ms"],
                status=reply["status"],
                eligible=bool(reply.get("candidate")),
                steps=len(new),
                hard=e["quality"],
                setup_ms=history and history["ms"],
                baseline_issues=len(
                    load(d / "objects" / new[0]["evidence"])["diagnostics"]
                ),
                invalid=sum(x["quality"]["eligible"] is False for x in new),
                cheap_rejected=sum(
                    not x["cost"].get("pcb") and bool(x["error"]) for x in new
                ),
                reused=sum(
                    bool(
                        x["reuse"]
                        and (x["reuse"]["snapshot"] or x["reuse"]["analysis"])
                    )
                    for x in new
                ),
                usage={
                    k: sum(x["cost"].get(k, 0) for x in new)
                    for k in ("work", "physics", "simulations", "pcb")
                },
                job_totals=h["used"],
                external_followup=0,
            )
            assert row["eligible"], reply
            verified, extra = call(p, dir=str(d), op="verify")
            assert verified["match"]
            row["cold_verify_ms"] = extra["ms"]
            row["through_verify_ms"] = row["ms"] + extra["ms"]
            return row
        finally:
            p.close()


def benchmark(dest, older):
    report = dict(
        machine=platform.processor(),
        platform=platform.platform(),
        logical_threads=os.cpu_count(),
        current=historical(b.EXE),
        interaction=interaction(dest / "jobs/adc-1"),
    )
    if older:
        report["previous"] = historical(older)
        assert report["previous"]["version"] == "aieda 0.11.0"
    for key, r in report["interaction"].items():
        if isinstance(r, dict):
            print(key, r["ms"], r["out_bytes"], flush=True)
    save(dest / "performance.json", report)
    task_a = dict(
        task("mcu"),
        manufacturing=dict(profile="economy"),
        freeze=dict(parts=["J1", "J2", "J3"]),
    )
    jobs = dict(
        fifo=task_a,
        best_first=task_a,
        learned=task_a,
        disabled=task_a,
        adc=analog(),
        process=dict(source=SOURCE, manufacturing=dict(mask_um=450)),
    )
    rows = {k: [] for k in jobs}
    for i in range(5):
        for k, s in jobs.items():
            item = workflow(s, k, i)
            rows[k].append(item)
            print(i, k, item["steps"], round(item["ms"], 2), flush=True)
    report["jobs"] = {k: stats(v) for k, v in rows.items()}
    save(dest / "performance.json", report)


if __name__ == "__main__":
    benchmark(
        Path(sys.argv[1]) if len(sys.argv) > 1 else OUT,
        Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None,
    )
