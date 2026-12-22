"""Independent package CAM, assembly and power access checks.

One package per call. An unbundled review is diagnostic only. No solver,
external service, procurement, physical measurement or certification.
"""

from copy import deepcopy
from pathlib import Path
from math import ceil, hypot
import argparse
from xml.etree.ElementTree import ParseError

from common_024 import save
import assembly_guard_055 as drawing
import carrier_physical_061 as geo
from carrier_physical_061 import check, document, l2 as l2
import carrier_window_061 as window
import readback_034 as rb


def grade(failures=(), gaps=(), **data):
    status = "FAIL" if failures else "UNKNOWN" if gaps else "PASS"
    return dict(status=status, failures=list(failures), gaps=list(gaps), **data)


def drill_reserve(d, src, spec, metrics):
    """A declared routing margin must be present on the actual tool paths."""
    rules = d["board"]["rules"]
    reserve = rules.get("drill_reserve_um")
    if src.get("mode") == "usb_uart":
        plan = src["drill_design"]
        tool, axis = plan["tool_plus_um"], plan["position_axis_um"]
        check(type(axis) is type(tool) is int and axis == window.PRESSURE["xy_each_um"]
              and tool == window.PRESSURE["tool_plus_um"]
              and reserve == tool + ceil(2 * hypot(axis, axis)), "E_DRILL_RESERVE")
    if "drill_reserve_um" in rules:
        check(type(reserve) is int and 1 <= reserve <= 5000, "E_DRILL_RESERVE")
        check(metrics["hole_gap_um"] >= spec["policy"]["hole_gap"] + reserve,
              "E_DRILL_RESERVE_GAP")


def decode_legend(d, p, raw, record, *, bottom=False):
    declared = {x["id"]: x for x in d["board"]["parts"] if x["bottom"] is bottom}
    leads = p.get("mixed_leads",{})
    lo = rb.assign(d["schematic"])
    headers = {}
    for a in record["parts"]:
        ref = a["id"]
        check(ref in declared, "E_LEGEND_PART", ref)
        part = declared[ref]
        cable = ref == p.get("panel", {}).get("ref")
        header = ref in p["headers"] or ref in leads or cable
        marks = p.get("polarity", {}).get(ref)
        check(a["header"] is header and a["polar"] is bool(marks), "E_LEGEND_ROLE", ref)
        if header and not cable:
            headers[ref] = {}
        for i, pin in enumerate(a["pins"], 1):
            label, first = drawing.pin_label(part, i)
            name = ref + "." + label
            net = lo[name]
            net = "" if net.startswith("!") else net
            check(
                pin["id"] == name
                and pin["net"] == net
                and pin["mark"] == (marks[i-1] if marks else "1" if label == first else "")
                and pin["at"] == list(p["pads"][name][1]),
                "E_LEGEND_PIN",
                name,
            )
            if header and not cable:
                post = pin.get("post_um")
                if p.get("leads", {}).get(tuple(pin["at"])) == name:
                    check("post_um" not in pin, "E_LEGEND_EXTRA", name)
                    post = pin["at"]
                if ref in leads:
                    check(name in leads[ref]["holes_um"] and post == pin["at"]
                          and p["leads"][tuple(post)]==name,"E_LEGEND_POST",name)
                else:
                    check(post == list(p["headers"][ref][name]), "E_LEGEND_POST", name)
                headers[ref][name] = dict(pad=pin["at"], post=post, net=net)
            else:
                check("post_um" not in pin, "E_LEGEND_EXTRA")
        check(part["mpn"] == a["mpn"] and part["rot"] == a["rotation"], "E_LEGEND_MPN")
    dimensions = drawing.check_drawing(raw, d, record, bottom=bottom)
    check(
        dimensions["parts"] == len(declared)
        and dimensions["pins"] == sum(len(v["package"]["sites"]) for v in declared.values())
        and set(headers) == (set(p["headers"]) | set(leads)) & declared.keys(),
        "E_LEGEND_COUNT",
    )
    ground = d["board"]["ground"]
    jumpers, bonds = [], {}
    for name, row in headers.items():
        if name in leads:
            check(set(row)==set(leads[name]["holes_um"]),"E_MIXED_PINS",name)
            continue
        sensor = p.get("lead_specs", {}).get(name, {}).get("output_sensor")
        if sensor:
            # A multiphase output is a high-current port, not a low-speed
            # header or shunt. Each phase exits a separate installed sensor.
            ends = {f"{r['id']}.{pin}" for r in declared.values() if r["mpn"] == sensor
                    for pin, fn, *_ in r["package"]["sites"] if fn == "IN-"}
            paths = d["board"]["rules"]["power"]["paths"]
            nets = {k["net"] for k in row.values()}
            check(ground not in nets and len(nets) == len(row) == len(ends) == 3,
                  "E_PHASE_OUTPUT", name)
            for pin, endpoint in row.items():
                net = endpoint["net"]
                peers = set(d["schematic"]["nets"][net]) - {pin}
                check(len(peers) == 1 and peers <= ends and any(
                    z["net"] == net and set(z["terminals"]) == peers | {pin}
                    for z in paths), "E_PHASE_OUTPUT", pin)
                ends -= peers
            continue
        nets = {k["net"] for k in row.values()}
        if ground not in nets and len(nets) == 1 and len(row) == 2:
            from port_fit import chassis_contacts
            bonds[name] = chassis_contacts(d["schematic"], ground, name, next(iter(nets)))
            continue
        if ground not in nets:
            check(
                len(row) == 2 and d["schematic"].get("accessory_count", 0) > 0,
                "E_REFERENCE",
                name,
            )
            jumpers.append(name)
    check(len(jumpers) == (0 if bottom else d["schematic"].get("accessory_count",0)),"E_SHUNT_COUNT")
    return dict(drawing=dimensions, headers=headers, accessory_headers=jumpers,
                **({"chassis_contacts": bonds} if bonds else {}))


