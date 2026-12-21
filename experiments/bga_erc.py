"""BgaParts/1 structural and application review on one delivered copper revision."""

from copy import deepcopy
from math import dist, fsum, isclose
from pathlib import Path

import carrier_physical_061 as carrier
import bga_origin
from bga_audit_045 import timing
from common_024 import read, sha
from peer_061 import operating_row, ratings
from usb_parts_032 import rejects, require
from usb_review_046 import Paths, pin_xy


def binding(d, src, index, proof, origin):
    solution = src["solution"]
    spec = index["base_spec"]
    require(
        index["engine"] == spec["op"] == "bga_controller"
        and index["design_spec"] == spec
        and origin["binding"]["board"] == proof["board"] == d["key"]
        and origin["binding"]["routes_sha256"] == proof["routes_sha256"]
        and solution["board"] == d["board"] and solution["routes"] == d["routes"]
        and src["schematic"] == d["schematic"]
        and src["package_revisions"] == d["package_revisions"]
        and origin["footprint"] == "REGISTERED"
        and solution["connected"] == src["connected"] == len(d["schematic"]["nets"])
        and solution["ok"] is True and not solution["errors"] and not d["open"]
        and d["contacts"] == solution["dft"]["contacts"]
        and d["recommended_conditions"] == src["recommended_conditions"],
        "BGA electrical revision",
    )
    return dict(board=proof["board"], revision=proof["revision"],
                receipt=proof["receipt_sha256"], routes_sha256=proof["routes_sha256"])


def _first_barrels(graph, pin, barrels):
    """Walk only the assembly face. Stop at the first actual drill on each branch."""
    seen, pending, found = set(), [graph.terminals[pin]], set()
    while pending:
        point = pending.pop()
        if point in seen:
            continue
        seen.add(point)
        if point[:2] in barrels:
            found.add(point[:2])
            continue
        pending.extend(q for q in graph.edges[point] if q[2] == point[2])
    require(found, "missing first barrel " + pin)
    return found


def _escapes(d, src, graphs, policy):
    board = d["board"]
    perimeter = (src.get("drill_design") or {}).get("via_field") == "perimeter"
    if perimeter:
        require(policy and policy.get("via_field") == "perimeter"
                and policy["pth_file_diameter"] == board["rules"].get("pth_file_diameter") == "finished"
                and "plane_fanout" not in board["rules"] and policy["max_shared_balls"] == 1,
                "missing perimeter policy or unauthorized sharing")
    barrels = {}
    for route in d["routes"]:
        for via in route["vias"]:
            at = tuple(via["at"])
            require(at not in barrels, "duplicate BGA barrel")
            if policy:
                require(via["drill"] == "through"
                        and via["first"] == 1 and via["last"] == len(board["copper"])
                        and [via[k] for k in ("tool", "finished", "land")] == board["through_um"]
                        and via["tool"] - via["finished"] == 2 * via["plate"]
                        and not any(via.get(k) for k in ("vip", "filled", "capped", "backdrill", "nfp")),
                        "incompatible BGA through barrel")
            barrels[at] = route["net"]
    if perimeter:
        return _perimeter(d, src["solution"]["pins"], graphs, policy, barrels)
    groups = {}
    for p in src["solution"]["pins"]:
        if not p["array"] or p["net"] not in board["planes"].values():
            continue
        for at in _first_barrels(graphs[p["net"]], p["id"], barrels):
            require(barrels[at] == p["net"], "wrong barrel domain")
            groups.setdefault(at, []).append(p)
    if not policy:
        require(all(len(g) == 1 for g in groups.values()), "BGA barrel sharing without signed process")
        return None
    rail, supply = policy["rail"], policy["terminal_supply"]
    require(board["rules"]["plane_fanout"] == [rail] and rail != board["ground"]
            and rail in board["planes"].values(), "unauthorized supply plane")
    shared = []
    for at, group in sorted(groups.items()):
        if len(group) == 1:
            continue
        require(len(group) == policy["max_shared_balls"] == 2
                and all(p["id"].rsplit(".", 1)[0] == policy["device"] and p["role"] == "power"
                        and p["net"] == rail and p["name"] == supply for p in group),
                "unauthorized shared BGA barrel")
        a, b = group
        pitch = policy["pitch_um"]
        require(a["l"] == b["l"] and sorted(abs(x-y) for x,y in zip(a["at"], b["at"])) == [0, pitch],
                "shared balls are not edge neighbors")
        ids = sorted(p["id"] for p in group)
        caps = []
        for p in group:
            target = (*at, p["l"])
            path = graphs[rail].shortest(p["id"]).get(target)
            require(all(abs(x-y)*2 == pitch for x,y in zip(p["at"], at))
                    and path and not path[1] and isclose(path[0], dist(p["at"], at), abs_tol=1e-8),
                    "missing individual radial feed")
            assigned = [c["part"] for c in src["decoupling"] if c["supply"] == supply
                        and c["net"] == rail and c["ball"] == p["id"].rsplit(".", 1)[1]]
            require(len(assigned) == 1, "missing individual supply bypass")
            caps.extend(assigned)
        require(len(caps) == len(set(caps)) == len(ids), "missing individual supply bypass")
        samples = {name: fsum(row["amps"] for row in src[name]["loads"] if row["sink"][0] in ids)
                   for name in ("recommended_conditions", "sensitivity_conditions")}
        shared.append(dict(at_um=list(at), pins=ids, capacitors=sorted(caps), terminal_sum_a=samples))
    return dict(policy=policy, barrels=len(barrels), first_plane_barrels=len(groups), shared=shared,
                scope="Nominal ball escape and declared load sums only. Actual barrel current, "
                      "process capability and load sharing are UNKNOWN.", qualified=False)


