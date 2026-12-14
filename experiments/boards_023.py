"""Design inputs in um. No resolved paths or movable probe contacts."""

from boards_022 import board, part, passive, mcu
from library_022 import pkg, land, ST, TI, database
from pathlib import Path
from library_023 import CAN, RS, AMP, ADC, LDO, MCU, entries
import json
import math

ROOT = Path("examples/route23")


def contacts(d, ref, x, y, names, rot=0, bottom=False, pitch=1270):
    # Fixed pin numbers, datum and mask for a mating spring card-edge connector.
    lead = dict(land(800, 2600, 100, 100), paste_offsets=[])
    pins = [
        [
            str(i + 1),
            k,
            "source" if ref == "J1" and k in ("GND", "V33", "VIN") else "passive",
            [(2 * i + 1 - len(names)) * pitch // 2, 0],
            "a",
        ]
        for i, k in enumerate(names)
    ]
    fp = pkg(
        "edge",
        len(names) * pitch,
        2800,
        100,
        {"a": lead},
        pins,
        dict(
            scope="Single-face fixed card edge, custom mating spring comb, no paste. Mechanical fit not qualified."
        ),
    )
    part(
        d,
        ref,
        "EDGE" + str(len(names)),
        x,
        y,
        {k: s for k, s, *_ in pins},
        fp,
        rot,
        bottom,
    )


def core():
    d = mcu()
    d.update(
        size=[42000, 42000],
        probes=[],
        pairs=[],
        budget=65000,
        npth=[[[2700, 2700], 1450], [[39300, 39300], 1450]],
    )
    d["parts"] = [p for p in d["parts"] if p["id"] != "J1"]
    for p in d["parts"]:
        p["at"] = [x + 5000 for x in p["at"]]
    for p in d["parts"]:
        if p["id"] in ["R1", "C10"]:
            p["at"][1] = 20400
        if p["id"] == "C7":
            p["at"] = [10600, 18100]
    contacts(d, "J1", 36600, 1900, ["V33", "GND"])
    osc = pkg(
        "xtal",
        3300,
        2600,
        1000,
        {"a": land(1300, 1800)},
        [
            ["1", "X1", "passive", [-1100, 0], "a"],
            ["2", "X2", "passive", [1100, 0], "a"],
        ],
        dict(
            scope="Two terminal 8 MHz quartz design envelope. CL and ESR need oscillator margin review."
        ),
    )
    part(
        d, "Y1", "XTAL8", 12800, 24100, {"1": "OSC_IN", "2": "OSC_OUT"}, osc, -90 % 360
    )
    for i, net in enumerate(("OSC_IN", "OSC_OUT")):
        passive(d, "CX" + str(i), "18p", 10100, 25400 - 2300 * i, net, "GND")
    # One fixed pinout per side. Sector breakout order is defined from the data sheet, prior to routing.
    edges = [[], [], [], []]
    for pin, name, r, (x, y), _ in database()[ST]["sites"]:
        if r != "signal" or name in ("OSC_IN", "OSC_OUT", "BOOT0", "PB2"):
            continue
        k = int((math.atan2(y, x) + math.pi / 4) % (2 * math.pi) / (math.pi / 2))
        edges[k].append(((y, -x, -y, x)[k], name))
    for i, a in enumerate(edges):
        names = [k for _, k in sorted(a)]
        x, y = [(40100, 21000), (21000, 40100), (1900, 21000), (21000, 1900)][i]
        contacts(d, "J" + str(i + 2), x, y, names, (90 + 90 * i) % 360)
    return d


def dual(initial=False):
    d = board(34000, 26000, 8, ["GND", "V33"])
    d.update(
        planes={3: "GND", 4: "V33"},
        budget=50000 if initial else 155000,
        strategy="center" if initial else "peripheral",
    )
    if not initial:
        d.update(copper=[18] * 10, dielectric=[80] + [140] * 7 + [80], budget=175000)
    for i, x in enumerate([9100, 24900]):
        pins = {}
        for k, name, r, _, _ in database()[TI]["sites"]:
            if r == "missing":
                continue
            if name == "ADDR":
                net = ["GND", "V33"][i]
            elif r == "ground":
                net = "GND"
            elif r == "power":
                net = "V33"
            elif name == "INT":
                net = "IRQ" + str(i)
            else:
                net = name
            pins[k] = net
        part(
            d,
            "U" + str(1 + i),
            TI,
            x,
            13300,
            pins,
            rot=180 * i,
            bottom=bool(i and not initial),
        )
        for j in range(2):
            passive(
                d,
                "C" + str(1 + 2 * i + j),
                "100n",
                x - 1400 + 2800 * j,
                17300,
                "V33",
                "GND",
            )
        passive(d, "R" + str(i + 4), "10k", x, 9400, "IRQ" + str(i), "V33")
    for i, k in enumerate(("SDA", "SCL", "RESET")):
        passive(
            d,
            "R" + str(i + 1),
            "10k" if i == 2 else "4k7",
            14500 + i * 2500,
            5900,
            k,
            "V33",
            90,
        )
    contacts(
        d, "J1", 17000, 1900, ["IRQ0", "GND", "SDA", "SCL", "RESET", "V33", "IRQ1"]
    )
    return d


def interface():
    d = board(40000, 32000, 4, ["GND"], False)
    d.update(process="ML23", budget=45000, coupled=[])
    contacts(d, "J1", 1900, 16000, ["TXD", "RXD", "V33", "GND", "D", "DE", "R"], 90)
    for i, (mpn, y, p, m, names) in enumerate(
        [(CAN, 7900, "7", "6", ["CANH", "CANL"]), (RS, 24100, "6", "7", ["A", "B"])]
    ):
        u = "U" + str(i + 1)
        j = "J" + str(i + 2)
        pins = {
            k: ("DE" if n == "RE" else n)
            for k, n, r, *_ in entries()[mpn]["sites"]
            if r != "nc"
        }
        part(d, u, mpn, 12200, y, pins)
        passive(
            d,
            "C" + str(i + 1),
            "100n",
            7200,
            y + (-3400 if not i else 3400),
            "V33",
            "GND",
        )
        contacts(d, j, 38100, y + (-2000 if i else 2000), names, 270 if i else 90, True)
        d["coupled"].append(
            dict(
                nets=names,
                pins=[[u + "." + p, u + "." + m], [j + ".1", j + ".2"]],
                pitch=800,
                skew=100,
                free=5500,
                reference=2,
                stitch=2000,
                group=["bus", 500],
            )
        )
    d["rules"] = dict(fixed=["J1", "J2", "J3"])
    return d


def terminal(d, ref, x, y, a, b):
    fp = pkg(
        "SMD2",
        7900,
        13100,
        4500,
        {"a": land(2000, 6000, 100, 100)},
        [
            ["1", "1", "source" if a == "VIN" else "passive", [-2000, 0], "a"],
            ["2", "2", "source" if a == "VIN" else "passive", [2000, 0], "a"],
        ],
        dict(
            url="https://s3.amazonaws.com/snapeda/datasheet/2060-402/998-404_WAGO.pdf",
            sha256="3e99a6809859444cca1243d47f6575ae5f6057f848e1d8fddc18a91a2deeea3d",
            pages=[1, 2],
            scope="2060-402/998-404 pitch and pad dimensions. Body centre registration and inlet orientation require review.",
        ),
        court=500,
    )
    part(d, ref, "2060-402/998-404", x, y, {"1": a, "2": b}, fp)


def control():
    d = board(76000, 54000, 8, ["GND", "V33"], False)
    d.update(process="ML23", budget=65000)
    for i, (x, nets) in enumerate(
        zip(
            [8500, 23700, 45500, 65000],
            [["VIN", "GND"], ["AIN", "GND"], ["DIN", "GND"], ["A", "B"]],
        )
    ):
        terminal(d, "J" + str(i + 1), x, 8000, *nets)
    contacts(d, "J5", 42000, 52100, ["GND", "SWCLK", "SWDIO", "NRST"])

    def chip(id, mpn, x, y, names):
        bind = {str(i + 1): n for i, n in enumerate(names.split()) if n != "-"}
        part(d, id, mpn, x, y, bind)

    chip("U1", LDO, 9200, 20500, "VIN GND VIN - V33")
    chip("U2", AMP, 18700, 25700, "BUF BUF LP GND GND SPARE SPARE V33")
    chip("U3", ADC, 28500, 28300, "GND ALERT GND ADCIN GND GND GND V33 SDA SCL")
    chip("U4", RS, 61100, 26000, "RX DE DE TX GND A B V33")
    io = {
        "NRST": "NRST",
        "BOOT0": "GND",
        "PB2": "GND",
        "PA0": "IN",
        "PA1": "ALERT",
        "PA9": "TX",
        "PA10": "RX",
        "PB1": "DE",
        "PA13": "SWDIO",
        "PA14": "SWCLK",
        "PB6": "SCL",
        "PB7": "SDA",
    }
    import subprocess
    import os

    dev = json.loads(Path("library/STM32F103C8T6.json").read_bytes())
    pads = json.loads(
        subprocess.check_output([os.environ["AIEDA_EXE"], "footprint", dev["geometry"]])
    )["pads"]
    pins = {}
    sites = []
    lands = {}
    for pin, p in zip(dev["pins"], pads, strict=True):
        k = str(pin["number"])
        name = pin["name"]
        role = {"power_in": "power", "ground_in": "ground"}.get(
            pin["role"], "signal" if name in io else "unused"
        )
        net = {"power": "V33", "ground": "GND"}.get(role, io.get(name))
        if net:
            pins[k] = net
        x, y, w, h = p["copper"][0]
        lands[k] = land(w, h, 100)
        sites.append([k, name, role, [x, y], k])
    pack = pkg(
        "LQFP48",
        7000,
        7000,
        1600,
        lands,
        sites,
        dict(spec=dev["geometry"], refs=dev["sources"]),
        court=1550,
    )
    part(d, "U5", MCU, 44100, 32800, pins, pack)
    for i, (x, y, a, b, value) in enumerate(
        [
            (5900, 20500, "VIN", "GND", "4u7"),
            (12700, 20500, "V33", "GND", "4u7"),
            (22500, 29900, "V33", "GND", "100n"),
            (31800, 25400, "V33", "GND", "100n"),
            (64300, 30200, "V33", "GND", "100n"),
            (37600, 35000, "V33", "GND", "100n"),
            (39900, 26000, "V33", "GND", "100n"),
            (51000, 34800, "V33", "GND", "100n"),
            (40500, 39500, "V33", "GND", "100n"),
            (11800, 26400, "LP", "GND", "10n"),
            (26300, 22900, "ADCIN", "GND", "1n"),
            (37500, 31700, "NRST", "GND", "100n"),
            (37300, 28300, "V33", "GND", "1u"),
        ]
    ):
        passive(d, "C" + str(i + 1), value, x, y, a, b)
    for i, (x, y, a, b, v) in enumerate(
        [
            (18200, 18700, "AIN", "LP", "1k"),
            (23900, 24600, "BUF", "ADCIN", "100"),
            (36200, 41800, "SDA", "V33", "4k7"),
            (33200, 41800, "SCL", "V33", "4k7"),
            (32600, 36000, "ALERT", "V33", "10k"),
            (45100, 20200, "DIN", "IN", "4k7"),
            (41000, 20300, "IN", "GND", "47k"),
            (56400, 20100, "DE", "GND", "10k"),
        ]
    ):
        passive(d, "R" + str(i + 1), v, x, y, a, b)
    d["rules"] = dict(
        fixed=[a["id"] for a in d["parts"] if a["id"].startswith("J")],
        window={
            "U2": [[12000, 15500], [25000, 35000]],
            "U3": [[23000, 16000], [34500, 37500]],
            "U5": [[37000, 24500], [53000, 43500]],
        },
        distance=[
            ["U1", "U2", 8000, 18000],
            ["U1", "C2", 0, 5200],
            ["U3", "C4", 0, 5800],
            ["U5", "C6", 0, 8200],
        ],
        rotation={"U2": [0, 180]},
        exclusion=[[1, [36000, 10000], [3500, 9000]]],
        no_body=[[1, [32000, 10000], [2000, 4000], 0]],
        clearance={"LP": 200, "ADCIN": 200},
        heat={"U1": 170, "U4": 90, "U5": 120},
        attract=[["U2", "C3", 3], ["U5", "C7", 3], ["U3", "C4", 3]],
    )
    return d
