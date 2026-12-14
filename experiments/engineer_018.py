"""Hardware evidence. All stimulus values are offline scenarios."""

from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from common_018 import (
    ARCH,
    BASE,
    BOARDS,
    DATA,
    EXE,
    OUT,
    TMP,
    Probe,
    cli,
    digest,
    hardware,
    read,
    write,
)
from edits_018 import pose

SI = dict(
    op="signal",
    net="SWCLK",
    driver_ohm=30,
    load_ohm=1e5,
    load_f=5e-12,
    swing_v=3.3,
    rise_s=1e-9,
    plating_um=20,
    terms_ohm=[22],
    ui_s=2e-9,
)
THERMAL = dict(
    op="thermal",
    ambient_c=30,
    h_w_m2k=10,
    thermal_um=3000,
    raster_um=200,
    plating_um=20,
    watts={"U1": 0.08, "U2": 0.15},
)


def good(t):
    assert t["result"] is not None, t["cost"]
    return t["result"]


def physical(k, q, exe=EXE):
    return good(cli(exe, "physics", BOARDS[k], q))


def compact(r):
    return {
        k: v
        for k, v in r.items()
        if k not in ("nets", "segments", "elements", "matrix", "field", "map")
    }


def baseline():
    a, b = read(TMP / "previous.json"), read(TMP / "current.json")
    assert a["machine"] == b["machine"] == hardware()
    assert a["engine"] == digest(BASE) and b["engine"] == digest(EXE)
    assert all(
        t["result"] and t["result"]["status"] == "pass"
        for trial in (a, b)
        for group in trial["profiles"].values()
        for t in group
    )
    assert b["engine"] == digest(EXE)
    gates = read(DATA / "gates.json")
    limits = gates["limits"]
    for sample in (a, b):
        assert [[v["part"], v["pose"]] for v in sample["local"]] == gates["moves"]
    assert len(b["local"]) >= limits["local_min"]
    for y in (a, b):
        for p in y["power"]:
            if p["result"]:
                p["result"] = compact(p["result"])
    rows = [good(v) for v in b["power"]]
    ref = rows[-1]["metrics"]["max_drop_v"]
    for p in rows:
        m = p["numeric"]
        assert (
            m["residual_a"] < limits["kcl_a"]
            and m["reference_kcl_a"] < limits["kcl_a"]
            and m["balance_w"] < limits["balance_w"]
        )
        assert all(
            abs(port["plus_v"] + port["lift_v"] - port["drop_v"]) < 1e-9
            for port in p["ports"]
        )
        assert (
            abs(max(port["drop_v"] for port in p["ports"]) - p["metrics"]["max_drop_v"])
            < 1e-10
        )
        p["vs_finest_fraction"] = p["metrics"]["max_drop_v"] / ref - 1
    for v in b["local"]:
        local = v["fast"]["local"]
        assert (
            v["warm"]["ok"]
            and v["warm"]["out_bytes"] <= limits["summary_bytes"]
            and v["full"]["exit"] == 0
            and local["audit"]
            and local["cost"]["reused"] > 0
        )
        assert "canonical_verification" not in v["fast"]["executed"]
        v["cold_over_warm"] = v["full"]["ms"] / v["warm"]["ms"]
    write(OUT / "bench.json", dict(previous=a, current=b))


def returns():
    q = dict(op="return_path", detail=True)
    old = physical("cluster", q, BASE)
    new = physical("cluster", q)

    def key(x):
        return (x["net"], x["layer"], x["ref"], tuple(x["a"]), tuple(x["b"]))

    previous = {key(x): x for x in old["cuts"]}
    assert Counter(map(key, old["cuts"])) == Counter(map(key, new["cuts"]))
    assert old["classification"]["unresolved"] == 192
    for v in new["cuts"]:
        v["was"] = previous[key(v)]["action"]
    assert sum(v["was"] == "unresolved" for v in new["cuts"]) == 192
    # Independent edge-distance and projection check against the shipped copper.
    # This does not establish electrical closure across different supplies.
    from shapely.geometry import Point, box
    from shapely.ops import unary_union

    art = read(ARCH / "cluster/cam/routes.json")
    regions = {
        (z["layer"], z["net"]): unary_union([box(*r) for r in z["rects"]])
        for z in art["zones"]
    }
    for x in new["cuts"]:
        a, b = x["a"], x["b"]
        assert [*a, *b, x["layer"]] in art["routes"][x["net"]]["segments"]
        film = regions[x["ref"], x["reference_net"]]
        x["rect_edge_distance_um"] = [round(film.distance(Point(p)), 3) for p in (a, b)]
    write(
        OUT / "returns.json",
        dict(previous={k: v for k, v in old.items() if k != "cuts"}, current=new),
    )


