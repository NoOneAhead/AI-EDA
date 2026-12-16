"""Traceable, read-only review of a routed dual SAR. No solver or historical answer."""

from collections import Counter
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path

import standalone_delivery_042 as ledger
from delivery_042 import AuditError, digest, match, read, require, verified
from mcu_evidence_048 import shortest, top_graph

from capture_conditions_061 import conditions, ratings, operating

STOCK = Path("library/laminate/two_layer.json")
REGISTRY = Path("library/hdi/revisions.json")


def stamp(obj):
    return hashlib.sha256(
        json.dumps(
            obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def stock(source, board, document, root):
    """Select independently by enumeration over finished bores and copper land diameters."""
    match(source["laminate"], document, "STOCK", "two-face")
    match(
        source["stock_provenance"],
        dict(
            source=document["source"],
            scope=document["scope"],
            sha256=digest(root / STOCK),
        ),
        "STOCK_SHA",
        "two-face",
    )
    q = document["screen"]
    r = document["supplier"]
    c = document["copper_um"]
    t = document["nominal_board_um"]
    match(
        (
            board["copper"],
            board["dielectric"],
            board["process"],
            board["min_finished_um"],
        ),
        (c, [t - sum(c)], "ML23", q["minimum_finished_um"]),
        "STACK",
        "two-face",
    )
    require(
        document["dielectric_um"] == board["dielectric"]
        and len(c) == 2
        and document["finish"] == "ENIG"
        and document["mask"] == "both"
        and min(board["size"]) > r["size_gt_um"]
        and max(board["size"]) <= r["size_max_um"]
        and board["line"] >= max(150, r["line_min_um"])
        and board["gap"] >= max(150, r["gap_min_um"]),
        "FAB",
        "two-face",
    )
    lo, hi = r["via_tool_um"]
    high = t * (1 + q["thickness_plus_pct"] / 100)
    delta = q["finished_minus_um"]
    pitch = q["bore_grid_um"]
    for bore in range(pitch, hi + 1, pitch):
        tool = bore + 2 * q["nominal_plate_um"]
        low = bore - delta
        if (
            lo <= tool <= hi
            and low >= q["minimum_finished_um"]
            and high / low <= q["aspect_limit"]
        ):
            break
    else:
        raise AuditError("NO_BORE", "grid")
    ring = max(q["nominal_tool_ring_min_um"], r["via_annulus_min_um"])
    start = 10 * math.ceil((tool + 2 * ring) / 10)
    # Bound about the carrier datum, using the declared independent XY shifts.
    bound = max(tool + 75, bore + delta)
    radial = math.hypot(50, 50) + 50 + q["edge_loss_um"]

    def margin(d):
        return (d - bound) / 2 - radial

    land = next(d for d in range(start, 30001, 10) if margin(d) >= 0)
    family = [tool, bore, land]
    match(board["through_um"], family, "DRILL", "through family")
    policy = source["drill_design"]
    for key, value in dict(
        from_um=[tool, bore, start],
        through_um=family,
        tool_plus_um=75,
        finished_plus_um=delta,
        position_axis_um=50,
        ring_um=50,
        edge_loss_um=q["edge_loss_um"],
        minimum_um=math.ceil(bound + 2 * radial),
    ).items():
        match(policy[key], value, "DRILL", key)
    for key, d in (("margin_um", land), ("before_margin_um", start)):
        require(math.isclose(policy[key], margin(d), abs_tol=1e-10), "DRILL", key)
    return dict(
        sha256=digest(root / STOCK),
        through_um=family,
        minimum_finished_um=low,
        plate_model_um=(tool - bore) / 2,
        aspect=high / low,
        retained_margin_um=margin(land),
        scope=document["scope"],
    )


def parts(data, state, root, converter_file):
    details = dict(parts={}, evidence={}, unknown=[])
    lib = ledger.bind(
        data, state, details, converter_file, "analog_capture", library=root / "library"
    )
    regs = verified(root / REGISTRY)["entries"]
    revs = {}
    for p in state["board"]["parts"]:
        mpn = p["mpn"]
        pkg = p.get("package")
        require(pkg is not None, "PACKAGE", "full typed packages required")
        if mpn in lib:
            require(len(regs.get(mpn, {})) == 1, "PACKAGE_REVISION", mpn)
            rev, row = next(iter(regs[mpn].items()))
            match(
                (row["package_sha256"], row["base_sha256"], row["source_sha256"], rev),
                (
                    stamp(pkg),
                    stamp(lib[mpn]),
                    lib[mpn]["source"]["sha256"],
                    pkg["source"].get("footprint_revision"),
                ),
                "PACKAGE_CONTENT",
                mpn,
            )
            revs[mpn] = rev
        else:
            require("footprint_revision" not in pkg["source"], "UNLISTED_REVISION", mpn)
    match(data.get("package_revisions", {}), revs, "REVISION_SET", "BOM")
    for key in ("identity", "footprint", "binding", "topology"):
        match(details[key], "PASS", "BIND", key)
    return details


def terminals(details, books, choice):
    """ERC roles from signed component records plus the external port definitions."""
    parts = details["parts"]
    io = books["interfaces"]
    selector = choice["pin_map"]
    pins = {}
    nets = {}
    for ref, part in parts.items():
        require(part["placement"]["face"] == "T", "PORT_FACE", ref)
        for num, p in part["pins"].items():
            pin = ref + "." + num
            require(min(p["size_um"]) >= 200, "MIN_LAND", pin)
            require(p["net"] and pin not in pins, "PIN", pin)
            pins[pin] = p
            nets.setdefault(p["net"], []).append(pin)

    def find(mpn):
        return sorted(k for k, v in parts.items() if v["mpn"] == mpn)

    def gen(pin):
        return pins[pin]["net"]

    (ref,) = find(io["reference"]["mpn"])
    (buf,) = find(io["buffer"]["mpn"])
    adcs = find(choice["mpn"])
    require(len(adcs) == 2, "ADC_COUNT", choice["mpn"])

    def port(mpn, roles):
        return [
            ref
            for ref in find(mpn)
            if [parts[ref]["pins"][str(i + 1)]["role"] for i in range(len(roles))]
            == roles
        ]

    (jp,) = port(io["headers"]["two"], ["source", "source"])
    (js,) = port(
        io["headers"]["six"],
        ["passive", "output", "input", "output", "output", "passive"],
    )
    analog = port(io["headers"]["two"], ["output", "passive"])
    require(len(analog) == 2, "ANALOG_PORT", "external source")
    drivers = {}
    undriven = set()
    for name, members in nets.items():
        require(len(members) >= 2, "DANGLING", name)
        drivers[name] = sorted(
            i for i in members if pins[i]["role"] in ("source", "output")
        )
        require(len(drivers[name]) <= 1, "CONFLICT", name)
        if not drivers[name]:
            undriven.add(name)
    supplies = {gen(jp + ".1"), gen(jp + ".2"), gen(ref + ".6")}
    require(
        len(supplies) == 3 and all(len(drivers[net]) == 1 for net in supplies),
        "SUPPLY_DRIVERS",
        jp,
    )
    for i in analog:
        match(drivers[gen(i + ".1")], [i + ".1"], "RECEIVER", i)

    def adc(i, f):
        return i + "." + str(selector[f])

    sdo = gen(js + ".3")
    select = [gen(adc(i, "cs_n")) for i in adcs]
    match(select, [gen(js + ".4"), gen(js + ".5")], "CHIP_SELECT", js)
    match(
        set(nets[sdo]), {js + ".3", *(adc(i, "sdata") for i in adcs)}, "DATA_BUS", sdo
    )
    require(
        books["parts"][choice["mpn"]]["parameters"]["serial"] == "tristate_output"
        and all(pins[adc(i, "sdata")]["role"] == "signal" for i in adcs)
        and len(set(select)) == len(adcs),
        "TRISTATE",
        sdo,
    )
    match(
        undriven, {sdo, gen(buf + ".3"), gen(buf + ".5")}, "DRIVER_SET", "serial and RC"
    )
    pulls = {}
    for i, n in zip(adcs, select, strict=True):
        options = [
            k
            for k in find(io["spi"]["pullup_mpn"])
            if gen(k + ".2") == n and gen(k + ".1") == gen(ref + ".6")
        ]
        require(len(options) == 1 and len(drivers[n]) == 1, "PULLUP", n)
        pulls[i] = options[0]
    specs = {
        ref + ".4": io["reference"]["input_bypass_mpn"],
        ref + ".6": io["reference"]["output_bypass_mpn"],
        buf + ".8": io["buffer"]["bypass_mpn"],
        **{adc(i, "vdd"): choice["bypass_mpn"] for i in adcs},
    }
    returns = {
        p: [
            i
            for i in pins
            if i.split(".")[0] == p.split(".")[0] and pins[i]["role"] == "ground"
        ]
        for p in specs
    }
    context = dict(
        ref=ref,
        buf=buf,
        adcs=adcs,
        spi=js,
        power=jp,
        pulls=pulls,
        specs=specs,
        returns=returns,
        gnd=gen(jp + ".2"),
        select=select,
    )
    return (
        pins,
        context,
        dict(
            drivers=drivers,
            select=select,
            tristate=[adc(i, "sdata") for i in adcs],
            assumptions=[
                "Exclusive chip select after both ADCs initialized",
                "High impedance reference monitor only",
            ],
            unproved=[
                "Startup contention",
                "External drive, threshold and loading corners",
            ],
        ),
    )


def grid(pins, state):
    routes = state["routes"]
    match(
        Counter(r["net"] for r in routes),
        Counter(set(p["net"] for p in pins.values())),
        "ROUTES",
        "one per net",
    )
    depth = sum(state["board"]["copper"] + state["board"]["dielectric"])
    graphs = {}
    for r in routes:
        name = r["net"]
        circles = {tuple(v["at"]) for v in r["vias"]}
        require(
            len(circles) == len(r["vias"])
            and all(k in (1, 2) for _, _, k in r["lines"]),
            "ROUTE_LAYERS",
            name,
        )
        for v in r["vias"]:
            match(
                [v[k] for k in ("tool", "finished", "land")],
                state["board"]["through_um"],
                "HOLE",
                name,
            )
            match(
                [v[k] for k in ("first", "last", "drill")],
                [1, 2, "through"],
                "BARREL",
                name,
            )
        coords = {tuple(p["at_um"]) for p in pins.values() if p["net"] == name}
        graph = {}
        for layer in (1, 2):
            # The 100 um local links are inside each reviewed copper pad. No planes.
            face = top_graph(
                r, circles | coords if layer == 1 else circles, surface=layer
            )
            for point, adj in face.items():
                graph[(point, layer)] = {(other, layer): w for other, w in adj.items()}
        for hole in circles:
            graph[(hole, 1)][(hole, 2)] = graph[(hole, 2)][(hole, 1)] = depth
        graphs[name] = graph
    return graphs


def bypass(source, state, pins, ctx):
    """A distinct bypass at each supply terminal, with a through-copper return.
    The declared 'near' rule limits pad-centre separation, not copper length.
    """
    spec = ctx["specs"]
    near = source["request"]["placement"]["near"]
    match(
        sorted(near),
        sorted(state["board"]["rules"]["near"]),
        "NEAR",
        "placement vs board",
    )
    graph = grid(pins, state)
    lookup = source["schematic"]["bom"]

    def at(i):
        return tuple(pins[i]["at_um"])

    def net(i):
        return pins[i]["net"]

    def length(a, b):
        match(net(a), net(b), "NET", a)
        distance = shortest(graph[net(a)], (at(a), 1), (at(b), 1))
        require(distance is not None and distance > 0, "MISSING_COPPER", a + "/" + b)
        return distance

    rows = []
    used = set()
    for target, mpn in spec.items():
        entries = [(p, d) for p, q, d in near if q == target]
        require(len(entries) == 1, "BYPASS_COUNT", target)
        pad, max_um = entries[0]
        cap, term = pad.split(".")
        require(
            max_um == 5000 and term == "1" and cap not in used and lookup[cap] == mpn,
            "BYPASS_ID",
            target,
        )
        used.add(cap)
        back = cap + ".2"
        match(net(back), ctx["gnd"], "CAP_RETURN", back)
        d = math.dist(at(pad), at(target))
        require(d <= max_um, "BYPASS_NEAR", target)
        returns = {i: length(back, i) for i in ctx["returns"][target]}
        require(bool(returns), "NO_RETURN", target)
        rows.append(
            dict(
                target=target,
                capacitor=cap,
                mpn=mpn,
                center_um=d,
                limit_um=max_um,
                positive_um=length(pad, target),
                returns_um=returns,
            )
        )
    return dict(
        status="PASS",
        rows=rows,
        missing=[],
        scope="Placement limits and complete two-face centreline paths with explicit barrels. Dynamic impedance, EMI, capacitor effective values and mounting loop inductance unverified.",
    )


def _audit(source, state, spec, book, choice, common, profile, root, converter_file):
    check = ledger.dt.partition
    match(state["schematic"], source["schematic"], "SCHEMATIC", "ADC source")
    match(state["key"], source["key"], "KEY", "ADC board")
    match(state["routes"], source["solution"]["routes"], "ROUTING", "ADC copper")
    match(state["board"], source["solution"]["board"], "BOARD", "ADC solution")
    match(spec["ambient_c"], common["ambient_c"], "AMBIENT", "published")
    require(
        not state["open"]
        and not source["open"]
        and not source["solution"]["open"]
        and not state["board"]["planes"],
        "OPEN",
        "two-layer",
    )
    info = parts(source, state, root, converter_file)
    traced = stock(source, state["board"], profile, root)
    copper = ledger.copper_graph(state["board"], state["routes"], info["parts"])
    pins, ctx, erc = terminals(info, book, choice)
    match(
        {pin: p["net"] for pin, p in pins.items()},
        check(state["schematic"]["nets"], state["schematic"]["nc"]),
        "PIN_ASSIGNMENTS",
        "actual",
    )
    # The RC branch needs the specified fitted filter materials on the right
    # nets, not just a matching count of passive components on the board.
    bom = source["schematic"]["bom"]
    gnd = ctx["gnd"]
    for contact in (ctx["buf"] + ".3", ctx["buf"] + ".5"):
        receive = pins[contact]["net"]
        others = [
            label
            for label, pad in pins.items()
            if pad["net"] == receive and label != contact
        ]
        wanted = Counter(source["filter"][k] for k in ("resistor", "capacitor"))
        match(
            Counter(bom[z.split(".")[0]] for z in others),
            wanted,
            "RC_MATERIAL",
            contact,
        )
        (capacitor,) = [
            z for z in others if bom[z.split(".")[0]] == source["filter"]["capacitor"]
        ]
        match(pins[capacitor.split(".")[0] + ".2"]["net"], gnd, "RC_RETURN", contact)
    dec = bypass(source, state, pins, ctx)
    stress = conditions(source, spec, common, ctx, book, choice)
    app = ratings(state["schematic"]["bom"], book, stress, ctx, spec, dec)
    unresolved = [
        dict(reference=ref, mpn=comp["mpn"], requires=comp["requires"])
        for ref, comp in app["components"].items()
        if comp["requires"]
    ]
    return dict(
        schema="CaptureERC/1",
        status="FAIL" if app["failed"] else "PASS",
        erc=True,
        structural_scope="Pin mapping, device identity, static/ERC and declared topology only",
        board=state["key"],
        surface=surface_history(source["solution"]),
        routes_sha256=stamp(state["routes"]),
        counts=info["counts"],
        footprint=info["footprint"],
        stock=traced,
        copper=copper,
        ports=erc,
        m14=dec,
        application=app,
        unresolved=unresolved,
        conditions=stress,
        operating=operating(app, stress, common),
        qualified=False,
        measured=False,
    )


def audit(package, mutate=True, *, root=Path(".")):
    root = Path(root)
    package = Path(package)
    receipt = read(package / "receipt.json")

    def member(name):
        p = package / (name + ".json")
        match(digest(p), receipt["entries"][p.name], "RECEIPT", name)
        return read(p)

    source = member("source")
    design = member("design")
    sheet = member("schematic")
    spec = receipt["design_spec"]
    require(
        receipt["engine"] == spec["op"] == "analog_capture"
        and "max_dc_fraction" in spec,
        "ENGINE",
        "dual SAR",
    )
    match(
        (sheet["board"], receipt["board"]),
        (design["key"], design["key"]),
        "BOARD",
        "sheet",
    )

    def canon(s):
        return s["bom"], sorted(s["nc"]), {k: sorted(v) for k, v in s["nets"].items()}

    match(canon(sheet["schematic"]), canon(design["schematic"]), "SCHEMATIC", "sheet")
    from adc_registry import audit_registry
    from thermal_parts_042 import ADC, converter

    registry = audit_registry(
        source, spec, root / "library", bom=design["schematic"]["bom"]
    )
    chosen = registry["selected"]
    require(
        chosen == ADC and chosen in registry["sources"],
        "MODEL",
        "no independent timing, topology and rating model",
        "UNSUPPORTED",
    )
    main = verified(root / "library/analog/parts.json")
    converter_file = (
        root / "library" / registry["sources"][chosen]["book"] / "parts.json"
    )
    extra = verified(converter_file)
    converter(extra, main)
    choice = extra["interfaces"]["adc"]
    book = dict(
        interfaces=main["interfaces"],
        parts=main["parts"] | {chosen: extra["parts"][chosen]},
    )
    common = read(ledger.PUBLIC)["common"]
    profile = read(root / STOCK)

    def run(s, d):
        return _audit(s, d, spec, book, choice, common, profile, root, converter_file)

    match(receipt["execution"]["common"], common, "COMMON", "declared conditions")
    out = run(source, design)
    # Public project mode retains the full search history. A winner must
    # carry the actual board and trial identifiers, even after DFT edits.
    require(spec.get("adc_choice") == "auto", "PORTFOLIO", "automatic selection")
    rows = source["selection"]["candidates"]
    from rc_check import check_filter, rc_controls

    match(
        design["dc_budget"],
        {k: source["dc"][k] for k in ("conditional_v", "limit_v")},
        "DC",
        "editable budget",
    )
    out["registry"] = registry
    out["rc"] = check_filter(source, spec, book, common)
    if mutate:
        out["rc_controls"] = rc_controls(source, spec, book, common)
    (selected,) = [row for row in rows if row["mpn"] == source["adc_mpn"]]
    for k in ("ok", "status", "attempts", "trials", "key"):
        match(selected[k], source[k], "PORTFOLIO", k)
    for k in ("spread_rise_k", "single_pin_rise_k"):
        match(selected[k], source["physical"][k], "PORTFOLIO", k)
    match(
        selected["board_dc_v"],
        source["physical"]["dc_with_pair_drop_v"],
        "PORTFOLIO",
        "dc",
    )
    out["portfolio"] = [
        {
            k: row.get(k)
            for k in ("mpn", "ok", "status", "key", "single_pin_rise_k", "attempts")
        }
        for row in rows
    ]
    out["application"]["binding"] = dict(
        receipt=digest(package / "receipt.json"),
        board=design["key"],
        revision=receipt["revision"],
    )
    out.update(
        package_sha256=digest(package / "receipt.json"),
        source_sha256=digest(package / "source.json"),
    )
    if mutate:
        out["controls"] = controls(source, design, run)
        # Independently inject an application rating contradiction, leaving
        # the design, component identities and trusted registry untouched.
        test_book = deepcopy(book)
        test_book["parts"][choice["mpn"]]["limits"]["v_digital_max_v"] = (
            spec["logic_v"] / 2
        )
        exceeded = _audit(
            source,
            design,
            spec,
            test_book,
            choice,
            common,
            profile,
            root,
            converter_file,
        )
        targets = sorted(
            ref for ref, m in design["schematic"]["bom"].items() if m == choice["mpn"]
        )
        match(exceeded["application"]["failed"], targets, "CONTROL", "rating conflict")
        match(exceeded["status"], "FAIL", "CONTROL", "L3 conflict")
        match(
            exceeded["operating"]["M07"]["status"],
            "FAIL",
            "CONTROL",
            "M07 rating conflict",
        )
        out["controls"]["digital_overvoltage"] = "FAIL"
        # The original brief caps modeled board rise. Retain any failed
        # screen while deferring uncharacterized operating loads to L4.
        pressure = deepcopy(out["conditions"])
        pressure["thermal"]["rise_k"] = common["max_temperature_rise_c"] + 1
        row = operating(out["application"], pressure, common)["M05"]
        match(row["status"], "FAIL", "CONTROL", "declared rise")
        match(row["failed"], ["declared_rise_k"], "CONTROL", "unreported rise")
        out["controls"]["conditional_temperature"] = "FAIL"
        test_book = deepcopy(book)
        test_book["parts"][choice["mpn"]]["limits"]["ambient_c"][1] = spec["ambient_c"][
            1
        ]
        pressure_app = _audit(
            source,
            design,
            spec,
            test_book,
            choice,
            common,
            profile,
            root,
            converter_file,
        )["application"]
        match(
            pressure_app["failed"],
            out["application"]["failed"],
            "CONTROL",
            "ambient vs junction",
        )
        for ref in targets:
            match(
                pressure_app["components"][ref]["pressure_exceeded"],
                ["temperature_c"],
                "CONTROL",
                "thermal separation",
            )
        out["controls"]["conditional_rating"] = "UNKNOWN"
    return out


def controls(source, state, run):
    rejected = {}

    def test(name, change, errors):
        s, d = deepcopy((source, state))
        change(s, d)
        try:
            run(s, d)
        except AuditError as exc:
            require(exc.code in errors, "UNEXPECTED_CONTROL", name + " " + exc.code)
            rejected[name] = exc.code
        else:
            raise AssertionError("accepted mutation " + name)

    def field(name):
        def alter(s, d):
            s["physical"]["cases"][0]["result"]["terminals"][0][name] += 1.0

        return alter

    for field_name in (
        "bits_per_frame",
        "slot_ns",
        "idle_margin_ns",
        "last_fall_ns",
        "cs_low_ns",
        "test_edge_ns",
    ):

        def tamper(s, d):
            s["electrical"]["spi"][field_name] *= 0.5

        test("wrong_" + field_name, tamper, {"CORNER"})
    test("wrong_return", field("return_mv"), {"CORNER"})
    test(
        "wrong_current",
        lambda s, d: s["physical"]["cases"][0]["conditions"]["loads"][1].update(
            amps=0.0
        ),
        {"CORNER"},
    )
    test("dropped_heat", lambda s, d: s["physical"]["cases"].pop(), {"CENSUS"})
    test(
        "wrong_schedule",
        lambda s, d: s["electrical"]["spi"]["schedule"].reverse(),
        {"SCHEDULE"},
    )
    test(
        "false_temperature",
        lambda s, d: s["physical"]["cases"][0]["conditions"].update(ambient_c=0),
        {"HEAT"},
    )
    test("false_filter", lambda s, d: s["filter"].update(ohm=1), {"RC", "CORNER"})

    def no_bypass(s, d):
        for b in (s["solution"]["board"], d["board"]):
            b["rules"]["near"].pop(0)
        s["request"]["placement"]["near"].pop(0)

    test("missing_bypass", no_bypass, {"BYPASS_COUNT"})

    def short(s, d):
        for b in (s["solution"]["board"], d["board"], s["request"]["board"]):
            ref = next(z for z in b["parts"] if z["mpn"] == s["adc_mpn"])
            ref["bind"]["1"] = ref["bind"]["2"]

    test("short_to_return", short, {"PIN_OWNER"})

    def driver(s, d):
        for b in (s["solution"]["board"], d["board"], s["request"]["board"]):
            ref = next(z for z in b["parts"] if z["mpn"] == s["adc_mpn"])
            ref["package"]["sites"][4][2] = "output"

    test("dual_output", driver, {"PIN_ROLE"})
    test(
        "forged_core",
        lambda s, d: s["laminate"].update(dielectric_um=[1500]),
        {"STOCK"},
    )
    test(
        "weaker_drill",
        lambda s, d: s["drill_design"].update(edge_loss_um=0),
        {"DRILL"},
    )
    test(
        "forged_margin",
        lambda s, d: s["drill_design"].update(margin_um=1e6),
        {"DRILL"},
    )

    def alter_revision(s, d):
        for b in (s["solution"]["board"], d["board"], s["request"]["board"]):
            p = next(z for z in b["parts"] if z["mpn"] in s["package_revisions"])
            p["package"]["source"]["footprint_revision"] = "unknown"

    test("spoofed_package_revision", alter_revision, {"PACKAGE_CONTENT"})
    if source["solution"].get("surface"):
        test("missing_surface", lambda s, d: s["solution"].pop("surface"), {"SURFACE"})

        def lock_change(s, d):
            for brd in (s["solution"]["board"], d["board"], s["request"]["board"]):
                brd["locked"] = sorted(set(brd.get("locked", [])) | {target})

        for kind, items in (
            ("fill", source["solution"]["surface"]["actions"]),
            ("fixture", source["solution"]["dft"]["added"]),
        ):
            if items:
                target = items[0]["net"]
                test("locked_" + kind, lock_change, {"FROZEN"})
        test(
            "false_surface",
            lambda s, d: s["solution"]["surface"].update(after_sha256="0" * 64),
            {"SURFACE"},
        )
        if source["solution"]["surface"]["actions"]:

            def move_bounds(s, d):
                for xy in s["solution"]["surface"]["actions"][0]["bounds"]:
                    xy[0] += 1

            test("shifted_fill", move_bounds, {"SURFACE_BOUNDS"})
    return rejected


def surface_history(solution):
    """Reverse the logged fixture and same-net additions on the final copper."""
    log = solution.get("surface")
    require(log is not None, "SURFACE", "missing search history")
    frozen = set(solution["board"].get("locked", []))
    require(
        not frozen.intersection(
            row["net"] for row in log["actions"] + solution["dft"]["added"]
        ),
        "FROZEN",
        "post-route alteration",
    )
    routes = deepcopy(solution["routes"])
    by_net = {r["net"]: r for r in routes}
    for add in reversed(solution["dft"]["added"]):
        r = by_net[add["net"]]
        match(r["probe"], [add["at"], add["layer"]], "FIXTURE", "probe")
        r["probe"] = None
        if add["from"] != add["at"]:
            match(
                r["lines"].pop(),
                [add["from"], add["at"], add["layer"]],
                "FIXTURE",
                "branch",
            )
    match(stamp(routes), log["after_sha256"], "SURFACE", "after")
    added = 0
    for action in reversed(log["actions"]):
        r = by_net[action["net"]]
        extra = action["added"]
        require(
            0 < len(extra) <= 2 and 0 <= action["after"] < action["before"],
            "SURFACE",
            "progress",
        )
        match(r["lines"][-len(extra) :], extra, "SURFACE", "additive copper")
        bounds = action.get("bounds")
        require(
            isinstance(bounds, list)
            and len(bounds) == 2
            and all(
                isinstance(p, list) and len(p) == 2 and all(type(t) is int for t in p)
                for p in bounds
            ),
            "SURFACE_BOUNDS",
            r["net"],
        )
        lo, hi = bounds
        board = solution["board"]
        width = board["rules"].get("width_um", {}).get(r["net"], board["line"])
        a, b, layer = extra[0]
        along = int(a[0] == b[0])
        cross = 1 - along
        # The fill spans the reported interval with symmetric end extensions.
        # Only the first stroke is centred. The second may be an oblique anchor.
        require(
            all(0 <= x <= y <= cap for x, y, cap in zip(lo, hi, board["size"]))
            and a[cross] == b[cross] == (lo[cross] + hi[cross]) // 2
            and lo[along] - a[along] == b[along] - hi[along]
            and lo[along] - a[along] in (0, width // 2, width)
            and all(e[2] == layer for e in extra),
            "SURFACE_BOUNDS",
            r["net"],
        )
        added += sum(math.dist(a, b) for a, b, _ in extra)
        del r["lines"][-len(extra) :]
    match(stamp(routes), log["before_sha256"], "SURFACE", "before")
    require(
        len(log["actions"]) <= min(16, log["checks"]) and log["checks"] <= 128,
        "SURFACE",
        "budget",
    )
    return dict(
        before=log["before_sha256"],
        after=log["after_sha256"],
        additions=len(log["actions"]),
        length_um=added,
        held=log["held"],
    )
