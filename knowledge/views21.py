"""Generate logical sheets, contact sheets and local 3D records from compiled data, without CAD or PDF."""

import argparse
import re
from html import escape
from pathlib import Path

from component21 import native, read, require, save


def group(p):
    name = p["name"].upper().strip("/_#")
    role = p["role"].lower()
    if name == "SW":
        return "Switch node"
    if name in {"CB", "BST"}:
        return "Bootstrap"
    if role.startswith("ground") or name in {"VSS", "GND", "AGND", "DGND"}:
        return "Ground"
    if role.startswith("power") or name in {"VCC", "VDD", "VIN", "VBAT", "V+"}:
        return "Power"
    for area, pattern in [
        ("Clock", r"CLK|OSC|XTAL|SCK"),
        ("Feedback", r"^FB|SENSE"),
        ("Debug", r"SWD|JTAG|TCK|TMS"),
        ("Control", r"^(EN|INH|BOOT|NRST|RESET|SHDN|OE|DE|RE)\b"),
        ("Analog in", r"^(IN|AIN|ADC|VIN)"),
        ("Analog out", r"^(OUT|AOUT|DAC|VOUT)"),
    ]:
        if re.search(pattern, name):
            return area
    if role.startswith(("nc", "no_connect", "forbid")) or name in ("NC", "DNC"):
        return "Isolate"
    return {"input": "Input", "output": "Output", "passive": "Terminal"}.get(
        role.split("(")[0], "Interface"
    )


def sheets(p):
    groups = {}
    for pin in p["pins"] or []:
        groups.setdefault(pin.get("group") or group(pin), []).append(pin)
    require(
        groups and p["capabilities"]["symbol"]["status"] == "qualified",
        "numbered pins required",
    )
    rows = []
    for name, ps in groups.items():
        for i in range(0, len(ps), 18):
            rows.append(
                (name if len(ps) <= 18 else f"{name} / {1 + i // 18}", ps[i : i + 18])
            )
    pages = [[]]
    for name, ps in rows:
        if sum(len(x) + 1 for _, x in pages[-1]) + len(ps) + 1 > 23:
            pages.append([])
        pages[-1].append((name, ps))
    return pages


def begin(p, title, h):
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="600" height="{h}" viewBox="0 0 600 {h}" font-family="Consolas,monospace" fill="#143044"><title>{escape(p["mpn"])} | {escape(title)}</title><rect width="600" height="{h}" fill="#f4f8f9"/>',
        text(26, 35, p["mpn"], 20),
        text(26, 58, title, 13, "#3c717a"),
    ]


def text(x, y, t, size=14, ink="#143044", anchor="start"):
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{ink}" text-anchor="{anchor}">{escape(str(t))}</text>'


def draw_symbol(p, page, idx, n):
    h = 116 + 28 * sum(len(pins) + 1 for _, pins in page)
    out = begin(p, f"LOGIC   {idx}/{n}   /   {p['category']}   /   {p['package']}", h)
    out.append(
        f'<rect x="94" y="80" width="478" height="{h - 103}" rx="4" fill="white" stroke="#8cb2bb"/>'
    )
    y = 103
    for name, pins in page:
        out.append(text(109, y, str(name).upper(), 13, "#017067"))
        y += 28
        for pin in pins:
            num = pin["number"]
            out.extend(
                [
                    f'<path d="M32 {y - 5}h62" stroke="#096d6b" stroke-width="2"/><circle cx="32" cy="{y - 5}" r="4" fill="#096d6b"/>',
                    text(63, y - 11, num, 12, "#33656e", "middle"),
                    text(110, y, pin["name"], min(16, 393 / max(1, len(pin["name"])))),
                    text(
                        555,
                        y,
                        pin["role"],
                        min(13, 260 / max(1, len(pin["role"]))),
                        "#4a6477",
                        "end",
                    ),
                ]
            )
            y += 28
    out.append("</svg>")
    return "\n".join(out)


def spatial(p, fp, level):
    dims = p["dimensions"] or [[None] * 3] * 3
    body = [d[2] for d in dims]
    model = dict(
        mpn=p["mpn"],
        revision=p["revision"],
        level=level,
        units="um",
        body_max=body if all(body) else None,
        dimensions=dims,
        datum="package center XY; PCB top z=0; actual seating unknown",
        courtyard=fp["courtyard"],
        evidence=p["sources"],
        terminal_metal=None,
        tooling=None,
    )
    if level >= 1:
        model["body_nominal"] = (
            [d[1] for d in dims] if all(d[1] for d in dims) else None
        )
        model["contacts"] = [
            dict(number=x["number"], planes_z0=x["copper"], drill=x["drill"])
            for x in fp["pads"]
        ]
    if level >= 2:
        model.update(
            films=fp["pads"],
            detail_status="contact planes only; no unsupported lead, tolerance or fixture inferred",
        )
    return model


