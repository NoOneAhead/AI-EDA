"""Independent wiring/assembly audit of a discrete, non-PoE copper port."""

from hashlib import sha256
from math import dist

from ether_parts_040 import check, read

DIGEST = "e98d6c67c44596af17addded08a9861d02945ee5091996f887e19fee55b1fb19"
JACK = "GTVX-SMT-N-88-50TR"
MAGNET = "HX1198NL"
RES = "TNPW040275R0BEED"
CAP = "C1206C102KGRACTU"
DEVICES = {JACK, MAGNET, RES, CAP}


def selected(bom):
    offered = bool(DEVICES & set(bom.values()))
    check(offered == ("TETH" in bom) == (bom.get("JETH") == JACK), "incomplete isolation stage")
    return offered


def catalog(lib, src, items):
    installed = selected(src["schematic"]["bom"])
    card = src["review"].get("line_interface")
    check(installed == (card is not None), "unbound isolation stage")
    if not installed:
        return
    path = lib / "ether/isolated.json"
    data = read(path, True)
    records = data["parts"]
    check(
        sha256(path.read_bytes()).hexdigest() == DIGEST
        and data["schema"] == "EthernetFrontEnd/1"
        and set(records) == DEVICES
        and not items.keys() & DEVICES
        and card == dict(data["interfaces"], sha256=DIGEST),
        "discrete Ethernet provenance",
    )
    # Physical pin order is derived from the female contact view and opposite
    # ends of each dotted winding. Housing hold-downs have no assigned net.
    check(
        records[JACK]["pads_um"]
        == [[1270 * i - 4445, 9000, 600, 3400] for i in range(8)]
        + [[u, -8800, 3100, 3000] for u in (-3100, 3100)],
        "vertical contact order",
    )
    check(
        records[MAGNET]["pads_um"]
        == [[s * (i * 1270 - 4445), -s * 4255, 762, 1652] for s in (1, -1) for i in range(8)]
        and records[MAGNET]["functions"]
        == "TD+ TCT TD- NC NC RD+ RCT RD- RX- CMT_R RX+ NC NC TX- CMT_T TX+".split(),
        "magnetic pin order",
    )
    check(
        all(not records[x].get("npth_um") and not records[x].get("pth_um") for x in records)
        and records[MAGNET]["parameters"]["turns"] == [1, 1]
        and records[CAP]["limits"]["rated_v_dc"] == 2000
        and records[CAP]["parameters"]["c_f"] == 1e-9
        and records[RES]["parameters"]["r_ohm"] == 75,
        "line isolation components",
    )
    items.update(records)


def circuit(s, order):
    bom = s["bom"]
    check(
        bom["TETH"] == MAGNET
        and bom["JCH"] == bom["JTERM"]
        and all(bom.get("RCB" + str(i)) == RES for i in range(1, 5))
        and all(bom.get("CCB" + str(i)) == CAP for i in (1, 2)),
        "Ethernet materials",
    )
    order("JETH", "MT_P MT_N MR_P SP45 SP45 MR_N SP78 SP78 - -")
    order("TETH", "RX_P E33 RX_N - - TX_P E33 TX_N MR_N RCM MR_P - - MT_N TCM MT_P")
    order("JCH", "CHASSIS CHASSIS")
    for i, pin in enumerate(("TCM BCM", "RCM BCM", "SP45 BSP", "SP78 BSP"), 1):
        order("RCB" + str(i), pin)
    order("CCB1", "BCM CHASSIS")
    order("CCB2", "BSP CHASSIS")
    check(
        set(s["nets"]["CHASSIS"]) == {"CCB1.2", "CCB2.2", "JCH.1", "JCH.2"} and "SHIELD" not in s["nets"],
        "chassis isolation",
    )
    # No connection through an unused winding site or any external bypass.
    line = {"TETH.9", "TETH.10", "TETH.11", "TETH.14", "TETH.15", "TETH.16"}
    expected = (
        line
        | {f"JETH.{i}" for i in range(1, 9)}
        | {f"{p}.{i}" for i in (1, 2) for p in ("RCB1", "RCB2", "RCB3", "RCB4", "CCB1", "CCB2", "JCH")}
    )
    nets = ("MT_P", "MT_N", "MR_P", "MR_N", "TCM", "RCM", "SP45", "SP78", "BCM", "BSP", "CHASSIS")
    check({p for n in nets for p in s["nets"][n]} == expected, "cable isolation boundary")


def board(b, sites):
    check(
        not b.get("mounts") and not b.get("npth") and set(b["overhang"]) == {"JUSB"},
        "unexpected mixed mounting hole",
    )
    pairs = b["coupled"]
    check(len(pairs) == 5, "Ethernet pair census")
    for c, (name, src, dst, vias) in zip(
        pairs[1:],
        (
            ("TX", "UPHY.21 UPHY.20", "TETH.6 TETH.8", 2),
            ("RX", "UPHY.23 UPHY.22", "TETH.1 TETH.3", 2),
            ("MT", "TETH.16 TETH.14", "JETH.1 JETH.2", 0),
            ("MR", "TETH.11 TETH.9", "JETH.3 JETH.6", 0),
        ),
        strict=True,
    ):
        check(
            c["nets"] == [name + "_P", name + "_N"]
            and c["pins"] == [src.split(), dst.split()]
            and c["transitions"] == vias
            and c["pitch"] == 300
            and c["stitch"] <= 2400
            and c["max_stub_um"] <= 4000
            and c["free"] <= 10000
            and c["skew"] <= 500,
            "line pair policy",
        )
    if "at" in sites["UPHY"]:
        center = sites["TETH"]["at"]
        check(
            12700 <= dist(center, sites["JETH"]["at"]) <= 19050
            and 25400 <= dist(center, sites["UPHY"]["at"]) <= 76200,
            "magnetics placement",
        )
