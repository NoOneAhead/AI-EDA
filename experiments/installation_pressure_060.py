"""Read-only M20 catalog evidence and conditional concurrent current review.

Uses local manufacturer snapshots only. No external services and no PCB solve.
Physical limits are deliberately separate from scenario-specific stresses.
"""

import argparse
from copy import deepcopy
from pathlib import Path
import json
from math import fsum, isfinite
import re
import sys
import csv
from importlib import import_module
import strap_audit_060 as strap


def modules():
    # Legacy validators can prepend another directory to sys.path.
    # Restore the caller's search order between each explicit import.
    loaded = []
    for name in (
        "m20_contact_055",
        "mcu_fab_053",
        "m20_interface_056",
        "application_058",
        "strap_dc_060",
        "strap_pressure_060",
        "strap_adapter_060",
        "mcu_demand_054",
        "application_controls_058",
    ):
        original = list(sys.path)
        try:
            loaded.append(import_module(name))
        finally:
            sys.path[:] = original
    return loaded


card, fab, mate, app, dc, conditioned, adapter, demand, fixtures = modules()
sha = app.sha


def unique(items):
    items = list(items)
    row = dict(items)
    need(len(row) == len(items), "DUPLICATE_KEY")
    return row


def read(path):
    obj = json.loads(path.read_bytes(), object_pairs_hook=unique)
    dc.digest(obj)
    return obj


EXTRA = {
    "PD008.pdf": (
        "6c8eb4e7d4f656381ca1e0754b71a4eefeed92e2c66293f4962aad9f4d05c21b",
        3,
        "3A max (M20 connectors)",
    ),
    "CP012.pdf": (
        "fa9cfcafa4a6781ababf7de7f94eba0b840d1bb3671d649c2d5b5c8987db2a44",
        9,
        "M20 = 3A per contact",
    ),
}


def need(x, reason):
    if not x:
        raise ValueError("E_CONTACT_" + reason)


def real(x):
    return type(x) in (float, int) and isfinite(x)


def nonnegative(x):
    need(real(x) and x >= 0, "NUMBER")
    return x


def near(actual, value):
    need(real(actual) and abs(actual - value) <= 1e-9, "VALUE")


def source_info(raw):
    evidence = mate.references(raw, mutate=True)
    urls = {
        "PD008.pdf": "https://content.harwin.com/asset/a5b8c1b0-46cc-4874-8716-6402575f5908/PD008-Product-Datasheet-INDESS-range-M20-and-M22-BBi.pdf",
        "CP012.pdf": "https://content.harwin.com/asset/61b46dce-9223-443f-b797-b0dd649865c0/CP012-Product-Training-Module-Overview-Guide-to-the-Harwin-M20-2-54mm-pitch-and-M22-2mm-pitch-ranges.pdf",
    }
    info = {k: dict(sha256=h, page=p, url=urls[k]) for k, (h, p, _) in EXTRA.items()}
    if raw is not None:
        check_snapshots(Path(raw), info)
    return dict(
        **evidence,
        series_summaries=info,
        plug="M20-876 issue 22 sheet 2, 250 V AC/DC, 500 Mohm. The table for Other in C00120 p2 is 1000 Mohm. Keep the lower bound and report the conflict.",
        socket="M20-787 issue 10 sheet 2 proof 600 VAC 1 min. C00120 p2 proof 500 VAC. Neither is a working VDC rating.",
        catalog="C00120 issue 20 pp2-3, 3 A per contact, initial 20 mohm and conditioned 30 mohm maximum. No simultaneous hot-load curve in the reviewed sources.",
        simultaneous_hot_current_a=None,
        pair_working_vdc=None,
    )


def check_snapshots(raw, info):
    import pymupdf

    def page(name, index, digest):
        need(sha(raw / name) == digest, "SOURCE")
        with pymupdf.open(raw / name) as pdf:
            return " ".join(pdf[index - 1].get_text().split())

    t = page("C00120.pdf", 2, mate.DOCUMENTS["C00120.pdf"][1])
    for q in (
        "Issue: 20",
        "M20 Throughboard Pin Headers",
        "Current Rating (per contact)",
        "3A max",
        "20mΩ max",
        "30mΩ max",
        "-40°C to +105°C",
    ):
        need(q in t, "SPEC_" + q)
    need(
        "300 operations" in page("C00120.pdf", 3, mate.DOCUMENTS["C00120.pdf"][1]),
        "OPERATIONS",
    )
    for name, (digest, p, q) in EXTRA.items():
        need(q in page(name, p, digest), "CATALOG")
        paths = set()
        for sku in mate.PEERS:
            txt = (raw / (sku + ".html")).read_text("utf8")
            body = json.loads(
                re.search(
                    r'<script id="__NEXT_DATA__" type="application/json">(.+?)</script>',
                    txt,
                    re.S,
                )[1]
            )
            product = body["props"]["pageProps"]["product"]
            urls = {
                x["url"]
                for item in product["documents"]
                for x in item["files"]
                if "/" + name[:-4] + "-" in x["url"]
            }
            need(len(urls) == 1, "LINK")
            paths.update(urls)
        need(len(paths) == 1, "URL")
        need(paths == {info[name]["url"]}, "SUMMARY_URL")


