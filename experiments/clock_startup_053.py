"""Independent gain, drive and component constraints for F072 HSE.

This is an interval and sensitivity analysis, not a startup simulation.
"""

from argparse import ArgumentParser
from copy import deepcopy
from math import pi, sqrt, isfinite
import json
from pathlib import Path
from clock_copper_053 import artwork, inspect, CAPS
from clock_feedback_053 import FAMILY, catalogs, need, one, packet, reconstruction

F = 8e6
SRCS = {
    "oscillator": "https://www.st.com/resource/en/application_note/cd00221665.pdf#page=13",
    "voltage_method": "https://www.st.com/resource/en/application_note/cd00221665.pdf#page=16",
    "mcu": "https://www.st.com/resource/en/datasheet/stm32f072c8.pdf#page=68",
    "fitted": "https://abracon.com/Resonators/ABM7.pdf#page=1",
    "ABLS": "https://abracon.com/Resonators/ABLS.pdf#page=1",
    "ABMM": "https://abracon.com/Resonators/ABMM.pdf#page=1",
}


def window(f, cl, c0, gm, esr, max_uw, node_pf, shunt_pf):
    for n in (f, cl, c0, gm, esr, max_uw, node_pf, shunt_pf):
        need(isfinite(n) and n > 0, "positive finite physical quantities")
    w = 2 * pi * f
    g = gm / 1000
    factor = 4 * (w * (cl + c0) * 1e-12) ** 2
    start = g / (esr * factor)
    extra = g / (5 * factor) - esr
    initial = 1 / (w * shunt_pf * 1e-12)
    ceiling = sqrt(max_uw * 1e-6 / esr)
    voltage = ceiling / (w * node_pf * 1e-12)

    def at(vpp):
        current = w * node_pf * 1e-12 * vpp / sqrt(8)
        p = 1e6 * esr * current**2
        return dict(assumed_vpp=vpp, ma_rms=1000 * current, uw=p, inside=p <= max_uw)

    return dict(
        hz=f,
        load_pf=cl,
        shunt_bound_pf=c0,
        esr_ohm=esr,
        drive_uw=max_uw,
        gm_min_ma_v=gm,
        gain_ratio=start,
        exceeds_five=start > 5,
        rexclusive_upper_ohm=extra,
        initial_rext_ohm=initial,
        gain_with_initial_rext=g / ((esr + initial) * factor),
        load_exclusive_upper_pf=sqrt(g / (20 * esr)) / w * 1e12 - c0,
        iq_limit_ma=ceiling * 1e3,
        node_pf=node_pf,
        osc_in_vrms_limit=voltage,
        osc_in_sine_vpp_limit=sqrt(8) * voltage,
        sine_tests=[at(v) for v in (2.0, 3.399, 3.999, 5.8)],
        node_pf_limit_at_3v399pp=1e12 * ceiling * sqrt(8) / (w * 3.399),
    )


def obstacles(d, crystal, dim):
    # Rectangles only, same center, no automated replacement or routing.
    def radius(p, degree, margin):
        a, b = p
        if degree % 180:
            a, b = b, a
        return [a / 2 + margin, b / 2 + margin]

    pkg = crystal["package"]
    result = []
    for angle in (0, 90):
        contacts = []
        for v in d["board"]["parts"]:
            if v["id"] == crystal["id"] or v["bottom"]:
                continue
            k = v["package"]
            need(k.get("body_offset", [0, 0]) == [0, 0], "shifted origin")

            def check(courtyard):
                r = radius(
                    dim, angle, (pkg["court"] + pkg["tolerance"]) if courtyard else 0
                )
                s = radius(
                    k["body"],
                    v["rot"],
                    (k["court"] + k["tolerance"]) if courtyard else 0,
                )
                return min(
                    a + b - abs(x - y)
                    for a, b, x, y in zip(r, s, crystal["at"], v["at"], strict=True)
                )

            if check(True) >= 0:
                contacts.append(
                    dict(
                        part=v["id"],
                        body_overlap_um=max(0, check(False)),
                        expanded_overlap_um=check(True),
                    )
                )
        result.append(dict(rotation_mod_180=angle, overlaps=contacts))
    return result


