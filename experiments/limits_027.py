"""Off-nominal checks. Keep the released design, gates, PCB, integrator and acceptance limits."""

from common_024 import Path, EXE, sha, run, read, save, ThreadPoolExecutor
from time import perf_counter
import numpy as np

O = Path("output/v0.27.0")


def one(job):
    src, tag, volts, factor, mode = job
    v = read(O / src / "result.json")["cycle"]
    q = read(O / src / "request.json")
    base = q["bus_v"]
    q.update(bus_v=volts or base, compact=mode or q["compact"])
    if "phases" in q:
        for item in q["phases"]:
            item["emf_v"] *= factor
    if tag == "natural":
        q["pss"].update(method="fixed", initial=dict(names=v["names"], x=v["end"]))
    if tag == "refine":
        q["rtol"] *= 0.5
        q["atol"] *= 0.5
        q["pss"].update(initial=dict(names=v["names"], x=v["end"]))
    z = O / src[0] / "limits" / tag
    save(z / "request.json", q)
    t = perf_counter()
    a = run(q, strict=False)
    elapsed = perf_counter() - t
    wave = a.pop("wave", [])
    a.get("sampling", {}).pop("traces", None)
    save(z / "result.json", a)
    row = dict(
        source=src,
        condition=tag,
        seconds=elapsed,
        input_v=q["bus_v"],
        emf_multiplier=factor,
        mode=q["compact"],
        ok=a.get("ok", False),
        error=a.get("error"),
        qualified=False,
    )
    if a.get("cycle"):
        c = a["cycle"]
        l = c["ledger"]
        b = l["branches"]
        row.update(
            input_w=l["input_w"],
            contraction=c["last_natural_ratio"],
            closed=c["converged"],
            balanced=l["balanced"],
            iterations=c["iterations"],
        )
        if "phases" in q:
            w = np.asarray(wave)
            row.update(
                peak_v=max(a["peaks_v"]),
                outside=a["outside_rating"],
                rms_a=[
                    np.sqrt(np.trapezoid(w[:, i] ** 2, w[:, 0]) / q["stop_s"])
                    for i in (6, 16, 26)
                ],
                peak_a=np.max(abs(w[:, [6, 16, 26]])),
                mos_w=sum(
                    r["w"] for k, r in b.items() if k.endswith(("_channel", "_body"))
                ),
            )
        else:
            row.update(
                sw_w=b["snub_r"]["w"],
                rms_a=b["snub_r"]["rms_a"],
                previous_w=v["ledger"]["branches"]["snub_r"]["w"],
            )
    print(tag, str(row)[-210:], flush=True)
    return row


def action():
    jobs = [
        ("B/7/7", "natural", None, 1, None),
        ("B/7/12", "refine", None, 1, None),
        ("B/7/12", "graph7", None, 1, "graph"),
        ("B/27/12", "graph27", None, 1, "graph"),
    ]
    for s, r, p in [("E/mid/56/2", 1.034, 1.47), ("F/feedback/2", 1.06, 1.5)]:
        jobs.extend(
            (s, label, b, f, m)
            for label, b, f, m in [
                ("sag", 22.8, r, None),
                ("high", 25.2, r, None),
                ("overload", 24, p, None),
                ("charge", 24, 1, "charge"),
                ("refine", 24, 1, None),
            ]
        )
    with ThreadPoolExecutor(6) as pool:
        rows = list(pool.map(one, jobs))
    save(
        O / "limits.json",
        dict(
            engine=sha(EXE),
            rows=rows,
            scope="One imposed 50 us cycle after shooting, no thermal re-fit or proof of peak duration.",
        ),
    )


if __name__ == "__main__":
    action()
