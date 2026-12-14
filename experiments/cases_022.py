"""Each physical site is one assertion over all eight transforms. CAM mutations reseal hashes."""

from run_022 import EX, OUT22, invoke, read, sha, write, EXE
from library_022 import database
from cam_022 import normalize, oracle, trans, verify
from pathlib import Path
from copy import deepcopy
from tempfile import TemporaryDirectory
import re
import shutil

rows = []


def test(k, expected, actual):
    rows.append(dict(id=k, expected=expected, actual=actual, ok=actual == expected))
    if expected != actual:
        print("FAILED", k, actual, expected)


def query(q):
    return invoke(q)[0]


def arrays():
    for k in "ABE":
        part = read(EX / (k + ".json"))["board"]["parts"][0]
        ref = oracle(part["mpn"])
        runs = []
        for bottom in [False, True]:
            for rot in range(0, 360, 90):
                p = dict(part, rot=rot, bottom=bottom, at=[7700, 10400])
                result = query(dict(op="map", part=p))
                assert isinstance(result, list), result
                m = {pin["id"].split(".")[1]: pin for pin in result}
                test(
                    f"site-set-{k}-{bottom}-{rot}",
                    True,
                    len(result) == len(ref) and set(m) == set(ref),
                )
                runs.append((p, m))
        for key, (x, y, s) in ref.items():

            def valid(p, pin):
                expected = trans(p, x, y)
                return (
                    tuple(pin["at"]) == expected
                    and pin["l"] == (4 if p["bottom"] else 1)
                    and (
                        (pin["role"] == "missing" and pin["land"] is None)
                        if s == "-"
                        else (
                            normalize(pin["name"]) == normalize(s)
                            and pin["land"] is not None
                        )
                    )
                )

            test(f"{k}-{key}-eight-poses", True, all(valid(p, m[key]) for p, m in runs))
        for rot in [1, -90, 45, 360]:
            test(
                f"{k}-rotation-{rot}",
                "error",
                query(dict(op="map", part=dict(part, rot=rot))).get("status"),
            )
        for label in [
            "absent",
            "unknown",
            "duplicate",
            "nonquarter",
            "shadow",
            "overlap",
            "offboard",
            "wrong_rail",
            "low_height",
            "undeclared",
        ]:
            d = read(EX / (k + ".json"))["board"]
            p = d["parts"][0]
            if label == "absent":
                p["bind"].pop(next(iter(p["bind"])))
            if label == "unknown":
                p["bind"]["ZZ999"] = "GND"
            if label == "duplicate":
                d["parts"][1]["id"] = p["id"]
            if label == "nonquarter":
                p["rot"] = 30
            if label == "shadow":
                p["package"] = database()[p["mpn"]]
            if label == "overlap":
                d["parts"][1]["at"] = p["at"]
            if label == "offboard":
                p["at"] = [100, 50]
            if label == "wrong_rail":
                pin = next(
                    row[0] for row in database()[p["mpn"]]["sites"] if row[2] == "power"
                )
                p["bind"][pin] = "GND"
            if label == "low_height":
                d["max_height"] = 20
            if label == "undeclared":
                d["probes"].append("PHANTOM")
            test(
                f"{k}-{label}",
                "error",
                query(dict(op="check", board=d, routes=[])).get("status"),
            )
    for k, key in [("B", "B2"), ("A", "F8")]:
        d = read(EX / (k + ".json"))["board"]
        d["parts"][0]["bind"][key] = "GND"
        test(
            f"forbidden-{key}",
            "error",
            query(dict(op="check", board=d, routes=[])).get("status"),
        )


