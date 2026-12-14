"""One-time definition of independent oracles. No AI-EDA process, files or measured outputs used as expected values."""

import cmath
import hashlib
import json
import math
import random
from itertools import product
from pathlib import Path

ROOT = Path("examples/em19")


def fixture():
    rng = random.Random(190018)
    rows = []

    def case(family, q, expect, rtol=1e-8, atol=1e-12):
        rows.append(
            dict(
                id=f"{family}-{len(rows) + 1:03}",
                family=family,
                q=q,
                expect=expect,
                rtol=rtol,
                atol=atol,
            )
        )

    # Exact TEM and reflection of a reciprocal two-port at lossless terminations.
    for k in range(48):
        z = rng.choice([25.0, 45.0, 50.0, 75.0, 95.0])
        f = rng.uniform(1e6, 3e9)
        t = rng.uniform(1e-11, 9e-10)
        a = 2 * math.pi * f * t
        p = cmath.exp(-1j * a)
        gamma = (z - 50) / (z + 50)
        s11 = gamma * (1 - p * p) / (1 - gamma**2 * p * p)
        s21 = (1 - gamma**2) * p / (1 - gamma**2 * p * p)
        case(
            "line",
            dict(
                op="sparam",
                chain=[dict(kind="line", z_ohm=z, delay_s=t)],
                hz=[f],
                z0=50,
                detail=True,
            ),
            {"s.0.0.0": [s11.real, s11.imag], "s.0.1.0": [s21.real, s21.imag]},
        )
    for k in range(32):
        z = rng.choice([25.0, 50.0, 75.0])
        r = rng.uniform(0.5, 300)
        f = rng.uniform(1e5, 8e8)
        series = k % 2 == 0
        gamma = r / (2 * z + r) if series else -z / (2 * r + z)
        case(
            "termination",
            dict(
                op="sparam",
                chain=[dict(kind="series" if series else "shunt", r_ohm=r)],
                hz=[f],
                z0=z,
                detail=True,
            ),
            {"s.0.0.0": [gamma, 0], "s.0.1.0": [1 - abs(gamma), 0]},
        )
    for k in range(20):
        z = rng.uniform(20, 100)
        f = 1e9
        t = rng.uniform(0.01e-9, 0.2e-9)
        u = 1j * math.tan(2 * math.pi * f * t) * 50 / z
        v = 2 / (2 + u)
        case(
            "open-stub",
            dict(
                op="sparam",
                chain=[dict(kind="stub", z_ohm=z, delay_s=t)],
                hz=[f],
                z0=50,
                detail=True,
            ),
            {"s.0.1.0": [v.real, v.imag]},
        )
    for n, u, fmt in product(
        [1, 2, 4], ["Hz", "kHz", "MHz", "GHz"], ["RI", "MA", "DB"]
    ):
        scale = dict(Hz=1, kHz=1e3, MHz=1e6, GHz=1e9)[u]

        def row(f):
            a = [str(f)]
            for i in range(n * n):
                x = (1 + i) / (4 * n * n)
                a.extend([str(x if fmt != "DB" else 20 * math.log10(x)), "0"])
            return " ".join(a)

        text = f"# {u} S {fmt} R 75\n{row(2)}\n{row(4)}\n"
        case(
            "touchstone",
            dict(
                op="touchstone",
                text=text,
                ports=n,
                hz=[3 * scale],
                format=fmt,
                detail=True,
            ),
            {
                "s.0.0." + str(n - 1): [(2 if n == 2 else n) / (4 * n * n), 0],
                "hz.0": 3 * scale,
                "z0": 75,
            },
        )
    for j in range(28):
        f = rng.uniform(1000, 1e8)
        r = rng.uniform(0.001, 0.08)
        l = rng.uniform(1e-10, 5e-9)
        r1, r2 = 0.02, 0.05
        common = complex(r, 2 * math.pi * f * l)
        case(
            "shared",
            dict(
                op="multiport",
                r_ohm=[[r1, 0], [0, r2]],
                l_h=[[0, 0], [0, 0]],
                source_r_ohm=r,
                source_l_h=l,
                hz=[f],
                detail=True,
            ),
            {"z.0.0.1": [common.real, common.imag], "z.0.1.1": [r2 + r, common.imag]},
        )
    for j in range(32):
        f = rng.uniform(1e3, 2e8)
        r = rng.uniform(0.005, 0.1)
        c = rng.uniform(1e-9, 2e-6)
        l = rng.uniform(1e-10, 4e-9)
        w = 2 * math.pi * f
        a = complex(r, 0.6e-9 * w)
        z = complex(0.01, w * l - 1 / (w * c))
        p = a * z / (a + z)
        case(
            "bypass",
            dict(
                op="multiport",
                r_ohm=[[r]],
                l_h=[[0.6e-9]],
                source_r_ohm=0,
                source_l_h=0,
                hz=[f],
                detail=True,
                caps=[dict(port=0, farads=c, esr_ohm=0.01, esl_h=l, mount_h=0)],
            ),
            {"z.0.0.0": [p.real, p.imag]},
        )
    for j in range(24):
        er = rng.uniform(1, 7)
        d = rng.choice([50, 100, 200])
        w = rng.choice([200, 400, 1000])
        # Perfect parallel plates with insulated left/right walls.
        case(
            "plate",
            dict(
                op="section_matrix",
                width_um=w,
                height_um=d,
                er=er,
                traces=[dict(x_um=0, width_um=w)],
                pitch_um=10,
                detail=True,
            ),
            {
                "c_f_m.0.0": 8.8541878128e-12 * er * w / d,
                "l_h_m.0.0": d / (w * 8.8541878128e-12 * 299792458**2),
            },
            1e-6,
            1e-20,
        )
    for j in range(24):
        c = rng.randint(1, 65)
        k = j % 3
        s = f"""[IBIS Ver] 3.2
[File Name] test.ibs
[File Rev] 1.0
[Component] A
[Manufacturer] Fixture
[Package]
R_pkg 10m 8m 12m
L_pkg 2n 1n 3n
C_pkg 2p 1p 3p
[Pin] signal_name model_name
1 D models
[Model Selector] models
out Mode
[Model] out
Model_type Output
C_comp {c}p {c - 1}p {c + 1}p
[Voltage Range] 3.3 3.0 3.6
[Pulldown]
0 0 0 0
2 40m 30m 50m
[Pullup]
0 0 0 0
2 -40m -30m -50m
[Ramp]
dV/dt_r 2/1n 2/2n 2/1n
dV/dt_f 2/1n 2/2n 2/1n
[End]
"""
        case(
            "ibis",
            dict(
                op="ibis",
                text=s,
                component="A",
                pin="1",
                model="out",
                corner=["typ", "min", "max"][k],
                bias_v=1,
            ),
            {
                "metrics.c_comp_f": (c + [0, -1, 1][k]) * 1e-12,
                "metrics.pulldown_a": [0.02, 0.015, 0.025][k],
            },
            1e-7,
            1e-18,
        )
    for j in range(16):
        n = rng.randint(1, 31)
        case(
            "reject",
            dict(
                op="touchstone",
                ports=2,
                text=f"# Hz S RI R 50\n{n} 0 0 1 0 1 0 0 0\n{n - 1} 0 0 1 0 1 0 0 0",
            ),
            {"error": "E_TOUCHSTONE"},
        )
    return {
        "seed": 190018,
        "tests": rows,
        "engineering": {
            "max_step": 0.01,
            "kcl_a": 1e-7,
            "energy_w": 1e-8,
            "fem_um": [2400, 1600, 1000, 650],
            "port_diameter_um": 300,
            "reference_hz": [1e6, 1e7, 1e8],
            "residual_gate": 1e-7,
            "budget_bytes": 2048,
        },
    }


if __name__ == "__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    data = (
        json.dumps(fixture(), ensure_ascii=True, separators=(",", ":")) + "\n"
    ).encode()
    path = ROOT / "oracles.json"
    if path.exists():
        assert path.read_bytes() == data
    else:
        path.write_bytes(data)
    print(len(fixture()["tests"]), hashlib.sha256(data).hexdigest())
