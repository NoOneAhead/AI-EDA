"""Calibration-free cross sections, fixed design comparisons and profile logs."""

import tempfile
from pathlib import Path
from stress_023 import call, read, save, ROOT
from run_023 import check_cam, conditions, copy_cam, drill
from boards_023 import interface, dual, ROOT as EX


def placement():
    floor = read(EX / "E.json")
    q = dict(
        floor,
        op="optimize",
        detail=True,
        movable=["R2", "U2", "C3", "C4", "C7", "C5", "R3"],
        rounds=2,
        beam=6,
        step_um=500,
    )
    samples = []
    r = None
    for serial in [True, False, False, True, False, True]:
        v, t = call(dict(q, serial=serial))
        assert v.get("ok"), str(v)[:390]
        if samples:
            assert v["routes"] == r["routes"] and v["board"] == r["board"]
        r = v
        samples.append(dict(serial=serial, perf=t))

    def locked(b):
        return {
            a["id"]: (a["at"], a["rot"])
            for a in b["parts"]
            if a["id"] in b["rules"]["fixed"]
        }

    assert locked(r["board"]) == locked(floor["board"])
    save(
        ROOT / "E/search.json", dict(request=q, logs=r["optimization"], samples=samples)
    )
    with tempfile.TemporaryDirectory() as td:
        dest = Path(td) / "cam"
        v, t = call(dict(q, conditions=None), path=dest)
        assert v["routes"] == r["routes"]
        a = check_cam(dest, v)
        copy_cam(dest, ROOT / "E/optimized")
        save(ROOT / "E/optimized.json", dict(verification=a, solution=v))
        assert all(not drill(f)["warnings"] for f in dest.glob("*.drl"))
    # Cold solve independently. A different copper result is only a comparison.
    cold, t = call(dict(board=r["board"], detail=True))
    save(ROOT / "E/cold.json", cold)
    print(
        "place",
        r["optimization"]["baseline"],
        r["optimization"]["selected"],
        [(s["serial"], s["perf"]["ms"]) for s in samples],
        cold.get("connected"),
        flush=True,
    )
    report, t = call(dict(q, conditions=conditions("E")))
    save(ROOT / "E/field-selection.json", report)
    print(
        "field-selection",
        report.get("ok"),
        report.get("key") == r["key"],
        str(report.get("error", ""))[:100],
        flush=True,
    )


def compare_c():
    initial = dual(initial=True)
    final = dual()
    assert {p["id"]: p["bind"] for p in initial["parts"]} == {
        p["id"]: p["bind"] for p in final["parts"]
    }
    for i, d in enumerate(
        [
            initial,
            dict(initial, budget=final["budget"]),
            dict(initial, budget=final["budget"], strategy=final["strategy"]),
            dict(final, copper=initial["copper"], dielectric=initial["dielectric"]),
            final,
        ]
    ):
        r, t = call(dict(board=d, detail=True))
        save(ROOT / f"C/trial-{i}.json", dict(result=r, perf=t))
        print("C", i, r.get("connected"), r.get("open"), flush=True)


def sections():
    ref = interface()
    trial = []
    for layer in (1, 4):
        for name, target in [
            ("USB", 90),
            ("Ethernet", 100),
            ("CAN", 120),
            ("RS485", 120),
        ]:
            net = "CANH" if name == "CAN" else "A"
            section = dict(level=3, er=4.1)
            q = dict(
                op="section",
                net=net,
                basis="Homogeneous Er=4.1 screen, bare copper, not supplier data. Same 4-layer D cross-section only.",
                board=ref,
                layer=layer,
            )
            baseline, _ = call(dict(q, section=section))
            spec = dict(
                section,
                target_ohm=target,
                widths_um=[120, 150, 200, 250, 300, 400, 600, 800, 1000],
                gaps_um=[90, 120, 180, 240, 350, 500, 680],
                tolerance_ohm=target * 0.1,
            )
            v, t = call(dict(q, section=spec))
            print(
                "cross-section",
                layer,
                name,
                v.get("status"),
                v.get("metrics", {}).get("diff_ohm"),
                flush=True,
            )
            assert v.get("selection", {}).get("forward_verified")
            trial.append(
                dict(
                    layer=layer,
                    label=name,
                    as_routed=baseline,
                    inputs=spec,
                    solution=v,
                    perf=t,
                )
            )
    save(ROOT / "D/sections.json", trial)


if __name__ == "__main__":
    import sys

    for k in sys.argv[1:]:
        dict(placement=placement, c=compare_c, sections=sections)[k]()
