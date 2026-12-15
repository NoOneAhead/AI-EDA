"""Mutation tests against selected public hardware solutions. No synthesis or hardware."""

import argparse
import json
from pathlib import Path
import tempfile

import delivery_042 as dt
from standalone_delivery_042 import THERMAL, PUBLIC, audit, summary


def expect(ok, item):
    if not ok:
        raise AssertionError(item)


def mutate(engine, doc, parts):
    def nested(d):
        return d.get("design", d)

    def active(d):
        return d.get("review", {}).get("candidate") or nested(d)["solution"]

    def claim(d):
        d["measured"] = True

    yield "measured", "CLAIM", claim

    def rule(d):
        nested(d)["request"]["board"]["gap"] -= 1

    yield "changed_rule", "BOARD_INPUT", rule

    def wrong_mpn(d):
        b = nested(d)["schematic"]["bom"]
        b[next(iter(b))] = "model_missing"

    yield "unmatched_mpn", "BOM", wrong_mpn

    def swap(d):
        rows = list(nested(d)["schematic"]["nets"].values())
        rows[0][0], rows[1][0] = rows[1][0], rows[0][0]

    yield "swapped_wire", "PIN_OWNER", swap

    def swap_pads(d):
        p = next(a for a in active(d)["board"]["parts"] if a["bind"])
        p["bind"].pop(next(iter(p["bind"])))

    yield (
        "divergent_footprint",
        "REVISION" if "review" in doc else "REQUEST_BIND",
        swap_pads,
    )

    def via(d):
        next(v for r in active(d)["routes"] for v in r["vias"])["finished"] -= 1

    yield "via_finished", "VIA_TOOL", via

    def remove(d):
        route = next(
            r
            for r in active(d)["routes"]
            if r["lines"] and not r["vias"] and not r.get("probe")
        )
        route["lines"].clear()

    yield "open_trace", "OPEN", remove

    def collide(d):
        state = active(d)
        first, second = next(
            (a, b)
            for a in state["routes"]
            for b in state["routes"]
            if a is not b and b["lines"]
        )
        first["lines"].append(built_in_copy(second["lines"][0]))

    yield "alien_copper", "SHORT", collide

    def floating(d):
        active(d)["routes"][0]["lines"].append([[500, 500], [750, 500], 1])

    yield "floating_copper", "FLOATING", floating
    if nested(doc)["schematic"]["nc"]:

        def nc(d):
            nested(d)["schematic"]["nc"].pop()

        yield "missing_nc", "PIN_OWNER", nc
    if engine == "can485_design":

        def shunt(d):
            nested(d)["schematic"]["accessory_count"] += 1

        yield "shunt_qty", "SHUNT", shunt

        def margin(d):
            nested(d)["coupled"]["thermal_margin_k"] += 1

        yield "thermal_margin", "THERMAL_MARGIN", margin
        if "conversion" in nested(doc):

            def efficiency(d):
                nested(d)["conversion"]["evidence"] = "measured"

            yield "efficiency_assumption", "EFFICIENCY", efficiency
    if engine == "analog_capture":

        def drop(d):
            nested(d)["physical"]["dc_with_pair_drop_v"] = 0

        yield "removed_pair_drop", "PAIR_DROP", drop

        def fake_peak(d):
            nested(d)["physical"]["cases"][0]["max_rise_k"] = 1

        yield "lowered_temperature", "THERMAL_CROSSCHECK", fake_peak
    if engine == "precision_adc":

        def ripple(d):
            nested(d)["reference"]["ripple_verified"] = True

        yield "unsupported_ripple", "RIPPLE", ripple

        def budget(d):
            nested(d)["budget"]["remaining_mv"] += 0.1

        yield "changed_budget", "ERROR_MARGIN", budget


def built_in_copy(row):
    return [list(row[0]), list(row[1]), row[2]]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("dual", "ldo", "buck", "precision", "dual-cam"):
        cli.add_argument("--" + key, type=Path, required=True)
    cli.add_argument("--precision-cam", type=Path)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--public", type=Path, default=PUBLIC)
    cli.add_argument("--thermal", type=Path, default=THERMAL)
    o = cli.parse_args()
    o.out.mkdir(exist_ok=False, parents=True)
    results = {}
    for kind, path, pro, engine, cam in [
        ("dual", o.dual, 1, "analog_capture", o.dual_cam),
        ("precision", o.precision, 3, "precision_adc", o.precision_cam),
        ("ldo", o.ldo, 6, "can485_design", None),
        ("buck", o.buck, 6, "can485_design", None),
    ]:
        result = audit(path, engine, o.thermal, cam, pro, o.public)
        expect(
            all(
                result[stage] == "PASS"
                for stage in (
                    "identity",
                    "topology",
                    "binding",
                    "geometry",
                    "declared_process",
                )
            ),
            summary(result),
        )
        expect(result["cam"] == ("PASS" if cam else "UNKNOWN"), summary(result))
        expect(
            result["status"] == ("FAIL" if kind == "ldo" else "UNKNOWN"),
            summary(result),
        )
        expect(result["models"]["status"] == "UNKNOWN", summary(result))
        if kind == "ldo":
            expect(
                result["conditions"]["margins"]["temperature_k"] < 0, summary(result)
            )
        if kind == "precision":
            expect(
                result["conditions"]["margins"]["reference_mv_pp"] is None,
                summary(result),
            )
        dt.save(o.out / (kind + ".json"), result)
        failures = []
        for name, expected, op in mutate(engine, dt.read(path), result["parts"]):
            with tempfile.TemporaryDirectory(dir=o.out) as tmp:
                data = dt.read(path)
                op(data)
                changed = Path(tmp) / "mutation.json"
                dt.save(changed, data)
                # No CAM is supplied for damaged designs. Detect deck defects independently.
                outcome = audit(changed, engine, o.thermal, None, pro, o.public)
                row = dict(fault=name, expected=expected, observed=outcome["issues"])
                expect(
                    outcome["status"] == "FAIL"
                    and row["observed"][0]["code"] == expected,
                    (kind, row),
                )
                failures.append(row)
        results[kind] = dict(original=summary(result), rejected=failures)
    dt.save(o.out / "faults.json", results)
    print(json.dumps({k: len(v["rejected"]) for k, v in results.items()}))


if __name__ == "__main__":
    main()
