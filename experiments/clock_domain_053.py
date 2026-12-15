"""Invert STM32F072 target-mode timing limits for a bounded external SCL."""

from argparse import ArgumentParser
from fractions import Fraction as Q
from itertools import product
import json
from pathlib import Path

from clock_feedback_053 import catalogs, inspect, need, one, packet, sha


def window(z):
    d = z["dnf"]
    p = z["presc"] + 1
    sd, sc = z["sdadel"], z["scldel"]
    need(
        1 <= p <= 16 and all(isinstance(n, int) and 0 <= n <= 15 for n in (sd, sc, d)),
        "fields",
    )
    analog = z["analog_filter"]
    need(type(analog) is bool and (analog or d > 0), "spike suppression")
    af, bf = (50, 260) if analog else (0, 0)
    # RM0091 §§26.4.4, 26.4.7 and ES0223 §2.11.7. Require a full
    # 300 ns transition allowance even for the faster fitted lines.
    hold = sd * p + d + 3
    valid = hold + 1
    lower = dict(hold=Q(300 - af, hold), setup=Q(400, (sc + 1) * p))
    if not analog:
        lower["spike"] = Q(50, d)
    upper = dict(
        low=Q(1300 - bf, d + 4),
        high=Q(600),
        apb=Q(4 * 2500, 3),
        erratum=Q(100),
        valid=Q(900 - 300 - bf, valid),
        no_stretch_setup=Q(1300 - 300 - 100 - bf, valid),
    )
    a, b = max(lower.values()), min(upper.values())
    need(
        0 < a <= b and b < min(upper[k] for k in ("low", "high", "apb")),
        "empty or strict endpoint",
    )
    return a, b, lower, upper


def margins(z, fast, slow):
    p = z["presc"] + 1
    d = z["dnf"]
    out = []
    afs = [50, 260] if z["analog_filter"] else [0]
    for t, s, af in product([fast, slow], [2, 3], afs):
        validity = (s + d + z["sdadel"] * p + 1) * t + af
        out.append(
            dict(
                low=1300 - (4 + d) * t - af,
                high=600 - t,
                apb=Q(4 * 2500, 3) - t,
                erratum=100 - t,
                hold=validity - 300,
                valid=900 - validity - 300,
                no_stretch_setup=1300 - validity - 300 - 100,
                setup=(z["scldel"] + 1) * p * t - 400,
                spike=(0 if af else d * t - 50),
            )
        )
    return {k: min(v[k] for v in out) for k in out[0]}


def summary(z, source_sets):
    a, b, lo, hi = window(z)
    rows = []
    for name, fl, fh in source_sets:
        fast = 10**9 / fh
        slow = 10**9 / fl
        guard = min(fast - a, b - slow)
        gaps = margins(z, fast, slow)
        inside = guard >= 0
        need((min(gaps.values()) >= 0) == inside, "time-domain mismatch")
        rows.append(
            dict(
                source=name,
                frequency_hz=[float(fl), float(fh)],
                tick_ns=[float(fast), float(slow)],
                common_absolute_period_headroom_ns=float(guard),
                independent_corner_margins_ns={k: float(v) for k, v in gaps.items()},
                covered_by_target_model=inside,
            )
        )
    return dict(
        profile={
            k: z[k] for k in ("presc", "sdadel", "scldel", "dnf", "analog_filter")
        },
        exact_tick_ns=[str(a), str(b)],
        kernel_mhz=[float(1000 / b), float(1000 / a)],
        lower_ns={k: str(v) for k, v in lo.items()},
        upper_ns={k: str(v) for k, v in hi.items()},
        sensitivities=rows,
    )


def controls(z):
    a, b, _, _ = window(z)
    need(min(margins(z, a, b).values()) >= 0, "inclusive endpoints")
    need(min(margins(z, a - Q(1, 1000), b).values()) < 0, "1ps short")
    need(min(margins(z, a, b + Q(1, 1000)).values()) < 0, "1ps long")
    rejected = ["one_ps_short", "one_ps_long"]
    for label, item in [
        ("no_filter", dict(z, dnf=0, analog_filter=False)),
        ("negative_delay", dict(z, sdadel=-1)),
        ("no_setup", dict(z, scldel=0, presc=0)),
        ("illegal_divider", dict(z, presc=16)),
    ]:
        try:
            window(item)
        except ValueError:
            rejected.append(label)
            continue
        raise AssertionError(label)
    return rejected


