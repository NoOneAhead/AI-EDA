"""Run a real package through the evidence gate, then test only synthetic envelopes.
No signatures, hardware, layout generation or board solve. The reviewed registry stays empty.
"""

from pathlib import Path
import sys
import json
import argparse
from copy import deepcopy
from tempfile import TemporaryDirectory
from unittest.mock import patch
from functools import partial

import m20_contact_055 as contact
import application_058 as app

HERE = Path(__file__).resolve().parent
# Some older source modules insert the experiments path while imported.
sys.path.insert(0, str(HERE))
try:
    import application_controls_058 as fixtures
finally:
    sys.path.pop(0)
for module in (app, contact, fixtures):
    if Path(module.__file__).resolve().parent != HERE:
        raise RuntimeError(
            "Launch a fresh process with all three reviewed modules colocated"
        )
need = app.need
read = app.read
sha = app.sha


def run(pkg, erc, rules, *, scratch=None):
    src = read(pkg / "source.json")
    ctx = app.context(pkg, erc, rules)
    # The earlier 33 controls include file tampering, stale bindings and the
    # reviewed manifest lookup. Use a private temporary directory for that test.
    with patch.object(
        fixtures, "TemporaryDirectory", partial(TemporaryDirectory, dir=scratch)
    ):
        previous = fixtures.run(pkg, erc, rules)
    need(len(previous["rejected"]) == 33, "historical controls")
    data = fixtures.fixtures(ctx)
    selected = src["mux"]["selected"]
    debug = next(row for row in selected if row["unit"] == "SWD")
    ref = debug["header"]
    supply = src["headers"]["supply"]["id"]
    swd = str(debug["assignments"]["SWDIO"]["header_pin"])
    clk = str(debug["assignments"]["SWCLK"]["header_pin"])

    def pin(ref, net):
        return next(k for k, v in ctx["physical"][ref].items() if v == net)

    g = pin(ref, "GND")
    vt = pin(ref, "VCC")
    vin = pin(supply, "VIN")
    aux = pin(supply, "VEXT")
    rejected = {}
    blocked = {}
    accepted = []

    def reject(name, fn, why):
        try:
            fn()
        except ValueError as e:
            need(str(e) == why, (name, str(e), why))
            rejected[name] = str(e)
        else:
            raise AssertionError(name)

    def check(doc, name, expected, ref=ref, field=None):
        result = app.evaluate(ctx, {ref: doc})
        item = result["components"][ref]
        need(item["status"] == expected, (name, item))
        need(
            (ref in result["missing"]) == (expected == "UNKNOWN"),
            "incomplete classification",
        )
        if expected == "PASS":
            accepted.append(name)
        elif expected == "UNKNOWN":
            blocked[name] = item["inactive_or_unmodeled"]
        else:
            need(field in item["violations"], name)
            rejected[name] = item["violations"]

    def edit(pin, ref=ref, **values):
        fixture = deepcopy(data[ref])
        fixture["contacts"][pin].update(values)
        return fixture

    def invalid(doc, name, why, ref=ref):
        reject(name, lambda: app.evaluate(ctx, {ref: doc}), why)

    def idle(ref):
        contacts = {
            pin: dict(net=n, state="open" if n else "nc", a=[0, 0])
            for pin, n in ctx["physical"][ref].items()
        }
        return dict(
            mpn=data[ref]["mpn"],
            review_sha256=data[ref]["review_sha256"],
            pvt="unmated_idle",
            connection="unmated",
            contacts=contacts,
        )

    # Each signal must have a nonempty, ordered pair of disjoint logic states
    # inside its declared voltage envelope. No empirical swing threshold here.
    all_zero = deepcopy(data[ref])
    for x in all_zero["contacts"].values():
        x["a"] = [0, 0]
        if x["net"] not in ("GND", "VCC"):
            x["v"] = [0, 0]
    invalid(all_zero, "legacy_zero_profile", "zero active current")
    for where, active in ctx["active"].items():
        for terminal in sorted(active):
            tag = where + "." + terminal
            invalid(
                edit(terminal, where, a=[0, 0]),
                tag + "_silent",
                "zero active current",
                where,
            )
            invalid(
                edit(terminal, where, v=[0, 0]),
                tag + "_no_swing",
                "logic states outside envelope",
                where,
            )
            x = edit(terminal, where, state="open", a=[0, 0])
            for k in ("low_v", "high_v", "hot_limit_a", "limit_c", "pair_mohm_max"):
                del x["contacts"][terminal][k]
            check(x, tag + "_open", "UNKNOWN", where)
    invalid(edit(swd, low_v=[0.0, 2.9]), "logic_touch", "logic states outside envelope")
    invalid(
        edit(swd, high_v=[2.0, 3.351]),
        "uncovered_high",
        "logic states outside envelope",
    )
    invalid(edit(clk, low_v=[False, 0.1]), "boolean", "ordered range")
    invalid(edit(clk, high_v=[1.0, float("inf")]), "infinite", "ordered range")
    invalid(edit(clk, state="nc"), "false_nc", "contact state")
    invalid(edit(swd, state="open"), "open_current", "idle contact current")
    invalid(edit(swd, state="off"), "unknown_state", "contact state")
    invalid(edit(clk, limit_c=[0, 50.999]), "hot_outside_rating", "derating coverage")
    invalid(edit(clk, limit_c=[0.01, 75]), "cold_outside_rating", "derating coverage")
    invalid(edit(clk, limit_c=[75, 0]), "reversed_range", "ordered range")
    check(edit(clk, limit_c=[0, 51]), "edge_inclusive", "PASS")
    check(edit(g, a=[0, 0]), "unexplained_ground", "UNKNOWN")
    check(edit(vt, a=[0, 0]), "reference_burden_missing", "UNKNOWN")
    check(
        edit(vt, a=[0, 0], sense="unloaded_reference"),
        "ideal_reference_monitor",
        "PASS",
    )
    invalid(edit(vt, sense="unloaded_reference"), "not_unloaded", "reference state")
    invalid(edit(clk, sense="unloaded_reference"), "unloaded_clock", "reference state")
    mcu = ctx["mcu"]
    for pad in sorted(ctx["active_mcu"]):
        x = deepcopy(data[mcu])
        x["pin_ma"][pad] = [0, 0]
        check(x, mcu + "." + pad + "_missing_activity", "UNKNOWN", mcu)
    check(edit(vt, state="open", a=[0, 0]), "detached_reference", "UNKNOWN")
    check(
        edit(aux, supply, state="open", a=[0, 0]),
        "unloaded_external",
        "UNKNOWN",
        supply,
    )
    check(
        edit(vin, supply, state="open", a=[0, 0]), "detached_source", "UNKNOWN", supply
    )
    invalid(
        edit(aux, supply, a=[0, 0.079999]),
        "underrated_external",
        "output duty omitted",
        supply,
    )
    invalid(
        edit(vin, supply, v=[4.75, 5.24]), "omitted_input_corner", "input span", supply
    )

    for key, value in (
        ("input_v", [4.8, 5.25]),
        ("ambient_c", [0, 44.9]),
        ("available_external_ma", 79.999),
    ):
        x = deepcopy(data[ref])
        x["coverage"][key] = value
        invalid(x, key, "application coverage")
    x = dict(data[ref], mated_working_vdc=3.0)
    check(x, "mated_voltage_below_span", "FAIL", ref, "insulation_v")
    invalid(
        dict(data[ref], mated_working_vdc=False),
        "invalid_voltage",
        "nonnegative scalar",
    )
    check(idle(ref), "unplugged_debug", "UNKNOWN")
    check(idle(supply), "unplugged_power", "UNKNOWN", supply)
    x = idle(ref)
    x["contacts"][clk]["a"] = [0, 0.001]
    invalid(x, "unplugged_has_current", "unmated contact")
    invalid(
        dict(idle(ref), pvt=data[ref]["pvt"]), "unplugged_mislabeled", "rating record"
    )
    if "NRST" in ctx["local_controls"] and "NRST" in ctx["physical"][ref].values():
        check(
            edit(pin(ref, "NRST"), state="open", a=[0, 0]),
            "independent_local_reset",
            "PASS",
        )
    x = deepcopy(ctx)
    x["local_controls"] = set()
    if "NRST" in ctx["physical"][ref].values():
        item = app.evaluate(x, {ref: data[ref]})["components"][ref]
        need(item["status"] == "UNKNOWN", "external controls need a model")
        blocked["no_local_reset"] = item["inactive_or_unmodeled"]

    # Independent invalid route endpoints and contact resistance domains.
    cases = src["physical"]["cases"]
    original = contact.power_contact(cases, supply)
    need(original["sample_count"] == len(cases), "registered cases")
    i = [supply + ".1", supply + ".2"]
    o = [supply + ".3", supply + ".4"]
    for key, flip, new in (
        ("both_pairs", False, o),
        ("first_partial", False, [o[0], "X.1"]),
        ("second_partial", True, ["X.2", i[1]]),
    ):
        rows = deepcopy(cases)
        left, right = ("sink", "source") if flip else ("source", "sink")
        row = next(
            z for z in rows[0]["conditions"]["loads"] if z[left] == (o if flip else i)
        )
        row[right] = new
        reject(key, lambda: contact.power_contact(rows, supply), "E_M20_CONTACT_REMAP")
    for k, r in enumerate((0, -1, False, float("inf"), float("nan"))):
        reject(
            "bad_resistance_" + str(k),
            lambda: contact.per_case(0.1, 0.08, r),
            "E_M20_NONPOSITIVE_OR_INVALID_RESISTANCE",
        )
    fake = deepcopy(src)
    fake["mux"]["selected"][0]["assignments"][
        next(iter(fake["mux"]["selected"][0]["assignments"]))
    ]["pad"] = 0
    reject(
        "mux_pin",
        lambda: app.interface_pins(fake, ctx["physical"], ctx["mcu"]),
        "interface mapping",
    )
    return dict(
        previous=previous,
        rejected=rejected,
        unknown=blocked,
        accepted=accepted,
        scope="Synthetic verifier controls. An active signal needs evidence of excitation and distinct operating states. Passing these controls does not prove a real installation.",
    )