def plan(p, fp, bottom, oracle):
    out = begin(
        p,
        ("BOTTOM / mirror X" if bottom else "TOP / pin 1 marked")
        + "    copper + paste + mask    /    um",
        560,
    )
    x0, y0, x1, y1 = fp["courtyard"]
    dim = p["dimensions"]
    scale = min(510 / (x1 - x0), 355 / (y1 - y0))

    def at(x, y):
        return 300 + scale * (-x if bottom else x), 265 - scale * y

    def box(b, fill, stroke, width=1.5, dash=""):
        x, y, w, h = b
        x, y = at(x, y)
        out.append(
            f'<rect x="{x - w * scale / 2:g}" y="{y - h * scale / 2:g}" width="{w * scale:g}" height="{h * scale:g}" fill="{fill}" stroke="{stroke}" stroke-width="{width}" stroke-dasharray="{dash or "none"}"/>'
        )

    box(((x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0), "none", "#86a2a6", 1, "3 3")
    if dim and dim[0][2] and dim[1][2]:
        box([0, 0, dim[0][2], dim[1][2]], "#e3ebef", "#486675")
    for pad in fp["pads"]:
        for rect in pad["mask"]:
            box(rect, "none", "#008674")
        for rect in pad["copper"]:
            box(rect, "#ecbb7f", "#af7534")
        for rect in pad["paste"]:
            box(rect, "none", "#845528", 1, "4 2")
        x, y, w, h = pad["copper"][0]
        x, y = at(x, y)
        size = min(17, 0.6 * scale * min(w, h))
        if pad["drill"]:
            out.append(
                f'<circle cx="{x}" cy="{y}" r="{scale * pad["drill"] / 2}" fill="white"/>'
            )
        if pad["number"] == 1:
            out.append(
                f'<circle cx="{x - 0.32 * w * scale}" cy="{y - 0.32 * h * scale}" r="{0.27 * size}" fill="#b91849"/>'
            )
        out.append(text(x, y + 0.34 * size, pad["number"], size, anchor="middle"))
    if oracle:
        for b in oracle["pads"]:
            box(b, "none", "#4263cf", 2, "7 4")
    out.extend(
        [
            text(
                26,
                480,
                "Body max (um)   "
                + (" x ".join(str(d[2] or "?") for d in dim) if dim else "unknown"),
            ),
            text(
                26,
                505,
                "Blue overlay / " + oracle.get("basis", "archived land")
                if oracle
                else "No independent outline supplied",
                11,
            ),
            text(
                26,
                531,
                "Contact planes only. Missing dimensions remain unknown.",
                12,
                "#3c717a",
            ),
            "</svg>",
        ]
    )
    return "\n".join(out)


def render(mpn, folder, level=2, oracle=None):
    p = native("component", "-", data=dict(op="inspect", mpn=mpn, detail=True))
    folder.mkdir(parents=True, exist_ok=True)
    pages = sheets(p)
    for i, page in enumerate(pages, 1):
        (folder / f"logic-{i}.svg").write_bytes(
            draw_symbol(p, page, i, len(pages)).encode()
        )
    save(
        folder / "logic.json",
        dict(
            mpn=mpn,
            revision=p["revision"],
            sheets=[
                {
                    k: [(x["number"], x["name"], x["role"]) for x in group]
                    for k, group in page
                }
                for page in pages
            ],
        ),
    )
    if p["geometry"]:
        fp = native("footprint", p["geometry"], "0")
        require(
            [a["number"] for a in fp["pads"]] == [a["number"] for a in p["pins"]],
            "pin map",
        )
        save(folder / "contact.json", spatial(p, fp, level))
        for side in ("top", "bottom"):
            (folder / (side + ".svg")).write_bytes(
                plan(p, fp, side == "bottom", oracle).encode()
            )
    return p


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("mpn")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--level", type=int, default=1, choices=[0, 1, 2])
    ap.add_argument("--overlay", type=Path)
    a = ap.parse_args()
    render(a.mpn, a.out, a.level, read(a.overlay)[a.mpn] if a.overlay else None)
