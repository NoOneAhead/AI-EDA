"""Independent CAM gate for multilayer and signal conditioning fixtures. Requires Gerbonara and Shapely 2."""
import csv
import json
import sys
from collections import Counter
from importlib.metadata import version
from pathlib import Path

from gerbonara import GerberFile, ExcellonFile
from shapely import STRtree, Point, LineString, box
from verify_stm32 import lands, oracle, rotate, um


def f405():
    # Physical numbering in DS8626 fig.13. The regulators each have one isolated NC.
    e = dict(U1="""PE2_SRC PE3_SRC PE4_SRC PE5_SRC PE6 V33 PC13 PC14 PC15 GND
             V33 HSE_IN HSE_OUT NRST PC0_SRC PC1_SRC PC2_SRC PC3_SRC V33 GND
             V33 V33 BUTTON PA1 PA2 PA3 GND V33 CS_SRC SCK_SRC SDI SDO_SRC PC4 PC5 LED_K
             PB1 BOOT1 PE7_SRC PE8_SRC PE9_SRC PE10_SRC PE11 PE12 PE13 PE14 PE15 PB10
             PB11_SRC VC1 V33 PB12_SRC PB13_SRC PB14_SRC PB15 PD8 PD9 PD10 PD11 PD12
             PD13_SRC PD14_SRC PD15_SRC PC6_SRC PC7 PC8 PC9 PA8 TXD_SRC RXD DM DP SWDIO
             VC2 GND V33 SWCLK PA15_SRC PC10_SRC PC11_SRC PC12_SRC PD0 PD1 PD2 PD3 PD4 PD5
             PD6_SRC PD7_SRC SWO PB4_SRC PB5_SRC SCL SDA BOOT0 PB8 PB9 PE0 PE1 GND V33""",
             U2="VBUS GND VBUS - V33", U3="VBUS GND VBUS - VEXT",
             Y1="HSE_IN HSE_OUT", S1="NRST GND", S2="BUTTON GND",
             D1="GND D1_A", D2="LED_K D2_A",
             J1="VBUS GND DM DP", J2="V33 GND RXD TXD", J3="V33 GND SCL SDA",
             J4="V33 GND SCK SDO SDI CS", J5="V33 GND SWDIO SWCLK NRST SWO")
    caps = ("VBUS V33 VBUS VEXT " + "V33 "*8 + "VC1 VC2 V33 V33 HSE_IN HSE_OUT NRST BUTTON "
            "V33 V33 VEXT VEXT VEXT V33 V33").split()
    rs = ["TXD_SRC TXD", "SCK_SRC SCK", "SDO_SRC SDO", "CS_SRC CS", "V33 NRST", "V33 BUTTON",
          "BOOT0 GND", "BOOT1 GND", "V33 SCL", "V33 SDA", "V33 D1_A", "V33 D2_A"]
    headers = ["PE2 PE3 PE4 PE5 PE6 PC13 PC14 PC15 PE0 PE1", "PC0 PC1 PC2 PC3 PA1 PA2 PA3 PC4 PC5 PB1",
               "PE7 PE8 PE9 PE10 PE11 PE12 PE13 PE14 PE15 PB10", "PB11 PB12 PB13 PB14 PB15 PD8 PD9 PD10 PD11 PD12",
               "PD13 PD14 PD15 PC6 PC7 PC8 PC9 PA8 BOOT0 BOOT1", "PA15 PC10 PC11 PC12 PD0 PD1 PD2 PD3 PD4 PD5",
               "PD6 PD7 PB4 PB5 PB8 PB9 V33 GND V33 GND"]
    for i, group in enumerate(headers, 6):
        rs.extend(f"{net}_SRC {net}" for net in group.split()[:4])
        e[f"J{i}"] = ("VEXT" if 8 <= i <= 10 else "V33") + " GND " + group
    e.update({f"C{i}": f"{net} GND" for i, net in enumerate(caps, 1)})
    e.update({f"R{i}": v for i, v in enumerate(rs, 1)})
    return e