def verify_card(x, mpn):
    y = card.limits(mpn)
    for k in (
        "ta_c",
        "per_contact_a_max",
        "rated_vdc",
        "rated_vac",
        "initial_mohm_max",
        "conditioned_mohm_max",
        "insulation_mohm_min",
        "insulation_conflict",
        "simultaneous_current_verified",
        "verified_temperature_rise_k",
        "verified_array_current_a",
    ):
        need(type(x.get(k)) is type(y[k]) and k in x and x[k] == y[k], "RATING_" + k)
    need(
        x["contact_durability_operations"] == 300
        and x["insulation_basis"] == "lower_of_drawing_and_other"
        and x["coplanarity_max_um"] == 100,
        "SPECIFIC",
    )
    return x


def rating_reach(catalog, temperature, voltage):
    a, b = temperature
    low, high = catalog["ta_c"]
    need(real(a) and real(b) and a <= b and real(voltage) and voltage >= 0, "REQUEST")
    margins = dict(
        cold_c=a - low, hot_c=high - b, plug_working_vdc=catalog["rated_vdc"] - voltage
    )
    return dict(
        margins=margins,
        axis_status="PASS" if min(margins.values()) >= 0 else "FAIL",
        joint_status="UNKNOWN",
        scope="Separated catalog axes. No current vs temperature inference, no line overshoot or mating voltage guarantee.",
    )


def pressure(currents_ma, mohm):
    need(type(mohm) in (int, float) and isfinite(mohm) and mohm > 0, "PAIR")
    need(len(currents_ma) > 0, "EMPTY")
    a = [nonnegative(x) / 1000 for x in currents_ma]
    worst = max(a)
    return dict(
        assumed_path_mohm=mohm,
        pin_ma=currents_ma,
        required_contact_ma=1000 * worst,
        per_contact_ratio=worst / card.RATINGS["per_contact_a_max"],
        loss_mw=mohm * fsum(x * x for x in a),
        pin_drop_mv=[mohm * x for x in a],
        catalog_screen="INSIDE"
        if worst <= card.RATINGS["per_contact_a_max"]
        else "OUTSIDE",
        operating_status="UNKNOWN",
    )


def supply(vin_ma, external_ma, r):
    # Both returns bounded independently by sum of magnitudes, assuming no
    # outside circulation. The resulting thermal norm can be unattainable.
    broad = vin_ma + external_ma
    data = pressure([vin_ma, broad, external_ma, broad], r)
    return dict(
        **data,
        isolated_external_pair_mv=2 * r * external_ma / 1000,
        wide_pair_mv=r * (broad + external_ma) / 1000,
        remote_extra_source_mv=r * (broad + vin_ma) / 1000,
    )


def debug(boot_ma, sense_ma, reset_ma, signal_ma, extra_return_ma, r):
    for i in (boot_ma, sense_ma, reset_ma, signal_ma, extra_return_ma):
        nonnegative(i)
    # 1 -> 6 is a passive bridge, not an additional ground current.
    ground_ma = reset_ma + sense_ma + 2 * signal_ma + extra_return_ma
    return pressure(
        [boot_ma + sense_ma, ground_ma, signal_ma, signal_ma, reset_ma, boot_ma], r
    )


def pressures(input_ma, external_ma, signal_ma, boot_ma, reset_ma, pulse_ma):
    rows = []
    for r in (20, 30, 60):
        rows.append(
            dict(
                path_mohm=r,
                supply=supply(input_ma, external_ma, r),
                control_static=debug(boot_ma, 0, reset_ma, signal_ma, 0, r),
                control_initial=None
                if pulse_ma is None
                else debug(boot_ma, 0, pulse_ma, signal_ma, 0, r),
            )
        )
    return dict(
        supply_input_ma=input_ma,
        external_ma=external_ma,
        signal_ma_each=signal_ma,
        static_boot_link_ma=boot_ma,
        reset_static_ma=reset_ma,
        reset_initial_ma=pulse_ma,
        sense_pressure_ma=0,
        sense_upper_ma=None,
        extra_ground_pressure_ma=0,
        extra_ground_upper_ma=None,
        rows=rows,
        limitations=[
            "Independent rail and adapter pressure norms. Not one Kirchhoff solution.",
            "Only the header can see BOOT bridge current twice, once per contact. The board strap load is counted once.",
            "SWD test currents are independent stresses. No assertion of active communication during reset or guaranteed external sink/source currents.",
            "The 60 mohm case is a two-half sensitivity, not inferred from an additional contact requirement.",
            "Pulse I^2R is instantaneous power. No junction or contact temperature predicted.",
        ],
    )


