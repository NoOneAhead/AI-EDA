"""Reconstruct shunt positions and mixed-hole limits after independent CAM replay."""
from collections import Counter
from math import dist, hypot
from pathlib import Path

import readback_034 as rb
from transceivers_033 import verify_parts


def chassis_contacts(q, ground, ref, net):
    """Both posts are bonded to the isolated return of two independent AC branches."""
    from ether_line import CAP

    nodes = set(q["nets"].get(net, []))
    posts = {ref+".1", ref+".2"}
    caps = {r for r, part in q["bom"].items() if part == CAP and r+".2" in nodes}
    others = {n for n, pins in q["nets"].items() if any(r+".1" in pins for r in caps)}
    rb.check(net and net != ground and len(caps) == len(others) == 2
             and not {ground, net} & others and nodes == posts | {r+".2" for r in caps},
             "E_CHASSIS_BOND", ref)
    return dict(return_net=net, ac_coupling=sorted(caps), posts=sorted(posts))


def terminations(d, p, library):
    """Trace each shunt through the signed bus pin map and its own series resistor."""
    book = rb.reference(library / "can485/parts.json")
    verify_parts(book)
    interfaces = book["interfaces"]
    rule = interfaces["termination"]
    jack, load, model = (rule[k] for k in ("jumper", "resistor", "accessory"))
    card, plug = book["parts"][jack], book["accessories"][model]
    check = rb.check
    check(rule["path"] == ["positive","R.1","R.2","J.1","J.2","negative"]
          and plug["mates"] == jack and plug["pitch_um"] == card["parameters"]["pitch_um"]
          and plug["min_insertion_um"] == 4320 and card["parameters"]["post_height_um"] == 5840,
          "E_SHUNT_INTERFACE")
    q, b = d["schematic"], d["board"]
    parts = {t["id"]: t for t in b["parts"]}
    check(q["bom"] == {r:x["mpn"] for r,x in parts.items()} and len(parts) == len(b["parts"]),
          "E_PORT_BOM")
    pins = rb.assign(q)

    def net(ref, pin):
        key = f"{ref}.{pin}"
        value = pins[key]
        check(value == parts[ref]["bind"].get(str(pin)) == p["pads"][key][-1]
              and value in q["nets"], "E_SHUNT_BIND", key)
        return value

    bus = {entry["mpn"]: entry["pin_map"] for entry in interfaces.values()
           if "pin_map" in entry and "positive" in entry["pin_map"]}
    result = {}
    for ref, mpn in q["bom"].items():
        if mpn != jack:
            continue
        mid, low = net(ref,1), net(ref,2)
        if mid == low and mid != b["ground"]:
            chassis_contacts(q, b["ground"], ref, mid)
            continue
        if b["ground"] in (mid,low):
            continue
        sites = p["headers"][ref]
        at = parts[ref]
        pose = (*at["at"], len(b["copper"]) if at["bottom"] else 1, at["rot"])
        expected = {f"{ref}.{key}": rb.pose(pose, x, 0)[0]
                    for key,(x,*_) in zip(card["pins"],card["pads_um"],strict=True)}
        check(sites == expected and dist(*sites.values()) == plug["pitch_um"],
              "E_SHUNT_POST", ref)
        matches = []
        for resistor, kind in q["bom"].items():
            if kind != load or set(q["nets"][mid]) != {resistor+".2",ref+".1"}:
                continue
            high = net(resistor,1)
            check(net(resistor,2) == mid and len({high,low,mid,b["ground"]}) == 4,
                  "E_TERMINATION_SHORT", ref)
            for driver, part in q["bom"].items():
                if part in bus and [net(driver,bus[part][side]) for side in ("positive","negative")] == [high, low]:
                    matches.append((driver,resistor))
        check(len(matches) == 1, "E_TERMINATION_PATH", ref)
        driver, resistor = matches[0]
        result[ref] = dict(driver=driver, resistor=resistor, ohm=rule["r_ohm"], header=jack,
            accessory=model, pitch_um=plug["pitch_um"], post_square_um=plug["post_square_um"],
            insertion_margin_um=card["parameters"]["post_height_um"]-plug["min_insertion_um"],
            source=plug["mating_source"], assembled=None, qualified=False,
            scope="Compatible series and nominal geometry only. Actual shunt state, contact resistance, loaded rating, tolerances and handling clearance unknown.")
    check(result and len({v["driver"] for v in result.values()}) == len(result), "E_SHUNT_SET")
    declared = bool({"accessory", "accessory_count"} & q.keys())
    if declared:
        check(q.get("accessory") == model and type(q.get("accessory_count")) is int
              and q["accessory_count"] == len(result), "E_SHUNT_DECLARATION")
    return result, declared


