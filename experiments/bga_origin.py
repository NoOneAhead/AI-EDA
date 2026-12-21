"""Offline pin and revision audit for the F413 BgaParts/1 profile.

The archived hardware_brief is an engineering review without an editable
package.  Do not synthesize package evidence from it.  The package
adapter calls inspect() after peer_origin_061 checks the manifest, mapping,
visible sheets and BOM.  Neither entry point assigns an acceptance level.
"""
from copy import deepcopy
import math
from pathlib import Path

import bga_parts_036 as pins
import carrier_window_061 as win
from bga_audit_045 import requirements
from common_024 import sha
import delivery_042 as delivery
from schematic_045 import physical
from usb_parts_032 import require, rejects

stamp = delivery.json_hash


def _deck(source, review, parts23):
    sol = source["solution"]
    b = sol["board"]
    place, req = source["placement"], source["request"]
    candidate = review["candidate"]
    key = source["key"]
    require(key == sol["key"] == review["board"] == candidate["key"]
            and b == candidate["board"] and sol["routes"] == candidate["routes"]
            and all(not x["open"] for x in (source, sol, candidate))
            and sol["geometry_drc"] is True and sol["erc"] is True,
            "unbound candidate or incomplete routing")
    require(place["board"] | {"probes": b["probes"]} == b
            and set(place["board"]["probes"]) <= set(b["probes"])
            and place["key"] == sol["dft"]["base_key"] and sol["dft"]["key"] == key
            and req["op"] == "arrange" and place["ok"] is True,
            "placement to probe revision")
    sch = source["schematic"]
    assembly = review["assembly"]
    terms, bom = physical(source, parts23)
    require(assembly["binding"] == "exact"
            and assembly["schematic_sha256"] == stamp([bom, sch["nets"], sch["nc"]])
            and assembly["terminals"] == len(terms)
            and assembly["nc"] == len(sch["nc"]) and assembly["parts"] == len(bom)
            and len(sol["routes"]) == len(sch["nets"]) == assembly["nets"]
            and {r["net"] for r in sol["routes"]} == set(sch["nets"]),
            "assembly, NC or routed net coverage")
    original = req["board"]
    require(all(b[k] == v for k,v in original.items() if k not in ("parts", "rules"))
            and all(b["rules"][k] == v for k,v in original["rules"].items())
            and all(b["rules"][k] == req["placement"][k] for k in ("near", "edge")),
            "placement rules changed")
    inputs = {p["id"]: p for p in original["parts"]}
    require(len(inputs) == len(original["parts"]) and set(inputs) == set(bom), "assembly references")
    records = {p["id"]:p for p in sol["pins"]}
    require(len(records) == len(sol["pins"]) and set(records) == set(terms), "reported pin coverage")
    for part in b["parts"]:
        ref = part["id"]
        raw = deepcopy(inputs[ref])
        raw.setdefault("bottom", False)
        raw.setdefault("package", None)
        if raw["package"]:
            for land in raw["package"]["lands"].values():
                land.setdefault("smd", False)
                land.setdefault("paste_offsets", None)
        require(raw == {k:v for k,v in part.items() if k not in ("at", "rot")},
                "request device or binding " + ref)
        package = part["package"] or parts23[part["mpn"]]
        for pin, name, role, _, group in package["sites"]:
            addr = ref + "." + pin
            site = terms[addr]
            land = dict(package["lands"][group])
            land.setdefault("smd", False)
            land.setdefault("paste_offsets", None)
            if part["rot"] in (90, 270):
                for key in ("size","mask","paste"):
                    land[key] = land[key][::-1]
            require(records[addr] == dict(id=addr, name=name, role=role, at=site["at_um"],
                        net=site["net"], l=site["layer"], array=package["kind"] == "BGA", land=land),
                    "stale solved pin " + addr)
    return terms