def compare(k):
    power = read(ARCH / k / "system.json")["verification"]["power"]["request"]
    plan = dict(
        op="optimize",
        seed="X0_U",
        steps=4,
        objectives=["vias", "interruptions", "length_um"],
        detail=True,
        lock=["U1"],
        physics=[power, SI, THERMAL, dict(op="return_path")],
    )
    alternatives = dict(
        op="compare",
        detail=True,
        physics=plan["physics"],
        objectives=["interruptions", "length_um", "vias"],
        candidates=[
            dict(reroute=[n])
            for n in ("ADC0", "ADC2", "LED1", "SWCLK", "TX", "DIR", "SWDIO")
        ]
        + [dict(edits=pose(k, ["X0_RI", "X0_CM"], 125, 0))],
    )
    p = Probe(EXE)
    try:

        def pcb(**query):
            return p.call("inspect", topic="pcb", query=query)

        base, _ = p.call("eval", code=BOARDS[k].read_text(encoding="utf8"))
        current, size = pcb(op="summary")
        res, cost = pcb(**plan)
        assert cost["ok"], cost
        other, m = pcb(**alternatives)
        assert m["ok"], m
        stale, reject = pcb(**dict(alternatives, base=0, commit=True))
        assert not reject["ok"] and stale["code"] == "E_STALE"
        chosen = plan if res["selected"] else alternatives
        outcome, mt = pcb(**dict(chosen, base=base["rev"], commit=True))
        assert (
            mt["ok"]
            and outcome["selected"] == (res if chosen is plan else other)["selected"]
        )
        if outcome["selected"]:
            assert outcome["rev"] == base["rev"] + 1
            _, status = p.call("tx", action="undo", base=outcome["rev"])
            assert status["ok"]
        rolled, _ = pcb(op="summary")
        assert all(current[t] == rolled[t] for t in current if t not in ("rev", "us"))
        print(k, res["selected"], other["selected"], size["out_bytes"], flush=True)
        return dict(
            engine=digest(EXE),
            source=digest(BOARDS[k]),
            summary=current,
            query=size,
            plan=plan,
            optimization=res,
            wall=cost,
            reroute=other,
            alternative_inputs=alternatives,
            alternative_wall=m,
            commit=outcome["selected"],
            rollback=bool(outcome["selected"]),
            peak=p.rss,
            stale_rejected=True,
        )
    finally:
        p.close()


def regional_trials(n):
    """Same copper rules, region per module. Sweep independent placement freedom."""
    import json
    from structures_018 import regional

    trials = []
    for kinds in ("U", "ABCDEF", "UABCDEF"):
        raw = regional(n, kinds)
        count = raw.count("| auto(")
        assert count == n // 10 * len(kinds)
        for policy in ("default", "escape"):
            source = (
                raw
                if policy == "default"
                else raw.replace("rules ", "rules placement=escape ")
            )
            assert source.replace("placement=escape ", "") == raw
            with TemporaryDirectory() as d:
                board = Path(d) / "regional.board"
                board.write_text(source, encoding="utf8", newline="\n")
                if n == 1000 and kinds == "UABCDEF" and policy == "escape":
                    assert digest(board) == digest(DATA / "auto1000.board")
                trial = cli(EXE, "profile", board)
                record = dict(
                    auto=count,
                    kinds=kinds,
                    policy=policy,
                    source=digest(board),
                    **trial,
                )
                if trial["result"] is None:
                    reason = json.loads(trial["cost"]["error"])
                    assert reason["code"] in (
                        "E_BUDGET",
                        "E_CONGESTION",
                        "E_ROUTE",
                        "E_CONSTRAINT",
                        "E_AUTO",
                        "E_PAIR",
                    )
                    print(n, kinds, policy, reason["code"], flush=True)
                else:
                    cam = Path(d) / "cam"
                    summary = trial["result"]["result"]
                    assert (
                        summary["constraints"]["hard"] == "pass"
                        and summary["parts"] == n
                    )
                    good(cli(EXE, "export", board, "--out", cam))
                    record["verify"] = good(cli(EXE, "verify", cam))
                    from gerbonara import ExcellonFile, GerberFile

                    holes = ExcellonFile.open(cam / "PTH.drl").objects
                    assert len(holes) == summary["vias"] + n // 5
                    for layer in ("F_Cu.gbr", "B_Cu.gbr"):
                        flashes = {
                            (round(o.x, 6), round(o.y, 6))
                            for o in GerberFile.open(cam / layer).objects
                            if hasattr(o, "x")
                        }
                        assert all(
                            (round(o.x, 6), round(o.y, 6)) in flashes for o in holes
                        )
                    record["independent_holes"] = len(holes)
                    print(
                        n,
                        kinds,
                        policy,
                        summary["length_um"],
                        summary["vias"],
                        flush=True,
                    )
                trials.append(record)
    assert all(
        t["result"]
        for t in trials
        if t["policy"] == "escape" and t["kinds"] == "UABCDEF"
    )
    return trials


