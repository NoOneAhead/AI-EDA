"""Parametric schematic and placement windows. External state currents only."""

from common_024 import Path, SRC, OUT, env, power, run, read, save
from collections import defaultdict
import sys

DB = Path("library/power/models24")


def part(k):
    return read(DB / (k + ".json"))


def bridge(n=1, mos="CSD18540Q5B", variant=0):
    assert 1 <= n <= 3
    width = 34 * n + 20
    nets = defaultdict(list)
    idx = {
        "QPOWER": mos,
        "DRIVE": "UCC27211ADRMR",
        "CSA": "INA180A1IDBVR",
        "SHUNT": "WSL2512R0100FEA",
        "BULK": "GRM32ER71H475KA88L",
    }
    text = [
        f"board stage = rect({width}mm,48mm) | layers(6)",
        "rules grid=0.2mm width=0.2mm gap=0.15mm edge=0.4mm via=0.6mm drill=0.3mm angles=45 strategy=balanced",
        f"variant = {variant}",
    ]
    for i, role in enumerate(
        [
            "signal ref=L2",
            "ground net=GND",
            "signal ref=L2",
            "signal ref=L5",
            "power net=BUS",
            "signal ref=L2",
        ],
        1,
    ):
        text.append(f"layer L{i} {role} copper=0.07mm")
    text += [
        "class heavy power width=0.4mm gap=0.15mm = BUS,GND,"
        + ",".join(k + str(i) for i in range(n) for k in ["SW", "RET"])
    ]
    for name, k in idx.items():
        text.append(f"footprint {name} = " + part(k)["geometry"])

    def add(key, kind, values, pose, v=""):
        text.append(f'{key} = part("{kind}", "{v or idx.get(kind, kind)}") | {pose}')
        for a, net in enumerate(values.split(), 1):
            nets[net].append(f"{key}.{a}")

    add("JB", "HDR2", "BUS GND", "at(3mm,39mm)")
    add("JP", "HDR3", "VDRV GND V5", "at(3mm,23mm)")
    switches = {}
    devices = {}
    flows = []
    loops = []
    for i in range(n):
        x = 9 + 34 * i

        def area(l, b, r, t):
            return f"auto({x + l}mm,{b}mm,{x + r}mm,{t}mm)"

        def put(key, kind, ns, pose, v=""):
            add(
                key + str(i),
                kind,
                " ".join(
                    k if k in ("BUS", "GND", "V5", "VDRV") else k + str(i)
                    for k in ns.split()
                ),
                pose,
                v,
            )

        put("J", "HDR4", "HI LI AMP GND", f"at({x + 6}mm,8mm)")
        put("P", "HDR2", "SW GND", f"at({x + 25}mm,44mm)")
        put("QH", "QPOWER", "SW SW SW GH BUS BUS BUS BUS BUS", area(13, 28, 30, 39))
        put("QL", "QPOWER", "RET RET RET GL SW SW SW SW SW", area(13, 16, 30, 27))
        put("U", "DRIVE", "VDRV BOOT HO SW HI LI RET LO RET", area(1, 20, 11, 33))
        put("RH", "R0805", "HO GH", f"near(QH{i}.4,max=8mm)", "4R7")
        put("RL", "R0805", "LO GL", f"near(QL{i}.4,max=8mm)", "4R7")
        put("DH", "R0805", "GH SW", f"near(QH{i}.4,max=9mm)", "10k")
        put("DL", "R0805", "GL RET", f"near(QL{i}.4,max=9mm)", "10k")
        put("CIN", "BULK", "BUS GND", f"near(QH{i}.9,max=9mm)")
        put("CB", "C0805", "BOOT SW", f"near(U{i}.2,max=7mm)", "470n 25V")
        put("CD", "C0805", "VDRV RET", f"near(U{i}.1,max=8mm)", "1u 25V")
        put("RS", "SHUNT", "RET GND", area(13, 7, 29, 14))
        put("A", "CSA", "AMP GND RET GND V5", area(4, 10, 14, 17))
        put("CA", "C0805", "V5 GND", f"near(A{i}.5,max=7mm)", "100n")
        # Each leg has an independently declared return. States for loss are periodic,
        # copper is evaluated separately in a static load snapshot.
        duty = [0.5, 0.35, 0.65][i]
        for high, k in [(True, "QH"), (False, "QL")]:
            edge = dict(
                mode="exclusive", amps=3, rise_s=18e-9, fall_s=12e-9, gate_c=42e-9
            )
            if high:
                edge.update(qrr_c=70e-9, recovery_owner="commutation" + str(i))
            else:
                edge.update(dead_s=2e-7, diode_v=0.8)
            switches[k + str(i)] = dict(
                mpn=mos,
                driver=f"U{i}",
                basis="Uncalibrated external event scenario. No vendor waveform transfer. 3 A rectangular leg current, 20 kHz, two 100 ns dead intervals. Recovery allocated once per leg. Gate charge and edge times scenario assumptions.",
                bus_v=24,
                gate_v=10,
                hz=20000,
                period=[
                    [duty - 0.002, high, 3],
                    [0.002, False, 0],
                    [1 - duty - 0.002, not high, 3],
                    [0.002, False, 0],
                ],
                events=edge,
            )
        devices["RS" + str(i)] = dict(
            kind="shunt",
            r_ohm=0.01,
            amps=3 * ((1 - duty - 0.002) ** 0.5),
            basis="WSL2512R0100FEA nominal, channel interval only",
        )
        devices["CIN" + str(i)] = dict(
            kind="mlcc",
            esr_ohm=0.005,
            ripple_rms_a=1.2,
            basis="ESR and ripple RMS scenario, no DC bias rating claim",
        )
        loops.extend(
            [
                dict(
                    kind=k,
                    paths=[[left.format(i), right.format(i)] for left, right in pairs],
                )
                for k, pairs in [
                    (
                        "commutation",
                        [
                            ("CIN{}.1", "QH{}.9"),
                            ("QH{}.1", "QL{}.9"),
                            ("QL{}.1", "RS{}.1"),
                            ("RS{}.2", "CIN{}.2"),
                        ],
                    ),
                    (
                        "high_gate",
                        [
                            ("U{}.3", "RH{}.1"),
                            ("RH{}.2", "QH{}.4"),
                            ("QH{}.1", "U{}.4"),
                        ],
                    ),
                    ("bootstrap", [("U{}.2", "CB{}.1"), ("CB{}.2", "U{}.4")]),
                    ("sense", [("RS{}.1", "A{}.3"), ("A{}.4", "RS{}.2")]),
                ]
            ]
        )
    for k, pins in nets.items():
        assert len(pins) >= 2
        text.append(f"net {k} = [" + ",".join(pins) + "]")
    for i in range(n):
        if i == 0:
            flows.extend([("JB.1", f"QH{i}.9", 3), (f"QH{i}.1", f"P{i}.1", 3)])
        else:
            flows.extend(
                [
                    (f"P{i}.1", f"QL{i}.9", 1.5),
                    (f"QL{i}.1", f"RS{i}.1", 1.5),
                    (f"RS{i}.2", "JB.2", 1.5),
                ]
            )
    if n == 1:
        flows.append(("P0.2", "JB.2", 3))
    cfg = env(
        flows,
        switching=switches,
        devices=devices,
        observe="QH0",
        h_um=1300,
        thermal_um=1200,
    )
    cfg["contacts"] = [
        dict(port="QH0.1", pins=[dict(id=f"QH0.{j}", ohm=0.0003) for j in (1, 2, 3)])
    ] + [
        dict(
            port=f"QL{i}.1", pins=[dict(id=f"QL{i}.{j}", ohm=0.0003) for j in (1, 2, 3)]
        )
        for i in range(1, n)
    ]
    cfg["basis"] += (
        " Common source split through three assumed 0.3 mOhm contacts each. Not measured. Copper static instant and switch cycle average combined only for thermal screening."
    )
    return power("\n".join(text) + "\n", conditions=cfg, loops=loops)


if __name__ == "__main__":
    for n in map(int, sys.argv[1:] or [1, 3]):
        key = {1: "C", 2: "full", 3: "D"}[n]
        for variant in range(5):
            q = bridge(n, variant=variant)
            v = run(q, strict=False)
            print(
                key,
                variant,
                v.get("ok"),
                v.get("error"),
                v.get("results", [{}])[0].get("metrics"),
                flush=True,
            )
            save(OUT / "probes" / f"{key}-{variant}.json", v)
            if v.get("ok"):
                save(SRC / f"{key}.json", q)
                break