def assembly(d, p, folder, root=".", *, source=None):
    if folder is None or not all(
        (folder / ("assembly." + ext)).is_file() for ext in ("json", "svg")
    ):
        return grade(gaps=["MISSING_ASSEMBLY_MAP"], references=sorted(p["headers"]))
    if p.get("legacy"):
        # The drawing renderer resolves omitted packages from the same locked book.
        parts = [dict(x, package=x.get("package") or p["legacy"][x["mpn"]])
                 for x in d["board"]["parts"]]
        d = dict(d, board=dict(d["board"], parts=parts))
    raw = (folder / "assembly.svg").read_bytes()
    idx = document(folder / "assembly.json")
    test = decode_legend(d, p, raw, idx)
    faces=[idx]
    other = [folder/("assembly-bottom."+x) for x in ("json","svg")]
    if any(q["bottom"] for q in d["board"]["parts"]):
        check(all(q.is_file() for q in other),"E_MISSING_BOTTOM")
        rec = document(other[0])
        reverse = decode_legend(d,p,other[1].read_bytes(),rec,bottom=True)
        faces.append(rec)
        test["bottom"]=dict(**reverse,json_sha256=rb.sha(other[0].read_bytes()),
                            svg_sha256=rb.sha(other[1].read_bytes()))
    else:
        check(not any(q.exists() for q in other),"E_EXTRA_BOTTOM")
    labels = [k["id"] for side in faces for component in side["parts"] for k in component["pins"]]
    check(len(set(labels))==len(labels)==len(p["pads"]) and set(labels)==p["pads"].keys(),"E_LEGEND_COUNT")
    if p.get("leads"):
        from mcu_header_fit_053 import screen

        groups = {}
        for ref, sites in p["headers"].items():
            if not set(sites).intersection(p["leads"].values()):
                continue
            part = next(t for t in d["board"]["parts"] if t["id"] == ref)
            drawing_data = p.get("lead_specs", {}).get(ref)
            check((drawing_data or part["package"]["kind"].startswith("TSW"))
                  and all(p["leads"].get(at) == name for name, at in sites.items()),
                  "E_SCOPE_HEADER_FIT", ref)
            bore, = {v["pth_um"][1] for v in part["package"]["lands"].values()}
            if drawing_data and "pin_diameter_um" in drawing_data:
                # Round leads constrain center offset directly. For a uniform
                # bore all independent +/-50 um shifts fit at the unshifted
                # center if the residual radial clearance covers that square.
                diameter = drawing_data["pin_diameter_um"]
                check(0 < diameter <= bore and len(set(sites.values())) == len(sites) >= 2,
                      "E_ROUND_LEAD_FIT", ref)
                stressed = bore - 76 - diameter
                sufficient = diameter + 2*hypot(50,50)
                groups[ref] = dict(
                    diameter_um=diameter, nominal_bore_um=bore, nominal_shift_um=[0,0],
                    nominal_diametral_margin_um=bore-diameter, minimum_bore_um=bore-76,
                    single_lead_stress_diametral_margin_um=stressed,
                    position_axis_bound_um=50, sufficient_minimum_bore_um=sufficient,
                    rigid_fit_bound="WITHIN_REFERENCE_MODEL" if bore-76 >= sufficient
                    else "COUNTEREXAMPLE" if stressed < 0 else "UNRESOLVED",
                )
                continue
            side = drawing_data["pin_section_um"][0] if drawing_data else 640
            groups[ref] = screen(sites, bore, 76, 50, side)
            check(groups[ref]["nominal_shift_um"] is not None, "E_LEAD_FIT", ref)
            if drawing_data:
                worst = bore - 76 - side * 2**0.5
                groups[ref].update(side_um=side, nominal_bore_um=bore,
                                   nominal_diametral_margin_um=bore-side*2**0.5,
                                   single_lead_stress_diametral_margin_um=worst,
                                   pair_only_bound=groups[ref]["rigid_fit_bound"])
                if worst < 0:
                    groups[ref]["rigid_fit_bound"] = "COUNTEREXAMPLE"
        test["lead_fit"] = dict(
            headers=groups, guaranteed=False,
            scope="640 um reference square at exact pitch, rigid translation. Independent axis +/-50 and finished bore -76 um are sensitivity only. SMT before separate lead assembly.",
        )
        if p.get("lead_specs"):
            kinds = "square and round" if any("diameter_um" in g for g in groups.values()) else "square"
            test["lead_fit"]["scope"] = (
                f"Reference {kinds} pins, nominal holes and drawing pitches. Bore -76 um and "
                "independent 50 um axis shifts are sensitivity only. Screw and wire clearance, "
                "lead tolerances, fit and separate solder process remain unqualified."
            )
    unresolved, conflicts = [], list(p["conflicts"])
    if "panel" in p:
        import usb_panel
        data = p["panel"]
        usb_panel.package(folder, d, document(folder/"schematic.json"), data)
        usb_panel.fitted(p)
        test["panel"] = data
        test["accessory_bom_sha256"] = rb.sha((folder/"BOM-accessories.csv").read_bytes())
    if "locators" in p:
        test["locators"] = p["locators"]
        fit = p["locators"]["insertion"]
        if fit["requires"]:
            unresolved.append("LOCATOR_CONTACT_FIT")
        conflicts.extend(f"{p['locators']['ref']}.{what}" for what in fit["failures"])
    if p.get("mixed_leads") or test.get("chassis_contacts"):
        if p.get("mixed_leads"):
            test["mixed_leads"]=p["mixed_leads"]
        from port_fit import review as inspect_ports

        proof = inspect_ports(d, p, root, source=source)
        check(set(test["accessory_headers"]) == set(proof["jumpers"]), "E_SHUNT_DRAWING")
        test["port_fit"] = proof
        unresolved.extend(proof["gaps"])
        conflicts.extend(proof["failures"])
    return grade(
        failures=conflicts,gaps=unresolved,
        **test,
        geometry_only=p["nominal"],
        assembly_svg_sha256=rb.sha(raw),
        assembly_json_sha256=rb.sha((folder / "assembly.json").read_bytes()),
    )


