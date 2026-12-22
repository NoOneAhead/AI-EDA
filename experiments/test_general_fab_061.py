"""Read-only generator-independent regressions on real delivered package(s)."""

from pathlib import Path
from copy import deepcopy
from math import ceil, sqrt
import json
import argparse
import re

import general_fab_061 as g
from carrier_physical_061 import check, canonical, package, topology
from common_024 import save
import readback_034 as rb


def projection_controls():
    """A one-micron off-centre opening, then the same copper filled in."""
    import shapely as sh

    def cover(lo, hi):
        return True, "rect", 2400, hi - lo, (1000, (hi + lo) / 2), None

    def path(x, y):
        return True, "round", 150, 150, x, y

    def swap(cmd):
        dark, shape, w, h, a, b = cmd
        return dark, shape, h, w, a[::-1], b[::-1] if b else None

    pad = (True, "rect", 400, 1200, (1200, 1000), None)
    line = path((900, 0), (900, 1000))
    tests = [
        ("pad_trace", pad, line, 25.0),
        ("pad_pad", pad, (True, "rect", 150, 1000, (900, 500), None), 25.0),
        ("trace_trace", line, path((1100, 0), (1100, 1000)), 50.0),
        ("up", path((500, 0), (1500, 1000)), path((800, 0), (1800, 1000)), 2**0.5),
        ("down", path((1500, 0), (500, 1000)), path((1800, 0), (800, 1000)), 2**0.5),
    ]
    evidence = {}
    for key, a, b, expected in tests:
        items = [a, b, cover(-100, 701), cover(702, 1700), cover(701, 702)]
        for orient in ("xy", "yx"):
            if orient == "yx":
                items = [swap(c) for c in items]
            geoms = [rb.geometry(c) for c in items]
            opened = sh.union_all(geoms[:-1])
            closed = opened.union(geoms[-1])
            for u, v in (items[:2], items[1::-1]):
                witness = g.window.slit_witness(u, v, opened)
                check(
                    witness is not None and abs(witness[1] - expected) < 1e-6,
                    "E_SLIT_MISSED",
                    key,
                )
                check(g.window.slit_witness(u, v, closed) is None, "E_SLIT_FALSE", key)
            evidence[f"{key}_{orient}"] = round(witness[1], 8)
    return evidence


def odd_width_control(d, files, root, drc):
    """A real widened stroke narrowed by 1 um, including its Gerber aperture."""
    changed = deepcopy(d)
    for r in changed["routes"]:
        for index, w in r.get("width_um", {}).items():
            if w <= d["board"]["line"]:
                continue
            r["width_um"][index] = w - 1
            a, z, layer = r["lines"][int(index)]
            name = f"L{layer}.gbr"
            film = files[name].decode("ascii")
            ops = f"X{a[0]*1000}Y{a[1]*1000}D02*\nX{z[0]*1000}Y{z[1]*1000}D01*"
            ap = max(map(int, re.findall(r"%ADD(\d+)", film))) + 1
            definition = f"%ADD{ap}C,{(w-1)/1000:.3f}*%\n"
            film = film.replace("G01*", definition + "G01*", 1)
            film, count = re.subn(r"D\d+\*\n" + re.escape(ops), f"D{ap}*\n{ops}", film, count=1)
            check(count == 1, "E_CONTROL_STROKE")
            trial = {**files, name: film.encode("ascii")}
            trial["manifest.json"] = rb.encode(rb.digests(trial))
            _, copper = topology(changed, trial, root)
            g.mutation("odd_width", "E_LOCAL_WIDTH", lambda: drc(changed, copper), {})
            return


def cam_subset_controls(d, files, root):
    """Re-index each CAM edit. A stale manifest must not satisfy the control."""
    rejected = {}

    def inject(label, code, key, raw):
        check(raw != files[key], "E_CONTROL_INPUT", key)
        trial = {**files, key: raw}
        trial["manifest.json"] = rb.encode(rb.digests(trial))
        g.mutation(label, code, lambda: topology(d, trial, root), rejected)

    film = files["L1.gbr"]
    for label, prefix, suffix in [
        ("repeat", b"%SRX2Y1I1J0*%", b"%SR*%"),
        ("object_net", b"%TO.N,OTHER*%", b"%TD*%"),
        ("object_pin", b"G04 #@! TO.P,OTHER,1*", b""),
        ("scale", b"%LS2*%", b""),
        ("rotation", b"%LR90*%", b""),
        ("unknown", b"%UNSUPPORTED*%", b""),
    ]:
        raw = re.sub(
            rb"X-?\d+Y-?\d+D03\*",
            lambda m: b"\n".join((prefix, m[0], suffix)),
            film,
            count=1,
        )
        inject(label, "E_FILM_COMMAND", "L1.gbr", raw)
    drill = rb.stack_info(d["board"]["copper"])[1]
    raw = files[drill].replace(b"M30", b"R2X1.000Y0.000\nM30")
    inject("repeat_hole", "E_DRILL_COMMAND", drill, raw)
    raw = re.sub(
        rb"(?m)^([^,\n]+,)(\d)(?=\d)", rb"\1\2_", files["placement.csv"], count=1
    )
    inject("non_decimal", "E_PNP", "placement.csv", raw)
    return rejected


