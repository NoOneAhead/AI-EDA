"""Separate 24 V distribution and measurement board candidates. No safety claims."""

from common_024 import SRC, OUT, env, power, run, read, save, deepcopy
from legs_024 import part
from collections import defaultdict
import sys


def distribution(variant=0):
    nets = defaultdict(list)
    text = [
        "board supply24 = rect(68mm,42mm) | layers(4)",
        "rules grid=0.2mm width=0.2mm gap=0.2mm edge=0.4mm via=0.6mm drill=0.3mm angles=45 strategy=balanced",
        f"variant = {variant}",
        "class rail power width=0.5mm gap=0.2mm = RAW,VIN,GND,SW,V5,V33",
    ]
    for i, role in enumerate(
        ["signal ref=L2", "ground net=GND", "power net=V5", "signal ref=L2"], 1
    ):
        text.append(f"layer L{i} {role} copper=0.07mm")
    kinds = {
        "DIODE": "SS36-E3-57T",
        "STEP": "LMR51420XDDCR",
        "LDO": "TLV75533PDBVR",
        "CIN": "GRM32ER71H475KA88L",
        "HF": "GRM188R71H104KA93D",
        "CO": "GRM31CR71A226KE15L",
        "IND": "74437349100",
        "RTOP": "CRCW0603100KFKEA",
        "RBOT": "CRCW060313K7FKEA",
    }
    for key, k in kinds.items():
        g = (
            read("library/" + k + ".json")
            if key == "LDO"
            else part(k)
            if key == "DIODE"
            else read("library/power/devices/" + k + ".json")
        )
        text.append("footprint " + key + " = " + g["geometry"])

    def add(k, kind, ns, pose):
        text.append(f'{k} = part("{kind}", "{kinds.get(kind, kind)}") | {pose}')
        for i, z in enumerate(ns.split(), 1):
            nets[z].append(f"{k}.{i}")

    add("JI", "HDR2", "RAW GND", "at(3mm,20mm)")
    add("J5", "HDR2", "V5 GND", "at(65mm,30mm)")
    add("J3", "HDR2", "V33 GND", "at(65mm,12mm)")
    add("D1", "DIODE", "VIN RAW", "auto(7mm,10mm,17mm,31mm)")
    add("U1", "STEP", "GND SW VIN FB VIN BOOT", "auto(20mm,12mm,27mm,29mm)")
    add("C1", "HF", "VIN GND", "near(U1.3,max=6mm)")
    add("C2", "CIN", "VIN GND", "near(U1.3,max=10mm)")
    add("C3", "CIN", "VIN GND", "near(U1.3,max=10mm)")
    add("CB", "HF", "BOOT SW", "near(U1.6,max=7mm)")
    add("RT", "RTOP", "V5 FB", "near(U1.4,max=7mm)")
    add("RB", "RBOT", "FB GND", "near(U1.4,max=7mm)")
    add("L1", "IND", "SW V5", "auto(31mm,10mm,40mm,34mm)")
    add("C4", "CO", "V5 GND", "near(L1.2,max=8mm)")
    add("C5", "CO", "V5 GND", "near(L1.2,max=9mm)")
    add("U2", "LDO", "V5 GND V5 nc V33", "auto(47mm,9mm,55mm,24mm)")
    add("C6", "CO", "V5 GND", "near(U2.1,max=6mm)")
    add("C7", "CO", "V33 GND", "near(U2.5,max=6mm)")
    for k, v in nets.items():
        text.append(("net " + k if k != "nc" else k) + " = [" + ",".join(v) + "]")
    cfg = env(
        [
            ("JI.1", "D1.2", 0.25),
            ("D1.1", "U1.3", 0.25),
            ("U1.1", "JI.2", 0.25),
            ("U1.2", "L1.1", 1.1),
            ("L1.2", "J5.1", 1),
            ("J5.2", "U1.1", 1),
            ("L1.2", "U2.1", 0.1),
            ("U2.5", "J3.1", 0.1),
            ("J3.2", "U1.1", 0.1),
        ],
        devices={
            "D1": dict(
                kind="schottky",
                amps=0.25,
                vf_v=0.55,
                basis="assumption at 250 mA, not 3 A test point",
            ),
            "L1": dict(
                kind="inductor",
                amps=1.1,
                dcr_ohm=0.065,
                ripple_pp_a=0.8,
                alpha_k=0.00393,
                reference_c=20,
                basis="Wurth nominal plus triangular ripple assumption",
            ),
            "U2": dict(
                kind="ldo",
                vin_v=4.98,
                out_v=3.3,
                iq_a=0.000025,
                amps=0.1,
                basis="nominal LDO scenario",
            ),
        },
        watts={"U1": 0.22},
        observe="U1",
    )
    return power(
        "\n".join(text) + "\n",
        conditions=cfg,
        loops=[
            dict(kind="bootstrap", paths=[["U1.6", "CB.1"], ["CB.2", "U1.2"]]),
            dict(kind="input_bypass", paths=[["U1.3", "C1.1"], ["C1.2", "U1.1"]]),
        ],
    )