def check_pair(d, parts):
    result = {}
    for p in parts:
        if p["mpn"] not in card.PARTS:
            continue
        ident = p["id"]
        supplier = d["header_design"]["ratings"][ident]
        need(p["mpn"] == supplier["mpn"] and supplier["source"] == card.DRAWING, "PART")
        rating = verify_card(supplier["limits"], p["mpn"])
        pair = supplier["parameters"]["mate_candidate"]
        need(mate.PEERS[p["mpn"]] == pair and mate.PEERS[pair] == p["mpn"], "MATING")
        envelope = (
            d["source"]["ambient_c"][0],
            d["source"]["ambient_c"][1] + d["source"]["max_rise_c"],
        )
        voltages = d["supply_audit"][
            "input_connector_v" if "VIN" in p["bind"].values() else "output_spec_v"
        ]
        result[ident] = dict(
            fitted=p["mpn"],
            reference_mate=pair,
            temperature_c=list(envelope),
            voltages_v=voltages,
            rating=rating,
            pins={
                str(i): p["bind"].get(str(i))
                for i in range(1, card.PARTS[p["mpn"]] + 1)
            },
            **rating_reach(rating, envelope, voltages[1]),
        )
    need(set(result) == set(d["header_design"]["ratings"]), "ROSTER")
    return result


def path_budgets(src, ac, config):
    data = dc.paths(src, ac, config)
    for group in ("controls", "debug"):
        for path in data[group].values():
            line = path["segment_via_ohm"]
            line = fsum(line.values()) if isinstance(line, dict) else line
            room = dc.LEAD - line
            path["conditional_series_ohm"] = dict(
                assumed_combined_limit_ohm=dc.LEAD,
                series_contacts=2,
                including_pads_and_remaining_cable={
                    str(r): room - 2 * r / 1000 for r in (20, 30, 60)
                },
            )
    data["series_note"] = (
        "Two contact paths are charged against the one-ohm sensitivity. BOOT0 and NRST_SW use the existing wiring allowance. SWD is a hypothetical comparison, not an imposed cable spec. Supply and ground plane references are covered separately by the assumed +/-50 mV offset."
    )
    return data


def pressure_returns(domains, ground, signal_ma, pulse_ma, held_ma):
    # Exact marginals under the declared relaxed simplex of terminal splits.
    # They are not independent realizable operating points.
    rows = [a for a in domains if ground in a["returns"]]
    parts = {a["name"]: 1000 * nonnegative(a["current_a"]) for a in rows}
    need(len(parts) == len(rows) and "controller" in parts, "GROUND_ALLOCATIONS")
    common = fsum(parts.values())
    need(
        set(parts)
        <= {"controller", "reference", "open_drain_bias", "open_drain_internal"},
        "PROFILE",
    )
    control = fsum(v for k, v in parts.items() if k.startswith("open_drain_"))
    other = common - control
    # Replace the explicit sink leg once. Allow both IO stress currents to
    # contribute externally, even if the controller's 120 mA envelope already includes IO.
    high_static = other + max(control, held_ma) + 2 * signal_ma
    high_pulse = other + pulse_ma + 2 * signal_ma if pulse_ma is not None else None
    return dict(
        pad=ground,
        registered_returns_ma=parts,
        registered_stress_ma=common,
        separate_io_plus_registered_bound_ma=high_static,
        separate_io_plus_registered_pulse_ma=high_pulse,
        scope="Mixed conservative sensitivity with zero sense current and no external loop. The controller domain can allocate all of its stress to this return. IO stresses may overlap controller stress. Reset transient replaces the DC leg. No extra current is injected into the PCB for this sensitivity.",
    )


INPUTS = (
    "query",
    "repair_req",
    "repair_res",
    "check",
    "cam_request",
    "cam_output",
    "replay",
)
SUCCESS = ("ok",)


def flags(d, yes=SUCCESS, no=()):
    need(all(d[k] is True for k in yes) and all(d[k] is False for k in no), "FLAG")


def exact(a, b, why):
    need(dc.digest(a) == dc.digest(b), why)


