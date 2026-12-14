"""Generate a deterministic paired design of experiments. No probability model."""

from common_024 import *
import sys, time
from concurrent.futures import ThreadPoolExecutor

P = Path("examples/field26")
O = Path(os.getenv("POWER26_OUT", "output/v0.26.0"))
C = O / "C"
B = Path("output/v0.25.0")


def generate():
    from scipy.stats import qmc

    limits = dict(
        bus_v=[22.8, 25.2],
        gate_scale=[0.95, 1.05],
        r_scale=[0.9, 1.1],
        c_scale=[0.9, 1.1],
        snub_cap_scale=[0.8, 1.1],
        bulk_esr=[0.003, 0.009],
        snub_esl_h=[0.2e-9, 1.2e-9],
        snub_esr_ohm=[0.01, 0.08],
        up_ohm=[0.88, 1.32],
        down_ohm=[0.56, 0.84],
        temp_c=[25, 85],
        load_h=[7.5e-6, 8.5e-6],
    )
    q = read("examples/pulse25/optimization.json")
    q.update(
        op="robust",
        distributed=True,
        mesh_um=900,
        theta=0.42,
        compact="graph",
        package_corner=1,
        estimator="storage",
        rtol=0.001,
        atol=0.0001,
        max_steps=175000,
        workers=7,
    )
    n = dict(zip(limits, [24, 1, 1, 1, 1, 0.005, 0.6e-9, 0.03, 1.1, 0.7, 25, 8e-6]))
    sc = [dict(n, compact=name, package_corner=1) for name in ("graph", "charge")]
    for i, x in enumerate(
        [
            [1, 0, 0, 1, 0, 1, 1, 1, 0, 0, 1, 0],
            [0, 1, 1, 0, 1, 0, 0, 0, 1, 1, 0, 1],
            *qmc.LatinHypercube(len(limits), seed=260).random(12),
        ]
    ):
        row = {
            k: round(a + (b - a) * u, 16) for (k, (a, b)), u in zip(limits.items(), x)
        }
        sc.append(
            dict(
                row, compact=["charge", "graph"][i % 2], package_corner=[2, 0, 1][i % 3]
            )
        )
    q.update(
        scenarios=sc,
        interval_assumptions=limits,
        candidates=[{}, q["candidates"][11]]
        + [
            dict(rg_ohm=g, snubber=dict(r_ohm=r, c_f=c * 1e-9))
            for g, r, c in [
                (4.7, 2.2, 3.3),
                (12, 2.2, 3.3),
                (18, 2.2, 4.7),
                (22, 3.3, 3.9),
                (18, 3.3, 4.7),
                (22, 1.3, 6.2),
                (22, 1.3, 5.6),
                (18, 1.3, 5.6),
                (22, 1.8, 5.6),
                (22, 1.3, 5.1),
            ]
        ],
    )
    save(P / "C.json", q)


def screen():
    t = time.time()
    r = run(read(P / "C.json"), strict=False)
    save(C / "screen.json", r)
    print(
        "screen",
        time.time() - t,
        str({k: v for k, v in r.items() if k != "trials"})[:600],
        flush=True,
    )
    for i, a in enumerate(r.get("trials", [])):
        print(
            i,
            a.get("failed"),
            a.get("worst"),
            a.get("burden"),
            a.get("error"),
            [
                x.get("error", x["violations"] if "violations" in x else "?")
                for x in a.get("rows", [])
                if not x["ok"]
            ][:4],
        )


def setup(i, j, mesh=650):
    q = read(P / "C.json")
    a = q.pop("scenarios")[j]
    q["driver"].update({k: a.pop(k) for k in ["up_ohm", "down_ohm"]})
    q.update(a)
    q["conditions"]["ambient_c"] = max(q["conditions"]["ambient_c"], a["temp_c"])
    q.update(
        op="power_optimize",
        candidates=[q["candidates"][i]],
        rtol=0.0005,
        atol=0.00005,
        estimator="all",
        mesh_um=mesh,
        theta=0.32,
    )
    return q


