"""Vector traces with explicit scales, frame calibration and polygonal overlays."""

import math

import fitz
from component21 import SRC, Path, digest, dump, read, require


def convert(t, limits, scale):
    a, b = limits
    if scale == "log":
        require(a > 0 and b > 0, "log domain")
        return a * (b / a) ** t
    require(scale == "linear", "axis")
    return a + (b - a) * t


def inverse(v, bounds, scale):
    a, b = bounds
    return math.log(v / a) / math.log(b / a) if scale == "log" else (v - a) / (b - a)


def extract(path, recipe, overlay=None):
    doc = fitz.open(path)
    out = []
    require(digest(path) == recipe["sha256"], "document changed")
    originals = {
        i: doc[i - 1].get_drawings() for i in {x["page"] for x in recipe["plots"]}
    }
    for f in recipe["plots"]:
        page = doc[f["page"] - 1]
        box = fitz.Rect(f["box"])
        sc = f["scale"]
        paths = []
        for a in originals[f["page"]]:
            if (
                a["rect"].width < box.width * f.get("min_span", 0.65)
                or len(a["items"]) < f.get("segments", 10)
                or not a["color"]
                or not (box + (-1, -1, 1, 1)).contains(a["rect"])
            ):
                continue
            points = []
            for item in a["items"]:
                if item[0] not in ("l", "c"):
                    continue
                if not points:
                    points.append(tuple(item[1]))
                if item[0] == "l":
                    points.append(tuple(item[2]))
                else:
                    for j in range(1, 17):
                        t = j / 16
                        points.append(
                            tuple(
                                sum(
                                    w * p[d]
                                    for w, p in zip(
                                        [
                                            (1 - t) ** 3,
                                            3 * (1 - t) ** 2 * t,
                                            3 * (1 - t) * t * t,
                                            t**3,
                                        ],
                                        item[1:],
                                    )
                                )
                                for d in range(2)
                            )
                        )
            if points:
                paths.append((points, a))
        if "path" in f:
            require(len(paths) == f["count"], "ambiguous figure")
            paths = [paths[f["path"]]]
        require(len(paths) == len(f["legends"]), (f["figure"], len(paths)))
        for i, (pts, a) in enumerate(paths):
            require(
                max(abs(x - y) for x, y in zip(f["colors"][i], a["color"])) < 0.01,
                "legend order",
            )
            raw = [[round(x, 5), round(y, 5)] for x, y in pts]
            points = []
            duplicate = 0
            for x, y in raw:
                fx = (x - box.x0) / box.width
                fy = (box.y1 - y) / box.height
                require(-0.01 < fx < 1.01 and -0.01 < fy < 1.01, "outside axes")
                xx = convert(fx, f["x"], sc[0])
                yy = convert(fy, f["y"], sc[1])
                if points and points[-1][0] == xx:
                    require(abs(y - raw[len(points) - 1][1]) < 1, "vertical segment")
                    duplicate += 1
                    continue
                require(not points or xx > points[-1][0], "non-monotone trace")
                points.append([xx, yy])
            half = a["width"] * 0.5 + 0.02
            err = {
                "frame_and_half_stroke_pt": half,
                "cubic_subdivisions": 16,
                "duplicate_x": duplicate,
                "source_model_error": None,
            }
            for key, length, scale in zip("xy", (box.width, box.height), sc):
                lo, hi = f[key]
                if scale == "log":
                    err[key + "_relative"] = (hi / lo) ** (half / length) - 1
                else:
                    err[key + "_absolute"] = (hi - lo) * half / length
            name = f["name"]
            evidence = {k: recipe[k] for k in ("sha256", "url", "version")}
            evidence.update(
                page=f["page"],
                figure=f["figure"],
                bbox=f["box"],
                rgb=a["color"],
                method="native line and cubic paths",
            )
            if all(item[0] != "c" for item in a["items"]):
                err.pop("cubic_subdivisions")
                evidence["method"] = "native vector polyline"
            out.append(
                dict(
                    id=f"{recipe['family']}-{f['figure']}-{i + 1}",
                    mpn=recipe["mpn"],
                    name=name,
                    x_unit=f["units"][0],
                    y_unit=f["units"][1],
                    scale=sc,
                    calibration=[f["x"], f["y"]],
                    points=points,
                    raw=raw,
                    evidence=evidence,
                    error=err,
                    domain=[points[0][0], points[-1][0]],
                    condition=f["condition"] + "; " + f["legends"][i],
                    kind="typical",
                    interpolation="piecewise in chart coordinates",
                )
            )
            if overlay:
                line = [
                    (
                        box.x0 + box.width * inverse(x, f["x"], sc[0]),
                        box.y1 - box.height * inverse(y, f["y"], sc[1]),
                    )
                    for x, y in points
                ]
                page.draw_polyline(
                    line, color=(0.9, 0.2, 0.55), width=0.25, dashes="[1 1]"
                )
        if overlay:
            Path(overlay).mkdir(parents=True, exist_ok=True)
            page.get_pixmap(
                matrix=fitz.Matrix(4, 4), clip=box + (-26, -4, 12, 24)
            ).save(Path(overlay) / (f["figure"] + ".png"))
    return out


