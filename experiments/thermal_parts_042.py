"""Offline TI pin, land, conditional power and energy cross-checks, no runtime PDF dependency."""

import argparse
from copy import deepcopy
from hashlib import sha256
import heapq
import itertools
import json
import math
from pathlib import Path

ADC = "ADS7866IDBVR"
BUCK = "TPS62172DSGR"
CAN, RS, LDO = "TCAN332DR", "SN65HVD75DR", "TLV75533PDBVR"
L, CI, CO = "74437324022", "CGA4J1X5R1C106K125AC", "C2012X5R1A226M125AB"
BYPASS = "C0805C104K5RACTU"
HASH = {
    ADC: (
        "ads7866",
        "e08fd243b67ff6fc95b17e4e141e186c18b47c23ebdfdbf79a707960a5a6b89f",
    ),
    BUCK: (
        "tps62172",
        "8cb209c1347d758a96b072e260e6005607f12743be7735a1d1d8b58733fac6c6",
    ),
    CAN: (
        "tcan332",
        "4a5d57a1f312c389e029f83272f4ad293eda1e3325e089c5d33a1138d368cf87",
    ),
    RS: (
        "sn65hvd72",
        "90426f60b3a025ab48232672c7cdbede5ed118d56061eee13ec777f7af4a25f0",
    ),
    LDO: (
        "tlv755p",
        "45404def9a9117803716726ee36e84a4d53d93bc1e430b5c26859c97bc323438",
    ),
}


def need(ok, issue):
    if not ok:
        raise ValueError(issue)


def read(path):
    raw = path.read_bytes()
    need(
        sha256(raw).hexdigest() == path.with_suffix(".sha256").read_text().strip(),
        "catalog integrity: " + path.name,
    )
    return json.loads(raw)


def expect(obj, **fields):
    for name, val in fields.items():
        need(name in obj and obj[name] == val, "parameter " + name)


def reject(fn, label):
    try:
        fn()
    except ValueError:
        return label
    raise ValueError("undetected: " + label)


def vendor_check(folder):
    # Pin each original revision before inspecting the actual PDF table columns.
    import fitz

    for name, digest in HASH.values():
        need(
            sha256((folder / (name + ".pdf")).read_bytes()).hexdigest() == digest, name
        )
    with fitz.open(folder / "ads7866.pdf") as pdf:
        need(ADC in pdf[21].get_text(), "ADC ordering code")
        words = pdf[3].get_text("words")

        def x(w):
            return (w[0] + w[2]) / 2

        columns = {w[4]: x(w) for w in words if w[4] in ("MIN", "TYP", "MAX")}
        for value, column in [
            ("39", "TYP"),
            ("385", "TYP"),
            ("500", "MAX"),
            ("±1", "TYP"),
        ]:
            selected = [w for w in words if w[4] == value]
            need(
                len(selected) == 1
                and min(columns, key=lambda c: abs(columns[c] - x(selected[0])))
                == column,
                "SLAS465 p4 column " + value,
            )
    with fitz.open(folder / "tps62172.pdf") as pdf:
        need(
            BUCK in pdf[28].get_text()
            and all("DSG0008A" in pdf[p].get_text() for p in [33, 34, 35]),
            "DSG ordering or drawing",
        )
    return {"file_hashes": len(HASH), "column_checks": 4, "orderable_checks": 2}