def cam(d, files, src, root, geom=None, *, package=None, stitch_base=None):
    b = d["board"]
    lib = rb.reference(Path(root) / "library/hdi/parts23.json")
    # Recompute the two tightened shop minima from the signed stock,
    # never from the process policy under review.
    if len(b["copper"]) == 2 and src.get("laminate"):
        supplier = window.declaration(d, src, root)["stock"]["supplier"]
        policy = lib["ML23"]
        lib = dict(
            lib,
            ML23=dict(
                policy,
                hole_gap=max(policy["hole_gap"], supplier["drill_spacing_min_um"]),
                mask_bridge=max(policy["mask_bridge"], supplier["dam_min_um"]),
            ),
        )
    leads = {pt: (name, geom["holes"][pt][0])
             for pt, name in (geom or {}).get("leads", {}).items()}
    common = window.public_common(package, stitch_base=stitch_base)
    minimums = tuple(ceil(t * 1000) for t in common["minimum_trace_gap_mm"])
    process = "ML23"
    if len(b["copper"]) in (6,8) and b["process"] == "ML":
        process = "ML"
        lib = rb.reference(Path(root) / "library/hdi/index.json")["entries"]
    fixed={pt:(name,geom["holes"][pt][0]) for pt,name in (geom or {}).get("fixed",{}).items()}
    spec = rb.stack(files,b,lib,leads=leads,fixed=fixed,minimums=minimums,process=process)
    holes, drill = rb.holes(
        files, spec, b, leads=leads, fixed=fixed,
        minimum_finished_um=ceil(common["min_finished_via_mm"] * 1000),
    )
    fields = {"file", "hole", "operation", "annulus_um", "depth_um"}
    opening = rb.through_opening(b)
    if opening or leads or fixed or b.get("mounts"):
        fields.add("finish")
        if leads:
            drill["open_component_holes"] = len(leads)
        if fixed:
            drill["component_vip"]=len(fixed)
    else:
        check(not spec.get("mechanical_finish"), "E_FINISH")
    components = leads.keys() | fixed.keys()
    if opening:
        expected = rb.through_openings(d, leads=leads)
        routed = {rb.via_label(pt) for pt in holes.keys() - components}
        check(expected.keys() == routed, "E_THROUGH_OWNER")
        drill["open_through"] = dict(count=len(routed), mask_opening_um=opening,
                                     faces=[1, len(b["copper"])])
    for row in spec["drill_table"]:
        extra = {"mask_opening_um"} if opening else set()
        if tuple(row["hole"]["at"]) in components:
            extra = {"component_terminal", "assembly"}
        check(set(row) == fields | extra, "E_FINISH")
    check(len(holes) == len(spec["drill_table"]), "E_DRILL_COUNT")
    return spec, drill


def mutation(label, code, fn, seen):
    try:
        fn()
    except ValueError as err:
        check(str(err).startswith(code), "E_CONTROL_CODE", (label, str(err)[:130]))
        seen[label] = str(err)[:110]
    else:
        raise AssertionError("undetected " + label)


