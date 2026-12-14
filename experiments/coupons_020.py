"""Electrical and thermal test vehicles generated independently of board candidates."""

import time
from pathlib import Path
from tempfile import TemporaryDirectory

from cluster_020 import BASE
from common_020 import EXE, OUT, call, digest, save, solve
from supply_020 import compact

NAMES = "short narrow wide heavy long neck spread parallel dualplane sparse dense contact small_pad localized multiple exposed thermal_vias sink interface air cold pulse repeat".split()


def fixture(k):
    length = {"long": 40, "short": 12}.get(k, 24)
    width = {"narrow": 0.2, "wide": 0.8}.get(k, 0.4)
    cu = 0.070 if k == "heavy" else 0.035
    plane = k in ["neck", "spread", "dualplane", "dense", "sparse"]
    second = k in ["dualplane", "dense", "sparse"]
    stack = [
        "signal ref=L2",
        "ground net=GND",
        "power net=BUS" if plane else "ground net=GND",
        "ground net=GND",
        "power net=BUS" if second else "ground net=GND",
        "signal ref=L5",
    ]
    text = [
        f"board {k} = rect({length + 10}mm,24mm) | layers(6)",
        "rules grid=0.125mm width=0.2mm gap=0.2mm edge=0.4mm via=0.6mm drill=0.3mm angles=45 strategy=balanced",
    ]
    text.extend(f"layer L{i} {s} copper={cu}mm" for i, s in enumerate(stack, 1))
    text.extend(
        f"dielectric L{i} thickness={v}mm er=4.2"
        for i, v in enumerate([0.18, 0.25, round(0.74 - 6 * cu, 3), 0.25, 0.18], 1)
    )
    text.append(f"class main power width={width}mm gap=0.2mm = BUS")
    if k == "neck":
        text.append(
            "zone BUS L3 neck=0.2mm polygon=0mm,0mm;15mm,0mm;15mm,11mm;19mm,11mm;19mm,0mm;34mm,0mm;34mm,24mm;19mm,24mm;19mm,13mm;15mm,13mm;15mm,24mm;0mm,24mm"
        )
    if k in ["dense", "sparse"]:
        text.append("stitch BUS " + ("4mm" if k == "dense" else "7mm"))
    if k == "thermal_vias":
        text.append("stitch GND 4mm")
    groups = {}
    for id, x, y, net in [
        ("P", 5, 12, "BUS"),
        ("Q", 5 + length, 12, "BUS"),
        ("N", 5, 6, "GND"),
        ("M", 5 + length, 6, "GND"),
    ]:
        text.append(f'{id} = part("TP") | at({x}mm,{y}mm)')
        groups.setdefault(net, []).append(id + ".1")
    amps = 1.0
    flows = [
        {
            "from": "P.1",
            "to": "Q.1",
            "amps": amps,
            "contact_ohm": 0.01 if k == "contact" else 0,
        },
        {"from": "M.1", "to": "N.1", "amps": amps},
    ]
    if k == "parallel":
        text.extend(
            [
                'A = part("TP") | at(5mm,17mm)',
                'B = part("TP") | at(29mm,17mm)',
                "class assist power width=0.6mm gap=0.2mm = AUX",
            ]
        )
        groups["AUX"] = ["A.1", "B.1"]
        # Separate rail terminations. Current division is set by a second network solve.
        flows.append({"from": "A.1", "to": "B.1", "amps": amps})
    q = dict(
        BASE,
        flows=flows,
        ambient_c=25,
        h_um=1200,
        seed_um=600,
        thermal_um=1500,
        raster_um=100,
        port_diameter_um=80 if k == "small_pad" else 240,
        basis="synthetic DC force pair; 20 um plating, known h or stated sink assumption",
        field=True,
    )
    if k in [
        "localized",
        "multiple",
        "sink",
        "interface",
        "air",
        "cold",
        "pulse",
        "repeat",
    ]:
        q["watts"] = {"P": 0.08}
    if k == "multiple":
        q["watts"]["Q"] = 0.06
    if k in ["exposed", "thermal_vias"]:
        text.extend(
            [
                "footprint Heater = qfn(8,1mm,4mm,0.8mm,0.5mm,2mm)",
                'H = part("Heater","thermal") | at(17mm,18mm)',
                "nc = [" + ",".join("H." + str(i) for i in range(1, 9)) + "]",
            ]
        )
        groups["GND"].append("H.9")
        q["devices"] = {
            "H.9": dict(kind="resistor", basis="defined pad heater", amps=0.1, r_ohm=12)
        }
    if k in ["sink", "interface"]:
        fixture = dict(
            pin="P.1",
            sink_k_w=18,
            contact_k_w=2,
            basis="imposed sink thermal resistance",
        )
        if k == "interface":
            fixture.update(tim_um=500, area_mm2=10, tim_k=1.5)
        q["sinks"] = [fixture]
    if k == "air":
        q["h_w_m2k"] = 25
    if k == "cold":
        q["fixed"] = [dict(pin="P.1", c=25)]
    if k in ["pulse", "repeat"]:
        q.update(
            schedule=[dict(seconds=0.5, scale=1), dict(seconds=1, scale=0)],
            step_s=0.1,
            cycles=1 if k == "pulse" else 6,
        )
    if not plane:
        text.append("hard top BUS")
    for net, p in groups.items():
        text.append(f"net {net} = [{','.join(p)}]")
    return "\n".join(text) + "\n", q


def main():
    index = []
    for k in NAMES:
        t = time.perf_counter()
        text, q = fixture(k)
        dest = OUT / "coupons" / k
        dest.mkdir(parents=True, exist_ok=True)
        f = dest / "source.board"
        f.write_bytes(text.encode())
        erc = call("eval", f, strict=False)
        v = solve(q, f, False) if "nets" in erc else erc
        if not v.get("metrics"):
            print(k, str(v)[:280], flush=True)
            index.append(dict(key=k, failure=v))
            continue
        if k == "parallel":
            r1, r2 = (v["paths"][i][4] for i in [0, 2])
            q["flows"][0]["amps"] = r2 / (r1 + r2)
            q["flows"][2]["amps"] = r1 / (r1 + r2)
            q["basis"] += (
                " Initial conductance-weighted split from two 1 A rail solves; held fixed after heating."
            )
            v = solve(q, f)
        save(dest / "request.json", q)
        save(dest / "prediction.json", v)
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "cam"
            call("export", f, "--out", p, "--views")
            cam = call("verify", p)
            compact(
                p, dest, ["schematic.svg", "board.svg", "routes.json", "stack.json"]
            )
        (dest / "measure.csv").write_bytes(
            b"sample,fixture_id,calibration,force_a,kelvin_v,ambient_c,time_s,case_c,board_c,uncertainty_k\n"
        )
        row = dict(
            key=k,
            verified=cam.get("status"),
            info=erc,
            metrics=v["metrics"],
            numeric=v["numeric"],
            seconds=time.perf_counter() - t,
            files={x.name: digest(x) for x in sorted(dest.iterdir()) if x.is_file()},
        )
        index.append(row)
        print(k, erc["vias"], v["status"], round(v["metrics"]["max_c"], 4), flush=True)
    save(
        OUT / "coupons/index.json",
        dict(
            engine=digest(EXE),
            records=index,
            reference="experiments/independent_020.py",
            measured=False,
        ),
    )


if __name__ == "__main__":
    main()
