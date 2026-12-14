"""Repeated calls, including startup when marked CLI. No outlier deletion."""

import math
import statistics

from boards_019 import path
from cluster_019 import emquery
from common_018 import Probe, cli, hardware
from common_019 import BASE, BOARDS, CFG, COND, DC, EXE, OUT, A, F, digest, save


def stats(samples):
    v = sorted(x["ms"] for x in samples)
    return dict(
        n=len(v),
        ms_p50=statistics.median(v),
        ms_p95=v[math.ceil(0.95 * len(v)) - 1],
        worst=v[-1],
        max_bytes=max(x.get("out_bytes", x.get("output_bytes", 0)) for x in samples),
        samples=samples,
    )


def main():
    record = dict(
        machine=hardware(),
        previous=digest(BASE),
        engine=digest(EXE),
        size=EXE.stat().st_size,
        old_size=BASE.stat().st_size,
        bench={},
    )

    def add(k, items):
        a = stats(items)
        record["bench"][k] = a
        print(k, a["ms_p50"], a["max_bytes"], flush=True)
        save(OUT / "bench.json", record)

    p = Probe(EXE)
    try:
        init, _ = p.call("eval", code=F.read_text())
        sections = dict(op="impedance", layer=1, width_um=200)
        line = dict(
            op="sparam",
            hz=[i * 1e8 for i in range(129)],
            chain=[dict(kind="line", z_ohm=60, delay_s=1e-10)],
            z0=50,
        )
        mat = dict(
            op="section_matrix",
            width_um=1800,
            height_um=600,
            er=4.2,
            traces=[
                dict(x_um=x, width_um=200, y_um=200, copper_um=35, etch_um=10)
                for x in [400, 800, 1200]
            ],
            pitch_um=20,
            layers=[
                dict(to_um=200, er=4.2),
                dict(to_um=250, er=3.4),
                dict(to_um=600, er=1),
            ],
        )
        v = path(
            "U1.PA11", "J1.3", pair={"from": "U1.PA12", "to": "J1.4"}, detail=False
        )
        pdn = dict(
            op="multiport",
            hz=[1e3 * 10 ** (i / 20) for i in range(101)],
            refine=3,
            r_ohm=[[0.02, 0], [0, 0.03]],
            l_h=[[1e-9, 0], [0, 2e-9]],
            source_r_ohm=0.01,
            source_l_h=1e-9,
        )
        for name, q in [
            ("section", sections),
            (
                "inverse",
                dict(sections, widths_um=[200, 225, 250, 275, 300, 325], target_ohm=50),
            ),
            ("three", mat),
            ("path", v),
            ("scattering", line),
            ("si", dict(line, time=True, rise_s=3e-10)),
            ("pdn", pdn),
            ("emc", dict(emquery(), detail=False)),
            ("board_ir", dict(op="ir", detail=True)),
        ]:
            items = []
            for _ in range(7):
                a, w = p.call("inspect", topic="physics", query=q)
                assert w["ok"], str(a)[:450]
                items.append(
                    dict(
                        w, hits=a.get("hits", a.get("hit")), sections=a.get("sections")
                    )
                )
            add(name, items)
        record["mcp_peak_bytes"] = p.rss
    finally:
        p.close()
    record["cli"] = {}
    for name, e, q, reps in [
        (
            "previous_grid",
            BASE,
            dict(COND, adaptive=True, pitch_um=200, detail=True),
            2,
        ),
        ("current_grid", EXE, dict(COND, adaptive=True, pitch_um=200, detail=True), 2),
        ("fem", EXE, dict(DC, op="fem", h_um=1000), 3),
        ("converge", EXE, dict(DC, op="converge", pitches_um=CFG["fem_um"]), 2),
    ]:
        items = []
        for _ in range(reps):
            v = cli(e, "physics", A, q)
            assert v["result"], v["cost"]
            r = v["result"]
            record["cli"][name] = dict(
                query=q,
                numeric=r["numeric"],
                metrics=r["metrics"],
                worst=r["worst_pin"],
                steps=r.get("stable_steps"),
            )
            items.append(v["cost"])
        add(name, items)
    file = BOARDS["4ch"]
    p = Probe(EXE)
    try:
        _, w = p.call("eval", code=file.read_text())
        assert w["ok"]
        q = dict(
            op="compare",
            candidates=[dict(reroute=["ADC0"]), dict(reroute=["SWCLK"])],
            objectives=["0.all_interruptions", "length_um"],
            physics=[dict(emquery(), detail=False)],
        )
        items = []
        for _ in range(3):
            r, w = p.call("inspect", topic="pcb", query=q)
            assert w["ok"], r
            items.append(dict(w, valid=r["valid"], failed=r["failed"]))
        record["optimization_peak_bytes"] = p.rss
        add("incremental_search", items)
    finally:
        p.close()


if __name__ == "__main__":
    main()
