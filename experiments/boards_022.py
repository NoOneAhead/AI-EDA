"""Fixed functional netlists. Probe locations and all routes are decided in Rust."""

from library_022 import ST, TI, QFN, database, land, pkg, write
from pathlib import Path

EX = Path("examples/hdi")


def stack(proc, n, names):
    cu = [18] * n
    iso = [80] + [max(80, 1000 // (n - 3))] * (n - 3) + [80]
    return [proc, cu, iso, {str(i + 2): s for i, s in enumerate(names)}]


def board(x, y, n, names, hdi=True):
    proc, cu, iso, planes = stack("HDI1" if hdi else "ML", n, names)
    return dict(
        size=[x, y],
        grid=50 if hdi else 100,
        line=80 if hdi else 120,
        gap=80 if hdi else 90,
        process=proc,
        copper=cu,
        dielectric=iso,
        planes=planes,
        ground="GND",
        parts=[],
        probes=[],
        pairs=[],
        npth=[[[1500, 1500], 1500], [[x - 1500, y - 1500], 1500]],
        strategy="center",
    )


def part(d, ref, mpn, x, y, bind, package=None, rot=0, bottom=False):
    a = dict(id=ref, mpn=mpn, at=[x, y], bind=bind, rot=rot, bottom=bottom)
    if package:
        a.update(package=package)
    d["parts"].append(a)


def passive(d, ref, val, x, y, a, b, rot=0, bottom=False):
    fp = pkg(
        "chip",
        1700,
        900,
        950,
        {"a": land(800, 900, 100, 40)},
        [
            [str(i + 1), "terminal", "passive", [p, 0], "a"]
            for i, p in enumerate([-800, 800])
        ],
        dict(scope="Generic 0603 engineering lands, BOM selection pending"),
    )
    part(d, ref, "0603_" + val, x, y, {"1": a, "2": b}, fp, rot, bottom)


def source(d, x, y, names):
    # Mate with a 1.27 mm spring contact fixture.
    fp = pkg(
        "connector",
        len(names) * 1270,
        2200,
        500,
        {"a": dict(land(800, 2000, 100, 100), paste_offsets=[])},
        [
            [str(i + 1), s, "source", [(2 * i + 1 - len(names)) * 635, 0], "a"]
            for i, s in enumerate(names)
        ],
        dict(scope="Bare fixture contacts, 1.27 pitch, no mounted plug"),
    )
    part(d, "J1", "FIXTURE_127", x, y, {str(i + 1): s for i, s in enumerate(names)}, fp)


def mcu():
    d = board(32000, 32000, 8, ["GND", "V33"], False)
    pins = {}
    for k, name, r, _, _ in database()[ST]["sites"]:
        if r == "nc":
            continue
        pins[k] = dict(ground="GND", power="V33").get(r, name)
        if r == "signal":
            d["probes"].append(name)
    part(d, "U1", ST, 16000, 16000, pins)
    d["pairs"] = [["PA11", "PA12", 1500]]
    source(d, 16000, 2500, ["GND", "V33"])
    for i, (x, y, r) in enumerate(
        [
            (12100, 22600, 0),
            (14800, 22600, 0),
            (17600, 22600, 0),
            (20300, 22600, 0),
            (22400, 16300, 90),
            (9600, 11400, 90),
            (9600, 14200, 90),
            (12000, 9500, 0),
            (15500, 9500, 0),
        ]
    ):
        passive(
            d,
            f"C{i + 1}",
            "4u7" if i == 8 else "1u" if i == 7 else "100n",
            x,
            y,
            "V33",
            "GND",
            r,
        )
    passive(d, "R1", "10k", 9200, 17300, "NRST", "V33", 90)
    passive(d, "C10", "100n", 7700, 17300, "NRST", "GND", 90)
    passive(d, "R2", "10k", 16000, 24800, "BOOT0", "GND")
    passive(d, "R3", "10k", 16500, 7200, "PB2", "GND")
    return d


def expander(mixed):
    d = board(
        34000 if mixed else 21000,
        22000,
        6,
        ["GND", "V33", "V18"] if mixed else ["GND", "V33"],
    )
    d["planes"] = {str(int(layer) + 1): net for layer, net in d["planes"].items()}
    for i, x in enumerate([9600, 23600] if mixed else [9600]):
        pins = {}
        for k, name, r, _, _ in database()[QFN if i else TI]["sites"]:
            if r == "missing":
                continue
            if r == "power":
                net = "V18" if mixed and name == "VCCP" else "V33"
            elif r == "ground" or name == "ADDR":
                net = "V33" if i and name == "ADDR" else "GND"
            elif name in ["SCL", "SDA", "RESET"]:
                net = name
            else:
                net = f"U{i + 1}_" + name
            pins[k] = net
            if net not in d["planes"].values() and net not in d["probes"]:
                d["probes"].append(net)
        part(d, f"U{i + 1}", QFN if i else TI, x, 11400, pins)
        passive(d, f"C{i * 2 + 1}", "100n", x - 1400, 15000, "V33", "GND")
        passive(
            d,
            f"C{i * 2 + 2}",
            "100n",
            x + 1400,
            15000,
            "V18" if mixed else "V33",
            "GND",
        )
        passive(d, f"R{4 + i}", "10k", x, 7500, f"U{i + 1}_INT", "V33")
    for i, k in enumerate(["SCL", "SDA", "RESET"]):
        passive(
            d, f"R{i + 1}", "10k" if i == 2 else "4k7", 4600, 13500 - 1800 * i, k, "V33"
        )
    source(d, 14000, 2500, list(d["planes"].values()))
    if mixed:
        # Floating differential measurement input, centre-referenced resistive divider.
        fp = pkg(
            "connector",
            6000,
            3000,
            3000,
            {"a": land(900, 1800, 100, 60)},
            [
                [str(i + 1), s, "passive", [x, 0], "a"]
                for i, (x, s) in enumerate(zip([-2000, 0, 2000], ["D+", "GND", "D-"]))
            ],
            dict(
                scope="2 mm 3-position differential fixture connector, engineering lands"
            ),
        )
        part(d, "J2", "DIFF_2MM", 28200, 4000, {"1": "D+", "2": "GND", "3": "D-"}, fp)
        passive(d, "R6", "100R", 28200, 6900, "D+", "D-")
        passive(d, "R7", "10k", 26000, 7600, "D+", "GND", 90)
        passive(d, "R8", "10k", 30400, 7600, "D-", "GND", 90)
        d["pairs"] = [["D+", "D-", 1500]]
    return d


if __name__ == "__main__":
    for key, d in [("A", mcu()), ("B", expander(False)), ("C", expander(True))]:
        write(EX / (key + ".json"), dict(op="solve", board=d))
