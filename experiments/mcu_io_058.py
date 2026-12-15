"""Review IO from the trusted public carrier. No self-declared qualifications."""

from pathlib import Path
import argparse
import sys

HERE = Path(__file__).resolve().parent
LIB = Path("library")
sys.path.insert(0, str(Path.cwd() / "experiments"))
import clock_replay_057 as replay  # noqa: E402
import clock_service_056 as service  # noqa: E402
import mcu_io_053 as old  # noqa: E402
from clock_feedback_053 import need, one, sha, read  # noqa: E402
from endpoint_rules_058 import assess, band  # noqa: E402

SW = "B3U-1000P"
MANIFEST = HERE / "io_evidence_058.json"
DIGEST = "a387867a762782eb62271f67ea5813d2b9213c1fbf672362a6dd5db5a7d5dfec"
DIRECTIONS = {"TX": ["out"], "RX": ["in"], "SWDIO": ["in", "out"], "SWCLK": ["in"]}


def catalog(data):
    need(
        data.keys() == {"schema", "sources", "reviewed"}
        and data["schema"] == "ControllerEndpointEvidence/1"
        and replay.checksum(data) == DIGEST,
        "unapproved IO catalogue",
    )
    sources = data["sources"]
    f = LIB / (SW + ".json")
    h = sha(f)
    p = read(f)
    need(
        sources[SW]["catalog_sha256"]
        == h
        == f.with_suffix(".sha256").read_text("ascii").strip()
        and p["manufacturer"] == "Omron"
        and p["mpn"] == SW
        and p["package"] == "B3U1000"
        and p["parameters"]["contact"] == "normally open"
        and p["sources"] == [sources[SW]["url"] + " p.2 no ground or boss"],
        "Omron identity",
    )
    return sources


def reviewed(rows, binding):
    # Only rows in the pinned repository manifest may ever enter this function.
    # A changed connector, peer or operating mode requires one new joined review.
    candidates = []
    for row in rows:
        need(
            row.keys() == {"binding", "scope", "sources", "bands", "peers", "boot"},
            "endpoint fields",
        )
        if replay.canonical(row["binding"]) != replay.canonical(binding):
            continue
        need(
            row["scope"] == "installed_simultaneous_pvt_including_reset_and_edges",
            "endpoint coverage",
        )
        for ref in row["sources"].values():
            h = ref["sha256"]
            need(
                ref.keys() == {"kind", "sha256", "url", "locator"}
                and ref["kind"]
                in ("manufacturer_guarantee", "validated_interval_model")
                and ref["url"].startswith("https://")
                and ref["locator"].strip()
                and len(h) == 64
                and len(set(h)) > 1
                and all(c in "0123456789abcdef" for c in h),
                "endpoint authority",
            )
        need(
            row["sources"] and set(row["peers"]) == binding["ports"].keys(),
            "missing peer",
        )
        for unit, peer in row["peers"].items():
            need(
                peer.keys() == {"mpn", "mode", "source"}
                and peer["mpn"].strip()
                and peer["mode"]
                == ("swd" if unit == "SWD" else "pclk_8n1_over16_majority_no_wakeup")
                and peer["source"] in row["sources"],
                "peer identity",
            )
        need(
            row["boot"]
            in ("main_and_system_memory", "main_and_sram", "main_and_either_nonflash"),
            "boot coverage",
        )
        for reading in row["bands"].values():
            need(
                reading.keys() == {"source", "interval"}
                and reading["source"] in row["sources"],
                "unattributed bound",
            )
            band(reading["interval"])
        candidates.append(row)
    need(len(candidates) <= 1, "conflicting endpoint reviews")
    return candidates[0] if candidates else None