def analog_netlist():
    # Independently transcribed signal chain, in physical pin order.
    return dict(J1="VIN GND VIN GND", J2="SENSOR GND - GND", J3="ADC GND REF GND V33 GND",
                U1="VIN GND VIN - V33", U2="REF REF MID GND REF INV FILTER V33",
                D1="GND V33 CLAMP", R1="V33 MID", R2="MID GND", R3="SENSOR CLAMP",
                R4="CLAMP INV", R5="INV FILTER", R6="FILTER ADC", C1="VIN GND",
                C2="V33 GND", C3="V33 GND", C4="MID GND", C5="CLAMP GND",
                C6="INV FILTER", C7="ADC GND")


def pads(ref, high, analog=False):
    if analog:
        if ref == "U2":  # TI D0008A
            for side in (-1, 1):
                for i in range(4):
                    yield 2700*side, (1270*i-1905)*side, 1550, 600, 0
        elif ref == "D1":  # onsemi case 318 style 11
            for x, y in ((-975, 950), (-975, -950), (975, 0)):
                yield x, y, 950, 560, 0
        else:
            yield from lands({"U1": "U2", "J3": "J4"}.get(ref, ref))
        return
    if high and ref == "U1":  # DS8626 fig.78
        for side in range(4):
            for i in range(25):
                yield (*rotate(-7750, 6000 - 500*i, side*90),
                       *((1200, 300) if side % 2 == 0 else (300, 1200)), 0)
    else:
        yield from lands("U2" if ref == "U3" else "J6" if ref[0] == "J" and int(ref[1:]) > 6 else ref)


def terminals(root, high, coupon, analog=False, distribution=False):
    if coupon:
        for i, (x, y, net) in enumerate([(1, 10, "H"), (19, 10, "H"), (10, 19, "V"), (10, 1, "V"),
                                         (4, 6, "GND"), (4, 4, "PWR"), (16, 16, "GND"), (16, 14, "PWR")]):
            d = 1200 if i < 4 else 1400
            yield x*1000, y*1000, d, d, 0 if i < 4 else 800, True, net
        return
    with (root / "placement.csv").open(encoding="utf-8", newline="") as f:
        placed = list(csv.DictReader(f))
    with (root / "bom.csv").open(encoding="utf-8", newline="") as f:
        bom = list(csv.DictReader(f))
    expected = analog_netlist() if analog else f405() if high else oracle()
    if distribution:
        expected = dict(J1="BUS GND BUS GND", J2="BUS GND BUS GND", C1="BUS GND",
                        **{f"R{i}":"BUS GND" for i in range(1,7)})
    assert len(placed) == len(bom) == len(expected) and all(p["MPN"] for p in bom)
    assert set(expected) == {p["Ref"] for p in placed} == {p["Ref"] for p in bom}
    erc = json.loads((root / "erc.json").read_bytes())
    assert erc["status"] == "pass" and len(erc["bypass"]) == (0 if distribution else 3 if analog else 16 if high else 9)
    roles = {p["pin"]: p["net"] for p in erc["pins"]}
    for p in placed:
        ref, angle = p["Ref"], int(p["Angle_ccw"])
        for i, ((x, y, w, h, hole), net) in enumerate(zip(pads(ref, high, analog), expected[ref].split(), strict=True), 1):
            pin = f"{ref}.{i}"
            assert roles.pop(pin) == (None if net == "-" else net), pin
            assert p["Side"] == "Top" and p["Mount"] == ("THT" if hole else "SMT")
            dx, dy = rotate(x, y, angle)
            if angle % 180:
                w, h = h, w
            yield (um(float(p["X_mm"])) + dx, um(float(p["Y_mm"])) + dy, w, h, hole, bool(hole),
                   net if net != "-" else "~" + pin)
    assert not roles


