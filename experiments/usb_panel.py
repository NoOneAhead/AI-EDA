"""Independent component evidence for prewired Type-C sink assemblies.

The mating accessory is mandatory but has no pick-and-place coordinate.
Only PCB geometry is measured in the two signal views.
"""
from pathlib import Path
from copy import deepcopy

import readback_034 as rb


def check(condition, reason):
    if not condition:
        raise ValueError("USB attachment " + reason)


def sink(book):
    app = book["interfaces"]
    return app.get("panel", app["usbc_sink"])


def catalog(root, mpn):
    path = Path(root) / "library/usb_parts/cabled.json"
    data = rb.reference(path)
    check(data["schema"] == "UsbCabledPorts/1" and data["units"] == "um"
          and data["axes"] == "top_view_x_right_y_up", "schema")
    cards = [c for c in data["interfaces"]["mounts"] if c["mpn"] == mpn]
    check(len(cards) == 1 and mpn in data["parts"], "unique mate")
    cable, part = cards[0], data["parts"][mpn]
    # JST PH SMT side entry pp.2,4 (component side, +Y up). The 1.6 mm
    # between the end contact and the hold-down is to its INNER edge.
    check(mpn == "S6B-PH-SM4-TB(LF)(SN)" and cable["accessory"] == "Adafruit 6153"
          and cable["housing"] == "PHR-6" and cable["length_mm"] == 175
          and cable["origin"] == "panel" and cable["accessory_count"] == 1
          and cable["kind"] == "usb2_type_c_sink", "unreviewed cable or connector")
    circuit = [[-5000 + 2000*i, (9000+5500)//2-200-3000, 1000, 9000-5500] for i in range(6)]
    anchors = [[sign*(5000 + 1600 + 1500//2), 3400//2-200-3000, 1500, 3400] for sign in (-1, 1)]
    check(part["source"] == "https://www.jst.com/wp-content/uploads/2025/06/ePH.pdf"
          and part["source_sha256"] == "5878e549f54c42a0d544d26fa75a666ad6f0f9486aaf4b4f44f1279cead9e524"
          and part["origin"] == "center" and not part["npth_um"] and not part.get("pth_um")
          and part["pads_um"] == circuit + anchors and part["mask_clearance_um"] == 50
          and part["body_um"] == [15900, 6000] and part["height_um"] == 5500
          and part["limits"]["connector_voltage_v"] == 100
          and part["limits"]["vbus_collective_a"] == 2 and "AWG 24" in part["limits"]["condition"]
          and part["limits"]["temperature_c"] == [-25, 85]
          and part["pins"] == ["1", "2", "3", "4", "5", "6", "MP1", "MP2"]
          and part["parameters"] == dict(positions=6, pitch_um=2000, entry="side", board_um=[800, 1600],
                                          mouth_axis=[0,-1], mated_depth_um=9600, mating_width_um=13800,
                                          layout_tolerance_um=50),
          "header drawing or rating")
    # With crimp windows visible and wires up, circuit 1 is on the left.
    # A5/B5 are individually terminated in the panel assembly.
    colors = dict(black="GND", blue="DP", white="DM", yellow="CC2", green="CC1", red="VBUS")
    check(cable["source"] == "https://www.adafruit.com/product/6153"
          and cable["source_sha256"] == "49f5383b0d9dc19c51a28eeb7ad148600770900d1f71f72ef24cde7b9b23cfad"
          and cable["drawing"] == "https://cdn-shop.adafruit.com/product-files/6153/6153+datasheet.png"
          and cable["drawing_sha256"] == "0e7a268298139e598ce6fcf9c42fc079881a861bf4fa77c218f7b2bfe5c6ae0e"
          and cable["wire_order"] == list(colors)
          and part["functions"] == [*colors.values(), "HOLD", "HOLD"]
          and part["roles"] == ["ground", "io", "io", "nc", "nc", "source(5V)", "nc", "nc"]
          and cable["primary"] == ["A6", "A7", "A5"] and cable["reverse"] == ["B6", "B7", "B5"]
          and cable["rd_ohm"] == [5100, 5100]
          and all(cable[key+"_pins"] == expected for key, expected in
                  dict(ground=[1], dp=[2], dm=[3], vbus=[6], cc=[5, 4], open=[4, 5, 7, 8]).items()),
          "wire order, CC or polarity")
    return part, cable, rb.sha(path.read_bytes())


def augment(book, d, source, root):
    """Merge into a fresh in-memory book only when the physical header agrees."""
    e, b = source["electrical"], d["board"]
    c = e.get("attachment")
    marked = [p for p in b["parts"] if "accessory_catalog" in p["package"]["source"]]
    if c is None:
        check(not marked and "required_cable" not in d
              and e["connector"] in book["parts"], "missing cable")
        return None
    mpn = e["connector"]
    card, nominal, key = catalog(root, mpn)
    candidates = [p for p in b["parts"] if p["mpn"] == mpn]
    check(len(marked) == 1 and marked == candidates and mpn not in book["parts"], "header count")
    p, = marked
    ref = p["id"]
    rb.check(set(p["bind"]) <= {site[0] for site in p["package"]["sites"]}, "E_UNUSED_BIND", ref)
    check(c == dict(nominal, catalog_sha256=key)
          and p["package"]["source"]["accessory_catalog"] == key and not p["bottom"]
          and p["bind"] == {"1":"GND", "2":"DP", "3":"DM", "6":"VBUS"}
          and d.get("required_cable") == dict(c, reference="W1", mates=ref, connected=p["bind"])
          and e["receptacle"]["window"] == "cabled-smt/1" and e["topology"] == "bus_ldo_io",
          "source, mounting or connection")
    stock = source["laminate"]
    t = stock["nominal_board_um"]
    pct = stock["board_tolerance_pct"]
    check(0 < pct <= 25 and 80000 <= (100-pct)*t and t*(100+pct) <= 160000
          and t*(100-pct) <= 100*(sum(b["copper"])+sum(b["dielectric"])) <= t*(100+pct),
          "board thickness including tolerance")
    book["parts"][mpn] = card
    book["interfaces"]["panel"] = c
    return dict(component=mpn, mates=ref, accessory=c["accessory"], catalog_sha256=key,
                drawing_sha256=c["drawing_sha256"], nominal_rd_ohm=c["rd_ohm"], placement=False,
                cable_continuity="UNKNOWN", rd_tolerance="UNKNOWN", end_to_end_SI="UNKNOWN")


def package(pkg, d, sheet, report):
    path = Path(pkg) / "BOM-accessories.csv"
    if report is None:
        check("required_cable" not in sheet and not path.exists(), "unexpected accessory")
        return
    line = f"W1,{report['accessory']},1,{report['mates']}\n"
    check(sheet.get("required_cable") == d["required_cable"] and path.is_file()
          and path.read_bytes() == ("ref,part,quantity,mates\n"+line).encode()
          and "W1" not in d["schematic"]["bom"], "schematic or accessory BOM")


def negatives(book, d, src, root):
    rows = []
    for label, field, value in (("reverse_pair", "reverse", ["B7","B6","B5"]),
                                ("duplicate_cc", "cc_pins", [4, 4]),
                                ("wrong_rd", "rd_ohm", [5100, 10000]),
                                ("missing_assembly", "accessory_count", 0),
                                ("missing_cable", None, None)):
        altered = deepcopy(src["electrical"])
        if field:
            altered["attachment"][field] = value
        else:
            del altered["attachment"]
        try:
            augment(deepcopy(book), d, dict(src, electrical=altered), root)
        except ValueError:
            rows.append(label)
            continue
        raise ValueError("accepted " + label)
    return rows

def rating(w, spec):
    # A nominal USB service description is not a maximum cable rating.
    lo, hi = spec["vbus_v"]
    check(lo <= 5 <= hi and w["kind"] == "usb2_type_c_sink", "USB supply")
    return dict(mpn=w["accessory"], mates=w["mates"], placement=False,
                source=w["source"], source_sha256=w["source_sha256"], locator=w["locator"],
                drawing=w["drawing"], drawing_sha256=w["drawing_sha256"],
                limits=dict(nominal_service_v=5, rd_ohm=w["rd_ohm"]),
                applied=dict(vbus_v=[lo, hi], max_ma=spec["max_ma"]),
                margins={}, pressure={}, violations=[], status="UNKNOWN",
                requires="Cable voltage range, contact current at temperature, wire gauge, "
                         "continuity, Rd tolerances, strain relief, shield, ESD and end-to-end SI.")


def reopen(d, books, exe=None):
    """A physical header is incomplete on its own. Challenge both review paths."""
    from common_024 import run

    result = {}
    for tag, error in (("deleted", "E_USB cable missing"),
                       ("swapped", "E_HDI cable differs from source"),
                       ("short_cc", "E_HDI cable pin assignment"),
                       ("reversed_pair", "E_HDI cable pin assignment"),
                       ("wrong_mate", "E_HDI invalid USB accessory")):
        x = deepcopy(d)
        w = x["required_cable"]
        if tag == "deleted":
            del x["required_cable"]
        elif tag == "swapped":
            order = w["wire_order"]
            order[1], order[2] = order[2], order[1]
        elif tag == "wrong_mate":
            w["mates"] = "missing"
        else:
            pins = w["connected"]
            if tag == "short_cc":
                pins[str(w["cc_pins"][0])] = "GND"
            else:
                a, b = (str(w[k][0]) for k in ("dp_pins", "dm_pins"))
                pins[a], pins[b] = pins[b], pins[a]
            # Forge the board and accessory together, preserving their equality.
            header = next(p for p in x["board"]["parts"] if p["id"] == w["mates"])
            header["bind"] = deepcopy(pins)
        result[tag] = {}
        for op, args in (("schematic_review", dict(books=books)), ("fabrication_review", {})):
            if exe is not None:
                response = run(dict(op=op, design=x, **args), strict=False, exe=exe)
                check(response.get("status") == "error" and response.get("error") == error,
                      "reopen " + tag + " " + op + " " + str(response)[:180])
            result[tag][op] = error
    return result


def side_entry(d, part, card, source, root):
    """Reconstruct mating direction from the land row and signed package transform."""
    from carrier_physical_061 import canonical
    from carrier_window_061 import declaration
    from shapely.geometry import box

    b, e, ref = d["board"], source["electrical"], part["id"]
    x, y = part["at"]
    w, h = card["body_um"]
    params, pkg = card["parameters"], part["package"]
    t = declaration(d, source, root)["stock"]
    expected = dict(window="cabled-smt/1", book_sha256=e["book_sha256"],
                    assembly_sha256=canonical([ref, part["mpn"], part["bind"], pkg, []]),
                    mask_min_um=50, web_min_um=100, stock_verified=False, qualified=False)
    rb.check(canonical(e["receptacle"]) == canonical(expected), "E_PORT_BIND")
    rb.check(pkg["body"] == [w,h] and pkg["height"] == card["height_um"]
             and not part["bottom"] and not b.get("mounts") and not b.get("overhang")
             and not b["npth"] and not pkg.get("body_offset")
             and not any(land.get("pth_um") for land in pkg["lands"].values()),
             "E_PANEL_ASSEMBLY")
    # X right, Y up. Local -Y points through the open mouth. No reflection.
    turns = part["rot"]
    outward = {0:"top", 90:"right", 180:"bottom", 270:"left"}[turns]
    dist = {"top":y, "right":b["size"][0]-x, "bottom":b["size"][1]-y, "left":x}[outward]
    rb.check([outward,dist,turns] in b["rules"]["edge"][ref] and dist >= h//2
             and params["mouth_axis"] == [0,-1], "E_PANEL_DIRECTION")
    # Side insertion occupies a straight prism, including off-board travel.
    # Extend the keepout through the board edge. This is also fed to M11.
    depth = params["mated_depth_um"]
    width = params["mating_width_um"]
    rb.check(width <= w and depth >= h and params["entry"] == "side", "E_PANEL_BODY")
    def world(dx,dy):
        return rb.pose((x,y,1,turns),dx,dy)[0]
    a, z = world(-width//2, h//2-depth), world(width//2, -h//2)
    box2 = box(*a, *z)
    rb.check(dist < depth-h//2 and box2.area == width*(depth-h), "E_PANEL_MOUTH")
    nominal, pct = t["nominal_board_um"], t["board_tolerance_pct"]
    cable = d["required_cable"]
    return dict(ref=ref, mates=ref, mpn=part["mpn"], source=card["source"], source_sha256=card["source_sha256"],
                catalog_sha256=cable["catalog_sha256"], accessory=cable["accessory"],
                entry=params["entry"], housing=cable["housing"], edge_rule=outward,
                axis=tuple(a-b for a,b in zip(world(0,-1),part["at"],strict=True)),
                mated_extension_um=depth-h, projection=box2.bounds, mouth_inset_um=dist-h//2,
                assembly_height_um=pkg["height"], pitch_um=params["pitch_um"],
                board_window_um=[nominal*(100-pct)/100, nominal*(100+pct)/100],
                header_board_um=params["board_um"], layout_tolerance_um=params["layout_tolerance_um"],
                external_plug_clearance_verified=False,
                scope="Nominal JST PH plug and header. Keep the straight mating path and cable clear beyond the board. Manufacturing tolerances, external panel, connector retention and incoming assembly unverified.")


def fitted(model):
    from shapely.geometry import box
    w = model["panel"]
    ref = w["ref"]
    keep = box(*w["projection"])
    layer, shell = model["bodies"][ref]
    rb.check(layer == 1 and keep.touches(shell), "E_PANEL_AXIS")
    guard = keep.buffer(model["spans"][ref], join_style="mitre")
    for name, (face, body) in model["bodies"].items():
        if name != ref and face == layer:
            rb.check(guard.disjoint(body.buffer(model["spans"][name], join_style="mitre")),
                     "E_PANEL_INTERFERENCE", name)
    return shell.union(keep)
