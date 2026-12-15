"""Read-only Harwin counterpart and contact envelope. No assembly substitution."""

import argparse
import csv
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from clock_feedback_053 import packet, read, one, sha
from m20_contact_055 import DRAWING, SPEC, PARTS, limits
import m20_pair_055 as legacy
import mcu_demand_054 as demand
from m20_pair_055 import RECEPTACLE, RECEPTACLE_HASH, study
from stack_parts_051 import deck_key
from mcu_demand_054 import verify as verify_demand

URL = "https://www.harwin.com/products/"
PUBLIC = Path("examples/acceptance/public.json")
PRODUCT_PAGES = {
    "M20-7870242": "b29b14c1c205ab90ece6968058e5e04fb37f0a0a961014971b1ede3535816aa1",
    "M20-7870342": "1eb4dc0ac04124ed7888be02bc48088fe6cb2df7061ccaec6b3958d78d67bac9",
    "M20-8760242": "c5b81104f75e6d5e1f79224ba3c37b8b5ace6836604d84ea14457bf8ccea29ed",
    "M20-8760342": "3679adf190ec79e4e6e0d003aa9f95029a55307318a572b797bacc7076bddd1d",
}
# Directed edges transcribed from each site's related.matings field. Never infer
# the reverse direction, the finish or the pin count from a shared suffix.
PEERS = {
    "M20-7870242": "M20-8760242",
    "M20-7870342": "M20-8760342",
    "M20-8760242": "M20-7870242",
    "M20-8760342": "M20-7870342",
}
DOCUMENTS = {
    "787.pdf": (RECEPTACLE, RECEPTACLE_HASH),
    "876.pdf": (
        DRAWING,
        "aa2517cc5200de31f864be6a10f34f0ee20f24d19581c6a4157a6b964b2390ae",
    ),
    "C00120.pdf": (
        SPEC,
        "886a13d7e7e8d0b1546a685b321fdaeeca5a596eafe4769e2911d8af88fab403",
    ),
}


def need(test, reason):
    if not test:
        raise ValueError("M02: " + reason)