def limits(d, static, sources):
    spec = d["supply_audit"]["contacts"]["conditions"]
    # B3U table 1. No use of the 10 uA reference or purely resistive lifetime
    # to establish repetitive charging/discharging capability.
    expected = dict(
        rated_v=[3, 12],
        rated_ma=[1, 50],
        r_initial_max_ohm=0.1,
        bounce_ms=5,
        rated_ambient_c=[-25, 70],
    )
    need(spec["mpn"] == SW and spec["source"] == sources[SW]["url"], "contact source")
    for k, v in expected.items():
        measure = spec[k]
        values = measure if isinstance(measure, list) else [measure]
        need(
            measure == v and all(type(z) in (int, float) for z in values),
            "contact rating " + k,
        )
    parts = d["board"]["parts"]
    observed = {}
    for row in static["contacts"]["states"]:
        sw = row["reference"]
        name = row["net"]
        part = one(p for p in parts if p["id"] == sw["switch"])
        pkg = part["package"]
        need(
            part["mpn"] == SW
            and pkg["kind"] == "B3U1000"
            and pkg["source"]["ref"]
            == "catalog:" + SW + " SHA256 " + sources[SW]["catalog_sha256"]
            and [p[:3] for p in pkg["sites"]]
            == [["1", "A", "passive"], ["2", "B", "passive"]],
            "B3U footprint",
        )
        pairs = {part["id"] + "." + i: net for i, net in part["bind"].items()}
        needed = (
            d["board"]["ground"]
            if name == "NRST"
            else one(
                p["bind"]["24"] for p in parts if p["id"] == d["mux"]["controller"]
            )
        )
        need(pairs == {sw["contact"]: sw["leg"], sw["common"]: needed}, "B3U wiring")
        observed[name] = dict(reference=part["id"], pads=pairs, series=sw["series"])
    need(
        set(observed) == {"BOOT0", "NRST"}
        and len({v["reference"] for v in observed.values()}) == 2,
        "distinct contacts",
    )
    return dict(
        mpn=SW,
        contacts=observed,
        resistive_v=expected["rated_v"],
        resistive_ma=expected["rated_ma"],
        ambient_c=expected["rated_ambient_c"],
        max_rh_pct=60,
        rh_pct_5_to_35_c=[35, 85],
        no_icing_or_condensation=True,
        initial_ohm_max=expected["r_initial_max_ohm"],
        bounce_ms=expected["bounce_ms"],
        scope="SPST-NO top actuated. Resistive rating only. Temperature requires <=60% RH. Initial resistance, not end of life.",
    )


def links(d, static):
    routes = {}
    for group in static["ports"]["interfaces"]:
        unit = group["unit"]
        mux = one(z for z in d["mux"]["selected"] if z["unit"] == unit)
        head = one(p for p in d["board"]["parts"] if p["id"] == mux["header"])
        gnd = [
            head["id"] + "." + i
            for i, n in head["bind"].items()
            if n == d["board"]["ground"]
        ]
        need(gnd, "return")
        assignments = {}
        for row in group["terminals"]:
            name = row["name"]
            anchor = mux["assignments"][name]
            need(
                row["connector"] == mux["header"] + "." + str(anchor["header_pin"]),
                "header pin",
            )
            assignments[name] = dict(
                directions=DIRECTIONS[name],
                pin=d["mux"]["controller"] + "." + str(anchor["pad"]),
                connector=row["connector"],
                ground=gnd,
                io_domain=row["host_io_domain"],
                pad=row["silicon"],
                net=anchor["net"],
            )
        need(
            set(assignments) == ({"SWCLK", "SWDIO"} if unit == "SWD" else {"RX", "TX"}),
            "signal coverage",
        )
        routes[unit] = assignments
    need(routes.keys() == {"SWD", "USART1", "USART2"}, "all interfaces")
    return routes


def replay_static(static):
    rows = {}
    for sw in static["contacts"]["states"]:
        for mode in ("nominal_leads", "bias_copper_pressure"):
            c = sw[mode]
            metrics = {
                "supply_voltage_screen": min(
                    c["supply_excitation_v"][0] - 3, 12 - c["supply_excitation_v"][1]
                ),
                "contact_voltage_screen": min(
                    c["open_contact_v"][0] - 3, 12 - c["open_contact_v"][1]
                ),
                "contact_resistive_current_screen": min(
                    c["contact_ma"][0] - 1, 50 - c["contact_ma"][1]
                ),
                "input_voltage_screen": min(
                    c[z][k]
                    for z in ("open", "closed")
                    for k in ("min_threshold_margin_v", "min_operating_margin_v")
                ),
            }
            need(
                all(c[k] is (margin >= 0) for k, margin in metrics.items()),
                "changed static result",
            )
            rows[sw["net"] + "/" + mode] = metrics
    need(len(rows) == 4, "static contact coverage")
    return rows


