"""Independent USB sink document, pin, pad and DC checks. No hardware I/O."""

import argparse
import hashlib
import itertools
import json
import math
import re
import sqlite3
import subprocess
from collections import Counter
from copy import deepcopy
from pathlib import Path

from common_024 import EXE, enc, read, save, sha

BOOK = Path("library/usb_parts/parts.json")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_map(entries):
    obj = dict(entries)
    require(len(obj) == len(entries), "duplicate JSON key")
    return obj


def finite_number(value):
    raise ValueError(f"invalid JSON number {value}")


def rejects(call):
    try:
        call()
    except ValueError as exc:
        return str(exc)
    raise AssertionError("negative control accepted")


def contact_gap(a, b):
    x, y, w, h = a
    u, v, width, t = b
    return math.hypot(
        max(0, abs(x - u) - (w + width) / 2), max(0, abs(y - v) - (h + t) / 2)
    )


def distances(part, rules):
    pads = part["pads_um"]
    minimum = min(contact_gap(a, b) for a, b in itertools.combinations(pads, 2))
    require(minimum > 0, "land overlap")
    clearance = min(
        (
            contact_gap([x, y, 0, 0], p) - d / 2
            for x, y, d in part["npth_um"]
            for p in pads
        ),
        default=None,
    )
    statuses = {}
    for threshold in rules:
        statuses[str(threshold)] = (
            "N/A" if clearance is None else "PASS" if clearance >= threshold else "FAIL"
        )
    return dict(pad_gap_um=minimum, npth_gap_um=clearance, npth_screen_um=statuses)


def preview(part):
    obj = json.loads(
        subprocess.check_output([EXE, "footprint", part["geometry"]], timeout=20)
    )
    require(obj["unit"] == "um" and obj["angle"] == 0, "units or pose")
    for i, (actual, pad) in enumerate(
        zip(obj["pads"], part["pads_um"], strict=True), 1
    ):
        require(
            actual["number"] == i
            and actual["copper"] == [pad]
            and actual["shape"] == "rect"
            and not actual["drill"],
            "native copper preview",
        )


def bus_io(app, part):
    """SSOP-28, FT_001521 v1.8 Tables 3.1-4, 5.2, 8.1. Test and AGND are not load returns."""
    pins = ("TXD DTR_N RTS_N VCCIO RXD RI_N GND NC DSR_N DCD_N CTS_N "
            "CBUS4_SLEEP_N CBUS2_TXDEN CBUS3_PWREN_N DP DM 3V3OUT GND "
            "RESET_N VCC GND CBUS1_RXLED_N CBUS0_TXLED_N NC AGND TEST OSCI OSCO").split()
    roles = ("output output output power_in input input ground_in nc input input input "
             "output output output io io source(3.3V) ground_in input power_in ground_in "
             "output output nc ground_in input input output").split()
    require(app["mpn"] == "FT232RNL-REEL" and app["topology"] == "bus_ldo_io"
            and part["package"] == "SSOP28" and part["origin"] == "center"
            and part["pins"] == list(map(str, range(1, 29)))
            and part["functions"] == pins and part["roles"] == roles
            and not any(k in part for k in ("ep", "composite", "pth_um")) and not part["npth_um"]
            and part["source"] == app["source"] == "https://ftdichip.com/wp-content/uploads/2026/11/DS_FT232RN.pdf"
            and part["errata_source"] == "https://ftdichip.com/wp-content/uploads/2026/12/TN_183_FT232RN_FT245RN-Errata-Technical-Note.pdf",
            "SSOP controller variant")
    # Component-side coordinates. Lands are engineered from both package envelopes.
    pads = [[sign * 3500, sign * (2*i-13) * 325, 1700, 420]
            for sign in (-1, 1) for i in range(14)]
    require(part["pads_um"] == pads and part["mask_clearance_um"] == 50
            and part["height_um"] == 2000 and part["body_um"] == [8000, 10900]
            and part["land_basis"]["manufacturer_land"] is False
            and part["geometry"] == "lands(" + ",".join(" ".join(map(str, p)) for p in pads) + ")",
            "SSOP lands")
    for key, signal in dict(vbus="VCC", vdd="3V3OUT", vio="VCCIO", reset="RESET_N",
                            txd="TXD", rxd="RXD", dp="DP", dm="DM").items():
        i = app[key + "_pin"]
        require(type(i) is int and pins.index(signal)+1 == i, key + " pin function")
    require(app["reset_mode"] == "open" and app["sense_pin"] is None and app["dc_rail"] == "VDD"
            and not any(k in app for k in ("divider_upper_ohm", "divider_lower_ohm",
                                          "reset_pullup_ohm", "bypass_per_supply")), "SSOP power mode")
    for k, group in dict(ground_pins=[7, 18, 21], analog_ground_pins=[25], tie_ground_pins=[26],
                         internal_pullup_inputs=[6, 9, 10, 11], internal_clock_open=[27, 28],
                         mandatory_nc=[8, 24], default_gpio=[], active_low_inputs=[],
                         unused_outputs=[2, 3, 12, 13, 22, 23]).items():
        require(all(type(i) is int for i in app[k]) and sorted(app[k]) == group, "SSOP " + k)
    require(app["bias"] == [dict(pin=14, net="PWREN", rail="VDD", r_ohm=10000)]
            and len(app["bypass"]) == 3 and
            sorted(bypass_pairs(app)) == [(4, 1e-7), (17, 1e-7), (20, 1e-7), (20, 4.7e-6)],
            "PWREN or local bypass")
    e, p, lim = app["engineering"], part["parameters"], part["limits"]
    require(set(e) == set("clock nominal_baud required_silicon factory_eeprom uart_power_export "
                          "hardware_flow_control external_series_ohm vbus_screen_v emi_guide "
                          "emi_locator assumptions".split())
            and e["vbus_screen_v"] == [4.75, 5.25] and type(e["nominal_baud"]) is int,
            "unregistered bridge operating conditions")
    require(e["clock"] == "internal" and e["required_silicon"] == "C" and e["factory_eeprom"] is True
            and e["hardware_flow_control"] is e["uart_power_export"] is False
            and e["external_series_ohm"] == 0 and p["active_max_a"] is None
            and p["normal_typ_a"] == .007 and p["suspend_typ_a"] == .000070
            and p["descriptor_bus_ma"] == 90 and p["usb_full_speed_mbps"] == 12
            and "baud_typ_a" not in p and "usb_pullup_typ_a" not in p
            and lim["vregin_v"] == [3.3, 5.25] and lim["vio_v"] == [1.8, 5.25]
            and lim["vdd_regulated_v"] == [3, 3.6] and lim["ambient_c"] == [-40, 85]
            and lim["usb_suspend_a"] == [.00005, .0001] and lim["baud"] == [183, 3000000]
            and lim["standard_io"] == dict(vio_test_v=3.3, voh_min_v=2.2, source_a=.001,
                                            vol_max_v=.5, sink_a=.002, trip_v=[1, 1.5], hysteresis_v=[.02, .03]),
            "unsupported mode or current bound")