def common(src, folder, record, summary):
    inputs = {n + ".json": sha(folder / (n + ".json")) for n in INPUTS}
    cam = read(folder / "cam_detail.json")
    exact(inputs, cam["inputs"], "CAM_INPUTS")
    need(
        summary["checks"] == sha(folder / "cam_detail.json")
        and summary["pressure"] == sha(folder / "pressure.json"),
        "SUMMARY",
    )
    q, req, res, chk, send, save, replay = (
        read(folder / (n + ".json")) for n in INPUTS
    )
    assigned = {k: v for k, v in record.items() if k != "routing"}
    assigned.update({k: src[k] for k in ("fixture", "bypass", "supply_audit")})
    exact(q, assigned, "ORIGINAL_TERMINALS")
    route = record["routing"]
    exact(res, route["best"], "SEARCH_SELECTION")
    exact(summary["selected"], route["selected"], "WINNER")
    flags(route, ("connected",), ("qualified", "adopted"))
    flags(summary, ("connected",), ("qualified", "adopted"))
    need(
        route["source"] == src["key"]
        and route["selected"] in route["attempts"]
        and summary["limited"] is q["limited"],
        "ORIGIN",
    )
    orig = deepcopy(src["board"])
    orig["parts"] = q["board"]["parts"]
    for path in orig["rules"]["power"]["paths"]:
        path["terminals"] = [
            p for p in path["terminals"] if p.split(".")[0] not in q["drop"]
        ]
    exact(orig, q["board"], "STACK_RULES")
    exact(
        {k: req[k] for k in ("board", "schematic", "bypass", "fixture")},
        {k: q[k] for k in ("board", "schematic", "bypass", "fixture")},
        "REQUEST",
    )
    a = res["access"]
    s = q["schematic"]
    b = q["board"]
    exact(b, a["board"], "BOARD")
    flags(res, no=("adopted", "qualified"))
    flags(chk, ("ok", "geometry_drc"), ("qualified",))
    flags(a, no=("measured", "qualified", "cam"))
    flags(a["verification"])
    flags(chk["power_paths"])
    exact(chk["power_paths"], res["power"], "POWER")
    need(
        chk["open"] == a["open"] == a["verification"]["open"] == a["missing"] == []
        and a["status"] == "geometry_pass",
        "OPEN",
    )
    need(
        a["key"] == mate.deck_key(b) == route["key"] == cam["board"]
        and summary["board_sha256"] == dc.digest(b),
        "BOARD_KEY",
    )
    key = dc.digest(a["routes"])
    need(
        key == summary["selected"]["digest"] == cam["route_sha"]
        and sorted(x["net"] for x in a["routes"]) == sorted(s["nets"]),
        "COPPER",
    )
    pins = sum(len(v) for v in s["nets"].values()) + len(s["nc"])
    after = dict(
        binding="exact",
        body_offsets=[],
        parts=len(s["bom"]),
        nets=len(s["nets"]),
        nc=len(s["nc"]),
        terminals=pins,
        schematic_sha256=dc.digest([s[k] for k in ("bom", "nets", "nc")]),
    )
    exact(res["after"], after, "BINDING")
    exact(
        send["design"],
        dict(ok=True, board=b, routes=a["routes"], schematic=s),
        "EXPORT",
    )
    need(
        send["fixture"] == a["fixture"] == q["fixture"]
        and send["repair"] is False
        and send["op"] == "fabrication_review",
        "FIXTURE",
    )
    files = folder / "cam"
    manifest = read(files / "manifest.json")
    need(
        sha(files / "manifest.json") == cam["manifest_sha256"] == summary["cam"],
        "MANIFEST",
    )
    actual = {
        f.name: sha(f)
        for f in files.iterdir()
        if f.is_file() and f.name != "manifest.json"
    }
    exact(actual, manifest, "FILES")
    exact(actual, cam["cam_files"], "INVENTORY")
    for result, status in ((save, "review_export"), (replay, "exact")):
        flags(result, no=("production", "measured", "qualified"))
        exact(result["candidate"], a, "CAM_ACCESS")
        exact(result["assembly"], after, "CAM_ASSEMBLY")
        art = result["artifact"]
        need(
            result["board"] == a["key"]
            and art["status"] == status
            and art["manifest_sha256"] == summary["cam"]
            and art["files"] == len(actual) + 1
            and art["differences"] == []
            and art["mismatch_count"] == 0,
            "CAM_REPLAY",
        )

    def table(name, titles):
        with (files / name).open("r", encoding="utf8", newline="") as stream:
            h, *rows = list(csv.reader(stream))
        need(h == titles, "CAM_CSV")
        return unique((row[0], row[1:]) for row in rows)

    exact(
        table("BOM.csv", ["ref", "part"]),
        {k: [v] for k, v in s["bom"].items()},
        "CAM_BOM",
    )
    exact(
        table("placement.csv", ["ref", "x_um", "y_um", "face", "ccw_after_mirror"]),
        {
            p["id"]: [*map(str, p["at"]), "B" if p["bottom"] else "T", str(p["rot"])]
            for p in b["parts"]
        },
        "CAM_PLACEMENT",
    )
    flags(cam, (), ("production", "qualified", "measured"))
    need(
        cam["installation"] == "UNKNOWN"
        and cam["thermal"] == "NOT_REEVALUATED"
        and cam["nominal"]["landing_count"] == pins,
        "COVERAGE",
    )
    return q, a, cam


