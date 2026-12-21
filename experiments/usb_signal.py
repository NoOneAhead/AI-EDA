"""USB sink-to-UART geometry and archived timing checks. No solver or field calls."""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
from math import dist, floor, isclose, sqrt
from pathlib import Path

import usb_parts_032 as usb
import usb_panel
import usb_stock_signal as fixed
import usb_review_046 as rv
import usb_repair_046 as rr
from peer_origin_061 import inventory, partition
from package_046 import revision
from usb_review_046 import check


def digest(v):
    return sha256(
        json.dumps(
            v,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()


def read(path):
    return json.loads(
        path.read_bytes(),
        object_pairs_hook=usb.unique_map,
        parse_constant=usb.finite_number,
    )


def binding(pkg, root):
    idx = read(pkg / "receipt.json")
    files = inventory(pkg)
    check(
        idx["schema"] == "ReviewPackage/1"
        and files == idx["entries"]
        and revision(files) == idx["revision"]
        and files["request.json"] == idx["brief_digest"]
        and files["schematic.json"] == idx["projection"]["mapping_sha256"]
        and read(pkg / "cam/manifest.json")
        == {
            k[4:]: v
            for k, v in files.items()
            if k.startswith("cam/") and k != "cam/manifest.json"
        },
        "revision or manifest",
    )
    d, src, review, sheet = [
        read(pkg / (n + ".json")) for n in ("design", "source", "review", "schematic")
    ]
    c = review["candidate"]
    check(
        all(
            x.get(k, False) is False
            for x in (d, src, review, idx)
            for k in ("measured", "production", "qualified")
        )
        and d["key"] == sheet["board"] == idx["board"] == review["board"]
        and d["base_key"] == src["key"] == idx["source_key"]
        and not d["open"]
        and c["ok"] is True
        and all(
            d[k] == c[k]
            for k in ("base_key", "board", "key", "routes", "open", "contacts")
        )
        and sheet["review"]["routes_sha256"] == digest(d["routes"]),
        "final copper or authority",
    )
    b = d["board"]
    spec, base, x = idx["design_spec"], idx["base_spec"], idx["execution"]
    selected = src["usb_repair"]["selected"]
    expected = dict(
        base, detail=True, line_um=selected["line_um"], pitch_um=selected["pitch_um"]
    )
    expected["launch"] = base["launch"] | {
        k: selected[k]
        for k in ("outer_um", "fold_reserve_um", "thermal")
        if k in selected
    }
    # A precise EP is a property of the assembled candidate, not a search knob.
    if any(
        "chamfer_um" in land
        for p in b["parts"]
        for land in p["package"]["lands"].values()
    ):
        expected["launch"]["ep_corners"] = True
    path = root / rv.BOOK
    book = read(path)
    sha = sha256(path.read_bytes()).hexdigest()
    lib = read(root / rv.PROCESS)
    panel = usb_panel.augment(book, d, src, root)
    usb_panel.package(pkg, d, sheet, panel)
    stock = fixed.binding(d, src, book, root, sha, lib[b["process"]], base)
    if stock:
        expected["launch"]["via_pitch_um"] = stock["via_pitch_um"]
    pub = read(root / rv.PUBLIC)
    brief = read(pkg / "request.json")
    check(
        x["brief"] == brief
        and x["common"] == pub["common"]
        and x["op"] == "hardware_project"
        and digest(x) == idx["execution_digest"]
        and any(
            p["requirement"] == brief["text"]
            and p["size_mm"] == brief["size_mm"]
            and p["layers"] == brief["layers"]
            for p in pub["projects"]
        )
        and base == read(root / rv.BASE)
        and idx["engine"] == base["op"]
        and idx["books"] == ["usb_parts"]
        and spec == expected
        and brief["stage"] == "review"
        and src["usb_repair"]["source_sha256"] == digest(base)
        and all(b["dielectric"][k] == spec["launch"]["outer_um"] for k in (0, -1))
        and not src["usb_repair"]["protocol"]
        and src["link"] == d["link"] == c["link"] == spec["link"]
        and b["size"] == spec["size_um"] == [v * 1000 for v in brief["size_mm"]]
        and len(b["copper"]) == brief["layers"] == 4
        and b["min_finished_um"] >= x["common"]["min_finished_via_mm"] * 1000
        and all(
            b[k] >= v * 1000
            for k, v in zip(
                ("line", "gap"), x["common"]["minimum_trace_gap_mm"], strict=True
            )
        ),
        "request changed",
    )
    thermal = spec["launch"].get("thermal")
    if thermal:
        check(
            src["cooling"]["profile"] == thermal
            and b["copper"]
            == [
                thermal["outer_copper_um"],
                thermal["inner_copper_um"],
                thermal["inner_copper_um"],
                thermal["outer_copper_um"],
            ],
            "foil mismatch",
        )
    check(
        path.with_suffix(".sha256").read_text().strip() == sha
        and book["schema"] == "UsbParts/1",
        "book",
    )
    pins, bom = partition(d, pkg)
    check(
        bom == src["bom"] == sheet["schematic"]["bom"]
        and d["schematic"] == rv.topology(src)
        and usb.connected(src, book) == usb.connected(sheet["schematic"], book)
        and len(sheet["terminals"]) == len(pins)
        and {t["id"]: {k: t[k] for k in pins[t["id"]]} for t in sheet["terminals"]}
        == pins,
        "physical circuit or schematic",
    )
    x = dict(
        revision=idx["revision"],
        design_sha256=files["design.json"],
        source_sha256=files["source.json"],
        board_sha256=digest(b),
        routes_sha256=digest(d["routes"]),
        manifest_sha256=files["cam/manifest.json"],
        receipt_sha256=sha256((pkg / "receipt.json").read_bytes()).hexdigest(),
        book_sha256=sha,
    )
    x["process_sha256"] = sha256((root / rv.PROCESS).read_bytes()).hexdigest()
    if stock:
        x["fixed_stock"] = stock
    if panel:
        x["attachment"] = panel
    return d, src, spec, book, lib, x, c


def ep_cut(b, ref, book, launch):
    """Check the QFN land in package coordinates before projecting onto the top layer."""
    cuts = {
        (p["id"], key): land["chamfer_um"]
        for p in b["parts"]
        for key, land in p["package"]["lands"].items()
        if "chamfer_um" in land
    }
    check(launch.get("ep_corners", False) is bool(cuts), "missing or undeclared EP cut")
    if not cuts:
        return None
    u = next(p for p in b["parts"] if p["id"] == ref)
    pkg = u["package"]
    card = book["parts"][u["mpn"]]
    ep = card["ep"]
    key = str(ep["pin"])
    xy = {label: at for label, _, _, at, _ in pkg["sites"]}
    land = pkg["lands"][key]
    n = ep["chamfer_um"]
    check(
        not u["bottom"]
        and u["rot"] in (0, 90, 180, 270)
        and ep["chamfer"] == "upper_left"
        and n == 350
        and xy["1"] == card["pads_um"][0][:2]
        and xy["1"][0] < 0 < xy["1"][1]
        and xy[key] == [0, 0]
        and [r[0] for r in pkg["sites"] if r[-1] == key] == [key]
        and land["rect"] is True
        and land["size"] == card["pads_um"][int(key) - 1][2:] == [3350, 3350]
        and cuts == {(ref, key): [-n, n]}
        and all(type(i) is int for i in cuts[ref, key]),
        "EP cut direction or site",
    )
    a = land["size"][0] // 2
    placement = dict(at_um=u["at"], angle=u["rot"], face="T")

    def place(x, y):
        return rv.dt.absolute(placement, [x, y], land["size"])[0]

    margin = min(
        2 * a - n + x - y - sum(land["paste"]) / 2 for x, y in land["paste_offsets"]
    ) / sqrt(2)
    check(margin >= 0, "stencil over EP cut")
    return dict(
        terminal=f"{ref}.{key}",
        source=ep["source"],
        local_um=[-n, n],
        pin1_um=place(*xy["1"]),
        centre_um=place(0, 0),
        removed_corner_um=place(-a, a),
        edge_um=[place(-a + n, a), place(-a, a - n)],
        removed_area_um2=n * n // 2,
        stencil_to_cut_um=margin,
        scope="Nominal land. CAM union, mask and process are separate checks.",
    )


def paired(lines, other, pitch):
    # Project only exact-pitch partners. A nearer unrelated stub must not hide a parallel run.
    length = 0
    for a, z in lines:
        if a[2] != z[2] or (a[0] != z[0] and a[1] != z[1]):
            continue
        axis = 0 if a[0] == z[0] else 1
        matches = [
            (p, q)
            for p, q in other
            if p[axis] == q[axis] and abs(p[axis] - a[axis]) == pitch
        ]
        length += rr.sections([(a, z)], matches).get((a[2], pitch), 0)
    return length


def geometry(b, routes, pair, pins, view):
    traces, stubs, transitions, lengths, rounded = [], [], [], [], []
    depth = sum(b["copper"]) + sum(b["dielectric"])
    counts = []
    for label, net in zip(("dp", "dm"), pair["nets"], strict=True):
        rail = view["pair"][label]
        r = routes[net]
        ends = [pins[rail[k]] for k in ("source", "destination", "tvs")]
        path = rr.path(r, *ends)
        traces.append(path)
        check(
            all(a != z and k in (1, 4) for a, z, k in r["lines"])
            and not r.get("probe")
            and not r.get("width_um")
            and rail["tvs_on_shortest"],
            "unsupported data trace or bypass",
        )
        lengths.append(sum(dist(a, z) for a, z in path if a[2] == z[2]))
        rounded.append(sum(floor(dist(a, z) + 0.5) for a, z in path if a[2] == z[2]))
        via = {tuple(v["at"]): v for v in r["vias"]}
        changes = [via[a[:2]] for a, z in path if a[2] != z[2]]
        check(
            len(changes) == len(via) == len(r["vias"]) == pair.get("transitions", 0)
            and all(v["first"] == 1 and v["last"] == 4 for v in changes),
            "missing or spare transition",
        )
        transitions.append(changes)
        stub = sum(dist(a, z) for a, z, _ in r["lines"]) - lengths[-1]
        check(
            abs(stub - rail["inactive_branch_tree_um"]) < 1e-6
            and -1e-6 <= stub <= pair["max_stub_um"] + 1e-6,
            "stub or unaccounted segment",
        )
        stubs.append(max(0, stub))
        counts.append(len(changes))
    for v, w in zip(*transitions, strict=True):
        check(
            v["tool"] == w["tool"]
            and v["land"] == w["land"]
            and dist(v["at"], w["at"]) == pair["via_pitch_um"]
            and any(
                g["first"] == 1
                and g["last"] == 4
                and max(dist(t["at"], g["at"]) for t in (v, w)) <= pair["stitch"]
                for g in routes[b["ground"]]["vias"]
            ),
            "paired via or ground return",
        )
    coupled = min(paired(traces[j], traces[1 - j], pair["pitch"]) for j in range(2))
    free = max(lengths) - coupled
    totals = [x + n * depth for x, n in zip(lengths, counts)]
    check(
        coupled > 0
        and free <= pair["free"]
        and abs(totals[0] - totals[1]) <= pair["skew"]
        and min(totals) >= pair["min_length"],
        "decoupling, free length or skew",
    )
    for j, label in enumerate(("dp", "dm")):
        mid = totals[j] - counts[j] * (b["copper"][0] + b["copper"][-1]) / 2
        check(
            abs(mid - view["pair"][label]["total_um"]) < 1e-6, "centreline disagreement"
        )
    spans = [rr.sections(traces[j], traces[1 - j]) for j in range(2)]
    service = [x + n * depth for x, n in zip(rounded, counts)]
    measured = dict(
        length_um=service,
        skew_um=abs(service[0] - service[1]),
        coupled_um=coupled,
        uncoupled_max_um=max(rounded) - coupled,
        paired_transitions=counts[0],
    )
    view.update(
        through_um=totals,
        stub_um=stubs,
        coupled_um=coupled,
        uncoupled_max_um=free,
        uncoupled_margin_um=pair["free"] - free,
        geometric_skew_um=abs(totals[0] - totals[1]),
    )
    return spans, measured


def sections(b, link, spans, width, jobs):
    table = {}
    for layer, pitch in sorted(set(spans[0]) | set(spans[1])):
        records = []
        for corner in link["corners"]:
            width_um = width - 2 * corner["etch_um"]
            z = dict(
                op="impedance",
                level=3,
                copper_um=b["copper"][layer - 1],
                width_um=width_um,
                er=corner["er"],
                height_um=b["dielectric"][0 if layer == 1 else -1]
                * corner["dielectric_scale"],
            )
            if pitch:
                check(pitch > width_um, "touching pair")
                z["gap_um"] = pitch - width_um
            key = digest(z)
            records.append(jobs.setdefault(key, z))
        table[layer, pitch] = dict(
            layer=layer,
            pitch_um=pitch,
            length_um=[v.get((layer, pitch), 0) for v in spans],
            cases=[list(jobs).index(digest(x)) for x in records],
        )
    return table


def integrate(raw, view, b, link, pair, table, measure, jobs):
    """Only use archived native speeds after independently accounting for every segment."""
    src = raw["link"]
    (item,) = src["pairs"]
    check(
        raw["geometry_drc"]
        and not raw["open"]
        and src["protocol"] is False
        and item["endpoints"]
        == [
            [view["pair"][k][end] for k in ("dp", "dm")]
            for end in ("source", "destination")
        ]
        and item["nets"] == pair["nets"]
        and all(item["geometry"][k] == v for k, v in measure.items())
        and item["geometry"]["pitch_um"] == pair["pitch"]
        and item["geometry"]["line_um"] == b["line"],
        "stored geometry",
    )
    cond = deepcopy(src["conditions"])
    for z in cond["corners"]:
        z.pop("mesh_um", None)
    check(cond == link, "changed corners")
    ret = []
    for i, (corner, data) in enumerate(
        zip(link["corners"], item["corners"], strict=True)
    ):
        full = data["full_trunk"]
        rows = {(v["layer"], v["pitch_um"]): v for v in full["sections"]}
        check(
            i == data["index"]
            and rows.keys() == table.keys()
            and len(rows) == len(full["sections"]),
            "missing section",
        )
        vertical = sum(b["dielectric"]) * corner["dielectric_scale"] + sum(b["copper"])
        times = [
            measure["paired_transitions"] * vertical * sqrt(corner["er"]) / 299.792458
        ] * 2
        for key, row in rows.items():
            actual = dict(row["section"])
            actual.pop("mesh_um", None)
            expected = table[key]
            check(
                actual == jobs[expected["cases"][i]]
                and 0 <= row["field_residual_inf"] <= 1e-9
                and link["min_ohm"] <= row["diff_ohm"] <= link["max_ohm"]
                and row["reference_layer"] == (2 if key[0] == 1 else 3)
                and row["estimate"] == ("parallel" if key[1] else "twice_isolated")
                and 1 <= row["delay_s_m"] * 299792458 <= sqrt(corner["er"])
                and all(
                    isclose(x, y, abs_tol=1e-6)
                    for x, y in zip(
                        row["length_um"], expected["length_um"], strict=True
                    )
                ),
                "section or velocity",
            )
            for j, length in enumerate(expected["length_um"]):
                times[j] += length * 1e6 * row["delay_s_m"]
        skew = abs(times[0] - times[1])
        check(
            all(
                isclose(x, y, abs_tol=1e-6)
                for x, y in zip(times, full["delay_ps"], strict=True)
            )
            and isclose(skew, full["skew_ps"], abs_tol=1e-6)
            and max(times) <= link["max_delay_ps"]
            and skew <= link["max_skew_ps"],
            "timing integral",
        )
        ohms = [v["diff_ohm"] for v in rows.values()]
        check(
            full["diff_range_ohm"] == [min(ohms), max(ohms)], "stored impedance range"
        )
        ret.append(
            dict(delay_ps=times, skew_ps=skew, native_range_ohm=full["diff_range_ohm"])
        )
    return ret


def trace(d, src, spec, book, lib):
    from reference_bridge import width_policy
    b = d["board"]
    q = rv.project(d | d["schematic"])
    deck = usb.deck_check(q, book)
    check(not deck["issues"], "device layout")
    names = deck["contract"]
    cut = ep_cut(b, names["bridge"], book, spec["launch"])
    link = q["link"]
    (pair,) = b["coupled"]
    panel = book["interfaces"].get("panel")
    if panel:
        check(pair["transitions"] == 0 and "fold_reserve_um" not in pair
              and "fold_exit_at_edge" not in pair and pair["max_stub_um"] == pair["stub_skew_um"] == 0
              and spec["max_stub_um"] >= 0, "direct surface pair")
    nets = [names["dp"], names["dm"]]
    routes = {r["net"]: r for r in q["routes"]}
    source = {r["net"]: r for r in src["result"]["routes"]}
    check(
        b["ground"] == names["ground"] == b["planes"][str(pair["reference"])]
        and pair["nets"] == nets
        and pair["pitch"] == spec["pitch_um"]
        and b["line"] == spec["line_um"]
        and pair["max_stub_um"] == (0 if panel else spec["max_stub_um"])
        and pair["free"] <= 8000
        and pair["skew"] <= 500
        and pair["stitch"] <= 2000
        and pair["via_pitch_um"] == spec["launch"]["via_pitch_um"]
        and (panel or pair["fold_reserve_um"] == spec["launch"]["fold_reserve_um"])
        and not b["rules"].get("pair_width_um")
        and (not any(x.get("width_um") for x in routes.values())
             or (src["electrical"].get("topology") == fixed.TOPOLOGY
                 and src.get("ground_bridge",{}).get("changed") is True
                 and width_policy(b,q["routes"])))
        and src["board"]["parts"] == b["parts"]
        and src["board"]["coupled"] == b["coupled"]
        and all(source[k] == routes[k] for k in nets),
        "source pair changed",
    )
    keys = digest(q["routes"])
    gaps = rr.geometry(b, q["routes"], lib)
    policy = lib[b["process"]]
    margin = min(k["spacing_headroom_um"] for k in gaps.values())
    check(
        floor(margin + 1e-8) == src["usb_repair"]["selected"]["trace_reserve_um"],
        "spacing evidence",
    )
    connectors = usb_panel.sink(book)
    contacts = book["parts"][q["bom"][names["connector"]]]["pins"]
    c = rv.copper(q, book, deck)
    fixed_stock = src["electrical"].get("topology") == fixed.TOPOLOGY
    if fixed_stock:
        c["reference_apertures"] = fixed.planes(q, policy, c["data_plane_projection"], surface=bool(panel))
    c["fold_reference"] = (dict(kind="plane", verified_interior=None, layer=2, fold=False)
                           if panel else rv.local_ground(q, deck, policy))
    ref = c["fold_reference"]
    check(
        ref["kind"] == "plane"
        or (
            ref.get("verified_interior") is True
            and ref["uncovered_max_height_um2"] == 0
        ),
        "ground fold coverage",
    )
    check(
        all(v is not None for v in c["ground_to_first_plane_um"].values()),
        "unconnected clamp return",
    )
    pins = rv.pin_xy(b)
    screens = src.get("usb_repair", {}).get("screens", [])
    check([x["orientation"] for x in screens] == ["primary", "reverse"], "two views")
    ports = src["usb_repair"]["ports"]
    jobs = {}
    for i, view in enumerate(c["orientations"]):
        starts = []
        if panel:
            active = [view["orientation"] + label for label in ("6", "7", "5")]
            side = screens[i]["orientation"]
            check(screens[i]["type_c_contacts"] == active == panel[side]
                  and screens[i]["board_pins"] == pair["pins"][0]
                  and ports["pull_down"] == [] and panel == src["electrical"]["attachment"]
                  and ports["cable"] == {k: v for k,v in panel.items() if k != "catalog_sha256"},
                  "orientation or CC witness")
            view["type_c_contacts"] = active
            view["end_to_end_verified"] = False
        for signal, label in zip(("dp", "dm"), ("6", "7")):
            pin = (2 if signal == "dp" else 3) if panel else contacts.index(view["orientation"] + label) + 1
            check(
                pin in connectors[signal + "_pins"]
                and view["pair"][signal]["source"] == f"{names['connector']}.{pin}",
                "physical pin polarity",
            )
            starts.append(view["pair"][signal]["source"])
        check(
            ports[screens[i]["orientation"]] == starts
            and ports["cc"][i] == view["rd_pin"]
            and ports["sink"] == [view["pair"][k]["destination"] for k in ("dp", "dm")]
            and ports["data_protection"]
            == [view["pair"][k]["tvs"] for k in ("dp", "dm")]
            and ports["supply_tvs"] == names["vbus_esd"]
            and ports["rd_ohm"] == (panel["rd_ohm"] if panel else connectors["cc_rd_ohm"]),
            "port mapping",
        )
        if not i:
            check(
                pair["pins"]
                == [starts, [view["pair"][k]["destination"] for k in ("dp", "dm")]],
                "primary contacts",
            )
        spans, measure = geometry(b, routes, pair, pins, view)
        table = sections(b, link, spans, b["line"], jobs)
        view.update(
            sections=list(table.values()),
            native_timing=None,
            uncorrelated_bound_covers_limit=view["independent_er_skew_ps"]
            <= link["max_skew_ps"],
        )
        rows = [screens[i][name] for name in ("audit", "refined_audit")]
        selected = screens[i]["selected"]
        check(
            (selected["key"] == d["key"]) == (i == 0 or bool(panel))
            and selected["routes"] == keys
            and all(
                row["link"]["board_key"] == selected["key"]
                and row["link"]["routes_sha256"] == keys
                for row in rows
            ),
            "mixed timing copper",
        )
        if fixed_stock:
            side = fixed.side(b, routes, pair, pins, view, policy)
            for row in rows:
                fixed.audit_side(row["link"]["pairs"][0], side, b["ground"])
            view["mesh_check"] = fixed.mesh(link, selected, rows)
        view["native_timing"] = [
            integrate(row, view, b, link, pair, table, measure, list(jobs.values()))
            for row in rows
        ]
    if fixed_stock:
        check(
            isclose(
                src["usb_repair"]["selected"]["min_margin_ohm"],
                min(
                    v["mesh_check"]["margin_after_delta_ohm"] for v in c["orientations"]
                ),
                abs_tol=1e-10,
            ),
            "USB selected impedance margin",
        )
    return dict(
        copper=c,
        **({"ep_cut": cut} if cut else {}),
        spacing=gaps,
        field_jobs=list(jobs.values()),
        geometry_checked=True,
        corners=link["corners"],
        limits={k: v for k, v in link.items() if k not in ("basis", "corners")},
        ports=names,
        margin_um=margin,
        etched_min_trace_um=b["line"] - 2 * policy["etch"],
        etched_min_gap_um=min(k["etched_min_gap_um"] for k in gaps.values()),
        archived_timing_checked=all(
            row["native_timing"] is not None for row in c["orientations"]
        ),
        independent_field=False,
        protocol=False,
        measured=False,
        qualified=False,
        status="HOLD",
        scope="Centreline trees and section geometry. Timing integral uses archived native speeds only on matching final routes. No independent impedance, package, stub loading, immunity, eye or production proof.",
    )


def shoulder(board, pins, run, action):
    """Verify an extra parallel stroke with an actual, newly closed cap-to-pad opening."""
    from itertools import product
    from math import cos, pi

    from shapely import LineString, union_all

    from interface_erc_062 import fill_slot
    from link_optimize_042 import inventory

    width = board["line"]
    check(action["shoulder"] is True and len(action["added"]) == 2, "shoulder shape")
    first, second = action["added"]
    fill_slot(board, pins, run, dict(action, added=[first]))
    a, z, layer = first
    u, v, face = second
    axial = int(a[0] == z[0])
    n = 1 - axial
    extensions = a[axial] - u[axial], v[axial] - z[axial]
    check(
        face == layer
        and a[n] == z[n]
        and a[axial] < z[axial]
        and u[n] == v[n]
        and abs(u[n] - a[n]) == width // 2 - 1
        and extensions in ((width, 0), (0, width)),
        "shoulder offset or extension",
    )
    check(
        any(
            LineString([u, v]).intersects(LineString([p, q]))
            for p, q, k in run["lines"]
            if k == layer
        ),
        "floating shoulder",
    )
    # Only width-uniform unprotected outer nets may be altered. The other pads
    # and via lands can also shadow the opening. Do not infer a slit from the
    # endpoint-to-pad distance alone. Use circumscribed copper for an opening
    # witness, inscribed copper for closure, and exact unrounded segment ends.
    shapes = [
        (shape, r, tag)
        for net, k, shape, r, tag in inventory(board, [run], {})
        if k == layer and net == run["net"]
    ]
    pads = [(shape, tag) for shape, r, tag in shapes if r == 0]
    trails = [(LineString([x, y]), width / 2, None) for x, y, _ in (first, second)]

    def copper(features, factor):
        return union_all(
            [
                shape.buffer(r * factor, quad_segs=64) if r else shape
                for shape, r, _ in features
            ]
        )

    prior = copper(shapes + trails[:1], 1 / cos(pi / 256))
    final = copper(shapes + trails, 1)
    evidence = []
    for line, end, (pad, tag) in product((0, 1), (0, 1), pads):
        p = (first, second)[line][end]
        lo, hi = pad.bounds[:2], pad.bounds[2:]
        q = [max(lower, min(x, upper)) for x, lower, upper in zip(p, lo, hi)]
        # The nearest point must lie beyond this cap, not along the parallel edge.
        if (q[axial] - p[axial]) * (2 * end - 1) <= 0:
            continue
        gap = dist(p, q) - width / 2
        if not 0 < gap < board["gap"]:
            continue
        ray = LineString([p, q])
        check(final.covers(ray), "uncovered shoulder-to-pad interval")
        visible = ray.difference(prior).length
        if line == 0 and extensions[end] and visible > 1e-7:
            evidence.append(
                dict(
                    pad=tag,
                    cap_um=p,
                    nearest_um=q,
                    gap_um=gap,
                    visible_lower_um=visible,
                    uncovered_after_um=0,
                )
            )
    check(evidence, "no new exposed pad opening")
    return dict(net=run["net"], layer=layer, closures=evidence)


def lineage(src, d, access, policy):
    """Undo fixture branches, replay any outer slit repair, then undo clearance reservations."""
    from usb_thermal_051 import foreign
    from capture_erc_061 import surface_history

    b = src["board"]
    r = src["result"]
    log = src.get("outer_fill")
    from reference_bridge import replay as bridge_replay
    bridge = bridge_replay(src,d,access,policy)
    changed = bridge and bridge["changed"]
    stage = src["before_surface"] if changed else r
    pre = r.get("before_fill", stage["routes"])
    source_sha = digest(r["routes"])
    check(
        src["key"] == r["key"]
        and digest([r["key"], r["routes"]]) == r["revision"]
        and r["link"]["routes_sha256"] == source_sha,
        "source revision",
    )
    check(
        d["board"] == dict(b, probes=[x["net"] for x in access["added"]])
        and not b["probes"],
        "fixture nets",
    )
    # A legacy package has a DFT operation only. Require its inverse to reproduce the source.
    expected = (
        log
        if log is not None
        else dict(
            actions=[],
            checks=0,
            held=[],
            before_sha256=source_sha,
            after_sha256=source_sha,
        )
    )
    if changed:
        b = stage["board"]
        gaps = surface_history(dict(stage, surface=expected, dft={"added":[]}))
    else:
        gaps = surface_history(dict(d, surface=expected, dft=access))
    after = digest(stage["routes"])
    check(
        gaps["after"] == after
        and gaps["before"] == digest(pre)
        and ("before_fill" in r) == (gaps["before"] != after),
        "fill lineage",
    )
    if log is not None:
        from interface_erc_062 import fill_slot

        locked = set(b["locked"]) | set(b["planes"].values()) | {b["ground"]}
        locked.update(n for pair in b["coupled"] for n in pair["nets"])
        for k in ("width_um", "pair_width_um", "clearance"):
            locked.update(b["rules"].get(k, {}))
        for run in pre:
            if run.get("width_um") or any(
                v["drill"] != "through"
                or (v["first"], v["last"]) != (1, 4)
                or any(
                    v.get(k) for k in ("nfp", "backdrill", "vip", "filled", "capped")
                )
                for v in run["vias"]
            ):
                locked.add(run["net"])
        locked.update(sensitive_nets(b))
        check(
            not b["pairs"]
            and log["protected"] == sorted(locked)
            and log["layers"] == [1, 4],
            "protected nets",
        )
        replay = {row["net"]: deepcopy(row) for row in pre}
        pins = rv.pin_xy(b)
        last = {}
        for action in log["actions"]:
            name = action["net"]
            extra = action["added"]
            key = name, extra[0][2]
            check(
                name not in locked
                and key[1] in log["layers"]
                and all(a != z for a, z, _ in extra)
                and last.get(key, action["before"]) == action["before"],
                "protected or inner fill",
            )
            if "shoulder" in action:
                witness = shoulder(b, pins, replay[name], action)
                gaps.setdefault("shoulders", []).append(witness)
            else:
                fill_slot(b, pins, replay[name], action)
            replay[name]["lines"].extend(extra)
            last[key] = action["after"]
        check(list(replay.values()) == stage["routes"], "fill changed original")
    proof = dict(
        source_revision=r["revision"],
        source_routes_sha256=source_sha,
        outer_fill=(
            dict(gaps, protected=log["protected"]) if log is not None else None
        ),
        probes=len(access["added"]),
    )
    if bridge:
        proof["ground_bridge"] = bridge
    stock = src["electrical"].get("topology") == fixed.TOPOLOGY
    if "local_cleanup" in src or "before_local" in r:
        import outer_local

        check(stock and log is not None and "local_cleanup" in src, "unexpected local cleanup")
        initial = r.get("before_local", pre)
        proof["local_cleanup"] = outer_local.audit(b, src["local_cleanup"], initial, pre, locked)
        check(("before_local" in r) == (initial != pre), "local cleanup prefix")
        pre = initial
    if stock or src.get("cooling", {}).get("profile", {}).get("antipad_reserve"):
        plane = src.get("plane") if stock else src["cooling"]["plane"]
        check(plane and (not stock or "cooling" not in src), "plane evidence missing")
        original = deepcopy(pre)
        before = foreign(original, b)
        after = foreign(d["routes"], b)
        check(
            plane["revision"] == digest([stage["key"], pre])
            and plane["etch_um"] == policy["etch"]
            and plane["gap_um"] == b["gap"]
            and before == after
            and len(before) == len(plane["edits"]) > 0,
            "antipad coverage",
        )
        for e in plane["edits"]:
            h = before[(e["net"], *e["at"])]
            check(
                h["anti"] == e["to"] > e["from"]
                and (
                    not stock
                    or (
                        e["from"] == fixed.anti(b, policy, foreign=False)
                        and e["to"] == fixed.anti(b, policy, foreign=True)
                    )
                )
                and e["before_um"] < 0 <= e["after_um"]
                and all(
                    (e[k] - h["land"]) / 2 - 2 * plane["etch_um"] - plane["gap_um"]
                    == e[t]
                    for k, t in (("from", "before_um"), ("to", "after_um"))
                ),
                "antipad reserve",
            )
            h["anti"] = e["from"]
        check(
            digest([stage["key"], original]) == plane["before_revision"], "nominal revision"
        )
        proof["antipads"] = dict(
            n=len(before), before=plane["before_revision"], after=plane["revision"]
        )
    return proof


def sensitive_nets(board):
    # In this interface library there is no switching converter or array package.
    for p in board["parts"]:
        for tag, func, _, _, key in p["package"]["sites"]:
            if tag not in p["bind"]:
                continue
            land = p["package"]["lands"][key]
            name = func.upper().rstrip("0123456789")
            if (
                name in ("SW", "BST", "COMP", "VSENSE", "SENSE")
                or name.endswith("_SENSE")
                or not land["rect"]
                or land["smd"]
                or land.get("paste_offsets") is not None
                or any(
                    land.get(k)
                    for k in ("pth_um", "vip_um", "extra_copper_um", "paste_windows_um")
                )
            ):
                yield p["bind"][tag]


def controls(d, src, spec, book, lib, review):
    """Exercise inner checks downstream of receipt hashing. No engine or disk edits."""
    rejected = []

    def bad(name, apply):
        try:
            apply()
        except (ValueError, AssertionError) as err:
            rejected.append(dict(name=name, reason=str(err)))
            return
        raise ValueError("accepted " + name)

    policy = lib[d["board"]["process"]]
    if spec["launch"].get("ep_corners"):
        ref = usb.wiring(d["schematic"], book)["bridge"]
        for label, cut in [
            ("omitted_ep_cut", None),
            ("mirrored_ep_cut", [350, 350]),
            ("short_ep_cut", [-349, 350]),
        ]:
            board = deepcopy(d["board"])
            u = next(p for p in board["parts"] if p["id"] == ref)
            land = u["package"]["lands"][str(book["parts"][u["mpn"]]["ep"]["pin"])]
            if cut is None:
                del land["chamfer_um"]
            else:
                land["chamfer_um"] = cut
            bad(label, lambda: ep_cut(board, ref, book, spec["launch"]))
    changed = deepcopy(src)
    changed["result"]["revision"] = "0" * 64
    bad("source_revision", lambda: lineage(changed, d, review, policy))
    altered = deepcopy(review)
    if altered["added"]:
        altered["added"].pop()
        bad("fixture_branch", lambda: lineage(src, d, altered, policy))
    if src.get("cooling", {}).get("profile", {}).get("antipad_reserve"):
        changed = deepcopy(src)
        changed["cooling"]["plane"]["edits"].pop()
        bad("missing_antipad", lambda: lineage(changed, d, review, policy))
    if "outer_fill" in src:
        changed = deepcopy(src)
        changed["outer_fill"]["protected"].remove(d["board"]["coupled"][0]["nets"][0])
        bad("unprotect_data", lambda: lineage(changed, d, review, policy))
    if "local_cleanup" in src:
        changed = deepcopy(src)
        changed["local_cleanup"]["tried"] += 1
        bad("local_work", lambda: lineage(changed, d, review, policy))
        if changed["local_cleanup"]["edits"]:
            changed = deepcopy(src)
            changed["local_cleanup"]["edits"][0]["delta_um"] += 1
            bad("local_geometry", lambda: lineage(changed, d, review, policy))
    t = deepcopy(d)
    pair = t["board"]["coupled"][0]
    dp, dm = pair["nets"]
    n = t["schematic"]["nets"]
    shunts, _ = usb.tvs_pins(usb.wiring(d["schematic"], book))
    x = n[dp].index(shunts[0])
    y = n[dm].index(shunts[1])
    n[dp][x], n[dm][y] = n[dm][y], n[dp][x]
    bad("swapped_tvs", lambda: trace(t, src, spec, book, lib))
    t = deepcopy(d)
    next(r for r in t["routes"] if r["net"] == dm)["lines"].pop()
    bad("lost_segment", lambda: trace(t, src, spec, book, lib))
    t, c = deepcopy((d, src))
    for x in (t, c):
        x["board"]["coupled"][0]["free"] = 0
    bad("decoupled", lambda: trace(t, c, spec, book, lib))
    changed = deepcopy(src)
    changed["usb_repair"]["ports"]["reverse"].reverse()
    bad("reverse_polarity", lambda: trace(d, changed, spec, book, lib))
    changed = deepcopy(src)
    changed["usb_repair"]["screens"].pop()
    bad("missing_orientation", lambda: trace(d, changed, spec, book, lib))
    for label, k in [
        ("foreign_copper", "routes_sha256"),
        ("omitted_section", "sections"),
        ("invented_time", "delay_ps"),
    ]:
        changed = deepcopy(src)
        data = changed["usb_repair"]["screens"][-1]["refined_audit"]["link"]
        full = data["pairs"][0]["corners"][-1]["full_trunk"]
        if k == "routes_sha256":
            data[k] = "0" * 64
        elif k == "sections":
            full[k].pop()
        else:
            full[k][0] += 1
        bad(label, lambda: trace(d, changed, spec, book, lib))
    if src["electrical"].get("topology") == fixed.TOPOLOGY:
        for label in ("missing_plane", "stale_plane_edits"):
            changed = deepcopy(src)
            if label == "missing_plane":
                del changed["plane"]
            else:
                changed["plane"]["edits"].pop()
            bad(label, lambda: lineage(changed, d, review, policy))
        t, c = deepcopy((d, src))
        panel = book["interfaces"].get("panel")
        if panel:
            changed = deepcopy(src)
            changed["usb_repair"]["screens"][1]["type_c_contacts"] = panel["primary"]
            bad("duplicated_face", lambda: trace(d, changed, spec, book, lib))
        test_net = next(r["net"] for r in c["result"]["routes"]
                        if r["vias"] and r["net"] != d["board"]["ground"]) if panel else dp
        for field in (t, c["result"]):
            next(r for r in field["routes"] if r["net"] == test_net)["vias"][0]["anti"] -= 2
        bad("short_antipad", lambda: trace(t, c, spec, book, lib))
        for name, key in [
            ("stale_return", "transitions"),
            ("stale_tap", "stubs"),
            ("stale_plane", "corners"),
        ]:
            changed = deepcopy(src)
            item = changed["usb_repair"]["screens"][1]["audit"]["link"]["pairs"][0]
            if key == "transitions":
                if panel:
                    item[key].append({"return_um": [0,0]})
                else:
                    item[key][0]["return_um"][0] += 1
            elif key == "stubs":
                item[key][0][0]["tap_um"][1] += 1
            else:
                item[key][0]["full_trunk"]["references"].pop()
            bad(name, lambda: trace(d, changed, spec, book, lib))
        changed = deepcopy(src)
        changed["usb_repair"]["screens"][0]["selected"]["mesh"][
            "margin_after_delta_ohm"
        ] += 1
        bad("forged_margin", lambda: trace(d, changed, spec, book, lib))
    return rejected


def audit(package, root=Path("."), mutate=True):
    d, s, spec, book, lib, evidence, review = binding(Path(package), Path(root))
    evidence["lineage"] = lineage(s, d, review, lib[d["board"]["process"]])
    report = trace(d, s, spec, book, lib)
    report["evidence"] = evidence
    if mutate:
        report["rejected"] = controls(d, s, spec, book, lib, review)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--no-mutate", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps(
            audit(args.package, mutate=not args.no_mutate),
            ensure_ascii=False,
            allow_nan=False,
        )
    )