def check(root, key=None, *, supplied=None):
    key = key or root.name
    if key == 'f405-clock':
        key = 'f405'
    distribution = key in ("distribution","distribution-best")
    if key == "stm32-pullups":
        key="stm32"
    if key == "f405-sync":
        key="f405"
    analog = key == "conditioner"
    n = supplied["layers"] if supplied else 4 if distribution else {"conditioner": 2, "stm32": 2, "stm32-4": 4, "f405": 6, "coupon6": 6, "coupon8": 8}[key]
    high, coupon = key == "f405", key.startswith("coupon")
    size = supplied["size"] if supplied else (42, 30) if distribution else (46, 36) if analog else (20, 20) if coupon else (98, 86) if high else (64, 56)
    stack = json.loads((root / "stackup.json").read_bytes())
    assert [c["id"] for c in stack["layers"]] == list(range(1, n+1))
    assert stack["via"]["first"] == 1 and stack["via"]["last"] == n and stack["via"]["kind"] == "through"
    filenames = ["F_Cu", *(f"In{i}_Cu" for i in range(1, n-1)), "B_Cu"]
    films = {p.stem: GerberFile.open(p) for p in sorted(root.glob("*.gbr"))}
    assert set(films) == set(filenames + ["F_Paste", "F_Mask", "B_Mask", "F_Silk", "Edge_Cuts"])
    for i, name in enumerate(filenames, 1):
        side = "Top" if i == 1 else "Bot" if i == n else "Inr"
        assert f"FileFunction,Copper,L{i},{side}*" in (root / (name+".gbr")).read_text()
    holes = Counter((um(o.x), um(o.y), um(o.aperture.diameter))
                    for o in ExcellonFile.open(root / "PTH.drl").objects)
    expected = {k: Counter() for k in films}
    expected_holes, tracks = Counter(), Counter()
    labels = {}
    pads_to_check = supplied["pads"] if supplied else terminals(root, high, coupon, analog, distribution)
    for x, y, w, h, hole, circle, net in pads_to_check:
        assert (x, y) not in labels
        labels[x, y] = net
        for layer in filenames if hole else filenames[:1]:
            expected[layer][x, y, w, h, circle] += 1
        for mask in ("F_Mask", "B_Mask") if hole else ("F_Mask",):
            expected[mask][x, y, w+100, h+100, circle] += 1
        if hole:
            expected_holes[x, y, hole] += 1
        elif not circle:
            expected["F_Paste"][x, y, w, h, False] += 1
    assert len(labels) == (len(pads_to_check) if supplied else 22 if distribution else 56 if analog else 8 if coupon else 362 if high else 165)
    vias = 0
    art = json.loads((root / "routes.json").read_bytes())
    # Optional explicit rules from a separately validated input contract.
    # Historical fixed decks and defaults keep their original dimensions.
    rules = supplied.get("signal_and_gap_um") if supplied else None
    if rules is not None:
        assert not coupon and not distribution and len(rules) == 2
        assert all(type(v) is int and v > 0 for v in rules)
    for net, route in art["routes"].items():
        if rules is not None:
            assert route["gap_um"] == rules[1]
        for item, width in zip(route["segments"], route["widths_um"], strict=True):
            min_width = 250 if net in ("VIN", "V33", "GND", "VEXT", "VBUS", "VC1", "VC2") and not coupon else 200
            if supplied and net in supplied["rail_nets"]:
                min_width = supplied["power_width_um"]
            elif rules is not None:
                min_width = rules[0]
            if distribution:
                min_width = 200 if net=="GND" else 250
                if net=="BUS" and key=="distribution-best":
                    import re
                    stmt=re.search(r"class rail power width=([0-9.]+)mm", (root/"source.board").read_text(encoding="utf8"))
                    min_width=um(float(stmt.group(1)))
                    assert min_width>=250
            assert width == max(min_width, 240 if coupon and item[-1] == n-2 else 0), (net, width)
            tracks[(*item, width)] += 1
        for x, y in route["vias"]:
            for name in filenames:
                expected[name][x, y, 600, 600, True] += 1
            expected_holes[x, y, 300] += 1
            vias += 1
    for zone in art.get("zones", []):
        for x, y, u, v in zone["rects"]:
            assert min(u-x, v-y) >= zone["neck_um"]
            expected[filenames[zone["layer"]-1]][(x+u)//2, (y+v)//2, u-x, v-y, False] += 1
    if "pour" in art:
        tracks.update((*s, n, 200) for s in art["pour"]["strokes"])
    assert holes == expected_holes and all(v == 1 for v in holes.values())
    outline = films["Edge_Cuts"].objects
    corners = {(0, 0), (0, size[1]), size, (size[0], 0)}
    assert len(outline) == 4 and {(s.x1, s.y1) for s in outline} == {(s.x2, s.y2) for s in outline} == corners
    assert all((s.x1 == s.x2) != (s.y1 == s.y2) for s in outline)

    shapes, radii, levels, flashes, drawn = [], [], [], {}, Counter()
    mask_art = []
    for name in filenames + ["F_Mask", "B_Mask", "F_Paste"]:
        layer = filenames.index(name)+1 if name in filenames else 0
        got = Counter()
        for o in films[name].objects:
            assert o.polarity_dark
            if hasattr(o, "x1"):
                assert layer
                x, y, u, v, w = map(um, (o.x1, o.y1, o.x2, o.y2, o.aperture.diameter))
                drawn[x, y, u, v, layer, w] += 1
                shape, rad = LineString([(x, y), (u, v)]), w/2
            else:
                x, y = um(o.x), um(o.y)
                circle = hasattr(o.aperture, "diameter")
                if circle:
                    w = h = um(o.aperture.diameter)
                else:
                    w, h = um(o.aperture.w), um(o.aperture.h)
                got[x, y, w, h, circle] += 1
                shape, rad = ((Point(x, y), w/2) if circle else (box(x-w/2, y-h/2, x+w/2, y+h/2), 0))
                if name == "F_Mask":
                    mask_art.append((shape, rad))
                if not layer:
                    continue
                if layer == 1 and (x, y) in labels or circle:
                    flashes[x, y, layer] = len(shapes)
            x0, y0, x1, y1 = shape.bounds
            assert min(x0, y0, size[0]*1000-x1, size[1]*1000-y1) >= 400 + rad - 1e-7
            shapes.append(shape)
            levels.append(layer)
            radii.append(rad)
        assert got == expected[name], (name, len(got-expected[name]), len(expected[name]-got))
    assert tracks == drawn
    mt = STRtree([s for s, _ in mask_art])
    for o in films["F_Silk"].objects:
        assert o.polarity_dark
        line = LineString([(um(o.x1), um(o.y1)), (um(o.x2), um(o.y2))])
        w = um(o.aperture.diameter)
        for i in mt.query(line, predicate="dwithin", distance=1500):
            assert line.distance(mask_art[i][0]) > mask_art[i][1] + w/2

    # Determine electrical nets solely by contact of actual film shapes, joining
    # layers only at independently decoded PTH coordinates. No design net labels.
    parent = list(range(len(shapes)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(i, j):
        parent[find(i)] = find(j)

    nearby = []
    for layer in range(1, n+1):
        ids = [i for i, k in enumerate(levels) if k == layer]
        tree = STRtree([shapes[i] for i in ids])
        for i in ids:
            for k in tree.query(shapes[i], predicate="dwithin", distance=radii[i]+1150):
                j = ids[k]
                if j >= i:
                    continue
                d = shapes[i].distance(shapes[j]) - radii[i] - radii[j]
                if d <= 1e-7:
                    join(i, j)
                elif d < (rules[1] if rules else 250 if coupon and layer == n-2 else 200) - 1e-7:
                    nearby.append((i, j))
    for x, y, _ in holes:
        for layer in range(2, n+1):
            join(flashes[x, y, 1], flashes[x, y, layer])
    nets, roots = {}, {}
    for (x, y), net in labels.items():
        idx = find(flashes[x, y, 1])
        assert nets.setdefault(net, idx) == idx, ("open", net)
        assert roots.setdefault(idx, net) == net, ("short", net)
    assert all(find(i) in roots for i in range(len(shapes))), "floating copper"
    assert all(find(i) == find(j) for i, j in nearby), "insufficient clearance"
    return dict(layers=n, terminals=len(labels), nets=sum(not x.startswith("~") for x in nets), holes=sum(holes.values()),
                vias=vias, copper_objects=len(shapes), copper_strokes=sum(drawn.values()), silk=len(films["F_Silk"].objects),
                connectivity="pass", geometry="pass", mask_paste="pass", outline="pass", silk_vs_mask="pass")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) < 2:
        raise SystemExit("python experiments/verify_050.py output/v0.5.0/{stm32,stm32-4,f405,coupon6,coupon8}")
    print(json.dumps(dict(gerbonara=version("gerbonara"), shapely=version("shapely"),
                          results={Path(p).name: check(Path(p)) for p in sys.argv[1:]}), indent=2))