def ports(src, q, a, cam, original):
    # Headers are reconstructed from the edited BOM, not copied from the old
    # connector labels. Only the mux and audited card values are immutable.
    s = q["schematic"]
    b = a["board"]
    h = src["headers"]["debug"]["id"]
    headers = check_pair(src, b["parts"])
    need(all(headers[k] == v for k, v in original.items() if k != h), "NONDEBUG")
    wire = list(headers[h]["pins"].values())
    links = {term: net for net, terms in s["nets"].items() for term in terms}
    need(fab.external_strap(s, links) == (h, tuple(wire)), "PINOUT")
    projected = dict(
        headers=dict(debug=dict(id=h, pins=wire)),
        schematic=s,
        mux=src["mux"],
        supply_audit=src["supply_audit"],
    )
    roles = mate.roles(projected)
    roles.update(strap.debug_strap(projected))
    roles[h + ".2"] = "return"
    byref = mate.by_id(b["parts"])
    plug = byref[h]
    feature = cam["mating"]
    pins = []
    for index, net in enumerate(wire):
        mapping = src["header_design"]["mating"][h][index]
        post = mate.absolute(plug["at"], mate.slot(len(wire), index), plug["rot"])
        need(post == mapping["post_um"], "POST")
        pins.append(
            dict(
                id=h + "." + str(index + 1),
                mark="1" if index == 0 else "",
                at=mapping["pad_um"],
                post_um=post,
                net=net,
            )
        )
    exact(pins, feature["plug_pins"], "TERMINALS")
    peer = mate.counterpart(
        dict(mpn=plug["mpn"], at=plug["at"], rotation=plug["rot"], pins=pins),
        b["size"][0],
        roles,
    )
    exact(peer, feature["remote_proposal"], "COUNTERPART")
    need(
        feature["adapter_installed"] is False
        and feature["direct_2540_cap_possible"] is False,
        "INSTALLATION",
    )
    mode = "series" if q["limited"] else "direct"
    need(
        cam["topology"]["mode"] == mode == cam["nominal"]["nominal_partition"]
        and cam["topology"]["contacts"] == wire,
        "MODE",
    )
    checked = adapter.check(cam)
    exact(checked, cam["adapter"], "ADAPTER")
    physical = {k: v["pins"] for k, v in headers.items()}
    m = src["mux"]["controller"]
    physical[m] = byref[m]["bind"]
    signals, local, pads = app.interface_pins(projected, physical, m)
    need(not local and original[h]["pins"]["6"] is None, "LOCAL_RESET")
    return dict(
        header=h,
        mode=mode,
        contacts=wire,
        signals={k: sorted(v) for k, v in signals.items()},
        active_mcu=sorted(pads),
        adapter_instruction=checked["adapter"],
        remote_proposal=peer,
        boot=fab.boot_reference(q),
        rated=headers[h],
        unchanged_other_headers=sorted(set(headers) - {h}),
    )


def one(seq):
    rows = list(seq)
    need(len(rows) == 1, "LEDGER_ITEM")
    return rows[0]


def load_map(pairs):
    return unique((tuple(row["sink"]), row) for row in pairs)


def independent_ledger(src, q, a, p, config, boot, reset):
    # Match identities before any floating comparison. Do not trust the
    # pressure generator's booleans or any historical operating result.
    notes = p["assumptions"]
    need(
        notes["board"] == dc.digest(a["board"])
        and notes["routes"] == dc.digest(a["routes"]),
        "OPERATING_GEOMETRY",
    )
    flags(notes, (), ("controller_source_proven", "qualified", "adopted"))
    need(
        all(
            notes[k] is None
            for k in (
                "contact_load_upper_ma",
                "mcu_operating_upper_ma",
                "vtref_operating_upper_ma",
            )
        ),
        "UPPER_CLAIM",
    )
    source = src["supply_audit"]
    previous = unique((v["id"], v) for v in source["cases"])
    rows = unique((v["id"], v["conditions"]) for v in p["cases"])
    need(
        list(rows) == list(previous) and notes["id"] == "held_pressure",
        "OPERATING_CASES",
    )
    unchanged = [k for k in rows if k != notes["id"]]
    for name in unchanged:
        exact(rows[name], previous[name]["conditions"], "AMENDED_OTHER_CASE")
    c = rows[notes["id"]]
    need(notes["conditions"] == dc.digest(c), "OPERATING_CONDITIONS")
    base = previous["declared_high"]
    omit = {"basis", "loads", "watts"}
    exact(
        {k: v for k, v in c.items() if k not in omit},
        {k: v for k, v in base["conditions"].items() if k not in omit},
        "OPERATING_BOUNDARY",
    )
    spec = source["contacts"]
    divider = spec["boot_divider"]
    top = divider["top"] + ".1"
    bottom = divider["bottom"] + ".2"
    sinks = load_map(c["loads"])
    boot_link = config["vtref"]
    debug_ground = config["common"]
    test_feed = notes["sample"]
    bynet = unique((item["net"], item) for item in spec["legs"])
    branch = dict(
        strap_link=((boot_link, bottom), boot["closed_wire_ma"][1] / 1000),
        strap_bias=((top, bottom), boot["closed_bias_ma"][1] / 1000),
        open_drain_bias=(
            (bynet["NRST"]["rail_pin"], debug_ground),
            reset["asserted_external_ma"][1] / 1000,
        ),
        open_drain_internal=(
            (test_feed, debug_ground),
            reset["asserted_internal_ma"][1] / 1000 + max(dc.LEAK),
        ),
    )
    need(set(notes["control_amps"]) == branch.keys(), "SPLIT")
    controller = one(x for x in source["domains"] if x["name"] == "controller")
    need(test_feed in controller["feed"], "SUPPLY_SAMPLE")
    reg = source["regulator_id"]
    output = [reg + ".5", reg + ".2"]
    for key, (terminals, expected) in branch.items():
        need(
            terminals in sinks and sinks[terminals]["source"] == output,
            "TERMINALS_" + key,
        )
        near(notes["control_amps"][key], expected)
        near(sinks[terminals]["amps"], expected)
    # The passive link occupies both connector positions but only one load
    # on the power rail. The two active reset components use the same ground.
    need(
        sum(boot_link in x["sink"] for x in c["loads"]) == 1
        and sum(debug_ground in x["sink"] for x in c["loads"]) == 2,
        "RETURN_COUNT",
    )
    local = fsum(x["amps"] for x in c["loads"] if x["source"] == output)
    i_in = sinks[(reg + ".1", reg + ".2")]
    ground = base["ground_stress_ua"] * 1e-6
    near(i_in["amps"], local + ground)
    near(notes["local_ma"], local * 1000)
    power = i_in["voltage_v"] * i_in["amps"] - fsum(
        x["voltage_v"] * x["amps"] for x in c["loads"] if x["source"] == output
    )
    near(power, notes["ldo_local_w"])
    near(power, fsum(c["watts"][reg + "." + k] for k in ("1", "2", "5")))
    for pad, watts in notes["control_w"].items():
        old = base["conditions"]["watts"].get(pad, 0) if pad == test_feed else 0
        near(c["watts"][pad] - old, watts)
    near(notes["total_heat_w"], fsum(c["watts"].values()))
    need(notes["initial_reset_ma"] == reset["capacitor_initial_ma"], "PULSE_SCOPE")
    contact = src["headers"]["supply"]["id"]
    samples = card.power_contact(p["cases"], contact)
    vin = fsum(
        x["amps"] for x in c["loads"] if x["source"] == [contact + ".1", contact + ".2"]
    )
    return dict(
        unchanged_cases=unchanged,
        registered_pressures=samples,
        held_input_ma=vin * 1000,
        held_ldo_output_ma=local * 1000,
        held_ldo_w=power,
        held_total_w=notes["total_heat_w"],
        held_condition_sha256=notes["conditions"],
        held_sample=test_feed,
        strap_once_ma=branch["strap_link"][1] * 1000,
        reset_sink_independent_ma=fsum(
            i for (u, v), i in branch.values() if v == debug_ground
        )
        * 1000,
        missing=notes["unmodelled"],
    )