def insertion(sites, thickness, device, works):
    """Conservative coaxial clearance for *all* rigid leads and locating posts.

    Inputs are from independently checked catalogs only. Position errors are
    radial bounds over the whole insertion depth, at one assembly datum.
    A negative envelope margin alone does not prove interference.
    """
    check = rb.check
    check(sites and type(thickness) is int and thickness > 0, "E_FIT_SCOPE")
    gaps, failures, detail, sources = [], [], {}, {}

    def interval(x):
        check(type(x) is list and len(x) == 2 and all(type(k) is int for k in x)
              and 0 < x[0] <= x[1], "E_FIT_INTERVAL")
        return x

    def limits(data, key):
        if data is None:
            gaps.append(key)
            return {}
        check(type(data) is dict and set(data) == {
            "source", "source_sha256", "locator", "board_um", key}, "E_FIT_SCHEMA")
        digest = data["source_sha256"]
        check(isinstance(digest,str) and len(digest)==64 and set(digest)<=set("0123456789abcdef")
              and all(isinstance(data[k],str) and data[k].strip() for k in ("source","locator"))
              and type(data[key]) is dict, "E_FIT_SOURCE")
        sources[key] = {k:data[k] for k in ("source","source_sha256","locator")}
        interval(data["board_um"])
        return data[key]

    def window(label, nominal, allowed, supplied):
        # A required interval violation at the drawing nominal is a design
        # conflict. Partial coverage of tolerances alone remains unverified.
        if not allowed[0] <= nominal <= allowed[1]:
            failures.append(label)
        if supplied:
            check(supplied[0]<=nominal<=supplied[1], "E_FIT_NOMINAL", label)
            if supplied[0]<allowed[0] or supplied[1]>allowed[1]:
                gaps.append(label+".tolerance")

    contacts = limits(device, "rigid_contacts")
    holes = limits(works, "assembly_holes")
    check(set(contacts) <= set(sites), "E_FIT_SITE")
    if device:
        window("thickness", thickness, device["board_um"], works and works["board_um"])
    for name, (method, nominal) in sites.items():
        check(type(nominal) is int and nominal>0, "E_FIT_SITE", name)
        c, h = contacts.get(name), holes.get(method)
        finished = None
        if c is None and device:
            gaps.append(name+".contact")
        if h is None and works:
            gaps.append(name+".hole")
        if h is not None:
            check(type(h) is dict and set(h)=={"finished_um","assembly_radial_um"}
                  and type(h["assembly_radial_um"]) is int and h["assembly_radial_um"]>=0,
                  "E_FIT_HOLE", name)
            finished = interval(h["finished_um"])
            check(finished[0]<=nominal<=finished[1], "E_FIT_NOMINAL", name)
        if c is None:
            continue
        check(type(c) is dict and set(c)=={"bore_um","envelope_um","radial_um"}
              and type(c["radial_um"]) is int and c["radial_um"]>=0
              and type(c["envelope_um"]) is int and c["envelope_um"]>0, "E_FIT_CONTACT",name)
        window(name+".bore", nominal, interval(c["bore_um"]), finished)
        if h is not None:
            margin = finished[0] - c["envelope_um"] - 2*(c["radial_um"]+h["assembly_radial_um"])
            detail[name] = dict(method=method, minimum_finished_um=finished[0],
                                residual_diameter_um=margin)
            if margin <= 0:
                gaps.append(name+".clearance")
    status = "FAIL" if failures else "UNKNOWN" if gaps else "PASS"
    check(status!="PASS" or detail.keys()==sites.keys(), "E_FIT_COVERAGE")
    return dict(status=status, requires=gaps, failures=failures, sources=sources, sites=detail)


def locating_posts(d, part, card, source, root):
    """After CAM, mounting transforms and post ownership were independently checked."""
    from carrier_physical_061 import canonical
    from carrier_window_061 import declaration
    b, e = d["board"], source["electrical"]
    ref, mpn = part["id"], part["mpn"]
    fingerprint = canonical([ref,mpn,part["bind"],part["package"],b["mounts"]])
    expected = dict(window="top-smt/1", book_sha256=e["book_sha256"],
                    assembly_sha256=fingerprint, mask_min_um=50, web_min_um=100,
                    npth_gap_um=250, stock_verified=False, qualified=False)
    rb.check(canonical(e["receptacle"]) == canonical(expected), "E_PORT_BIND")
    # USB4216 A2 sheet 1. 0.49 is a transverse dimension, not a certified
    # inscribed post diameter. A failing span is a stress witness only.
    rb.check(mpn == "USB4216-03-A" and card["parameters"]["layout_tolerance_um"] == 50
             and card["edge"]["plug_clearance_min_um"] == 2050, "E_SCOPE_PORT_DRAWING")
    a, z = card["npth_um"]
    separation = dist(a[:2], z[:2])
    pitch_error = abs(separation - 6000)
    margin = (a[2] + z[2])/2 - 490 - pitch_error
    rb.check(margin >= 0, "E_LOCATOR_PITCH", ref)
    sites = {f"NPTH:{j}": (f"NPTH:{dia}",dia)
             for j, (_,_,dia) in enumerate((a,z),1)}
    thickness = sum(b["copper"] + b["dielectric"])
    profile = declaration(d,source,root) if card.get("contact_fit") else None
    fit = insertion(sites, thickness, card.get("contact_fit"),
                    profile and profile["stock"].get("contact_fit"))
    return dict(ref=ref, mpn=mpn, source=card["source"], source_sha256=card["source_sha256"],
                thickness_um=thickness, pitch_um=separation, insertion=fit,
                transverse_nominal_um=margin, post_only_stress_um=margin-50-100,
                independent_drawing_stress_um=margin-50-100-2*card["parameters"]["layout_tolerance_um"],
                external_plug_clearance_verified=False,
                scope="Translated transverse span only. No post depth, sag, panel or plug fit inferred.")