def controls(
    d,
    files,
    g,
    p,
    masks,
    paste,
    spec,
    folder,
    legend_verified,
    metrics,
    limits,
    src,
    root,
    *, stitch_base=None,
):
    bad = {}

    def file_case(name, key, value, why, fn):
        check(files[key] != value, "E_NO_CHANGE", key)
        if key=="process.json" and "artwork_inspection" in spec and why!="E_CAM_ARTWORK":
            # Keep the new schedule digest consistent so deeper validators
            # still have to catch altered drill dimensions and treatments.
            forged=rb.read(value)
            if forged["drill_table"]!=spec["drill_table"]:
                forged["artwork_inspection"]["order"]["coverage"]["drill_table_sha256"]=geo.canonical(forged["drill_table"])
                value=rb.encode(forged)
        altered = dict(files)
        altered[key] = value
        altered["manifest.json"] = rb.encode(rb.digests(altered))
        mutation(name, why, lambda: fn(altered), bad)

    def fabrication(item):
        return cam(d, item, src, root, g, package=folder, stitch_base=stitch_base)

    def inventory(item):
        return rb.inventory(item, d["board"], d["schematic"], mounts=bool(d["board"].get("mounts")))

    if g.get("mounts"):
        import re

        if not g.get("leads"):
            cfg = deepcopy(spec)
            cfg["mechanical_finish"]["npth"] = "plated_open"
            file_case("mount_finish", "process.json", rb.encode(cfg), "E_FINISH", fabrication)
            cfg = deepcopy(spec)
            cfg["drill_table"][0]["finish"] = "plated_open"
            file_case("bare_via", "process.json", rb.encode(cfg), "E_VIA_FINISH", fabrication)

        key = f"NPTH_L1-L{len(d['board']['copper'])}.drl"
        value = re.sub(rb"(?m)^X[0-9.]+Y[0-9.]+\r?\n", b"", files[key], count=1)
        file_case("missing_mount", key, value, "E_NPTH_CAM",
                  lambda item: geo.mounting(item, d["board"], inventory(item)))
        value = files[key].replace(b"M48", b"M48\n;TYPE=PLATED", 1)
        file_case("plated_mount", key, value, "E_NPTH_PLATING",
                  lambda item: geo.mounting(item, d["board"], inventory(item)))
    if any(row.get("bottom") for row in d["board"]["parts"]):
        key = "placement.csv"
        value = files[key].replace(b",B,", b",T,", 1)
        file_case("bottom_side", key, value, "E_PNP", inventory)

    def mask(item):
        return window.mask_data(d, item, p)

    # EP filled vias and open posts both have component_terminal. Select by
    # independently reconstructed pad locations, regardless of drill order.
    if g.get("fixed"):
        if not g.get("leads"):
            cfg = deepcopy(spec)
            ordinary = next(row for row in cfg["drill_table"]
                            if tuple(row["hole"]["at"]) not in g["fixed"])
            ordinary["finish"] = "filled_capped"
            file_case("invented_cap", "process.json", rb.encode(cfg), "E_VIA_FINISH", fabrication)
            ordinary.update(component_terminal="absent.1", assembly="filled_capped")
            file_case("invented_vip", "process.json", rb.encode(cfg), "E_SCOPE_MIXED_FINISH", fabrication)
        cfg = deepcopy(spec)
        vip = next(row for row in cfg["drill_table"] if tuple(row["hole"]["at"]) in g["fixed"])
        vip["finish"] = "plated_open"
        file_case("vip_open", "process.json", rb.encode(cfg), "E_VIP_FINISH", fabrication)
        vip["finish"] = "filled_capped"
        vip["component_terminal"] += ".ABSENT"
        file_case("vip_owner", "process.json", rb.encode(cfg), "E_LEAD_OWNER",
                  lambda item: geo.topology(d, item, root))
    if g.get("leads"):
        cfg = deepcopy(spec)
        lead = next(row for row in cfg["drill_table"] if tuple(row["hole"]["at"]) in g["leads"])
        lead["finish"] = "tented_both_sides"
        file_case("closed_lead", "process.json", rb.encode(cfg), "E_LEAD_FINISH", fabrication)
        lead["finish"] = "plated_open"
        lead["component_terminal"] += ".ABSENT"
        file_case("lead_owner", "process.json", rb.encode(cfg), "E_LEAD_OWNER",
                  lambda item: geo.topology(d, item, root))
        if len(g["leads"]) + len(g.get("fixed", {})) < len(g["holes"]):
            cfg = deepcopy(spec)
            via = next(row for row in cfg["drill_table"] if "component_terminal" not in row)
            via["finish"] = "plated_open"
            file_case("bare_via", "process.json", rb.encode(cfg), "E_VIA_FINISH", fabrication)
        x, y = next(iter(g["leads"]))
        key = f"Mask{len(d['board']['copper'])}.gbr"
        cmd = f"X{x*1000}Y{y*1000}D03*".encode()
        file_case("missing_exit", key, files[key].replace(cmd, b"", 1), "E_MASK", mask)

    basis = d["board"].get("rules", {}).get("pth_file_diameter", "tool")
    if basis == "plated_before_fill":
        for k,v in (("file_basis","drill_tool"), ("fixed_vias",0), ("final_open_vip", True),
                    ("supplier_approval",True), ("treatment","tented_both_sides")):
            cfg=deepcopy(spec)
            cfg["plated_bore_inspection"][k]=v
            file_case("prefill_"+k,"process.json",rb.encode(cfg),"E_BORE_INSPECTION",fabrication)
        cfg=deepcopy(spec)
        cfg["pth_file_diameter"]="finished"
        file_case("lost_prefill","process.json",rb.encode(cfg),"E_DRILL_BASIS",fabrication)
        drill=f"PTH_L1-L{len(d['board']['copper'])}.drl"
        for embedded,label in ((True,"thermal"),(False,"routing")):
            pt=min(pt for pt in g["holes"] if (pt in g["fixed"])==embedded)
            v=g["holes"][pt][0]
            wrong=files[drill].replace(f"C{v['finished']/1000:.3f}".encode(),f"C{v['tool']/1000:.3f}".encode(),1)
            file_case(label+"_tool",drill,wrong,"E_DRILL_BIND",fabrication)
            file_case(label+"_tool_graph",drill,wrong,"E_DRILL_CAM",lambda item:geo.topology(d,item,root))
    if basis == "finished_leads":
        # Drive the reader through altered Excellon bytes with a fresh manifest.
        # Derive the lead set from pin coordinates, never from the drill table.
        cfg = deepcopy(spec)
        cfg["pth_file_diameter"] = "finished"
        file_case("all_finished", "process.json", rb.encode(cfg), "E_DRILL_BASIS", fabrication)
        drill = f"PTH_L1-L{len(d['board']['copper'])}.drl"
        for component, name in ((True, "lead_as_tool"), (False, "via_as_bore")):
            examples = [(pt, v) for pt, (v, _) in g["holes"].items()
                        if (pt in g["leads"]) == component]
            if not examples:
                continue
            (x, y), v = min(examples)
            old, new = (v["finished"], v["tool"]) if component else (v["tool"], v["finished"])

            def drill_tag(diameter):
                return f"C{diameter / 1000:.3f}".encode()

            changed = files[drill].replace(drill_tag(old), drill_tag(new), 1)
            file_case(name, drill, changed, "E_DRILL_BIND", fabrication)
            file_case(name + "_topology", drill, changed, "E_DRILL_CAM",
                      lambda item: geo.topology(d, item, root))
            if not component and "through_opening_um" in d["board"]["rules"]:
                flash = f"X{x*1000}Y{y*1000}D03*".encode()
                for layer in [1, len(d["board"]["copper"])]:
                    key = f"Mask{layer}.gbr"
                    file_case(f"tented_L{layer}", key, files[key].replace(flash, b"", 1),
                              "E_MASK", mask)

    cfg = deepcopy(spec)
    cfg["mechanical"] = "untented"
    file_case("open_via", "process.json", rb.encode(cfg), "E_TENT", fabrication)
    cfg = deepcopy(spec)
    cfg["sequence"] = cfg["sequence"].replace("ENIG", "OSP")
    file_case("finish", "process.json", rb.encode(cfg), "E_TENT", fabrication)
    cfg = deepcopy(spec)
    cfg["policy"]["ring"] -= 1
    file_case("relaxed_ring", "process.json", rb.encode(cfg), "E_POLICY", fabrication)
    cfg = deepcopy(spec)
    cfg["dielectric_um"][0] += 10
    file_case("wrong_stack", "process.json", rb.encode(cfg), "E_STACK", fabrication)
    cfg = deepcopy(spec)
    # Change the dimension not encoded in the file. This exercises the
    # plating equation after the independent file-diameter check.
    lead_first = tuple(spec["drill_table"][0]["hole"]["at"]) in g.get("leads", {})
    other = "tool" if basis in ("finished", "plated_before_fill") or (basis == "finished_leads" and lead_first) else "finished"
    cfg["drill_table"][0]["hole"][other] += 2
    if "artwork_inspection" in spec:
        file_case("stale_drill_digest","process.json",rb.encode(cfg),"E_CAM_ARTWORK",fabrication)
    file_case(
        "unsupported_bore", "process.json", rb.encode(cfg), "E_PLATE", fabrication
    )
    for key, idx, why in (("placement.csv", -1, "E_PNP"), ("BOM.csv", 1, "E_BOM")):
        rows = files[key].splitlines(keepends=True)
        fields = rows[1].strip().split(b",")
        fields[idx] = (
            str((int(fields[idx]) + 180) % 360).encode()
            if key == "placement.csv"
            else b"SUBSTITUTION"
        )
        rows[1] = b",".join(fields) + b"\n"
        file_case(key, key, b"".join(rows), why, inventory)
    for name in ("Mask", "Paste"):
        import re

        key = name + "1.gbr"
        value = re.sub(rb"(?m)^X[0-9]+Y[0-9]+D03\*\r?\n", b"", files[key], count=1)
        file_case(name, key, value, "E_" + name.upper(), mask)
        if metrics.get("ball_geometry"):
            terminal = next(k for k, cmd in p["shaped"].items() if cmd[1] == "round")
            aperture = p["masks"][terminal] if name == "Mask" else p["stencil"][terminal][0]
            dim = f"{aperture[2]/1000:.3f}".encode()
            value = files[key].replace(b"C," + dim + b"*%", b"R," + dim + b"X" + dim + b"*%", 1)
            file_case("rectangular_ball_" + name, key, value, "E_" + name.upper(), mask)

    def jig(x):
        return window.fixtures(x, g, p, masks, paste, spec)

    if (d.get("mixed_cases") or d.get("source", {}).get("op") == "module_assembly") and d.get("required_access"):
        changed = deepcopy(d)
        changed.pop("required_access")
        mutation("dropped_probe_contract", "E_PROBE_DECLARATION", lambda: jig(changed), bad)
        changed = deepcopy(d)
        changed["contacts"] = [v for v in changed["contacts"] if v["net"] not in d["required_access"]]
        mutation("missing_signal_access", "E_POWER_ACCESS", lambda: jig(changed), bad)
    changed = deepcopy(d)
    changed["contacts"].pop()
    mutation("missing_power_access", "E_POWER_ACCESS", lambda: jig(changed), bad)
    changed = deepcopy(d)
    changed["contacts"][0]["at"][0] += 2
    mutation("moved_power_access", "E_POWER_ACCESS", lambda: jig(changed), bad)
    changed = deepcopy(d)
    changed["fixture"]["position_um"] = 0
    mutation("weakened_probe", "E_PROBE_POLICY", lambda: jig(changed), bad)
    if d["board"]["rules"].get("near"):
        conflict = deepcopy(d)
        conflict["board"]["rules"]["near"][0][2] = 0
        mutation(
            "invalid_near",
            "E_NEAR",
            lambda: window.geometry_drc(conflict, g, p, metrics, limits, spec),
            bad,
        )
    corners = deepcopy(d)
    corners["board"]["rules"]["rotation"][d["board"]["parts"][0]["id"]] = []
    mutation(
        "rotation",
        "E_ROTATION",
        lambda: window.geometry_drc(corners, g, p, metrics, limits, spec),
        bad,
    )
    if (
        src.get("laminate")
        and (
            Path(root)
            / "library/laminate"
            / {2: "two_layer.json", 8: "eight_layer.json"}.get(
                len(d["board"]["copper"]), "choices.json")
        ).is_file()
    ):
        stale = {k: deepcopy(src[k]) for k in ("laminate", "stock_provenance")}
        stale["laminate"]["dielectric_um"][0] += 1
        mutation(
            "stale_laminate",
            "E_STOCK_BIND",
            lambda: window.declaration(d, stale, root),
            bad,
        )
        stale["laminate"] = src["laminate"]
        stale["stock_provenance"]["sha256"] = "0" * 64
        mutation(
            "stale_provenance",
            "E_STOCK",
            lambda: window.declaration(d, stale, root),
            bad,
        )
        if (len(d["board"]["copper"]) == 4 and max(d["board"]["copper"]) > 35
                and d.get("source", {}).get("copper_um") is not None):
            for field in ("line","gap"):
                changed = deepcopy(d)
                changed["board"][field] = src["source"]["material"]["line_gap_um"][0] - 2
                mutation("underweight_" + field, "E_HEAVY_DECK",
                         lambda: window.declaration(changed, src, root), bad)
            changed = deepcopy(d)
            changed["board"]["through_um"][2] -= 10
            mutation("undersized_heavy_land", "E_HEAVY_DECK",
                     lambda: window.declaration(changed, src, root), bad)
            changed = deepcopy(d)
            changed["source"]["copper_um"][0] = 35
            mutation("mixed_stock_declarations", "E_HEAVY_SOURCE",
                     lambda: window.declaration(changed, src, root), bad)
            forged = deepcopy(src)
            forged["source"]["material"]["compatible"] += 1
            mutation("forged_stock_count", "E_HEAVY_BIND",
                     lambda: window.declaration(d, forged, root), bad)
        if len(d["board"]["copper"]) == 8:
            forged = dict(src, drill_design=dict(src["drill_design"], considered=[]))
            mutation("omitted_drill_trials", "E_DRILL_DESIGN",
                     lambda: window.declaration(d, forged, root), bad)
    if src.get("fine_stock"):
        from fine_stock import receiving_controls
        receiving_controls(d,spec,window.declaration(d,src,root),dict(**metrics,**limits),
                           window.public_common(folder,stitch_base=stitch_base),bad,mutation)
        for field,wrong in (("line",100),("gap",100),("dielectric",[65]*7),("through_um",[280,250,450])):
            changed=deepcopy(d)
            changed["board"][field]=wrong
            mutation("fine_"+field, "E_FINE_DECK", lambda:window.declaration(changed,src,root), bad)
        for field,wrong in (("compatible",0),("qualified",True)):
            changed=deepcopy(src)
            changed["fine_stock"][field]=wrong
            mutation("fine_"+field,"E_FINE_SELECTION",lambda:window.declaration(d,changed,root),bad)
        changed=deepcopy(src)
        changed["fine_stock"]["stock_provenance"]["sha256"]="0"*64
        mutation("fine_forged_source","E_FINE_SOURCE",lambda:window.declaration(d,changed,root),bad)
        for field,wrong in (("supplier_approval",True),("lot_measurement",{}),("production_release",0),
                            ("standard_tolerances_sufficient",True),("acceptance_required",False),
                            ("inspect",[]),("hold",[]),("reduce_finished_vias",True),("limits",{})):
            cfg=deepcopy(spec)
            cfg["artwork_inspection"][field]=wrong
            file_case("drawing_"+field,"process.json",rb.encode(cfg),"E_CAM_ARTWORK",fabrication)
        for field,wrong in (("class_requested",2),("compliance_claimed",True),
                            ("allow_local_annular_loss",True),("allow_mask_encroachment",True),
                            ("allow_exposed_foreign_copper",True),("allow_missing_web",True),
                            ("reject_if_uncertainty_crosses_limit",False),("check_before_fill",False),
                            ("performance_conformance_required",False),("standard_service_substitution",True),
                            ("mask_class","IPC-SM-840 T"),("agreement_required_below_pitch_um",400),
                            ("fine_pitch_encroachment_um",1),("acceptance_on_actual_edges",False),
                            ("require_signed_drawing_before_build",False),("require_as_built_report",False)):
            cfg=deepcopy(spec)
            cfg["artwork_inspection"]["procurement"][field]=wrong
            file_case("procurement_"+field,"process.json",rb.encode(cfg),"E_CAM_ARTWORK",fabrication)
        for name,field,wrong in (("stock","sha256","f"*64), ("stock","entry",-1),
                                 ("service","board_spec","IPC 6012 Class 2"),
                                 ("service","source","wayqc"),("service","inspection",[]),
                                 ("laminate","entry",0),("coverage","drill_table_sha256","0"*64),
                                 ("coverage","before_cap",-1), ("coverage","before_tent",0),
                                 ("coverage","annulus_layer_sites",len(spec["drill_table"])),
                                 ("coverage","include_all_test_contacts",False),
                                 ("coverage","mask_faces",[1]),("coverage","reject_missing_site",False)):
            cfg=deepcopy(spec)
            cfg["artwork_inspection"]["order"][name][field]=wrong
            file_case(f"order_{name}_{field}","process.json",rb.encode(cfg),"E_CAM_ARTWORK",fabrication)
        for name in ("sha256","entry"):
            changed=deepcopy(d)
            changed["board"]["rules"]["artwork_source"].pop(name)
            mutation("order_missing_"+name,"E_ORDER_STOCK",lambda:window.declaration(changed,src,root),bad)
        cfg=deepcopy(spec)
        del cfg["artwork_inspection"]
        file_case("missing_drawing","process.json",rb.encode(cfg),"E_CAM_ARTWORK",fabrication)
        for field,wrong in (("wall_min_um",24),("max_ring_loss_um",31),("min_ring_um",49),
                            ("min_trace_gap_nm",[100000,100000]),("min_hole_gap_nm",279399),
                            ("min_hole_copper_nm",152399),
                            ("datum_axis_um",51),("mask_edge_budget_nm",25401),("min_web_um",79)):
            changed=deepcopy(d)
            changed["board"]["rules"]["artwork_inspection"][field]=wrong
            mutation("guard_"+field,"E_ARTWORK_LIMITS",lambda:window.declaration(changed,src,root),bad)
    elif "ground_fill_width_um" in d["board"]["rules"]:
        for field, wrong in (("factory_acceptance", True), ("production_release", True),
                             ("diameter_reduction", True), ("inspection", []), ("limits", {})):
            cfg = deepcopy(spec)
            cfg["through_inspection"][field] = wrong
            file_case("inspection_"+field, "process.json", rb.encode(cfg), "E_CAM_INSPECTION", fabrication)
        cfg = deepcopy(spec)
        del cfg["through_inspection"]
        file_case("inspection_missing", "process.json", rb.encode(cfg), "E_CAM_INSPECTION", fabrication)
        for field, wrong in (("wall_min_um", 19), ("mask_to_copper_axis_um", 12),
                             ("layer_to_datum_axis_nm", 0), ("tight_panel_tooling", False)):
            changed = deepcopy(d)
            changed["board"]["rules"]["through_inspection"][field] = wrong
            mutation("foil_" + field, "E_FOIL_RULES",
                     lambda: window.declaration(changed, src, root), bad)
        for label, field in (("line", "line"), ("escape", "gap")):
            changed = deepcopy(d)
            changed["board"][field] -= 2
            mutation("foil_" + label, "E_ESCAPE",
                     lambda: window.declaration(changed, src, root), bad)
        for field, wrong in (("plane_web_um", 0), ("ground_fill_width_um", 2),
                             ("through_opening_um", 800), ("pth_file_diameter", "tool"),
                             ("drill_reserve_um", 0)):
            changed = deepcopy(d)
            changed["board"]["rules"][field] = wrong
            mutation("foil_" + field, "E_FOIL_RULES",
                     lambda: window.declaration(changed, src, root), bad)
        changed = deepcopy(d)
        pkg = next(t["package"] for t in changed["board"]["parts"] if t["package"]["kind"] == "BGA")
        pkg["lands"]["ball"]["mask"][0] += 2
        mutation("foil_ball_mask", "E_MASK_REVISION",
                 lambda: window.declaration(changed, src, root), bad)
    if "ground_fill_width_um" in d["board"]["rules"]:
        changed = deepcopy(d)
        r = next(row for row in changed["routes"] if row.get("width_um"))
        r["width_um"][next(iter(r["width_um"]))] -= 2
        mutation("ground_strip_width", "E_LOCAL_WIDTH",
                 lambda: window.geometry_drc(changed, g, p, metrics, limits, spec), bad)
    if legend_verified:
        raw = (folder / "assembly.svg").read_bytes()
        idx = document(folder / "assembly.json")
        if any(q["bottom"] for q in d["board"]["parts"]):
            rec = document(folder / "assembly-bottom.json")
            other = (folder / "assembly-bottom.svg").read_bytes()
            mutation("bottom_overprint","E_DRAW_EXTRA",
                     lambda: decode_legend(d,p,other.replace(b"</svg>", b"<rect/></svg>"),rec,bottom=True),bad)
            rec["parts"][0]["pins"][0]["at"][0] += 1
            mutation("bottom_datum","E_LEGEND_PIN",lambda: decode_legend(d,p,other,rec,bottom=True),bad)
        if metrics.get("ball_geometry"):
            trial = deepcopy(idx)
            a1 = next(pin for row in trial["parts"] for pin in row["pins"]
                      if pin["id"].endswith(".A1"))
            a1["mark"] = ""
            mutation("lost_A1", "E_LEGEND_PIN", lambda: decode_legend(d, p, raw, trial), bad)
        mutation(
            "overprint",
            "E_DRAW_EXTRA",
            lambda: decode_legend(d, p, raw.replace(b"</svg>", b"<rect/></svg>"), idx),
            bad,
        )
        for key, label, code in [
            ("at", "pad", "E_LEGEND_PIN"),
            ("post_um", "post", "E_LEGEND_POST"),
        ]:
            trial = deepcopy(idx)
            (pin, *_) = next(x["pins"] for x in trial["parts"] if x["header"])
            if key == "post_um" and key not in pin:
                pin[key] = list(pin["at"])
                code = "E_LEGEND_EXTRA"
            pin[key][0] += 10
            mutation(label, code, lambda: decode_legend(d, p, raw, trial), bad)
        trial = deepcopy(idx)
        trial["parts"][0]["pins"][0]["net"] = "!FALSE"
        mutation(
            "wrong_reference",
            "E_LEGEND_PIN",
            lambda: decode_legend(d, p, raw, trial),
            bad,
        )
    return bad


