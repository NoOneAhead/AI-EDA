"""Check actual branch identities and contradictory joint evidence offline."""

from copy import deepcopy
from pathlib import Path
import argparse
import json
from endpoint_rules_058 import need
from endpoint_controls_058 import synthetic
import mcu_io_060 as io
import contact_path_060 as model


def controls(pkg, receipt):
    pkg = Path(pkg)
    doc = io.base.read(pkg / "source.json")
    _, binding, trace = io.context(pkg, receipt)
    real = model.audit(pkg, receipt)
    old = io.audit(pkg, receipt)
    need(
        real["review_sha256"] == old["review"]["review_sha256"]
        and real["identity"] == old["binding"]["identity"],
        "wrong real record",
    )
    sample = synthetic(binding)

    def change(row, k, x):
        row["bands"][k]["interval"] = x if isinstance(x, list) else [x, x, 0]

    # Mathematically consistent static test intervals. No approved row is added.
    seed = deepcopy(sample)
    for k, x in {
        "NRST/closed_steady_ma": [1.21, 1.53, 0],
        "NRST/low_at_pin_v": [0.25, 0.62, 0],
        "BOOT0/closed_steady_ma": [1.40, 1.69, 0],
        "BOOT0/high_at_pin_v": [2.5, 3.1, 0],
    }.items():
        change(seed, k, x)
    log = {}

    def trial(label, row, status, reason=None, prior="PASS"):
        x = io.decide(binding, [row], trace)
        y = model.check(doc, binding, row)
        need(
            x["status"] == prior
            and y["status"] == status
            and (not reason or reason in y["pending"] + y["failed"]),
            (label, x["status"], y["status"], y["failed"], y["pending"]),
        )
        log[label] = dict(
            old=x["status"], check=y["status"], failed=y["failed"], pending=y["pending"]
        )

    trial("necessary_overlap", seed, "PASS")
    trial("historical_rule_fixture_only", sample, "FAIL")
    for pin in ("NRST", "BOOT0"):
        for name, key, value, expected in (
            ("current", "closed_steady_ma", 40, "series_limit"),
            ("wrong_supply", "supply_v", 11, "supply_intersection"),
            (
                "wrong_closed_level",
                "low_at_pin_v" if pin == "NRST" else "high_at_pin_v",
                0.15 if pin == "NRST" else 1.8,
                "pin_intersection",
            ),
        ):
            row = deepcopy(seed)
            change(row, pin + "/" + key, value)
            trial(pin + "_" + name, row, "FAIL", pin + "/" + expected)
        row = deepcopy(seed)
        del row["bands"][pin + "/reference_v"]
        trial(pin + "_missing", row, "UNKNOWN", pin + "/series_limit", "UNKNOWN")
        row = deepcopy(seed)
        change(row, pin + "/reference_v", 0.05001)
        trial(pin + "_outside", row, "UNKNOWN", pin + "/series_limit", "UNKNOWN")

    def reject(label, fn):
        try:
            fn()
        except ValueError as error:
            log[label] = dict(rejected=str(error))
            return
        raise ValueError("survived " + label)

    foreign = deepcopy(seed)
    foreign["binding"]["identity"]["routes_sha256"] = "0" * 64
    reject("wrong_copper", lambda: model.check(doc, binding, foreign))
    wrong = deepcopy(doc)
    leg = wrong["supply_audit"]["contacts"]["legs"][0]
    wrong["schematic"]["nets"][leg["leg"]].append("EXTRA.1")
    reject("branch_tap", lambda: model.check(wrong, binding, seed))
    wrong = deepcopy(doc)
    wrong["schematic"]["bom"][leg["series"]] = "OTHER"
    reject("wrong_bom", lambda: model.check(wrong, binding, seed))
    reject(
        "review_self_issued",
        lambda: io.base.catalog(dict(io.base.read(io.base.MANIFEST), reviewed=[seed])),
    )
    need(controls_copy(real) == model.audit(pkg, receipt), "unstable")
    return dict(
        real=real,
        actual_endpoint_status=old["review"]["status"],
        pending_count=len(old["review"]["pending"]),
        controls=log,
    )


def controls_copy(data):
    return json.loads(json.dumps(data, allow_nan=False))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("package")
    p.add_argument("--receipt", required=True)
    args = p.parse_args()
    print(json.dumps(controls(args.package, args.receipt), allow_nan=False, indent=2))