def cases(d, proof):
    t = d["timing"]
    need(
        d["mux"]["mpn"] == FAMILY and t["contract"]["positive_ppm"] == 55,
        "F072 profile",
    )
    need(
        t["startup_at_rated_load"]["gm_min_ma_v"] == 10
        and t["startup_at_rated_load"]["threshold"] == 5,
        "startup data",
    )
    need(t["drive"]["max_uw"] == 100 and t["drive"]["esr_max_ohm"] == 100, "resonator")
    need(
        t["drive"]["corner_ok"] is None
        and t["startup_at_rated_load"]["mounted_startup"] is None
        and not t["qualified"],
        "unverified system",
    )
    baseline = proof["load"]
    c = one(x for x in t["trials"] if x["mpn"] == t["current"]["mpn"])
    nominal, tol = CAPS[c["mpn"]]
    cap = nominal * (1 + tol) * 1.0015
    need(
        abs(c["cap_corners_pf"][1] - cap) < 1e-9 and c["mpn"] == baseline["mpn"],
        "fitted capacitance",
    )
    anchor = baseline["assumed_anchor_pf"]
    delta = baseline["plate_change_per_side_pf"]
    cl = max(baseline["estimated_pf"])
    # Three interpretations. They are mutually exclusive, never summed.
    nodes = {
        "an2867_equivalent_cs": cap + (cl - cap / 2) / 2,
        "an2867_separate_plate": cap + max(delta) + anchor / 2,
        "equal_shunt_realization": cap + max(delta) + 2 * anchor,
    }
    y = one(v for v in d["board"]["parts"] if v["mpn"] == proof["oscillator"]["part"])
    configs = []
    for label, esr, power, size, ambient, ppm in [
        ("fitted", 100, 100, [6200, 3700], [-40, 85], 55),
        ("ABLS", 80, 1000, [11400, 4700], [0, 70], 105),
        ("ABMM", 70, 500, [7000, 5000], [-10, 60], 105),
    ]:
        f = F * (1 + ppm * 1e-6)
        scenarios = {
            name: window(f, cl, 7.0, 10.0, esr, power, node, nominal)
            for name, node in nodes.items()
        }
        configs.append(
            dict(
                case=label,
                assumed_ambient_c=ambient,
                covers_0_75=ambient[0] <= 0 and ambient[1] >= 75,
                same_center_only_um=size,
                clearance=obstacles(d, y, size),
                scenarios=scenarios,
                fitted_at_current_revision=label == "fitted",
                approved_substitution=False,
            )
        )
    rated = window(F, 18, 7, 10, 100, 100, nodes["an2867_separate_plate"], nominal)
    need(
        abs(rated["gain_ratio"] - t["startup_at_rated_load"]["gain_ratio"]) < 1e-10,
        "rated gain",
    )
    return dict(
        sources=SRCS,
        nominal_load=rated,
        profiles=configs,
        condition=dict(
            anchor_pf=anchor,
            plate_change_pf=delta,
            cap_upper_pf=cap,
            estimated_cl_max_pf=cl,
            voltage_node_pf=nodes,
        ),
        startup_guaranteed=None,
        drive_guaranteed=None,
        qualified=False,
        measured=False,
        scope=[
            "AN2867 Rev25 sections 3.4-3.6. Equal capacitors, fundamental sine wave, modeled Ctot, no probe.",
            "Oscillator pin voltage and harmonics unknown. Sine amplitudes are sensitivities, not rails or measured limits.",
            "Gain threshold is an engineering screen. Startup time, motional Q, nonlinear current and actual board stray remain unknown.",
            "Additional resistance includes all loop series loss. No series part is added or prescribed.",
            "ABLS and ABMM use nominal family outlines, standard ratings and unchanged hypothetical load only. Pad and material changes require fresh evidence.",
        ],
    )


def controls(d, proof, out):
    failures = {}
    for label, patch in {
        "wrong_threshold": lambda t: t["startup_at_rated_load"].update(threshold=1),
        "lower_loss": lambda t: t["drive"].update(esr_max_ohm=40),
        "overdrive": lambda t: t["drive"].update(max_uw=1000),
        "fitted_claim": lambda t: t["startup_at_rated_load"].update(
            mounted_startup=True
        ),
        "excitation_claim": lambda t: t["drive"].update(corner_ok=True),
        "wrong_gain": lambda t: t["startup_at_rated_load"].update(gain_ratio=20),
    }.items():
        copy = deepcopy(d)
        patch(copy["timing"])
        try:
            cases(copy, proof)
        except ValueError as exc:
            failures[label] = str(exc)
        else:
            raise AssertionError(label)
    # Cross-check thresholds using a separate uniform time-grid estimate of
    # capacitor RMS current from the derivative of the sine wave.
    from math import sin, fsum

    samples = 4096
    error = 0.0
    for candidate in out["profiles"]:
        for q in candidate["scenarios"].values():
            f = q["hz"]
            h = 1 / (samples * f)
            v = q["osc_in_sine_vpp_limit"] / 2

            def ac(j):
                return v * sin(2 * pi * j / samples)

            iq = [
                (ac(j + 1) - ac(j - 1)) * q["node_pf"] * 1e-12 / (2 * h)
                for j in range(samples)
            ]
            power = 1e6 * q["esr_ohm"] * fsum(a * a for a in iq) / samples
            error = max(error, abs(power / q["drive_uw"] - 1))
            for scale in (0.999, 1.001):
                gain = (
                    q["gm_min_ma_v"]
                    * 0.001
                    / (
                        4
                        * (q["esr_ohm"] + q["rexclusive_upper_ohm"] * scale)
                        * (2 * pi * f * 1e-12 * (q["load_pf"] + q["shunt_bound_pf"]))
                        ** 2
                    )
                )
                need((gain > 5) == (scale < 1), "startup boundary")
                need(
                    (power * scale**2 < q["drive_uw"]) == (scale < 1), "drive boundary"
                )
    need(error < 1e-6, "derivative convergence")
    return dict(
        rejected=failures, central_difference_samples=samples, max_relative_error=error
    )


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("--package", type=Path, required=True)
    p.add_argument(
        "--library", type=Path, default=Path(__file__).resolve().parents[1] / "library"
    )
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--mutate", action="store_true")
    a = p.parse_args()
    board, inputs = packet(a.package)
    reconstruction(board, catalogs(a.library, None))
    copper = inspect(board, *artwork(a.package))
    report = cases(board, copper)
    report["inputs"] = inputs
    if a.mutate:
        report.update(controls(board, copper, report))
    with a.out.open("x", encoding="utf8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")
    print(
        inputs["revision"],
        len(report.get("rejected", {})),
        report.get("max_relative_error"),
    )