# A damaged input must produce an explicit incomplete grade, not an
# indexing error in the caller. Keep assertion failures in controls fatal.
BAD_DATA = (ValueError, KeyError, IndexError, TypeError, ParseError, FileNotFoundError)


def _unverified(error):
    reason = str(error)
    if isinstance(error, FileNotFoundError) or reason.startswith("E_SCOPE_"):
        return grade(gaps=[reason])
    return grade([reason])


def inspect(d, files, src, identity, folder, mutate, root, require_pressure=False, *, stitch_base=None):
    checks = {}
    answer = dict(
        identity=identity,
        scope="Single immutable copper. No electrical or hardware qualification.",
        connected=False,
        geometry_drc=grade(gaps=["NO_COPPER_PROOF"]),
        checks=checks,
        measured=False,
        production=False,
        qualified=False,
    )
    try:
        facts, ge = geo.topology(d, files, root)
    except BAD_DATA as error:
        answer["cam"] = answer["geometry_drc"] = checks["M09"] = answer["l2"] = (
            _unverified(error)
        )
        for k in ("M10", "M11"):
            checks[k] = grade(gaps=["NO_COPPER_PROOF"])
        return answer
    answer["connected"] = True
    answer["l2"] = grade(
        **facts, rejected=geo.negative(d, files, root) if mutate else {}
    )
    checks.update({k: grade(gaps=["CAM_NOT_VALIDATED"]) for k in ["M09", "M10", "M11"]})
    try:
        spec, drill = cam(d, files, src, root, ge, package=folder, stitch_base=stitch_base)
        p = window.package_data(d, ge, root, src)
        usb = src.get("mode") == "usb_uart"
        if usb:
            import usb_mixed

            check(folder is not None and src["electrical"]["topology"] == "bus_ldo_io"
                  and not ge.get("fixed") and not ge.get("leads"), "E_USB_STOCK")
            receipt, review = document(folder / "receipt.json"), document(folder / "review.json")
            check(receipt["engine"] == "usb_uart", "E_USB_ENGINE")
            placed, _, _, mounts = usb_mixed.placed(d, files, spec)
            check(mounts == ge.get("mounts", {}), "E_MOUNT_TABLE")
        masks, paste, limits = window.mask_data(d, files, p)
        metrics = window.measure(d, p, ge, masks)
    except BAD_DATA as error:
        answer["cam"] = answer["geometry_drc"] = checks["M09"] = _unverified(error)
        return answer
    answer["cam"] = grade(
        file_count=len(files), drill=drill, components=len(p["bodies"]), **limits
    )
    try:
        logical = src.get("schematic", src)
        count = logical.get("accessory_count", d["schematic"].get("accessory_count", 0))
        if count:
            accessory = logical.get("accessory", d["schematic"].get("accessory"))
            check(
                type(count) is int
                and count > 0
                and accessory
                in rb.reference(Path(root) / "library/can485/parts.json")[
                    "accessories"
                ],
                "E_ACCESSORY",
            )
            d = dict(d, schematic=dict(d["schematic"], accessory_count=count, accessory=accessory))
        deck = d
        if src.get("mode") == "ether_controller":
            from ether_origin import resolved

            deck = resolved(d, root)
        if usb:
            usb_mixed.body_offsets(d, review)
        checks["M10"] = assembly(deck, p, folder, root, source=src)
    except BAD_DATA as error:
        checks["M10"] = _unverified(error)
    try:
        if folder is not None:
            if src.get("source", {}).get("op") == "module_assembly":
                declared = src["board"]
            elif identity.get("parent") and src.get("mixed_cases") and not identity.get("physical_revision"):
                # A replayed move supplies the pre-DFT deck directly. Require
                # exact copper, probes and contacts after the fixed-fixture review.
                check(all(src[k] == d[k] for k in ("board", "key", "routes", "contacts", "fixture")),
                      "E_EDIT_DECK")
                declared = src["board"]
            else:
                declared = usb_mixed.stock_deck(d, src, identity) if usb else src["solution"]["board"]
            # Fixture insertion can add probes, never alter the declared deck.
            check(
                set(declared["probes"]) <= set(d["board"]["probes"])
                and geo.canonical(dict(declared, probes=d["board"]["probes"]))
                == geo.canonical(d["board"]),
                "E_SOURCE_DECK",
            )
        drill_reserve(d, src, spec, metrics)
        answer["geometry_drc"] = grade(
            **window.geometry_drc(d, ge, p, metrics, limits, spec)
        )
    except BAD_DATA as error:
        answer["geometry_drc"] = _unverified(error)
    try:
        report = window.margins(
            d, src, dict(**metrics, **limits), facts, masks, paste, root, package=folder, stitch_base=stitch_base
        )
        if usb:
            from reference_bridge import manufacturing

            rules = (Path(root) / "library/brief/screen.json").read_bytes()
            check(rb.sha(rules) == receipt["policy_digest"], "E_BRIDGE_POLICY")
            bridge = manufacturing(src, d, review["candidate"], spec["policy"],
                                   placed["pins"], rb.read(rules)["usb"]["link"]["corners"])
            if bridge is not None:
                report["ground_bridge"] = bridge
        if p.get("lead_specs") or p.get("mixed_leads") or ((src.get("mixed_cases") or src.get("source", {}).get("op") == "module_assembly") and ge.get("leads")):
            report["lead_annulus"] = dict(count=len(ge["leads"]), fit_verified=False,
                scope="Nominal tool ring minus policy. Tool +75 um, axis shifts 50 um and edge loss 15 um are pressure only.",
                by_terminal={pin: dict(nominal_margin_um=(v["land"]-v["tool"])/2-spec["policy"]["ring"],
                    pressure_margin_um=(v["land"]-v["tool"]-75)/2-spec["policy"]["ring"]-15-50*2**0.5)
                    for at, pin in ge["leads"].items() for v, _ in [ge["holes"][at]]})
        elif ge.get("leads"):
            report["lead_annulus"] = dict(count=len(ge["leads"]),
                margin_um=src["header_design"]["annulus"]["margin_um"],
                fit_verified=False)
        if p.get("drawings") and src.get("laminate", {}).get("vendor") == "APTPCB":
            report["book_lands"] = dict(
                binding=src["book_lands"],
                geometry=window.land_report(p, spec, 50, 100),
                scope="Nominal per-side opening and web. Registration+etch and 127 um stencil are separate sensitivity checks.",
            )
        checks["M09"] = grade(geometry=metrics, **report)
    except BAD_DATA as error:
        checks["M09"] = _unverified(error)
    try:
        if usb:
            answer["probe_ledger"] = usb_mixed.stock_actions(d, src, receipt, review, placed, spec)
            require_pressure = True
        if require_pressure or "drill_pressure" in d["fixture"]:
            check(folder is not None, "E_DFT_REVIEW")
            candidate = document(folder / "review.json")["candidate"]
            _, answer["drill_pressure"] = window.drilling(
                d, candidate, ge, spec, require_pressure
            )
        fixtures = window.fixtures(d, ge, p, masks, paste, spec)
        failures, supplemental = [], []
        for net, v in fixtures.items():
            if v["nominal"]["minimum_um"] < 0:
                failures.append(net)
            if v["sensitivity"]["minimum_um"] < 0:
                supplemental.append(net)
        if src.get("laminate", {}).get("vendor") == "APTPCB":
            failures = sorted(set(failures + supplemental))
        gaps = [] if checks["M10"]["status"] == "PASS" else [
            "ASSEMBLY_FIT_PENDING" if "drawing" in checks["M10"] else "NEEDS_ASSEMBLY_MAP"
        ]
        checks["M11"] = grade(
            failures,
            gaps,
            contacts=fixtures,
            stress_negative=supplemental,
            ground=d["board"]["ground"],
            fixture=d["fixture"],
        )
    except BAD_DATA as error:
        checks["M11"] = _unverified(error)
    if mutate:
        answer["rejected"] = controls(
            d,
            files,
            ge,
            p,
            masks,
            paste,
            spec,
            folder,
            "drawing" in checks["M10"] and not checks["M10"]["failures"],
            metrics,
            limits,
            src,
            root,
            stitch_base=stitch_base,
        )
    return answer