def port_holes(d, p, library, *, profile=None):
    """Compute admissible envelopes, never infer contact size from its board hole."""
    b = d["board"]
    cards = rb.reference(library / "ether/parts.json")["parts"]
    parts = {z["id"]: z for z in b["parts"]}
    thickness = sum(b["copper"] + b["dielectric"])
    reports = {}
    for ref, row in p.get("mixed_leads", {}).items():
        component = parts[ref]
        card = cards[component["mpn"]]
        params = card["parameters"]
        pose = (*component["at"],len(b["copper"]) if component["bottom"] else 1,component["rot"])
        entries = dict(zip(card["pins"],card["pth_um"],strict=True))
        rb.check(set(row) == {"scope","parameters","source","holes_um"}
                 and row["scope"] == card["scope"] and len(entries) == len(card["pins"]),
                 "E_PORT_SOURCE", ref)
        rb.check(row["holes_um"] == {ref+"."+k: v for k,v in entries.items()}
                 and row["parameters"] == params and row["source"] == card["source"], "E_PORT_CARD",ref)
        sizes, sites = Counter(), {}
        for (pin, hole), (x,y,w,h) in zip(entries.items(),card["pads_um"],strict=True):
            name = ref+"."+pin
            at = rb.pose(pose,x,y)[0]
            rb.check(p["leads"].get(at) == name and p["pads"][name][1:4] == (at,w,h)
                     and w == h and hole[0]-hole[1] == 2*hole[2] > 0, "E_PORT_SITE", name)
            sizes[tuple(hole)] += 1
            sites[pin] = ("PTH:" + ":".join(map(str,hole)), hole[1])
        posts = {rb.pose(pose,x,y)[0]: diameter for x,y,diameter in card["npth_um"]}
        rb.check(len(posts) == len(card["npth_um"])
                 and all(p["mounts"].get(at) == dia for at,dia in posts.items())
                 and all(y+card["overhang_um"] == params["post_to_face_um"]
                         for _,y,_ in card["npth_um"]), "E_PORT_ANCHOR", ref)
        for i, dia in enumerate(posts.values(), 1):
            key = f"NPTH:{i}"
            rb.check(key not in sites, "E_FIT_SITE", ref)
            sites[key] = (f"NPTH:{dia}", dia)
        fit = insertion(sites, thickness, card.get("contact_fit"),
                        profile and profile["stock"].get("contact_fit"))
        length = params["lead_length_um"] - thickness
        tolerance = params["lead_tol_um"]
        reports[ref] = dict(nominal_thickness_um=thickness, npth=len(posts),
            flush_lead_projection_um=[length-tolerance,length+tolerance],
            families=[dict(count=count, tool_um=t, finished_um=f, wall_um=c,
                           centered_diameter_ceiling_um=f, stress_diameter_ceiling_um=f-76-2*hypot(50,50))
                      for (t,f,c),count in sorted(sizes.items())],
            source=card["source"], source_sha256=card["source_sha256"], locator=card["locator"],
            fit_verified=fit["status"]=="PASS", insertion=fit,
            scope="Rigid board insertion only. Flush projection is nominal. Bore -76 and drill XY ±50 um are stress only. Solder, retention, panel, flexible contacts and production qualification excluded.")
    return reports


def review(d, p, root=".", *, source=None):
    """d includes any actual source.schematic accessory declaration. p comes from package_data."""
    lib = Path(root) / "library"
    rb.check({k for row in p.get("mixed_leads", {}).values() for k in row["holes_um"]}
             == set(p.get("leads", {}).values()), "E_MIXED_GROUPS")
    from carrier_window_061 import declaration
    profile = declaration(d,source,root) if p.get("mixed_leads") and source else None
    fits = port_holes(d,p,lib,profile=profile) if p.get("mixed_leads") else {}
    if fits:
        headers = rb.reference(lib / "ether/parts.json")["interfaces"]
        key = headers["headers"]["two"]
        can = rb.reference(lib / "can485/parts.json")
        spec = can["interfaces"]["termination"]
        rb.check(key in headers["imports"]["bga"] and key == spec["jumper"]
                 and headers["can"]["termination"] == spec["resistor"]
                 and rb.reference(lib / "bga/parts.json")["parts"][key] == can["parts"][key],
                 "E_SHUNT_IMPORT")
    result, declared = terminations(d,p,lib)
    issues = ["MIXED_CONTACT_FIT"] if any(row["insertion"]["requires"] for row in fits.values()) else []
    failures = [f"{ref}.{what}" for ref,row in fits.items() for what in row["insertion"]["failures"]]
    if not declared:
        issues.append("MISSING_SHUNT_DECLARATION")
    return dict(jumpers=result, declared=declared, lead_fit=fits, gaps=issues, failures=failures)
