"""Dependency barriers for the integrated CPU-only release suite."""

from concurrent.futures import ThreadPoolExecutor
import os
import time
import verify_041 as phase
import verify_042 as alternatives
import verify_043 as controller
from common_024 import EXE, read, sha, save


def legacy():
    phase.previous()
    alternatives.review()


def adc():
    alternatives.parts()
    controller.dispatch()
    alternatives.choices()


def stored_bus(mode):
    # Each process checks its own negative inputs and starts from the
    # unmodified placement. The final independent comparison requires all
    # modes on every board, regardless of which job committed first.
    base = controller.DDR
    assert len(list((base / "layout").glob("*/request.json"))) == 73
    phase.python(
        "ddr_access_043",
        "--exe",
        EXE,
        "--placements",
        base / "layout",
        "--out",
        base / mode,
        "--policies",
        mode,
    )


def merge():
    rows = []
    for mode in ["reserve", "cluster", "cluster_match"]:
        r = read(controller.DDR / mode / "summary.json")
        assert r["binary_sha256"] == sha(EXE) and all(
            c["policy"] == mode for c in r["cases"]
        )
        assert len(r["cases"]) == 73
        rows.extend(r["cases"])
    save(
        controller.DDR / "routes/summary.json",
        dict(binary_sha256=sha(EXE), cases=rows, qualified=False, measured=False),
    )
    controller.compare()


def previous():
    # No heavy suites run in parallel with hidden inputs. Maximum worker
    # count includes the workers used inside the historical test runner.
    inner = int(os.environ.get("AIEDA_REPLAY_WORKERS", "3"))
    total = int(os.environ.get("AIEDA_TOTAL_WORKERS", "7"))
    if not 1 <= inner <= 4 or not inner <= total <= 8:
        raise ValueError(
            "1 <= AIEDA_REPLAY_WORKERS <= 4 and replay <= AIEDA_TOTAL_WORKERS <= 8"
        )
    start = time.perf_counter()

    def task(label, f, *args):
        t = time.perf_counter()
        print("begin", label, flush=True)
        f(*args)
        row = dict(name=label, begin=t - start, finish=time.perf_counter() - start)
        print("end", row, flush=True)
        return row

    # Generated layouts precede all route variants. Dispatch follows SAR.
    # Independent readback and ECO use the original historical designs.
    rows = [task("placements", controller.layout)]
    with ThreadPoolExecutor(max_workers=total - inner + 1) as pool:
        jobs = [
            pool.submit(task, "legacy", legacy),
            pool.submit(task, "selection", adc),
        ]
        for mode in ["reserve", "cluster", "cluster_match"]:
            jobs.append(pool.submit(task, mode, stored_bus, mode))
        for label, f in [
            ("recovery", controller.recover),
            ("phase", phase.suite),
            ("copper", alternatives.copper),
            ("links", alternatives.links),
            ("portfolio", controller.memory),
            ("logic", controller.logic),
        ]:
            jobs.append(pool.submit(task, label, f))
        rows.extend(j.result() for j in jobs)
    rows.append(task("standalone", alternatives.standalone))
    merge()
    save(
        controller.OUT / "integrated_schedule.json",
        dict(
            engine=sha(EXE),
            cap=total,
            inner=inner,
            rows=rows,
            seconds=time.perf_counter() - start,
        ),
    )