def branch(src, original, folder, item, row, external, io):
    q, a, cam = common(src, folder, item, row)
    headers = ports(src, q, a, cam, original)
    cfg = dc.wiring(src, q)
    b = dc.boot(**cfg["boot"])
    z = dc.reset(**cfg["reset"])
    p = read(folder / "pressure.json")
    energy = independent_ledger(src, q, a, p, cfg, b, z)
    cases, meta = conditioned.conditioned(src, q, a)
    exact(p, dict(cases=cases, assumptions=meta), "FULL_PRESSURE_REPLAY")
    budget = dc.domains(src, q, cfg, b, z)
    exact(meta["stress_domains"], budget["stress_domains"], "STRESS")
    need(
        meta["initial_reset_ma"] == row["reset_initial_ma"]
        and meta["local_ma"] == row["local_pressure_ma"],
        "CURRENT_SUMMARY",
    )
    held = pressures(
        budget["stress_ma"]["VIN"],
        external,
        io,
        b["closed_wire_ma"][1],
        z["static_sink_ma"][1],
        z["capacitor_initial_ma"],
    )
    held["return_allocations"] = pressure_returns(
        budget["stress_domains"],
        cfg["common"],
        io,
        z["capacitor_initial_ma"],
        held["reset_static_ma"],
    )
    need((held["reset_initial_ma"] is None) == (not cfg["limited"]), "DISCHARGE")
    missing = [
        "operating_contact_current",
        "powered_reference_current",
        "external_ground_and_cable",
        "simultaneous_hot_current",
        "installed_temperature",
        "mating_working_vdc",
        "pulse_duty_and_load",
        "reset_drive_and_boot_selection",
    ]
    if not cfg["limited"]:
        missing.append("direct_reset_discharge_upper")
    report = dict(
        mode=headers["mode"],
        headers=headers,
        board=a["key"],
        board_object_sha256=dc.digest(a["board"]),
        routes=dc.digest(a["routes"]),
        checks=row["checks"],
        cam=row["cam"],
        pressure=row["pressure"],
        pressure_review=energy,
        schedule=held,
        strap_ma=b["closed_wire_ma"],
        reset_ma=z["static_sink_ma"],
        paths=path_budgets(src, a, cfg),
        installed_status="UNKNOWN",
        missing=missing,
        unresolved_fabrication=cam["open_review"],
        qualified=False,
        measured=False,
        adopted=False,
    )
    return report, (q, a, cam, p, cfg, b, z)