def stress():
    results = {}
    for k in ("pair", "cross", "250", "500", "1000"):
        file = DATA / (k + ".board")
        r = results[k] = dict(
            source=digest(file),
            previous=cli(BASE, "profile", file),
            current=cli(EXE, "profile", file),
        )
        a = good(r["current"])["result"]
        assert a["constraints"]["hard"] == "pass"
        print(
            k,
            a["parts"],
            a["nets"],
            a["cost"]["nodes"],
            round(r["current"]["cost"]["ms"]),
            flush=True,
        )
        if k == "cross":
            assert a["nets"] == 287
            x = good(cli(EXE, "inspect", file, "LINK01"))
            r["link"] = x
            with TemporaryDirectory() as tmp:
                from verify_011 import verify

                path = Path(tmp) / "cam"
                r["mfg"] = good(
                    cli(
                        EXE,
                        "manufacture",
                        file,
                        dict(op="manufacturing_package", profile="economy"),
                        "--out",
                        path,
                    )
                )
                r["verify"] = good(cli(EXE, "manufacturing_verify", path))
                r["independent"] = verify(path)
                pins = [p for p in read(path / "pins.json") if p["net"] == "LINK01"]
                assert len(pins) == 2 and {p["id"][:3] for p in pins} == {"N0_", "N1_"}
                r["pins"] = pins
        else:
            from gerbonara import ExcellonFile, GerberFile

            with TemporaryDirectory() as tmp:
                path = Path(tmp) / "cam"
                good(cli(EXE, "export", file, "--out", path))
                r["verify"] = good(cli(EXE, "verify", path))
                drill = ExcellonFile.open(path / "PTH.drl")
                holes = len(drill.objects)
                assert holes == a["vias"] + (int(k) // 5 if k.isdigit() else 0)
                films = [GerberFile.open(path / n) for n in ("F_Cu.gbr", "B_Cu.gbr")]
                for film in films:
                    flashes = {
                        (round(o.x, 6), round(o.y, 6))
                        for o in film.objects
                        if hasattr(o, "x")
                    }
                    assert all(
                        (round(o.x, 6), round(o.y, 6)) in flashes for o in drill.objects
                    )
                r["independent"] = dict(
                    copper=[len(x.objects) for x in films], holes=holes
                )
        if k.isdigit():
            r["regional"] = regional_trials(int(k))
        write(OUT / "stress.json", results)


def f405_suite():
    loads = [
        {"pin": "U1." + pin, "return": "U1." + ground, "amps": 0.08 / 7}
        for pin, ground in [(f"VDD_{i}", f"VSS_{1 + (i - 1) % 4}") for i in range(1, 7)]
        + [("VDDA", "VSSA")]
    ]
    supply = {"source": "U2.OUT", "return": "U2.GND", "volts": 3.3, "loads": loads}
    ext = {
        "source": "U3.OUT",
        "return": "U3.GND",
        "volts": 3.3,
        "loads": [{"pin": "J8.1", "return": "J8.2", "amps": 0.02}],
    }
    dc = dict(op="power", plating_um=20, temp_c=25, rails=[supply, ext])
    pdn = dict(
        op="pdn",
        plating_um=20,
        temp_c=25,
        rails=[dict(supply, loads=loads[:1])],
        source_model=dict(r_ohm=0.02, l_h=1e-9),
        loop_h=2e-9,
        mount_h_m=5e-7,
        start_hz=1000,
        stop_hz=100000000,
        points=241,
        port="load",
        limits={"peak_ohm": dict(max=1.0)},
    )
    cases = [dc]
    for count in (0, 1, 2):
        caps = [dict(id=cap, esr_ohm=0.03, esl_h=7e-10) for cap in ["C5", "C6"][:count]]
        cases.append(dict(pdn, caps=caps))
    step = dict(
        low_a=0.01,
        high_a=0.05,
        delay_s=1e-7,
        step_s=5e-10,
        stop_s=2e-6,
        probe="C5",
        method="be",
        final_a=0.01,
        wave={
            "type": "pwl",
            "points": [
                [0, 0.01],
                [1e-7, 0.01],
                [1.2e-7, 0.05],
                [8e-7, 0.05],
                [8.2e-7, 0.01],
                [2e-6, 0.01],
            ],
        },
    )
    cases.append(dict(cases[-1], transient=step, limits={"droop_v": dict(max=0.01)}))
    for net in ("SCK", "SCK_SRC", "HSE_IN", "HSE_OUT"):
        cases.append(dict(op="extract", plating_um=20, net=net))
    return dict(op="batch", cases=cases)


def placement_trial(key, variant, physics):
    """Policy-only ablation. Preserve failures as well as manufactured-data reviews."""
    from verify_011 import verify
    import re
    from hashlib import sha256

    original = BOARDS[key].read_text(encoding="utf8")
    raw, n = re.subn(r"(?m)^variant = \d+$", f"variant = {variant}", original)
    assert n == 1
    policy = raw.replace("rules ", "rules placement=escape ", 1)
    assert policy != raw
    record = dict(
        variant=variant,
        original_source=digest(BOARDS[key]),
        policy="placement=escape",
        raw=sha256(raw.encode()).hexdigest(),
        changed=sha256(policy.encode()).hexdigest(),
    )
    with TemporaryDirectory() as folder:
        file = Path(folder) / "candidate.board"
        file.write_text(raw, encoding="utf8", newline="\n")
        record["previous"] = cli(BASE, "profile", file)
        record["default"] = cli(EXE, "profile", file)
        if key == "8ch" and variant == 0:
            for i in ("default", "previous"):
                assert "E_CONGESTION" in record[i]["cost"]["error"]
        file.write_text(policy, encoding="utf8", newline="\n")
        record["escape"] = cli(EXE, "profile", file)
        print(key, variant, record["escape"]["cost"].get("error", "routed"), flush=True)
        if record["escape"]["result"]:
            assert record["escape"]["result"]["result"]["constraints"]["hard"] == "pass"
            record["pcb"] = good(cli(EXE, "pcb", file, {}))
            record["physical"] = cli(
                EXE,
                "physics",
                file,
                dict(op="batch", cases=[dict(v, detail=False) for v in physics]),
            )
            cam = Path(folder) / "cam"
            record["manufacturing"] = good(
                cli(
                    EXE,
                    "manufacture",
                    file,
                    dict(op="manufacturing_package", profile="economy"),
                    "--out",
                    cam,
                )
            )
            record["verify"] = good(cli(EXE, "manufacturing_verify", cam))
            record["independent"] = verify(cam)
    return record


def main():
    returns()
    baseline()
    stress()
    for k in ("4ch", "8ch"):
        res = compare(k)
        res["placement"] = [
            placement_trial(k, v, res["plan"]["physics"])
            for v in ([0, 1] if k == "8ch" else [0])
        ]
        write(OUT / (k + ".json"), res)
    query = dict(SI, net="DM", gap_um=300, detail=True)
    r = physical("f405", query)
    query.pop("ui_s")
    pair = physical("f405", dict(query, op="pair"))
    write(
        OUT / "f405.json",
        dict(
            summary=good(cli(EXE, "pcb", BOARDS["f405"], {})),
            suite=f405_suite(),
            response=physical("f405", f405_suite()),
            modes=pair,
            step=r,
            returns=physical("f405", dict(op="return_path")),
            coupling=physical("f405", dict(op="coupling", rise_s=1e-9, swing_v=3.3)),
        ),
    )


if __name__ == "__main__":
    main()