def control():
    d = read("examples/route23/E.json")["board"]
    by = {p["id"]: p for p in d["parts"]}

    def dup(key, source, at, a, b, mpn=None):
        k = deepcopy(by[source])
        k.update(id=key, at=at, bind={"1": a, "2": b}, rot=0)
        if mpn:
            k.update(mpn=mpn)
        d["parts"].append(k)
        by[key] = k

    def res(k, x, y, a, b, r):
        dup(k, "R8", [x, y], a, b, "0603_" + r)

    # Keep 5 V input from B. Independent 24 V measurement channel.
    by["R1"]["mpn"] = "0603_24k"
    res("R9", 13500, 23200, "LP", "GND", "10k")
    dup("J6", "J2", [6600, 41400], "BUS24", "GND")
    dup("J7", "J2", [18600, 41400], "LOOP", "GND")
    d["rules"]["fixed"] += ["J6", "J7"]
    res("R10", 8800, 31400, "BUS24", "VB", "100k")
    res("R11", 12400, 31400, "VB", "GND", "10k")
    res("R12", 17100, 32200, "LOOP", "GND", "120R_125mW")
    by["U3"]["bind"].update({"5": "VB", "6": "LOOP"})
    # 2.475 V comparator reference. Assert fault at nominal 27.225 V.
    res("R13", 24400, 35500, "V33", "TH", "10k")
    res("R14", 27100, 35500, "TH", "GND", "30k")
    res("C14", 25800, 43800, "V33", "GND", "100n")
    by["C14"]["package"] = deepcopy(by["C3"]["package"])
    k = dict(
        id="U6",
        mpn="TLV3201AIDBVR",
        at=[26100, 39800],
        rot=0,
        bottom=False,
        bind=dict(zip("12345", "OV GND VB TH V33".split())),
        package=dict(
            kind="SOT23",
            body=[3700, 3000],
            court=200,
            height=1450,
            tolerance=100,
            lands=dict(
                a=dict(size=[1100, 600], mask=[1200, 700], paste=[1000, 500], rect=True)
            ),
            sites=[
                [str(i + 1), key, role, pt, "a"]
                for i, (key, role, pt) in enumerate(
                    zip(
                        ["OUT", "GND", "IN+", "IN-", "VS"],
                        ["output", "ground", "input", "input", "power"],
                        [
                            [-1300, 950],
                            [-1300, 0],
                            [-1300, -950],
                            [1300, -950],
                            [1300, 950],
                        ],
                    )
                )
            ],
            source=dict(
                url="https://www.ti.com/lit/ds/symlink/tlv3201.pdf",
                pins="SBOS561C p3",
                package="DBV0005A",
            ),
        ),
    )
    d["parts"].append(k)
    dup("J8", "J2", [60600, 44000], "OV", "GND")
    by["J8"]["package"]["sites"][0][2] = "input"
    d["rules"]["fixed"].append("J8")
    d["rules"]["clearance"].update(VB=200, LOOP=200)
    cfg = env(
        [
            ("J1.1", "U1.1", 0.15),
            ("U1.2", "J1.2", 0.15),
            ("U1.5", "U5.24", 0.08),
            ("U5.23", "U1.2", 0.08),
            ("U1.5", "U4.8", 0.07),
            ("U4.5", "U1.2", 0.07),
            ("J6.1", "R10.1", 24 / 110000),
            ("R10.2", "R11.1", 24 / 110000),
            ("R11.2", "J6.2", 24 / 110000),
            ("J7.1", "R12.1", 0.020),
            ("R12.2", "J7.2", 0.020),
        ],
        watts={
            "U1": 0.255,
            "U5": 0.12,
            "U4": 0.09,
            "R12": 0.048,
            "R10": (24 / 110000) ** 2 * 100000,
        },
        observe="U1",
        h_um=1300,
        thermal_um=1200,
    )
    return dict(op="power_board", board=d, conditions=cfg, detail=True)


if __name__ == "__main__":
    for tag in sys.argv[1:] or ["B", "E"]:
        for v in range(4 if tag == "B" else 1):
            q = distribution(v) if tag == "B" else control()
            a = run(q, strict=False)
            print(
                tag,
                v,
                a.get("ok"),
                a.get("error"),
                a.get("results", [{}])[0].get("metrics"),
                flush=True,
            )
            save(OUT / "probes" / f"{tag}-{v}.json", a)
            if a.get("ok"):
                save(SRC / f"{tag}.json", q)
                break
