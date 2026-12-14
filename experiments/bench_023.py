"""Pair case-by-case with a common CPU affinity and the old observed expansion cap."""

from stress_023 import ROOT, EXE, save, call, requests, read, sha
from common_017 import Probe
import psutil
import os
import platform
import statistics
from pathlib import Path


def matched():
    process = psutil.Process()
    mask = process.cpu_affinity()
    rows = []
    try:
        process.cpu_affinity(mask[-1:])
        for i, ((kind, n, budget), q, prior) in enumerate(requests()):
            if budget != 20000:
                continue
            row = dict(array=kind, layers=n, limit=prior["summary"]["expanded"])
            for key in ["old", "new"] if i % 2 else ["new", "old"]:
                exe = Path(os.environ["AIEDA_022"]) if key == "old" else Path(EXE)
                req = (
                    q
                    if key == "old"
                    else dict(q, board_limit=row["limit"], solver="matched")
                )
                a, t = call(req, exe)
                assert (
                    a["key"] == prior["summary"]["key"]
                    and a["expanded"] <= row["limit"]
                )
                if key == "old":
                    assert a["connected"] == prior["summary"]["connected"]
                row[key] = dict(perf=t, result=a)
            rows.append(row)
            print(
                kind,
                n,
                row["old"]["result"]["connected"],
                row["new"]["result"]["connected"],
                flush=True,
            )
    finally:
        process.cpu_affinity(mask)
    assert len(rows) == 35
    save(
        ROOT / "matched-cpu.json",
        dict(
            affinity=mask[-1:],
            processor=platform.processor(),
            logical=psutil.cpu_count(),
            memory=psutil.virtual_memory().total,
            old=sha(Path(os.environ["AIEDA_022"])),
            new=sha(Path(EXE)),
            rows=rows,
        ),
    )


def mcp():
    p = Probe(EXE)
    rows = {}
    try:
        for k in "BCDEF":
            q = read(Path("examples/route23") / (k + ".json"))
            initial, m = p.call("inspect", topic="hdi", query=dict(q, op="begin"))
            assert initial["committed"]
            pin = next(iter(q["board"]["parts"][0]["bind"].values()))
            lst = []
            for _ in range(17):
                v, t = p.call("inspect", topic="hdi", query=dict(op="peek", net=pin))
                assert v["revision"] == initial["revision"]
                lst.append(t)
            rows[k] = dict(begin=m, peek=lst, peak_sample=p.rss)
            print(
                k,
                m["out_bytes"],
                max(a["out_bytes"] for a in lst),
                statistics.median(a["ms"] for a in lst),
            )
    finally:
        p.close()
    save(ROOT / "mcp.json", rows)


if __name__ == "__main__":
    mcp()
    matched()
