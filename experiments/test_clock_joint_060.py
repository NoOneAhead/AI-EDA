"""Integrated frozen-package tests and synthetic negative controls for the distributed timing gate."""

import argparse
from copy import deepcopy
from fractions import Fraction as F
import importlib.util
import json
from pathlib import Path
import clock_joint_060 as joint

need = joint.need
svc = joint.svc
spatial = joint.spatial


def synthetic(t):
    # Never stored in the installed-source registry. Numeric scope test only.
    bands = dict(
        bus_pf=[120, 120],
        absolute_tick_ns=[31.25, 31.25],
        filter_ns=[62.5, 62.5],
        rise_ns=[149, 227],
        fall_ns=[32, 300],
        output_fall_ns=[32, 250],
        controller_vdd_v=[3.21, 3.38],
        scl_pull_v=[3.21, 3.38],
        sda_pull_v=[3.21, 3.38],
        peer_vdd_v=[3.21, 3.38],
        logic_low_margin_v=[0.1, 0.2],
        logic_high_margin_v=[0.1, 0.2],
    )
    for p in spatial.LINES:
        for k, v in dict(
            rise_ns=[149, 227],
            fall_ns=[32, 300],
            output_fall_ns=[32, 250],
            wide_ns=[149, 229],
            wide_fall_ns=[32, 300],
            release_ns=[35, 90],
            release_to_high_ns=[250, 307],
            recross_margin_ns=[1, 2],
        ).items():
            bands[p + "_" + k] = v
    cfg = deepcopy(t)
    z = cfg["contract"]["clock_tree"]["selected"]
    z.update(presc=0, dnf=2, sclh=23, scll=47, sdadel=6, scldel=13)
    need(spatial.required() == bands.keys(), "field manifest")
    need(spatial.requalify(cfg, bands) == ([149, 227], False), "reviewed edge coverage")
    for field in bands:
        other = {k: v for k, v in bands.items() if k != field}
        need(spatial.requalify(cfg, other) is None, "missing " + field)
    invalid = {
        "scl_wide_ns": [149, 280],
        "sda_wide_ns": [149, 272],
        "scl_wide_fall_ns": [32, 325],
        "sda_release_to_high_ns": [250, 550],
        "scl_release_ns": [0, 90],
        "scl_rise_ns": [148, 226],
        "sda_recross_margin_ns": [0, 2],
        "peer_vdd_v": svc.fitted.enclosure(3.201, 3.399, 1e-30),
        "scl_pull_v": [3.2, 3.3],
        "filter_ns": [62.49, 62.5],
        "scl_output_fall_ns": svc.fitted.enclosure(32, 250, 1e-30),
        "bus_pf": svc.fitted.enclosure(120, 120, 1e-30),
    }
    for field, val in invalid.items():
        need(spatial.requalify(cfg, bands | {field: val}) is None, "invalid " + field)
    registers = [
        [0, 0, 23, 47, 6, 13],
        [2, 0, 24, 46, 6, 13],
        [2, 0, 23, 47, 6, 11],
        [2, 0, 23, 47, 4, 13],
        [2, 0, 23, 48, 6, 13],
    ]
    for row in registers:
        fake = deepcopy(cfg)
        fake["contract"]["clock_tree"]["selected"].update(
            dict(zip(joint.KEYS, row, strict=True))
        )
        need(spatial.requalify(fake, bands) is None, "wrong counter")
    fitted = importlib.util.spec_from_file_location(
        "under_test", Path(__file__).with_name("clock_fitted_055.py")
    )
    checker = importlib.util.module_from_spec(fitted)
    fitted.loader.exec_module(checker)
    original = t["contract"]["fitted_proof"]
    output = checker.score(t, original["bounds"], original["rated_only"])
    for k, v in output.items():
        svc.same(original[k], v, "historical " + k)
    trial = {k: [*v, 0] for k, v in bands.items()}
    rated = original["rated_only"]
    clean = checker.score(cfg, trial, rated)
    need(
        "physical_400khz_service" in clean["missing"]
        and "actual_fall_and_filter" not in clean["missing"]
        and clean["m07"]["status"] == "UNKNOWN"
        and clean["m07"]["guaranteed_hz"] is None,
        "source gate",
    )
    trial.pop("scl_release_ns")
    trial["logic_high_margin_v"] = [-0.1, 0.2, 0]
    trial["sda_output_fall_ns"] = [32, 250, 1e-30]
    bad = checker.score(cfg, trial, rated)
    need(
        "distributed_edge_context" in bad["missing"]
        and bad["violations"] == ["logic_high_margin_v", "sda_output_fall_ns"]
        and bad["m07"]["status"] == "FAIL",
        "negative evidence lost",
    )
    return len(bands) + len(invalid) + len(registers)