def verify(ij):
    i, j = ij
    q = setup(i, j)
    t = time.time()
    r = run(q, strict=False)
    a = r.get("trials", [r])[0]
    save(C / f"check/{i}-{j}.json", dict(request=q, trial=a))
    print(
        i,
        j,
        round(time.time() - t, 2),
        a.get("violations", a.get("error")),
        a.get("metrics", {}).get("high_peak_v"),
        flush=True,
    )


def fine():
    s = read(C / "screen.json")
    indices = {
        0,
        1,
        s["least_burden"],
        s["nominal"],
        s["robust"],
        s["low_loss"],
        *s["pareto"],
    } - {None}
    with ThreadPoolExecutor(5) as t:
        list(
            t.map(
                verify,
                [
                    (i, j)
                    for i in sorted(indices)
                    for j in sorted({0, 1, s["trials"][i]["worst"]})
                ],
            )
        )


def engineering():
    from engineering_025 import board
    import numpy as np

    screen = read(C / "screen.json")
    winner = screen["robust"]
    s = screen["trials"][winner]
    # Check independent maxima of each requirement, including the full-record energy.
    ids = {
        max(range(len(s["rows"])), key=lambda j: s["rows"][j]["metrics"][metric])
        for metric in (
            "high_peak_v",
            "peak_v",
            "id_a",
            "loss_j",
            "gate_pp_v",
            "snubber_j",
            "record_snubber_j",
        )
    }
    with ThreadPoolExecutor(3) as t:
        list(
            t.map(
                verify,
                [
                    (winner, j)
                    for j in sorted(ids)
                    if not (C / f"check/{winner}-{j}.json").exists()
                ],
            )
        )
    for i in (0, 1, winner):
        a = read(C / f"check/{i}-0.json")["trial"]
        board(a["thermal_query"], C / f"hardware/{i}")
        v = run(a["query"], strict=False)
        np.savez_compressed(
            C / f"hardware/{i}/wave.npz", wave=np.asarray(v.pop("wave"))
        )
        save(C / f"hardware/{i}/pulse.json", v)
    refs = []
    for p in sorted((C / "check").glob("*.json")):
        a = read(p)["trial"]
        if "metrics" not in a:
            refs.append(dict(id=p.stem, error=a.get("error")))
            continue
        m = a["metrics"]
        refs.append(
            dict(
                id=p.stem,
                violations=a["violations"],
                metrics=m,
                whole_record_w=m["record_snubber_j"] * a["query"]["hz"],
                thermal=a["history"],
            )
        )
    record = read(C / f"check/{winner}-{s['worst']}.json")["trial"]
    rerun = run(record["query"], strict=False)
    error = {
        k: abs(v - record["metrics"][k])
        for k, v in rerun["metrics"].items()
        if isinstance(v, (float, int))
    }
    save(
        C / "verified.json",
        dict(
            engine=sha(EXE),
            screened=sum(len(a["rows"]) for a in screen["trials"]),
            rows=refs,
            thermal_maxima=sorted(ids),
            worst_reextract_abs=error,
            unanswered=[
                "SOA and avalanche",
                "snubber pulse energy, dielectric rating, DC bias and HF qualification",
                "full repetition rate, steady initial state",
                "package and junction boundaries",
            ],
        ),
    )

    def build(case):
        q = setup(winner, s["worst"])
        # Changing geometry causes a new solve and does not use the screen basis.
        q["plating_um"] = case["plating_um"]
        q["conditions"]["plating_um"] = case["plating_um"]
        q["text"] = (
            q["text"]
            .replace("copper=0.07mm", "copper=" + str(case["copper_mm"]) + "mm")
            .replace("drill=0.3mm", f"drill={case['drill_mm']}mm")
        )
        return dict(change=case, request=q, trial=run(q, strict=False))

    with ThreadPoolExecutor(2) as t:
        geom = list(
            t.map(
                build,
                [
                    dict(plating_um=p, copper_mm=c, drill_mm=d)
                    for p, c, d in [
                        (18, 0.063, 0.28),
                        (22, 0.077, 0.32),
                        (20, 0.07, 0.30),
                    ]
                ],
            )
        )
    save(C / "process.json", geom)


if __name__ == "__main__":
    for task in sys.argv[1:]:
        globals()[task]()