def ldo(path):
    colors = [[0.502, 0, 0.502], [0, 0, 1], [0, 1, 0], [1, 0.4, 0], [1, 0, 0]]
    recipes = []

    def add(n, name, box, x, y, units, condition, legends=None, scale="linear"):
        legend = legends or ["Tj=" + str(i) + " C" for i in [-40, 0, 25, 85, 125]]
        recipes.append(
            dict(
                figure=f"5-{n}",
                page=7 if n < 7 else (9 if n < 19 else 10),
                name=name,
                box=box,
                x=x,
                y=y,
                units=units.split(),
                condition=condition,
                legends=legend,
                colors=colors[: len(legend)],
                scale=[scale, "linear"],
            )
        )

    for n, box, cond, legend in [
        (
            1,
            [105.75, 135.6, 276.25, 257.05],
            "Vin=4.3 V, Cout=1 uF",
            ["Iout=" + str(i) + " mA" for i in [10, 50, 100, 500]],
        ),
        (
            2,
            [355.06, 135.6, 525.55, 257.05],
            "Iout=500 mA, Cout=1 uF",
            ["Vin=" + str(i) + " V" for i in [3.8, 4, 4.3, 4.5, 5]],
        ),
        (
            3,
            [105.75, 313.4, 276.25, 434.85],
            "Vin=4.3 V, Iout=500 mA",
            ["Cout=" + str(i) + " uF" for i in [1, 10, 22, 100]],
        ),
    ]:
        add(
            n,
            "psrr",
            box,
            [10, 1e7],
            [0, 100],
            "Hz dB",
            "Vout=3.3 V, Tj=25 C, " + cond,
            legend,
            "log",
        )
    add(
        13,
        "dropout",
        [106.05, 135.6, 276.69, 257.05],
        [0, 0.5],
        [0, 0.2],
        "A V",
        "3.3 V option; Cin=Cout=1 uF",
    )
    add(
        15,
        "line_accuracy",
        [108, 313.4, 279.55, 434.85],
        [3.5, 5.5],
        [-0.01, 0.01],
        "V ratio",
        "Vout=3.3 V, Iout=1 mA",
    )
    add(
        17,
        "ground_current",
        [106.34, 491.66, 275.86, 612.33],
        [0, 0.5],
        [0, 0.0008],
        "A A",
        "Vin=3.8 V, Vout=3.3 V",
    )
    add(
        19,
        "quiescent_current",
        [107.62, 135.6, 278.64, 257.05],
        [0, 6],
        [0, 0.0003],
        "V A",
        "Vout=3.3 V, Iout=0 mA, includes UVLO",
    )
    add(
        23,
        "enable_current",
        [104.97, 491.22, 282.13, 612.65],
        [0, 6],
        [0, 0.00000025],
        "V A",
        "Ven=5.5 V, family typical",
    )
    return dict(
        family="TLV755P",
        mpn="TLV75533PDBVR",
        url="https://www.ti.com/lit/ds/symlink/tlv755p.pdf",
        sha256=digest(path),
        version="SBVS320D",
        plots=recipes,
    )


def replay(paths, output):
    specs = [
        (read(SRC / "plots.json"), paths[0]),
        *zip(read(SRC / "magnetics.json"), paths[1:], strict=True),
    ]
    for spec, f in specs:
        traces = extract(f, spec, output / spec["family"])
        expected = [
            r
            for file in SRC.glob("curves*.json")
            for r in read(file)
            if r["mpn"] == spec["mpn"]
        ]
        require(dump(traces) == dump(expected), "curve drift: " + spec["mpn"])
        print(spec["mpn"], len(traces), sum(len(a["raw"]) for a in traces))


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument(
        "files",
        nargs="*",
        type=Path,
        help="TLV755P, IHLP-01, IHLP-11 originals in order",
    )
    ap.add_argument("--overlay", type=Path, default=Path("build/k21/overlay"))
    a = ap.parse_args()
    replay(
        a.files
        or [
            Path("build/v090/raw/TLV75533PDBVR"),
            Path("build/k21/raw/ihlp.pdf"),
            Path("build/k21/raw/ihlp11.pdf"),
        ],
        a.overlay,
    )