def audit(pkg, mutate=True, root=".", require_pressure=False, *, parent=None, stitch_base=None):
    folder = Path(pkg)
    d, src, receipt, identity = geo.package(folder, parent=parent)
    files = rb.contents(folder / "cam")
    check(rb.sha(files["manifest.json"]) == identity["manifest_sha256"], "E_MANIFEST")
    request = document(folder / "request.json")
    brief = request.get("brief", request)
    window.public_common(folder, stitch_base=stitch_base)
    if "instances" in brief:
        check(brief == receipt["execution"]["brief"]
              and d["source"]["composition"]["instances"] == brief["instances"]
              and src["source"] == d["source"], "E_MODULE_SOURCE")
    if "layers" in brief:
        import outline_readback
        check(brief["layers"] == len(d["board"]["copper"]), "E_OUTLINE")
        outline_readback.verify(folder,brief,d,receipt)
    answer = inspect(d, files, src, identity, folder, mutate, root, require_pressure,
                     stitch_base=stitch_base)
    if stitch_base is not None:
        answer["development_stitch_baseline"] = geo.package(Path(stitch_base))[3]["revision"]
    check(geo.package(folder, parent=parent)[3] == identity, "E_BOARD_CHANGED")
    return answer


def review(design_path, cam_dir, mutate=True, root=".", source=None):
    d = document(design_path) if isinstance(design_path, (str, Path)) else design_path
    files = rb.contents(Path(cam_dir))
    identity = dict(
        board=d["key"],
        revision=None,
        receipt_sha256=None,
        routes_sha256=geo.canonical(d["routes"]),
        design_canonical_sha256=geo.canonical(d),
        manifest_sha256=rb.sha(files["manifest.json"]),
    )
    answer = inspect(d, files, source or {}, identity, None, mutate, root)
    answer["scope"] = (
        "Isolated diagnostic without a delivered package. No acceptance grade."
    )
    return answer


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("pkg", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--stitch-base", type=Path,
                        help="Original package for a development-only return-via sensitivity")
    args = parser.parse_args()
    check(not args.output.resolve().is_relative_to(args.pkg.resolve()), "E_OUTPUT")
    if args.stitch_base:
        check(not args.output.resolve().is_relative_to(args.stitch_base.resolve()), "E_OUTPUT")
    proof = audit(args.pkg, root=args.root, stitch_base=args.stitch_base)
    save(args.output, proof)
    print(
        proof["identity"]["revision"],
        proof["connected"],
        {k: v["status"] for k, v in proof["checks"].items()},
    )