def lands(mpn):
    # Reconstruct rows, pitch and envelopes from the TI land drawings.
    if mpn == ADC:
        count, span, pitch, w, h = 3, 2600, 950, 1100, 600
    else:
        count, span, pitch, w, h = 4, 1900, 500, 500, 250
    left = [[-span // 2, (count - 1 - 2 * i) * pitch // 2, w, h] for i in range(count)]
    pair = left + [[-x, -y, w, h] for x, y, w, h in left]
    if mpn == BUCK:
        pair.append([0, 0, 900, 1600])
    return pair


def geometry(part, mpn):
    pads = lands(mpn)
    expect(
        part,
        pads_um=pads,
        mask_clearance_um=50,
        mask_clearance_max_um=70,
        pins=[str(i + 1) for i in range(len(pads))],
        npth_um=[],
        origin="center",
    )
    need(not part.get("ep") and not part.get("pth_um"), "land type")
    gap = min(
        math.hypot(max(0, abs(x - a) - (w + s) / 2), max(0, abs(y - b) - (h + t) / 2))
        for (x, y, w, h), (a, b, s, t) in itertools.combinations(pads, 2)
    )
    need(gap >= 150 and gap - 2 * part["mask_clearance_um"] >= 80, "land gap or mask")
    if mpn == ADC:
        expect(
            part,
            package="DBV0006A",
            body_um=[3000, 3050],
            height_um=1450,
            functions=["REF/VDD", "GND", "VIN", "SCLK", "SDO", "CS_N"],
            roles=["power_in", "ground_in", "input", "input", "io", "input"],
        )
        need(not part.get("composite"), "unexpected ADC steel")
    else:
        expect(
            part,
            package="DSG0008A",
            body_um=[2100, 2100],
            height_um=800,
            functions=["PGND", "VIN", "EN", "AGND", "FB", "VOS", "SW", "PG", "EP"],
            roles=[
                "ground_in",
                "power_in",
                "input",
                "ground_in",
                "input",
                "input",
                "output",
                "output",
                "ground_in",
            ],
        )
        windows = [[0, -450, 900, 700], [0, 450, 900, 700]]
        expect(
            part, composite={"9": {"extra_copper_um": [], "paste_windows_um": windows}}
        )
    return {"gap_um": gap, "mask_web_um": gap - 100, "pins": len(pads)}


def converter(book, analog):
    """Check the standalone reviewed ADC even when its library contains no power parts."""
    a, cfg = book["parts"][ADC], book["interfaces"]
    stem, digest = HASH[ADC]
    expect(a, source_sha256=digest, source="https://www.ti.com/lit/ds/symlink/" + stem + ".pdf")
    expect(
        cfg["adc"],
        mpn=ADC,
        bypass_mpn=BYPASS,
        bits=12,
        frame_clocks=16,
        pin_map=dict(vdd=1, gnd=2, vin=3, sclk=4, sdata=5, cs_n=6, mandatory_nc=[]),
        min_sclk_hz=150000,
        max_sclk_hz=3400000,
        t_cycle_max_ns=6700,
        max_sps=200000,
        setup_min_ns=55,
        enable_max_ns=55,
        access_max_ns=140,
        hold_min_ns=10,
        hold_eoc_min_ns=7,
        release_max_ns=60,
        quiet_min_ns=10,
        cs_high_min_ns=10,
        sdata_load_pf_test=50,
        edge_ns_test=5,
        acquisition_min_ns=643,
        conversion_min_ns=3824,
        iq_test_ma=0.5,
        iq_test_v=3.6,
        iq_test_sps=200000,
        iq_test_sclk_hz=3400000,
        iq_target_max_ma=None,
    )
    expect(
        a["parameters"],
        bits=12,
        serial="tristate_output",
        reference="VDD",
        track_cap_pf_typ=12,
        input_parasitic_pf_typ=4,
        bypass_nf=100,
    )
    expect(
        a["limits"],
        model_voltage_v=[2.5, 3.6],
        ambient_c=[-40, 85],
        tue_lsb=3.5,
        input_leak_ua=1,
        cs_leak_ua_max=None,
        sdata_off_cap_pf=10,
        sdata_off_leak_ua=1,
        duty_pct=[40, 60],
    )
    need(
        [
            (p["vdd_v"], p["sps"], p["sclk_hz"], p["typ_ua"], p["max_ua"])
            for p in a["current"]
        ]
        == [
            (3.6, 200000, 3400000, 385, 500),
            (3.6, 20000, 3400000, 39, None),
            (3.0, 20000, 3400000, 35, None),
        ],
        "ADC current evidence",
    )
    expect(analog["parts"][BYPASS]["parameters"], c_f=1e-7)
    return geometry(a, ADC)


def catalog(book, analog, ddr, old):
    expect(book, schema="ThermalParts/1", axes="top_view_x_right_y_up", units="um")
    parts, cfg = book["parts"], book["interfaces"]
    for mpn, (stem, digest) in HASH.items():
        p = (parts if mpn in [BUCK, ADC] else old["parts"])[mpn]
        expect(
            p,
            source_sha256=digest,
            source="https://www.ti.com/lit/ds/symlink/" + stem + ".pdf",
        )
    expect(cfg["imports"], analog=[BYPASS], ddr=[L, CI, CO])
    b = parts[BUCK]
    adc_geometry = converter(book, analog)
    expect(
        cfg["buck"],
        mpn=BUCK,
        input_bypass_mpn=CI,
        output_bypass_mpn=CO,
        inductor=L,
        pin_map=dict(pgnd=1, input=2, enable=3, agnd=4, fb=5, vos=6, sw=7, pg=8, ep=9),
        input_v=[3, 17],
        output_v=3.3,
        rated_ma=500,
        frequency_hz_typ=2250000,
        pwm_initial_pct=[-3, 3],
        psm_initial_pct=[-3.5, 4],
        efficiency_min=None,
        output_uf=22,
        input_uf=10,
        inductor_uh=2.2,
    )
    expect(
        b["limits"],
        junction_c=[-40, 125],
        rated_ma=500,
        efficiency_min=None,
        switching_min_hz=None,
        loaded_output_accuracy_pct=None,
        iq_no_switch_max_ua=30,
    )
    expect(
        b["parameters"], ep_solder=True, pg_open_drain=True, fixed=True, fb_ground=True
    )
    lp = ddr["parts"][L]
    expect(
        lp["parameters"], l_h=2.2e-6, dcr_max_ohm=0.061, route_keepout_um=[2200, 2400]
    )
    for mpn, cf, rating in [(CI, 1e-5, 16), (CO, 22e-6, 10)]:
        expect(ddr["parts"][mpn]["parameters"], c_f=cf, dielectric="X5R")
        expect(ddr["parts"][mpn]["limits"], rated_v=rating, effective_f=None)
    expect(old["parts"][CAN]["limits"], i_cc_max_ma=60, dominant_max_ma_at_60_ohm=55)
    expect(old["parts"][RS]["limits"], i_cc_max_ma=None, transmit_no_load_max_ma=0.5)
    return {ADC: adc_geometry, BUCK: geometry(parts[BUCK], BUCK)}


def spi(sclk_hz=2e6, rate=20000.0, ext_pf=40.0, ext_ua=199.0, cs_phase=0.5):
    need(1e9 / 6700 <= sclk_hz <= 3.4e6 and 0 < rate <= 2e5, "SPI rates")
    need(0 <= ext_pf <= 50 - 10 and 0 <= ext_ua <= 200 - 1, "host+PCB SDO load")
    need(0 < cs_phase <= 0.5, "clock phase")
    t = 1e9 / sclk_hz
    first = cs_phase * t
    third = first + 2 * t
    final = first + 15 * t
    slot = 1e9 / rate / 2
    margins = dict(
        cs_setup=first - 55,
        acquire=third - 643,
        convert=final - third - 3824,
        cs_high=slot - 16 * t - 10,
        quiet=slot - final - 60 - 10,
        next_fall=t - 140,
        rise_after_fall=0.5 * t - 140,
    )
    need(min(margins.values()) >= 0, "SPI time margin")
    return dict(
        slot_ns=slot,
        aperture_ns=third,
        last_fall_ns=final,
        margins_ns=margins,
        min_hold_at_final_fall_ns=7,
        load_model="10 pF and 1 uA unselected. Remainder includes routes, host and connector.",
    )


def analog_budget(adc_ma, leakage_ua, pull_ohm=4700.0):
    # REF3433 and TLV9002 stresses aligned to historical 0..45 C, +30 K parts scenario.
    hi = 3.3 * (1 + (500 + 6 * 165 + 15 * (12 - 3.3) + 30 * 10) / 1e6)
    lo = 2 * 3.3 - hi
    pull_ma = 1000 * hi / (pull_ohm * 0.99 * 0.995)
    load = 2 * adc_ma + 2 * (85 + leakage_ua) / 1000 + 0.2 + pull_ma
    need(load <= 10 and adc_ma >= 0 and leakage_ua >= 0, "reference overload")
    total = (load + 0.095) * 5.25
    parts = {
        "adc_core_pair": 2 * adc_ma * lo,
        "input_buffer_pair": 2 * (85 + leakage_ua) * lo / 1000,
        "one_cs_pull": pull_ma * lo,
        "sdo_path": 0.2 * lo,
        "reference": (5.25 - lo) * load + 5.25 * 0.095,
    }
    need(abs(total - sum(parts.values())) < 1e-10, "analog energy")
    return dict(
        rail_v=lo, pull_stress_v=hi, load_ma=load, vin_mw=total, allocation_mw=parts
    )


def dual_budget(vin, vout, eff=None, line_v=None):
    # Preserve the original 60 and 50 mA stress. Do not infer current from bitrate.
    currents = {CAN: 60.0, RS: 50.0}
    need(4.75 <= vin <= 5.25 and 3 <= vout <= 3.6, "scenario rail")
    vods = [0.0, 0.0] if line_v is None else line_v
    p = {}
    remote = 0.0
    for (mpn, ma), vod in zip(currents.items(), vods, strict=True):
        need(
            0 <= vod <= vout and 1000 * vod / 60 <= ma,
            "line current exceeds rail allocation",
        )
        one_load = 1000 * vod**2 / 120
        p[mpn] = ma * vout - 2 * one_load
        p[mpn + "_local_shunt"] = one_load
        remote += one_load
    out = sum(currents.values()) * vout
    if eff is None:
        pin = vin * (sum(currents.values()) + 0.025)
    else:
        need(0 < eff <= 1, "efficiency")
        pin = out / eff
    p["conversion_inc_passives"] = pin - out
    residual = pin - math.fsum(p.values()) - remote
    need(abs(residual) < 1e-9 and min(p.values()) >= 0, "bus energy")
    return dict(
        vin_v=vin,
        v33_v=vout,
        efficiency_assumed=eff,
        pin_mw=pin,
        loss_mw=p,
        external_mw=remote,
        board_mw=sum(p.values()),
        balance_mw=residual,
    )


def budgets():
    old = analog_budget(1.7, 0.5)
    candidate = analog_budget(0.5, 1.0)
    dual = [dual_budget(5.25, 3.3, eta) for eta in [None, 0.7, 0.8, 0.9, 0.95]]
    # PSM transition sensitivity using typical PWM frequency. PSM is not fixed frequency.
    study = []
    for vin, vout, l_uh in itertools.product(
        [4.75, 5.25], [3.3 * 0.965, 3.3 * 1.04], [1.76, 2.64]
    ):
        pp_ma = 1000 * vout * (1 - vout / vin) / (2.25 * l_uh)
        study.append(pp_ma / 2)
    return dict(
        spi=spi(),
        analog_old=old,
        analog_stress=candidate,
        dual_no_export=dual,
        dual_differential_sensitivity=[
            dual_budget(5.25, 3.3, 0.9, pair) for pair in ([1.6, 1.5], [2.0, 2.0])
        ],
        buck_ccm_boundary_ma_at_2250khz=[min(study), max(study)],
        buck_high_rail_90pct=dual_budget(5.25, 3.3 * 1.04, 0.9),
        legacy_ldo_unmatched_rail_excess_mw=110 * 3.3 * 2 * 0.015,
        scope=[
            "Current, clock, temperature, bias and efficiency assumptions are not worst-case guarantees.",
            "These are component pressure and energy checks, not a thermal solution.",
            "Bus cases omit controls, wires, transitions and common-mode current. Equal 120 ohm shunts assumed only for line sensitivity.",
            "CAN continuous dominant is limited by DTO. RS485 at plain 60 ohms lacks a guaranteed 1.5 V or 50 mA bound.",
        ],
    )


def check_package(p, mpn, part):
    g = p["package"]
    expect(g, body=part["body_um"], height=part["height_um"])
    pads = lands(mpn)
    need(len(g["sites"]) == len(g["lands"]) == len(pads), "compiled pin count")
    for i, ((x, y, w, h), site) in enumerate(zip(pads, g["sites"], strict=True), 1):
        key = str(i)
        need(
            site[0] == site[4] == key
            and site[1] == part["functions"][i - 1]
            and site[3] == [x, y],
            "compiled site",
        )
        pad = g["lands"][key]
        expect(pad, rect=True, size=[w, h], mask=[w + 100, h + 100])
        if mpn == BUCK and i == 9:
            expect(
                pad,
                paste=[0, 0],
                paste_windows_um=[[0, -450, 900, 700], [0, 450, 900, 700]],
            )
        else:
            expect(pad, paste=[w, h])
            need(not pad.get("paste_windows_um"), "unexpected windows")
        need(
            not pad.get("extra_copper_um")
            and not pad.get("vip_um")
            and not any(pad.get("pth_um", [])),
            "unqualified copper or holes",
        )


def design_board(data):
    if data.get("stage") == "netlist":
        return data["request"]["board"]
    return data.get("solution", {}).get("board") or data["board"]


def converter_paths(data, devices):
    # Top-layer centerline witness only. No plane, via or pad-overlap shortcuts.
    def point(label):
        ref, n = label.split(".")
        dev = devices[ref]
        x, y = dev["package"]["sites"][int(n) - 1][3]
        for _ in range(dev["rot"] // 90):
            x, y = -y, x
        return dev["bind"][n], (x + dev["at"][0], y + dev["at"][1])

    def path(src, dst):
        net, u = point(src)
        other, v = point(dst)
        need(net == other, "converter path nets")
        segments = [
            (tuple(a), tuple(b))
            for route in data["solution"]["routes"]
            if route["net"] == net
            for a, b, layer in route["lines"]
            if layer == 1
        ]
        nodes = {u, v} | {p for line in segments for p in line}
        adj = {p: set() for p in nodes}
        for a, b in segments:
            pts = sorted(
                p
                for p in nodes
                if math.isclose(
                    math.dist(a, p) + math.dist(p, b), math.dist(a, b), rel_tol=1e-12
                )
            )
            for left, right in zip(pts, pts[1:]):
                adj[left].add(right)
                adj[right].add(left)
        visited = set()
        queue = [(0.0, u)]
        while queue:
            cost, p = heapq.heappop(queue)
            if p == v:
                return cost
            if p not in visited:
                visited.add(p)
                for q in adj[p] - visited:
                    heapq.heappush(queue, (cost + math.dist(p, q), q))
        return None

    return {
        a + "-" + b: path(a, b)
        for a, b in [
            ("UP.2", "CIN.1"),
            ("UP.1", "CIN.2"),
            ("UP.7", "LP.1"),
            ("LP.2", "COUT.1"),
            ("UP.6", "COUT.1"),
            ("UP.1", "UP.9"),
            ("UP.4", "UP.9"),
            ("UP.5", "UP.9"),
        ]
    }


def energy(data, model):
    if model == BUCK:
        coupled = data.get("coupled") or {}
        if data.get("conditional_screen") and coupled:
            need(
                coupled.get("ok")
                and coupled.get("converged")
                and coupled["max_rise_k"]
                <= data["recommended_conditions"]["max_rise_c"],
                "coupled thermal hold",
            )
        cond = (
            [data["recommended_conditions"]]
            if data.get("recommended_conditions")
            else []
        )
    else:
        cond = [row["conditions"] for row in data.get("physical", {}).get("cases", [])]
    total = []
    for row in cond:
        feed, *branches = row["loads"]
        p = feed["amps"] * feed["voltage_v"]
        need(
            all(w >= 0 for w in row["watts"].values())
            and math.isclose(sum(row["watts"].values()), p, abs_tol=1e-10),
            "thermal input energy",
        )
        if model == BUCK:
            eta = data["conversion"]["efficiency_assumed"]
            need(0 < eta <= 1, "converter efficiency")
            need(
                math.isclose(p * eta, 3.3 * 1.04 * sum(i["amps"] for i in branches)),
                "buck power corner",
            )
        else:
            for ref in ("U1", "U2"):
                need(
                    any(load["sink"] == [ref + ".1", ref + ".2"] for load in branches),
                    "ADC power mapping",
                )
        total.append(1000 * p)
    return total


def assembly(data, book):
    s = data["schematic"]
    b = s["bom"]
    inferred = {}
    for name, pins in [*s["nets"].items(), (None, s["nc"])]:
        need(name is None or name, "empty net")
        for pin in pins:
            need(pin not in inferred, "duplicate net or NC")
            inferred[pin] = name
    refboard = design_board(data)
    devices = {p["id"]: p for p in refboard["parts"]}
    need(
        len(devices) == len(refboard["parts"]) and set(devices) == set(b),
        "BOM completeness",
    )
    remaining = set(inferred)
    need(
        set(inferred)
        == {
            f"{ref}.{pin}"
            for ref, mpn in b.items()
            for pin in book["parts"][mpn]["pins"]
        },
        "incomplete or extra schematic terminal",
    )
    for ref, dev in devices.items():
        expect(dev, mpn=b[ref])
        for leaf, net in dev["bind"].items():
            pin = ref + "." + leaf
            need(
                pin in remaining and net and inferred[pin] == net,
                "PCB net disagreement",
            )
            remaining.remove(pin)
        if b[ref] in [ADC, BUCK]:
            check_package(dev, b[ref], book["parts"][b[ref]])
    need(remaining == set(s["nc"]), "missing bind")

    def refs(mpn):
        return sorted(k for k, v in b.items() if v == mpn)

    def unique(mpn):
        match = refs(mpn)
        need(len(match) == 1, "quantity " + mpn)
        return match[0]

    def pins(ref, n):
        seq = [f"{ref}.{i}" for i in range(1, n + 1)]
        need(all(label in inferred for label in seq), "incomplete pins " + ref)
        return [inferred[label] for label in seq]

    def on(ref, *seq):
        need(pins(ref, len(seq)) == list(seq), "pin map " + ref)

    def across(mpn, a, z, count):
        need(
            sum(set(pins(ref, 2)) == {a, z} for ref in refs(mpn)) == count,
            "network " + mpn,
        )

    vin, gnd = pins("JPWR", 2)
    need(vin and gnd and vin != gnd, "supply")
    if refs(ADC):
        need(len(refs(ADC)) == 2 and not refs(BUCK), "dual converter")
        ground, clock, data1, cs1, cs2, vref = pins("JSPI", 6)
        need(
            ground == gnd and len({vin, gnd, clock, data1, cs1, cs2, vref, None}) == 8,
            "logic separation",
        )
        on(unique("REF3433IDBVR"), gnd, gnd, vin, vin, vref, vref)
        buf = pins(unique("TLV9002IDR"), 8)
        need(
            buf[3] == gnd and buf[7] == vref and buf[0] == buf[1] and buf[5] == buf[6],
            "followers",
        )
        need(
            len(
                {
                    vin,
                    gnd,
                    clock,
                    data1,
                    cs1,
                    cs2,
                    vref,
                    buf[0],
                    buf[2],
                    buf[4],
                    buf[6],
                    None,
                }
            )
            == 12,
            "buffer nets",
        )
        for ref, cs, out in zip(refs(ADC), [cs1, cs2], [buf[0], buf[6]], strict=True):
            on(ref, vref, gnd, out, clock, data1, cs)
            across("CRCW08054K70FKEA", vref, cs, 1)
        across(BYPASS, vref, gnd, 3)
        across(BYPASS, vin, gnd, 1)
        across("C2012X7R1E105K125AB", vref, gnd, 1)
        for i, follower in enumerate([buf[2], buf[4]], 1):
            raw, ret = pins("J" + str(i), 2)
            need(ret == gnd and raw != follower and raw is not None, "connector return")
            on("R" + str(i), raw, follower)
            on("C" + str(i), follower, gnd)
        need(pins("J1", 2)[0] != pins("J2", 2)[0], "ADC separation")
        metrics = data["electrical"]
        timing = metrics["spi"]
        independent = spi(sclk_hz=timing["sclk_hz"], rate=data["rate_hz"])
        expect(timing, valid_rising_edges=[4, 15], capture_edge="rising")
        for attr, key in [
            ("acquisition", "acquire"),
            ("conversion", "convert"),
            ("first", "cs_setup"),
            ("quiet", "quiet"),
        ]:
            need(
                abs(timing[attr + "_margin_ns"] - independent["margins_ns"][key])
                < 1e-6,
                "SPI " + attr,
            )
        need(
            math.isclose(metrics["adc_ma"], 0.5)
            and math.isclose(metrics["external_sdata_budget_ua"], 199),
            "ADC stress",
        )
        model = ADC
    else:
        vcc, ret = pins("JTEST", 2)
        supply = unique(BUCK)
        need(
            refboard["rules"]["routing_keepout"][unique(L)]
            == book["parts"][L]["parameters"]["route_keepout_um"],
            "choke keepout",
        )
        sw = pins(supply, 9)[6]
        need(ret == gnd and len({vcc, sw, gnd, vin, None}) == 5, "supply separation")
        need(not refs(LDO), "multiple regulators")
        on(supply, gnd, vin, vin, gnd, gnd, vcc, sw, None, gnd)
        across(L, sw, vcc, 1)
        need(
            set(s["nets"][sw])
            == {
                supply + ".7",
                unique(L) + (".1" if pins(unique(L), 2)[0] == sw else ".2"),
            },
            "SW domain",
        )
        across(CI, vin, gnd, 1)
        across(CO, vcc, gnd, 1)
        across(BYPASS, vcc, gnd, 2)
        _, ctx, crx = pins("JLC", 3)
        _, rtx, rrx, direction = pins("JLR", 4)
        cplus, cminus, cg = pins("JBC", 3)
        rplus, rminus, rg = pins("JBR", 3)
        need(cg == rg == pins("JLC", 3)[0] == pins("JLR", 4)[0] == gnd, "logic return")
        need(
            len(
                {
                    vin,
                    gnd,
                    vcc,
                    sw,
                    ctx,
                    crx,
                    rtx,
                    rrx,
                    direction,
                    cplus,
                    cminus,
                    rplus,
                    rminus,
                    None,
                }
            )
            == 14,
            "mixed domains",
        )
        on(unique(CAN), ctx, gnd, vcc, crx, None, cminus, cplus, None)
        on(unique(RS), rrx, direction, direction, rtx, gnd, rplus, rminus, vcc)
        for ref, plus, minus in [("JTC", cplus, cminus), ("JTR", rplus, rminus)]:
            node, low = pins(ref, 2)
            need(
                low == minus and node not in [low, plus, vin, gnd, vcc, sw, None],
                "shunt",
            )
            across("TNPW1206120RBEEA", node, plus, 1)
            need(len(s["nets"][node]) == 2, "termination leakage path")
        for a, z in [(ctx, vcc), (rtx, vcc), (direction, gnd)]:
            across("CRCW08054K70FKEA", a, z, 1)
        model = BUCK
    return {
        "mpn": model,
        "parts": len(b),
        "nets": len(s["nets"]),
        "nc": len(s["nc"]),
        "design_status": data.get("status"),
        "supply_mw_checked": energy(data, model),
        "top_centerline_um": converter_paths(data, devices)
        if model == BUCK and data.get("solution", {}).get("routes")
        else None,
        "evidence": "BOM, port map, new land geometry and explicit power connections only",
    }


def copper_audit(data, library):
    """Connectivity of the local top-layer components, not plane connectivity."""
    from shapely.geometry import Point, LineString, box
    from shapely.ops import unary_union

    board = data["solution"]["board"]
    routes = data["solution"]["routes"]
    need(
        "1" not in board["planes"] and not board["probes"],
        "unsupported top pour or probe",
    )
    need(all(not p["bottom"] for p in board["parts"]), "top assembly only")
    need(
        not board.get("width") and all(not r.get("width_um") for r in routes),
        "uniform width only",
    )
    devices = {p["id"]: p for p in board["parts"]}

    def copper(net):
        pads = {}
        for ref, p in devices.items():
            g = p["package"] or library[p["mpn"]]
            for num, _, _, (x, y), key in g["sites"]:
                if p["bind"].get(num) != net:
                    continue
                land = g["lands"][key]
                need(
                    land["rect"]
                    and not land.get("extra_copper_um")
                    and not land.get("vip_um")
                    and not any(land.get("pth_um", [])),
                    "unsupported local land",
                )
                w, h = land["size"]
                for _ in range(p["rot"] // 90):
                    x, y, w, h = -y, x, h, w
                x += p["at"][0]
                y += p["at"][1]
                pads[ref + "." + num] = box(x - w / 2, y - h / 2, x + w / 2, y + h / 2)
        tracks = []
        vias = []
        for r in routes:
            if r["net"] != net:
                continue
            need(not r.get("probe"), "unsupported route probe")
            for a, b, layer in r["lines"]:
                if layer == 1:
                    tracks.append(LineString([a, b]).buffer(board["line"] / 2, 32))
            for v in r["vias"]:
                if v["first"] == 1:
                    vias.append((v, Point(v["at"]).buffer(v["land"] / 2, 32)))
        return pads, tracks, vias

    def island(poly, pad):
        pieces = list(poly.geoms) if hasattr(poly, "geoms") else [poly]
        hits = [piece for piece in pieces if piece.intersection(pad).area > 1e-6]
        need(len(hits) == 1, "fragmented centered pad")
        return hits[0]

    def inspect(net, hub, ends):
        pads, tracks, vias = copper(net)
        full = unary_union([*pads.values(), *tracks, *(disk for _, disk in vias)])
        main = island(full, pads[hub])
        # Cutting out just the intended junction exposes premature plane
        # connections, including a branch crossing a pad away from its center.
        cut = full.difference(pads[hub])
        exits = [v for v, disk in vias if main.intersection(disk).area > 1e-6]
        results = {}
        for pin in ends:
            branch = island(cut, pads[pin])
            outside = sorted(
                q
                for q, p in pads.items()
                if q not in (pin, hub) and branch.intersection(p).area > 1e-6
            )
            taps = [v["at"] for v, p in vias if branch.intersection(p).area > 1e-6]
            direct = main.intersection(pads[pin]).area > 1e-6 and not taps
            results[pin] = dict(
                via_free_to_hub=direct,
                other_pads_before_hub=outside,
                via_taps_before_hub=taps,
            )
        exits_hit_hub = any(
            Point(v["at"]).distance(pads[hub]) <= v["tool"] / 2 for v in exits
        )
        return dict(
            hub=hub,
            branches=results,
            hub_component_vias=[v["at"] for v in exits],
            hole_on_hub=exits_hit_hub,
            separate_to_hub=all(
                q["via_free_to_hub"] and not q["other_pads_before_hub"]
                for q in results.values()
            ),
        )

    need(
        devices["UP"]["mpn"] == BUCK and devices["COUT"]["mpn"] == CO,
        "converter labels",
    )
    vos_net, ret_net = (devices["UP"]["bind"][pin] for pin in ("6", "9"))
    vos = inspect(vos_net, "COUT.1", ["UP.6"])
    ground = inspect(ret_net, "UP.9", ["UP.1", "UP.4", "UP.5"])
    vos_ok = vos["separate_to_hub"] and not vos["hole_on_hub"]
    ep_ok = (
        ground["separate_to_hub"]
        and len(ground["hub_component_vias"]) == 1
        and not ground["hole_on_hub"]
    )
    return dict(
        vos=vos,
        ground=ground,
        vos_local=vos_ok,
        ep_star_single_escape=ep_ok,
        scope="Top copper only. Tests cuts at land boundaries. No loop impedance, current sharing, remote plane path, magnetic coupling or assembly qualification.",
    )


def audit_assembly(data, book, library=None):
    report = assembly(data, book)
    key = report["mpn"]
    ref = next(k for k, v in data["schematic"]["bom"].items() if v == key)

    def change(variant):
        changed = deepcopy(data)
        board = design_board(changed)
        dev = next(p for p in board["parts"] if p["id"] == ref)
        if variant == "swap":
            # Corrupt both graphs so cross-representation equality alone is not enough.
            a, b = ("4", "5") if key == ADC else ("6", "7")
            wires = dev["bind"]
            for leaf, opposite in ((a, b), (b, a)):
                members = changed["schematic"]["nets"][wires[leaf]]
                members[members.index(f"{ref}.{leaf}")] = f"{ref}.{opposite}"
            wires[a], wires[b] = wires[b], wires[a]
        elif variant == "mask":
            dev["package"]["lands"]["1"]["mask"][0] += 50
        elif variant == "duplicate":
            changed["schematic"]["nc"].append(ref + ".1")
        else:
            dev["package"]["lands"][str(len(lands(key)))]["paste"] = [900, 1600]
        assembly(changed, book)

    report["injections"] = [
        reject(lambda: change(k), k) for k in ["swap", "mask", "duplicate", "steel"]
    ]
    if key == BUCK and data.get("coupled") and data.get("recommended_conditions"):
        report["model_rises_k"] = [data["rise_c"], data["coupled"]["max_rise_k"]]
        broken = deepcopy(data)
        broken["conditional_screen"] = True
        broken["coupled"].update(ok=True, converged=True)
        broken["coupled"]["max_rise_k"] = (
            broken["recommended_conditions"]["max_rise_c"] + 1e-3
        )
        report["injections"].append(
            reject(lambda: energy(broken, BUCK), "coupled_hold")
        )
    if library is not None and key == BUCK:
        report["top_copper"] = copper_audit(data, library)
        faults = []
        for pin, metric in [
            ("6", "vos_local"),
            ("1", "ep_star_single_escape"),
            ("9", "ep_star_single_escape"),
        ]:
            if not report["top_copper"][metric]:
                continue
            broken = deepcopy(data)
            dev = next(p for p in design_board(broken)["parts"] if p["id"] == ref)
            x, y = dev["package"]["sites"][int(pin) - 1][3]
            for _ in range(dev["rot"] // 90):
                x, y = -y, x
            routes = broken["solution"]["routes"]
            edit = next(r for r in routes if r["net"] == dev["bind"][pin])
            via = deepcopy(
                next(v for r in routes for v in r["vias"] if v["first"] == 1)
            )
            via["at"] = [x + dev["at"][0], y + dev["at"][1]]
            edit["vias"].append(via)
            need(not copper_audit(broken, library)[metric], "missed tap at " + pin)
            faults.append("via_on_" + ref + "." + pin)
        report["copper_faults_detected"] = faults
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path, default=Path("library"))
    parser.add_argument("--parts", type=Path)
    parser.add_argument("--vendor-dir", type=Path)
    parser.add_argument("--assembly", type=Path, action="append", default=[])
    parser.add_argument(
        "--copper",
        action="store_true",
        help="Independent Shapely check of top-side buck branches",
    )
    args = parser.parse_args()
    book = read(args.parts or args.library / "thermal_parts" / "parts.json")
    old = [read(args.library / f / "parts.json") for f in ("analog", "ddr", "can485")]
    result = {
        "cards": catalog(book, *old),
        "budgets": budgets(),
        "measured": False,
        "qualified": False,
        "release": False,
        "pdf_check": None,
    }
    if args.vendor_dir:
        result["pdf_check"] = vendor_check(args.vendor_dir)
    bad = []
    for path, wrong in [
        (["parts", ADC, "source_sha256"], ""),
        (["interfaces", "adc", "pin_map", "gnd"], 7),
        (["parts", ADC, "pads_um", 0, 0], 1300),
        (["interfaces", "adc", "bypass_mpn"], CI),
        (["interfaces", "adc", "release_max_ns"], 7),
        (["parts", ADC, "current", 1, "max_ua"], 39),
        (["parts", ADC, "limits", "cs_leak_ua_max"], 1),
        (["interfaces", "buck", "pin_map", "ep"], 8),
        (["interfaces", "buck", "inductor"], "74437349100"),
        (["parts", BUCK, "composite", "9", "paste_windows_um", 0, 3], 900),
        (["parts", BUCK, "limits", "efficiency_min"], 0.95),
        (["parts", BUCK, "limits", "switching_min_hz"], 2250000),
        (["parts", BUCK, "limits", "loaded_output_accuracy_pct"], 3),
    ]:
        modified = deepcopy(book)
        node = modified
        for field in path[:-1]:
            node = node[field]
        node[path[-1]] = wrong
        bad.append(reject(lambda: catalog(modified, *old), ".".join(map(str, path))))
    bad.extend(
        [
            reject(lambda: spi(ext_pf=41), "SDO_C"),
            reject(lambda: spi(ext_ua=200), "SDO_I"),
            reject(lambda: spi(rate=65000), "slot"),
            reject(lambda: spi(cs_phase=0.05), "setup"),
            reject(lambda: dual_budget(5.25, 3.3, 0.9, [2.0, 3.1]), "RS_current"),
            reject(lambda: dual_budget(5.25, 3.3, 1.01), "efficiency"),
        ]
    )
    result["injections_rejected"] = bad
    merged = deepcopy(book)
    for library in old:
        for mpn, part in library["parts"].items():
            merged["parts"].setdefault(mpn, part)
    hdi = None
    if args.copper:
        folder = args.library / "hdi"
        hdi = json.loads((folder / "index.json").read_bytes())["entries"] | json.loads(
            (folder / "parts23.json").read_bytes()
        )
    result["assemblies"] = [
        audit_assembly(json.loads(path.read_bytes()), merged, hdi)
        for path in args.assembly
    ]
    if args.copper:
        need(
            any("top_copper" in item for item in result["assemblies"]),
            "--copper needs routed buck assembly",
        )
    print(json.dumps(result, allow_nan=False, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
