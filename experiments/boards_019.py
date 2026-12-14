"""Segmented signal paths, per-rail FEM reductions, adaptive sweeps and acquisition tradeoffs."""

import re
from pathlib import Path
from tempfile import TemporaryDirectory

from cluster_019 import baseline, disks, emquery
from common_019 import BOARDS, OUT, TMP, F, call, digest, physics, read, save
from engineer_018 import f405_suite


def path(a, b, series=None, **kw):
    r = dict(
        op="path",
        plating_um=20,
        detail=True,
        rise_s=1e-9,
        swing_v=3.3,
        **{"from": a, "to": b},
    )
    if series:
        r["series"] = series
    r.update(kw)
    return r


def compact(v):
    if isinstance(v, dict):
        return {
            k: compact(x)
            for k, x in v.items()
            if k
            not in [
                "request",
                "field",
                "systems",
                "elements",
                "mesh",
                "segments",
                "waveform",
            ]
        }
    if isinstance(v, list):
        return list(map(compact, v))
    return v


def ac(dc, rail, f, ls=1e-9):
    r = dc["r_ohm"]
    n = len(r)
    return dict(
        op="multiport",
        r_ohm=r,
        l_h=[[ls if i == j else 0 for i in range(n)] for j in range(n)],
        source_r_ohm=0.02,
        source_l_h=1e-9,
        amps=[x["amps"] for x in rail["loads"]],
        hz=f,
        refine=4,
        detail=True,
        valid_to_hz=f[-1],
    )


def pdn():
    q = f405_suite()["cases"]
    f = [10 ** (3 + i / 16) for i in range(81)]
    dc = []
    for i, rail in enumerate(q[0]["rails"]):
        pi = physics(
            F,
            dict(
                q[0],
                op="fem",
                rails=[rail],
                port_diameter_um=160,
                h_um=2000,
                transfer=True,
                detail=True,
            ),
        )
        acq = ac(pi, rail, f, 2e-9)
        sweep = physics(None, acq)
        print("f405", i, pi["metrics"], sweep["metrics"], flush=True)
        dc.append(dict(dc=pi, multiport=sweep))
    trace = physics(F, dict(q[3], detail=True))
    caps = [
        dict(p, site=p["part"], port=0, cost=1, area_mm2=6) for p in trace["mounting"]
    ]
    x = trace["metrics"]
    # Reuse the original measured geometry reduction; no arbitrary HF extension.
    base = dict(
        op="multiport",
        r_ohm=[[x["copper_r_ohm"]]],
        l_h=[[x["loop_h"]]],
        source_r_ohm=0.02,
        source_l_h=1e-9,
        amps=[0.04],
        hz=f,
        refine=5,
        extend=True,
        valid_to_hz=1e8,
        target_ohm=1,
        detail=True,
        caps=[dict(port=0, farads=x["plane_f"], esr_ohm=0, esl_h=0, mount_h=0)],
    )
    alternatives = [
        physics(None, dict(base, caps=base["caps"] + caps[:i])) for i in range(3)
    ]
    choices = caps + [
        dict(p, farads=p["farads"] * 0.5, cost=1.1, case="half effective C")
        for p in caps
    ]
    opt = physics(None, dict(base, op="decouple", choices=choices, max_caps=2))
    transient = physics(F, dict(q[4], waveform=True), False)
    return dict(
        rails=dc,
        mounting=trace["mounting"],
        alternatives=alternatives,
        optimization=opt,
        transient=transient,
    )


def f405():
    freq = [k * 2.5e7 for k in range(513)]
    wave = dict(hz=freq, z0=50, format="RI", time=True, rise_s=5e-10, ui_s=2e-9)
    data = {}
    for name, q in [
        (
            "usb",
            path("U1.PA11", "J1.3", pair={"from": "U1.PA12", "to": "J1.4"}, **wave),
        ),
        ("sck", path("U1.PA5", "J4.3", ["R2"], source_ohm=30, load_ohm=1e5, **wave)),
        ("pc", path("U1.PC11", "J11.5", ["R35"], mate="PC12")),
        ("pc_reverse", path("U1.PC12", "J11.6", ["R36"], mate="PC11")),
        ("hse_in", path("U1.PH0", "Y1.1")),
        ("hse_out", path("U1.PH1", "Y1.2")),
    ]:
        a = physics(F, q)
        data[name] = a
        print(name, a["status"], a["metrics"]["length_um"], flush=True)
    raw = data["sck"]["path"]["pieces"]
    options = []
    for r in [0, 10, 22, 27, 33, 39, 47, 68]:
        chain = [
            dict(kind="series", r_ohm=r)
            if "part" in x
            else x.get("rlgc", x.get("model"))
            for x in raw
        ]
        a = physics(
            None, dict(op="sparam", chain=chain, source_ohm=30, load_ohm=1e5, **wave)
        )
        y = a["time"]
        options.append(
            dict(
                series=r,
                peak=y["max_v"],
                low=y["min_v"],
                eye=y["eye"]["center_opening_v"],
                overshoot=y["max_v"] - y["dc_v"],
            )
        )
    data["termination"] = dict(
        trials=options,
        best_opening=max(options, key=lambda r: r["eye"]),
        board_unchanged=True,
    )
    data["emc"] = physics(F, emquery())
    data["legacy"] = dict(
        pair=read(Path("output/v0.18.0/f405.json"))["modes"]["metrics"],
        coupling=read(Path("output/v0.18.0/f405.json"))["coupling"]["risks"][0],
    )
    save(OUT / "f405.json", data)
    save(OUT / "pdn.json", pdn())