def heavy_controls(d, src, details, stats, masks, prints, root, pkg, actual):
    """Check declared six-layer policy without altering the retained design."""
    stock = src["stock"]
    row, plan = stock["laminate"], stock["drill_design"]
    for label, code, trial in [
        ("stock_vendor", "E_HEAVY_BIND", dict(stock, laminate=dict(row, vendor="other"))),
        ("stock_claim", "E_HEAVY_BIND", dict(stock, qualified=True)),
        ("stock_count", "E_HEAVY_BIND", dict(stock, compatible=stock["compatible"] + 1)),
        ("stock_digest", "E_HEAVY_BIND", dict(stock, stock_provenance=dict(
            stock["stock_provenance"], sha256="0" * 64))),
        ("stock_margin", "E_DRILL_CLAIM", dict(stock, drill_design=dict(
            plan, margin_um=plan["margin_um"] + 1))),
    ]:
        g.mutation(label, code, lambda: g.window.declaration(d, dict(src, stock=trial), root), actual)
    b = d["board"]
    changed = dict(d, board=dict(b, dielectric=[v + 1 for v in b["dielectric"]]))
    g.mutation("stock_dielectric", "E_HEAVY_DECK",
               lambda: g.window.declaration(changed, src, root), actual)
    changed = dict(d, board=dict(b, through_um=[v + 2 for v in b["through_um"]]))
    g.mutation("stock_via", "E_HEAVY_DECK",
               lambda: g.window.declaration(changed, src, root), actual)

    def margins(source=src, values=stats, **updates):
        return g.window.margins(d, source, dict(details, **updates), values,
                                masks, prints, root, package=pkg)

    absent = dict(src)
    del absent["stock"]
    check("NO_REFERENCED_BUILDUP" in margins(source=absent)["gaps"], "E_WINDOW_THRESHOLD")
    actual["missing_stock"] = "NO_REFERENCED_BUILDUP"
    pressure = margins(drill_foreign_clear_um=b["gap"] + 1)
    check("PRESSURE_drill_foreign_um" in pressure["failures"]
          and pressure["declared_margins"]["drill_foreign_um"] == 1
          and pressure["additional_pressure_margins"]["drill_foreign_um"] < 0, "E_WINDOW_PRESSURE")
    actual["pressure_separate"] = "PRESSURE_drill_foreign_um"
    check("EXPANSION_BELOW_50UM" in margins(mask_expansions_um=[49])["gaps"], "E_WINDOW_MASK")
    actual["stock_mask"] = "EXPANSION_BELOW_50UM"
    low = row["residual_inner_pct_min_exclusive"]
    if low is not None:
        fractions = dict.fromkeys(stats["copper_fraction"], (low + 10) / 100)
        fractions[2] = low / 100
        check("INNER_COPPER" in margins(values=dict(stats, copper_fraction=fractions))["failures"],
              "E_WINDOW_BOUNDARY")
        fractions[2] += 1e-6
        check("INNER_COPPER" not in margins(values=dict(stats, copper_fraction=fractions))["failures"],
              "E_WINDOW_BOUNDARY")
        actual["strict_inner_boundary"] = "INNER_COPPER"
    fractions = dict(stats["copper_fraction"])
    fractions[1], fractions[len(fractions)] = 0.10, 0.08
    check("COPPER_BALANCE_DENOMINATOR" in margins(
        values=dict(stats, copper_fraction=fractions))["gaps"], "E_WINDOW_BALANCE")
    actual["stock_relative_balance"] = "COPPER_BALANCE_DENOMINATOR"


