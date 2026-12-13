"""Independent verifier of STM32 export bundles, never invoked by the solver.
Uses Gerbonara, Shapely/GEOS distance functions and a separate electrical oracle.
Usage: python experiments/verify_stm32.py output/v0.4.0/stm32 [other bundles ...]
"""
import csv
import json
import sys
from collections import Counter
from importlib.metadata import version
from pathlib import Path

from gerbonara import GerberFile, ExcellonFile
from shapely import STRtree, Point, LineString, box


def um(mm):
    return round(1000 * mm)


def rotate(x, y, angle):
    return {0: (x, y), 90: (-y, x), 180: (-x, -y), 270: (y, -x)}[angle]


def lands(ref):
    """Dimensions in um from the drawings cited in docs/stm32.md, independent
    of both the .board reader and the JSON catalog."""
    if ref == "U1":  # ST DS5319 Figure 56
        for side in range(4):
            for i in range(12):
                yield (*rotate(-4250, 2750 - 500*i, side*90),
                       *((1200, 300) if side % 2 == 0 else (300, 1200)), 0)
    elif ref == "U2":  # TI DBV0005A top view
        for x, y in ((-1300, 950), (-1300, 0), (-1300, -950), (1300, -950), (1300, 950)):
            yield x, y, 1100, 600, 0
    elif ref.startswith("J"):
        n = [0, 2, 2, 2, 3, 3, 6, 6][int(ref[1:])]
        for col in range(n):
            for row in (1, -1):
                yield 1270*(2*col-n+1), 1270*row, 1800, 1800, 1020
    else:
        x, w, h = dict(C=(-1000, 900, 1200), R=(-975, 950, 1450), Y=(-2150, 1900, 2600),
                       S=(1700, 800, 1700), D=(-1175, 1250, 1100))[ref[0]]
        yield x, 0, w, h, 0
        yield -x, 0, w, h, 0


def oracle():
    # Pin order follows the top-view packages. Each NC is isolated.
    pins = {
        "U1": """V33 - - - OSC_IN OSC_OUT NRST GND V33 BUTTON A1 A2
                 A3 CS_SRC CLK_SRC SDI MOSI_SRC LED_K B1 BOOT1 B10 B11 GND V33
                 B12 B13 B14 B15 A8 TX RXD A11 A12 SWDIO GND V33
                 SWCLK A15 SWO B4 B5 SCL SDA BOOT0 B8 B9 GND V33""",
        "U2": "VIN GND VIN - V33", "Y1": "OSC_IN OSC_OUT",
        "S1": "NRST GND", "S2": "BUTTON GND", "D1": "GND PWR_LED", "D2": "LED_K USER_LED",
        "J1": "VIN GND VIN GND", "J2": "V33 GND RXD TXD", "J3": "V33 GND SCL SDA",
        "J4": "V33 GND SCK SDO SDI CS", "J5": "V33 GND SWDIO SWCLK NRST SWO",
        "J6": "V33 GND A1 A2 A3 B1 B4 B5 B8 B9 BOOT0 BOOT1",
        "J7": "V33 GND B10 B11 B12 B13 B14 B15 A8 A11 A12 A15"
    }
    caps = "V33 V33 V33 V33 V33 V33 V33 VIN V33 OSC_IN OSC_OUT NRST BUTTON V33 V33".split()
    pins.update({f"C{i}": f"{net} GND" for i, net in enumerate(caps, 1)})
    resistors = ["V33 NRST", "BOOT0 GND", "BOOT1 GND", "V33 BUTTON", "V33 SCL", "V33 SDA",
                 "V33 PWR_LED", "V33 USER_LED", "CLK_SRC SCK", "MOSI_SRC SDO", "CS_SRC CS", "TX TXD"]
    pins.update({f"R{i}": v for i, v in enumerate(resistors, 1)})
    return pins


