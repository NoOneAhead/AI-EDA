"""Independent drill, copper connectivity, aperture flash, mating and assembly audit."""

from complete_028 import *
from cam_024 import audit as copper
from review_024 import render
import csv, shutil, tempfile
from decimal import Decimal
from collections import Counter


def film(path, mask, top):
    rows = path.read_text().splitlines()
    category = "Soldermask" if mask else "Paste"
    side = "Top" if top else "Bot"
    assert rows[1] == f"%TF.FileFunction,{category},{side}*%" and rows[-1] == "M02*"
    assert rows[2] == "%TF.FilePolarity," + ("Negative" if mask else "Positive") + "*%"
    assert rows[3:6] == ["%FSLAX46Y46*%", "%MOMM*%", "%LPD*%"]
    table = {}
    tool = None
    hits = []
    for line in rows[6:-1]:
        if line == "G01*":
            continue
        m = re.fullmatch(r"%ADD(\d+)([RC]),([.\d]+)(?:X([.\d]+))?\*%", line)
        if m:
            n, kind, w, h = m.groups()
            assert n not in table and (kind == "C") == (h is None)
            table[n] = (kind, int(Decimal(w) * 1000), int(Decimal(h or w) * 1000))
        elif line.startswith("D"):
            tool = table[line[1:-1]]
        else:
            m = re.fullmatch(r"X(-?\d+)Y(-?\d+)D03\*", line)
            assert tool and m and all(int(a) % 1000 == 0 for a in m.groups())
            hits.append((*[int(a) // 1000 for a in m.groups()], *tool))
    return Counter(hits)


def inspect(cam, mount):
    g = read(cam / "physical.json")
    v = copper(cam)
    hits = {}
    for layer in (1, g["layers"]):
        for mask in (True, False):
            name = ("Mask" if mask else "Paste") + str(layer) + ".gbr"
            parsed = film(cam / name, mask, layer == 1)
            add = 100 if mask else 0
            expected = Counter(
                (*at, "C" if r else "R", sz[0] + add, sz[1] + add)
                for _, _, at, l, sz, r, drill in g["pads"]
                if (l == layer or drill) and (mask or not drill)
            )
            assert expected == parsed, (
                name,
                list((expected - parsed).items())[:2],
                list((parsed - expected).items())[:2],
            )
            hits[name] = parsed.total()
    parts = {a[0]: a for a in g["parts"]}
    for name in ["placement", "BOM"]:
        with (cam / (name + ".csv")).open(encoding="utf8", newline="") as f:
            data = list(csv.DictReader(f))
        assert len(data) == len(parts) and {x["Ref"] for x in data} == set(parts)
        for item in data:
            ref, fp, value, loc, deg, face = parts[item["Ref"]]
            if name == "BOM":
                assert (item["Footprint"], item["Value"], item["Qty"]) == (
                    fp,
                    value,
                    "1",
                )
                continue
            assert loc == [int(Decimal(item[k]) * 1000) for k in ["X_mm", "Y_mm"]]
            assert deg == int(item["Angle_ccw"]) and (item["Side"] == "Bottom") == (
                face > 1 or ref in mount
            )
            assert (item["Mount"] == "THT") == any(
                t.startswith(ref + ".") and h > 0 for t, *_, h in g["pads"]
            )
    return dict(
        copper=v,
        flashes=hits,
        placement=len(parts),
        bottom=mount,
        holes=g["mechanical"],
        stack_um=sum(g["dielectric_um"]) + sum(g["copper_um"]),
    )


def released(x, board, req, root):
    d = root / board
    d.mkdir(exist_ok=True, parents=True)
    mount = (
        [r for r in x["boards"][0]["bom"] if r.startswith("CBUS")]
        if board == "power"
        else [z["name"] for z in x["links"]]
    )
    req.update(mounting=dict(tht_bottom=mount), detail=True)
    req["conditions"].update(field=True, flux=True, limit=300000, flux_limit=350000)
    save(d / "thermal-request.json", req)
    (d / "source.board").write_bytes(req["text"].encode())
    tmp = d.parent / "tmp"
    tmp.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp) as td:
        export = Path(td) / "cam"
        r = run(req, export)
        assert (
            r["revision"]
            == read(root / "erc.json")["boards"][int(board == "control")]["revision"]
        )
        a = inspect(export, mount)
        assert r["ir"] == read(export / "physical.json")
        shutil.copytree(export, d / "cam", dirs_exist_ok=True)
    save(d / "verified.json", a["copper"])
    save(d / "readback.json", a)
    save(d / "fields.json", render(d, r["ir"], r["results"][0], r.get("loops", [])))
    save(d / "thermal.json", r)
    print(root, board, a["flashes"], flush=True)
    return r["ir"]


def integrate(d, branch):
    s = read(d / "system.json")
    power = read(end(branch) / "heat-input.json")
    ctrl = read(O / "F/control/thermal-request.json")
    ctrl["text"] = s["boards"][1]["text"]
    a = released(s, "control", ctrl, d)
    b = released(s, "power", power, d)
    assert a["mechanical"] == b["mechanical"]
    mapping = []
    missing = []
    clashes = []
    with (d / "mate.csv").open("w", encoding="utf8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(
            ["connector", "power", "control", "net", "x_um", "y_um", "insertion"]
        )
        for row in s["links"]:
            for pin in row["map"]:
                left = next(t for t in b["pads"] if t[0] == pin["left"])
                right = next(t for t in a["pads"] if t[0] == pin["right"])
                assert left[1:3] == right[1:3] and left[1] == pin["net"]
                w.writerow(
                    [row["name"], pin["left"], pin["right"], pin["net"], *left[2], "+Z"]
                )
                mapping.append(pin)
    # Cylinder and height budgets are declared design studies. They do not infer connector mating length.
    for label, g in [("power", b), ("control", a)]:
        for ref, fp, value, xy, _, _ in g["parts"]:
            ps = [z for z in g["pads"] if z[0].split(".")[0] == ref]
            for p, _ in g["mechanical"]:
                for _, _, [x, y], _, [w, h], _, _ in ps:
                    if (
                        math.hypot(
                            max(abs(x - p[0]) - w / 2, 0), max(abs(y - p[1]) - h / 2, 0)
                        )
                        < 2900
                    ):
                        clashes.append([label, ref, p])
            unknown = bool(re.fullmatch(r"[\d.]+[kumpnR]?|NTC|HDR\d+", value))
            if unknown:
                missing.append([label, ref, value])
    x = dict(
        mated=len(mapping),
        screw_clearance_violations=clashes,
        placeholder_values=missing,
        holes=b["mechanical"],
        stack_um=[sum(g["copper_um"]) + sum(g["dielectric_um"]) for g in [b, a]],
        spacing_mm=s["assembly"]["height_mm"],
        connector_orientation="power facing +Z, control receptacles assembled from underside; XY expressed from above",
        component_height=None,
        risks=[
            "TSW/SSW insertion depth and pin overhang",
            "terminal access and board edge",
            "inline CBUS within overlap footprint",
            "sink keepout, capacitor radial pitch, vertical module clearances",
            "ultra-heavy copper clearance and fine-pitch DFM not approved",
        ],
        status="BLOCKED" if not clashes else "FAIL",
    )
    save(d / "mechanical.json", x)
    save(
        d / "assembly.json",
        dict(
            ports=s["links"],
            installation=s["assembly"],
            phase_study=end(branch).as_posix(),
            conditions=s["requirements"],
            approval=False,
        ),
    )
    with (d / "bom.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["board", "ref", "footprint", "value_or_mpn", "qty", "block"])
        for z, g in zip(s["boards"], [b, a], strict=True):
            for ref, fp, value, *_ in g["parts"]:
                assert value == z["bom"][ref]
                w.writerow(
                    [
                        z["id"],
                        ref,
                        fp,
                        value,
                        1,
                        next(bl["id"] for bl in z["blocks"] if ref in bl["components"]),
                    ]
                )
    return x


if __name__ == "__main__":
    for name in sys.argv[1:]:
        d = O / name
        integrate(d, d / "cases/graph-24-1")