def _bypass(source, detail, terms):
    board = source["solution"]["board"]
    mcu, ldo = detail["mcu_ref"], detail["ldo_ref"]
    centers = {p["id"]: p["at"] for p in board["parts"]}
    near = board["rules"]["near"]
    edges = {a:(b,limit) for a,b,limit in near}
    require(len(near) == len(edges) == detail["decouplers"] + 4, "incomplete bypass or bulk constraints")
    margins = {}
    for pin, (other,limit) in edges.items():
        target = centers[other] if other in centers else terms[other]["at_um"]
        distance = math.dist(terms[pin]["at_um"], target)
        require(0 < distance <= limit, "bypass placement " + pin)
        margins[pin] = limit - distance
    for part in source["decoupling"]:
        # Positional rules in bga::build. They are NOT routed length or vendor limits.
        rail = part["supply"]
        limit = 9200 if rail.startswith("VCAP_") else (11500 if rail == "VDD" else 9500)
        require(edges[part["part"]+".1"] == (mcu+"."+part["ball"], limit)
                and part["max_um"] == limit, "weakened or redirected bypass")
    bom = source["schematic"]["bom"]
    bulk = {edges[k+".1"] for k,p in bom.items() if p == pins.BULK}
    rst = next(k for k,v in terms.items() if v["part"] == mcu and v["name"] == "NRST")
    reset = next(k for k,v in terms.items() if v["net"] == "NRST" and bom[v["part"]] == pins.CAP)
    require(bulk == {(ldo+".1",5000), (ldo+".5",5000), (mcu,16000)}
            and edges[reset] == (rst,7500) and all(
                terms[a]["net"] == ("V33" if target == mcu else terms[target]["net"])
                for a,(target,_) in edges.items()), "regulator, bulk or reset target")
    return dict(per_ball=len(source["decoupling"]), bulk=3, reset=1, min_xy_margin_um=min(margins.values()),
                max_per_ball_xy_um=detail["worst_declared_xy_um"],
                vcap_paths=detail["regulator_output_centerlines"], effective_capacitance="UNKNOWN")


def required_holds(source, review):
    """Recompute downstream holds. The compiler knows only the upstream restriction."""
    case, power = source["recommended_conditions"], review["power"]
    slack = case["max_rise_c"] - power["max_rise_k"]
    passed = slack >= 0 and all(
        abs(port["feed_mv"] + port["return_mv"]) <= 1000 * load["voltage_v"] * case["max_drop_fraction"]
        for port, load in zip(power["terminals"], case["loads"], strict=True))
    require(power["converged"] is True and power["ok"] is passed
            and power["status"] == ("screened" if passed else "limit_exceeded")
            and math.isclose(power["thermal_margin_k"], slack, abs_tol=1e-8), "BGA power status or threshold")
    return ["upstream"] if passed else ["upstream", "power_or_thermal"]


def _supply(source, review, terms, spec, book, detail):
    require(detail["domain_cases"] is not None, "missing domain scenarios")
    card = book["parts"][pins.LDO]
    voltage = card["parameters"]["output_v"]
    low = voltage * (1 - card["limits"]["output_tolerance"])
    peak = spec["supply_v"] * (1 + spec["input_tolerance"])
    for name, table in (("recommended_conditions", "power_domains"),
                        ("sensitivity_conditions", "sensitivity_domains")):
        case = source[name]
        require(case["max_drop_fraction"] == spec["max_drop_fraction"], "changed supply budget")
        for row in case["loads"]:
            src, ground = row["source"]
            load, ret = row["sink"]
            net = terms[src]["net"]
            require(net == terms[load]["net"] and terms[ground]["net"] == terms[ret]["net"] == "GND"
                    and row["voltage_v"] == {"VIN":spec["supply_v"], "V33":voltage}[net],
                    "incorrect branch potential or return")
        # Reproduce only the declared heat allocation, not a coupled corner solution.
        domains = source[table]
        vin, = [r for r in domains if r["name"] == "VIN"]
        watts = {p:r["current_a"]*low/len(r["feed"]) for r in domains if r != vin for p in r["feed"]}
        loss = peak * vin["current_a"] - math.fsum(watts.values())
        active = [addr for addr,p in terms.items() if p["part"] == detail["ldo_ref"] and p["net"]]
        watts.update({p:loss/len(active) for p in active})
        require(set(watts) == set(case["watts"]) and all(
            math.isclose(w, case["watts"][p], rel_tol=1e-10, abs_tol=1e-12) for p,w in watts.items()),
            "unbound device heat")
    report, case = review["power"], source["recommended_conditions"]
    require(report["board"] == source["key"] and report["basis"] == case["basis"]
            and len(case["loads"]) == len(report["terminals"]), "unbound voltage sample")
    losses, margins = [], []
    for port, line in zip(report["terminals"], case["loads"], strict=True):
        drop = port["feed_mv"] + port["return_mv"]
        slack = 1000 * line["voltage_v"] * case["max_drop_fraction"] - abs(drop)
        require(all(port[k] == line[k] for k in ("source","sink"))
                and math.isclose(port["actual_v"], line["voltage_v"] - drop/1000, abs_tol=1e-10)
                and math.isclose(port["drop_margin_mv"], slack, abs_tol=1e-7), "port voltage arithmetic")
        losses.append(drop * line["amps"] / 1000)
        margins.append(slack)
    require(math.isclose(math.fsum(losses), report["copper_w"], abs_tol=1e-10), "terminal copper loss")
    return dict(scenarios=detail["domain_cases"], reported_min_margin_mv=min(margins),
                reported_copper_w=math.fsum(losses), worst_case="UNKNOWN", independent_PI=False,
                vddusb_io=[k for k,v in source["mux"].items() if v["pin"] in ("PA11","PA12")],
                vddusb_note="Zero assumes high impedance. 25 mA is absolute-limit sensitivity only.")

