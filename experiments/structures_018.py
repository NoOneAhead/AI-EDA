"""Deterministic geometry stress. Electrical roles of the synthetic packages are unspecified."""

import random
import re

from common_018 import BOARDS, DATA

SEED = 180017


def cross():
    text = BOARDS["cluster"].read_text(encoding="utf8")
    a, b = "N0_U1.PB10", "N1_U1.PB11"
    lines = text.splitlines()
    for i, s in enumerate(lines):
        if s.startswith("nc = "):
            assert a in s and b in s
            lines[i] = s.replace(a + ",", "").replace(b + ",", "")
    return "\n".join(lines) + f"\nnet LINK01 = [{a},{b}]\n"


def dense(count):
    rng = random.Random(SEED + count)
    w = 5 if count == 250 else 10
    h = count // (w * 10)
    out = [
        f"board panel{count} = rect({26 * w + 4}mm,{18 * h + 10}mm) | layers(2)",
        "rules grid=0.2mm width=0.2mm gap=0.2mm edge=0.4mm via=0.6mm drill=0.3mm angles=45 strategy=quick nodes=4000000",
        "footprint Bank8 = dual(8, 1.27mm, 5.4mm, 1.6mm, 0.6mm)",
    ]
    nets = {}

    def join(n, *p):
        nets.setdefault(n, []).extend(p)

    for i in range(count // 10):
        col, row = i % w, i // w
        x, y = 15 + 26 * col, 12 + 18 * row

        def part(k, t, a, b):
            value = {"R0805": ', "1k"', "C0805": ', "100nF"'}.get(t, "")
            out.append(f'{k}{i} = part("{t}"{value}) | at({x + a:g}mm,{y + b:g}mm)')

        part("U", "Bank8", 0, 0)
        for k, a, b in [("A", -7, 2), ("B", -7, -2), ("C", 7, 2), ("D", 7, -2)]:
            part(k, "R0805", a, b)
        part("E", "C0805", -4, 6.4)
        part("F", "C0805", 4, -6.4)
        part("J", "HDR2", 11, 1)
        part("T", "TP", -10.6, 8.4 if i in (0, w - 1) else -4.8)
        part("S", "TP", -10.6, 5.4)
        join(f"IN{i}", f"A{i}.2", f"U{i}.1", f"U{i}.2")
        join(f"FB{i}", f"B{i}.2", f"U{i}.3", f"E{i}.2")
        join(f"FBZ{i}", f"C{i}.1", f"U{i}.7", f"U{i}.6")
        join(f"OUT{i}", f"D{i}.1", f"U{i}.5", f"F{i}.1")
        join(f"JH{i}", f"J{i}.1", f"C{i}.2")
        join(f"JL{i}", f"J{i}.2", f"D{i}.2")
        join(f"G{row}", f"B{i}.1", f"U{i}.4", f"F{i}.2")
        join(f"P{row}", f"U{i}.8", f"E{i}.1", f"A{i}.1")
        if i == 0 or i == w - 1:
            join("DP", f"S{i}.1")
            join("DM", f"T{i}.1")
        else:
            join(f"BUS{col}", f"S{i}.1", f"T{i}.1")
        if rng.random() < 0.35 and x < 198:
            out += [
                f"keepout route {x}mm,{y + 4}mm,{x + 1}mm,{y + 6}mm",
                f"keepout route {x + 1}mm,{y + 5}mm,{x + 2}mm,{y + 6}mm",
            ]
    out.extend("net " + n + " = [" + ",".join(v) + "]" for n, v in nets.items())
    out.extend(
        [
            "hard diff DP,DM max=2mm spacing=3.2mm",
            "class rail power width=0.3mm gap=0.2mm = "
            + ",".join(n for n in nets if n[0] in "PG"),
        ]
    )
    return "\n".join(out) + "\n"


def regional(n, kinds):
    board = (DATA / f"{n}.board").read_text(encoding="utf8")
    cols = 5 if n == 250 else 10

    def region(m):
        i = int(m[2])
        x = 2 + 26 * (i % cols)
        y = 3 + 18 * (i // cols)
        return m[1] + f"auto({x}mm,{y}mm,{x + 26}mm,{y + 18}mm)"

    return re.sub(
        rf"^([{kinds}](\d+) = part\(.*\) \| )at\(.*\)$", region, board, flags=re.M
    )


def generate():
    DATA.mkdir(parents=True, exist_ok=True)
    items = {"cross": cross()} | {str(n): dense(n) for n in (250, 500, 1000)}
    for k, s in items.items():
        (DATA / f"{k}.board").write_text(s, encoding="utf8", newline="\n")

    (DATA / "auto1000.board").write_text(
        regional(1000, "UABCDEF").replace("rules ", "rules placement=escape "),
        encoding="utf8",
        newline="\n",
    )


if __name__ == "__main__":
    generate()
