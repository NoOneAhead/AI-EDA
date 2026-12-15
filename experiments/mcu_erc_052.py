"""Offline carrier ERC. Strict independent pin and component contracts for M02/M08/M14.
CLI accepts a sealed package or an explicitly labelled post-probe development pair.
"""

import argparse
from collections import Counter
from copy import deepcopy
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcu_fab_052 as fab
from mcu_fab_052 import oracle as o, check, read, sha, nlist, family_contract
from readback_034 import unique

# V, A, ohm, uF, um. DS5319 Rev 20, RM0008 Rev 21 and ES096 Rev 15.
VLO, VHI = 3.3 * 0.97, 3.3 * 1.03
TEMP = (0.0, 45.0)
TCR = 100e-6
R = {fab.SWITCH_SERIES: 330.0, o.TEN: 10000.0, o.PULL: 2200.0, o.SERIES: 1800.0}
C = {
    o.HF: (0.1, 100),
    fab.ANALOG_BYPASS: (0.01, 50),
    o.T1: (4.7, 25),
    o.A1: (1.0, 25),
    o.BULK: (10.0, 10),
}
RETURNS = {
    "U1.1": "U1.2",
    "U1.5": "U1.2",
    "U3.1": "U3.2",
    "U3.5": "U3.2",
    "U2.9": "U2.8",
    "U2.24": "U2.23",
    "U2.36": "U2.35",
    "U2.48": "U2.47",
    "U2.1": "U2.47",
}
SOURCES = {
    "MCU": "https://www.st.com/resource/en/datasheet/stm32f103c8.pdf",
    "RM": "https://www.st.com/resource/en/reference_manual/rm0008-stm32f101xx-stm32f102xx-stm32f103xx-stm32f105xx-and-stm32f107xx-reference-manual-stmicroelectronics.pdf",
    "ES": "https://www.st.com/resource/en/errata_sheet/es096-stm32f101x8b-stm32f102x8b-and-stm32f103x8b-mediumdensity-device-limitations-stmicroelectronics.pdf",
    "LED": "https://www.kingbrightusa.com/images/catalog/SPEC/APT2012SRCPRV.pdf",
    "SW": "https://components.omron.com/system/files/2023-01/datasheet_pdf/A162-E1.pdf",
    "R": "https://www.vishay.com/docs/20035/dcrcwe3.pdf",
    "J": "https://suddendocs.samtec.com/catalog_english/tsw_th.pdf",
    "LDO": "https://www.ti.com/lit/ds/symlink/tps7a20.pdf",
}


def resistance(m, nominal=None):
    nominal = R[m] if nominal is None else nominal
    drift = TCR * max(abs(t - 20) for t in [TEMP[0], TEMP[1] + 30])
    return nominal * 0.99 * (1 - drift), nominal * 1.01 * (1 + drift)


def pin_role(id, i, k):
    pin = f"{id}.{i}"
    if k is None:
        return "nc" if id in ("U1", "U3") else "unused"
    if id == "U2":
        return {
            "VCC": "power",
            "GND": "ground",
            "DEBUG_SWCLK": "input",
            "STATUS_N": "output",
            "BOOT0": "input",
            "BOOT1": "input",
        }.get(k, "input" if k.endswith("_RX") else "output" if k.endswith("_TX") else "signal")
    if id in ("U1", "U3"):
        return ["power", "ground", "input", "nc", "source"][i - 1]
    return {
        "J1.1": "source",
        "J1.2": "source",
        "J1.3": "power",
        "J1.4": "ground",
        "J2.4": "output",
        "J4.3": "input",
        "J4.4": "output",
        "J5.3": "input",
        "J5.4": "output",
    }.get(pin, "passive")


def pins(d, profile=None):
    expected, mux = (profile.family_contract if profile else family_contract)(d)
    q = d["schematic"]
    b = d["board"]
    check(q["bom"] == unique([(p["id"], p["mpn"]) for p in b["parts"]]), "E_BOM")
    actual = nlist(q)
    pos = {}
    roles = {}
    drivers = {}
    links = {}
    for p in b["parts"]:
        id = p["id"]
        f = expected[id]
        pkg = p["package"]
        check(not p.get("bottom") and p["rot"] in (0, 90, 180, 270), "E_ORIENTATION")
        check(
            p["bind"]
            == {
                k.split(".")[1]: v
                for k, v in actual.items()
                if k.startswith(id + ".") and v is not None
            },
            "E_BIND",
            id,
        )
        frame = profile.package_frame(p["mpn"]) if profile else None
        if frame:
            _, names, shape = frame
        else:
            names = o.ordinal_names(f)
            shape = (
                [[-400, 0, 400, 600], [400, 0, 400, 600]]
                if f == fab.ANALOG_BYPASS
                else o.footprint(o.SERIES if f == fab.SWITCH_SERIES else f)
            )
        for i, (site, name, (x, y, _, _)) in enumerate(
            zip(pkg["sites"], names, shape, strict=True), 1
        ):
            label = f"{id}.{i}"
            k = actual[label]
            r = pin_role(id, i, k)
            check(site == [str(i), name, r, [x, y], str(i)], "E_ROLE", label)
            at = tuple(u + v for u, v in zip(p["at"], o.dt.turn(x, y, p["rot"])))
            pos[label] = at
            roles[label] = r
            if k is None:
                continue
            if r in ("source", "output"):
                drivers.setdefault(k, []).append(label)
            links.setdefault(k, []).append((label, name, r))
    check(pos.keys() == actual.keys() and len(set(pos.values())) == len(pos), "E_POSITIONS")
    check(
        {r["net"] for r in d["routes"]} == links.keys() and len(d["routes"]) == len(links),
        "E_ROUTE_SET",
    )
    for k, ns in links.items():
        check(len(ns) >= 2, "E_DANGLING", k)
        if k in fab.rails(d) or k.endswith(("_TX", "_RX")) or k in ("DEBUG_SWCLK", "STATUS_N"):
            check(len(drivers.get(k, [])) == 1, "E_CONFLICT", k)
        else:
            check(not drivers.get(k), "E_PUSH_PULL", k)
    return (
        dict(
            terminals=len(pos),
            net_count=len(links),
            nc=sorted(k for k, v in actual.items() if v is None),
            roles=roles,
            nets=links,
            mux=mux,
            drivers=drivers,
            required_modes={
                "I2C1_SCL": "open drain",
                "I2C1_SDA": "open drain",
                "DEBUG_SWDIO": "bidirectional with turnaround",
                "DEBUG_SWCLK": "external push-pull",
                "STATUS_N": "sink, active low",
                "NRST": "open-drain debugger, no driven high",
                **({"BOOT1": "PB2 input at boot"} if profile is None else profile.boot_mode()),
            },
        ),
        pos,
        actual,
    )