def digest(x):
    return hashlib.sha256(
        json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def near(x, y):
    need(
        type(x) in (float, int) and math.isfinite(x) and abs(x - y) < 1e-7,
        "numerical witness",
    )


def matched_part(mpn, peer, product):
    need(
        product["name"] == mpn == product["slug"] and product["isActive"] is True, "MPN"
    )
    plug = mpn in PARTS
    choices = product["related"]["matings"]
    one(i for i in choices if i == {"type": "matings", "value": peer})
    fields = product["technicalDetails"]
    x = fields["productCharacteristics"]["values"]
    values = {
        k: x[k]["value"]
        for k in (
            "currentRating",
            "polarised",
            "matingPinSize",
            "operatingTemperature",
            "noOfRows",
            "totalNoOfContacts",
            "orientation",
        )
    }
    need(
        values
        == {
            "currentRating": "3A max per contact" if plug else "3A per contact",
            "polarised": "No",
            "matingPinSize": "0.64mm square",
            "operatingTemperature": "-40°C to +105°C",
            "noOfRows": "2",
            "totalNoOfContacts": PARTS[mpn if plug else peer],
            "orientation": "Straight",
        },
        "product limits",
    )
    dim = fields["dimensions"]["values"]
    need(
        dim["pitch"]["value"] == '2.54mm (0.1")'
        and dim["aboveBoardHeight"]["value"] == ("9.93mm" if plug else "7.50mm")
        and fields["materials"]["values"]["contactFinish"]["value"] == "Gold",
        "contact",
    )
    if not plug:
        need(
            x["entryStyle"]["value"] == "Dual Entry (Bottom Entry, Top Entry)", "entry"
        )
    docs = {file["url"] for group in product["documents"] for file in group["files"]}
    need({SPEC, DRAWING if plug else RECEPTACLE} <= docs, "drawing")


def references(raw=None, mutate=False):
    tested = []
    if raw is not None:
        raw = Path(raw)
        for fname, (_, expected) in DOCUMENTS.items():
            need(sha(raw / fname) == expected, "document hash")
        for mpn, h in PRODUCT_PAGES.items():
            fn = raw / (mpn + ".html")
            need(sha(fn) == h, "snapshot hash")
            data = one(
                re.findall(
                    r'<script id="__NEXT_DATA__" type="application/json">(.+?)</script>',
                    fn.read_text(encoding="utf8"),
                    re.S,
                )
            )
            product = json.loads(data)["props"]["pageProps"]["product"]
            matched_part(mpn, PEERS[mpn], product)
            if mutate:
                for name in ("edge", "rating", "key"):
                    bad = deepcopy(product)
                    attrs = bad["technicalDetails"]["productCharacteristics"]["values"]
                    if name == "edge":
                        bad["related"]["matings"] = [
                            v
                            for v in bad["related"]["matings"]
                            if v["value"] != PEERS[mpn]
                        ]
                    elif name == "rating":
                        attrs["currentRating"]["value"] = "3A fully loaded"
                    else:
                        attrs["polarised"]["value"] = "Yes"
                    try:
                        matched_part(mpn, PEERS[mpn], bad)
                    except ValueError:
                        tested.append([mpn, name])
                    else:
                        raise AssertionError("product " + name)
    return dict(
        pages={
            k: dict(page=URL + k, sha256=h, lists=PEERS[k])
            for k, h in PRODUCT_PAGES.items()
        },
        locator="__NEXT_DATA__.props.pageProps.product.related.matings and technicalDetails",
        drawings={k: dict(url=v, sha256=h) for k, (v, h) in DOCUMENTS.items()},
        bytes_checked=raw is not None,
        rejected=tested,
        scope="Exact mutually listed SKU, front entry, 2 rows, 2.54 mm pitch, nominal 0.64 mm square, straight, gold, non-polarised. Family C00120 issue 20 does not establish hot simultaneous array current.",
    )


def axial(half_tail=(245, 395)):
    # 876 issue 22: 1.27 points to the solder tail CENTER line.
    # 0.64 TYP + general ±0.15 is a dimensional stress, not certified tail stock.
    def span(a, b):
        return [a[0] + b[0], a[1] + b[1]]

    base = span(span([1070, 1470], [2390, 2690]), half_tail)
    tip = [5600, 6000]
    socket = [7250, 7750]
    depth = [3560, 3760]
    full = span(base, socket)
    lower = full[1]
    upper = full[0] + tip[0] - depth[1]
    need(5800 + 2540 + 1270 + 320 == 9930 and lower < upper, "axial geometry")
    return dict(
        face_um=base,
        tail_half_um=list(half_tail),
        tip_um=tip,
        socket_um=socket,
        depth_um=depth,
        pin_top_um=span(base, tip),
        flush_stack_um=full,
        spacing_min_inclusive_um=lower,
        spacing_max_exclusive_um=upper,
        open_budget_um=upper - lower,
        flush_depth_past_point_min_um=tip[0] - depth[1],
        flush_clear_to_remote_board_min_um=socket[0] - tip[1],
    )


def window(x, separation, uncertainty, wipe):
    need(
        all(type(v) is int and v >= 0 for v in (separation, uncertainty, wipe)),
        "tolerance",
    )
    low = separation - uncertainty - x["spacing_min_inclusive_um"]
    high = x["spacing_max_exclusive_um"] - separation - uncertainty - wipe
    return dict(
        separation_um=separation,
        uncertainty_um=uncertainty,
        wipe_um=wipe,
        no_interference_um=low,
        reach_exclusive_um=high,
        feasible=low >= 0 and high > 0,
    )


def rotate(pt, angle):
    x, y = pt
    return {0: (x, y), 90: (-y, x), 180: (-x, -y), 270: (y, -x)}[angle]


def absolute(origin, pt, angle):
    return [a + b for a, b in zip(origin, rotate(pt, angle), strict=True)]


def slot(n, index):
    return [
        2540 * (index // 2) - 1270 * (n // 2 - 1),
        1270 if index % 2 == 0 else -1270,
    ]


def reflect(pt, width):
    return [width - pt[0], pt[1]]


def counterpart(part, width, labels):
    # Facing board, both layouts seen from their own component side. The
    # remote convention numbers columns left to right, upper first.
    mpn = part["mpn"]
    n = PARTS[mpn]
    center = reflect(part["at"], width)
    rotation = (-part["rotation"]) % 360
    slots = {tuple(absolute(center, slot(n, j), rotation)): j + 1 for j in range(n)}
    need(len(slots) == n == len(part["pins"]), "count")

    def order(p):
        post = reflect(p["post_um"], width)
        return dict(
            socket_slot=slots[tuple(post)],
            socket_post_um=post,
            plug_pin=p["id"],
            net=p["net"],
            remote_role=labels[p["id"]],
        )

    return dict(
        candidate=PEERS[mpn],
        center_um=center,
        ccw=rotation,
        pins=sorted(map(order, part["pins"]), key=lambda p: p["socket_slot"]),
    )


def by_id(parts):
    ids = {p["id"]: p for p in parts}
    need(len(ids) == len(parts), "duplicate")
    return ids


def read_job(package):
    root = Path(package)
    d, identity = packet(root)
    r = read(root / "receipt.json")
    paths = {"assembly.json", "assembly.svg", "cam/BOM.csv", "cam/placement.csv"}
    need(paths <= r["entries"].keys(), "unbound file")

    def table(path, columns):
        with (root / path).open("r", encoding="utf8", newline="") as f:
            head, *rows = csv.reader(f, strict=True)
        need(head == columns and all(len(row) == len(head) for row in rows), "CSV")
        data = {row[0]: row[1:] for row in rows}
        need(len(rows) == len(data), "repeat ref")
        return data

    svg = ET.parse(root / "assembly.svg")
    labels = [
        " ".join(el.text.split())
        for el in svg.iter()
        if el.tag.endswith("}text") and el.text
    ]
    return dict(
        source=d,
        identity=identity,
        receipt=r,
        assembly=read(root / "assembly.json"),
        svg=labels,
        request=read(root / "request.json"),
        bom={k: v[0] for k, v in table("cam/BOM.csv", ["ref", "part"]).items()},
        placement=table(
            "cam/placement.csv", ["ref", "x_um", "y_um", "face", "ccw_after_mirror"]
        ),
    )


def bounds(job):
    brief = job["request"]
    public = read(PUBLIC)
    one(
        p
        for p in public["projects"]
        if p["requirement"] == brief["text"]
        and p["size_mm"] == brief["size_mm"]
        and p["layers"] == brief["layers"]
    )
    run = job["receipt"]["execution"]
    s = job["source"]["source"]
    need(
        brief == run["brief"]
        and s["text"] == brief["text"]
        and run["common"] == public["common"],
        "brief",
    )
    common = run["common"]
    need(
        s["max_rise_c"] == common["max_temperature_rise_c"]
        and s["ambient_c"] == common["ambient_c"],
        "temperature",
    )

    def supply(suffix):
        volts, pct = map(
            float, one(re.findall(r"([\d.]+) V ±([\d.]+)% " + suffix, brief["text"]))
        )
        return [volts * (1 + t * pct * 0.01) for t in (-1, 1)]

    return dict(
        input_v=supply("输入"),
        output_v=supply("输出"),
        external_a=0.001 * float(one(re.findall(r"外供 ([\d.]+) mA", brief["text"]))),
        ambient_c=common["ambient_c"],
        max_rise_c=common["max_temperature_rise_c"],
        interface=common["interface"],
    )


def roles(d):
    result = {}
    for link in d["mux"]["selected"]:
        ref = link["header"]
        for assignment in link["assignments"].values():
            pin = ref + "." + str(assignment["header_pin"])
            remote = {
                "io": "bidirectional",
                "input": "drive",
                "output": "receive",
                "open_drain": "open_drain",
            }[assignment["role"]]
            need(
                pin not in result and pin in d["schematic"]["nets"][assignment["net"]],
                "mux",
            )
            result[pin] = remote
    return result


def expected_job(job):
    d = job["source"]
    assembly = job["assembly"]
    identity = job["identity"]
    need(
        assembly["board"]
        == d["key"]
        == identity["board"]
        == deck_key(d["board"])
        == job["receipt"]["board"],
        "board",
    )
    need(
        digest(d["routes"]) == identity["routes_sha256"]
        and job["receipt"]["revision"] == identity["revision"],
        "revision",
    )
    need(assembly["units"] == "um" and assembly["view"] == "top", "axes")
    parts = by_id(d["board"]["parts"])
    items = by_id(assembly["parts"])
    need(
        job["bom"]
        == d["schematic"]["bom"]
        == {k: v["mpn"] for k, v in items.items()}
        == {k: v["mpn"] for k, v in parts.items()},
        "BOM",
    )
    need(
        not set(job["bom"].values()).intersection(set(PEERS) - set(PARTS)),
        "socket fitted",
    )
    state = d["header_design"]
    need(
        state["contacts_requalified"] is False
        and state["qualified"] is False
        and not state["measured"],
        "claim",
    )
    ids = {h["id"]: h["pins"] for h in d["headers"].values()}
    need(
        len(ids) == len(d["headers"])
        and set(ids)
        == {k for k, v in items.items() if v["header"]}
        == {k for k, v in parts.items() if v["mpn"] in PARTS},
        "header set",
    )
    signals = roles(d)
    width = d["board"]["size"][0]
    desired = {}
    for ref, wire in sorted(ids.items()):
        part = parts[ref]
        a = items[ref]
        mpn = a["mpn"]
        n = PARTS[mpn]
        mate = PEERS[mpn]
        card = state["ratings"][ref]
        need(
            PEERS[mate] == mpn
            and card["parameters"]["mate_candidate"] == mate
            and card["parameters"]["mate_page"] == URL + mate
            and card["parameters"]["source_page"] == URL + mpn,
            "SKU",
        )
        need(
            a["rotation"] == part["rot"]
            and a["at"] == part["at"]
            and not a["polar"]
            and not part["bottom"],
            "orientation",
        )
        need(
            [*map(str, part["at"]), "T", str(part["rot"])] == job["placement"][ref],
            "placement",
        )
        need(job["svg"].count(f"{ref} {mpn} {part['rot']} deg CCW") == 1, "marking")
        need(len(wire) <= n and "GND" in wire, "ground")
        for index, (pin, mapping) in enumerate(
            zip(a["pins"], state["mating"][ref], strict=True)
        ):
            key = ref + "." + str(index + 1)
            net = (wire[index] or None) if index < len(wire) else None
            need(
                pin["id"] == key
                and pin["mark"] == ("1" if not index else "")
                and pin["net"] == (net or "")
                and net == mapping["net"],
                "polarity",
            )
            need(
                pin["at"] == mapping["pad_um"]
                and pin["post_um"]
                == mapping["post_um"]
                == absolute(part["at"], slot(n, index), part["rot"]),
                "mating centre",
            )
            need(job["svg"].count(key + " " + (net or "NC")) == 1, "pin label")
            if key not in signals:
                signals[key] = {
                    None: "leave_open",
                    "GND": "return",
                    "VIN": "supply_board",
                    "VEXT": "load",
                    "VCC": "sense_only",
                    "NRST": "release_or_sink",
                }[net]
        desired[ref] = counterpart(a, width, signals)
    return desired


def check_remote(job, candidate, expected):
    need(set(candidate) == set(expected), "counterpart list")
    width = job["source"]["board"]["size"][0]
    parts = by_id(job["assembly"]["parts"])
    for ref, item in candidate.items():
        local = parts[ref]
        n = PARTS[local["mpn"]]
        need(
            item["candidate"] == PEERS[local["mpn"]] and len(item["pins"]) == n,
            "receptacle",
        )
        for j, socket in enumerate(item["pins"]):
            back = 2 * (n // 2 - 1 - j // 2) + (j % 2)
            post = local["pins"][back]
            need(
                socket["socket_slot"] == j + 1
                and socket["net"] == post["net"]
                and socket["plug_pin"] == post["id"],
                "reverse columns",
            )
            at = absolute(item["center_um"], slot(n, j), item["ccw"])
            need(
                at == socket["socket_post_um"]
                and reflect(at, width) == post["post_um"],
                "face to face",
            )
    need(digest(candidate) == digest(expected), "remote role or overlay")
    return sum(len(x["pins"]) for x in candidate.values())


def dc_stress(job, requested, old):
    d = job["source"]
    src = d["supply_audit"]
    ref = d["headers"]["supply"]["id"]
    supply = [ref + ".1", ref + ".2"]
    output = [ref + ".3", ref + ".4"]
    spec = limits(d["schematic"]["bom"][ref])
    nominal = spec["per_contact_a_max"]
    need(nominal == 3 and spec["ta_c"] == [-40, 105], "limits")
    rails = verify_demand(d)["rails"]
    expected = requested["external_a"]
    near(rails["VEXT"]["branches"][output[0]]["max_ma"] * 0.001, expected)
    pressure = rails["VIN"]["pressure_ma"] * 0.001
    need(pressure > 0 and src["cases"] == d["physical"]["cases"], "cases")
    cases = []
    for idx, (p, q) in enumerate(
        zip(src["cases"], job["receipt"]["power"]["cases"], strict=True)
    ):
        loads = p["conditions"]["loads"]
        proof = q["solved"]
        need(
            q["index"] == idx
            and proof["board"] == d["key"]
            and proof["converged"] is True,
            "screen",
        )
        sources = [x for x in loads if x["source"] == supply]
        need(
            sources
            and all(
                x["amps"] > 0 and x["voltage_v"] in requested["input_v"]
                for x in sources
            ),
            "input",
        )
        vin = math.fsum(x["amps"] for x in sources)
        load = one(x for x in loads if x["sink"] == output)
        near(load["amps"], expected)
        dest = one(x for x in proof["terminals"] if x["sink"] == output)
        need(
            dest["source"] == load["source"]
            and load["voltage_v"] == src["source_v"][0],
            "terminal",
        )
        drop = dest["feed_mv"] + dest["return_mv"]
        near(load["voltage_v"] - 0.001 * drop, dest["actual_v"])
        low = 1000 * (dest["actual_v"] - requested["output_v"][0])
        high = 1000 * (requested["output_v"][1] - src["source_v"][1]) + drop
        cases.append(
            dict(
                id=p["id"],
                current_a=vin,
                pad_drop_mv=drop,
                low_margin_mv=low,
                high_margin_mv=high,
            )
        )
    need(cases and len(cases) == len({x["id"] for x in cases}), "case IDs")
    peak = max(x["current_a"] for x in cases)
    near(peak, old["power"]["input_a"])
    # Deliberately combine independent extrema. No claim of simultaneous operation.
    i = max(peak, pressure)
    o = expected
    broad = i + o
    hottest = max(requested["ambient_c"]) + requested["max_rise_c"]
    lower = min(x["low_margin_mv"] for x in cases)
    results = []
    for r in [
        spec["initial_mohm_max"],
        spec["conditioned_mohm_max"],
        2 * spec["conditioned_mohm_max"],
    ]:
        extra = r * (o + broad)
        heat = r * (i * i + o * o + 2 * broad * broad)
        results.append(
            dict(
                path_mohm=r,
                isolated_output_mv=2 * r * o,
                wide_output_mv=extra,
                lower_after_wide_mv=lower - extra,
                additional_output_loop_ohm=(lower - extra) / (1000 * o),
                remote_source_min_v_for_pad_min=requested["input_v"][0]
                + 0.001 * r * (i + broad),
                combined_upper_heat_mw=heat,
                worst_contact_k_w_to_105_if_preheated=(spec["ta_c"][1] - hottest)
                * 1000
                / heat,
            )
        )
    return dict(
        screens=cases,
        peak_screen_input_a=peak,
        other_pressure_input_a=pressure,
        actual_upper_input_a=src["demand"]["input_upper_ma"]
        and src["demand"]["input_upper_ma"] * 0.001,
        external_a=o,
        single_return_pressure_a=broad,
        required_fraction_of_3a_at_hot=broad / nominal,
        upper_contact_current_proven=False,
        hot_pressure_c=hottest,
        pressure=results,
        unknown_vref=rails["VCC"]["branches"][d["headers"]["debug"]["id"] + ".1"][
            "max_ma"
        ]
        is None,
        scope="Native rail cases are conditional. Aggregate bound separately uses the VIN pressure ledger, no external backdrive or extra ground currents. 60 mOhm is a two-half stress only. Contact ceilings are not a derating curve. Do not add a second 30 K temperature allowance to the board requirement.",
    )


def rigid_layout(candidate, board):
    # Nominal full seating only. A different plate pose must map all socket
    # centers to headers of the same contact count. No keying conclusion.
    width = board["size"][0]
    group = {
        k: (reflect(v["center_um"], width), len(v["pins"]), -v["ccw"] % 360)
        for k, v in candidate.items()
    }
    anchor = max(group, key=lambda k: group[k][1])
    orig, n, _ = group[anchor]
    rows = []
    for k, (goal, total, _) in group.items():
        if total != n:
            continue
        for turn in (0, 90, 180, 270):
            moved = rotate(orig, turn)
            shift = [a - b for a, b in zip(goal, moved, strict=True)]
            complete = True
            for at, count, deg in group.values():
                point = absolute(shift, at, turn)
                if not any(
                    m == count
                    and dst == point
                    and (m == 4 or (e - deg - turn) % 180 == 0)
                    for dst, m, e in group.values()
                ):
                    complete = False
                    break
            rows.append(
                dict(
                    anchor_to=k, ccw=turn, translation_um=shift, full_alignment=complete
                )
            )
    need(
        any(
            v["full_alignment"] and v["ccw"] == 0 and not any(v["translation_um"])
            for v in rows
        ),
        "rigid map",
    )
    return dict(
        anchor=anchor,
        choices=rows,
        full_alignments=sum(x["full_alignment"] for x in rows),
        scope="Optional monolithic overlay, nominal positions only. No partial, tilted, displaced or independent connector prevention.",
    )


def alternatives(o):
    # No transfer to the installed board. Family and experiment conditions are
    # deliberately retained even though the positional counts match.
    return [
        dict(
            family="Samtec BCS-125-F-D-TE / TSM-125-01-F-DV-A",
            selected=False,
            source="https://suddendocs.samtec.com/testreports/2397636_report_rev_1_qua.pdf#page=14",
            counts_a={"4": 4.1, "6": 3.5},
            rise_k=30,
            derated_pct=20,
            room_c=24.6,
            pressure_fraction_at_four=o / 4.1,
            exclusions=[
                "4 or 6 adjacent energized on 2x25",
                "no transfer to short unpegged variants or upper application temperature",
            ],
        ),
        dict(
            family="Amphenol TwinMate 2.54mm receptacle",
            selected=False,
            source="https://cdn.amphenol-cs.com/media/wysiwyg/files/documentation/gs-12-2041.pdf#page=3",
            max_positions=14,
            all_a=2,
            rise_k=30,
            still_air_c=25,
            pressure_fraction_at_four=o / 2,
            exclusions=[
                "receptacle only, no matched plug demonstrated",
                "no upper application temperature rise bound",
            ],
        ),
    ]


def reconstruct(job, remote=None):
    req = bounds(job)
    d = job["source"]
    old = study(d)
    plan = expected_job(job)
    n = check_remote(job, plan if remote is None else remote, plan)
    span = axial()
    center = (span["spacing_min_inclusive_um"] + span["spacing_max_exclusive_um"]) // 2
    budget = span["open_budget_um"] // 2
    trial = [window(span, center, u, 0) for u in [0, budget - 1, budget]]
    need(trial[1]["feasible"] and not trial[2]["feasible"], "exclusive boundary")
    need(
        all(x["nominal_clear"] for x in old["fit"].values()),
        "nominal counterpart collision",
    )
    top = max(p["package"]["height"] for p in d["board"]["parts"] if not p["bottom"])
    need(top < span["spacing_min_inclusive_um"], "top exceeds remote plane")
    reported = old["stack"]
    need(
        reported["face_height_um"] == span["face_um"]
        and reported["full_seat_stack_um"] == span["flush_stack_um"]
        and reported["simultaneous_axial_budget_um"] == span["open_budget_um"]
        and not reported["guaranteed"],
        "axial datum",
    )
    electrical = dc_stress(job, req, old)
    missing = ["installed_contact_temperature", "interface_peak_and_ground_envelope"]
    if any(
        not rating["limits"]["simultaneous_current_verified"]
        for rating in d["header_design"]["ratings"].values()
    ):
        missing.append("rated_hot_simultaneous_subset")
    if electrical["actual_upper_input_a"] is None:
        missing.append("application_current_bound")
    if electrical["unknown_vref"]:
        missing.append("reference_port")
    # No admission path for absent installation evidence. Report evidence, not a board verdict.
    return dict(
        request=req,
        board=d["key"],
        counterpart=plan,
        terminals=n,
        rigid=rigid_layout(plan, d["board"]),
        alternatives=alternatives(electrical["single_return_pressure_a"]),
        unkeyed=True,
        board_pin_legend_checked=True,
        wrong_power_full_rotations=old["wrong_vin_alignments"],
        spacing=dict(
            rebuilt=span,
            nominal_tail_only=axial((320, 320)),
            reported=reported,
            centered_trial=trial,
            full_stack_max_force_n=n * 2,
            full_stack_min_withdrawal_n=n * 0.3,
            scope="Independent 876 tail-centre correction. Front entry; normal position, no tilt. 0.64 TYP ±0.15 is a pressure. Tail stock, solder, warp, entrance geometry, tolerance distribution, wipe, retention and lateral alignment remain open.",
        ),
        dc=electrical,
        passive_bus=old["passive_bus"],
        missing=missing,
        extra_scope=[
            "socket PCB is an exported interface proposal, not an assembled part",
            "keying or wrong/partial insertion prevention",
            "remote retention, wipe, tolerance stack and cable qualification",
        ],
        socket_installed=False,
        qualified=False,
        measured=False,
        production=False,
        status="UNKNOWN" if missing else "REVIEW",
    )


def controls(job, expected):
    ref = job["source"]["headers"]["supply"]["id"]
    peer = expected["counterpart"][ref]
    k = one(i for i, h in job["source"]["headers"].items() if h["id"] == ref)
    edits = {
        "wrong_mate": lambda q, t: t[ref].update(candidate="incorrect"),
        "unmirrored": lambda q, t: t[ref].update(
            center_um=by_id(q["assembly"]["parts"])[ref]["at"]
        ),
        "wrong_role": lambda q, t: t[ref]["pins"][0].update(
            remote_role="independent_supply"
        ),
        "shift": lambda q, t: t[ref]["pins"][0]["socket_post_um"].__setitem__(
            0, peer["pins"][0]["socket_post_um"][0] + 1
        ),
        "swapped_socket": lambda q, t: t[ref]["pins"].reverse(),
        "cam_polarity": lambda q, t: q["placement"][ref].__setitem__(3, "-1"),
        "claim_measured": lambda q, t: q["source"]["header_design"].update(
            measured=True
        ),
        "missing_mark": lambda q, t: by_id(q["assembly"]["parts"])[ref]["pins"][
            0
        ].update(mark=""),
        "wrong_legend": lambda q, t: q["svg"].remove(ref + ".2 GND"),
        "wrong_label": lambda q, t: q["source"]["headers"][k]["pins"].reverse(),
        "polarized": lambda q, t: by_id(q["assembly"]["parts"])[ref].update(polar=True),
        "cam_socket": lambda q, t: q["bom"].update({ref: peer["candidate"]}),
        "sku_drift": lambda q, t: q["source"]["header_design"]["ratings"][ref][
            "parameters"
        ].update(mate_page=URL + "other"),
        "false_pressure": lambda q, t: q["source"]["supply_audit"]["demand"]["rails"][
            "VIN"
        ].update(pressure_ma=0),
        "false_active_upper": lambda q, t: q["source"]["supply_audit"]["demand"].update(
            input_upper_ma=42
        ),
        "lost_current": lambda q, t: q["source"]["supply_audit"]["demand"]["rails"][
            "VEXT"
        ]["branches"][ref + ".3"].update(max_ma=0),
        "fake_derating": lambda q, t: q["source"]["header_design"]["ratings"][ref][
            "limits"
        ].update(simultaneous_current_verified=True),
        "revision_drift": lambda q, t: q["identity"].update(revision="different"),
        "power_drift": lambda q, t: q["receipt"]["power"]["cases"][0]["solved"].update(
            board="other"
        ),
        "lost_terminal_drop": lambda q, t: one(
            v
            for v in q["receipt"]["power"]["cases"][0]["solved"]["terminals"]
            if v["sink"][0] == ref + ".3"
        ).update(actual_v=0),
    }
    rejected = {}
    for name, edit in edits.items():
        q = deepcopy(job)
        remote = deepcopy(expected["counterpart"])
        edit(q, remote)
        try:
            reconstruct(q, remote)
        except (ValueError, KeyError, AssertionError) as ex:
            rejected[name] = str(ex)
        else:
            raise AssertionError(name)
    return rejected


def audit(package, mutate=False, *, raw=None, remote=None):
    sources = references(raw, mutate)
    job = read_job(package)
    if remote is not None:
        need(job["identity"] == remote["identity"], "stale overlay")
    ans = reconstruct(job, None if remote is None else remote["counterpart"])
    rejected = controls(job, ans) if mutate else {}
    need(packet(Path(package))[1] == job["identity"], "revision changed")
    return dict(
        schema="ContactInterface/1",
        identity=job["identity"],
        method_sha256=sha(Path(__file__)),
        sources=sources,
        rejected=rejected,
        review_dependencies={
            "pair": sha(Path(legacy.__file__)),
            "demand": sha(Path(demand.__file__)),
            "requirements": sha(PUBLIC),
        },
        **ans,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ["package", "out", "raw", "remote"]:
        cli.add_argument("--" + key, type=Path, required=key in ("out", "package"))
    cli.add_argument("--mutate", action="store_true")
    a = cli.parse_args()
    data = audit(
        a.package, a.mutate, raw=a.raw, remote=read(a.remote) if a.remote else None
    )
    with a.out.open("x", encoding="utf8") as f:
        json.dump(data, f, ensure_ascii=False, allow_nan=False, indent=2)
    print(
        data["identity"]["revision"][:8],
        data["status"],
        data["terminals"],
        len(data["rejected"]),
    )
