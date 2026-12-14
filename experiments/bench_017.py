"""Separated benchmarks for real products, composite board and synthetic shapes."""

import os
import platform
from pathlib import Path

import common_016 as old
from bench_016 import stress
from bench_040 import percentile
from cases_017 import ladder
from common_017 import EXE, OUT, Probe, digest, example, family, frozen, read, write
from verify_011 import verify


def measure_board(code):
    data = code.encode()
    r, m = old.measured(["profile", "-"], data, timeout=150)
    if r:
        m.update(
            metrics=r["metrics"],
            resource=r.get("resource"),
            seeded=r.get("seeded_nets"),
            nets=r["result"]["nets"],
            parts=r["result"]["parts"],
            geometry=r["result"]["constraints"],
        )
    return m


def bench():
    cfg = frozen()
    prev = Path(os.getenv("AIEDA_BASE", "build/v017/old.exe"))
    assert digest(prev) == read("output/v0.16.0/performance.json")["sha256"]
    report = dict(
        exe=digest(EXE),
        exe_bytes=EXE.stat().st_size,
        previous_bytes=prev.stat().st_size,
        os=platform.platform(),
        machine=platform.machine(),
        synthetic={},
        products={},
        cluster={},
        comparison={},
    )
    for n in cfg["sizes"]:
        code = ladder(n).replace('part("R0805","1k")', 'device("CRCW08051K00FKEA")')
        report["synthetic"][n] = measure_board(code)
        print("chain", n, report["synthetic"][n]["ms"], flush=True)
        if n == 1000:
            dest = OUT / "chain"
            v, m = old.measured(
                [
                    "manufacture",
                    "-",
                    '{"op":"manufacturing_package","profile":"economy"}',
                    "--out",
                    str(dest),
                ],
                code.encode(),
            )
            assert v and v["status"] == "review_required", (v, m)
            report["manufacturing"] = m
            report["independent"] = verify(dest)
            assert report["independent"]["placements"] == 1000
    for k, v in read(OUT / "products.json")["runs"].items():
        if k.startswith("common-"):
            continue
        measure = measure_board((OUT / k / "system.board").read_text())
        measure.update(export_ms=v["cost"]["ms"], peak_export=v["cost"]["peak_bytes"])
        if k.endswith("ch"):
            r = read(OUT / k / "system.json")
            measure.update(
                system_us=r["time_us"], assembly_us=r["verification"]["assembly_us"]
            )
        if k == "cluster":
            report["cluster"] = measure
        else:
            report["products"][k] = measure

    for key, exe in [("old", prev), ("new", EXE)]:
        prior = old.EXE
        old.EXE = exe
        perf = dict(binary=digest(exe), pairs={}, budget={})
        try:
            for n in [50, 100, 250, 500, 1000]:
                _, v = old.measured(["eval", "-"], stress(n).encode())
                perf["pairs"][n] = v
            probe = Probe(exe)
            for name in "ABCE":
                rows = []
                for _ in range(11):
                    v, m = probe.call(
                        "inspect",
                        topic="system",
                        query=dict(op="budget", product=old.product(name)),
                    )
                    assert m["ok"] and v["status"] == "candidate"
                    rows.append(m)
                perf["budget"][name] = percentile(rows[1:], "ms")
            probe.close()
        finally:
            old.EXE = prior
        report["comparison"][key] = perf
        print(key, perf["budget"], flush=True)
    probe = Probe(EXE)
    try:
        q = example("gateway")
        v, cost = family(probe, **q)
        assert cost["ok"] and v["status"] == "review_required"
        outputs = {}
        for name, kwargs in [
            ("summary", q),
            ("full", dict(q, view="full")),
            ("part", dict(op="query", kind="part", id="U1")),
            ("stage", dict(op="query", kind="stage", id="drc")),
        ]:
            calls = []
            for _ in range(10):
                data, m = family(probe, **kwargs)
                assert m["ok"], data
                calls.append(m)
            outputs[name] = {
                k: percentile(calls, k) for k in ["ms", "in_bytes", "out_bytes"]
            }
        r, m = family(probe, op="build", edit={"/case_um": 12000})
        assert m["ok"]
        _, diff = family(probe, op="diff", base=v["rev"], other=r["rev"])
        assert diff["ok"] and v["rev"] != r["rev"]
        outputs.update(cold=cost, delta=diff, peak=probe.rss)
        timings = {}
        for name, query in [
            ("resolve", dict(op="catalog", module="scanner")),
            (
                "expand",
                dict(
                    op="compile",
                    module="scanner",
                    mux=read(OUT / "4ch/firmware.json")["pins"],
                ),
            ),
            (
                "eda_budget",
                dict(
                    op="build",
                    design={"product": old.product("A")},
                    view="full",
                    physical=True,
                ),
            ),
        ]:
            calls = []
            for _ in range(10):
                body, m = family(probe, **query)
                assert m["ok"], body
                calls.append(m)
            timings[name] = dict(first=calls[0], hot_ms=percentile(calls[1:], "ms"))
            if "timing" in body:
                timings[name]["last"] = body["timing"]
        report["timings"] = timings
        report["ai"] = outputs
    finally:
        probe.close()
    write(OUT / "performance.json", report)
    assert report["synthetic"][1000]["nets"] == 999


if __name__ == "__main__":
    bench()