def bypass_pairs(profile):
    if profile.get("topology") == "bus_ldo_io":
        return [(x["pin"], c) for x in profile["bypass"] for c in x["c_f"]]
    p = profile["bypass_per_supply"]
    return list(itertools.product(p["pins"], p["c_f"]))


def inspect_book(book, native=True):
    parts, interfaces = book["parts"], book["interfaces"]
    require(book["schema"] == "UsbParts/1" and book["units"] == "um", "schema")
    require(book["axes"] == "top_view_x_right_y_up", "axes")
    rules = book["npth_screen"]
    distances_um = [
        rules[k]
        for k in ("standard_screen_um", "normal_npth_gap_um", "minimum_npth_gap_um")
    ]
    require(distances_um == [250, 200, 150] and rules["outer_only"], "rule scope")
    checks = {}
    for name, d in parts.items():
        require(
            d["source"].startswith("https://") and d["locator"] and d["scope"], name
        )
        require(
            len(d["pins"])
            == len(set(d["pins"]))
            == len(d["functions"])
            == len(d["roles"])
            == len(d["pads_um"]),
            name,
        )
        if native:
            preview(d)
        checks[name] = distances(d, distances_um)
    inspect_receptacles(parts, interfaces["usbc_sink"])
    dual, vbus = interfaces["data_esd"], interfaces["vbus_esd"]
    require(dual["io_pins"] == [1, 2] and dual["ground_pin"] == 3
            and vbus["io_pin"] == 1 and vbus["ground_pin"] == 2,
            "TVS pin declarations")
    adapters = [d["mpn"] for k, d in interfaces.items() if k.startswith("usb_uart")]
    require(len(adapters) == len(set(adapters)), "duplicate bridge profile")
    return _check_bridge_and_passives(parts, interfaces, checks)


def inspect_receptacles(parts, sink):
    require(
        sink["cc_pins"] == [4, 10] and sink["cc_rd_ohm"] == 5100 and sink["separate"]
        and sink["vbus_pins"] == [2, 11] and sink["ground_pins"] == [1, 12, 13, 14, 15, 16]
        and sink["dp_pins"] == [6, 8] and sink["dm_pins"] == [5, 7] and sink["open_pins"] == [3, 9],
        "sink role",
    )
    for pn in [sink["mpn"], *sink["alternatives"]]:
        d = parts[pn]
        require(
            d["functions"]
            == "GND VBUS SBU2 CC1 DM DP DM DP SBU1 CC2 VBUS GND SHELL SHELL SHELL SHELL".split(),
            "reversible connector",
        )
        require(
            d["pins"][:12]
            == "A1+B12 A4+B9 B8 A5 B7 A6 A7 B6 A8 B5 B4+A9 B1+A12".split(),
            "contact grouping",
        )
        xs = [-3200, -2400, -1750, -1250, -750, -250]
        if pn == "USB4110-GF-A":
            require(d["npth_um"] == [[-2890, 6280, 650], [2890, 6280, 650]], "GCT pegs")
            w, offset, x, anchors = 300, 6780, 5110, [(2850, 2000), (6780, 2000)]
            shell_w = 2180
        elif pn == "126-221-160018-H8G":
            require(
                not d["npth_um"] and d["parameters"]["pcb_thickness_um"] == 800,
                "BBJ mounting",
            )
            w, offset, x, anchors = 350, 6100, 4925, [(2100, 1700), (6100, 1300)]
            shell_w = 1750
        elif pn == "USB4216-03-A":
            # USB4216 A2, sheet 1 (component side). Reconstruct dimension chains.
            lim = d["limits"]
            require(
                sink.get("project_window") == "top-smt/1"
                and d["npth_um"] == [[-3000, 5400, 650], [3000, 5400, 650]]
                and d["parameters"]["locating_posts"] == 2
                and "pcb_thickness_um" not in d["parameters"]
                and d["body_um"] == [11140 + 200, 6500 + 250]
                and d["height_um"] == 3160 + 250
                and d["origin"] == "pcb_edge_center" and not d.get("pth_um")
                and d["pins"][12:] == ["SH1", "SH2", "SH3", "SH4"]
                and d["roles"] == parts[sink["mpn"]]["roles"]
                and d["mask_clearance_um"] == 50
                and d["source"] == "https://gct.co/files/drawings/usb4216.pdf"
                and d["source_sha256"] == "af4ebb92b1027c31a55977f4a2b5fa0bdecbb633a31e294a52691f1c7fcff96f"
                and d["rating_source"] == "https://gct.co/files/specs/usb4216-spec.pdf"
                and d["rating_sha256"] == "245ebe1a8697528f5ec9e27d5c78af9af10d6fe40140c5d0a294528784c35526"
                and lim["vbus_collective_a"] == lim["connector_rated_a"] == 5
                and lim["connector_voltage_v"] == 48 and lim["ambient_c"] == [-25, 85],
                "USB4216 drawing and group ratings",
            )
            w, offset, x = 300, 2100 + 4000, 10190 // 2
            anchors = [(2100, 1500), (2100 + 3925, 1250)]
            shell_w = 1550
        else:
            raise ValueError("unreviewed connector")
        require(len(d["pads_um"]) == 16, "connector site count")
        for i, pad in enumerate(d["pads_um"][:12]):
            xi = xs[i] if i < 6 else -xs[11 - i]
            require(
                pad == [xi, offset + 575, w + (300 if abs(xi) > 1750 else 0), 1150],
                "contact pad",
            )
        require(
            d["pads_um"][12:]
            == [[dx, y, shell_w, h] for y, h in anchors for dx in (-x, x)],
            "shell",
        )