def bypass(d, pos, actual, profile=None):
    required = {
        ("U1.1", 4.7): (3000, 4000),
        ("U1.5", 4.7): (3000, 4000),
        ("U2.24", 0.1): (3000, 4000),
        ("U2.36", 0.1): (3000, 4000),
        ("U2.48", 0.1): (3000, 4000),
        ("U2.9", 0.01): (3000, 4000),
        ("U2.9", 1.0): (5500, 7000),
        ("U2.48", 4.7): (6500, 8500),
        ("U2.1", 0.1): (3000, 4000),
    }
    if "U3" in d["schematic"]["bom"]:
        required.update({("U3.1", 4.7): (3000, 4000), ("U3.5", 4.7): (3000, 4000)})
    limits = Counter((p, value, *v) for (p, value), v in required.items())
    if profile:
        limits = profile.bypass_limits(d)
    routes = {r["net"]: r for r in d["routes"]}
    graphs = {}
    grounds = []
    check(d["board"]["planes"] == {"2": "GND", "3": "VCC"}, "E_PLANES")
    for k in fab.rails(d):
        r = routes[k]
        via = [tuple(h["at"]) for h in r["vias"] if h["first"] == 1 and h["last"] == 4]
        terminals = d["schematic"]["nets"][k]
        if k == "GND":
            grounds = via + [pos[pin] for pin in terminals if pin.startswith("J")]
        graphs[k] = o.top_graph(r, [pos[pin] for pin in terminals] + via)

    def to_gnd(pin):
        options = [
            (value, v)
            for v in grounds
            if (value := o.shortest(graphs["GND"], pos[pin], v)) is not None
        ]
        if not options:
            return None
        length, xy = min(options)
        return dict(pin=pin, barrel=xy, top_um=length)

    rows = []
    seen = set()
    check(len(d["bypass"]) == limits.total(), "E_BYPASS_COUNT")
    for cap, supply, dlim, tlim in d["bypass"]:
        cid, num = cap.split(".")
        mpn = d["schematic"]["bom"][cid]
        check(
            num == "1" and cid not in seen and mpn in C and supply in RETURNS, "E_BYPASS_SITE", cap
        )
        seen.add(cid)
        uf = C[mpn][0]
        target = (supply, uf, dlim, tlim)
        gnd = cid + ".2"
        ret = RETURNS[supply]
        check(
            actual[cap] == actual[supply] and actual[gnd] == actual[ret] == "GND",
            "E_BYPASS_RETURN",
            cap,
        )
        path = o.shortest(graphs[actual[cap]], pos[cap], pos[supply])
        direct = math.dist(pos[cap], pos[supply])
        anchors = [to_gnd(gnd), to_gnd(ret)]
        required_match = limits[target] > 0
        if required_match:
            limits[target] -= 1
        rows.append(
            dict(
                cap=cap,
                mpn=mpn,
                contact=supply,
                nominal_uf=uf,
                required_match=required_match,
                center_um=direct,
                top_path_um=path,
                center_limit_um=dlim,
                path_limit_um=tlim,
                ground_access=anchors,
                top_pass=path is not None and path <= tlim and direct <= dlim,
                return_reaches_plane=all(anchors),
            )
        )
    missing = [dict(contact=p, nominal_uf=u) for p, u, *_ in sorted(limits.elements())]
    good = not missing and all(
        r["required_match"] and r["top_pass"] and r["return_reaches_plane"] for r in rows
    )
    return dict(
        status="PASS" if good else "FAIL",
        rows=rows,
        missing=missing,
        scope=profile.SCOPE if profile else "DS5319 Fig.14 nominal binding. All three bonded digital VDD pins have 100 nF. Positive top copper and BOTH local GND tap paths. No inference of full AC loop or effective capacitance.",
    )


