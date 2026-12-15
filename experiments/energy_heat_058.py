"""A necessary sink bound under the explicit two-face convection model."""

from math import fsum, isfinite
from bank_pressure.selection import identity
from supply_trials_056 import need
import bank_heat_057 as heat


def capacity(size, h, max_rise, watts, vin, channels):
    need(
        len(size) == 2
        and all(type(d) is int and d > 0 for d in size)
        and type(channels) is int
        and channels > 0
        and all(
            type(x) in (float, int) and isfinite(x) and x > 0
            for x in (h, max_rise, vin)
        )
        and type(watts) in (float, int)
        and isfinite(watts)
        and watts >= 0,
        "energy boundary",
    )
    area = 2 * size[0] * size[1] * 1e-12
    allowed = h * area * max_rise
    head = allowed - watts
    need(all(isfinite(k) for k in (area, allowed, head)), "energy overflow")
    return dict(
        h_w_m2k=h,
        limit_k=max_rise,
        power_limit_w=allowed,
        signed_power_margin_w=head,
        necessary_h_w_m2k=watts / (area * max_rise),
        rise_floor_k=watts / (area * h),
        uniform_auxiliary_headroom_ua=head * 1e6 / (vin * channels),
        violates_even_without_copper_loss=head < -1e-10,
    )


def boundary(src, trial, row, book, cases, h_values, aux):
    b = row["repair"]["access"]["board"]
    results = []
    banks = trial["power_banks"]
    v = src["supply_audit"]["input_connector_v"][1]
    need(
        len(banks) > 0 and cases and len(set(cases)) == len(cases) and h_values,
        "boundary inventory",
    )
    for label in cases:
        heat0 = None
        for bias, shdn in aux:
            profile = dict(heat.DEFAULT, case=label, bias_ua=bias, enable_ua=shdn)
            values = list(heat.requests(src, trial, row, book, profile))
            need(
                len(values) == 16 and {m["index"] for m, q in values} == set(range(16)),
                "contact denominator",
            )
            meta, z = values[0]
            c = z["conditions"]
            need(
                all(
                    t["conditions"]["watts"] == c["watts"]
                    and t["conditions"]["max_rise_c"] == c["max_rise_c"]
                    and t["board"] == b
                    for m, t in values
                ),
                "contact heat varies",
            )
            power = fsum(c["watts"].values())
            if heat0 is None:
                need(bias == 0 and shdn == 0, "zero auxiliary baseline")
                heat0 = power
            heat.same(
                power,
                heat0 + len(banks) * v * (bias + shdn) * 1e-6,
                "supply power delta",
            )
            results.append(
                dict(
                    case=label,
                    kind="stress_only"
                    if label == "domain_pressure"
                    else "original_workload",
                    bias_ua=bias,
                    shdn_ua=shdn,
                    auxiliary_assumed=True,
                    contacts=len(values),
                    watts=power,
                    per_rail_a={k: a["amps"] for k, a in meta["contacts"].items()},
                    cooling=[
                        capacity(b["size"], h, c["max_rise_c"], power, v, len(banks))
                        for h in h_values
                    ],
                )
            )
    return results


def review(pkg, trials, *, h_values=(6, 7), aux=((0, 0), (4000, 3))):
    src, obj, book = heat.inputs(pkg, trials)
    cases = [r["id"] for r in src["physical"]["cases"]]
    need(len(cases) == 7 and "domain_pressure" not in cases, "original case count")
    result = []
    for t, row in zip(obj["alternatives"], obj["layout"], strict=True):
        pins = {}
        for n, b in t["power_banks"].items():
            limits = book["parts"][b["mpn"]]["limits"]
            pins[n] = dict(
                part=b["mpn"],
                maximum_ma=b["operating_max_ma"],
                continuous_junction_verified=limits["continuous_junction_verified"],
                ground_max_ua=limits["loaded_ground_max_ua"],
                shdn_max_ua=limits["shdn_work_upper_ua"],
                discrete_ground_samples_3v9=limits["ground_samples_at_3v9_ua"],
                shdn_sample_45v_ua=limits["shdn_sample_45v_ua"],
            )
        matrix = boundary(src, t, row, book, [*cases, "domain_pressure"], h_values, aux)
        result.append(
            dict(
                trial=identity(t),
                board=row["repair"]["access"]["key"],
                evidence=pins,
                size_um=row["repair"]["access"]["board"]["size"],
                observations=matrix,
            )
        )
    need(len(result) == 4, "layout count")
    return dict(
        rows=result,
        original_cases=len(cases),
        extra_pressure_cases=1,
        qualified=False,
        measured=False,
        operating_temperature_proven=False,
        scope="Necessary only. Device heat excluding nonnegative copper loss and ideal full area exposed on both sides. Discrete and assumed auxiliary currents do not guarantee continuous operating limits. No other sinks, package or junction model. A nonnegative margin does not prove compliance.",
    )


def controls():
    c = capacity((50000, 40000), 5, 25, 0.5, 5, 2)
    need(
        abs(c["rise_floor_k"] - 25) < 1e-12 and abs(c["signed_power_margin_w"]) < 1e-12,
        "units",
    )
    need(
        capacity((50000, 40000), 5, 25, 0.51, 5, 2)[
            "violates_even_without_copper_loss"
        ],
        "false admissible",
    )
    bad = []
    for key, val in (
        ("h", 0),
        ("max_rise", float("nan")),
        ("channels", 0),
        ("size", (0, 1)),
        ("watts", -1),
        ("vin", False),
    ):
        args = dict(size=(1, 1), h=1, max_rise=5, watts=1, channels=1, vin=1)
        args[key] = val
        try:
            capacity(**args)
        except ValueError:
            bad.append(key)
        else:
            raise ValueError("accepted invalid " + key)
    return bad