def checks(src, headers, ctx, records):
    rejected = {}

    def reject(label, fn, error):
        try:
            fn()
        except ValueError as e:
            need(str(e) == error, "DIAGNOSTIC_" + label)
            rejected[label] = str(e)
        else:
            raise ValueError("E_CONTACT_ACCEPTED_" + label)

    for mode, (q, a, cam, p, cfg, b, z) in records.items():
        prefix = mode + "/"
        for k, new, why in (
            ("board", "0" * 64, "OPERATING_GEOMETRY"),
            ("routes", "0" * 64, "OPERATING_GEOMETRY"),
            ("contact_load_upper_ma", 0, "UPPER_CLAIM"),
            ("initial_reset_ma", 0, "PULSE_SCOPE"),
            ("conditions", "0" * 64, "OPERATING_CONDITIONS"),
        ):
            edit = deepcopy(p)
            edit["assumptions"][k] = new
            reject(
                prefix + k,
                lambda: independent_ledger(src, q, a, edit, cfg, b, z),
                "E_CONTACT_" + why,
            )
        edit = deepcopy(p)
        c = one(x["conditions"] for x in edit["cases"] if x["id"] == "held_pressure")
        c["loads"] = [x for x in c["loads"] if cfg["vtref"] not in x["sink"]]
        edit["assumptions"]["conditions"] = dc.digest(c)
        reject(
            prefix + "unloaded_bridge",
            lambda: independent_ledger(src, q, a, edit, cfg, b, z),
            "E_CONTACT_TERMINALS_strap_link",
        )
        other = next(v for k, v in records.items() if k != mode)
        reject(
            prefix + "cross_candidate",
            lambda: independent_ledger(src, q, a, other[3], cfg, b, z),
            "E_CONTACT_OPERATING_GEOMETRY",
        )
        flipped = deepcopy(cam)
        flipped["mating"]["remote_proposal"]["pins"][0]["socket_slot"] = 6
        reject(
            prefix + "swapped_peer",
            lambda: ports(src, q, a, flipped, headers),
            "E_CONTACT_COUNTERPART",
        )
    # Exercise each physical contact in a copy of the rated fixture. This
    # distinguishes an incomplete live port from an explicitly idle contact.
    control = fixtures.fixtures(ctx)
    for ref, pads in ctx["active"].items():
        need(
            app.evaluate(ctx, {ref: control[ref]})["components"][ref]["status"]
            == "PASS",
            "SYNTHETIC_BASE",
        )
        for pin in sorted(pads):
            trial = deepcopy(control[ref])
            trial["contacts"][pin]["a"] = [0, 0]
            reject(
                ref + "." + pin + "/zero",
                lambda: app.evaluate(ctx, {ref: trial}),
                "zero active current",
            )
            trial["contacts"][pin]["state"] = "open"
            need(
                app.evaluate(ctx, {ref: trial})["components"][ref]["status"]
                == "UNKNOWN",
                "SYNTHETIC_OPEN",
            )
            trial = deepcopy(control[ref])
            trial["contacts"][pin]["v"] = [0, 0]
            reject(
                ref + "." + pin + "/no_swing",
                lambda: app.evaluate(ctx, {ref: trial}),
                "logic states outside envelope",
            )
    for key, val in dict(
        per_contact_a_max=4,
        ta_c=[-40, 125],
        conditioned_mohm_max=20,
        insulation_mohm_min=1000,
        simultaneous_current_verified=True,
        verified_array_current_a=3,
        verified_temperature_rise_k=0,
        rated_vdc=600,
    ).items():
        header = next(iter(headers.values()))
        reject(
            key,
            lambda: verify_card(dict(header["rating"], **{key: val}), header["fitted"]),
            "E_CONTACT_RATING_" + key,
        )
    for i, r in enumerate((-1, 0, float("nan"), True, float("inf"))):
        reject("mohm_" + str(i), lambda: pressure([1], r), "E_CONTACT_PAIR")
    for j, bad in enumerate((-1, float("nan"), True, float("inf"))):
        reject("load_" + str(j), lambda: pressure([bad], 30), "E_CONTACT_NUMBER")
    need(
        pressure([3000], 30)["catalog_screen"] == "INSIDE"
        and supply(2950, 80, 30)["catalog_screen"] == "OUTSIDE",
        "RETURN_TOTAL",
    )
    return rejected