def route_digest(d):
    return sha(
        json.dumps(
            d["routes"], sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf8")
    )


def clock_input(d, source, ppm):
    if source is None or "timing" not in source:
        return dict(
            bound=False,
            mode="30 MHz PCLK engineering case only. No linked timing field in this input.",
            pclk1_hz=30_000_000,
            pclk2_hz=30_000_000,
            pre=2,
            multiplier=15,
            ahb=2,
            apb1=1,
            apb2=1,
        )
    timing = source["timing"]
    check(
        timing["candidate_key"] == source["key"] == d["key"]
        and all(source[k] == d[k] for k in ("schematic", "board", "routes")),
        "E_CLOCK_BOARD",
    )
    check(timing["routes_sha256"] == route_digest(d), "E_CLOCK_COPPER")
    plan = timing["contract"]["clock_tree"]["selected"]
    bus = timing["bus"]
    check(
        timing["contract"]["positive_ppm"] == bus["rated_load_positive_ppm"] == ppm, "E_CLOCK_PPM"
    )
    check(
        plan["use_pll"] is True
        and plan["pre"] in (1, 2)
        and plan["multiplier"] in range(2, 17)
        and plan["ahb"] in (1, 2, 4, 8, 16, 64, 128, 256, 512)
        and plan["apb1"] in (1, 2, 4, 8, 16),
        "E_CLOCK_DIVIDERS",
    )
    sys = 8e6 / plan["pre"] * plan["multiplier"]
    hclk = sys / plan["ahb"]
    first = hclk / plan["apb1"]
    second = bus["pclk2_hz"]
    check(
        second > 0
        and hclk / second in (1, 2, 4, 8, 16)
        and hclk == plan["hclk_hz"] == bus["hclk_hz"]
        and first == plan["pclk_hz"] == bus["pclk1_hz"]
        and 16e6 <= sys <= 72e6
        and first <= 36e6
        and second <= 72e6,
        "E_CLOCK_TREE",
    )
    return dict(
        bound=True,
        mode="Linked HSE 8 MHz and declared PLL/PCLK profile; no loaded-frequency or I2C qualification.",
        pclk1_hz=first,
        pclk2_hz=second,
        pre=plan["pre"],
        multiplier=plan["multiplier"],
        ahb=plan["ahb"],
        apb1=plan["apb1"],
        apb2=int(hclk / second),
    )


def clock_counterexamples(d, source, ppm):
    if source is None or "timing" not in source:
        return {}
    checks = {}
    for name, expected in (
        ("wrong_clock_board", "E_CLOCK_BOARD"),
        ("wrong_clock_copper", "E_CLOCK_COPPER"),
        ("bad_pclk1", "E_CLOCK_TREE"),
        ("bad_pclk2", "E_CLOCK_TREE"),
        ("wrong_clock_grade", "E_CLOCK_PPM"),
    ):
        changed = deepcopy(source)
        t = changed["timing"]
        if name == "wrong_clock_board":
            t["candidate_key"] = "different"
        elif name == "wrong_clock_copper":
            t["routes_sha256"] = "0" * 64
        elif name == "wrong_clock_grade":
            t["bus"]["rated_load_positive_ppm"] += 1
        else:
            t["bus"][name[4:] + "_hz"] += 1
        try:
            clock_input(d, changed, ppm)
        except ValueError as exc:
            check(str(exc).startswith(expected), "E_WRONG_FAILURE", name)
            checks[name] = str(exc)
            continue
        raise ValueError("E_ACCEPTED " + name)
    return checks


def uart_specs(mux, ppm, tree):
    rows = []
    for key in ["UART1", "UART2"]:
        pads = mux[key]["pads"]
        unit = mux[key]["peripheral"]
        remap = {"USART1": int(pads[0] == "PB6"), "USART2": 0, "USART3": 0}[unit]
        check(o.UART[tuple(pads)] == unit, "E_USART", key)
        pclk = tree["pclk2_hz" if unit == "USART1" else "pclk1_hz"]
        baud = 115200
        div = round(pclk / baud)
        quant = abs(pclk / div / baud - 1)
        tolerance = 0.0375 if div % 16 == 0 else 0.0333
        local = ppm * 1e-6
        high = quant + local + quant * local
        check(16 <= div <= 65535 and high < tolerance, "E_BAUD")
        rows.append(
            dict(
                logical=key,
                peripheral=unit,
                pads=pads,
                remap=remap,
                pclk_hz=pclk,
                divider_16ths=div,
                nominal_baud=pclk / div,
                quantization=quant,
                local_limit=high,
                receiver_limit=tolerance,
                remaining_tx_plus_line=tolerance - high,
            )
        )
    bus = mux["I2C1"]
    check(
        o.I2C[tuple(bus["pads"])] == bus["peripheral"] and mux["DEBUG"]["pads"] == ["PA13", "PA14"],
        "E_MUX",
    )
    return dict(
        ports=rows,
        bus_peripheral=bus["peripheral"],
        bus_pins=bus["pads"],
        i2c1_remap=(int(bus["pads"][0] == "PB8") if bus["peripheral"] == "I2C1" else None),
        debug="SWD enabled, PA13/PA14 remain reserved; J2.5 NRST",
        clock_tree=tree,
        condition="HSE 8 MHz. Both USART async 115200 8N1 TX+RX; no CTS/RTS, no synchronous clock or CTS on PA0, no SPI/TIM3 outputs, PB5 and PB12 unused (ES096 sections 2.3.6-9), no exact character-length idle framing.",
        clock_assumption_ppm=ppm,
        not_proven=[
            "mounted oscillator frequency",
            "partner clock tolerance and line asymmetry",
            "USART parity/IDLE flag behavior (ES096 2.9)",
            "operation of external debugger or firmware",
        ],
    )


def ratings(d, actual, profile=None):
    bom = d["schematic"]["bom"]
    ratings = {}
    pullup_limit = 0
    via_foldback = {}
    values = R | (profile.BOOT_OHM if profile else {})
    for p in d["board"]["parts"]:
        id = p["id"]
        m = bom[id]
        source = p["package"]["source"]["ref"]
        check(source and m == p["mpn"], "E_ORIGIN", id)
        maximum = 5.25 if "VIN" in p["bind"].values() else VHI
        cond = {}
        if m in values:
            lo, hi = resistance(m, values[m])
            if profile:
                cond.update(nominal_ohm=values[m])
            mw = maximum**2 / lo * 1e3
            cond.update(ohm=[lo, hi], power_upper_mw=mw, rated_mw_at_70=125, rated_v=150)
            check(mw <= 125 and maximum <= 150, "E_RATING", id)
            if any(k in {"I2C1_SCL","I2C1_SDA"} for k in p["bind"].values()):
                pullup_limit += maximum / lo
            if set(p["bind"].values()) == {"VCC","GND"}:
                via_foldback[id] = [VLO / hi, VHI / lo]
        elif m in C or fab.ALIAS.get(m, m) == o.K1:
            uf, rating = C.get(m, (int(m[6:8]) * 1e-6 if m.startswith("C0805") else None, 50))
            cond.update(rated_v=rating, applied_upper_v=maximum, nominal_uf=uf)
            check(uf and maximum < rating, "E_RATING", id)
        elif m in (o.X1, "ABM7-8.000MHZ-D2Y-T"):
            cond.update(frequency_hz=8000000, drive_check="see M06")
        elif m in ("M20-8760242", "M20-8760342"):
            from m20_contact_055 import check_header

            cond.update(check_header(d, p, actual, maximum))
        elif m in (o.TSW, o.TSW6):
            cond.update(
                mated_ssw_a_per_pin_ref=5.7,
                ref_powered_positions=2,
                requires="actual mating pair and simultaneous contact derating",
            )
        elif m == o.BUTTON:
            cond.update(
                rated_ma=[1, 50],
                rated_v=[3, 12],
                ref_load_ua=10,
                ref_load_v=1,
                temp_c=[-25, 70],
                initial_max_ohm=0.1,
                bounce_ms_max=5,
            )
        elif m == o.LED:
            cond.update(
                absolute_ma_25c=30,
                absolute_mw_25c=75,
                reverse_max_v=5,
                temp_c=[-40, 85],
                VF_max_20ma_25c=2.5,
            )
        elif profile and m == profile.MCU:
            cond.update(profile.ratings())
        elif m == o.F103:
            cond.update(
                flash_kib=64,
                sram_kib=20,
                core_bits=32,
                vdd_v=[2, 3.6],
                vbat_v=[1.8, 3.6],
                vdda_with_adc_v=[2.4, 3.6],
                pad_spread_abs_max_mv=50,
                ivdd_ivss_absolute_ma=150,
                io_absolute_ma=25,
                io_operating_ma=8,
                package_power_mw_at_85c=363,
                temp_c=[-40, 85],
            )
        elif m == "TPS7A2033PDBVR":
            cond.update(
                vin_v=[1.6, 6],
                nominal_v=3.3,
                rated_ma=300,
                en_tied_high=actual[id + ".3"] == "VIN",
                operating_point="see M03/M04",
            )
        elif m == o.LDO:
            cond.update(vin_v=[1.45, 5.5], nominal_v=3.3, rated_ma=500, legacy=True)
        else:
            raise ValueError("E_RATING_MISSING " + id)
        ratings[id] = dict(mpn=m, source=source, conditions=cond)
    return dict(
        parts=ratings,
        shunts_a=via_foldback,
        max_two_i2c_pullup_a=pullup_limit,
        scope="Design limits and steady passive voltage screens; separate operating and absolute ratings; M03-M07 needed for supply, temperature, oscillator and bus operation.",
    )


def led_model(bom):
    # The evidence card is versioned separately; resistances come from the actual BOM.
    path = Path(__file__).resolve().parent.parent / "library/indicator/conditions.json"
    payload = path.read_bytes()
    check(
        sha(payload) == path.with_suffix(".sha256").read_text("ascii").strip(), "E_INDICATOR_CARD"
    )
    book = read(payload)
    card = book["parts"][bom["D1"]]
    check(
        card["series_ohm"] == R[bom["R6"]] and book["package"]["pads_um"] == o.footprint(o.LED),
        "E_INDICATOR_DATA",
    )
    rmin, rmax = resistance(bom["R6"])
    upper = VHI / rmin
    tol = book["common"]["measurement_vf_tolerance_v"]
    ref = (VLO - 0.4 - card["vf_v"][2] - tol) / rmax
    check(upper < 0.008 and ref > 0, "E_LED_HEADROOM")
    drawing = card["if_vf_digitization"]

    def axis(n, axis):
        lo, hi, start, end = axis
        return start + (n - lo) * (end - start) / (hi - lo)

    def estimate(v, vol, r):
        points = [
            (axis(x, drawing["x_axis"]), axis(y, drawing["y_axis"])) for x, y in drawing["points"]
        ]
        for (x, m), (y, n) in zip(points, points[1:]):
            a = x + vol + r * m * 0.001 - v
            b = y + vol + r * n * 0.001 - v
            if a <= 0 <= b and b > a:
                fraction = -a / (b - a)
                ma = m + fraction * (n - m)
                vf = x + fraction * (y - x)
                return dict(
                    vcc_v=v,
                    sink_v=vol,
                    ohm=r,
                    vf_v=vf,
                    current_ma=ma,
                    typical_mcd=ma / card["test_ma"] * card["cie_mcd"][1],
                    residual_v=abs(v - vf - vol - ma * r * 0.001),
                )
        raise ValueError("E_LED_CURVE_RANGE")

    curves = [estimate(v, vol, r) for v in [VLO, VHI] for vol in [0, 0.4] for r in [rmin, rmax]]
    check(max(z["residual_v"] for z in curves) < 1e-10, "E_INDICATOR_RESIDUAL")
    # p3 ordinate digitization half-step. Do not turn it into an uncertainty guarantee.
    i_axis = drawing["y_axis"]
    halfstep = (
        abs(i_axis[3] - i_axis[2])
        / abs(i_axis[1] - i_axis[0])
        * drawing["estimated_axis_half_step_pt"]
    )
    alternate = book["parts"]["APT2012LSECK/J3-PRV"]
    alt_r = alternate["series_ohm"]
    return dict(
        pin="U2.10 PA0",
        path=["VCC", "R6", "D1.2 A", "D1.1 K", "STATUS_N"],
        drive="active-low",
        max_ma_even_short=upper * 1000,
        at_25c_if_monotonic_min_ma=ref * 1000,
        diode_max_mw=VHI**2 / (4 * rmin) * 1000,
        off_forward_drop_upper_v=0.4,
        normal_25c=estimate(3.3, 0.2, card["series_ohm"]),
        conditional_25c=curves,
        card_sha256=sha(payload),
        ordinate_halfstep_ma=halfstep,
        interpretation="p3 I-V curve and relative-intensity fit. Nominal 0.2 V sink is an assumed midpoint. Optical values are scale estimates only, far below the 20 mA binning point.",
        status_light_electrical=True,
        guaranteed_visible=None,
        not_installed=dict(
            mpn="APT2012LSECK/J3-PRV",
            test_ma=alternate["test_ma"],
            series_ohm=alt_r,
            short_ma=VHI * 1000 / (alt_r * 0.99 * (1 - 0.005)),
            selected=False,
            caveat="The 2 mA optical bin does not guarantee a VF floor at all temperatures. Short-circuit 8 mA GPIO operating screen exceeded.",
        ),
    )


def control_paths(d):
    # Sum all branches in series as a conservative path resistance screen.
    # No current-sharing credit; no AC, pads, solder or contact term.
    b = d["board"]
    depth = sum(b["dielectric"]) + sum(b["copper"])
    rho_ohm_um = 0.01724 * (1 + 0.00393 * (75 - 20))
    rows = {}
    for r in d["routes"]:
        net = r["net"]
        if net not in ("BOOT0", "BOOT1", "BOOT0_SW", "NRST", "NRST_SW"):
            continue
        length = 0.0
        trace = 0.0
        holes = 0.0
        for i, (a, z, k) in enumerate(r["lines"]):
            width = r.get("width_um", {}).get(str(i), b["rules"]["width_um"].get(net, b["line"]))
            dist = math.dist(a, z)
            length += dist
            trace += rho_ohm_um * dist / (width * b["copper"][k - 1])
        for via in r["vias"]:
            area = math.pi * via["plate"] * (via["finished"] + via["plate"])
            holes += rho_ohm_um * depth / area
        rows[net] = dict(
            trace_length_um=length, trace_ohm=trace, via_count=len(r["vias"]), barrel_ohm=holes
        )
    branches = {
        net: sum(
            row["trace_ohm"] + row["barrel_ohm"]
            for k, row in rows.items()
            if k in (net, net + "_SW")
        )
        for net in ("NRST", "BOOT0", "BOOT1")
    }
    return dict(
        temperature_c=75,
        resistivity_ohm_um=rho_ohm_um,
        sections=rows,
        branches_ohm=branches,
        within_one_ohm=max(branches.values()) < 1.0,
        scope="Actual trace widths and centerline lengths; full barrel depth once for each via. All signal branches counted even if unused. Excludes planes, pad spreading, etch tolerance and switch resistance.",
    )


def contact_stress(bom):
    # Solve both SPST paths at independent rail, bias, switch, trace, ground,
    # leakage and internal pull corners. Signed ground offset is intentionally
    # added to low as well as high worst-case tests.
    import itertools

    if "R9" not in bom:
        return None
    rs = resistance(bom["R9"])
    pull = resistance(bom["R3"])
    bootpull = resistance(bom["R1"])
    low = []
    high = []
    i1 = []
    i2 = []
    off = []
    released = []
    rise = []
    decay = []
    c_hi = 100e-9 * 1.10 * 1.15
    # Ground for external ports can differ by 50mV from MCU ground.
    for v, ground, bias, series, contact, trace, leak, internal in itertools.product(
        [VLO, VHI], [-0.05, 0.05], pull, rs, [0, 0.1], [0, 1], [-1e-6, 1e-6], [30000.0, 50000.0]
    ):
        path = series + contact + trace
        eq = 1 / (1 / bias + 1 / internal)
        vr = (v / eq + ground / path + leak) / (1 / eq + 1 / path)
        low.append(vr)
        i1.append((vr - ground) / path)
        v_end = v + leak * eq
        released.append(v_end)
        rise.append(eq * c_hi * math.log((v_end - vr) / (v_end - 2)) * 1e6)
        decay.append(c_hi * math.log((VHI + 0.05 - vr) / (0.8 - vr)) / (1 / eq + 1 / path) * 1e6)
    for v, ground, bias, series, contact, trace, leak in itertools.product(
        [VLO, VHI], [-0.05, 0.05], bootpull, rs, [0, 0.1], [0, 1], [-1e-6, 1e-6]
    ):
        path = series + contact + trace
        vb = ((v + ground) / path + leak) / (1 / bias + 1 / path)
        high.append(vb)
        off.append(ground + leak * bias)
        i2.append((v + ground - vb) / path)
    peak = (VHI + 0.05) / min(rs)
    max_pulse_w = peak**2 * min(rs)
    rated_75 = 0.125 * (155 - 75) / (155 - 70)
    # Wider conservative inequalities also cover a weak/absent internal pull
    # and the opposite 50 mV reference offsets on the release transition.
    path = max(rs) + 1.1
    lower = (VLO - 0.05) / (max(pull) + path) - 1e-6
    v0 = VLO - 0.05 - max(pull) * 1e-6
    slow_release_us = max(pull) * c_hi * math.log(v0 / (v0 - 2)) * 1e6
    check(
        max(low) < 0.8
        and v0 > 2
        and max(off) < 0.28 * (VLO - 2) + 0.8
        and min(high) > 0.65 * VHI
        and peak < 0.05
        and min(lower, min(i1), min(i2)) >= 0.001
        and max_pulse_w < rated_75,
        "E_BUTTON_CORNERS",
    )
    return dict(
        nrst_corners=len(i1),
        boot_corners=len(i2),
        nrst_closed_max_v=max(low),
        nrst_released_min_v=min(released),
        boot0_asserted_min_v=min(high),
        boot0_deasserted_max_v=max(off),
        contact_nr_ma=[1e3 * min(i1), 1e3 * max(i1)],
        contact_boot_ma=[1e3 * min(i2), 1e3 * max(i2)],
        current_floor_without_internal_ma=1e3 * lower,
        peak_ma=1e3 * peak,
        pulse_max_mw=1e3 * max_pulse_w,
        series_rating_mw_if_body_75c=1e3 * rated_75,
        rise_2v_worst_us=max(rise),
        rise_2v_no_internal_bound_us=slow_release_us,
        fall_08v_worst_us=max(decay),
        settle_with_bounce_ms=5 + (max(decay) + 0.3) / 1000,
        scope="Signed 50 mV reference stress, +/-1 uA attached leakage, 0..1 ohm signal and 0..0.1 ohm initial switch, no added NRST capacitive drive. Assumes internal pull as a resistor, external debugging open-drain only. Actual switch-side parasitics, contact life and bounce not qualified.",
    )


def peripheral(d, mux, source):
    bom = d["schematic"]["bom"]
    led = led_model(bom)
    wires = control_paths(d)
    corners = contact_stress(bom)
    protected = "R9" in bom
    # 0.1 ohm contact resistance is an initial upper bound only. A 1 ohm
    # routing allowance is a disclosed sensitivity; it is not a copper extraction.
    additional = 1.0
    slo, shi = resistance(bom["R9"]) if protected else (0.0, 0.0)
    s2lo, s2hi = resistance(bom["R10"]) if protected else (0.0, 0.0)
    pmin, pmax = resistance(bom["R3"])
    up_weak = 1 / (1 / pmax + 1 / 50000)
    up_strong = 1 / (1 / pmin + 1 / 30000)
    irmin = VLO / (up_weak + shi + 0.1 + additional)
    irmax = VHI / (up_strong + slo)
    reset_low = VHI * (shi + 0.1 + additional) / (up_strong + shi + 0.1 + additional)
    cmin = 100e-9 * 0.9 * 0.85
    cmax = 100e-9 * 1.1 * 1.15
    # Maximum time from full rail to guaranteed low, using independent
    # conservative RC and final-voltage bounds for the closed switch.
    check(reset_low < 0.8, "E_RESET_LOW")
    down_us = (
        (shi + 0.1 + additional) * cmax * math.log((VHI - reset_low) / (0.8 - reset_low)) * 1e6
    )
    reset = dict(
        pull_ohm=[up_strong, up_weak],
        contact_ma=[irmin * 1000, irmax * 1000],
        low_v=reset_low,
        noise_low_margin_v=0.8 - reset_low,
        debug_open_drain_load_ma=1000 * VHI / up_strong,
        max_external_leakage_to_meet_2v_ua=(VLO - 2) / up_weak * 1e6,
        release_to_2v_us=[
            -r * c * math.log((v - 2) / (v - start)) * 1e6
            for r, c, v, start in [(up_strong, cmin, VHI, reset_low), (up_weak, cmax, VLO, 0)]
        ],
        decay_to_low_upper_us=down_us,
        min_stable_hold_after_bounce_us=down_us + 0.3,
        cap_energy_at_max_assumed_c_uj=0.5 * cmax * VHI**2 * 1e6,
        max_closing_current_ma=1000 * VHI / slo if protected else None,
        initial_series_max_mw=1000 * VHI**2 / slo if protected else None,
        min_total_series_ohm_to_bound_at_50ma=VHI / 0.05,
        timing="Hold NRST below 0.8 V for >300 ns after contact settling, including bounce up to 5 ms. Active low, external open drain only. 100 nF at NRST.",
        caveat="100 nF +/-10% and X7R +/-15% sensitivity, no aging, DC-bias, cable or probe load. No assumed pull-up drive inside NRST beyond the specified resistance.",
    )
    r0min, r0max = resistance(bom["R1"])
    _, r1max = resistance(bom["R2"])
    i0min = VLO / (r0max + 0.1 + s2hi + additional)
    i0max = VHI / (r0min + s2lo)
    boot = dict(
        normal="BOOT0=0, main flash",
        selected="BOOT0=1 and BOOT1=0, system memory",
        sample="Hold selection stable through reset and the fourth SYSCLK rising edge; bounce up to 5 ms; standby exit resamples straps",
        contact_ma=[i0min * 1000, i0max * 1000],
        boot0_closed_min_v=VLO * r0min / (r0min + 0.1 + s2hi + additional),
        boot0_relaxed_input_limits_v=[0.28 * (VLO - 2) + 0.8, 0.41 * (VHI - 2) + 1.3],
        boot0_asserted_min_at_1ua_v=VLO * r0min / (r0min + 0.1 + s2hi + additional)
        - 1e-6 * (s2hi + 0.1 + additional),
        max_closing_current_ma=1000 * VHI / s2lo if protected else None,
        allowed_boot0_off_leak_ua=(0.28 * (VLO - 2) + 0.8) / r0max * 1e6,
        boot1_low_if_1ua_v=r1max * 1e-6,
        caveat="BOOT0 excluded from 0.35/0.65 VDD production tests; bounds use standard simulated input limits. Verify leakage with actual environment.",
    )
    check(
        boot["boot0_asserted_min_at_1ua_v"]
        > max(boot["boot0_relaxed_input_limits_v"][1], 0.65 * VHI)
        and boot["boot1_low_if_1ua_v"] < 0.35 * VLO,
        "E_STRAP",
    )
    switches = min(irmin, i0min) >= 0.001 and max(irmax, i0max) <= 0.05
    pulse = protected and max(reset["max_closing_current_ma"], boot["max_closing_current_ma"]) <= 50
    ppm = 55 if bom["Y1"] == "ABM7-8.000MHZ-D2Y-T" else 105
    tree = clock_input(d, source, ppm)
    uart = uart_specs(mux, ppm, tree)
    if not tree["bound"]:
        fallback = dict(
            bound=False,
            mode="Separate historical PCLK engineering case only.",
            pclk1_hz=20_000_000,
            pclk2_hz=40_000_000,
            pre=1,
            multiplier=5,
            ahb=1,
            apb1=2,
            apb2=1,
        )
        uart["alternate_20_40"] = uart_specs(mux, ppm, fallback)["ports"]
    uart["io"] = dict(
        supply_v=[VLO, VHI],
        max_static_load_ma=8,
        max_cap_pf=50,
        vol_max_v=0.4,
        voh_min_v=VLO - 0.4,
        low_margin_v=0.35 * VLO - 0.4,
        high_margin_v=VLO - 0.4 - 0.65 * VHI,
        condition="3.3 V CMOS same-ground peer of equivalent thresholds; apply those rail limits at each pin; no backfeed or RS232 levels",
    )
    return dict(
        status="PASS" if switches and pulse and wires["within_one_ohm"] else "UNKNOWN",
        control_paths=wires,
        contact_corners=corners,
        scope="Hardware topology and declared electrical design conditions only; excludes brightness minimum, firmware, test probe and contact reliability.",
        mux_hardware_compatible=True,
        serial=uart,
        indicator=led,
        reset=reset,
        boot=boot,
        contacts_in_rated_resistive_range=switches,
        contacts_above_reference_current=min(irmin, i0min) > 10e-6,
        switch_peak_within_resistive_rating_screen=pulse if protected else None,
        series_resistor_present=protected,
        extra_ohm_assumption=additional,
        limitations=[
            "DC current below 1 mA rated test range; minimum reference is separately 10 uA at 1 V, no inferred hard operating floor"
        ]
        * (not switches)
        + ["No series element bounds closure current"] * (not protected)
        + [
            "50 mA is a resistive rating, not a repetitive capacitive pulse qualification",
            "LED minimum intensity at installed current not specified",
            "BOOT0 leakage not explicitly guaranteed by general GPIO table",
            "external clocks, probe loading, switch life and asynchronous bench operation not verified",
        ],
    )


def pads_dc(d, review):
    # Compare every declared source/sink pair against the same solved copper.
    # Two loads may share a feed pad but use distinct ground returns.
    conditions = d.get("physical", {}).get("cases", [])
    solved = review.get("power", {}).get("cases", [])
    if not solved or not conditions:
        return dict(status="UNKNOWN", cause="missing post-DFT load corners")
    check(len(solved) == len(conditions), "E_POWER_CASES")
    button = "R9" in d["schematic"]["bom"]
    nets = {p: k for k, ps in d["schematic"]["nets"].items() for p in ps}
    sources = {"VIN": ("J1.1", "J1.2"), "VCC": ("U1.5", "U1.2"), "VEXT": ("U3.5", "U3.2")}
    held_pairs = {("R3.1", "S1.2"), ("U2.48", "S1.2"), ("S2.1", "R1.2")}
    if button:
        check(
            any(
                tuple(load["sink"]) in held_pairs
                for q in conditions
                for load in q["conditions"]["loads"]
            ),
            "E_BUTTON_CORNERS",
        )
    supply = {"U2.9", "U2.24", "U2.36", "U2.48"}
    normal = {(k, RETURNS[k]) for k in supply | {"U2.1"}}
    rows = []
    for i, (q, record) in enumerate(zip(conditions, solved)):
        data = record["solved"]
        loads = q["conditions"]["loads"]
        check(
            data["board"] == d["key"]
            and record["index"] == i
            and len(data["terminals"]) == len(loads),
            "E_POWER_BIND",
            i,
        )
        # rail::audit omits the heat_model key only for its default Point variant.
        check(
            data["basis"] == q["conditions"]["basis"]
            and data["pitch_um"] == q["conditions"]["pitch_um"]
            and data.get("heat_model", "point") == q["conditions"]["heat_model"],
            "E_POWER_CONDITIONS",
            i,
        )
        feed = {}
        ground = {}
        actual = {}
        amps = 0
        drawn = 0
        seen = set()
        potentials = {}
        secondary = []
        voltages = {}
        power_w = 0.0
        regulated_a = 0.0
        for load, measurement in zip(loads, data["terminals"]):
            check(
                measurement["source"] == load["source"] and measurement["sink"] == load["sink"],
                "E_POWER_TERMINAL",
                i,
            )
            k, g = pair = tuple(load["sink"])
            src = tuple(load["source"])
            drive = load["voltage_v"]
            check(src == sources.get(nets.get(k)) and nets.get(g) == "GND", "E_POWER_DOMAIN", pair)
            check(
                math.isfinite(load["amps"])
                and load["amps"] > 0
                and math.isfinite(drive)
                and drive > 0,
                "E_POWER_UNITS",
                pair,
            )
            check(voltages.setdefault(src, drive) == drive, "E_SOURCE_V", src)
            v = measurement["actual_v"]
            loss = measurement["feed_mv"] + measurement["return_mv"]
            check(abs((drive - v) * 1e3 - loss) < 1e-5, "E_POWER_DROP", i)
            power_w += load["amps"] * loss * 1e-3
            if src != sources["VIN"]:
                regulated_a += load["amps"]
            # Index potentials by pin AND reference. S1.2 may be the return
            # for several loads. A different LDO has its own reference.
            for p, x in ((k, drive * 1e3 - measurement["feed_mv"]), (g, measurement["return_mv"])):
                check(abs(potentials.setdefault((p, src[1]), x) - x) < 1e-5, "E_POWER_REUSE", p)
            if pair in normal or pair in held_pairs:
                check(pair not in seen, "E_POWER_DUPLICATE", pair)
            seen.add(pair)
            if g.startswith("U2."):
                check(
                    src == sources["VCC"] and g in {RETURNS[p] for p in supply},
                    "E_POWER_REFERENCE",
                    i,
                )
                ground[g] = measurement["return_mv"]
                amps += load["amps"]
            if k.startswith("U2."):
                check(pair in normal or (button and pair in held_pairs), "E_VDD_PAD", pair)
                drawn += load["amps"]
                if pair in normal and k in supply:
                    feed[k] = potentials[(k, src[1])]
                    actual[k] = v
            if pair in held_pairs:
                secondary.append(
                    dict(
                        sink=list(pair),
                        current_ma=load["amps"] * 1e3,
                        actual_v=v,
                        feed_mv=measurement["feed_mv"],
                        return_mv=measurement["return_mv"],
                    )
                )
        if secondary:
            check(button and held_pairs <= seen, "E_BUTTON_PAIR", i)
        check(normal <= seen, "E_DROPPED_PAD", i)
        check(abs(regulated_a - record["regulation"]["load_a"]) <= 1e-9, "E_LOAD_REPORT", i)
        # Port power through the actual multi-source copper, including the
        # signed ground shift for every load. No extra via loss is added.
        residual = power_w - data["copper_w"]
        check(power_w >= 0 and abs(residual) <= 1e-10, "E_PORT_POWER", i)
        span = max(feed.values()) - min(feed.values())
        delta = max(ground.values()) - min(ground.values())
        good = (
            span <= 50
            and delta <= 50
            and all(2.4 <= v <= 3.6 for v in actual.values())
            and max(amps, drawn) <= 0.15
            and data["converged"]
        )
        rows.append(
            dict(
                index=i,
                feed_span_mv=span,
                ground_span_mv=delta,
                actual_v=actual,
                sampled_ground_ma=amps * 1e3,
                sampled_feed_ma=drawn * 1e3,
                closed_button_loads=secondary,
                regulated_load_a=regulated_a,
                port_copper_w=power_w,
                residual_w=residual,
                status="within_sampled_limits" if good else "outside_sampled_limits",
            )
        )
    return dict(
        rows=rows,
        scope="Separately reported samples. VDD3 to reset switch is an additional feed, not the U2.48 to U2.47 terminal voltage. Absolute limits are not operating points. Does not close M03-M05 or unseen pin current splits.",
    )


def power_counterexamples(d, review):
    if "R9" not in d["schematic"]["bom"]:
        return {}
    cases = d["physical"]["cases"]
    index, aux = next(
        (i, j)
        for i, c in enumerate(cases)
        for j, p in enumerate(c["conditions"]["loads"])
        if p["sink"] == ["U2.48", "S1.2"]
    )
    base = next(
        j
        for j, p in enumerate(cases[index]["conditions"]["loads"])
        if p["sink"] == ["U2.48", "U2.47"]
    )
    checks = {}
    for name, expected in [
        ("drop_vdd3", "E_DROPPED_PAD"),
        ("drop_nrst", "E_BUTTON_PAIR"),
        ("shared_feed_mismatch", "E_POWER_REUSE"),
        ("wrong_return", "E_VDD_PAD"),
        ("drop_held", "E_BUTTON_CORNERS"),
        ("wrong_load", "E_LOAD_REPORT"),
        ("port_loss", "E_PORT_POWER"),
    ]:
        draft = deepcopy(d)
        solved = deepcopy(review)
        loads = draft["physical"]["cases"][index]["conditions"]["loads"]
        readings = solved["power"]["cases"][index]["solved"]["terminals"]
        if name in ("drop_vdd3", "drop_nrst"):
            j = base if name == "drop_vdd3" else aux
            del loads[j], readings[j]
        elif name == "shared_feed_mismatch":
            readings[aux]["feed_mv"] += 0.1
            readings[aux]["actual_v"] -= 0.0001
        elif name == "wrong_return":
            loads[aux]["sink"] = ["U2.48", "R1.2"]
            readings[aux]["sink"] = ["U2.48", "R1.2"]
            reference = next(t["return_mv"] for t in readings if t["sink"] == ["S2.1", "R1.2"])
            readings[aux]["return_mv"] = reference
            readings[aux]["actual_v"] = (
                loads[aux]["voltage_v"] - (readings[aux]["feed_mv"] + reference) * 0.001
            )
        elif name == "wrong_load":
            loads[aux]["amps"] += 0.00001
        elif name == "port_loss":
            solved["power"]["cases"][index]["solved"]["copper_w"] += 1e-6
        else:
            for case, output in zip(draft["physical"]["cases"], solved["power"]["cases"]):
                loads = case["conditions"]["loads"]
                readings = output["solved"]["terminals"]
                for j in reversed(range(len(loads))):
                    if loads[j]["sink"] in [["R3.1", "S1.2"], ["U2.48", "S1.2"], ["S2.1", "R1.2"]]:
                        del loads[j], readings[j]
        try:
            pads_dc(draft, solved)
        except ValueError as exc:
            check(str(exc).startswith(expected), "E_WRONG_FAILURE", name)
            checks[name] = str(exc)
            continue
        raise ValueError("E_ACCEPTED " + name)
    return checks


def topology(d, pos, actual):
    projected = {}
    for route in d["routes"]:
        vias = []
        for h in route["vias"]:
            check(
                h["first"] == 1
                and h["last"] == 4
                and h["drill"] == "through"
                and h["finished"] >= 250,
                "E_VIA_KIND",
            )
            vias.append(h["at"])
        projected[route["net"]] = dict(route, vias=vias)
    graph = o.via_graph(pos, projected, actual)
    missing = {net: row["disconnected"] for net, row in graph.items() if row.get("disconnected")}
    check(not missing and not d.get("open") and d["ok"], "E_OPEN", missing)
    return graph


def evaluate(d, source=None):
    logic, pos, actual = pins(d)
    logic["centerline_connectivity"] = topology(d, pos, actual)
    details = ratings(d, actual)
    m14 = bypass(d, pos, actual)
    m08 = peripheral(d, logic["mux"], source)
    return dict(
        key=d["key"],
        m02=dict(
            erc=True,
            network=logic,
            ratings=details,
            unresolved=[
                dict(reference=k, mpn=v["mpn"], requires=v["conditions"]["requires"])
                for k, v in details["parts"].items()
                if v["conditions"].get("requires")
            ],
        ),
        m08=m08,
        m14=m14,
        measured=False,
        production=False,
        qualified=False,
        sources=SOURCES,
    )


def counterexamples(d):
    results = {}

    def test(name, mutate):
        copy = deepcopy(d)
        mutate(copy)
        check(copy != d, "E_NO_CASE", name)
        try:
            branch = evaluate(copy)
            if branch["m14"]["status"] == "FAIL":
                results[name] = "BYPASS_MISMATCH"
                return
        except (ValueError, o.dt.AuditError, AssertionError, RuntimeError) as exc:
            results[name] = str(exc)[:140]
            return
        raise ValueError("E_ACCEPTED " + name)

    def part(t, ref):
        return next(p for p in t["board"]["parts"] if p["id"] == ref)

    def pin_role(t, ref, pin, role):
        part(t, ref)["package"]["sites"][pin - 1][2] = role

    def switch(t, p):
        q = t["schematic"]["nets"]
        a = p + "_TX"
        b = p + "_RX"
        q[a], q[b] = q[b], q[a]

    def bulk(t):
        r = next(r for r in t["bypass"] if r[0] == "C9.1")
        r[1] = "U2.36"

    test(
        "open_uart",
        lambda t: next(r for r in t["routes"] if r["net"] == "UART2_RX").update(lines=[]),
    )
    test("tx_driver", lambda t: pin_role(t, "J4", 3, "output"))
    test("uart_swap", lambda t: switch(t, "UART1"))
    test("debug_direction", lambda t: pin_role(t, "U2", 37, "output"))
    test("strap_output", lambda t: pin_role(t, "U2", 20, "output"))
    test("led_swap", lambda t: part(t, "D1")["bind"].update({"1": "LIGHT", "2": "STATUS_N"}))
    test("missing_nr", lambda t: part(t, "J2")["bind"].pop("5"))
    test("changed_bypass", bulk)
    test("missing_analog", lambda t: t.update(bypass=[p for p in t["bypass"] if p[0] != "C6.1"]))
    test("bad_paste_role", lambda t: pin_role(t, "C1", 2, "source"))
    test("unpowered", lambda t: part(t, "U2")["bind"].pop("9"))
    test("split_grounds", lambda t: part(t, "U2")["bind"].update({"8": "VCC"}))
    if "R9" in d["schematic"]["bom"]:
        test("bypass_reset_limit", lambda t: part(t, "S1")["bind"].update({"1": "NRST"}))
        test("wrong_strap", lambda t: part(t, "R10")["bind"].update({"2": "BOOT1"}))
    if "U3" in d["schematic"]["bom"]:
        test("backfeed", lambda t: part(t, "J1")["bind"].update({"3": "VCC"}))
        test("wrong_domain", lambda t: part(t, "R8")["bind"].update({"1": "VCC"}))
    return results


def main():
    a = argparse.ArgumentParser(description=__doc__)
    source = a.add_mutually_exclusive_group(required=True)
    source.add_argument("--package", type=Path, help="With full CAM and assembly readback")
    source.add_argument("--design", type=Path, help="Intermediate only, no acceptance")
    a.add_argument("--logic", type=Path, help="Development netlist if absent from --design")
    a.add_argument("--out", required=True, type=Path)
    a.add_argument("--mutate", action="store_true")
    args = a.parse_args()
    if args.package:
        check(
            not args.logic and not args.out.resolve().is_relative_to(args.package.resolve()),
            "E_SCOPE",
        )
    args.out.mkdir(parents=True, exist_ok=True)
    try:
        path = args.package / "design.json" if args.package else args.design
        d = read(path.read_bytes())
        if args.logic:
            q = read(args.logic.read_bytes())
            logical = q.get("d", q)
            for k in ("schematic", "bypass"):
                check(k not in d, "E_DOUBLE_INPUT", k)
                d[k] = logical[k]
        source = read((args.package / "source.json").read_bytes()) if args.package else None
        result = evaluate(d, source)
        result.update(
            bound_package=bool(args.package),
            input_sha256=sha(path.read_bytes()),
            routes_sha256=route_digest(d),
        )
        if args.logic:
            result["logic_sha256"] = sha(args.logic.read_bytes())
        if args.package:
            checked = fab.inspect(args.package)
            review = read((args.package / "review.json").read_bytes())
            result["m02"]["pad_spread"] = pads_dc(d, review)
            if args.mutate and result["m02"]["pad_spread"].get("rows"):
                result["power_counterexamples"] = power_counterexamples(d, review)
            check(checked["key"] == result["key"], "E_BOARD")
            result.update(
                receipt_sha256=checked["package_sha256"],
                independent_drc=checked["nominal_geometry_ok"],
                fab_status=checked["fab"]["status"],
            )
        if args.mutate:
            result["counterexamples"] = counterexamples(d)
            result["clock_counterexamples"] = clock_counterexamples(
                d, source, result["m08"]["serial"]["clock_assumption_ppm"]
            )
        valid = True
    except (
        ValueError,
        o.dt.AuditError,
        RuntimeError,
        KeyError,
        StopIteration,
        TypeError,
        AssertionError,
        IndexError,
        OSError,
    ) as exc:
        result = dict(
            error=type(exc).__name__, message=str(exc)[:450], qualified=False, production=False
        )
        valid = False
    (args.out / "electrical.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf8"
    )
    print(
        json.dumps(
            {
                k: result.get(k)
                for k in [
                    "key",
                    "error",
                    "message",
                    "bound_package",
                    "independent_drc",
                    "fab_status",
                ]
            }
            | {k: result.get(k, {}).get("status") for k in ("m08", "m14")}
        )
    )
    if not valid:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
