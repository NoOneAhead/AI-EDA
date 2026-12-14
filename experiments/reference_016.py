"""Independent calculations. SI quantities, no constants read from Rust output."""

from math import pi, log10, isclose
from itertools import product
import numpy as np


def compare(req, r):
    n = req["channels"]
    a = r["analysis"]
    d = a["adc"]
    c = d["chain"]
    fw = r["fw"]
    net = r["net"]
    b = req["bus"]
    flags = {}

    def same(name, observed, ref, tol=1e-10):
        flags[name] = dict(
            expected=ref,
            observed=observed,
            passed=bool(
                isclose(observed, ref, abs_tol=tol, rel_tol=1e-7)
                if isinstance(ref, float)
                else observed == ref
            ),
        )

    gain = -1e5 / 47043
    pole = 500 / pi
    same("gain", c["gain"], gain)
    same("bias", c["dc_v"], 1.65)
    same("cutoff", c["cutoff_hz"], pole)
    for k, f in [("pass_db", 50), ("nyquist_db", 1000)]:
        same(k, c[k], -20 * log10(abs(1 / (1 + 1j * f / pole))))
    length = 2 * n * 8 + 6
    baud = 250000 if n <= 4 else 500000
    same("frame_bytes", a["link"]["frame_bytes"], length)
    same("fraction", a["link"]["fraction"], (length * 10 / baud + 40e-6) * 250)
    same("scan_us", d["scan_us"], (2 + 26 * n) * 0.25)
    ma = 50 + 75 + 6.8 + 1 + 0.5 * n
    same(
        "power_w",
        a["power"]["modes"]["peak"]["input_w"],
        5e-3 * (ma + 0.031 + 0.095 + n * 0.0165),
    )
    same(
        "rise_k", a["power"]["modes"]["peak"]["rise_k"], 150 * (ma * 1.7e-3 + 5 * 31e-6)
    )
    same("static_100k", d["static_100k_v"], 1.65 / (1 + 380e-5))
    # Check the Rust time-domain state transition against diagonalisation of
    # the nodal conductance matrix, both near the transient and at aperture.
    g = np.array([[1 / 380 + 0.001, -0.001], [-0.001, 0.001]])
    cap = np.diag([37e-12, 8e-12])
    eig, q = np.linalg.eig(np.linalg.solve(cap, g))

    def decay(t, x):
        return float(
            (q @ (np.exp(-t * eig) * np.linalg.solve(q, np.array([0.0, x]))))[1]
        )

    same("adc_rc", d["rc"]["hold_v_at_25ns"], decay(25e-9, -0.7 * gain), 1e-7)
    codes = []
    prev = 1.65 + gain * 0.35
    for x in np.linspace(1.3, 2, n):
        out = 1.65 + gain * (x - 1.65)
        prev = out + decay(13.5 / 4e6, prev - out)
        codes.append(round(prev * 4096 / 3.3))
    same("codes", d["codes"], codes)
    # Re-sum bounded errors via resistor ratio corners instead of Rust's algebra.
    drop = max(0.003, r["verification"]["power"]["metrics"]["max_drop_v"])
    tol = 0.0025
    ratios = [hi / lo for hi, lo in product([1 - tol, 1 + tol], repeat=2)]
    ng = 1 - gain
    err = 1.65 * ng * (tol + 0.0005 + 360e-6 + 30e-6 * n * 0.0165)
    err += (max(ratios) - 1 + 0.33 / 47000) * (-gain) * 0.35
    err += ng * (0.008 + drop)
    err += (1.65 - 0.35 * gain) * (3.3 / (3.3 * 0.985 - drop) - 1)
    err += (
        5.5 * 3.3 / 4096 + 380e-6 - 86e-6 * gain + abs(decay(13.5 / 4e6, -0.7 * gain))
    )
    same("total_mv", d["error"]["absolute_mv"], err * 1000)
    same(
        "clock",
        [fw["clock"][k] for k in ["psc", "arr", "extsel", "adc_hz"]],
        [0, 3999, 4, 4000000],
    )
    same("dma", fw["dma1"], dict(ADC1=1, TX=4, RX=5))
    same(
        "modules",
        sorted(r["ir"]["modules"]),
        sorted(
            [
                "analog/reference",
                "power/regulator",
                "power/indicator",
                "digital/RS485",
                "digital/reset",
                "digital/SWD",
                "digital/indicator",
                "digital/boot",
                "digital/core",
            ]
            + [
                f"analog/X{i}/{name}"
                for i in range(n)
                for name in [
                    "input",
                    "bias",
                    "amplifier",
                    "driver",
                    "protection",
                    "filter",
                ]
            ]
        ),
    )
    same(
        "pins", [fw["pins"][f"ADC{i}"] for i in range(n)], [f"PA{i}" for i in range(n)]
    )
    same(
        "rail",
        [
            net["bom"][ref]["pins"][pin]["net"]
            for ref, pin in [
                ("U1", "VDDA"),
                ("U1", "VSSA"),
                ("U3", "VCC"),
                ("V1", "OUT_F"),
                ("U2", "OUT"),
            ]
        ],
        ["VCC", "GND", "VCC", "VREF", "VCC"],
    )
    same(
        "termination",
        net["bom"].get("RT", {}).get("mpn"),
        "CRCW0805120RFKEA" if b["external_terminations"] == 1 else None,
    )
    return flags