def review(
    pkg,
    folder,
    receipt_sha256,
    *,
    raw=None,
    erc=None,
    summary_sha256=None,
    erc_sha256=None,
):
    pkg = Path(pkg)
    folder = Path(folder)
    efile = (
        Path(erc) if erc is not None else pkg.parents[2] / "audit" / "electrical.json"
    )
    pins = {
        path: sha(path)
        for path in (efile, folder / "summary.json", folder / "search.json")
    }
    if summary_sha256 is not None:
        need(pins[folder / "summary.json"] == summary_sha256, "SUMMARY_PIN")
    if erc_sha256 is not None:
        need(pins[efile] == erc_sha256, "ERC_PIN")
    job = mate.read_job(pkg)
    identity = job["identity"]
    src = job["source"]
    need(receipt_sha256 == identity["receipt_sha256"], "RECEIPT")
    proposal = mate.expected_job(job)
    mate.check_remote(job, proposal, proposal)
    target = mate.bounds(job)
    electric = read(efile)
    need(
        electric["receipt"] == receipt_sha256
        and electric["revision"] == identity["revision"]
        and electric["key"] == identity["board"],
        "ERC",
    )
    rules = read(pkg.parent / "input.json")["common"]
    ctx = app.context(pkg, electric["m02"], rules)
    actual = app.audit(pkg, electric["m02"], rules)
    need(
        ctx["binding"] == actual["binding"]
        and ctx["ambient"] == target["ambient_c"]
        and ctx["rise"] == target["max_rise_c"],
        "RATING_BINDING",
    )
    need(
        hasattr(app, "activity")
        and hasattr(strap, "debug_strap")
        and hasattr(fab, "external_strap"),
        "STALE_VALIDATOR",
    )
    original = check_pair(src, src["board"]["parts"])
    ext = 1000 * target["external_a"]
    near(ext, ctx["external_ma"])
    io = ctx["chip"]["io_source_test_ma"]
    near(io, 8)
    summary = read(folder / "summary.json")
    search = read(folder / "search.json")
    exact(identity, summary["identity"], "PARENT")
    flags(summary, (), ("measured", "qualified", "adopted"))
    flags(search, no=("qualified", "measured", "adopted", "production"))
    need(
        search["source_key"] == identity["board"]
        and summary["search"] == pins[folder / "search.json"],
        "SEARCH",
    )
    reports = []
    records = {}
    for i, (item, row) in enumerate(
        zip(search["candidates"], summary["branches"], strict=True)
    ):
        r, record = branch(src, original, folder / str(i), item, row, ext, io)
        need(r["mode"] not in records, "REPEATED_MODE")
        records[r["mode"]] = record
        reports.append(r)
    need(set(records) == {"series", "direct"}, "MODE_SET")
    # The original debugger connects to the MCU reset capacitor without a
    # series element. Internal board buttons are already in the VIN ledger.
    original_rails = demand.verify(src)
    direct = records["direct"]
    reset = direct[-1]
    ref = src["headers"]["debug"]["id"]
    saved = original[ref]["pins"]
    need(
        saved["5"] == "NRST"
        and saved["6"] is None
        and saved["1"] == "VCC"
        and saved["2"] == "GND",
        "ORIGINAL_PORT",
    )
    old = pressures(
        original_rails["rails"]["VIN"]["pressure_ma"],
        ext,
        io,
        0,
        reset["static_sink_ma"][1],
        None,
    )
    old["return_allocations"] = pressure_returns(
        src["supply_audit"]["domains"], ref + ".2", io, None, old["reset_static_ma"]
    )
    baseline = dict(
        identity=identity,
        headers=original,
        schedule=old,
        registered_pressures=card.power_contact(
            src["physical"]["cases"], src["headers"]["supply"]["id"]
        ),
        application=dict(
            binding=actual["binding"],
            missing=actual["missing"],
            failed=actual["failed"],
        ),
        installed_status=actual["components"][ref]["status"],
        debugger_initial_bound_ma=None,
    )
    sources = source_info(raw)
    tests = checks(src, original, ctx, records)
    need(
        mate.read_job(pkg)["identity"] == identity
        and all(sha(f) == h for f, h in pins.items()),
        "CHANGED",
    )
    report = dict(
        schema="InstallationPressure/1",
        inputs=dict(
            erc_sha256=pins[efile],
            summary_sha256=pins[folder / "summary.json"],
            search=summary["search"],
            summary_pinned=summary_sha256 is not None,
            erc_pinned=erc_sha256 is not None,
        ),
        operating_feeds=target,
        baseline=baseline,
        candidates=reports,
        sources=sources,
        rejected=tests,
        assumptions=dict(
            offset_v=list(dc.RETURN),
            lead_ohm=dc.LEAD,
            leakage_a=list(dc.LEAK),
            reset_low_max_v=dc.OD,
            pulse_capacitance_nf=direct[4]["reset"]["nominal_nf"],
            charged_upper_v=reset["initial_bound_v"],
            scope="Pressure only. The original and direct external reset share the same pull resistor and pin capacitor. No active external drive on VCC. Power-off passive bridge. Test currents may overlap. No transfer from a single contact maximum to simultaneous hot limits.",
        ),
        independent_scope="Reconstructed pin allocation, authority links, file bytes, BOM and placement, current branches, source transfer and dissipated power. No geometry solve, artwork regeneration, fit qualification, thermal solve, guaranteed external load or bench test.",
        production=False,
        measured=False,
        qualified=False,
    )
    need(json.loads(json.dumps(report, allow_nan=False)) == report, "JSON_ROUNDTRIP")
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("package", "folder", "out"):
        p.add_argument("--" + k, type=Path, required=True)
    p.add_argument("--receipt-sha256", required=True)
    p.add_argument("--raw", type=Path)
    p.add_argument("--erc", type=Path)
    p.add_argument("--summary-sha256")
    p.add_argument("--erc-sha256")
    args = p.parse_args()
    result = review(
        args.package,
        args.folder,
        args.receipt_sha256,
        raw=args.raw,
        erc=args.erc,
        summary_sha256=args.summary_sha256,
        erc_sha256=args.erc_sha256,
    )
    with args.out.open("x", encoding="utf8") as stream:
        json.dump(
            result,
            stream,
            allow_nan=False,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    print(
        result["baseline"]["identity"]["revision"][:8],
        [
            (x["mode"], x["routes"][:8], x["installed_status"])
            for x in result["candidates"]
        ],
        len(result["rejected"]),
    )
