"""Reference inputs and analytic answers. Never import engine results."""

import hashlib
import json
import math
import random
from pathlib import Path

p = Path("examples/power20/oracles.json")
r = random.Random(201219)
cases = []


def put(key, q, expect, atol=2e-10, rtol=2e-7):
    cases.append(
        dict(id=f"{key}-{len(cases):03}", q=q, expect=expect, atol=atol, rtol=rtol)
    )


for j in range(16):
    a = r.uniform(0.38, 1.9)
    v = r.uniform(18, 30)
    f = r.uniform(320e3, 800e3)
    t = r.uniform(5, 105)
    R = r.uniform(0.005, 0.2)
    w = r.uniform(0.01, 2)

    def loss(kind, ans, **kw):
        put(
            kind,
            dict(op="loss", kind=kind, temp_c=t, basis="reference SI", **kw),
            {"metrics.loss_w": ans},
        )

    loss("ldo", 5 * (a + 4e-5) - 3.3 * a, vin_v=5, out_v=3.3, amps=a, iq_a=4e-5)
    loss(
        "fet",
        R * (1 + 0.004 * (t - 25)) * a * a + 0.5 * v * a * 18e-9 * f + 10 * 11e-9 * f,
        amps=a,
        r_ohm=R,
        alpha_k=0.004,
        vds_v=v,
        edge_a=a,
        hz=f,
        rise_s=8e-9,
        fall_s=10e-9,
        qg_c=11e-9,
        gate_v=10,
    )
    loss(
        "diode",
        a * 0.4 + 11e-9 * f * v,
        amps=a,
        vf_v=0.4,
        qrr_c=11e-9,
        reverse_v=v,
        hz=f,
    )
    loss(
        "inductor",
        R * (a * a + 0.25**2 / 12) + 0.11,
        amps=a,
        dcr_ohm=R,
        ripple_pp_a=0.25,
        core_w=0.11,
    )
    loss("mlcc", a * a * R, ripple_rms_a=a, esr_ohm=R)
    loss("contact", a * a * R, r_ohm=R, amps=a)
    loss(
        "wave",
        v * a * 0.5,
        period_s=2 / f,
        samples=[[0, v, 0], [1 / f, v, a], [2 / f, v, 0]],
    )
    put(
        "curve",
        dict(
            op="curve",
            x=[t, a],
            axes=[[0, 125], [0, 2]],
            values=[1, 5, 1.5, 5.5],
            unit="ohm",
            basis="affine interpolation",
        ),
        {"metrics.value": 1 + 2 * a + 0.004 * t},
    )
    put(
        "buck",
        dict(
            op="converter",
            kind="sync",
            vin_v=v,
            out_v=5,
            amps=a,
            hz=f,
            l_h=22e-6,
            c_f=33e-6,
            esr_ohm=R,
            basis="ideal test",
        ),
        {
            "metrics.ripple_pp_a": 5 * (1 - 5 / v) / f / 22e-6,
            "metrics.duty": 5 / v,
            "metrics.output_w": 5 * a,
        },
    )
    tree = dict(
        op="tree",
        vin_v=12,
        basis="analytical two stages",
        stages=[
            dict(id="B", kind="efficiency", out_v=5, efficiency=0.9),
            dict(id="L", kind="ldo", out_v=3.3, parent="B", iq_a=1e-5),
        ],
        loads=[dict(id="load", rail="L", amps=a, external=True)],
    )
    put(
        "chain",
        tree,
        {
            "metrics.input_w": 5 * (a + 1e-5) / 0.9,
            "metrics.external_w": 3.3 * a,
            "metrics.devices_w": 5 * (a + 1e-5) / 0.9 - 3.3 * a,
        },
    )
    put(
        "derating",
        dict(op="stress", rating=2, applied=a, factor=0.8, basis="screen", unit="A"),
        {"metrics.margin": 1.6 - a},
    )
    g = r.uniform(0.02, 0.3)
    c = r.uniform(1, 20)
    net = dict(
        op="heat",
        ambient_c=20,
        boundary_w_k=[g],
        capacity_j_k=[c],
        watts=[w],
        basis="one node",
    )
    put("convection", net, {"metrics.max_c": 20 + w / g})
    put(
        "sink",
        dict(
            net,
            capacity_j_k=[c, c],
            watts=[w, 0],
            boundary_w_k=[0, g],
            links=[[0, 1, 1 / R]],
        ),
        {"metrics.max_c": 20 + w * (R + 1 / g)},
    )
    dt = 0.6 * c / g
    put(
        "pulse",
        dict(
            net,
            schedule=[dict(seconds=dt, scale=1), dict(seconds=dt, scale=0)],
            step_s=dt / 256,
            tol_k=1e-4,
        ),
        {"metrics.end_c": 20 + w / g * (1 - math.exp(-0.6)) * math.exp(-0.6)},
        0.001,
        0.0003,
    )
    put(
        "feedback",
        dict(net, slope_w_k=[0.1 * g]),
        {"metrics.max_c": 20 + w / (0.9 * g)},
        1e-5,
    )
    put("runaway", dict(net, slope_w_k=[1.01 * g]), {"error": "E_STABILITY"})
    put(
        "bar",
        dict(
            op="bars",
            temp_c=t,
            branches=[dict(length_um=40000, width_um=2000, thickness_um=35)],
        ),
        {"metrics.resistance_ohm": 1.724e-8 * (1 + 0.00393 * (t - 20)) * 20 / 35e-6},
    )
    b = [
        dict(length_um=1600, drill_um=d, plating_um=20) for d in [200 + j * 2, 400, 500]
    ]
    put(
        "vias",
        dict(op="barrel", branches=b),
        {"fractions.0": (220 + j * 2) / (1160 + j * 2)},
    )
    put(
        "reject",
        dict(
            op="curve",
            x=[t + 200],
            axes=[[0, 150]],
            values=[1, 2],
            unit="V",
            basis="bounded",
        ),
        {"error": "E_RANGE"},
    )
    for order in ["12_21", "21_12"]:
        s12 = a / 8
        s21 = v / 50
        pairs = [s12, s21] if order == "12_21" else [s21, s12]
        text = f"# Hz S RI R 50\n1 .05 0 {pairs[0]} 0 {pairs[1]} 0 .08 0\n"
        put(
            "twoport",
            dict(op="touchstone", ports=2, order=order, text=text, detail=True),
            {"s.0.0.1.0": s12, "s.0.1.0.0": s21},
        )
data = (
    json.dumps(
        dict(
            seed=201219,
            tests=cases,
            engineering=dict(
                electrical_w=1e-7,
                heat_w=1e-6,
                relative_mesh=0.01,
                thermal_k=0.02,
                mapping_w=1e-10,
                oracle_source="analytic and specified samples",
            ),
        ),
        separators=(",", ":"),
    ).encode()
    + b"\n"
)
p.parent.mkdir(parents=True, exist_ok=True)
if p.exists():
    assert p.read_bytes() == data
else:
    p.write_bytes(data)
print(len(cases), hashlib.sha256(data).hexdigest())