def review(project, receipt_sha256, erc_sha256, scratch=None):
    base = project / "cold" / "initial"
    pkg = base / "package"
    audit = project / "audit" / "electrical.json"
    need(
        sha(pkg / "receipt.json") == receipt_sha256 and sha(audit) == erc_sha256,
        "frozen data",
    )
    receipt = read(pkg / "receipt.json")
    req = read(base / "input.json")
    erc = read(audit)
    need(
        erc["key"] == receipt["board"]
        and erc["receipt"] == receipt_sha256
        and erc["revision"] == receipt["revision"]
        and app.fingerprint(req["brief"]) == receipt["brief_digest"],
        "origin",
    )
    rules = req["common"]
    erc = erc["m02"]
    # Real result is always obtained outside mocked test fixtures.
    before = app.audit(pkg, erc, rules)
    tests = run(pkg, erc, rules, scratch=scratch)
    after = app.audit(pkg, erc, rules)
    need(before == after, "test isolation")
    return dict(
        schema="ActivationReview/1",
        actual=before,
        controls=tests,
        independently_required=[
            "installed hot simultaneous ratings and conditioned contact resistance",
            "actual external drive, reference burden and return limits",
            "voltage, loss, timing, environment and assembly constraints for the chosen connection",
        ],
        qualified=False,
        measured=False,
        production=False,
    )


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--project", type=Path, required=True)
    args.add_argument("--receipt-sha256", required=True)
    args.add_argument("--erc-sha256", required=True)
    args.add_argument("--out", type=Path, required=True)
    cfg = args.parse_args()
    report = review(
        cfg.project, cfg.receipt_sha256, cfg.erc_sha256, scratch=cfg.out.parent
    )
    with cfg.out.open("x", encoding="utf8") as stream:
        json.dump(
            report,
            stream,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            indent=2,
        )
    print(
        report["actual"]["binding"]["revision"][:8],
        report["actual"]["missing"],
        {
            k: len(v)
            for k, v in report["controls"].items()
            if k in ("rejected", "unknown", "accepted")
        },
    )