def run(d, books, mutate):
    audit = inspect(d, books)
    need(
        audit["substitution"]["fitted"] and audit["external_scl_record_present"],
        "target not established",
    )
    port = one(p for p in d["mux"]["selected"] if p["unit"].startswith("I2C"))
    kernel = d["timing"]["conditions"]["i2c"]["binding"]["kernel"]
    need(
        kernel in books[0]["clocks"][port["unit"]].split(" or ")
        and kernel == {"I2C1": "SYSCLK", "I2C2": "PCLK"}[port["unit"]],
        "clock relationship",
    )
    header = one(q for q in d["board"]["parts"] if q["id"] == port["header"])
    for obj in port["assignments"].values():
        need(obj["net"] == header["bind"][str(obj["header_pin"])], "port binding")
    c = d["timing"]["contract"]
    z = c["clock_tree"]["selected"]
    ns = z["external_scl"]
    need(
        z["pclk_hz"] == z["hclk_hz"] == 32000000
        and z["ahb"] == z["apb1"] == 1
        and not z["analog_filter"],
        "source profile",
    )
    need(
        ns["external_hz"] == 400000
        and ns["nostretch"]
        and ns["mode"] == "addressed_7bit",
        "role",
    )
    need(not ns["peer_verified"] and ns["guaranteed_hz"] is None, "unverified source")
    ppm = Q(str(c["positive_ppm"])) / 10**6
    fs = Q(z["pclk_hz"])

    # No claim of a new source being fitted or qualified. The internal
    # oscillator bands are characterization at VDDA=3.3V only.
    def source(name, freq, div, mult, lo, hi):
        pll = books[0]["pll"]
        p = Q(freq, div)
        need(p * mult == fs and 0 < lo <= 1 <= hi, "derived source")
        low_in, high_in = pll["input_mhz"]
        low_out, high_out = pll["output_mhz"]
        need(low_in * 10**6 <= p * lo <= p * hi <= high_in * 10**6, "pll input")
        need(low_out * 10**6 <= fs * lo <= fs * hi <= high_out * 10**6, "pll output")
        return name, fs * lo, fs * hi

    hypotheses = [
        source(
            "HSE_rated_PLL",
            c["limits"]["hse_hz"],
            z["pre"],
            z["multiplier"],
            1 - ppm,
            1 + ppm,
        ),
        source("HSI8_div2_mul8_0_to_85C", 8000000, 2, 8, Q(981, 1000), Q(102, 100)),
        source(
            "HSI48_div6_mul4_minus10_to_85C",
            48000000,
            6,
            4,
            Q(959, 1000),
            Q(1037, 1000),
        ),
        ("HSI8_direct_after_CSS_nominal", Q(8000000), Q(8000000)),
    ]
    records = []
    for name, item in [
        ("selected", z),
        ("analog_target_only", dict(z, dnf=0, analog_filter=True)),
    ]:
        report = summary(item, hypotheses)
        report.update(name=name, rejected=controls(item) if mutate else [])
        records.append(report)
    return dict(
        schema="F0-target-window/1",
        unit=port["unit"],
        port=port["header"],
        pins={k: q["pin"] for k, q in port["assignments"].items()},
        target_external_scl_hz=ns["external_hz"],
        pclk_to_kernel_ratio=1,
        period_ns=ns["period_ns"],
        load_pf=audit["bus"]["bus_pf"],
        rise_ns=audit["bus"]["rise_30_70_ns"],
        scl_low_ns=ns["scl_low_interval_ns"],
        original_controller_model_hz=z["an4235_hz"],
        profiles=records,
        qualified=False,
        measured=False,
        service_hz=None,
        assumptions=[
            "External single-controller Fast-mode waveform with valid START, STOP, data, setup, hold and threshold levels.",
            "Addressed 7-bit target, run mode, no reload, no stretching, no simultaneous controller, preloaded transmit data and timely service.",
            "All kernel periods must meet the interval. Absolute period error is not guaranteed by cycle-to-cycle jitter.",
            "HSI and HSI48 scenarios are characterized only at VDDA 3.3 V. HSE startup, loaded frequency and UART error still require proof.",
            "Analog filter variant consumes the 50-260 ns AN4235 allowance. SCLL and SCLH do not define target speed.",
            "No achieved controller frequency, peer, output waveform or sustained throughput claim.",
        ],
        sources={k: v["sha256"] for k, v in books[0]["sources"].items()},
    )


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--package", required=True, type=Path)
    p.add_argument(
        "--library", type=Path, default=Path(__file__).resolve().parents[1] / "library"
    )
    p.add_argument("--vendor", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--mutate", action="store_true")
    a = p.parse_args()
    design, proof = packet(a.package)
    result = run(design, catalogs(a.library, a.vendor), a.mutate)
    result.update(
        inputs=proof,
        verified_pdf_hashes=bool(a.vendor),
        script_sha256=sha(Path(__file__)),
    )
    with a.out.open("x", encoding="utf8", newline="\n") as out:
        json.dump(result, out, indent=2, allow_nan=False)
        out.write("\n")
    print(proof["revision"], [v["kernel_mhz"] for v in result["profiles"]])


if __name__ == "__main__":
    main()
