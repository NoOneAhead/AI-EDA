"""Cold and incremental trials share a source, net intent, DRC and bounds."""

import csv

from common_018 import ARCH, BOARDS, EXE, OUT, Probe, digest, run, write


def positions(k):
    with (ARCH / k / "cam/placement.csv").open(encoding="utf8") as f:
        return {
            v["ref"]: [int(v[x]) for x in ("x_um", "y_um", "rotation_deg")]
            for v in csv.DictReader(f)
        }


def pose(k, parts, dx, dy, rot=0):
    a = positions(k)
    return [
        dict(id=p, at_um=[a[p][0] + dx, a[p][1] + dy], rot=(a[p][2] + rot) % 360)
        for p in parts
    ]


def jobs():
    yield "resistor", "4ch", pose("4ch", ["R5"], 125, 0)
    yield "rotate_cap", "4ch", pose("4ch", ["C1"], 0, 0, 180)
    yield "rotate_aux", "4ch", pose("4ch", ["X0_CF"], 0, 0, 180)
    yield "opamp", "4ch", pose("4ch", ["X0_U"], -125, 0)
    yield "mcu", "4ch", pose("4ch", ["U1"], -125, 0)
    yield "connector", "4ch", [dict(id="J1", at_um=[75750, 13750], rot=90)]
    yield "channel", "8ch", pose("8ch", ["X0_RI", "X0_CM"], 125, 0)
    yield "cluster", "cluster", pose("cluster", ["N0_R5", "N1_R5"], 125, 0)
    s = BOARDS["tiny"].read_text(encoding="utf8")
    yield "pad", "tiny", s.replace("1.6mm, 0.6mm", "1.5mm, 0.6mm")
    yield (
        "net",
        "tiny",
        s.replace("net A = [R1.2, U1.1]", "net A = [R1.2, U1.1, U1.3]").replace(
            "U1.3, U1.6", "U1.6"
        ),
    )
    yield (
        "probe",
        "tiny",
        s.replace(
            "net INPUT = [J1.1, R1.1]",
            'T1 = part("TP") | at(5mm,17mm)\nnet INPUT = [J1.1, R1.1, T1.1]',
        ),
    )
    yield "keep", "tiny", s + "\nkeepout route 12mm,2mm,14mm,3mm\n"
    yield "outline", "tiny", s.replace("rect(30mm, 20mm)", "rect(31mm, 20mm)")
    yield (
        "module",
        "tiny",
        [
            dict(id="J1", at_um=[2200, 13000], rot=0),
            dict(id="J2", at_um=[28200, 13000], rot=0),
        ],
    )


def exercise():
    results = []
    probes = {}
    try:
        for name, k, change in jobs():
            s = BOARDS[k].read_text(encoding="utf8")
            if k not in probes:
                p = Probe(EXE)
                r, m = p.call("eval", code=s)
                assert m["ok"], str(m)[:128]
                probes[k] = (p, r)
            p, base = probes[k]
            source = change
            if isinstance(change, list):
                source = "\n".join(
                    line
                    for line in s.splitlines()
                    if not any(
                        line.startswith("pose " + op["id"] + " ") for op in change
                    )
                )
                for v in change:
                    x, y = v["at_um"]
                    source += f"\npose {v['id']} = {x / 1000:.3f}mm,{y / 1000:.3f}mm,{v['rot']}"
            r, m = p.call(
                "eval",
                base=base["rev"],
                preview=True,
                delta=True,
                **(
                    dict(edits=change)
                    if isinstance(change, list)
                    else dict(code=source)
                ),
            )
            cold, cost = run(EXE, ["eval", "-"], source)
            work = r.get("cost", {})
            local = bool(
                m["ok"]
                and work.get("mode") in ("local", "reparse")
                and work.get("reused", 0) > 0
            )
            assert r["rev"] == base["rev"]
            assert bool(m["ok"]) == bool(cold), (name, m, cost)
            if cold:
                assert work["total"] == cold["nets"]
                assert (
                    r["constraints"] == cold["constraints"]
                    and r["constraints"]["hard"] == "pass"
                )
                assert r["erc"] == cold.get("erc", "unmodeled")
            else:
                assert "E_AUTO" in m["error"] and "E_AUTO" in cost["error"]
            row = dict(
                id=name,
                board=k,
                change=change,
                local=local,
                warm=m,
                cold=cost,
                full=cold,
                peak_session_bytes=p.rss,
                global_cam=m["ok"],
                speed=cost["ms"] / m["ms"] if m["ok"] and cold else None,
            )
            print(
                name,
                local,
                work.get("mode"),
                work.get("reused"),
                str(m.get("error", ""))[:115],
                str(cost.get("error", ""))[:90],
                flush=True,
            )
            results.append(row)
        for k, (p, base) in probes.items():
            before, _ = p.call("inspect", topic="pcb", query=dict(op="summary"))
            fail, cost = p.call(
                "eval", base=base["rev"], edits=[dict(id="MISSING", rot=13)]
            )
            assert not cost["ok"] and fail["rev"] == base["rev"]
            after, _ = p.call("inspect", topic="pcb", query=dict(op="summary"))
            for key in ("us", "rev"):
                before.pop(key, None)
                after.pop(key, None)
            assert before == after
    finally:
        for p, r in probes.values():
            p.close()
    write(
        OUT / "edits.json",
        dict(engine=digest(EXE), trials=results, atomic=list(probes)),
    )


if __name__ == "__main__":
    exercise()
