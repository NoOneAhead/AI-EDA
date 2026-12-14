"""Offline inspection views. All maps sample the actual solved fields. No layout input."""

from common_024 import read, save, run, OUT, SRC, EXE, sha, base
from cam_024 import audit
from html import escape
from collections import defaultdict
import sys
import csv

NAMES = dict(
    A="p06 降压电源",
    B="工业电源分配",
    C="低压半桥",
    D="三相功率级",
    E="混合信号控制",
    F="冻结后器件迁移",
)


def write(p, s):
    p.write_bytes(s.encode("utf8"))


def labels(g):
    return "".join(
        f'<text x="{x}" y="{y}" font-size="675" text-anchor="middle" stroke="#061c25" stroke-width="160" paint-order="stroke" font-family="monospace" fill="white">{escape(k)}</text>'
        for k, _, _, (x, y), _, _ in g["parts"]
    )


def schematic(g):
    pins = defaultdict(list)
    for id, n, *_ in g["pads"]:
        k, a = id.split(".", 1)
        pins[k].append((a, n or "NC"))
    h = 0
    pieces = []
    for i in range(0, len(g["parts"]), 3):
        group = g["parts"][i : i + 3]
        height = 85 + 20 * max(len(pins[k[0]]) for k in group)
        for j, (key, kind, value, *_) in enumerate(group):
            x = j * 380 + 10
            pieces.append(
                f'<g transform="translate({x} {h + 8})"><rect width="361" height="{height - 9}" rx="7" stroke="#cedbde" fill="#eff6f7"/><text x="14" y="22" font-size="17" font-weight="bold">{escape(key)}</text><text x="14" y="45" fill="#316260">{escape(value[:38])}</text>'
            )
            for z, (pin, n) in enumerate(pins[key]):
                y = 68 + z * 20
                pieces.append(
                    f'<text x="14" y="{y}">{escape(pin)}</text><path d="M74 {y - 4}h39" stroke="#18735b"/><circle cx="74" cy="{y - 4}" r="3"/><text x="123" y="{y}">{escape(n)}</text>'
                )
            pieces.append("</g>")
        h += height
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1140 {h + 14}" width="1140" height="{h + 14}" font-family="monospace" font-size="14" fill="#112936"><rect width="100%" height="100%" fill="white"/>'
        + "".join(pieces)
        + "</svg>"
    )


