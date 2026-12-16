"""Independent PVT-domain tests for an already authenticated fitted-clock row."""

from fractions import Fraction as F
from math import isfinite


def fitted_domain(t, crystal, shunt):
    """Rebuild reference-component corners. These do not predict mounted CL."""
    p, limits = crystal["parameters"], crystal["limits"]
    part = shunt["parameters"]
    cold, hot = t["conditions"]["ambient_c"]
    cap = part["c_f"] * 1e12
    tol = part["tolerance_pct"] * 0.01
    shift = part["tcr_ppm_per_k"] * 1e-6 * max(abs(cold - 25), abs(hot - 25))
    shunts = [cap * (1 + s * tol) * (1 + s * shift) for s in (-1, 1)]
    rows = [r for r in t["trials"] if r["mpn"] == t["current"]["mpn"]]
    if not (
        len(rows) == 1
        and rows[0]["unchanged"] is True
        and rows[0]["target_pf"]
        == t["startup_at_rated_load"]["load_pf"]
        == p["load_pf"]
        and rows[0]["cap_corners_pf"] == shunts
        and rows[0]["cap_pf"] == cap
        and part["dielectric"] == "C0G"
        and 0 <= tol < 1
        and 0 <= shift < 1
        and shunt["limits"]["ta_c"][0] <= cold <= hot <= shunt["limits"]["ta_c"][1]
        and limits["drive_max_uw"] == t["drive"]["max_uw"]
        and p["frequency_hz"] == t["contract"]["limits"]["hse_hz"]
    ):
        raise ValueError("inconsistent fitted crystal or shunt selection")
    return dict(
        rated_load_pf=p["load_pf"],
        ambient=[cold, hot],
        rail=t["contract"]["limits"]["rail_v"],
        ta=limits["ta_c"],
        max_esr=limits["esr_max_ohm"],
        max_c0=limits["c0_max_pf"],
        shunt=shunts,
    )


def applicability(e, band, fitted):
    """Validity limits contract, observed ranges expand. Compare exactly."""
    if not e:
        return [], False

    def finite(x):
        return type(x) in (int, float) and isfinite(x)

    def inside(name, v):
        if name not in e or not v:
            return False
        a, b, err = e[name]
        lo, hi = v
        return (
            all(finite(x) for x in (lo, hi, a, b, err))
            and err >= 0
            and (name == "pvt_ambient_c" or F(a) + F(err) >= 0)
            and F(a) + F(err) <= F(lo) <= F(hi) <= F(b) - F(err)
        )

    def positive(name):
        v = band.get(name)
        return v if v and v[0] > 0 else None

    def common(d):
        ambient = d["ambient"]
        reference = d["rated_load_pf"]
        return (
            d["ta"][0] <= ambient[0] <= ambient[1] <= d["ta"][1]
            and all(
                finite(v) and v > 0
                for v in (
                    reference,
                    d["max_esr"],
                    d["max_c0"],
                    d["rail"][0],
                    d["shunt"][0],
                )
            )
            and e.get("rated_load_pf") == [reference, reference, 0]
            and inside("pvt_ambient_c", ambient)
            and inside("pvt_rail_v", d["rail"])
            and inside("pvt_input_shunt_pf", d["shunt"])
            and inside("pvt_output_shunt_pf", d["shunt"])
            and inside("pvt_c0_pf", [0, d["max_c0"]])
            and inside("pvt_esr_ohm", [0, d["max_esr"]])
        )

    gaps = []
    load, hz = positive("load_pf"), positive("mounted_hz")
    ctx = fitted is not None and common(fitted)
    freq = inside("frequency_load_pf", load) and hz is not None
    drive = (
        inside("drive_load_pf", load)
        and inside("drive_hz", hz)
        and "drive_uw" in band
        and band["drive_uw"][0] >= 0
        and band["drive_uw"][1] > 0
    )
    if not ctx:
        gaps.append("oscillator_pvt_context")
    if not freq:
        gaps.append("frequency_load_domain")
    if not (inside("startup_load_pf", load) and inside("startup_hz", hz)):
        gaps.append("startup_load_frequency_domain")
    if not drive:
        gaps.append("drive_load_frequency_domain")
    return gaps, ctx and freq and drive
