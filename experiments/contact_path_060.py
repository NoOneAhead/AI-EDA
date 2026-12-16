"""Independent necessary DC bounds for the installed B3U series branches.

Only audit() uses approved operating evidence. check() accepts synthetic rows
for tests but cannot approve an assembly. Keep the original endpoint sheet.
"""

from pathlib import Path
from endpoint_rules_058 import band, need, q
import mcu_io_060 as io
from rail_budget_059 import initial

CARD = "8b855499c5154ffaf3d49a7923144112945616cbfe48deb61916c0fa55695db1"


def overlap(a, b):
    return max(a[0], b[0]) <= min(a[1], b[1])


def encoded(a):
    return [float(x) for x in a]


def check(doc, binding, row):
    """Independent check of a *single* binding. No caller-supplied row in audit."""
    if row is not None:
        need(io.base.reviewed([row], binding) is not None, "unbound endpoint data")
    vmin, vmax = map(q, binding["rail_v"])
    need(
        binding["controller"] == "STM32F072C8T6"
        and binding["switch"]["mpn"] == io.base.SW
        and binding["ambient_c"] == [0, 45]
        and binding["rise_k"] == 30,
        "unsupported operating domain",
    )
    book = doc["schematic"]
    fitted = {p["id"]: p for p in doc["board"]["parts"]}
    need(len(fitted) == len(doc["board"]["parts"]), "duplicate part")
    file = Path("library") / (io.base.old.LIMIT + ".json")
    need(io.base.sha(file) == CARD, "series card")
    card = io.base.read(file)
    rmin, rmax = initial(card["mpn"])
    record = doc["supply_audit"]["contacts"]
    need(
        encoded((rmin, rmax)) == [round(x, 8) for x in record["series_range_ohm"]],
        "series envelope",
    )
    units = {}
    fault = []
    waiting = []
    offset = q(io.base.old.REF)
    supply = [vmin - 2 * offset, vmax + 2 * offset]
    for name, pair in binding["switch"]["contacts"].items():
        ref = pair["series"]
        sw = pair["reference"]
        leg = next(x for x in record["legs"] if x["net"] == name)
        wire = leg["leg"]
        r = fitted[ref]
        need(
            r["mpn"] == card["mpn"] == book["bom"][ref] == leg_mpn(doc)
            and len(r["bind"]) == 2
            and set(r["bind"].values()) == {wire, name},
            "series identity",
        )
        tap = next(ref + "." + pin for pin, net in r["bind"].items() if net == wire)
        other = next(ref + "." + pin for pin, net in r["bind"].items() if net == name)
        need(
            leg["series"] == ref
            and leg["switch"] == sw
            and leg["contact"].split(".")[0] == sw
            and pair["pads"][leg["contact"]] == wire
            and sorted(book["nets"][wire]) == sorted([leg["contact"], tap])
            and other in book["nets"][name],
            "unshared contact leg",
        )
        boot = name == "BOOT0"
        level = "high_at_pin_v" if boot else "low_at_pin_v"
        common = [vmin - offset, vmax + offset] if boot else [-offset, offset]
        # These are the exact conservative threshold tests in endpoint_rules_058.
        logic = q(0.2) * vmax + q(0.95) if boot else q(0.3) * vmin + q(0.07)
        ceiling = 1000 * ((common[1] - logic) if boot else (logic - common[0])) / rmin
        target = dict(
            series=ref,
            leg=wire,
            terminals=sorted(book["nets"][wire]),
            mpn=r["mpn"],
            series_ohm=encoded((rmin, rmax)),
            common_v=encoded(common),
            supply_v=encoded(supply),
            required_pin_v=float(logic),
            closed_current_max_ma=float(ceiling),
            checks={},
        )
        units[name] = target

        def get(k):
            item = row["bands"].get(name + "/" + k) if row else None
            return band(item["interval"]) if item else None

        def result(label, value, **details):
            status = "UNKNOWN" if value is None else "PASS" if value else "FAIL"
            target["checks"][label] = dict(status=status, **details)
            if status != "PASS":
                (fault if status == "FAIL" else waiting).append(name + "/" + label)

        refv = get("reference_v")
        valid = refv is not None and -offset <= refv[0] <= refv[1] <= offset
        source = get("supply_v")
        result(
            "supply_intersection", overlap(source, supply) if source and valid else None
        )
        steady = get("closed_steady_ma")
        result("series_limit", steady[0] <= ceiling if steady and valid else None)
        path = get("closed_path_ohm")
        pin = get(level)
        if not (
            path
            and pin
            and steady
            and valid
            and 0 <= path[0] <= path[1] <= q(1.1)
            and steady[0] >= 0
        ):
            result("pin_intersection", None)
            continue
        drop = [
            steady[0] * (rmin + path[0]) / 1000,
            steady[1] * (rmax + path[1]) / 1000,
        ]
        possible = (
            [common[0] - drop[1], common[1] - drop[0]]
            if boot
            else [common[0] + drop[0], common[1] + drop[1]]
        )
        result(
            "pin_intersection",
            overlap(pin, possible),
            reported_pin_v=encoded(pin),
            reachable_pin_v=encoded(possible),
            drop_v=encoded(drop),
        )
    need(set(units) == {"NRST", "BOOT0"}, "branch coverage")
    return dict(
        status="FAIL" if fault else "UNKNOWN" if waiting else "PASS",
        failed=fault,
        pending=waiting,
        branches=units,
        source_sha256=CARD,
        source=card["sources"],
        scope="Necessary overlap only in the installed signed 50 mV, 0..75 C initial resistance model. The non-series path includes contact and copper. No active injection, dynamic, humidity, age or peer guarantee. Never promotes an endpoint result.",
    )


def leg_mpn(doc):
    return doc["supply_audit"]["contacts"]["conditions"]["series"]


def audit(pkg, receipt):
    pkg = Path(pkg)
    book, binding, _ = io.context(pkg, receipt)
    row = io.base.reviewed(book["reviewed"], binding)
    marker = binding["identity"]["source_sha256"]
    need(io.base.sha(pkg / "source.json") == marker, "source changed")
    doc = io.base.read(pkg / "source.json")
    need(io.base.sha(pkg / "source.json") == marker, "source changed")
    report = check(doc, binding, row)
    return dict(
        report,
        identity=binding["identity"],
        review_sha256=io.base.replay.checksum(row) if row else None,
        methods={Path(__file__).name: io.base.sha(Path(__file__))},
    )