def render(out, g, a, loops):
    w, h = g["size_um"]

    def svg(name, art):
        write(
            out / (name + ".svg"),
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}"><rect width="100%" height="100%" fill="#112533"/>'
            + art
            + labels(g)
            + "</svg>",
        )

    write(out / "netlist.svg", schematic(g))
    palette = ["#51b9a5", "#cd9771", "#88aded", "#ba85c2", "#afd888", "#ead28c"]
    for layer in range(1, g["layers"] + 1):
        art = []
        for idx, (l, n, rings) in enumerate(g["films_10nm"]):
            if l != layer:
                continue
            d = "".join(
                "M" + " ".join(f"{x},{y}" for x, y in ring) + "Z" for ring in rings
            )
            art.append(
                f'<path transform="scale(.01)" fill-rule="evenodd" fill="{palette[idx % 6]}" d="{d}"><title>{escape(n)}</title></path>'
            )
        for group in g["drills"].values():
            for p in group:
                if p["first"] <= layer <= p["last"]:
                    x, y = p["at"]
                    art.append(
                        f'<circle cx="{x}" cy="{y}" r="{p["bore"] / 2}" fill="#07121a"/>'
                    )
        svg(f"L{layer}", "".join(art))
    fields = {}
    colors = [
        "#293c74",
        "#295490",
        "#1b76a8",
        "#1598ae",
        "#41ba96",
        "#9ad780",
        "#eed364",
        "#ffa340",
        "#ff6b34",
        "#f1324c",
    ]

    def field(name, rows, pitch):
        bins = defaultdict(lambda: -1e99)
        for x, y, v in rows:
            bins[x // pitch, y // pitch] = max(bins[x // pitch, y // pitch], v)
        assert bins
        lo, hi = min(bins.values()), max(bins.values())
        lines = defaultdict(list)
        for (x, y), v in bins.items():
            z = (v - lo) / max(hi - lo, 1e-16)
            i = min(9, int(10 * (z if name == "temperature" else z**0.5)))
            lines[i].append(f"M{x * pitch} {y * pitch}h{pitch}v{pitch}h-{pitch}Z")
        svg(
            name,
            "".join(
                f'<path fill="{colors[i]}" d="{"".join(ds)}"/>'
                for i, ds in lines.items()
            ),
        )
        fields[name] = dict(min=lo, max=hi, pitch_um=pitch, bins=len(bins))

    field(
        "temperature",
        [(p[0], p[1], v) for p, v, *_ in a["field"]],
        max(450, a["request"].get("thermal_um", 900)),
    )
    v0 = defaultdict(lambda: -1e99)
    for n, l, x, y, j, v, _ in a["flux"]:
        v0[n] = max(v0[n], v)
    field("current", [(x, y, j) for n, l, x, y, j, v, _ in a["flux"]], 420)
    field(
        "drop", [(x, y, (v0[n] - v) * 1000) for n, l, x, y, j, v, _ in a["flux"]], 420
    )
    art = []
    for i, row in enumerate(loops):
        parts = row["paths"]
        for j, (n, p, r, route) in enumerate(parts):
            points = " ".join(f"{x},{y}" for (x, y), l in route)
            x, y = route[-1][0]
            u, v = parts[(j + 1) % len(parts)][3][0][0]
            art.append(
                f'<g stroke="{palette[i % 6]}" stroke-width="160" fill="none"><title>{escape(row["kind"] + "  " + p + " → " + r)}</title><polyline points="{points}"/><path stroke-dasharray="260 220" d="M{x} {y} L{u} {v}"/></g>'
            )
    if art:
        svg("loops", "".join(art))
    return fields


def build(tag):
    out = OUT / tag
    out.mkdir(parents=True, exist_ok=True)
    q = base() if tag == "A" else read(SRC / (tag + ".json"))
    if "text" in q:
        write(SRC / (tag + ".board"), q["text"])
    if tag == "A":
        q["loops"] = [
            dict(kind="input_bypass", paths=[["U1.VIN", "C1.1"], ["C1.2", "U1.GND"]]),
            dict(kind="bootstrap", paths=[["U1.CB", "CB.1"], ["CB.2", "U1.SW"]]),
        ]
    if tag == "E":
        q["loops"] = [
            dict(
                kind="bus_sense",
                paths=[["J6.1", "R10.1"], ["R10.2", "R11.1"], ["R11.2", "J6.2"]],
            ),
            dict(kind="shunt", paths=[["J7.1", "R12.1"], ["R12.2", "J7.2"]]),
        ]
    q["conditions"].update(flux=True, field=True, limit=300000, flux_limit=350000)
    cam = out / "cam"
    v = run(q, None if cam.exists() else cam)
    g = v.pop("ir")
    assert v["ok"] and g == read(cam / "physical.json")
    ck = audit(cam)
    save(out / "verified.json", ck)
    for f in ["BOM.csv", "placement.csv"]:
        with (cam / f).open(encoding="utf8", newline="") as handle:
            hdr, *rows = csv.reader(handle)
            assert all(len(r) == len(hdr) for r in rows)
            assert {r[0] for r in rows} == {p[0] for p in g["parts"]}
    a = v.pop("results")[0]
    m = a["metrics"]
    assert len(a["flux"]) < 350000 and len(a["field"]) == a["numeric"]["cells"]
    fields = render(out, g, a, v.get("loops", []))
    if tag in ("A", "E"):
        save(
            SRC / (tag + "-review.json"),
            dict(q, conditions=dict(q["conditions"], field=False, flux=False)),
        )
    save(
        out / "report.json",
        dict(
            **v,
            engine=sha(EXE),
            maps=fields,
            summary={
                k: x
                for k, x in a.items()
                if k not in ("field", "flux", "request", "snapshot")
            },
            conditions=q["conditions"],
            source=sha(SRC / (tag + ".json")),
        ),
    )
    print(tag, ck["nets"], ck["holes"], m["rise_k"], m["max_drop_v"], flush=True)


if __name__ == "__main__":
    for t in sys.argv[1:] or NAMES:
        build(t)