def process():
    d = read(EX / "E.json")["board"]
    laser = dict(
        at=[5000, 5000],
        first=1,
        last=2,
        tool=100,
        finished=70,
        plate=15,
        land=250,
        anti=460,
        drill="laser",
        filled=True,
        capped=True,
        vip=True,
    )
    pth = dict(
        at=[5000, 5000],
        first=1,
        last=4,
        tool=240,
        finished=200,
        plate=20,
        land=400,
        anti=600,
        drill="through",
    )

    def model(v, board=d):
        return query(dict(op="process", via=v, board=board))

    for v in [laser, pth]:
        t = v["drill"]
        for i, (a, z) in enumerate(
            [
                (1, 2),
                (2, 3),
                (3, 4),
                (1, 3),
                (1, 4),
                (2, 4),
                (1, 1),
                (2, 1),
                (0, 1),
                (1, 5),
            ]
        ):
            ok = ((a, z) in [(1, 2), (3, 4)]) if t == "laser" else (a, z) == (1, 4)
            test(f"{t}-span-{i}", ok, "depth_um" in model(dict(v, first=a, last=z)))
        for i, chg in enumerate(
            [
                dict(plate=5),
                dict(plate=22),
                dict(tool=99),
                dict(finished=0),
                dict(anti=300),
                dict(land=102),
                dict(nfp=[1]),
                dict(nfp=[v["last"]]),
                dict(backdrill=2),
                dict(filled=False, capped=True),
                dict(vip=True, capped=False),
                dict(drill="unknown"),
            ]
        ):
            test(f"{t}-illegal-{i}", "error", model(dict(v, **chg)).get("status"))
        depth = sum(d["copper"][: v["last"]]) + sum(d["dielectric"][: v["last"] - 1])
        test(t + "-depth", depth, model(v)["depth_um"])
        expected = (
            1.724e-8
            * depth
            * 1e-6
            / (
                3.141592653589793
                * ((v["tool"] / 2) ** 2 - (v["finished"] / 2) ** 2)
                * 1e-12
            )
        )
        test(t + "-rho", True, abs(expected - model(v)["wall_mohm_20c"] / 1000) < 1e-12)
    test(
        "buried",
        1036,
        model(dict(pth, first=2, last=3, drill="buried")).get("depth_um"),
    )
    test("nfp through", True, "depth_um" in model(dict(pth, nfp=[2, 3])))
    for h in [40, 80, 85, 86, 90, 100]:
        test(
            "aspect-" + str(h),
            h <= 85,
            "depth_um" in model(laser, dict(d, dielectric=[h, 1000, 80])),
        )
    normal = dict(d, process="ML", line=100, gap=100)
    test("ordinary laser", "error", model(laser, normal).get("status"))
    test("ordinary through", True, "depth_um" in model(pth, normal))
    for w, g, expected in [
        (150, 150, 0),
        (100, 100, 1),
        (200, 100, 1),
        (201, 100, 0),
        (80, 80, 2),
        (40, 50, 3),
    ]:
        test(
            f"lanes-{w}-{g}",
            expected,
            query(dict(op="capacity", um=[800, 400, w, g]))["lanes"],
        )


def cams():
    for k in "ABCE":
        p = OUT22 / k
        r = read(p / "result.json")
        d = r["board"]
        test(
            k + "-connect",
            [],
            query(dict(op="check", board=d, routes=r["routes"]))["open"],
        )
        test(k + "-heat", True, abs(r["field"]["heat_balance_w"]) < 1e-6)
        test(
            k + "-cam",
            True,
            verify(p / "cam", d, r["routes"]) == read(p / "verified.json"),
        )
        test(k + "-escapes", r["balls"], r["escaped_confirmed"])
        for op in [
            "missing",
            "tool",
            "swap",
            "mirror",
            "ground",
            "film",
            "outline",
            "mask",
            "pnP",
            "short",
            "drill-table",
        ] + (["span", "blind-as-through"] if r["laser"] else []):
            with TemporaryDirectory() as td:
                root = Path(td) / "mutant"
                shutil.copytree(p / "cam", root)
                f = next(root.glob("LASER*.drl" if r["laser"] else "PTH*.drl"))
                cu = root / "L1.gbr"
                if op == "missing":
                    f.unlink()
                elif op == "tool":
                    f.write_text(re.sub(r"C0\.\d+", "C0.800", f.read_text(), count=1))
                elif op == "span":
                    f.rename(root / "LASER_L2-L3.drl")
                elif op == "blind-as-through":
                    g = next(root.glob("PTH*.drl"))
                    lines = f.read_text().splitlines()
                    # Merge laser coordinates as a through tool without losing the original PTHs.
                    g.write_text(
                        g.read_text()
                        .replace("%\n", "T98C0.100\n%\n")
                        .replace(
                            "M30",
                            "T98\n"
                            + "\n".join(s for s in lines if s.startswith("X"))
                            + "\nM30",
                        )
                    )
                    f.unlink()
                elif op == "swap":
                    g = root / "L2.gbr"
                    a, b = g.read_bytes(), cu.read_bytes()
                    cu.write_bytes(a)
                    g.write_bytes(b)
                elif op == "mirror":
                    center = d["parts"][0]["at"][0] * 1000
                    cu.write_text(
                        re.sub(
                            r"X(\d+)Y(\d+)D03",
                            lambda m: f"X{2 * center - int(m[1])}Y{m[2]}D03",
                            cu.read_text(),
                        )
                    )
                elif op == "ground":
                    x, y = next(
                        z["at"]
                        for z in r["pins"]
                        if z["array"] and z["role"] == "ground"
                    )
                    s = f"X{x * 1000}Y{y * 1000}D03*"
                    assert s in cu.read_text()
                    cu.write_text(cu.read_text().replace(s, ""))
                elif op == "pnP":
                    g = root / "placement.csv"
                    g.write_text(g.read_text().replace(",T,", ",B,", 1))
                elif op == "drill-table":
                    g = root / "process.json"
                    v = read(g)
                    v["drill_table"].pop()
                    write(g, v)
                elif op == "short":
                    cu.write_text(
                        cu.read_text().replace(
                            "M02*",
                            "D10*\nX2000000Y2000000D02*\nX12000000Y12000000D01*\nM02*",
                        )
                    )
                else:
                    (
                        root
                        / {
                            "film": "L2.gbr",
                            "outline": "Outline.gbr",
                            "mask": "Mask1.gbr",
                        }[op]
                    ).write_bytes(b"bad\n")
                write(
                    root / "manifest.json",
                    {
                        g.name: sha(g)
                        for g in root.iterdir()
                        if g.name != "manifest.json"
                    },
                )
                issue = None
                try:
                    verify(root, d, r["routes"])
                except ValueError as e:
                    issue = str(e)
                test(f"{k}-CAM-{op}", True, bool(issue))
                rows[-1]["issue"] = issue