def check(root):
    with (root / "placement.csv").open(newline="", encoding="utf-8") as fh:
        placed = list(csv.DictReader(fh))
    with (root / "bom.csv").open(newline="", encoding="utf-8") as fh:
        bom = list(csv.DictReader(fh))
    expected = oracle()
    assert set(expected) == {p["Ref"] for p in placed} == {p["Ref"] for p in bom}
    assert len(placed) == len(bom) == 41 and all(row["MPN"] for row in bom)
    films = {f.stem: GerberFile.open(f) for f in sorted(root.glob("*.gbr"))}
    drill = ExcellonFile.open(root / "PTH.drl")
    geo = json.loads((root / "routes.json").read_text(encoding="utf-8"))
    roles = json.loads((root / "erc.json").read_text(encoding="utf-8"))
    assert roles["status"] == "pass" and len(roles["bypass"]) == 9
    names = {p["pin"]: p["net"] for p in roles["pins"]}
    expected_films = {k: Counter() for k in ("F_Cu", "B_Cu", "F_Paste", "F_Mask", "B_Mask")}
    expected_holes = Counter()
    terminals = {}
    for p in placed:
        ref = p["Ref"]
        x0, y0 = [um(float(p[k])) for k in ("X_mm", "Y_mm")]
        rot = int(p["Angle_ccw"])
        for i, ((dx, dy, w, h, hole), net) in enumerate(zip(lands(ref), expected[ref].split(), strict=True), 1):
            pin = f"{ref}.{i}"
            assert names[pin] == (None if net == "-" else net), pin
            assert p["Side"] == "Top" and p["Mount"] == ("THT" if hole else "SMT")
            dx, dy = rotate(dx, dy, rot)
            if rot % 180:
                w, h = h, w
            x, y = x0 + dx, y0 + dy
            terminals[(x, y)] = net if net != "-" else "~" + pin
            for side in ("F", "B") if hole else ("F",):
                expected_films[side+"_Cu"][(x, y, w, h, bool(hole))] += 1
                expected_films[side+"_Mask"][(x, y, w+100, h+100, bool(hole))] += 1
            if hole:
                expected_holes[(x, y, hole)] += 1
            else:
                expected_films["F_Paste"][(x, y, w, h, False)] += 1
    assert len(terminals) == len(names) == 165
    tracks = Counter()
    via_count = 0
    for net, route in geo["routes"].items():
        width = 250 if net in ("VIN", "V33", "GND") else 200
        assert route["width_um"] == width and route["gap_um"] == 200
        for item in route["segments"]:
            tracks[(*item, width)] += 1
        for x, y in route["vias"]:
            for side in ("F_Cu", "B_Cu"):
                expected_films[side][(x, y, 600, 600, True)] += 1
            expected_holes[(x, y, 300)] += 1
            via_count += 1
        if net in ("OSC_IN", "OSC_OUT"):
            assert not route["vias"] and all(s[-1] == 1 for s in route["segments"])
            assert sum(round(((x-u)**2+(y-v)**2)**0.5) for x, y, u, v, _ in route["segments"]) <= 16000
    tracks.update((*s, 2, 200) for s in geo["pour"]["strokes"])
    holes = Counter((um(o.x), um(o.y), um(o.aperture.diameter)) for o in drill.objects)
    assert holes == expected_holes
    outline = films["Edge_Cuts"].objects
    corners = {(0, 0), (0, 56), (64, 56), (64, 0)}
    assert len(outline) == 4 and {(s.x1, s.y1) for s in outline} == {(s.x2, s.y2) for s in outline} == corners

    shapes, layers, radii, flashes, plotted = [], [], [], {}, Counter()
    for layer_name, need in expected_films.items():
        layer = 1 if layer_name.startswith("F") else 2
        got = Counter()
        for o in films[layer_name].objects:
            assert o.polarity_dark
            if hasattr(o, "x1"):
                assert layer_name.endswith("Cu")
                x, y, u, v, w = map(um, (o.x1, o.y1, o.x2, o.y2, o.aperture.diameter))
                plotted[(x, y, u, v, layer, w)] += 1
                shape, rad = LineString([(x, y), (u, v)]), w/2
            else:
                x, y = um(o.x), um(o.y)
                circle = hasattr(o.aperture, "diameter")
                if circle:
                    w = h = um(o.aperture.diameter)
                else:
                    w, h = um(o.aperture.w), um(o.aperture.h)
                got[(x, y, w, h, circle)] += 1
                if not layer_name.endswith("Cu"):
                    continue
                flashes[(x, y, layer)] = len(shapes)
                if circle:
                    shape, rad = Point(x, y), w/2
                else:
                    shape, rad = box(x-w/2, y-h/2, x+w/2, y+h/2), 0
            shapes.append(shape)
            layers.append(layer)
            radii.append(rad)
        assert got == need, (layer_name, got-need, need-got)
    assert tracks == plotted, (tracks-plotted, plotted-tracks)

    # Do not consume any route/net labels here. Round copper is represented
    # by points or line segments with a radius, not polygon approximations.
    tree = STRtree(shapes)
    parents = list(range(len(shapes)))

    def find(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    def join(i, j):
        parents[find(i)] = find(j)

    nearby = []
    for i, shape in enumerate(shapes):
        for j in tree.query(shape, predicate="dwithin", distance=radii[i]+1100):
            if j >= i or layers[i] != layers[j]:
                continue
            distance = shape.distance(shapes[j]) - radii[i] - radii[j]
            if distance <= 1e-7:
                join(i, j)
            elif distance < 200-1e-7:
                nearby.append((i, j, distance))
    for x, y, _ in holes:
        join(flashes[(x, y, 1)], flashes[(x, y, 2)])
    nets, roots = {}, {}
    for (x, y), net in terminals.items():
        idx = find(flashes[(x, y, 1)])
        assert nets.setdefault(net, idx) == idx, ("open", net)
        assert roots.setdefault(idx, net) == net, ("short", net)
    assert all(find(i) in roots for i in range(len(shapes))), "floating copper"
    assert all(find(i) == find(j) for i, j, _ in nearby), "gap below 200um"
    return dict(parts=len(bom), terminals=len(terminals), nets=sum(not n.startswith("~") for n in nets),
                isolated_nc=sum(n.startswith("~") for n in nets), vias=via_count, flashes=len(flashes),
                holes=sum(holes.values()), copper_strokes=sum(plotted.values()), copper_elements=len(shapes),
                connectivity="pass", clearance_200um="pass", mask_paste="pass", profile="pass")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) < 2:
        raise SystemExit("Run with assertions enabled and one or more STM32 bundle paths.")
    print(json.dumps(dict(gerbonara=version("gerbonara"), shapely=version("shapely"),
                          results={Path(p).name: check(Path(p)) for p in sys.argv[1:]}), indent=2))