def decide(binding, rows, static):
    authority = reviewed(rows, binding)
    data = (
        {k: x["interval"] for k, x in authority["bands"].items()} if authority else {}
    )
    result = assess(data, binding["ports"], binding["rail_v"], binding["switch"])
    failures = [
        name + "/" + test
        for name, states in static.items()
        for test, m in states.items()
        if m < 0
    ]
    result["static_failures"] = failures
    if failures:
        result["status"] = "FAIL"
    result["review_sha256"] = replay.checksum(authority) if authority else None
    return result


def context(package, receipt):
    need(type(receipt) is str and len(receipt) == 64, "trusted receipt required")
    meta = replay.current_inputs(package, receipt)
    raw = service.load(package)
    replay.same(meta["identity"], raw["identity"], "same revision")
    doc = raw["source"]
    replay.same(doc["schematic"]["bom"], raw["cam_bom"], "fitted BOM")
    book = read(MANIFEST)
    refs = catalog(book)
    libraries = old.catalogs(LIB, None)
    for k in ("f0", "rmf0", "ef"):
        need(
            refs[k]["sha256"] == libraries[0]["sources"][k]["sha256"]
            and refs[k]["url"] == libraries[0]["sources"][k]["url"],
            "ST source",
        )
    # Keep historical pressure screens as a separate layer. Their assumed
    # peer voltage, baud rate and current are not operating evidence.
    static = old.check(doc, libraries, 115200, old.options(LIB))
    need(
        static["search"]["verified_log"]
        and static["search"]["installed"] == static["search"]["best"],
        "divider choice",
    )
    sw = limits(doc, static, refs)
    trace = replay_static(static)
    wiring = links(doc, static)
    conditions = doc["source"]
    binding = dict(
        identity=meta["identity"],
        controller=doc["mux"]["mpn"],
        ports=wiring,
        switch=sw,
        rail_v=doc["timing"]["contract"]["limits"]["rail_v"],
        ambient_c=conditions["ambient_c"],
        rise_k=conditions["max_rise_c"],
        static_sha256=replay.checksum(trace),
    )
    return book, binding, trace


def audit(package, expected_receipt):
    book, binding, trace = context(Path(package), expected_receipt)
    report = decide(binding, book["reviewed"], trace)
    return dict(
        schema="ControllerIOReview/1",
        binding=binding,
        sources_sha256=DIGEST,
        methods={
            name: sha(HERE / name)
            for name in ("endpoint_rules_058.py", "mcu_io_058.py")
        },
        rating_and_pin_mapping=dict(
            status="PASS",
            source=SW,
            scope="Only manufacturer switch rating, catalogue, footprint, two electrical terminals and BOM.",
        ),
        boot_selection=dict(
            source="rmf0",
            pin_low="Main Flash",
            pin_high={"nBOOT1=1": "System memory", "nBOOT1=0": "SRAM"},
            latched_on_sysclk_edge=4,
            scope="Hardware truth table. Option state and waveform not inferred.",
        ),
        conditional_dc_margins=trace,
        review=report,
        hardware=None,
        production=None,
        certification=None,
    )


def summary(report):
    from collections import Counter

    review = report["review"]
    meters = report["conditional_dc_margins"]
    classes = Counter(rule.split("/")[0] for rule in review["pending"])
    return dict(
        identity=report["binding"]["identity"],
        source=report["sources_sha256"],
        status=review["status"],
        switch_reference=report["rating_and_pin_mapping"]["status"],
        remaining_checks=dict(sorted(classes.items())),
        failed=review["failed"] + review["static_failures"],
        review_sha256=review["review_sha256"],
        canonical_sha256=replay.checksum(report),
        conditional_minima={
            k: min(row[k] for row in meters.values())
            for k in next(iter(meters.values()))
        },
    )


def controls(package, expected_receipt):
    from endpoint_controls_058 import run

    return run(Path(package), expected_receipt)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--receipt", required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--controls", action="store_true")
    group.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    value = (controls if args.controls else audit)(args.package, args.receipt)
    if args.summary:
        value = summary(value)
    sys.stdout.buffer.write(replay.canonical(value) + b"\n")