def spans():
    """Identical XY, a mechanical L1-2 blind under test against both L3 and L4."""
    from boards_022 import board, part
    from library_022 import pkg, land

    via = dict(
        at=[5000, 4000],
        first=1,
        last=2,
        tool=240,
        finished=200,
        plate=20,
        land=400,
        anti=600,
        drill="blind",
    )
    for other in ["B", "A"]:
        d = board(10000, 8000, 4, [])
        fp = pkg(
            "terminal",
            300,
            300,
            10,
            dict(p=land(300)),
            [["1", "contact", "signal", [0, 0], "p"]],
            dict(synthetic=True),
        )
        for i, x in enumerate([3000, 7000, 3400, 6600]):
            part(
                d,
                "J" + str(i),
                "PORT",
                x,
                4000,
                {"1": other if i > 1 else "A"},
                fp,
                bottom=i > 1,
            )
        for end in [2, 4]:
            v = dict(via, last=end, drill="through" if end == 4 else "blind")
            upper = dict(net="A", lines=[[[3000, 4000], [7000, 4000], 1]], vias=[v])
            for both in [False, True]:
                r = deepcopy(upper)
                lower = dict(
                    net=other, lines=[[[3400, 4000], [6600, 4000], 4]], vias=[]
                )
                if both:
                    lower["lines"].append([[3400, 4000], [6600, 4000], 3])
                    lower["vias"].append(dict(via, at=[4000, 4000], first=3, last=4))
                if other == "A":
                    r["lines"] += lower["lines"]
                    r["vias"] += lower["vias"]
                    runs = [r]
                else:
                    runs = [r, lower]
                result = query(dict(op="check", board=d, routes=runs))
                actual = (
                    "rejected"
                    if result.get("error")
                    else "open"
                    if result["open"]
                    else "connected"
                )
                exp = (
                    ("open" if other == "A" else "connected")
                    if end == 2
                    else ("connected" if other == "A" else "rejected")
                )
                test(f"cross-{other}-{both}-{end}", exp, actual)
                if both:
                    write(
                        EX / f"span-{other}-{end}.json",
                        dict(op="check", board=d, routes=runs),
                    )


def graph_fault():
    # Corrupt a real probe trace, including the CAD stroke list. Raw marks now match,
    # so failure must be from the independent copper connectivity walk.
    d = read(OUT22 / "E/result.json")
    p = OUT22 / "E/cam"
    with TemporaryDirectory() as td:
        root = Path(td) / "cam"
        shutil.copytree(p, root)
        r = next(r for r in d["routes"] if r["probe"] and r["net"] == "SCL")

        def coord(p):
            return f"X{p[0] * 1000}Y{p[1] * 1000}"

        x, layer = r["probe"]
        a, b, layer = next(line for line in r["lines"] if x in line[:2])
        r["lines"].remove([a, b, layer])
        path = root / f"L{layer}.gbr"
        stroke = coord(a) + "D02*\n" + coord(b) + "D01*\n"
        assert stroke in path.read_text()
        path.write_text(path.read_text().replace(stroke, "", 1))
        write(
            root / "manifest.json",
            {g.name: sha(g) for g in root.iterdir() if g.name != "manifest.json"},
        )
        why = ""
        try:
            verify(root, d["board"], d["routes"])
        except ValueError as e:
            why = str(e)
        test("graph-attack", True, why.startswith("open "))
        rows[-1]["issue"] = why


if __name__ == "__main__":
    arrays()
    process()
    spans()
    cams()
    graph_fault()
    assert len(rows) == len({x["id"] for x in rows})
    failures = [r["id"] for r in rows if not r["ok"]]
    write(
        OUT22 / "cases.json",
        dict(engine=sha(Path(EXE)), total=len(rows), failures=failures, rows=rows),
    )
    print(len(rows), failures)
    assert not failures and len(rows) >= 200
