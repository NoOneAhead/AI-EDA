"""Test the M06 admission box without ever writing a reviewed source."""

import argparse
from copy import deepcopy
from pathlib import Path
import json
import sys

# May run from an isolated overlay. Installed use expects the project root as cwd.
sys.path.append(str(Path("experiments").resolve()))
import clock_fitted_055 as fitted  # noqa: E402
import clock_feedback_053 as input_reader  # noqa: E402
from clock_applicability_060 import fitted_domain  # noqa: E402

need = fitted.need


def fixture(domain, rated):
    """A numerical fixture only. Its load and domains are not board claims."""
    cl = domain["rated_load_pf"]
    f = sum(rated["hz"]) / 2
    g = rated["gain_above"]
    w = rated["drive_max_uw"]
    e = {
        "load_pf": [cl + 1, cl + 2],
        "mounted_hz": [f - 1, f + 1],
        "startup_gain": [g + 1, g + 2],
        "drive_uw": [w / 2, w],
        "pvt_ambient_c": domain["ambient"],
        "pvt_rail_v": domain["rail"],
        "pvt_input_shunt_pf": domain["shunt"],
        "pvt_output_shunt_pf": domain["shunt"],
        "pvt_esr_ohm": [0, domain["max_esr"]],
        "pvt_c0_pf": [0, domain["max_c0"]],
        "rated_load_pf": [cl, cl],
        "frequency_load_pf": [cl + 1, cl + 2],
        "startup_load_pf": [cl + 1, cl + 2],
        "drive_load_pf": [cl + 1, cl + 2],
        "startup_hz": [f - 1, f + 1],
        "drive_hz": [f - 1, f + 1],
    }
    return {k: [*v, 0] for k, v in e.items()}


def controls(t, domain, rated):
    e = fixture(domain, rated)
    a, b, c = e["rated_load_pf"]
    hz = e["mounted_hz"][0]
    hits = []

    def check(label, sample, ctx=domain, want="UNKNOWN", drive=None):
        result = fitted.score(t, sample, rated, ctx)
        m = result["m06"]
        need(m["status"] == want, label)
        need(
            result["m07"]["status"] == "UNKNOWN"
            and result["m07"]["guaranteed_hz"] is None,
            label + " service",
        )
        if drive is not None:
            need(m["drive_limit_verified"] is drive, label + " drive")
        if want != "PASS":
            hits.append(label)
        return result

    check("covered numerical sample", e, want="PASS", drive=True)
    check("unbound", e, None)
    check(
        "positive load only",
        {k: e[k] for k in ("load_pf", "mounted_hz", "startup_gain", "drive_uw")},
    )
    check(
        "temperature",
        e,
        domain | {"ta": [domain["ambient"][0] + 1, domain["ambient"][1]]},
    )
    for k in e:
        check("omit " + k, {name: v for name, v in e.items() if name != k})
    for k in ("frequency_load_pf", "startup_load_pf", "drive_load_pf"):
        check("CL is only a point " + k, e | {k: [a, b, c]})
    for k in (
        "frequency_load_pf",
        "startup_load_pf",
        "drive_load_pf",
        "startup_hz",
        "drive_hz",
        "load_pf",
        "mounted_hz",
        "pvt_ambient_c",
        "pvt_rail_v",
        "pvt_input_shunt_pf",
        "pvt_output_shunt_pf",
    ):
        for err in (5e-324, 1e-30):
            check("round " + k + str(err), e | {k: [*e[k][:2], err]})
    for k, v in {
        "load_pf": [1.0, 1.0, 0.0],
        "frequency_load_pf": [-1.0, a + 3, 0.0],
        "rated_load_pf": [a - 1, b + 1, 0.0],
        "pvt_esr_ohm": [1.0, domain["max_esr"], 0.0],
        "pvt_c0_pf": [0.0, domain["max_c0"] / 2, 0.0],
        "startup_hz": [hz + 1, hz + 2, 0.0],
        "drive_hz": [hz, hz + 1, 0.0],
        "drive_uw": [0.0, 0.0, 0.0],
    }.items():
        check("stale " + k, e | {k: v})
    partial = check("missing drive domain", e | {"drive_load_pf": [a, b, c]})
    need(partial["m06"]["drive_limit_verified"] is None, "unsupported drive verdict")
    unsafe = check(
        "true violation despite missing coverage",
        e
        | {
            "startup_gain": [1.0, 2.0, 0.0],
            "drive_uw": [1.0, rated["drive_max_uw"], 1e-30],
        },
        None,
        "FAIL",
        False,
    )
    need(
        unsafe["violations"] == ["drive_uw", "startup_gain"],
        "lost independent violations",
    )
    return hits