def opening_controls(d, files, model, objects, src, root, pkg):
    """Re-sign defective per-hole claims and both films independently."""
    rejected = {}
    diameter = rb.through_opening(d["board"])
    if diameter is None:
        return rejected
    windows = rb.through_openings(d, leads=objects.get("leads"))
    if not windows:
        check(set(objects["holes"]) == set(objects["leads"]), "E_EMPTY_OPENINGS")
        return rejected
    command, _ = next(iter(windows.values()))
    x, y = command[4]
    mark = f"X{x*1000}Y{y*1000}D03*".encode()

    def inject(label, key, raw, code):
        check(raw != files[key], "E_CONTROL_INPUT", key)
        altered = {**files, key:raw}
        altered["manifest.json"] = rb.encode(rb.digests(altered))
        if code == "E_DRILL_TABLE":
            return g.mutation(label, code, lambda: topology(d, altered, root), rejected)
        g.mutation(label, code, lambda: (
            g.cam(d, altered, src, root, objects, package=pkg) if key == "process.json" or key.endswith(".drl")
            else g.window.mask_data(d, altered, model)), rejected)

    for i in (1, len(d["board"]["copper"])):
        key = f"Mask{i}.gbr"
        inject(f"missing_via_window_{i}", key, files[key].replace(mark, b"", 1), "E_MASK")
        moved = f"X{(x+1)*1000}Y{y*1000}D03*".encode()
        inject(f"shifted_via_window_{i}", key, files[key].replace(mark, moved, 1), "E_MASK")
    # A correctly centred flash on the wrong film is still a defect.
    paste = files["Paste1.gbr"]
    aperture = max([9, *map(int, re.findall(rb"%ADD(\d+)", paste))]) + 1
    head = f"%ADD{aperture}C,{diameter/1000:.3f}*%\nG01*".encode()
    tail = f"D{aperture}*\n".encode() + mark + b"\nM02*"
    inject("via_paste", "Paste1.gbr", paste.replace(b"G01*", head, 1).replace(b"M02*", tail, 1), "E_PASTE")
    for kind, code in (("summary","E_FINISH"), ("finish","E_VIA_FINISH"),
                       ("missing","E_VIA_OPENING"), ("size","E_VIA_OPENING"),
                       ("typed_span","E_DRILL_TABLE"), ("filled","E_VIA_KIND")):
        spec = rb.read(files["process.json"])
        row = next(r for r in spec["drill_table"] if r["hole"]["at"] == [x, y])
        if kind == "summary":
            spec["mechanical_finish"]["routed_through"] = "tented_both_sides"
        elif kind == "finish":
            row["finish"] = "tented_both_sides"
        elif kind == "missing":
            row.pop("mask_opening_um")
        elif kind == "size":
            row["mask_opening_um"] += 2
        elif kind == "typed_span":
            row["hole"]["first"] = True
        else:
            row["hole"]["filled"] = True
        inject("via_window_" + kind, "process.json", rb.encode(spec), code)
    b = d["board"]
    if b["rules"].get("pth_file_diameter") == "finished":
        spec = rb.read(files["process.json"])
        spec.pop("pth_file_diameter")
        inject("missing_finished_basis", "process.json", rb.encode(spec), "E_DRILL_BASIS")
        drill = spec["drill_table"][0]["file"]
        tool, bore, _ = b["through_um"]
        raw = files[drill].replace(f"C{bore/1000:.3f}".encode(), f"C{tool/1000:.3f}".encode())
        inject("tool_as_finished", drill, raw, "E_DRILL_BIND")
        wrong = rb.read(files["process.json"])
        wrong["drill_table"][0]["hole"]["finished"] += 2
        inject("changed_finished_bore", "process.json", rb.encode(wrong), "E_DRILL_BIND")
        # The only diameter basis applies to the whole plated file, never to an individual hit.
        extra = rb.read(files["process.json"])
        extra["drill_table"][0]["pth_file_diameter"] = "tool"
        inject("row_diameter_override", "process.json", rb.encode(extra), "E_FINISH")
        if len(spec["drill_table"]) > 1:
            original = files[drill]
            tag = 1 + max(map(int, re.findall(rb"(?m)^T(\d+)C", original)))
            change = f"T{tag:02d}".encode()
            pos = original.rfind(b"\nX")
            check(pos > 0 and b"\nG90\n" in original, "E_CONTROL_INPUT", drill)
            mixed = original[:pos] + b"\n" + change + original[pos:]
            mixed = mixed.replace(b"\nG90\n", b"\n" + change + f"C{tool/1000:.3f}\nG90\n".encode(), 1)
            inject("single_tool_in_finished_file", drill, mixed, "E_DRILL_BIND")
        rules = dict(b["rules"])
        tight = dict(b["rules"], drill_reserve_um=b["rules"]["drill_reserve_um"]-1)
        g.mutation("understated_hole_gap","E_OPEN_VIA_POLICY",
                   lambda: g.window.declaration(dict(d, board=dict(b, rules=tight)), src, root),
                   rejected)
        lowered = deepcopy(src)
        lowered["fixture"]["drill_pressure"]["xy_each_um"] -= 1
        g.mutation("lowered_pressure","E_DRILL_PRESSURE",
                   lambda: g.window.declaration(d, lowered, root), rejected)
        rules.pop("pth_file_diameter")
        g.mutation("lost_basis", "E_OPEN_VIA_POLICY",
                   lambda: g.window.declaration(dict(d, board=dict(b, rules=rules)), src, root),
                   rejected)
        for key, wrong in (("via_field", "grid"), ("pth_file_diameter", "tool")):
            altered = dict(src, drill_design={**src["drill_design"], key: wrong})
            g.mutation("wrong_" + key, "E_DRILL_DESIGN",
                       lambda: g.window.declaration(d, altered, root), rejected)
    for label, value in (("odd",diameter-1), ("float",float(diameter)),
                         ("undersized",b["through_um"][0]-2), ("oversized",b["through_um"][2]+2)):
        altered = dict(b, rules=dict(b["rules"], through_opening_um=value))
        g.mutation("via_rule_" + label, "E_THROUGH_OPENING",
                   lambda: rb.through_opening(altered), rejected)
    return rejected