def _perimeter_placement(source, device):
    """Rebuild the temporary envelope guard from the final, independently mapped pins."""
    board = source["placement"]["board"]
    req = source["request"]
    place = req["placement"]
    rules = board["rules"]
    step = 400
    if "ground_fill_width_um" in rules:
        grid = board["grid"]
        step = grid * math.ceil((board["line"] + board["gap"]) / grid)
    reserve = 2 * (board["through_um"][2] + 2*board["gap"] + rules["plane_web_um"]) + board["gap"]
    require(stamp(place.get("escape_um")) == stamp({device: reserve})
            and set(place) == {"escape_um", "step", "beam", "budget", "edge", "near"}
            and type(place["step"]) is type(place["beam"]) is type(place["budget"]) is int
            and place["step"] == source["placement"]["step_um"] == step
            and place["beam"] == 2 and place["budget"] == 2_000_000
            and 0 < source["placement"]["tried"] <= place["budget"]
            and not any("at" in p or "rot" in p for p in req["board"]["parts"]),
            "changed perimeter reserve, budget or coordinate-free request")
    boxes = {}
    for p in board["parts"]:
        pkg = p["package"]
        require(not p["bottom"] and not pkg.get("body_offset"), "unsupported perimeter body")
        size = pkg["body"][::-1] if p["rot"] in (90,270) else pkg["body"]
        halves = [s//2 + pkg["court"] + pkg["tolerance"] for s in size]
        boxes[p["id"]] = [[x-r, x+r] for x,r in zip(p["at"], halves)]
    for pin in source["solution"]["pins"]:
        if (land := pin["land"]) is not None:
            box = boxes[pin["id"].rsplit(".",1)[0]]
            for i, x in enumerate(pin["at"]):
                r = max(land["mask"][i], land["size"][i]) // 2
                box[i] = [min(box[i][0], x-r), max(box[i][1], x+r)]
    array = boxes.pop(device)
    for other in boxes.values():
        distances = (max(a-d, c-b, 0) for (a,b),(c,d) in zip(array,other))
        require(sum(g*g for g in distances) >= reserve**2, "perimeter placement collision")


def _assembly(source, original, root):
    """Select the manufacturing view only after verification of the original ball map."""
    board = source["solution"]["board"]
    drill = source.get("drill_design") or {}
    perimeter = drill.get("via_field") == "perimeter"
    if not perimeter and (source.get("laminate") or {}).get("vendor") != "AISLER":
        require(not {"plane_fanout", "plane_web_um", "through_opening_um", "mask_dam_um"}.intersection(
            board["rules"]) and "design" not in (source.get("stock_provenance") or {}),
            "missing process for BGA escape rules")
        return original, None
    # eight_layer invokes open_via_book and binds the design, source list, rules and drill table.
    require(board["process"] == "ML23" and len(board["copper"]) == 8, "unsupported open via process")
    stock = win.declaration(dict(board=board), source, root)
    require(stock and stock["sha256"] == source["stock_provenance"]["sha256"], "unbound process card")
    if stock["stock"]["vendor"] == "APTPCB":
        from heavy_stock import foil_design
        design = foil_design(source, Path(root) / "library")
    else:
        design = source["stock_provenance"]["design"]
    mcu = deepcopy(original["interfaces"]["mcu"])
    pkg = mcu["package"]
    pkg["lands"]["ball"]["mask"] = [design["ball_mask_um"]] * 2
    pkg["source"].update(mask_revision=design["revision"], mask_card_sha256=stock["sha256"])
    policy = {k: design[k] for k in ("pitch_um", "max_shared_balls", "ball_mask_um")}
    if "through_cover" in design:
        policy["through_cover"] = design["through_cover"]
    else:
        policy.update(terminal_supply=design["terminal_supply"], via_opening_um=design["via_opening_um"])
    policy.update(mask_revision=design["revision"], mask_card_sha256=stock["sha256"])
    if perimeter:
        require(design.get("via_field") == "perimeter"
                and design.get("pth_file_diameter") == drill.get("pth_file_diameter")
                == board["rules"].get("pth_file_diameter") == "finished"
                and "plane_fanout" not in board["rules"]
                and type(policy["max_shared_balls"]) is int and policy["max_shared_balls"] == 1,
                "invalid perimeter process or unauthorized sharing")
        policy.update(via_field="perimeter", pth_file_diameter="finished")
    else:
        policy["rail"] = board["rules"]["plane_fanout"][0]
    return dict(original, interfaces=dict(original["interfaces"], mcu=mcu)), policy


def _controls(source, review, spec, book, oracle, hdilib, detail, original, root):
    tests = pins.edits(original, oracle) | pins.defects(book, oracle, source, detail)
    if book is not original:
        if source["drill_design"].get("via_field") == "perimeter":
            for label, changed in (("missing_perimeter", {"via_field":"cell"}),
                                   ("tool_basis", {"pth_file_diameter":"tool"})):
                trial = dict(source, drill_design=dict(source["drill_design"], **changed))
                tests[label] = rejects(lambda: _assembly(trial, original, root))
            trial = deepcopy(source)
            trial["request"]["placement"].pop("escape_um")
            tests["missing_reserve"] = rejects(lambda: _perimeter_placement(trial, detail["mcu_ref"]))
            trial = deepcopy(source)
            trial["request"]["board"]["parts"][0]["at"] = [0,0]
            tests["manual_position"] = rejects(lambda: _perimeter_placement(trial, detail["mcu_ref"]))
        fake = dict(review, power=dict(review["power"], ok=not review["power"]["ok"]))
        tests["inverted_power_hold"] = rejects(lambda: required_holds(source, fake))
        tests["power_holds"] = rejects(lambda: _check(source, dict(review, holds=["upstream"]
            if len(review["holds"]) > 1 else ["upstream", "power_or_thermal"]), spec, book, oracle, hdilib))
        changed = dict(source, stock_provenance=dict(source["stock_provenance"], sha256="0" * 64))
        tests["unbound_stock"] = rejects(lambda: _assembly(changed, original, root))
        for label in ("mask_revision", "mask_card_sha256", "unrevised_window"):
            changed = deepcopy(source)
            pkg = next(p["package"] for p in changed["solution"]["board"]["parts"]
                       if p["id"] == detail["mcu_ref"])
            if label == "unrevised_window":
                pkg["lands"]["ball"]["mask"] = original["interfaces"]["mcu"]["package"]["lands"]["ball"]["mask"]
            else:
                del pkg["source"][label]
            tests[label] = rejects(lambda: pins.inspect(changed, book, oracle))
    for tag, path, value in (
        ("wrong_swd", ("mux","SWDIO","role"), "output"),
        ("wrong_uart", ("mux","USART2_RX","function"), "USART2_TX"),
        ("changed_clock", ("selected","clock","n"), 100),
        ("unruled_pin", ("request","board","parts",0,"bind"), {}),
        ("input_bom", ("request","board","parts",0,"mpn"), "UNKNOWN"),
        ("solved_land", ("solution","pins",0,"land","size"), [1,1]),
        ("solved_net", ("solution","pins",0,"net"), "UNDECLARED"),
        ("bypass_cap", ("decoupling",0,"max_um"), 99000),
        ("budget", ("recommended_conditions","max_drop_fraction"), 0.2),
        ("wrong_usb_voltage", ("sensitivity_conditions","loads",0,"voltage_v"), 1.0),
        ("heat_missing", ("recommended_conditions","watts"), {}),
        ("stale_assembly", ("review","assembly","schematic_sha256"), "0"*64),
        ("foreign_route", ("review","candidate","routes",0,"net"), "EXTRA"),
        ("wrong_drop", ("review","power","terminals",0,"return_mv"), 100.0),
        ("unearned_identity", ("review","candidate","key"), "0"*64),
    ):
        # Do not share nested dictionaries between representations during fault injection.
        src, rev = deepcopy(source), deepcopy(review)
        row = dict(src, review=rev)
        for key in path[:-1]:
            row = row[key]
        row[path[-1]] = value
        tests[tag] = rejects(lambda: _check(src,rev,spec,book,oracle,hdilib))
    omitted = {k:v for k,v in source.items() if k not in ("power_domains","sensitivity_domains")}
    tests["no_domains"] = rejects(lambda: _check(omitted,review,spec,book,oracle,hdilib))
    return tests


def _check(source, review, spec, book, oracle, hdilib):
    if source.get("status") == "structure_only":
        require(source.get("holds") == ["upstream"] and review.get("holds") == required_holds(source, review),
                "BGA upstream or power hold")
    revision = source.get("package_revisions", {})
    require(set(revision) <= {pins.LDO} and all(revision.values())
            and source["selected"]["clock"] == book["interfaces"]["clock"]
            and all(r.get(k, False) is False for r in (source,review,source["solution"],review["candidate"])
                    for k in ("measured","production","qualified")), "unreviewed revision, clock or claim")
    detail = pins.inspect(source, book, oracle)
    terms = _deck(source, review, hdilib)
    if (source.get("drill_design") or {}).get("via_field") == "perimeter":
        _perimeter_placement(source, detail["mcu_ref"])
    bypass = _bypass(source, detail, terms)
    power = _supply(source, review, terms, spec, book, detail)
    limits = requirements(book, source, detail)
    require(limits["nominal_domain_v_sensitivity"] == source["selected"]["mcu_v_if_budget_met"],
            "unsupported MCU voltage envelope")
    return detail, bypass, power, limits


def inspect(source, review, spec, *, root=Path("."), mutate=True):
    """Use after peer_origin_061.partition and the common package revision checks."""
    root = Path(root)
    profile = delivery.read(root / "examples/acceptance/bga.json")
    require(profile == spec and spec["swd"] is True, "outside audited BgaParts/1 profile")
    book_file, pin_file = root / "library/bga/parts.json", root / "knowledge/data22/oracle-STM32F413ZHJ6.json"
    book, oracle = pins.checked(book_file), delivery.read(pin_file)
    require(sha(pin_file) == pins.PIN_REF, "ball oracle digest")
    # The legacy audit reads these paths from the working directory.
    for name in (pins.HDI, pins.HDI.with_name("revisions.json")):
        require(sha(root / name) == sha(name), "HDI audit uses a different catalogue")
    hdilib = pins.checked(root / pins.HDI)
    pins.verify(book, oracle)
    assembly, policy = _assembly(source, book, root)
    detail, bypass, power, limits = _check(source, review, spec, assembly, oracle, hdilib)
    controls = _controls(source, review, spec, assembly, oracle, hdilib, detail, book, root) if mutate else {}
    revision = source.get("package_revisions", {}).get(pins.LDO)
    result = dict(binding=dict(board=source["key"], routes_sha256=stamp(source["solution"]["routes"]),
                             schematic_sha256=review["assembly"]["schematic_sha256"],
                             parts_sha256=sha(book_file), oracle_sha256=sha(pin_file)),
                mcu=dict(mpn=pins.MCU, connected=detail["mcu_bound"], unused=detail["unused_balls"],
                         functions=detail["assigned_mux"], mux=detail["status"],
                         shared_jtag=detail["jtag_multiplex"], pins=source["mux"]),
                clock=pins.check_clock(book["interfaces"]), bypass=bypass, power=power, limits=limits,
                ldo_package_revision=revision, footprint="UNKNOWN" if not revision else "REGISTERED",
                application="UNKNOWN", uncovered=detail["limits"], controls=controls,
                production=False, measured=False, qualified=False)
    if policy:
        result["escape_policy"] = dict(policy, device=detail["mcu_ref"])
        result["binding"]["mask_card_sha256"] = policy["mask_card_sha256"]
    return result


def audit(folder, mutate=True, root=Path(".")):
    """Audit an archived review directory. No solver, hidden fixture or remote access."""
    folder, root = Path(folder), Path(root)
    path = folder / "review.json"
    report = delivery.read(path)
    old = delivery.audit(path, folder / "review", root / "examples/acceptance/public.json")
    require(old["identity"] == old["binding"] == old["cam"] == "PASS"
            and not old["issues"] and "compile_sha256" in old
            and old["engine"] == "bga_controller"
            and sha(root / "library/brief/screen.json") == report["policy_sha256"],
            "unbound request, catalogue, BOM, placement or CAM")
    result = inspect(report["design"], report["review"], report["spec"], root=root, mutate=mutate)
    result["binding"].update(review_sha256=old["review_sha256"], manifest_sha256=old["manifest_sha256"],
                             assembly_bom_sha256=old["files"]["BOM.csv"],
                             compile_sha256=old["compile_sha256"], original_engine=old["reported_executable_sha256"])
    result.update(counts=old["counts"], readback=old["readback"], historical_unknown=old["unknown"],
                  schematic="NATIVE_TERMINALS_ONLY", editable_package="MISSING", stage="ARCHIVED_REVIEW")
    return result