def acquisition(k):
    file = BOARDS[k]
    old = read(Path("output/v0.18.0") / (k + ".json"))
    n = int(k[0])
    paths = []
    for i in range(n):
        paths.extend(
            [
                path(f"X{i}_J.1", f"X{i}_U.INB_N", [f"X{i}_RP", f"X{i}_RI"]),
                path(f"X{i}_U.OUTB", f"U1.PA{i}", [f"X{i}_RD"]),
                path("V1.OUT_S", f"X{i}_RH.1"),
            ]
        )

    def measure(f):
        out = []
        for i in range(0, len(paths), 12):
            qs = paths[i : i + 12]
            batch = physics(f, dict(op="batch", cases=qs), False)
            out.extend(
                batch["cases"]
                if "cases" in batch
                else [physics(f, x, False) for x in qs]
            )
        coupling = [
            physics(
                f,
                dict(op="coupling", net=x, swing_v=3.3, rise_s=1e-9, detail=True),
                False,
            )
            for x in ["SWCLK", "ADC0", "VREF"]
        ]
        dc = old["plan"]["physics"][0]
        rail = dict(dc["rails"][0])
        rail["loads"] = [
            dict(pin=f"X{i}_U.VDD", amps=0.002, **{"return": f"X{i}_U.VSS"})
            for i in range(n)
        ]
        q = dict(
            dc, op="fem", port_diameter_um=160, h_um=2000, transfer=True, rails=[rail]
        )
        pi = physics(f, q, False)
        pdn = (
            physics(None, ac(pi, rail, [1e4, 1e5, 1e6, 1e7, 1e8]), False)
            if pi.get("r_ohm")
            else None
        )
        totals = [
            sum(r["metrics"]["length_um"] for r in out[j::3] if "metrics" in r)
            for j in range(3)
        ]
        print(
            f.stem,
            "traces",
            len(out),
            [x.get("message") for x in out if "error" in x][:3],
            totals,
            pi.get("message"),
            flush=True,
        )
        return dict(
            pcb=call("pcb", f, {}),
            paths=out,
            coupling=coupling,
            simultaneous=pi,
            pdn=pdn,
            emc=physics(f, emquery()),
            path_totals_um=totals,
            source=digest(f),
        )

    results = {"original": measure(file)}
    with TemporaryDirectory() as t:
        for target in old["placement"]:
            code = re.sub(
                r"(?m)^variant = \d+$",
                f"variant = {target['variant']}",
                file.read_text(),
            )
            code = code.replace("rules ", "rules placement=escape ", 1)
            f = Path(t) / ("escape" + str(target["variant"]) + ".board")
            f.write_text(code, newline="\n")
            results[f.stem] = measure(f)
            results[f.stem]["manufacture"] = call(
                "manufacture",
                f,
                dict(op="manufacturing_check", profile="economy"),
                strict=False,
            )
    plans = old["alternative_inputs"]
    plans["physics"] = [
        dict(emquery(), detail=False),
        dict(old["plan"]["physics"][0], detail=False),
    ]
    plans["objectives"] = [
        "0.all_interruptions",
        "analog_max_um",
        "1.max_drop_v",
        "vias",
        "length_um",
    ]
    results["local"] = call("pcb", file, plans, strict=False)
    save(OUT / (k + ".json"), results)


def local():
    q = dict(
        op="compare",
        objectives=["0.over_budget", "0.all_interruptions", "vias", "length_um"],
        physics=[dict(emquery(), detail=False)],
        candidates=[dict(avoid=disks(baseline(), d)) for d in [20, 200, 500]],
        detail=True,
    )
    board = TMP / "branches/B.board"
    r = call("pcb", board, q)
    save(OUT / "incremental.json", dict(query=q, response=r))
    print("incremental", r["valid"], r["failed"], r["front"])


if __name__ == "__main__":
    f405()
    for key in ["4ch", "8ch"]:
        acquisition(key)
    local()
