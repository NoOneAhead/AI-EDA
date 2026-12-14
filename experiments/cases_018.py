"""Independent expectations. Re-freezing is deliberately separate from verification."""

import json
import math
import random
import sys

from common_018 import BOARDS, DATA, EXE, MOVES, OUT, cli, digest, read, run, write
from structures_018 import SEED


def catalog():
    rng = random.Random(SEED)
    cases = []

    def add(kind, command, expected, **args):
        cases.append(
            dict(
                id=f"{kind}-{len(cases) + 1:03}",
                group=kind,
                command=command,
                expected=expected,
                **args,
            )
        )

    for i in range(18):
        w = rng.randrange(2, 31)
        h = rng.randrange(2, 21)
        cu = rng.choice([18, 35, 70])
        for step in (1, 2):
            add(
                "sheet",
                "field",
                dict(metric="resistance_ohm", value=0.01724 * w / h / cu, rtol=1e-6),
                q=dict(
                    op="sheet",
                    width_mm=w,
                    height_mm=h,
                    thickness_um=cu,
                    nx=step * w,
                    ny=step * h,
                    amps=rng.choice([0.2, 1.0, 2.5]),
                ),
            )
        w1, w2 = rng.sample(range(100, 800), 2)
        add(
            "parallel",
            "field",
            dict(
                metric="resistance_ohm",
                value=0.01724 * w * 1000 / (cu * (w1 + w2)),
                rtol=1e-10,
            ),
            q=dict(
                op="bars",
                branches=[
                    dict(width_um=v, thickness_um=cu, length_um=w * 1000)
                    for v in [w1, w2]
                ],
            ),
        )
        add(
            "slot",
            "field",
            dict(error=True, code="E_SINGULAR"),
            q=dict(
                op="sheet",
                width_mm=w,
                height_mm=h,
                thickness_um=cu,
                nx=20,
                ny=12,
                amps=1,
                slots=[[1 + i, 0, 2 + i, 12]],
            ),
        )
        r1, r2 = rng.uniform(1, 100), rng.uniform(2, 50)
        add(
            "thermal",
            "field",
            dict(metric="peak_c", value=25 + 0.2 * (r1 + r2), rtol=1e-8),
            q=dict(
                op="network",
                nodes=3,
                thermal_links=[[0, 1, r1], [1, 2, r2]],
                fixed_c=[[0, 25]],
                sources_w=[[2, 0.2]],
            ),
        )
    for i in range(16):
        er = rng.choice([2.2, 3.45, 4, 4.2, 4.4, 5.2])
        u = rng.uniform(1.1, 4.2)
        ee = (1 + er) / 2 + (er - 1) / 2 / math.sqrt(1 + 12 / u)
        ref = (
            120 * math.pi / (math.sqrt(ee) * (u + 1.393 + 0.667 * math.log(u + 1.444)))
        )
        x = dict(op="impedance", er=er, width_um=100 * u, height_um=100)
        for level in (1, 3):
            add(
                "microstrip",
                "field",
                dict(metric="z_ohm", value=ref, rtol=0.03),
                q=dict(x, level=level, mesh_um=3.0),
            )
        add(
            "stripline",
            "field",
            dict(metric="effective_er", value=er, rtol=1e-6),
            q=dict(x, upper_um=rng.randint(60, 300), copper_um=18),
        )
        add(
            "mask",
            "field",
            dict(increase="effective_er"),
            q=dict(x, cover_um=rng.randrange(12, 100), cover_er=3.5),
            base=x,
        )
        add(
            "diff",
            "field",
            dict(differential=True),
            q=dict(x, gap_um=rng.randrange(50, 400)),
        )
    for i in range(12):
        y = 4 + i
        board = f"""board escape = rect(32mm,24mm) | layers(2)
rules grid=0.2mm width=0.2mm gap=0.2mm edge=0.4mm via=0.6mm drill=0.3mm vias=on
A = part("TP") | at(2mm,{y}mm)
B = part("TP") | at(30mm,{y}mm)
C = part("TP") | at(8mm,20mm)
net SIG = [A.1,B.1,C.1]
"""
        add(
            "fanout",
            "eval",
            dict(nets=1),
            text=board
            + f"keepout route {10 + i}mm,3mm,{11 + i}mm,16mm\nkeepout route {11 + i}mm,12mm,{13 + i}mm,15mm",
        )
        add(
            "blocked",
            "eval",
            dict(error=True, code="E_ROUTE"),
            text=board + f"keepout route {10 + i}mm,0mm,{11 + i}mm,24mm",
        )
        add(
            "resource",
            "eval",
            dict(error=True, code="E_BUDGET"),
            text=board.replace("vias=on", f"vias=on nodes={i + 1}"),
        )
        pair = (
            (DATA / "pair.board")
            .read_text(encoding="utf8")
            .replace("11mm,", f"{6 + i}mm,")
        )
        add("paired", "eval", dict(vias=4, nets=3), text=pair)
        add(
            "via_limit",
            "eval",
            dict(error=True),
            text=pair.replace("max_vias=2", "max_vias=0"),
        )
    for k in (0, 1, -5, 5, 9, 501, 502, 1024):
        add(
            "bad_mesh",
            "physics",
            dict(error=True, code="E_QUERY"),
            q=dict(op="return_path", pitch_um=k),
        )
    return cases