def _check_bridge_and_passives(parts, interfaces, checks):
    profiles = [
        (
            "usb_uart",
            24,
            1950,
            850,
            2550,
            250,
            900,
            1200,
            "RI_CLK GND DP DM VIO VDD VREGIN VBUS_SENSE RESET_N NC GPIO3_WAKEUP GPIO2_RS485 GPIO1_RXT GPIO0_TXT SUSPEND_N NC SUSPEND CTS_N RTS_N RXD TXD DSR_N DTR_N DCD_N GND",
        ),
        (
            "usb_uart_28",
            28,
            2400,
            950,
            3350,
            350,
            1200,
            1500,
            "DCD_N RI_CLK GND DP DM VDD VREGIN VBUS_SENSE RESET_N NC SUSPEND_N SUSPEND CHREN CHR1 CHR0 GPIO3_WAKEUP GPIO2_RS485 GPIO1_RXT GPIO0_TXT GPIO6 GPIO5 GPIO4 CTS_N RTS_N RXD TXD DSR_N DTR_N GND",
        ),
    ]
    for key, n, c, length, exposed, cut, opening, step, functions in profiles:
        app = interfaces[key]
        name = app["mpn"]
        require(name == f"CP2102N-A02-GQFN{n}", "package selection")
        cp = parts[name]
        pins = functions.split()
        require(cp["functions"] == pins, "QFN pinout")
        require(
            cp["pins"] == [str(i) for i in range(1, n + 1)] + ["EP"], "QFN numbering"
        )
        for field, pin in (
            ("rxd_pin", "RXD"),
            ("txd_pin", "TXD"),
            ("dp_pin", "DP"),
            ("dm_pin", "DM"),
            ("sense_pin", "VBUS_SENSE"),
            ("reset_pin", "RESET_N"),
            ("vdd_pin", "VDD"),
            ("vbus_pin", "VREGIN"),
            ("vio_pin", "VIO"),
        ):
            require(app[field] == (pins.index(pin) + 1 if pin in pins else None), field)
        for field, signals in [
            ("ground_pins", ["GND"]),
            ("mandatory_nc", ["NC"]),
            ("default_gpio", [x for x in pins if x.startswith("GPIO")]),
            (
                "unused_outputs",
                ["SUSPEND_N", "SUSPEND", "CHREN", "CHR1", "CHR0", "RTS_N", "DTR_N"],
            ),
            ("active_low_inputs", ["RI_CLK", "CTS_N", "DSR_N", "DCD_N"]),
        ]:
            require(
                sorted(app[field])
                == [i for i, f in enumerate(pins, 1) if f in signals],
                field,
            )
        require(
            app["bypass_per_supply"]
            == dict(pins=[5, 6, 7] if n == 24 else [6, 7], c_f=[4.7e-6, 1e-7]),
            "decoupling",
        )
        for i, (x, y, w, h) in enumerate(cp["pads_um"][:n]):
            side, t = divmod(i, n // 4)
            k = (n // 4 - 1) * 250 - t * 500
            require((x, y) == [(-c, k), (-k, -c), (c, -k), (k, c)][side], "QFN side")
            require(
                (w, h) == ((300, length) if side % 2 else (length, 300)), "QFN pad size"
            )
        ep = cp["ep"]
        require(
            cp["pads_um"][n] == [0, 0, exposed, exposed]
            and ep["chamfer_um"] == cut
            and ep["pin"] == n + 1,
            "EP",
        )
        require(
            ep["mask_clearance_min_um"] == 60
            and ep["paste_square_um"] == opening
            and ep["paste_pitch_um"] == step,
            "mask/stencil",
        )
        require(cp["parameters"]["active_max_a"] is None, "promoted typical current")
        masks = [[x, y, w + 120, h + 120] for x, y, w, h in cp["pads_um"]]
        web = min(contact_gap(a, b) for a, b in itertools.combinations(masks, 2))
        checks[name].update(mask_web_um=web, ML23_80um="PASS" if web >= 80 else "FAIL")
    for key, app in interfaces.items():
        if key.startswith("usb_uart") and "topology" in app:
            require(key not in ("usb_uart", "usb_uart_28"), "legacy profile changed")
            bus_io(app, parts[app["mpn"]])
            if "data_protection" in app:
                shunt_profile(parts, interfaces, app)
    hdr = parts[interfaces["uart_header"]["mpn"]]
    require(
        hdr["pads_um"]
        == [
            [2540, -1460, 1270, 3430],
            [0, 1460, 1270, 3430],
            [-2540, -1460, 1270, 3430],
        ],
        "TSM SV",
    )
    require(
        parts[interfaces["data_esd"]["mpn"]]["pads_um"]
        == [[-1100, 650, 950, 400], [-1100, -650, 950, 400], [1100, 0, 950, 400]],
        "DCK pad sequence",
    )
    require(
        parts[interfaces["vbus_esd"]["mpn"]]["pads_um"]
        == [[-740, 0, 670, 400], [740, 0, 670, 400]],
        "DYA pad sequence",
    )
    for name, functions, clearance, input_range in (
        ("TPD2E2U06DCKR", ["IO1", "IO2", "GND"], 70, [0, 5.5]),
        ("TPD1E10B06DYAR", ["IO1", "IO2"], 50, [-5.5, 5.5]),
    ):
        device = parts[name]
        require(
            device["functions"] == functions
            and device["mask_clearance_max_um"] == clearance
            and 0 < device["mask_clearance_um"] <= clearance
            and device["limits"]["input_v"] == input_range,
            "ESD variant",
        )
    for name, value, rated, pitch, w, h in (
        ("GRM32ER71H475KA88L", 4.7e-6, 50, 3200, 1200, 2300),
        ("C0805C104K5RACTU", 1e-7, 50, 2050, 1150, 1450),
        ("C2012X7R1E475K125AB", 4.7e-6, 25, 2000, 900, 1200),
    ):
        cap = parts[name]
        require(
            cap["parameters"] == {"c_f": value, "tolerance_pct": 10}
            and cap["limits"]["rated_v"] == rated,
            "capacitor parameters",
        )
        require(
            cap["pads_um"] == [[-pitch // 2, 0, w, h], [pitch // 2, 0, w, h]],
            "capacitor lands",
        )
    # Check order-code arithmetic separately from the historical index.
    with sqlite3.connect(
        "file:library/components/index.sqlite?mode=ro", uri=True
    ) as db:
        for name, d in parts.items():
            if d["maker"] != "Vishay":
                continue
            code = re.fullmatch(r"CRCW0805(\d+)K(\d+)FKEA", name)
            require(code and len(code[1] + code[2]) == 3, "CRCW order code")
            ohms = int(code[1]) * 1000 + int(code[2]) * 10 ** (3 - len(code[2]))
            values = db.execute(
                "SELECT value FROM attr WHERE mpn=? AND key='r_ohm'", (name,)
            ).fetchall()
            require(
                values
                and all(n == ohms for (n,) in values)
                and d["parameters"]["r_ohm"] == ohms,
                "resistor mismatch",
            )
            require(
                d["parameters"]["tolerance_pct"] == 1
                and d["limits"]["rated_w_70c"] == 0.125,
                "resistor rating",
            )
            require(
                d["pads_um"] == [[-975, 0, 950, 1450], [975, 0, 950, 1450]],
                "resistor lands",
            )
    return checks


def dc(book, rails=None, interface="usb_uart"):
    b = book["interfaces"][interface]
    cp = book["parts"][b["mpn"]]
    r = cp["limits"]
    lo, hi = rails or b["engineering"]["vbus_screen_v"]
    require(
        0 < lo <= hi <= r["vregin_v"][1] and lo >= r["vregin_regulated_min_v"], "VREGIN"
    )
    top, bottom = b["divider_upper_ohm"], b["divider_lower_ohm"]
    vmin, vmax = r["vdd_regulated_v"]
    threshold = vmax - r["vih_below_vio_v"]
    # Current into the node at Vih is positive even for worst-case leakage below VIO.
    # Above VIO a different leakage law applies. Do not extrapolate the loaded voltage.
    drive = (
        (lo - threshold) / (top * 1.01)
        - threshold / (bottom * 0.99)
        - r["leak_below_vio_max_a"]
    )
    equivalent = 1 / (1 / (top * 1.01) + 1 / (bottom * 0.99))
    require(drive > 0, "sense high margin")
    require(
        (top, bottom, b["reset_pullup_ohm"]) == (22100, 47500, 1000),
        "divider/reset network",
    )
    require(hi < vmin + r["vbus_abs_above_vio_v"], "VBUS abs powered only")
    require(
        r["ldo_total_a"] == 0.1 and r["regulated_test_a"] == [0.001, 0.1],
        "regulator test condition",
    )
    nominal = cp["parameters"]["baud_typ_a"][str(b["engineering"]["nominal_baud"])]
    pullup = cp["parameters"]["usb_pullup_typ_a"]
    return dict(
        vregin_v=[lo, hi],
        vih_worst_v=threshold,
        sense_drive_at_vih_a=drive,
        below_vio_equivalent_margin_v=equivalent * drive,
        unloaded_nominal_sense_v=5 * bottom / (top + bottom),
        divider_current_max_a=hi / (0.99 * (top + bottom)),
        active_typ_with_usb_pullup_a=nominal + pullup,
        suspend_typ_with_usb_pullup_a=cp["parameters"]["suspend_typ_a"] + pullup,
        guaranteed_active_max_a=None,
        scope="Steady powered threshold only. No startup, externally driven UART, cable, leakage above VIO, regulator stability, current maximum or compliance proof.",
    )


def connected(q, book):
    bom = q["bom"]
    require(
        len(bom) > 0 and all(name in book["parts"] for name in bom.values()),
        "unsupported BOM",
    )
    required = {
        f"{ref}.{pin}"
        for ref, name in bom.items()
        for pin in range(1, len(book["parts"][name]["pins"]) + 1)
    }
    pins = {}
    for net, ids in q["nets"].items():
        require(net and len(ids) >= 2, "empty or singleton net")
        for k in ids:
            require(k not in pins, "multiple net assignments")
            pins[k] = net
    for k in q["nc"]:
        require(k not in pins, "conflicting NC")
        pins[k] = None
    require(required == set(pins), "incomplete or spurious terminals")
    return pins


def shunt_profile(parts, apps, profile):
    """Bind FT full-speed operation, the per-line clamp and the 12 Mbit/s guide."""
    key = profile.get("data_protection")
    require(profile.get("topology") == "bus_ldo_io" and key == "data_esd_single"
            and key in apps, "unsupported USB data protection")
    single, vbus = apps[key], apps["vbus_esd"]
    pins = dict(mpn="TPD1E10B06DYAR", io_pin=1, ground_pin=2)
    require(all(type(d.get(k)) is type(v) and d[k] == v for d in (single,vbus) for k,v in pins.items()),
            "single-channel shunt terminals")
    card = parts[single["mpn"]]
    params = card["parameters"]
    rate = parts[profile["mpn"]]["parameters"]["usb_full_speed_mbps"]
    require(card["package"] == "DYA0002A" and card["roles"] == ["passive","passive"]
            and card["limits"]["input_v"] == [-5.5,5.5] and card["limits"].get("line_max_pf") is None
            and card["source"] == single.get("source") == "https://www.ti.com/lit/ds/symlink/tpd1e10b06.pdf"
            and "SLLSEB1G" in single.get("locator","")
            and single.get("engineering_basis") ==
            "https://www.ftdichip.com/Documents/AppNotes/AN_146_USB_Hardware_Design_Guidelines_for_FTDI_ICs.pdf#page=6"
            and profile["engineering"].get("emi_guide") ==
            "https://ftdichip.com/Support/Documents/AppNotes/AN_146_USB_Hardware_Design_Guidelines_for_FTDI_ICs.pdf",
            "unverified split TVS")
    require(single.get("guide_source") == "https://www.ti.com/lit/an/slvaf82b/slvaf82b.pdf#page=3"
            and "SLVAF82B section 2" in single.get("guide_locator","")
            and rate == single.get("guide_mbps") == 12 and single.get("full_speed_guide_pf") == 20
            and params.get("capacitance_test_v") == 2.5 and params.get("capacitance_test_hz") == 1000000
            and params.get("line_typ_pf") == 12 and params["line_typ_pf"] < single["full_speed_guide_pf"]
            and params.get("line_max_pf") is None,
            "USB full-speed TVS guide or typical capacitance")
    return dict(profile=key, data_channels=2, rate_mbps=rate, line_typ_pf=params["line_typ_pf"],
                test_v=params["capacitance_test_v"], test_hz=params["capacitance_test_hz"],
                full_speed_guide_pf_exclusive=single["full_speed_guide_pf"], guide_source=single["guide_source"],
                engineering_basis=single["engineering_basis"], line_max_pf=None, status="UNKNOWN",
                system_immunity=None, loaded_signal_verified=False,
                scope="Typical TVS capacitance per line. No loaded signal or system ESD guarantee.")


def tvs_pins(names):
    """Signal shunts in DP, DM order, then every distinct clamp return including VBUS."""
    data, supply = names["data_esd"], names["vbus_esd"]
    if "data_esd_dm" in names:
        dm = names["data_esd_dm"]
        require(len({data,dm,supply}) == 3, "reused single-channel shunt")
        return (data+".1", dm+".1"), (data+".2", dm+".2", supply+".2")
    return (data+".1", data+".2"), (data+".3", supply+".2")


def wiring(q, book):
    pins = connected(q, book)
    bom, parts, apps = q["bom"], book["parts"], book["interfaces"]

    def ref(k):
        record = apps[k]
        choices = {record["mpn"], *record.get("alternatives", [])}
        refs = [r for r, m in bom.items() if m in choices]
        require(len(refs) == 1, k + " count")
        return refs[0]

    def wire(r, n):
        return pins[f"{r}.{n}"]

    def tie(r, nums, net):
        require(all(wire(r, i) == net for i in nums), f"{r} terminals {nums}")

    selected = [k for k, app in apps.items() if k.startswith("usb_uart")
                and app["mpn"] in bom.values()]
    require(len(selected) == 1, "unique package contract")
    profile = apps[selected[0]]
    regulated = profile.get("topology") == "bus_ldo_io"
    if regulated:
        bus_io(profile, parts[profile["mpn"]])
    else:
        require(selected[0] in ("usb_uart", "usb_uart_28") and "topology" not in profile,
                "unknown bridge profile")
    panel = apps.get("panel")
    u, j, h = map(ref, (selected[0], "panel" if panel else "usbc_sink", "uart_header"))
    if panel:
        require(regulated and panel["rd_ohm"] == [5100, 5100]
                and panel["cc_pins"] == [5, 4], "harness termination")
        gnd, bus, dm, dp = (wire(j, n) for n in (1, 6, 3, 2))
        cc1 = cc2 = None
    else:
        gnd, bus, cc1, cc2, dm, dp = (wire(j, n) for n in (1, 2, 4, 10, 5, 6))
    vdd, rst, rx, tx = (
        wire(u, profile[k])
        for k in ("vdd_pin", "reset_pin", "rxd_pin", "txd_pin")
    )
    controls = [wire(u, n) for n in profile["active_low_inputs"]]
    roles = [gnd, bus, dm, dp, vdd, rx, tx, *controls]
    if not panel:
        roles.extend([cc1, cc2])
    if regulated:
        tie(u, profile["analog_ground_pins"] + profile["tie_ground_pins"], gnd)
        tie(u, [profile["reset_pin"]] + profile["internal_pullup_inputs"] + profile["internal_clock_open"], None)
        for bias in profile["bias"]:
            require(wire(u, bias["pin"]) == bias["net"], "auxiliary output")
            roles.append(bias["net"])
    else:
        sense = wire(u, profile["sense_pin"])
        roles.extend([sense, rst])
    require(
        None not in roles and len(set(roles)) == len(roles),
        "short or open functional net",
    )
    for target, indices in ([(gnd, [1]), (bus, [6]), (dp, [2]), (dm, [3]), (None, [4,5,7,8])]
                            if panel else [
        (gnd, [1, 12, 13, 14, 15, 16]),
        (bus, [2, 11]),
        (dp, [6, 8]),
        (dm, [5, 7]),
        (None, [3, 9]),
    ]):
        tie(j, indices, target)
    for target, indices in [
        (gnd, profile["ground_pins"]),
        (dp, [profile["dp_pin"]]),
        (dm, [profile["dm_pin"]]),
        (vdd, [n for n in (profile["vio_pin"], profile["vdd_pin"]) if n is not None]),
        (bus, [profile["vbus_pin"]]),
        (
            None,
            profile["mandatory_nc"]
            + profile["unused_outputs"]
            + profile["default_gpio"],
        ),
    ]:
        tie(u, indices, target)
    extra = {}
    if "data_protection" in profile:
        single = apps[shunt_profile(parts, apps, profile)["profile"]]
        # A unique MPN lookup would lose or duplicate two of the three shunts.
        matches = [(wire(r,1), wire(r,2), r) for r,m in bom.items() if m == single["mpn"]]
        require(len(matches) == 3 and {(net,ret) for net,ret,_ in matches} ==
                {(dp,gnd),(dm,gnd),(bus,gnd)}, "single-channel shunt coverage")
        by_net = {net:r for net,_,r in matches}
        e, v = by_net[dp], by_net[bus]
        extra["data_esd_dm"] = by_net[dm]
    else:
        e, v = map(ref, ("data_esd", "vbus_esd"))
        tie(e, [1], dp)
        tie(e, [2], dm)
        tie(e, [3], gnd)
    tie(v, [1], bus)
    tie(v, [2], gnd)
    require([wire(h, n) for n in (1, 2, 3)] == [gnd, tx, rx], "UART pin order")

    def passive(field, n, a, b):
        return (field, n, *sorted([a, b]))

    actual = Counter()
    for r, name in bom.items():
        if r in [u, j, h, e, v, *extra.values()]:
            continue
        p = parts[name]
        key = next((k for k in ("c_f", "r_ohm") if k in p["parameters"]), None)
        require(key and p["roles"] == ["passive", "passive"], "unreviewed add-on")
        a, b = wire(r, 1), wire(r, 2)
        require(a and b and a != b, "passive endpoints")
        value = p["parameters"][key]
        require(p["limits"]["rated_v"] >= 5.25, "working voltage")
        if key == "r_ohm":
            require(
                p["parameters"]["tolerance_pct"] == 1
                and 5.25**2 / (0.99 * value) < p["limits"]["rated_w_70c"],
                "dc rating",
            )
        actual[passive(key, value, a, b)] += 1
    resistors = [] if panel else [(5100, cc1, gnd), (5100, cc2, gnd)]
    if regulated:
        resistors.extend((x["r_ohm"], vdd, wire(u, x["pin"])) for x in profile["bias"])
    else:
        resistors.extend([(22100, bus, sense), (47500, sense, gnd), (1000, vdd, rst)])
    expected = Counter(passive("r_ohm", *t) for t in resistors)
    for control in controls:
        expected[passive("r_ohm", 47500, control, vdd)] += 1
    for supply, value in bypass_pairs(profile):
        expected[passive("c_f", value, wire(u, supply), gnd)] += 1
    require(
        actual == expected,
        f"passive contract missing={expected - actual} extra={actual - expected}",
    )
    return dict(
        interface=selected[0],
        ground=gnd,
        connector=j,
        bridge=u,
        data_esd=e,
        vbus_esd=v,
        uart=h,
        vbus=bus,
        dm=dm,
        dp=dp,
        vdd=vdd,
        **extra,
    )


def rotate(x, y, angle):
    require(angle in (0, 90, 180, 270), "angle")
    for _ in range(angle // 90):
        x, y = -y, x
    return x, y


def deck_check(q, book):
    contract = wiring(q, book)
    pins = connected(q, book)
    b = q["board"]
    physical = {p["id"]: p for p in b["parts"]}
    require(
        len(physical) == len(b["parts"])
        and {k: p["mpn"] for k, p in physical.items()} == q["bom"],
        "deck part set",
    )
    require(b["ground"] == contract["ground"], "ground reference")
    require(b["process"] == "ML23", "unreviewed mask process")
    require(all(n in q["nets"] for n in b.get("planes", {}).values()), "foreign plane")
    thickness = sum(b["copper"]) + sum(b["dielectric"])
    envelopes, issues, mask_gaps = [], [], {}
    edge = None
    for ref, p in physical.items():
        d = book["parts"][p["mpn"]]
        pkg = p["package"]
        require(len(pkg["sites"]) == len(d["pads_um"]), ref + " site count")
        require(pkg["height"] >= d["height_um"], ref + " height")
        require(
            all(a >= b for a, b in zip(pkg["body"], d["body_um"], strict=True)),
            ref + " envelope",
        )
        shift, masks = None, []
        ids, bind, undersize, oversize = set(), {}, [], []
        for label, func, role, pos, group in pkg["sites"]:
            i = int(label) - 1
            require(
                str(i + 1) == label and 0 <= i < len(d["functions"]) and i not in ids,
                ref + " numbering",
            )
            ids.add(i)
            require(func == d["functions"][i], ref + " function " + label)
            net = pins[ref + "." + label]
            if net is None:
                require(role in ("unused", "nc"), ref + " NC role")
            else:
                expected = {
                    "io": "signal",
                    "ground_in": "ground",
                    "ground": "source",
                    "power_in": "power",
                    "source(3.3V)": "source",
                    "source(5V)": "source",
                }
                recorded = d["roles"][i]
                require(
                    role == expected.get(recorded, recorded), ref + " role " + label
                )
                bind[label] = net
            x, y, w, h = d["pads_um"][i]
            land = pkg["lands"][group]
            require(land.get("rect") and land["size"] == [w, h], ref + " land " + label)
            offset = (pos[0] - x, pos[1] - y)
            if shift is None:
                shift = offset
            require(shift == offset, ref + " land position " + label)
            minimum = d.get("ep", {}).get("mask_clearance_min_um", 0)
            maximum = d.get("mask_clearance_max_um")
            expansion = [(a - z) / 2 for a, z in zip(land["mask"], (w, h), strict=True)]
            if min(expansion) < minimum or (maximum and min(expansion) <= 0):
                undersize.append(label)
            if maximum and max(expansion) > maximum:
                oversize.append(label)
            masks.append([x, y, *land["mask"]])
            if "ep" in d:
                if int(label) == d["ep"]["pin"]:
                    center = d["ep"]["paste_pitch_um"] // 2
                    expected = sorted(itertools.product((-center, center), repeat=2))
                    actual = sorted(tuple(pt) for pt in land.get("paste_offsets", []))
                    require(
                        expected == actual
                        and land["paste"] == [d["ep"]["paste_square_um"]] * 2,
                        "EP stencil",
                    )
                else:
                    require(
                        land["paste"] == [w, h] and not land.get("paste_offsets"),
                        "QFN stencil",
                    )
        require(p["bind"] == bind, ref + " deck binding")
        if undersize:
            issues.append(
                dict(
                    ref=ref, pins=undersize, check="mask_clearance", required_um=minimum
                )
            )
        if oversize:
            issues.append(
                dict(
                    ref=ref,
                    pins=oversize,
                    check="nsmd_clearance_max",
                    maximum_um=maximum,
                )
            )
        mask_gaps[ref] = min(
            contact_gap(a, b) for a, b in itertools.combinations(masks, 2)
        )
        if mask_gaps[ref] < 80:
            issues.append(
                dict(
                    ref=ref,
                    check="mask_bridge",
                    required_um=80,
                    actual_um=mask_gaps[ref],
                )
            )
        if ref == contract["connector"] and "panel" in book["interfaces"]:
            require(p["bottom"] is False and shift == (0, 0) and not b.get("mounts")
                    and not b["npth"] and not pkg.get("body_offset") and mask_gaps[ref] >= 100
                    and pkg["source"]["ref"] == d["source"] and pkg["kind"] == d["package"]
                    and all(tag == group and (role == "nc") == (int(tag) in (4, 5, 7, 8))
                            for tag, _, role, _, group in pkg["sites"])
                    and all(l["mask"] == [k + 100 for k in l["size"]]
                            and l["paste"] == l["size"] and not l.get("paste_offsets")
                            and not any(l.get(k) for k in ("pth_um", "vip_um", "smd", "chamfer_um",
                                                           "extra_copper_um", "paste_windows_um"))
                            for l in pkg["lands"].values()), "connector SMT footprint")
        if d["origin"] == "pcb_edge_center":
            peg_gap = distances(d, [250])["npth_gap_um"]
            if peg_gap is not None and peg_gap < 250:
                issues.append(
                    dict(ref=ref, check="npth_gap", actual_um=peg_gap, required_um=250)
                )
            if "pcb_thickness_um" in d["parameters"]:
                require(
                    thickness == d["parameters"]["pcb_thickness_um"],
                    ref + " board thickness",
                )
            if "at" in p:
                angle = p.get("rot", 0)

                def world(x, y):
                    a, b = rotate(
                        (x + shift[0]) * (-1 if p.get("bottom") else 1),
                        y + shift[1],
                        angle,
                    )
                    return [a + p["at"][0], b + p["at"][1]]

                edge = world(0, 0)
                axis = 1 if angle in (0, 180) else 0
                target = 0 if angle in (0, 270) else b["size"][axis]
                require(edge[axis] == target, ref + " edge datum")
                if p["mpn"] == "USB4216-03-A":
                    require(
                        p["bottom"] is False and shift == (0, 0) and b["npth"] == []
                        and b.get("mounts") == [[ref, [x, y], dia] for x, y, dia in d["npth_um"]]
                        and pkg["body_offset"] == [0, d["body_um"][1] // 2]
                        and pkg["kind"] == d["package"] and pkg["source"]["ref"] == d["source"]
                        and mask_gaps[ref] >= 100 and peg_gap >= 250
                        and all(l["mask"] == [k + 100 for k in l["size"]]
                                and l["paste"] == l["size"] and not l.get("paste_offsets")
                                and not any(l.get(k) for k in ("pth_um", "vip_um", "smd", "chamfer_um",
                                                               "extra_copper_um", "paste_windows_um"))
                                for l in pkg["lands"].values()),
                        ref + " owner-relative alignment, land or mask",
                    )
                else:
                    for x, y, diameter in d["npth_um"]:
                        require(
                            [world(x, y), diameter] in b.get("npth", []),
                            ref + " missing alignment hole",
                        )
        if ref == contract["bridge"] and "ep" in d:
            envelopes.append(
                dict(ref=ref, model=d["ep"]["model"], corner_um=d["ep"]["chamfer_um"])
            )
        elif ref == contract["bridge"]:
            require(book["interfaces"][contract["interface"]].get("topology") == "bus_ldo_io"
                    and not p["bottom"] and shift == (0, 0) and len(pkg["lands"]) == len(ids)
                    and all(tag == group and (role == "nc") == (d["roles"][int(tag)-1] == "nc")
                            for tag, _, role, _, group in pkg["sites"])
                    and all(land["rect"] is True and land["paste"] == land["size"]
                            and land["mask"] == [n + 2*d["mask_clearance_um"] for n in land["size"]]
                            and not any(land.get(k) for k in ("vip_um", "pth_um", "chamfer_um", "smd",
                                                            "extra_copper_um", "paste_windows_um", "paste_offsets"))
                            for land in pkg["lands"].values()), "unexpected bridge land or terminal")
    pairs = [
        p
        for p in b.get("coupled", [])
        if set(p["nets"]) == {contract["dp"], contract["dm"]}
    ]
    require(len(pairs) == 1, "one USB coupled-pair constraint required")
    pair = pairs[0]
    owners = set()
    for ends in pair["pins"]:
        require(
            len(ends) == 2 and [pins.get(k) for k in ends] == pair["nets"],
            "pair polarity",
        )
        owner = {k.rsplit(".", 1)[0] for k in ends}
        require(len(owner) == 1, "pair endpoint")
        owners.update(owner)
    require(
        len(pair["pins"]) == 2
        and owners == {contract["connector"], contract["bridge"]},
        "pair endpoints",
    )
    require(
        b["planes"].get(str(pair["reference"])) == contract["ground"], "pair reference"
    )
    return dict(
        components=len(q["bom"]),
        nets=len(q["nets"]),
        pins=len(pins),
        nc=len(q["nc"]),
        contract=contract,
        edge_um=edge,
        board_um=thickness,
        issues=issues,
        mask_web_min_um=min(mask_gaps.values()),
        mask_web_worst=min(mask_gaps, key=mask_gaps.get),
        envelopes=envelopes,
        qualified=False,
    )


def wiring_negatives(q, book):
    c = wiring(q, book)
    r = c["connector"]
    b = c["bridge"]
    h = c["uart"]
    failures = {}

    def swapped(name, r, i, j):
        v = deepcopy(q)
        a, z = f"{r}.{i}", f"{r}.{j}"
        for group in [*v["nets"].values(), v["nc"]]:
            group[:] = [z if k == a else a if k == z else k for k in group]
        failures[name] = rejects(lambda: wiring(v, book))

    profile = book["interfaces"][c["interface"]]
    swapped("reverse_data", b, profile["dp_pin"], profile["dm_pin"])
    swapped("mirrored_contacts", r, 7, 8)
    swapped("wrong_supply", b, profile["vio_pin"] or profile["vdd_pin"], 7)
    swapped("vbus_direct", b, 7, 8)
    swapped("nc_grounded", b, 10, profile["ground_pins"][-1])
    swapped("uart_direction", h, 2, 3)
    swapped("connector_polarity", r, 1, 2)
    swapped("esd_ground", c["data_esd"], 1, 2 if "data_esd_dm" in c else 3)
    v = deepcopy(q)
    v["nc"].pop()
    failures["missing_terminal"] = rejects(lambda: wiring(v, book))
    v = deepcopy(q)
    v["nc"].append(f"{b}.3")
    failures["duplicate_terminal"] = rejects(lambda: wiring(v, book))
    v = deepcopy(q)
    cc = [connected(q, book)[f"{r}.{n}"] for n in (4, 10)]
    v["nets"][cc[0]].extend(v["nets"].pop(cc[1]))
    failures["short_cc"] = rejects(lambda: wiring(v, book))
    v = deepcopy(q)
    regulated = profile.get("topology") == "bus_ldo_io"
    value = profile["bias"][0]["r_ohm"] if regulated else profile["divider_upper_ohm"]
    selected = next(
        k
        for k, mpn in v["bom"].items()
        if book["parts"][mpn]["parameters"].get("r_ohm") == value
    )
    v["bom"][selected] = next(
        mpn for mpn, d in book["parts"].items() if d["parameters"].get("r_ohm") == 47500
    )
    failures["wrong_bias" if regulated else "wrong_divider"] = rejects(lambda: wiring(v, book))
    v = deepcopy(q)
    part = next(p for p in v["board"]["parts"] if p["id"] == b)
    part["package"]["sites"][0][3][0] += 1
    failures["land_offset"] = rejects(lambda: deck_check(v, book))
    v = deepcopy(q)
    part = next(p for p in v["board"]["parts"] if p["id"] == h)
    part["bind"]["1"] = c["vbus"]
    failures["binding"] = rejects(lambda: deck_check(v, book))
    v = deepcopy(q)
    part = next(p for p in v["board"]["parts"] if p["id"] == b)
    part["package"]["sites"][profile["vdd_pin"] - 1][2] = "input"
    failures["regulator_role"] = rejects(lambda: deck_check(v, book))
    v = deepcopy(q)
    v["bom"][b] = book["interfaces"][
        "usb_uart_28" if c["interface"] == "usb_uart" else "usb_uart"
    ]["mpn"]
    failures["reused_package"] = rejects(lambda: wiring(v, book))
    v = deepcopy(q)
    v["board"]["coupled"] = []
    failures["absent_pair"] = rejects(lambda: deck_check(v, book))
    v = deepcopy(q)
    part = next(p for p in v["board"]["parts"] if p["id"] == b)
    card = book["parts"][part["mpn"]]
    pin = profile["vdd_pin"] if regulated else card["ep"]["pin"]
    land = next(site[-1] for site in part["package"]["sites"] if site[0] == str(pin))
    if regulated:
        part["package"]["lands"][land]["paste"] = [0, 0]
    else:
        part["package"]["lands"][land]["paste_offsets"] = []
    failures["removed_stencil"] = rejects(lambda: deck_check(v, book))
    return failures


def report(assembly=None):
    digest = sha(BOOK)
    require(
        BOOK.with_suffix(".sha256").read_text().strip() == digest, "USB book checksum"
    )
    book = read(BOOK)
    checks = inspect_book(book)
    require(
        checks["USB4110-GF-A"]["npth_screen_um"]
        == {"250": "FAIL", "200": "FAIL", "150": "PASS"},
        "unexpected drill clearance",
    )
    require(
        checks["126-221-160018-H8G"]["npth_screen_um"]
        == {"250": "N/A", "200": "N/A", "150": "N/A"},
        "no absent-hole credit",
    )
    faults = {}
    for key in ("usb_uart", "usb_uart_28"):
        v = deepcopy(book)
        v["interfaces"][key]["dp_pin"] = v["interfaces"][key]["dm_pin"]
        faults[key + "_polarity"] = rejects(lambda: inspect_book(v, False))
        v = deepcopy(book)
        v["parts"][v["interfaces"][key]["mpn"]]["ep"]["mask_clearance_min_um"] = 30
        faults[key + "_mask"] = rejects(lambda: inspect_book(v, False))
    for supply in ([4.4, 5.25], [4.75, 5.5]):
        faults[str(supply)] = rejects(lambda: dc(book, supply))
    v = deepcopy(book)
    v["interfaces"]["usb_uart"].update(divider_upper_ohm=47500, divider_lower_ohm=22100)
    faults["divider_reversed"] = rejects(lambda: dc(v))
    for k, pn, field, value in [
        ("missing_peg", "USB4110-GF-A", "npth_um", []),
        (
            "wrong_thickness",
            "126-221-160018-H8G",
            "parameters",
            dict(pcb_thickness_um=1600),
        ),
        ("invented_max", "CP2102N-A02-GQFN24", "parameters", dict(active_max_a=0.0095)),
    ]:
        v = deepcopy(book)
        v["parts"][pn][field] = value
        faults[k] = rejects(lambda: inspect_book(v, False))
    result = dict(
        sha256=digest,
        screened=len(checks),
        geometry=checks,
        dc={k: dc(book, interface=k) for k in ("usb_uart", "usb_uart_28")},
        rejected=faults,
        qualified=False,
    )
    if assembly:
        data = assembly.read_bytes()
        q = json.loads(data, object_pairs_hook=unique_map, parse_constant=finite_number)
        result["assembly"] = deck_check(q, book)
        result["assembly"]["sha256"] = hashlib.sha256(data).hexdigest()
        result["rejected"].update(wiring_negatives(q, book))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--assembly", type=Path)
    parser.add_argument(
        "--out", type=Path, default=Path("build/s32/catalog/audit.json")
    )
    args = parser.parse_args()
    if args.assembly and args.assembly.resolve() == args.out.resolve():
        parser.error("output must not replace the assembly")
    try:
        result = report(args.assembly)
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        OSError,
        subprocess.SubprocessError,
        sqlite3.Error,
    ) as exc:
        failure = dict(error=type(exc).__name__, message=str(exc), qualified=False)
        save(args.out, failure)
        print(enc(failure).decode())
        raise SystemExit(2)
    save(args.out, result)
    print(
        enc(
            dict(
                parts=result["screened"],
                rejected=len(result["rejected"]),
                assembly=result.get("assembly"),
                qualified=False,
            )
        ).decode()
    )
    if result.get("assembly", {}).get("issues"):
        raise SystemExit(1)