def audit(package, receipt):
    data = joint.audit(package, receipt)
    p = joint.release.audit(package, receipt)
    q = svc.load(package)
    t = q["source"]["timing"]
    need(p["identity"] == data["identity"], "mixed version")
    count = synthetic(t)
    rejections = []

    def reject(key, action):
        try:
            action()
        except (KeyError, ValueError):
            rejections.append(key)
        else:
            raise AssertionError(key)

    reject("wrong package", lambda: joint.audit(package, "0" * 64))
    for path, value in [
        (["regulation", "output_tolerance"], 0.04),
        (["supply_audit", "output_spec_v"], [2.9, 3.6]),
        (["supply_audit", "input_connector_v"], [4.5, 5.5]),
        (["supply_audit", "regulator_id"], "ghost"),
        (
            ["timing", "contract", "fitted_proof", "bounds"],
            {"scl_rise_ns": [180, 190, 0]},
        ),
        (["timing", "contract", "clock_tree", "selected", "scldel"], 1000),
        (["timing", "contract", "fitted_proof", "binding", "rail_v"], [2, 5]),
        (
            ["timing", "contract", "fitted_proof", "source"],
            {"scope": "installed_pvt_addressed"},
        ),
    ]:
        other = deepcopy(q["source"])
        obj = other
        for name in path[:-1]:
            obj = obj[name]
        obj[path[-1]] = value
        reject(str(path), lambda: joint.anchor(other, p))
    fake = deepcopy(data)
    fake["reviewed"]["addressed_evidence"] = {"guaranteed_hz": 400000}
    reject("credit transfer", lambda: svc.same(data, fake, "role"))
    fake = deepcopy(data)
    fake["identity"]["routes_sha256"] = "0" * 64
    reject("copper", lambda: svc.same(data, fake, "mixed routes"))
    fake = deepcopy(data)
    fake["conditional"]["independent_initial"]["scl"]["fall_ns"] = [0, 0]
    reject("ignored fall", lambda: svc.same(data, fake, "fall"))
    bad = deepcopy(p)
    bad["lines"][0]["fitted"]["pull_to"] = "VEXT"
    reject("wrong rail", lambda: joint.anchor(q["source"], bad))
    # Counterfactual edge distributions are injections only.
    row = dict(dnf=2, presc=0, sclh=23, scll=47, sdadel=6, scldel=13)

    def calc(rise, wide, fall):
        line = joint.Line(
            (F(149), F(rise)),
            F(wide),
            F(36),
            F(310),
            (F(32), F(fall)),
            F(fall),
            (F(32), F(250)),
        )
        return joint.evaluate(row, joint.ticks(55, F(0)), (line, line), F(32), F(32))

    narrow, slow, fall = calc(227, 229, 300), calc(273, 306, 300), calc(227, 229, 350)
    need(
        narrow["margins"]["early_high"] > 0 > slow["margins"]["early_high"]
        and slow["cross_room"] < 0 < slow["low_room"]
        and slow["extra"]["p639_guard"] < 0
        and fall["margins"]["early_low"] < 0
        and fall["edges"]["scl_fall_max"] < 0,
        "active boundary",
    )
    need(
        joint.status(narrow)["addressed"]["window_in_model"]
        and not joint.status(narrow)["controller"]["passage_in_model"],
        "role separation",
    )
    need(
        narrow["times"]["an4235_hz"][1] < narrow["zero_fall_upper"] < 400000,
        "finite service",
    )
    return dict(
        synthetic_rejections=count,
        package_and_report_rejections=len(rejections),
        matched_native_counts={
            k: v["feasible_exact"] for k, v in data["native"].items()
        },
        identity=data["identity"]["revision"],
        status=data["status"],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--expect-receipt", required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            audit(args.package, args.expect_receipt), allow_nan=False, sort_keys=True
        )
    )