def run(pkg, root, data=None, *, base=None):
    # Check the original package itself, including every indexed file, before
    # applying its parent contract to a cold physical edit.
    parent = package(base)[2] if base is not None else None
    if data is None:
        data = g.audit(pkg, mutate=True, root=root, parent=parent)
    d, src, receipt, identity = package(pkg, parent=parent)
    proof = g.l2(pkg, mutate=False, root=root, parent=parent)
    check(
        proof["status"] == "PASS"
        and proof["connected"]
        and proof["identity"] == data["identity"] == identity,
        "E_ROUNDTRIP",
    )
    check(
        canonical(data) == canonical(json.loads(json.dumps(data, allow_nan=False))),
        "E_JSON",
    )
    files = rb.contents(pkg / "cam")
    spoof = deepcopy(d)
    stroke = next(r for r in spoof["routes"] if r["lines"])
    stroke.get("width_um", {}).pop(str(len(stroke["lines"]) - 1), None)
    stroke["lines"].pop()
    actual = {}
    g.mutation(
        "different_route_inventory",
        "E_COPPER_ART",
        lambda: topology(spoof, files, root),
        actual,
    )
    stale = deepcopy(d)
    p = next(p for p in stale["board"]["parts"] if p["bind"])
    name = next(iter(p["bind"]))
    p["bind"][name] = "OTHER"
    g.mutation(
        "wrong_terminal", "E_PIN_BIND", lambda: topology(stale, files, root), actual
    )
    change = dict(files)
    key = "L1.gbr"
    change[key] += b"\n"
    g.mutation("stale_manifest", "E_HASH", lambda: topology(d, change, root), actual)
    rejected = g.inspect(spoof, files, src, identity, pkg, False, root)
    check(
        not rejected["connected"]
        and all(rejected[k]["status"] == "FAIL" for k in ("l2", "cam", "geometry_drc"))
        and {k: v["status"] for k, v in rejected["checks"].items()}
        == {"M09": "FAIL", "M10": "UNKNOWN", "M11": "UNKNOWN"},
        "E_INCOMPLETE_GRADE",
    )
    actual["aggregate_on_open"] = rejected["l2"]["failures"][0]
    stats, objects = topology(d, files, root)
    model = g.window.package_data(d, objects, root, src)
    if model.get("panel"):
        import usb_panel
        ref = model["panel"]["ref"]
        for label, code in (("invented_post", "E_MOUNT_TABLE"),
                            ("unowned_header", "USB attachment"),
                            ("mating_hint", "E_PANEL_DIRECTION"),
                            ("stale_accessory", "USB attachment"),
                            ("connector_approval", "E_PORT_BIND")):
            trial, alt = deepcopy((d, src))
            if label == "invented_post":
                trial["board"]["mounts"] = [[ref,[0,0],500]]
            elif label == "unowned_header":
                trial["required_cable"]["mates"] += "_wrong"
            elif label == "mating_hint":
                trial["board"]["rules"]["edge"][ref][0][0] = "left"
            elif label == "stale_accessory":
                alt["electrical"]["attachment"]["catalog_sha256"] = "0"*64
            else:
                alt["electrical"]["receptacle"]["qualified"] = True
            g.mutation(label, code, lambda: g.window.package_data(trial, objects, root, alt), actual)
        model2 = deepcopy(model)
        model2["bodies"]["blocker"] = model["bodies"][ref]
        model2["spans"]["blocker"] = model["spans"][ref]
        g.mutation("blocked_mouth", "E_PANEL_INTERFERENCE", lambda: usb_panel.fitted(model2), actual)
    if model.get("locators"):
        for label, reason in (("unowned_post","E_MOUNT_TABLE"), ("unreported_post","E_MOUNT_TABLE"),
                              ("post_overhang","E_EDGE_DATUM"), ("stale_post_hash","E_PORT_BIND"),
                              ("receptacle_approval","E_PORT_BIND")):
            suspect, geo, source = deepcopy(d), objects, deepcopy(src)
            if label == "unowned_post":
                suspect["board"]["mounts"][0][0] += "-other"
            elif label == "unreported_post":
                geo = dict(geo, mounts={})
            elif label == "post_overhang":
                owner = model["locators"]["ref"]
                part = next(t for t in suspect["board"]["parts"] if t["id"] == owner)
                part["package"]["overhang_um"] = 100
            elif label == "stale_post_hash":
                source["electrical"]["receptacle"]["assembly_sha256"] = "0" * 64
            else:
                source["electrical"]["receptacle"]["qualified"] = True
            g.mutation(label, reason, lambda: g.window.package_data(suspect,geo,root,source), actual)
    if model.get("mixed_leads") and model.get("headers"):
        from test_port_fit import controls as port_controls

        for key, evidence in port_controls(d, model, root).items():
            actual["port_" + key] = evidence
    if objects.get("leads") and src.get("mode") == "standalone_buck":
        for label, code in (("overstated_ring", "E_DRILL_CLAIM"),
                            ("assumed_fit", "E_HEADER_DRILL")):
            bad = deepcopy(src)
            if label == "overstated_ring":
                bad["header_design"]["annulus"]["margin_um"] += 1
            else:
                bad["header_design"]["fit_verified"] = True
            g.mutation(label, code, lambda: g.window.package_data(d, objects, root, bad), actual)
    if src.get("mode") in ("standalone_buck", "phase_bridge"):
        bare = deepcopy(d)
        bare["board"]["rules"].pop("routing_keepout", None)
        g.mutation("missing_inductor_zone", "E_KEEP_OUT_DECLARATION",
                   lambda: g.window.package_data(bare, objects, root, src), actual)
    if "book_lands" in src:
        mpn = next(iter(src["book_lands"]["versions"]))
        for label, code in [
            ("digest", "E_LAND_INDEX"),
            ("version", "E_LAND_VERSION"),
            ("missing", "E_LAND_BIND"),
            ("foreign", "E_LAND_SELECTION"),
        ]:
            bad = deepcopy(src)
            if label == "digest":
                bad["book_lands"]["sha256"] = "0" * 64
            elif label == "version":
                bad["book_lands"]["versions"][mpn] += "-OTHER"
            elif label == "foreign":
                bad["book_lands"]["versions"]["ABSENT"] = "1"
            else:
                del bad["book_lands"]
            g.mutation(
                "land_" + label,
                code,
                lambda: g.window.package_data(d, objects, root, bad),
                actual,
            )
        for label, code in [
            ("ref", "E_LAND_BIND"),
            ("paste", "E_LAND_WINDOW"),
            ("location", "E_LAND_SITE"),
            ("revision", "E_LAND_BIND"),
        ]:
            bad = deepcopy(d)
            pkgrow = next(p for p in bad["board"]["parts"] if p["mpn"] == mpn)[
                "package"
            ]
            if label == "ref":
                pkgrow["source"]["ref"] += "-foreign"
            if label == "paste":
                pkgrow["lands"][pkgrow["sites"][0][-1]]["paste"][0] -= 2
            if label == "location":
                pkgrow["sites"][0][3][0] += 2
            if label == "revision":
                del pkgrow["source"]["land_revision"]
            g.mutation(
                "land_" + label,
                code,
                lambda: g.window.package_data(bad, objects, root, src),
                actual,
            )
    if "knowledge" in src.get("selection", {}):
        required = set(d["schematic"]["bom"].values())
        selected = src["adc_mpn"]
        for field, code in (
            ("index_sha256", "E_CATALOG"),
            ("base_sha256", "E_BOOK_BIND"),
            ("parts_sha256", "E_BOOK_BIND"),
            ("source_sha256", "E_PART_EVIDENCE"),
        ):
            altered = deepcopy(src)
            proof_row = altered["selection"]["knowledge"]
            if field not in proof_row:
                if selected not in proof_row["sources"]:
                    continue
                proof_row = proof_row["sources"][selected]
            proof_row[field] = "0" * 64
            g.mutation(
                "foreign_" + field,
                code,
                lambda: g.window.records_for(required, root, altered),
                actual,
            )
    masks, prints, limits = g.window.mask_data(d, files, model)
    actual.update(opening_controls(d, files, model, objects, src, root, pkg))
    if model.get("mask_flashes"):
        owner, flashes = next(iter(model["mask_flashes"].items()))
        for key, code in (("L1.gbr", "E_COPPER_ART"), ("Mask1.gbr", "E_MASK"), ("Paste1.gbr", "E_PASTE")):
            x, y = (model["stencil"][owner] if key.startswith("Paste") else flashes)[-1][4]
            mark = f"X{x*1000}Y{y*1000}D03*".encode()
            check(mark in files[key], "E_CONTROL_WINDOW")
            tamper = {**files, key: files[key].replace(mark, b"", 1)}
            tamper["manifest.json"] = rb.encode(rb.digests(tamper))
            g.mutation("missing_extension_" + key, code, lambda: (
                topology(d, tamper, root) if key.startswith("L") else g.window.mask_data(d, tamper, model)), actual)
        shifted = deepcopy(d)
        extension = next(land for p in shifted["board"]["parts"]
                         for land in p["package"]["lands"].values() if land.get("extra_copper_um"))
        extension["extra_copper_um"][0][0] += 1
        g.mutation("wrong_tab", "E_EXTENSION_BIND",
                   lambda: g.window.package_data(shifted, objects, root, src), actual)
        extension["extra_copper_um"][0][0] += max(d["board"]["size"])
        g.mutation("floating_tab", "E_EXTENSION_CONNECT", lambda: topology(shifted, files, root), actual)
        widened = deepcopy(d)
        run = next(r for r in widened["routes"] if r.get("width_um"))
        run["width_um"][next(iter(run["width_um"]))] += 2
        g.mutation("stale_local_width", "E_COPPER_ART", lambda: topology(widened, files, root), actual)
    geometry = g.window.measure(d, model, objects, masks)
    spec = rb.read(files["process.json"])
    if src.get("mode") == "usb_uart":
        import usb_mixed as usb

        pressure = g.window.PRESSURE
        reserve = pressure["tool_plus_um"] + ceil(sqrt(8) * pressure["xy_each_um"])
        altered = deepcopy(d)
        rules = altered["board"]["rules"]
        for label, value in (("missing",None), ("weaker",reserve-1), ("noninteger",float(reserve))):
            if value is None:
                rules.pop("drill_reserve_um",None)
            else:
                rules["drill_reserve_um"] = value
            g.mutation(label+"_reserve", "E_DRILL_RESERVE",
                       lambda: g.drill_reserve(altered,src,spec,geometry), actual)
        rules["drill_reserve_um"] = reserve
        gap = spec["policy"]["hole_gap"] + reserve
        g.drill_reserve(altered,src,spec,dict(geometry,hole_gap_um=gap))
        g.mutation("lost_reserve_gap", "E_DRILL_RESERVE_GAP",
                   lambda: g.drill_reserve(altered,src,spec,dict(geometry,hole_gap_um=gap-1)), actual)
        review = rb.read((pkg / "review.json").read_bytes())
        p, _, _, mounts = usb.placed(d, files, spec)
        verified = usb.stock_actions(d, src, receipt, review, p, spec)
        check(canonical(verified) == canonical(data["probe_ledger"]), "E_DFT_REPLAY")
        geo = dict(objects, fixed={})
        if mounts:
            actual.update(usb.mount_controls(d, files, geo))
        usb.terminal_control(d, files, geo, actual)
        actual.update(usb.contact_controls(d, src, receipt, review, p, spec, geo, data["drill_pressure"]))
        forged = deepcopy(spec)
        forged["drill_table"][0]["operation"] = "unplated"
        trial = {**files, "process.json": rb.encode(forged)}
        trial["manifest.json"] = rb.encode(rb.digests(trial))
        g.mutation("operation", "E_SPAN",
                   lambda: g.cam(d, trial, src, root, objects, package=pkg), actual)
        bad = deepcopy(review)
        offsets = bad["assembly"]["body_offsets"]
        if offsets:
            offsets[0]["pickup_verified"] = True
        else:
            offsets.append({"pickup_verified": True})
        g.mutation("fake_pickup", "E_BODY_OFFSET", lambda: usb.body_offsets(d, bad), actual)
        c = review["candidate"]
        forged = dict(review, candidate=dict(c, checks=c["checks"] + 1))
        g.mutation("probe_cost", "E_DFT_LEDGER",
                   lambda: usb.stock_actions(d, src, receipt, forged, p, spec), actual)
        old = deepcopy(src)
        next(r for r in old["result"]["routes"] if r["lines"])["lines"].pop()
        g.mutation("probe_rewrite", "E_DFT_EDIT TRACE_EDIT",
                   lambda: usb.stock_actions(d, old, receipt, review, p, spec), actual)
        bad = dict(src, schematic=dict(d["schematic"], bom={}))
        g.mutation("dual_netlist", "E_MATERIAL_BIND",
                   lambda: g.window.package_data(d, objects, root, bad), actual)
        if src["electrical"].get("data_protection"):
            from usb_parts_032 import tvs_pins, wiring

            book = rb.reference(Path(root) / "library/usb_parts/parts.json")
            import usb_panel
            usb_panel.augment(book, d, src, root)
            clamps, _ = tvs_pins(wiring(d["schematic"], book))
            for pin, field in zip(clamps, ("court", "tolerance"), strict=True):
                ref = pin.rsplit(".", 1)[0]
                trial = deepcopy(d)
                part = next(v for v in trial["board"]["parts"] if v["id"] == ref)
                part["package"][field] = 0
                g.mutation("shunt_" + field, "E_USB_ENVELOPE",
                           lambda: g.window.package_data(trial, objects, root, src), actual)
            if "drawing" in data["checks"]["M10"]:
                svg = (pkg / "assembly.svg").read_bytes()
                for pin, fault, code in zip(clamps, ("polar", "rotation"),
                                            ("E_LEGEND_ROLE", "E_LEGEND_MPN"), strict=True):
                    idx = rb.read((pkg / "assembly.json").read_bytes())
                    row = next(v for v in idx["parts"] if v["id"] == pin.rsplit(".", 1)[0])
                    row[fault] = True if fault == "polar" else (row[fault] + 180) % 360
                    g.mutation("shunt_" + fault, code, lambda: g.decode_legend(d, model, svg, idx), actual)
        bad = dict(src, solution=dict(board=d["board"], routes=[]))
        g.mutation("dual_copper", "E_SOURCE_DECK",
                   lambda: usb.stock_deck(d, bad, identity), actual)
    if src.get("mode") == "standalone_buck":
        # Erase all self-reported targets for passive output rails together.
        # Physical terminal bindings must still require access to each output.
        absent, deck = deepcopy(d), deepcopy(spec)
        implicit = set(d["board"]["planes"].values()) | {
            part["bind"][pin] for part in d["board"]["parts"]
            for pin, _, role, *_ in part["package"]["sites"]
            if role in ("source", "power", "ground") and pin in part["bind"]
        }
        removed = set(model["rails"]) - implicit
        check(removed, "E_CONTROL_RAIL")
        absent["contacts"] = [c for c in absent["contacts"] if c["net"] not in removed]
        absent["board"]["probes"] = sorted(set(absent["board"]["probes"]) - removed)
        for route in absent["routes"]:
            if route["net"] in removed:
                route["probe"] = None
                del deck["fixture"][route["net"]]
        g.mutation("hidden_passive_outputs", "E_POWER_ACCESS",
                   lambda: g.window.fixtures(absent, objects, model, masks, prints, deck), actual)
    if "drill_pressure" in d["fixture"]:
        candidate = rb.read((pkg / "review.json").read_bytes())["candidate"]
        if objects.get("mounts"):
            at = tuple(d["contacts"][0]["at"])
            size = max(objects["mounts"].values())
            g.mutation(
                "mount_at_contact", "E_DFT_MARGIN",
                lambda: g.window.drilling(d, candidate, dict(objects, mounts={at: size}), spec, True), actual,
            )
        for key, code in [
            ("downgrade", "E_DFT_PRESSURE_POLICY"),
            ("count", "E_DFT_COUNT"),
            ("witness", "E_DFT_MARGIN"),
        ]:
            c, deck = deepcopy(candidate), deepcopy(d)
            if key == "downgrade":
                for record in (deck, c):
                    del record["fixture"]["drill_pressure"]
                del c["drill_pressure_audit"], c["drill_rejections"]
            if key == "count":
                c["drill_rejections"] = c["checks"] + 1
            if key == "witness":
                c["drill_pressure_audit"]["worst"]["pressure_margin_um"] += 1
            g.mutation(
                "pressure_" + key,
                code,
                lambda: g.window.drilling(deck, c, objects, spec, True),
                actual,
            )
    for label, field in [
        ("wrong_function", "E_SITE_FUNCTION"),
        ("unknown_pin", "E_UNUSED_BIND"),
        ("unwired_role", "E_ROLE_CONNECTION"),
        ("displaced_body", "E_CARD_ORIGIN" if "edge_regions" in model else "E_SCOPE_BODY_OFFSET"),
        ("court_cancellation", "E_COURT"),
    ]:
        attack = deepcopy(d)
        part = next(
            x
            for x in attack["board"]["parts"]
            if x.get("package") and x["package"]["kind"] != "TSM-SV"
            and (src.get("mode") != "usb_uart" or not any(x["package"].get("body_offset") or []))
        )
        land = part["package"]
        if label == "wrong_function":
            land["sites"][0][1] = "WRONG"
        if label == "unknown_pin":
            part["bind"]["NOT_A_PIN"] = attack["board"]["ground"]
        if label == "unwired_role":
            next(z for z in land["sites"] if z[0] in part["bind"])[2] = "unused"
        if label == "displaced_body":
            land["body_offset"] = [20000, 0]
        if label == "court_cancellation":
            land.update(court=-1, tolerance=1)
        g.mutation(
            label,
            field,
            lambda: g.window.package_data(attack, objects, root, src),
            actual,
        )

    def drc(changed, layout):
        return g.window.geometry_drc(changed, layout, model, geometry, limits, spec)

    odd_width_control(d, files, root, drc)
    routed = set(objects["holes"]) - objects.get("leads", {}).keys() - objects.get("fixed", {}).keys()
    if not routed:
        check(objects.get("leads"), "E_MISSING_LEAD")
        key = f"PTH_L1-L{len(d['board']['copper'])}.drl"
        record = re.search(rb"(?m)^X[0-9.]+Y[0-9.]+\r?\n", files[key])[0]
        for case, replacement in (("missing_lead", b""), ("extra_drill", b"X0.001Y0.001\n"+record)):
            altered = dict(files)
            altered[key] = files[key].replace(record, replacement, 1)
            altered["manifest.json"] = rb.encode(rb.digests(altered))
            g.mutation(case, "E_DRILL_CAM", lambda: topology(d, altered, root), actual)
    else:
        loc = next(a for a in objects["holes"] if a in routed)
        hole, net = objects["holes"][loc]

        def shift(at):
            holes = dict(objects["holes"])
            del holes[loc]
            holes[at] = (dict(hole, at=list(at)), net)
            return dict(objects, holes=holes)

        g.mutation(
            "antipad_at_edge",
            "E_ANTI_EDGE",
            lambda: drc(d, shift((hole["anti"] // 2 + 449, loc[1]))),
            actual,
        )
        pad = next(m for m in model["masks"].values() if m[4] not in objects["holes"])
        g.mutation("via_land_in_mask", "E_VIA_MASK", lambda: drc(d, shift(pad[4])), actual)
    fake = deepcopy(d)
    contact = fake["contacts"][0]
    contact.update(layer=len(d["board"]["copper"]), at=d["board"]["parts"][0]["at"])
    g.mutation(
        "probe_under_body", "E_PROBE_PROJECTION", lambda: drc(fake, objects), actual
    )
    if d["board"]["planes"]:
        shadow = dict(objects["holes"])
        for loc, (hole, net) in tuple(shadow.items()):
            shadow[loc] = (
                dict(
                    hole,
                    anti=min(2 * min(x, s - x) for x, s in zip(loc, d["board"]["size"]))
                    - 900,
                ),
                net,
            )
        g.mutation(
            "antipad_merge",
            "E_PLANE_WEB",
            lambda: drc(d, dict(objects, holes=shadow)),
            actual,
        )
    test_rail = deepcopy(d)
    extra = next(
        (
            row
            for p in test_rail["board"]["parts"]
            for row in p["package"]["sites"]
            if p["bind"].get(row[0]) not in test_rail["board"]["probes"]
            and row[0] in p["bind"]
        ),
        None,
    )
    if extra is not None:
        extra[2] = "source"
        g.mutation(
            "unprobed_source",
            "E_POWER_ACCESS",
            lambda: g.window.fixtures(test_rail, objects, model, masks, prints, spec),
            actual,
        )
    false_tip = deepcopy(d)
    false_tip["contacts"][0]["margin_um"] += 1
    g.mutation(
        "inflated_margin",
        "E_CONTACT_MARGIN",
        lambda: g.window.fixtures(false_tip, objects, model, masks, prints, spec),
        actual,
    )
    wrong_width = deepcopy(d)
    unassigned = next(
        r
        for r in wrong_width["routes"]
        if r["lines"] and r["net"] not in d["board"]["rules"].get("width_um", {})
    )
    unassigned["width_um"] = {"0": d["board"]["line"]}
    g.mutation(
        "undeclared_local_width",
        "E_LOCAL_WIDTH",
        lambda: g.window.geometry_drc(
            wrong_width, objects, model, geometry, limits, spec
        ),
        actual,
    )
    changed = deepcopy(src)
    moved = bool(identity.get("parent") and src.get("mixed_cases"))
    direct = moved or src.get("mode") == "usb_uart" or src.get("source", {}).get("op") == "module_assembly"
    rules = (changed if direct else changed["solution"])["board"]["rules"]
    if rules.get("near"):
        rules["near"][0][2] += 1
    else:
        rules["edge_um"] = rules.get("edge_um", 300) + 1
    structural = g.inspect(d, files, changed, identity, pkg, False, root)
    check(
        structural["geometry_drc"]["status"] == "FAIL"
        and structural["geometry_drc"]["failures"][0].startswith(
            "E_EDIT_DECK" if moved else "E_SOURCE_DECK"
        ),
        "E_STALE_GATE",
    )
    actual["stale_rules"] = structural["geometry_drc"]["failures"][0]
    for name in ("hole_gap", "mask_bridge"):
        cfg = deepcopy(spec)
        cfg["policy"][name] -= 1
        changes = dict(files)
        changes["process.json"] = rb.encode(cfg)
        changes["manifest.json"] = rb.encode(rb.digests(changes))
        g.mutation(
            "weaker_" + name, "E_POLICY", lambda: g.cam(d, changes, src, root, objects), actual
        )
    if "drawing" in data["checks"]["M10"] and not data["checks"]["M10"]["failures"]:
        artwork = (pkg / "assembly.svg").read_bytes()
        idx = rb.read((pkg / "assembly.json").read_bytes())
        if model.get("panel"):
            other = deepcopy(idx)
            mate = next(x for x in other["parts"] if x["id"] == model["panel"]["ref"])
            mate["pins"][0]["post_um"] = mate["pins"][0]["at"]
            g.mutation("invented_mating_post", "E_LEGEND_EXTRA",
                       lambda: g.decode_legend(d, model, artwork, other), actual)
        header = next(x for x in idx["parts"] if x["header"]
                      and x["id"] != model.get("panel", {}).get("ref"))
        if header["pins"][0]["id"] in model.get("leads", {}).values():
            header["header"] = False
            label, reason = "missing_lead_header", "E_LEGEND_ROLE"
        else:
            header["pins"][0].pop("post_um")
            label, reason = "missing_header_post", "E_LEGEND_POST"
        g.mutation(
            label,
            reason,
            lambda: g.decode_legend(d, model, artwork, idx),
            actual,
        )
    for label, field, value in [
        ("undersized_trace", "min_trace_um", d["board"]["line"] - 1),
        ("undersized_clearance", "min_copper_um", d["board"]["gap"] - 1),
        ("insufficient_edge", "min_edge_um", 100),
    ]:
        bad = dict(geometry)
        bad[field] = value
        g.mutation(
            label,
            "E_GEOMETRY",
            lambda: g.window.geometry_drc(
                d, objects, model, bad, limits, rb.read(files["process.json"])
            ),
            actual,
        )
    if "escape_window" in src:
        for label, key, bad in [
            ("wrong_profile", "profile", "scored"),
            ("wrong_corridor", "single_trace_max_gap_um", src["escape_window"]["single_trace_max_gap_um"] + 1),
            ("different_clearance", "adopted_gap_um", d["board"]["gap"] - 1),
        ]:
            changed = dict(src, escape_window={**src["escape_window"], key: bad})
            g.mutation(label, "E_ESCAPE", lambda: g.window.declaration(d, changed, root), actual)
        # The geometry is reviewed even when the metadata purports to be intact.
        deck = dict(d, board=dict(d["board"], gap=d["board"]["gap"] - 1))
        g.mutation("gap_laundering", "E_ESCAPE",
                   lambda: g.window.declaration(deck, src, root), actual)
    b = d["board"]
    if len(b["copper"]) == 2 and "laminate" in src:
        for field, value, reason in (
            ("through_opening_um", None, "UNSUPPORTED_TENTED_VIA"),
            ("pth_file_diameter", "tool", "PTH_NEEDS_FINISHED_DIAMETER"),
            ("pth_file_diameter", "finished", "VIA_NEEDS_TOOL_DIAMETER"),
        ):
            if reason.startswith("PTH_") and not objects.get("leads"):
                continue
            if not reason.startswith("PTH_") and not any(r["vias"] for r in d["routes"]):
                continue
            bad = deepcopy(d)
            if value is None:
                bad["board"]["rules"].pop(field)
            else:
                bad["board"]["rules"][field] = value
            rejected = g.window.margins(
                bad, src, dict(**geometry, **limits), stats, masks, prints, root, package=pkg
            )
            check(reason in rejected["failures"], "E_SURFACE_CONTROL")
            actual["surface_" + reason] = reason
    if len(b["copper"]) == 8 and rb.through_opening(b) is not None:
        # A genuine source for one rule cannot certify unrelated process limits.
        profile = data["checks"]["M09"]["profile"]
        if profile and profile["stock"]["vendor"] in g.window.OPEN_BOOKS:
            vendor = profile["stock"]["vendor"]
            reference = rb.reference(Path(root) / "library/bga-process" / g.window.OPEN_BOOKS[vendor])
            policy = rb.reference(Path(root) / "library/hdi/parts23.json")[b["process"]]
            ref = dict(reference["sources"]["basic" if vendor == g.window.BASIC else "via_mask"],
                       entry=profile["stock"]["entry"],
                       through_um=b["through_um"])
            tool, finished, _ = b["through_um"]
            if vendor == g.window.BASIC:
                centre = next(c[4] for c in model["shaped"].values() if c[1] == "round")
                trial = dict(objects, holes={**objects["holes"], centre: next(iter(objects["holes"].values()))})
                intruder = dict(geometry["ball_geometry"],
                                barrel_outside_ball_centres_um=g.window.perimeter_margin(model, trial))
                bad = dict(geometry, ball_geometry=intruder)
                g.mutation("extra_barrel_inside_field", "E_PERIMETER",
                           lambda: g.window.margins(d, src, dict(**bad, **limits), stats, masks, prints,
                                                   root, package=pkg), actual)
            for key, value in {"residual_inner_pct_min": 0, "hole_xy_um": 10,
                               "drill_diameter_tolerance_um": 10, "plating_um": (tool - finished) / 2,
                               "guaranteed_finished_min_um": finished, "mask_registration_um": 10}.items():
                bad = deepcopy(profile)
                bad["stock" if key == "residual_inner_pct_min" else "supplier"][key] = value
                bad["supplier"]["window_sources"] = {key: ref}
                g.mutation("unrelated_source_" + key, "E_UNSUPPORTED_GUARANTEE",
                           lambda: g.window.open_via_margins(
                               b, bad, dict(**geometry, **limits), stats, policy,
                               dict(tent_um=0), dict(tent_um=0), []), actual)
    heavy = len(d["board"]["copper"]) == 6 and "stock" in src
    if heavy:
        heavy_controls(d, src, dict(**geometry, **limits), stats, masks, prints, root, pkg, actual)
    if "laminate" in src or heavy:
        altered = dict(geometry, hole_gap_um=100.0)
        process = g.window.margins(
            d, src, dict(**altered, **limits), stats, masks, prints, root, package=pkg
        )
        check("drill_pair_um" in process["failures"], "E_WINDOW_THRESHOLD")
        actual["holes_too_close"] = "drill_pair_um"
    if parent is not None:
        check(package(base)[2] == parent, "E_PARENT_CHANGED")
        g.mutation(
            "unbound_edit", "E_PACKAGE", lambda: package(pkg), actual
        )
        g.mutation(
            "wrong_parent", "E_EDIT_PARENT",
            lambda: package(pkg, parent=dict(parent, revision=receipt["revision"])), actual,
        )
    return dict(
        identity=identity,
        geometry=data["geometry_drc"],
        l2=proof,
        additional_controls=actual,
        slit_projection_um=projection_controls(),
        cam_subset_controls=cam_subset_controls(d, files, root),
        assembly_and_fab_controls=data["rejected"],
        checks={k: v["status"] for k, v in data["checks"].items()},
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("packages", nargs="+", type=Path)
    cli.add_argument("--root", type=Path, default=Path("."))
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--base", type=Path, help="Original project package for physical edits")
    opt = cli.parse_args()
    inputs = opt.packages + ([opt.base] if opt.base is not None else [])
    check(
        not any(opt.out.resolve().is_relative_to(p.resolve()) for p in inputs),
        "E_OUTPUT",
    )
    tests = [run(p, opt.root, base=opt.base) for p in opt.packages]
    save(opt.out, tests)
    for x in tests:
        print(x["identity"]["revision"][:12], x["checks"])