def _perimeter(d, pins, graphs, policy, barrels):
    """Each active ball has exactly one independent first via. Downstream branches are allowed."""
    board, ref = d["board"], policy["device"]
    part, = [p for p in board["parts"] if p["id"] == ref]
    pkg = part["package"]
    size = pkg["body"][::-1] if part["rot"] in (90,270) else pkg["body"]
    half = [v//2 + pkg["court"] + pkg["tolerance"] for v in size]
    active = [p for p in pins if p["array"] and p["net"]]
    expected = {ref+"."+k: net for k,net in part["bind"].items() if net}
    require(not pkg.get("body_offset") and len(active) == len(expected) > 0
            and {p["id"]:p["net"] for p in active} == expected, "perimeter ball set")
    assigned, offsets = {}, []
    for p in active:
        ends = _first_barrels(graphs[p["net"]], p["id"], barrels)
        require(len(ends) == 1, "ambiguous first via " + p["id"])
        at, = ends
        require(barrels[at] == p["net"] and at not in assigned, "shared or foreign first via " + p["id"])
        assigned[at] = p["id"]
        offsets.append(max(abs(a-b)-r for a,b,r in zip(at, part["at"], half, strict=True)))
    require(min(offsets) >= 0, "first via centre inside component courtyard")
    return dict(policy=policy, barrels=len(barrels), shared=[],
                first_plane_barrels=sum(barrels[at] in board["planes"].values() for at in assigned),
                first_by_pin={pin:list(at) for at,pin in sorted(assigned.items())},
                min_first_center_outside_um=min(offsets), qualified=False,
                scope="Routed centre lines to individual perimeter barrels. No plating or current guarantee.")


def copper(d, src, origin):
    """Topology is checked by inspect. Follow final trace and via centrelines here."""
    board, nets = d["board"], d["schematic"]["nets"]
    pos = pin_xy(board)
    owner = {p: net for net, pins in nets.items() for p in pins}
    sources = {}
    for pin in src["solution"]["pins"]:
        if pin["role"] in ("source", "output"):
            name = owner[pin["id"]]
            require(name not in sources, "multiple active drivers " + name)
            sources[name] = pin["id"]
    rails = {p["net"] for p in src["solution"]["pins"] if p["role"] == "source"}
    require(rails == set(board["probes"]) == {p["net"] for p in d["contacts"]},
            "supply test access")
    require(not any(v.get("nfp") for r in d["routes"] for v in r["vias"]), "unsupported NFP")
    graphs = {r["net"]: Paths(board, r, {p: pos[p] for p in nets[r["net"]]}) for r in d["routes"]}
    require(len(d["routes"]) == len(graphs) and graphs.keys() == nets.keys(), "route set")
    exits = {}
    for net, graph in graphs.items():
        if net in board["planes"].values():
            exits[net] = {p: graph.exit(p) for p in nets[net]}
            require(None not in exits[net].values(), "open plane access " + net)
        else:
            reachable = graph.shortest(nets[net][0])
            require(all(pos[p] in reachable for p in nets[net]), "open trace " + net)
    ground = board["ground"]
    centers = {p["id"]: p["at"] for p in board["parts"]}
    rows = []
    for pad, target, limit in board["rules"]["near"]:
        net = owner[pad]
        back = pad.split(".")[0] + ".2"
        require(owner[back] == ground, "bypass return")
        xy = pos[target][:2] if target in pos else centers[target]
        length = graphs[net].shortest(pad).get(pos.get(target))
        center = dist(pos[pad][:2], xy)
        require(center <= limit and (length is not None or net in exits), "bypass path")
        rows.append(dict(pad=pad, target=target, net=net, center_um=center, limit_um=limit,
                         trace_um=None if length is None else length[0],
                         pad_plane_um=exits.get(net, {}).get(pad),
                         target_plane_um=exits.get(net, {}).get(target),
                         first_ground_plane_um=exits[ground][back]))
    extra = {}
    escapes = _escapes(d, src, graphs, origin.get("escape_policy"))
    if escapes:
        extra["plane_escape"] = escapes
    return dict(status="PASS", rows=rows, **origin["bypass"], **extra,
                rail_sources={k: sources[k] for k in sorted(rails)},
                plane_access={n: len(v) for n, v in exits.items()}, nets=len(graphs),
                scope="Pad proximity and routed access to first plane. Plane continuity needs CAM. "
                      "No impedance, effective capacitance, ripple or ESR guarantee.")


def application(d, src, book, origin, common):
    parts = book["parts"]
    api = book["interfaces"]
    mcu = api["mcu"]
    bom = d["schematic"]["bom"]
    low, high = src["selected"]["input_v"]
    nominal = parts[api["power"]["ldo"]]["parameters"]["output_v"]
    vmin, vmax = origin["limits"]["nominal_domain_v_sensitivity"]
    stress = origin["power"]["scenarios"]["sensitivity_domains"]
    records = {}
    for part in d["board"]["parts"]:
        ref, mpn = part["id"], part["mpn"]
        nets = set(part["bind"].values())
        margins, pressure = {}, {}
        card = mcu if mpn == mcu["mpn"] else parts[mpn]
        limits, params = card["limits"], card.get("parameters", {})
        if mpn == mcu["mpn"]:
            lo, hi = limits["temperature_c"]
            margins.update(ambient_low_c=common["ambient_c"][0] - lo,
                           ambient_high_c=hi - common["ambient_c"][1],
                           cpu_hz=limits["max_cpu_hz"] - origin["clock"]["sys_hz"])
            lo, hi = limits["operating_v_for_screen"]
            pressure.update(vdd_min_v=vmin-lo, vdd_max_v=hi-vmax)
            gap = "Run load, VDDUSB I/O, GPIO, startup, clock error and actual domain voltages"
        elif mpn == api["power"]["ldo"]:
            lo, hi = limits["input_v"]
            margins.update(vin_low_v=low-lo, vin_high_v=hi-high)
            pressure.update(headroom_v=origin["limits"]["ldo_headroom_after_allowances_v"],
                            output_a=limits["rated_ma"]/1000 - fsum(
                                x["current_a"] for x in src["sensitivity_domains"] if x["name"] != "VIN"))
            gap = "Accuracy at 1 mA does not bound loaded regulation, ground current, startup or Tj"
        elif "c_f" in params:
            if "VIN" in nets:
                margins["rated_v"] = limits["rated_v"] - high
            elif "V33" in nets:
                margins["rated_v"] = limits["rated_v"] - nominal
                pressure["v33_high_v"] = limits["rated_v"] - vmax
            gap = "Actual terminal voltage, bias, effective C, ESR, leakage and ripple"
            if mpn == api["power"]["vcap_mpn"]:
                gap += ". Internal regulator requires ESR below the exclusive limit and unloaded test pads"
        elif "r_ohm" in params:
            if "V33" in nets:
                margins["rated_v"] = limits["rated_v"] - nominal
                pressure["p70_w"] = limits["rated_w_70c"] - origin["limits"]["power_per_pull_up_mw"]/1000
            gap = "Actual pin bias, external drive, transients and film temperature derating"
        else:
            require(mpn in api["headers"].values(), "unknown component application")
            margins["pitch_um"] = -abs(params["pitch_um"] - 2540)
            if "VIN" in nets:
                pressure["ssw_two_powered_a"] = limits["ssw_two_powered_a_per_pin"] - stress["source_a"]
            gap = "Mating, simultaneous contact currents, temperature and external drive"
        failed = sorted(k for k, margin in margins.items() if margin < 0)
        records[ref] = dict(mpn=mpn, limits=limits, source=card.get("source") or card["package"]["source"],
                            margins=margins, pressure=pressure, requires=[gap], violations=failed,
                            status="FAIL" if failed else "UNKNOWN")
    failed = sorted(ref for ref, item in records.items() if item["violations"])
    app = dict(components=records, failed=failed, missing=sorted(records.keys() - set(failed)),
               status="FAIL" if failed else "UNKNOWN")
    ratings(app, bom)
    return app


def _touches(a, b, point, diameter):
    """Exact segment-to-antipad test in integer micrometres. Tangency counts."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    x, y = point[0] - a[0], point[1] - a[1]
    length2, projection = dx*dx + dy*dy, x*dx + y*dy
    if 0 < projection < length2:
        return 4 * (x*dy - y*dx)**2 <= diameter**2 * length2
    if projection >= length2:
        x, y = x - dx, y - dy
    return 4 * (x*x + y*y) <= diameter**2


def spi(src):
    """Recount layer and antipad exposure on the routed SPI nets, including own launches."""
    board, routes = src["solution"]["board"], src["solution"]["routes"]
    planes = {int(k): v for k, v in board["planes"].items()}
    layer, = [k for k, v in planes.items() if v == board["ground"]]
    back, = [r["vias"] for r in routes if r["net"] == board["ground"]]
    holes = [v for r in routes if r["net"] != board["ground"] for v in r["vias"]
             if v["first"] <= layer <= v["last"]]
    routes = [r for r in routes if r["net"].startswith("SPI")]
    lines = [line for r in routes for line in r["lines"]]
    cuts = {}
    for route in routes:
        rows = cuts[route["net"]] = []
        for line in route["lines"]:
            a, b, _ = line
            hits = [v["at"] for v in holes if _touches(a, b, v["at"], board["line"] + v["anti"])]
            if hits:
                rows.append(dict(line=line, antipads=hits))
    summary = dict(
        projection_interruptions=sum(map(len, cuts.values())),
        nonadjacent_segments=sum(abs(k-layer) > 1 for _, _, k in lines),
        intervening_plane_segments=sum(any(min(k, layer) < i < max(k, layer) for i in planes)
                                       for _, _, k in lines),
        returns_beyond_1500_um=sum(
            not any(g["first"] <= v["first"] <= v["last"] <= g["last"]
                    and dist(g["at"], v["at"]) <= 1500 for g in back)
            for r in routes for v in r["vias"]),
    )
    raw = src["spi_geometry"]
    if {"through_opening_um", "ground_fill_width_um"} & board["rules"].keys():
        require(len(raw["reports"]) == len(cuts)
                and {r["net"]: r["projection_interruptions"] for r in raw["reports"]} == cuts,
                "SPI cut projection or antipad position")
    require(raw["reference"] == layer and raw["qualified"] is False and raw["edge_ns"] is None
            and raw["summary"] == src["spi_risk"] == summary, "SPI geometry summary")
    return timing(src)


def screens(src, review, index, origin):
    common, spec = index["execution"]["common"], index["base_spec"]
    q, result = src["recommended_conditions"], review["power"]
    # Independent contract of bga/power.rs::conditions. These are simulation
    # inputs, not supplier guarantees or evidence of worst-case convection.
    boundary = dict(ambient_c=max(common["ambient_c"]), h_w_m2k=10, pitch_um=500,
                    plane_refinement=4, max_rise_c=common["max_temperature_rise_c"],
                    max_drop_fraction=min(spec["max_drop_fraction"], common["dc_path_drop_fraction_max"]))
    for condition in (q, src["sensitivity_conditions"]):
        require({k:v for k,v in condition.items() if k not in ("loads","watts","basis")} == boundary
                and isinstance(condition.get("basis"), str) and condition["basis"].strip(),
                "changed operating boundary")
    # Cell-centred model. Both complete faces convect, added Joule loss is
    # nonnegative. Even neglecting that loss the peak cannot undercut the mean.
    board = src["solution"]["board"]
    pt, layer, _ = result["hotspot"]
    pitch = q["pitch_um"]
    x, y = board["size"]
    capacity = 2e-12 * x * y * q["h_w_m2k"] * result["max_rise_k"]
    require(type(layer) is int and 1 <= layer <= len(board["copper"])
            and all(type(p) is int and 0 <= p < length and length % pitch == 0 and p % pitch == pitch//2
                    for p,length in zip(pt, board["size"], strict=True))
            and result["level"] == 3 and result["basis"] == q["basis"] and result["copper_w"] >= 0
            and capacity + abs(result["balance_w"]) >= fsum(q["watts"].values()),
            "invalid BGA thermal grid or impossible rise")
    thermal = q["max_rise_c"] - result["max_rise_k"]
    require(result["measured"] is result["qualified"] is result["mesh_qualified"] is False
            and result["pitch_um"] == q["pitch_um"] and result["plane_refinement"] == q["plane_refinement"]
            and result["converged"] is True and abs(result["balance_w"]) < 1e-6
            and isclose(result["hotspot"][2] - q["ambient_c"], result["max_rise_k"], abs_tol=1e-6)
            and isclose(result["thermal_margin_k"], thermal, abs_tol=1e-8)
            and all(index["power"][k] == result[k] for k in ("status", "max_rise_k")), "thermal evidence")
    # Feed and return may be repeated across load pairs but each physical terminal has one potential.
    nodes, margins = {}, {}
    owner = {p: row["name"] for row in src["power_domains"] for p in row["feed"]}
    for row, port in zip(q["loads"], result["terminals"], strict=True):
        for pair, field in enumerate(("feed_mv", "return_mv")):
            key = (row["source"][pair], row["sink"][pair])
            require(isclose(nodes.setdefault(key, port[field]), port[field], abs_tol=1e-8), "terminal voltage")
        domain = owner[row["sink"][0]]
        slack = 1000 * q["max_drop_fraction"] * row["voltage_v"] - abs(port["feed_mv"] + port["return_mv"])
        margins[domain] = min(margins.get(domain, slack), slack)
    passed = min(thermal, min(margins.values())) >= 0
    require(result["ok"] is passed and result["status"] == ("screened" if passed else "limit_exceeded"),
            "hidden pressure result")
    clk = spi(src)
    missing = sorted(set(owner.values()) - margins.keys())
    rows = dict(
        M03=operating_row(["Simultaneous run, external drive, VDDUSB, loaded ground current and leakage"], {}),
        M04=operating_row(["Worst load sharing, copper and regulator corners", "No DC sample for " + str(missing)],
                          {k+"_mv": v for k, v in margins.items()}),
        M05=operating_row(["Device losses, substrate, junction, mesh and convection bounds"], {"rise_k": thermal}),
        M06=operating_row(["Effective capacitance, VCAP ESR and loaded regulation"],
                          {"headroom_v": origin["limits"]["ldo_headroom_after_allowances_v"]}),
        M07=operating_row(clk["missing"], {"spi_low_hz": clk["margin_to_20mhz_at_low_hz"]}),
        M08=operating_row(["Reset, startup, host high impedance and load transients"], {}),
    )
    return rows, dict(conditions=q["basis"], missing_samples=missing, max_rise_k=result["max_rise_k"],
                      exclusions=src["power_scope"],
                      pitch_um=q["pitch_um"], timing=clk, **origin["power"])


def audit(pkg, mutate=True, root=Path(".")):
    pkg, root = Path(pkg), Path(root)
    d, src, index, proof = carrier.package(pkg)
    review = read(pkg / "review.json")
    require(read(pkg / "request.json") == index["execution"]["brief"], "BGA request")
    origin = bga_origin.inspect(src, review, index["base_spec"], root=root, mutate=False)
    state = binding(d, src, index, proof, origin)
    book = root / "library/bga/parts.json"
    require(sha(book) == origin["binding"]["parts_sha256"], "BGA parts changed")
    m14 = copper(d, src, origin)
    app = application(d, src, read(book), origin, index["execution"]["common"])
    app["binding"] = state
    operating, samples = screens(src, review, index, origin)
    output = dict(**state, erc=True, status="FAIL" if app["failed"] else "PASS", application=app,
                  m14=m14, operating=operating, samples=samples, evidence=origin["binding"],
                  limits=origin["limits"], uncovered=origin["uncovered"], qualified=False, measured=False)
    if mutate:
        output["rejected"] = controls(d, src, index, proof, origin, review, read(book), m14)
    return output


def controls(d, src, index, proof, origin, review, book, m14=None):
    bad = {}
    for name, value in (("contacts", []), ("package_revisions", {}), ("recommended_conditions", {})):
        bad[name] = rejects(lambda: binding(dict(d, **{name: value}), src, index, proof, origin))
    for name, value in (("qualified", True), ("mesh_qualified", True), ("thermal_margin_k", 999),
                        ("balance_w", 1), ("converged", False)):
        case = dict(review, power=dict(review["power"], **{name: value}))
        bad[name] = rejects(lambda: screens(src, case, index, origin))
    for key in ("max_drop_fraction", "max_rise_c", "ambient_c"):
        q = dict(src, sensitivity_conditions=dict(src["sensitivity_conditions"], **{key: 999}))
        bad[key] = rejects(lambda: screens(q, review, index, origin))
    changed = deepcopy(review)
    seen = set()
    for row in changed["power"]["terminals"]:
        pin = row["sink"][0]
        if pin in seen:
            row["feed_mv"] += 0.001
            row["return_mv"] -= 0.001
            break
        seen.add(pin)
    bad["inconsistent_split"] = rejects(lambda: screens(src, changed, index, origin))
    summary = dict(src["spi_risk"], projection_interruptions=src["spi_risk"]["projection_interruptions"]+1)
    bad["false_spi_risk"] = rejects(lambda: spi(dict(src, spi_risk=summary,
                                                    spi_geometry=dict(src["spi_geometry"], summary=summary))))
    if "escape_policy" in origin:
        for key, value in (("h_w_m2k", 500), ("heat_model", "point"), ("pitch_um", 250)):
            q = dict(src, recommended_conditions=dict(src["recommended_conditions"], **{key: value}))
            bad["changed_" + key] = rejects(lambda: screens(q, review, index, origin))
        q = dict(src, sensitivity_conditions=dict(src["sensitivity_conditions"], h_w_m2k=-1))
        bad["sensitivity_film"] = rejects(lambda: screens(q, review, index, origin))
        changed = deepcopy(review)
        changed["power"]["hotspot"][1] = 0
        bad["hot_layer"] = rejects(lambda: screens(src, changed, index, origin))
        changed = deepcopy(src)
        changed["spi_geometry"]["reports"][0]["projection_interruptions"].append({})
        bad["forged_cut"] = rejects(lambda: spi(changed))
        policy = origin["escape_policy"]
        perimeter = policy.get("via_field") == "perimeter"
        if perimeter:
            unsigned = {key:value for key,value in origin.items() if key != "escape_policy"}
            bad["unsigned_perimeter"] = rejects(lambda: copper(d, src, unsigned))
            rules = dict(d["board"]["rules"], plane_fanout=[next(iter(d["board"]["planes"].values()))])
            changed = dict(d, board=dict(d["board"], rules=rules))
            bad["sharing_override"] = rejects(lambda: copper(changed, src, origin))
            trial = deepcopy(src)
            next(p for p in trial["solution"]["pins"] if p["array"] and p["net"])["array"] = False
            bad["lost_active_ball"] = rejects(lambda: copper(d, trial, origin))
        for tag in ("duplicate_barrel", "filled_barrel"):
            routes = deepcopy(d["routes"])
            vias = next(r["vias"] for r in routes if r["vias"] and (perimeter or r["net"] == policy["rail"]))
            if tag == "duplicate_barrel":
                vias.append(vias[0])
            else:
                vias[0]["filled"] = True
            bad[tag] = rejects(lambda: copper(dict(d, routes=routes), src, origin))
        groups = (m14 or copper(d, src, origin))["plane_escape"]["shared"]
        if groups:
            unsigned = {key: value for key, value in origin.items() if key != "escape_policy"}
            bad["unsigned_sharing"] = rejects(lambda: copper(d, src, unsigned))
            pin = groups[0]["pins"][0]
            for key, value in (("role", "input"), ("name", "unrelated")):
                q = deepcopy(src)
                next(p for p in q["solution"]["pins"] if p["id"] == pin)[key] = value
                bad["shared_" + key] = rejects(lambda: copper(d, q, origin))
    for label, plane in (("missing_return", True), ("open_bypass", False)):
        routes = deepcopy(d["routes"])
        target = d["board"]["ground"] if plane else next(
            r["net"] for r in src["decoupling"] if r["net"] not in d["board"]["planes"].values())
        next(r for r in routes if r["net"] == target)["vias" if plane else "lines"] = []
        bad[label] = rejects(lambda: copper(dict(d, routes=routes), src, origin))
    part = deepcopy(book)
    part["parts"][part["interfaces"]["power"]["bulk_mpn"]]["limits"]["rated_v"] = 1
    failed = application(d, src, part, origin, index["execution"]["common"])["failed"]
    require(failed, "undervoltage rating accepted")
    bad["low_rated_capacitor"] = failed
    return bad