def main():
    path = DATA / "gates.json"
    if "--freeze" in sys.argv:
        write(
            path,
            dict(
                seed=SEED,
                cases=catalog(),
                moves=MOVES,
                inputs={
                    str(p.as_posix()): digest(p)
                    for p in [*BOARDS.values(), *sorted(DATA.glob("*.board"))]
                },
                limits=dict(
                    local_min=4, kcl_a=1e-7, balance_w=1e-8, summary_bytes=2048
                ),
            ),
        )
        return
    data = read(path)
    assert all(digest(p) == v for p, v in data["inputs"].items())
    rows = []
    for c in data["cases"]:
        exp = c["expected"]
        if c["command"] == "eval":
            r, m = run(EXE, ["eval", "-"], c["text"])
        else:
            args = (
                ["physics", BOARDS["tiny"]] if c["command"] == "physics" else ["field"]
            )
            r, m = run(EXE, [*args, json.dumps(c["q"])])
        ok = False
        delta = None
        seen = None
        if r is None:
            try:
                error = json.loads(m["error"])
                seen = error.get("code", error["error"])
            except Exception:
                seen = m.get("error", "")[:100]
            ok = bool(
                exp.get("error")
                and seen.startswith("E_")
                and ("code" not in exp or exp["code"] == seen)
            )
        elif "metric" in exp:
            seen = r["metrics"][exp["metric"]]
            delta = abs(seen / exp["value"] - 1)
            ok = delta <= exp["rtol"]
        elif exp.get("increase"):
            k = exp["increase"]
            seen = [
                cli(EXE, "field", c["base"])["result"]["metrics"][k],
                r["metrics"][k],
            ]
            ok = seen[1] > seen[0]
        elif exp.get("differential"):
            x = r["metrics"]
            seen = [x[k] for k in ["diff_ohm", "odd_ohm", "even_ohm"]]
            ok = seen[0] == 2 * seen[1] and 0 < seen[1] < seen[2]
        elif not exp.get("error"):
            seen = {k: r[k] for k in exp}
            ok = seen == exp and r["constraints"]["hard"] == "pass"
        rows.append(dict(id=c["id"], ok=ok, observed=seen, relative_error=delta))
    fail = [v for v in rows if not v["ok"]]
    print("targeted", len(rows) - len(fail), len(rows), fail[:4])
    write(
        OUT / "cases.json",
        dict(
            engine=digest(EXE),
            gates=digest(path),
            total=len(rows),
            passed=len(rows) - len(fail),
            results=rows,
        ),
    )
    assert not fail


if __name__ == "__main__":
    main()