def source_controls(result, domain):
    # Test the parser and binding in memory, never create a registry file.
    key = result["binding"]
    row = dict(
        binding=key,
        bounds=fixture(domain, result["rated_only"]),
        source=dict(
            kind="validated_interval_model",
            scope="installed_pvt_self_clocked",
            sha256="a" * 64,
            locator="synthetic parser control",
            url="https://example.invalid/control",
        ),
    )
    deck = {"reviewed": [row]}
    parsed = fitted.review(deck, key)
    need(
        all(type(x) is float for band in parsed["bounds"].values() for x in band),
        "Rust output normalization",
    )
    hits = []
    for field in (
        "controller",
        "crystal",
        "shunt",
        "rated",
        "board_sha256",
        "routes_sha256",
        "conditions",
        "rail_v",
        "counters",
    ):
        need(not fitted.review(deck, key | {field: None}), "accepted mixed " + field)
        hits.append("mixed " + field)
    partial = deepcopy(row)
    del partial["bounds"]["drive_hz"]
    complement = deepcopy(row)
    complement["bounds"] = {"drive_hz": row["bounds"]["drive_hz"]}
    try:
        fitted.review({"reviewed": [partial, complement]}, key)
    except ValueError:
        hits.append("spliced sources")
    else:
        raise AssertionError("spliced sources")
    return hits


def run(package, expected_receipt):
    need(
        input_reader.sha(package / "receipt.json") == expected_receipt,
        "untrusted package",
    )
    source, ids = input_reader.packet(package)
    t = source["timing"]
    result = fitted.audit(source, required=True)
    hse = input_reader.read(fitted.LIB / "hse" / "parts.json")
    card = hse["parts"][t["contract"]["crystal"]]
    part = t["current"]["mpn"]
    vendor = (
        input_reader.read(fitted.LIB / "mcu_carrier" / "parts.json")
        if part in hse["interfaces"]["imports"]["mcu_carrier"]
        else hse
    )
    shunt = vendor["parts"][part]
    domain = fitted_domain(t, card, shunt)
    hits = controls(t, domain, result["rated_only"])
    hits.extend(source_controls(result, domain))
    for key in ("cap_corners_pf", "target_pf", "unchanged"):
        fake = deepcopy(t)
        row = next(x for x in fake["trials"] if x["mpn"] == fake["current"]["mpn"])
        row[key] = {"cap_corners_pf": [1, 2], "target_pf": 0, "unchanged": False}[key]
        try:
            fitted_domain(fake, card, shunt)
        except ValueError:
            hits.append("swapped trial " + key)
        else:
            raise AssertionError(key)
    # Even a complete-looking inline report cannot supply a registry row.
    fake = deepcopy(source)
    fake["timing"]["contract"]["fitted_proof"]["bounds"] = fixture(
        domain, result["rated_only"]
    )
    try:
        fitted.audit(fake, required=True)
    except ValueError:
        hits.append("self assertion")
    else:
        raise AssertionError("inline evidence accepted")
    return dict(
        inputs=ids,
        registry=result["registry_sha256"],
        rated_context=domain,
        planar_pressure_only_pf=t["current"]["corner_pf"],
        m06=result["m06"],
        m07=result["m07"],
        missing=result["missing"],
        hardware=result["hardware"],
        negative_controls=len(hits),
        rejected=hits,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--expect-receipt", required=True)
    args = parser.parse_args()
    fitted.LIB = Path("library").resolve()
    fitted.REGISTRY = fitted.LIB / "timing" / "fitted_clock.json"
    print(
        json.dumps(
            run(args.package, args.expect_receipt), allow_nan=False, ensure_ascii=False
        )
    )
