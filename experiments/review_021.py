"""Independent drawing oracles and numerical checks. This is an explicit release gate, never run during import."""

import math
import re
from decimal import Decimal
from functools import lru_cache
from tempfile import TemporaryDirectory

from component21 import (
    SRC,
    Path,
    collect,
    contract,
    native,
    read,
    require,
    review_hash,
    save,
)

OUT = Path("output/v0.21.0")


@lru_cache(None)
def land(spec, angle):
    return native("footprint", spec, str(angle))


def check_layers(g, expected, rot=0, drill=0):
    pads = g["pads"]
    require(len(pads) == len(expected) and g["unit"] == "um", "count or unit")
    for num, (pad, origin) in enumerate(zip(pads, expected), 1):
        x, y, w, h = origin
        for i in range(rot // 90):
            x, y, w, h = -y, x, h, w
        require(
            pad["copper"] == [[x, y, w, h]] and pad["number"] == num,
            "pin 1 / pitch / scale / rotation",
        )
        require(
            pad["mask"] == [[x, y, w + 100, h + 100]] and pad["drill"] == drill,
            "mask or drill",
        )
        require(pad["paste"] == ([] if drill else [[x, y, w, h]]), "paste")
        for a in pads[: num - 1]:
            xx, yy, ww, hh = a["mask"][0]
            require(
                max(abs(xx - x) - (ww + w + 100) / 2, abs(yy - y) - (hh + h + 100) / 2)
                >= 75,
                "mask dam",
            )


def pair(x, w, h):
    return [[-x, 0, w, h], [x, 0, w, h]]


def sides(n, x, p, w, h):
    y = p * ((n + 1) // 2 - 1) // 2
    return [[-x, y - j * p, w, h] for j in range((n + 1) // 2)] + [
        [x, -y + j * (2 * p if n == 5 else p), w, h] for j in range(n // 2)
    ]


def verify(t, ref):
    names = ref.get("names", "A B").split()
    require(
        [p["name"] for p in t["pins"]] == names
        and [p["number"] for p in t["pins"]] == list(range(1, len(names) + 1)),
        "top view physical endpoints",
    )
    if "roles" in ref:
        require([p["role"] for p in t["pins"]] == ref["roles"].split(), "pin role")
    if "facts" in ref:
        for k, v in ref["facts"].items():
            require(t["parameters"].get(k) == v, "wrong operating value " + k)
    if t.get("contract"):
        contract(t["contract"], t["devices"])
    for r in [0, 90, 180, 270]:
        check_layers(land(t["geometry"], r), ref["pads"], r, ref.get("drill", 0))
    return dict(
        input=review_hash(t),
        reviewer="independent drawing and equation checks 21.1",
        proof=dict(
            pins=True,
            geometry=ref.get("basis", "project land"),
            contract=bool(t.get("contract")),
            model=False,
            power=t["category"] in ("resistor", "sync", "ldo", "inductor"),
        ),
    )


def engineering():
    # Manually transcribed reference coordinates, independent of Pattern::parse.
    out = {
        "TLV75533PDBVR": dict(
            pads=sides(5, 1300, 950, 1100, 600),
            names="IN GND EN NC OUT",
            basis="DBV project",
        ),
        "LMR51420XDDCR": dict(
            pads=sides(6, 1350, 950, 1100, 600),
            names="GND SW VIN FB EN CB",
            basis="DDC0006A p31",
        ),
        "74437349100": dict(pads=pair(2725, 2950, 3500), basis="WE recommended"),
        "TSW-102-07-G-D": dict(
            pads=[[x, y, 1800, 1800] for x in (-1270, 1270) for y in (1270, -1270)],
            names="P1 P2 P3 P4",
            drill=1020,
        ),
        "C2012X7R1C225K085AB": dict(pads=pair(1000, 900, 1200)),
        "GRM32ER71H475KA88L": dict(pads=pair(1550, 1300, 2800)),
        "GRM31CR71A226KE15L": dict(pads=pair(1550, 1300, 1900)),
    }
    for m in [
        "GRM188R71H104KA93D",
        "GRM188R71E104KA01D",
        "CRCW0603100KFKEA",
        "CRCW060313K7FKEA",
    ]:
        out[m] = dict(pads=pair(750, 800, 950))
    return out


def circuit(group, folder):
    parts = []
    metrics = []
    res = []
    for i, t in enumerate(group):
        m = t["mpn"]
        k = m[8:12]
        a, b, c = re.split("([RKM])", k)
        target = Decimal(a + "." + c) * Decimal(dict(R=1, K=1000, M=1000000)[b])
        n = f"n{i}"
        v = f"V{i}"
        metric = "supply_a:" + v
        parts.extend(
            [
                [v, "V", n, "0", "0.5V", {"supply": True}],
                [f"R{i}", "R", n, "0", t["parameters"]["value"]],
            ]
        )
        metrics.append(metric)
        res.append((m, metric, float(Decimal("0.5") / target)))
    p = folder / "test.circuit"
    save(p, dict(parts=parts, analysis=dict(op="dc", select=metrics)))
    r = native("sim", str(p))
    require(r["status"] == "pass", "DC solve")
    return {m: abs(r["metrics"][k] / a - 1) for m, k, a in res}


def ac_submodel(t, ref, folder):
    p = t["parameters"]
    key = t["category"]
    freq = 100000.0
    stimulus = [["V1", "V", "in", "0", 0, {"ac": 1}]]
    x = ref["facts"]
    if key == "capacitor":
        stimulus.extend(
            [["R1", "R", "in", "out", 1.0], ["C1", "C", "out", "0", p["cap_f"]]]
        )
        gain = 1 / math.hypot(1, 2 * math.pi * freq * x["cap_f"])
    elif key == "inductor":
        stimulus.extend(
            [
                ["R1", "R", "in", "n", p["dcr_ohm"]],
                ["L1", "L", "n", "out", p["l_h"]],
                ["R2", "R", "out", "0", 1000],
            ]
        )
        gain = 1000 / math.hypot(1000 + x["dcr_ohm"], 2 * math.pi * freq * x["l_h"])
    elif key == "amplifier":
        freq = x["gbw_hz"]
        gain = math.sqrt(0.5)
        stimulus.extend(
            [
                ["R1", "R", "in", "out", 1000],
                ["C1", "C", "out", "0", 1 / (2 * math.pi * 1000 * p["gbw_hz"])],
            ]
        )
    else:
        return None
    deck = dict(
        parts=stimulus,
        analysis={
            "op": "ac",
            "in": "in",
            "out": "out",
            "start": freq,
            "stop": freq,
            "points": 1,
        },
    )
    f = folder / (t["mpn"] + ".circuit")
    save(f, deck)
    r = native("sim", str(f))
    require(abs(gain - r["metrics"]["peak"]) < 1e-9, "AC model mismatch")
    return dict(
        mpn=t["mpn"],
        model="ideal unity follower single pole hypothesis"
        if key == "amplifier"
        else "nominal lumped",
        frequency_hz=freq,
        expected=gain,
        actual=r["metrics"]["peak"],
        deck=deck,
    )


def run():
    data = collect()
    review = {}
    refs = engineering()
    for p in sorted(SRC.glob("oracles*.json")):
        refs.update(read(p))
    for m, x in refs.items():
        review[m] = verify(data[m], x)
    rs = [t for t in data.values() if t.get("dataset") == "order_match"]
    errors = {}
    ac = []
    with TemporaryDirectory() as tmp:
        for m, spec in refs.items():
            if not data[m].get("project"):
                continue
            r = ac_submodel(data[m], spec, Path(tmp))
            if r:
                review[m]["proof"]["model"] = r["model"]
                ac.append(r)
        for i in range(0, len(rs), 24):
            errors.update(circuit(rs[i : i + 24], Path(tmp)))
    for t in rs:
        m = t["mpn"]
        size = m[4:8]
        # Body-end termination must still intersect the land at both ends of tolerance.
        ref = pair(
            *{
                "0603": [750, 750, 1000],
                "0805": [975, 950, 1450],
                "1206": [1275, 1050, 1800],
                "1210": [1400, 1100, 2800],
            }[size]
        )
        x, _, w, h = ref[-1]
        for length in (t["dimensions"][0][0], t["dimensions"][0][2]):
            require(
                min(length / 2, x + w / 2) - max(length / 2 - 100, x - w / 2) > 0,
                "no minimum contact",
            )
        require(
            errors[m] < 1e-10
            and t["parameters"]["rated_w"]
            == {"0603": 0.1, "0805": 0.125, "1206": 0.25, "1210": 0.5}[size],
            "D/CRCW standard",
        )
        r = verify(t, dict(pads=ref, basis="Vishay 20035 p11 reflow"))
        r["proof"]["model"] = "0.5 V nominal DC vs decimal order code"
        review[m] = r
    save(SRC / "review.json", review)
    save(OUT / "ac_submodels.json", ac)
    save(
        OUT / "resistor_checks.json",
        dict(
            conditions="0.5 V DC, ideal nominal. Not a corner guarantee.",
            count=len(errors),
            max_relative=max(errors.values()),
            checks=errors,
        ),
    )
    print(len(review), len(errors), max(errors.values()))


if __name__ == "__main__":
    run()
