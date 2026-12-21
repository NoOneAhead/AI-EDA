"""Offline package, pin, schematic and advisory geometry audit for a single x16 DDR3L bank."""

import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import json
import math
import re
from pathlib import Path


MPU = "AM3358BZCZ100"
MEM = "AS4C128M16D3L-12BCN"
PMIC = "TPS65217DRSLR"
OSC = "SiT8008BI-21-18E-24.000000D"
ORACLES = {
    MPU: "4329ab92c32dd8214cd59819c2e78e3b73f4fe0182d12791af84d92def89194f",
    MEM: "cd83f82c03d77dede9ee398ab0886c5c8087e97154b76eb519961d0f28fc2922",
}
PDF = {
    MPU: "ec145b6b19a7ff35118bb0ec06b5ae9c51aa97ccdf4da935f2176d9168af0205",
    MEM: "ef49eb5d87ba40629eef5cf244afdb7aa13302abadffb9f190d23df0f403387a",
    PMIC: "2de40c068b123c9dd77bee69d41164725df89c13e2b3c15719412d98f531d5e3",
    OSC: "fcdbddbb6ff5c9c44edcd70ca2d8271387afa87538ba97f6e42122180c7a8bab",
}
PMIC_PINS = """VLDO2 VINLDO VLDO1 BAT BAT BAT_SENSE SYS SYS PWR_EN AC TS USB nWAKEUP MUX_IN NC MUX_OUT NC VIO VDCDC1 L1 VIN_DCDC1 VIN_DCDC2 L2 VDCDC2 PB_IN PGOOD SDA SCL VDCDC3 PGND L3 VIN_DCDC3 ISINK2 ISINK1 ISET1 ISET2 L4 FB_WLED LS1_IN LS1_OUT AGND LS2_IN LS2_OUT nRESET nINT LDO_PGOOD BYPASS INT_LDO EP""".split()


def require(condition, rule, arg=""):
    if not condition:
        raise ValueError(f"{rule} {arg}".rstrip())


def unique(items):
    d = dict(items)
    require(len(d) == len(items), "duplicate_key")
    return d


def loads(raw):
    return json.loads(
        raw,
        object_pairs_hook=unique,
        parse_constant=lambda arg: require(False, "nonfinite", arg),
    )


def reference(path, expected=None):
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    require(
        digest == (expected or path.with_suffix(".sha256").read_text().strip()),
        "checksum",
        path,
    )
    return loads(raw)


def oracle_check(book, oracles):
    api = book["interfaces"]
    require(
        (book["schema"], book["units"], book["axes"])
        == ("DdrParts/1", "um", "top_view_x_right_y_up"),
        "schema",
    )
    for key, mpn, n, body, height in [
        ("mpu", MPU, 324, [15100, 15100], 1400),
        ("ddr", MEM, 96, [9100, 13100], 1200),
    ]:
        chip = api[key]
        pkg = chip["package"]
        expected = oracles[mpn]
        require(
            chip["mpn"] == mpn
            and pkg["source"]["sha256"] == PDF[mpn]
            and pkg["source"]["ref"].startswith("https://"),
            "source",
            mpn,
        )
        require(
            chip["pitch_um"] == 800
            and chip["ball_count"]
            == len(chip["balls"])
            == len(pkg["sites"])
            == len(expected)
            == n
            and pkg["body"] == body
            and pkg["height"] == height,
            "bga",
            mpn,
        )
        actual = unique([(b, [*at, name]) for b, name, _, at, _ in pkg["sites"]])
        require(
            actual == expected and len({tuple(v[:2]) for v in actual.values()}) == n,
            "oracle",
            mpn,
        )
        require(
            pkg["lands"]
            == {
                "ball": {
                    "size": [400, 400],
                    "rect": False,
                    "smd": False,
                    "mask": [500, 500],
                    "paste": [400, 400],
                }
            },
            "land",
            mpn,
        )
        for b, name, role, _, group in pkg["sites"]:
            entry = chip["balls"][b]
            require(
                entry["name"] == name
                and entry["role"] == role
                and group == "ball"
                and entry["physical"].split("/")[0] == name,
                "ball",
                b,
            )
            needed = (
                name != "NC"
                if mpn == MEM
                else name.startswith(("VSS", "VDD", "DDR_"))
                and name not in ("DDR_A14", "DDR_A15", "VDD_MPU_MON")
            )
            require(
                chip["required"].get(b) == (name if needed else None), "required", b
            )
    require(
        api["ddr"]["balls"]["L7"]["physical"] == "A10/AP"
        and api["ddr"]["balls"]["N7"]["physical"] == "A12/BC#",
        "address_alias",
    )


def pmic_pads():
    # Map TI p.93 from pin 1 at lower left to pin 1 at upper left.
    span = range(2200, -2201, -400)
    return (
        [[-2975, y, 850, 200] for y in span]
        + [[-x, -2975, 200, 850] for x in span]
        + [[2975, -y, 850, 200] for y in span]
        + [[x, 2975, 200, 850] for x in span]
        + [[-225, 225, 4050, 4050]]
    )


def order_options(book, extra):
    """Merge the separately signed programmable family without shadowing shared parts."""
    original = book["interfaces"]["clock"]["mpn"]
    ref = extra["interfaces"]["clock"]
    codes = ref["project_candidates"]
    more = extra["parts"]
    require(extra["schema"] == "DdrReferenceOptions/1" and extra["units"] == "um"
            and extra["axes"] == book["axes"] and codes and codes[0] == original == ref["mpn"]
            and len(codes) == len(more) + 1 and set(codes[1:]) == more.keys()
            and more.keys().isdisjoint(book["parts"]), "clock_options")
    book["parts"].update(more)
    book["interfaces"]["clock"] = deepcopy(ref)
    for code in codes:
        book["interfaces"]["clock"]["mpn"] = code
        oscillator(book)
    book["interfaces"]["clock"]["mpn"] = original


def bind_oscillator(book, bom):
    # The installed order code determines the clock, even on a historical board.
    ref = book["interfaces"]["clock"]
    candidates = ref.get("project_candidates", [OSC])
    selected = [mpn for mpn in bom.values() if mpn in candidates]
    require(len(selected) == 1 and selected[0] in book["parts"], "clock_bom")
    ref["mpn"] = selected[0]


def oscillator(book):
    ref = book["interfaces"]["clock"]
    mpn = ref["mpn"]
    order = re.fullmatch(r"SiT8008BI-21-18E-([1-9][0-9]{0,2})\.([0-9]{6})D", mpn)
    require(order and mpn in ref.get("project_candidates", [OSC]), "clock_order")
    hz = int("".join(order.groups()))
    item = book["parts"][mpn]
    x = item["parameters"]
    require(item["source_sha256"] == PDF[OSC] and x["frequency_hz"] == hz
            and x["stability_ppm"] == 20 and x["supply_v"] == 1.8
            and item["functions"] == ["OE", "GND", "OUT", "VDD"]
            and item["limits"]["jitter_pp_24mhz_ps"] is None, "clock")
    # TI SPRS717L table 6-4. Compare integer endpoints to include cross terms.
    if mpn != OSC:
        require(ref["source_sha256"] == PDF[MPU] and ref["reference_hz"] == 24_000_000
                and ref["reference_tolerance_ppm"] == 50
                and all(item[k] == book["parts"][OSC][k] for k in (
                    "pins", "functions", "roles", "pads_um", "body_um", "height_um", "limits"
                )), "clock_source")
    require(24_000_000 * 999_950 <= hz * 999_980
            and hz * 1_000_020 <= 24_000_000 * 1_000_050, "clock_input")
    return x


def parts_check(book):
    data = book["parts"]
    api = book["interfaces"]
    for key, mpn in [("pmic", PMIC)]:
        require(
            api[key]["mpn"] == mpn and data[mpn]["source_sha256"] == PDF[mpn],
            "source",
            mpn,
        )
    p = data[PMIC]
    require(
        p["functions"] == PMIC_PINS
        and p["pads_um"] == pmic_pads()
        and p["mask_clearance_um"] == 50
        and p["body_um"] == [6150, 6150]
        and p["height_um"] == 1000,
        "pmic_package",
    )
    require(
        p["ep"]
        == dict(
            pin=49,
            mask_clearance_min_um=50,
            paste_array=[3, 3],
            paste_square_um=1050,
            paste_pitch_um=1350,
        ),
        "pmic_stencil",
    )
    require(
        p["guide_sha256"]
        == "ae482aefe3454036021a8e4a4e4b8b1cbf2d987a3ac4896483f01b05e920b3b0",
        "pmic_guide",
    )
    require(
        api["pmic"]["rails_v"]
        == dict(
            DCDC1=1.35, DCDC2=1.1, DCDC3=1.1, LDO1=1.8, LDO2=3.3, LDO3=1.8, LDO4=3.3
        )
        and p["limits"]["ac_max_a"] == 2.5
        and p["limits"]["dcdc_ma"] == [1200] * 3
        and p["limits"]["ldo_ma"] == [100, 100, 400, 400],
        "power",
    )
    require(
        api["pmic"]["ldo34_c_out_uf"] == [8, 12]
        and api["pmic"]["dcdc_c_out_min_uf"] == 10
        and api["pmic"]["dcdc_c_out_typ_uf"] == 22,
        "output_capacitance",
    )
    aux = api["aux_ldo"]
    require(
        aux["v18"] == "TLV75518PDBVR"
        and aux["v33"] == "TLV75533PDBVR"
        and aux["startup_typ_us"] == 550
        and aux["startup_max_us"] is None
        and aux["rise_max_us"] is None
        and aux["en_high_min_v"] == 1
        and aux["en_low_max_v"] == 0.3,
        "auxiliary",
    )
    oscillator(book)
    r = api["passives"]
    precision = data[r["r240_precision"]]
    require(
        r["r240_precision"] == "TNPU0402240RAZEP00"
        and precision["parameters"]
        == dict(r_ohm=240, tolerance_pct=0.05, tcr_ppm_per_k=5)
        and precision["identity_basis"] == "manufacturer_order_code",
        "precision_resistor",
    )
    for k, value in {
        "r49_9": 49.9,
        "r240": 240,
        "r1k": 1000,
        "r4k7": 4700,
        "r100k": 100000,
        "r10k": 10000,
    }.items():
        record = data[r[k]]
        require(
            record["parameters"]["r_ohm"] == value
            and record["parameters"]["tolerance_pct"] <= 0.1
            and record["parameters"]["tcr_ppm_per_k"] == 25
            and record["limits"]["rated_w_70c"] >= 0.02,
            "resistor",
            k,
        )
    for k, c in {"c100n": 1e-7, "c10n": 1e-8, "c10u": 1e-5, "c22u": 22e-6}.items():
        record = data[r[k]]
        require(
            record["parameters"]["c_f"] == c
            and record["limits"]["rated_v"] >= 5.25
            and record["limits"]["effective_f"] is None,
            "mlcc",
            k,
        )
    induct = data[r["l2u2"]]
    require(
        induct["parameters"]["l_h"] == 2.2e-6
        and induct["route_keepout_um"]
        == induct["parameters"]["route_keepout_um"]
        == [2200, 2400],
        "inductor",
    )


def speed_check(book):
    a = book["interfaces"]
    d = a["ddr"]["limits"]
    cpu = a["mpu"]["limits"]
    rails = a["pmic"]["rails_v"]
    require(
        d["width"] == cpu["ddr_width"] == 16
        and d["capacity_mib"] == 128 * 16 // 8
        and d["rated_mtps"] == cpu["ddr_speed_grade_min_mtps"] == 1600,
        "memory",
    )
    require(
        d["supply_v"] == [1.283, 1.45]
        and d["nominal_v"] == rails["DCDC1"] == 1.35
        and d["normal_case_c"] == [0, 85]
        and d["extended_refresh_us"] == 3.9,
        "condition",
    )
    hz = cpu["ddr_clock_hz"]
    require(cpu["ddr_mtps"] == 2 * hz / 1e6 == 800, "transfer")
    t = 1e9 / hz
    require(
        d["tck_cl6_cwl5_ns"] == [2.5, 3.3]
        and d["tck_upper_exclusive"]
        and 2.5 <= t < 3.3
        and d["taa_ns"] == [13.75, 20]
        and 13.75 <= 6 * t <= 20,
        "timing",
    )
    source = oscillator(book)
    ppm = source["stability_ppm"]
    center = t * 24_000_000 / source["frequency_hz"]
    tight = center / (1 + ppm / 1e6)
    slow = center / (1 - ppm / 1e6)
    lo, hi = cpu["ddr_tck_ns"]
    require(
        [lo, hi] == [2.5, 3.3]
        and d["tck_by_cl_cwl_ns"]
        == [
            [5, 5, 3.0, 3.3],
            [6, 5, 2.5, 3.3],
            [7, 6, 1.875, 2.5],
            [8, 6, 1.875, 2.5],
            [9, 7, 1.5, 1.875],
            [10, 7, 1.5, 1.875],
            [11, 8, 1.25, 1.5],
        ],
        "timing_bins",
    )
    bins = []
    for cl, cwl, lower, upper in d["tck_by_cl_cwl_ns"]:

        def supported(period):
            return lower <= period < upper and 13.75 <= period * cl <= 20

        bins.append(
            dict(
                cl=cl,
                cwl=cwl,
                nominal_memory=supported(t),
                osc_corners_memory=[supported(v) for v in (tight, slow)],
                nominal_system=supported(t) and lo <= t <= hi,
                osc_corners_system=all(
                    lo <= v <= hi and supported(v) for v in (tight, slow)
                ),
            )
        )
    return dict(
        mtps=2 * hz / 1e6,
        capacity_mib=d["capacity_mib"],
        cycle_ns=t,
        cl=6,
        cwl=5,
        min_cycles={
            k: math.ceil(d[k] / t)
            for k in ["trcd_min_ns", "trp_min_ns", "trc_min_ns", "tras_min_ns"]
        },
        proportional_clock_assumption=dict(
            ppm=ppm,
            shortest_ns=tight,
            longest_ns=slow,
            margin_ps=(tight - lo) * 1000,
            covered=tight >= lo,
            bins=bins,
        ),
    )


def stencil_test(books, usb):
    from readback_034 import model

    def read(p, site):
        # A single stencil-only shape on a synthetic test net. Not electrical evidence.
        q = {
            "bom": {"U": "GRID"},
            "nets": {"FIXTURE": [f"U.{i}" for i in range(1, len(p["functions"]) + 1)]},
            "nc": [],
        }
        return model(q, {"ground": "FIXTURE"}, {"U": site}, {"GRID": p}, {})[0][
            "U." + str(p["ep"]["pin"])
        ][5]

    tests = 0
    for p in [books[PMIC], *(x for x in usb["parts"].values() if x.get("ep"))]:
        ep = p["ep"]
        x, y, *_ = p["pads_um"][ep["pin"] - 1]
        if p is books[PMIC]:
            side = 1050
            offsets = [-1350, 0, 1350]
        else:
            require(ep["paste_array"] == [2, 2], "usb_paste")
            side = ep["paste_square_um"]
            half = ep["paste_pitch_um"] // 2
            offsets = [-half, half]
        for layer in [1, 8]:
            for angle in [0, 90, 180, 270]:

                def turn(a, b):
                    a = a if layer == 1 else -a
                    u, v = {0: (a, b), 90: (-b, a), 180: (-a, -b), 270: (b, -a)}[angle]
                    return ((21000 + u, 19000 + v), side, side)

                expected = Counter(turn(x + i, y + j) for i in offsets for j in offsets)
                require(
                    Counter(read(p, (21000, 19000, layer, angle))) == expected,
                    "stencil_readback",
                )
                tests += 1
    require(tests >= 24, "missing_legacy")
    reject = 0
    for key, bad in [
        ("paste_square_um", 1101),
        ("paste_pitch_um", 1050),
        ("paste_array", [4, 3]),
        ("paste_array", [0, 1]),
        ("paste_array", [1, 10**9]),
        ("paste_pitch_um", 1351),
    ]:
        p = deepcopy(books[PMIC])
        p["ep"][key] = bad
        try:
            read(p, (0, 0, 1, 0))
        except ValueError as err:
            require(str(err).startswith("E_STENCIL_GRID"), "stencil_error", err)
            reject += 1
        else:
            raise ValueError("invalid stencil accepted")
    return dict(orientations=tests, malformed_grids_rejected=reject)


def required_bus():
    m = {f"DDR_A{i}": f"A{i}" for i in range(14)}
    m.update({f"DDR_BA{i}": f"BA{i}" for i in range(3)})
    m.update({f"DDR_D{i}": f"DQ{i}" for i in range(16)})
    m.update(
        DDR_CK="CK",
        DDR_CKn="CK#",
        DDR_RESETn="RESET#",
        DDR_CSn0="CS#",
        DDR_WEn="WE#",
        DDR_CASn="CAS#",
        DDR_RASn="RAS#",
        DDR_CKE="CKE",
        DDR_ODT="ODT",
    )
    for i, side in enumerate("LU"):
        m[f"DDR_DQM{i}"] = side + "DM"
        m[f"DDR_DQS{i}"] = side + "DQS"
        m[f"DDR_DQSn{i}"] = side + "DQS#"
    return m


def physical(board, logic, nets, records, oracles):
    parts = unique([(p["id"], p) for p in board["parts"]])
    require({r: p["mpn"] for r, p in parts.items()} == logic["bom"], "bom")
    at = {}
    for r, p in parts.items():
        mpn = p["mpn"]
        if p.get("package") is not None:
            pkg = p["package"]
        else:
            pkg = reference(Path("library/hdi/parts23.json"))[mpn]
        sites = unique([(site[0], site) for site in pkg["sites"]])
        expected = oracles.get(mpn)
        if expected:
            require(sites.keys() == expected.keys(), "site_count", r)
        else:
            a = records[mpn]
            require(sites.keys() == set(a["pins"]), "site_count", r)
        require(
            p["bind"] == {i: nets[f"{r}.{i}"] for i in sites if nets.get(f"{r}.{i}")},
            "binding",
            r,
        )
        for i, (_, name, role, xy, group) in sites.items():
            term = f"{r}.{i}"
            require(term in nets, "absent", term)
            land = pkg["lands"][group]
            if expected:
                require(
                    [*xy, name] == expected[i]
                    and not land["rect"]
                    and land["size"] == land["paste"] == [400, 400]
                    and land["mask"] == [500, 500],
                    "array_geometry",
                    term,
                )
            else:
                require(
                    [*xy, *land["size"]] == a["pads_um"][int(i) - 1] and land["rect"],
                    "land_geometry",
                    term,
                )
                if mpn == PMIC and i == "49":
                    require(
                        land["paste"] == [1050, 1050]
                        and sorted(land["paste_offsets"])
                        == [[x, y] for x in [-1350, 0, 1350] for y in [-1350, 0, 1350]],
                        "pmic_windows",
                        term,
                    )
            if "at" in p:
                x, y = xy
                if p.get("bottom"):
                    x = -x
                u, v = {0: (x, y), 90: (-y, x), 180: (-x, -y), 270: (y, -x)}[
                    p.get("rot", 0)
                ]
                at[term] = (p["at"][0] + u, p["at"][1] + v)
    return parts, at


def net_check(j, book, records, oracles):
    logic = j["schematic"]
    require(
        j["scope"] == "controller_candidate"
        and j["qualified"] is False
        and j["measured"] is False,
        "scope",
    )
    nets = unique(
        [(p, k) for k, v in logic["nets"].items() for p in v]
        + [(p, None) for p in logic["nc"]]
    )
    require(
        all(
            len(v) >= 2 and k and not k.startswith("!")
            for k, v in logic["nets"].items()
        ),
        "floating",
    )
    bom = logic["bom"]
    expected = {
        f"{r}.{i}"
        for r, m in bom.items()
        for i in (oracles[m] if m in oracles else records[m]["pins"])
    }
    require(set(nets) == expected, "pin_set")

    def one(m):
        refs = [r for r, v in bom.items() if m == v]
        require(len(refs) == 1, "multiplicity", m)
        return refs[0]

    u, d, p, x = map(one, [MPU, MEM, PMIC, book["interfaces"]["clock"]["mpn"]])

    def sig(r, pin):
        return nets[f"{r}.{pin}"]

    def by_name(mpn):
        return {
            name: sig(one(mpn), ball) for ball, (_, _, name) in oracles[mpn].items()
        }

    a, b = by_name(MPU), by_name(MEM)
    ground = sig(p, 49)
    rails = {
        k: sig(p, t)
        for k, t in [
            ("VDDR", 19),
            ("MPU", 24),
            ("CORE", 29),
            ("A18", 40),
            ("V18", 3),
            ("V33", 43),
            ("SYS", 7),
            ("VIN", 10),
            ("LDO2", 1),
            ("GND", 49),
        ]
    }
    aux = book["interfaces"]["aux_ldo"]
    buffered = any(aux[k] in bom.values() for k in ("v18", "v33"))
    if buffered:
        for k, rail in [("v18", "A18"), ("v33", "V33")]:
            regulator = one(aux[k])
            require(
                [sig(regulator, i) for i in range(1, 5)]
                == [rails["SYS"], ground, rails[rail], None],
                "ldo_enable",
                rail,
            )
            rails["EN_" + rail] = rails[rail]
            rails[rail] = sig(regulator, 5)
    require(
        len(set(rails.values())) == len(rails) and all(rails.values()), "rail_alias"
    )
    bus = required_bus()
    require(len(bus) == 48 and len({a[p] for p in bus}) == 48, "x16")
    for cpu, ram in bus.items():
        n = a[cpu]
        require(n and n == b[ram] and n not in rails.values(), "bus_pair", cpu)
        require(
            len(logic["nets"][n]) == (3 if ram in ("CK", "CK#") else 2), "fanout", cpu
        )
    require(
        all(a[k] is None for k in ["DDR_A14", "DDR_A15", "RESERVED", "VPP", "XTALOUT"]),
        "isolation",
    )
    for ball, (_, _, name) in oracles[MEM].items():
        if name in ("VDD", "VDDQ", "VSS", "VSSQ", "NC"):
            required = {
                "VDD": rails["VDDR"],
                "VDDQ": rails["VDDR"],
                "VSS": ground,
                "VSSQ": ground,
                "NC": None,
            }[name]
            require(sig(d, ball) == required, "ram_power", ball)
    domains = {
        "VDD_MPU": "MPU",
        "VDD_MPU_MON": "MPU",
        "VDD_CORE": "CORE",
        "VDDS": "V18",
        "VDDS_RTC": "V18",
        "VDDS_DDR": "VDDR",
        "VDDA_ADC": "GND",
        "RTC_KALDO_ENn": "GND",
        "VREFP": "GND",
        "VREFN": "GND",
    }
    for ball, (_, _, name) in oracles[MPU].items():
        key = domains.get(name)
        if name.startswith(("VSS", "AIN")):
            key = "GND"
        if name.startswith(("VDDSHV", "VDDA3P3")):
            key = "V33"
        if name.startswith(("VDDA1P8", "VDDS_PLL", "VDDS_SRAM", "VDDS_OSC")):
            key = "A18"
        if name.startswith(("VSS", "VDD")):
            require(key, "missing_domain", name)
        if key:
            require(sig(u, ball) == rails[key], "power", ball)
    require(
        all(sig(p, i) == rails["SYS"] for i in [2, 8, 21, 22, 32, 39, 42])
        and sig(p, 18) == rails["V18"]
        and all(sig(p, i) == ground for i in [14, 30, 41]),
        "pmic_rails",
    )
    require(
        sig(p, 4) == sig(p, 5) == sig(p, 6)
        and len(logic["nets"][sig(p, 4)]) == 3
        and all(
            sig(p, i) is None for i in [11, 12, 15, 16, 17, 33, 34, 35, 36, 37, 38]
        ),
        "pmic_park",
    )
    for i, part in {
        9: "PMIC_POWER_EN",
        13: "EXT_WAKEUP",
        26: "PWRONRSTn",
        27: "I2C0_SDA",
        28: "I2C0_SCL",
        45: "EXTINTn",
        46: "RTC_PWRONRSTn",
    }.items():
        require(sig(p, i) and sig(p, i) == a[part], "pmic_signal", part)
    require(
        [sig(x, i) for i in range(1, 5)]
        == [rails["A18"], ground, a["XTALIN"], rails["A18"]]
        and a["XTALIN"],
        "oscillator",
    )
    passives = book["interfaces"]["passives"]

    def count(k, left, right):
        return sum(
            m == passives[k] and {sig(r, 1), sig(r, 2)} == {left, right}
            for r, m in bom.items()
        )

    if buffered:
        for key in ("A18", "V33"):
            require(
                count("c4u7", rails[key], ground) >= 1
                and count("c10u", rails["EN_" + key], ground) == 1
                and len(logic["nets"][rails["EN_" + key]]) == 3,
                "ldo_filter",
                key,
            )
        require(count("c4u7", rails["SYS"], ground) >= 4, "ldo_input")
    for switch, feedback in [(20, 19), (23, 24), (31, 29)]:
        require(
            count("l2u2", sig(p, switch), sig(p, feedback)) == 1
            and len(logic["nets"][sig(p, switch)]) == 2
            and count("c22u", sig(p, feedback), ground)
            + count("c10u", sig(p, feedback), ground)
            >= 1,
            "regulator",
            switch,
        )
    for pin, k in [(47, "c10u"), (48, "c100n")]:
        require(
            count(k, sig(p, pin), ground) == 1 and len(logic["nets"][sig(p, pin)]) == 2,
            "internal_bias",
            pin,
        )
    for pin in [n for n in a if n.startswith("CAP_V")]:
        require(
            count("c1u", a[pin], ground) == 1 and len(logic["nets"][a[pin]]) == 2,
            "ldo",
            pin,
        )
    ref = a["DDR_VREF"]
    require(
        ref == b["VREFCA"] == b["VREFDQ"] and ref and ref not in rails.values(), "vref"
    )
    for rail, ncap in [(ground, 4), (rails["VDDR"], 1)]:
        require(
            count("r1k", ref, rail) == 1 and count("c100n", ref, rail) >= ncap,
            "divider",
        )
    zq_parts = [
        k for k in ("r240", "r240_precision") for _ in range(count(k, b["ZQ"], ground))
    ]
    require(
        len(zq_parts) == 1
        and len(logic["nets"][b["ZQ"]]) == 2
        and count("r49_9", a["DDR_VTP"], ground) == 1,
        "reference_resistors",
    )
    zq = passives[zq_parts[0]]
    zp = records[zq]["parameters"]
    worst_pct = 100 * (
        (1 + zp["tolerance_pct"] / 100) * (1 + 55 * zp["tcr_ppm_per_k"] * 1e-6) - 1
    )
    ck = {
        n
        for n in logic["nets"]
        if count("r49_9", b["CK"], n)
        and count("r49_9", b["CK#"], n)
        and count("c100n", n, rails["VDDR"])
    }
    require(len(ck) == 1 and len(logic["nets"][next(iter(ck))]) == 3, "clock_term")
    mode = 0
    boot = []
    for i in range(16):
        n = a[f"LCD_DATA{i}"]
        boot.append(n)
        lo, hi = count("r4k7", n, ground), count("r4k7", n, rails["V33"])
        require(lo + hi == 1, "boot", i)
        mode |= hi << i
    require(mode == 0x401C and len(set(boot)) == 16, "boot_mode", mode)

    def header(pins):
        return any(
            m == f"TSM-10{len(pins)}-01-L-SV"
            and pins == [sig(r, i + 1) for i in range(len(pins))]
            for r, m in bom.items()
        )

    require(
        header([rails["VIN"], ground])
        and header([ground, a["UART0_TXD"], a["UART0_RXD"]])
        and header(
            [
                rails["V33"],
                ground,
                *[a[n] for n in ["TCK", "TMS", "TDI", "TDO", "TRSTn", "EMU0", "EMU1"]],
            ]
        )
        and header([boot[2], ground])
        and header([a["WARMRSTn"], ground]),
        "connectors",
    )
    counts = Counter()
    used = set()
    for row in j["bypass"]:
        r = row["part"]
        require(r not in used, "decoupling_duplicate", r)
        used.add(r)
        src, ball = row["source"].split(".")
        label = oracles[bom[src]][ball][2]
        require(
            label == row["supply"]
            and nets[row["source"]] == row["rail"]
            and sig(r, 1) == row["rail"]
            and sig(r, 2) == ground
            and bom[r] == passives[row["kind"]],
            "decoupling",
            r,
        )
        counts[label, row["kind"]] += 1
    for label, hs, bulk in [("VDDS_DDR", 20, 2), ("VDD", 6, 1), ("VDDQ", 6, 1)]:
        require(
            counts[label, "c100n"] >= hs and counts[label, "c22u"] >= bulk,
            "ddr_bypass",
            label,
        )
    for label, n in [
        ("VDD_CORE", 8),
        ("VDD_MPU", 5),
        ("VDDS", 4),
        ("VDDSHV6", 6),
        ("VDDS_SRAM_CORE_BG", 1),
        ("VDDS_SRAM_MPU_BB", 1),
        *((f"VDDSHV{i}", 2) for i in range(1, 6)),
    ]:
        require(
            counts[label, "c10n"] >= n and counts[label, "c10u"] >= 1,
            "mpu_bypass",
            label,
        )
    for label in (
        "VDDS_OSC",
        "VDDS_RTC",
        "VDDS_PLL_CORE_LCD",
        "VDDS_PLL_DDR",
        "VDDS_PLL_MPU",
        "VDDA1P8V_USB0",
        "VDDA1P8V_USB1",
        "VDDA3P3V_USB0",
        "VDDA3P3V_USB1",
    ):
        require(counts[label, "c10n"] >= 1, "io_bypass", label)
    estimates = {}
    outputs = [(f"DCDC{i + 1}", sig(p, t)) for i, t in enumerate([19, 24, 29])] + [
        ("LDO3", sig(p, 40)),
        ("LDO4", sig(p, 43)),
    ]
    if buffered:
        outputs.extend([("A18", rails["A18"]), ("V33", rails["V33"])])
    for k, net in outputs:
        loads = []
        for r, m in bom.items():
            if m not in records:
                continue
            par = records[m]["parameters"]
            if "c_f" in par and {sig(r, 1), sig(r, 2)} == {net, ground}:
                nominal = par["c_f"] * 1e6
                loads.append((nominal, nominal * par["tolerance_pct"] / 100))
        c = math.fsum(x for x, _ in loads)
        margin = math.fsum(y for _, y in loads)
        limit = (
            (8, 12)
            if k.startswith("LDO")
            else (10, None)
            if k.startswith("DCDC")
            else (1, 200)
        )
        within = c - margin >= limit[0] and (limit[1] is None or c + margin <= limit[1])
        estimates[k] = dict(
            count=len(loads),
            nominal_uf=c,
            initial_uf=[c - margin, c + margin],
            condition_uf=limit,
            parallel_assumption_met=within,
        )
    return dict(
        parts=len(bom),
        pins=len(nets),
        nc=len(logic["nc"]),
        nets=len(logic["nets"]),
        pairs=len(bus),
        mode=hex(mode),
        bypass=len(used),
        zq=dict(
            mpn=zq,
            delta_k=55,
            initial_and_tcr_pct=worst_pct,
            met_without_aging=worst_pct <= 0.1,
        ),
        rail_capacitance=estimates,
    )


def geometry_check(j, book, records, oracles):
    q = j["schematic"]
    nets = unique(
        [(p, k) for k, v in q["nets"].items() for p in v] + [(p, None) for p in q["nc"]]
    )
    b = j["request"]["board"]
    parts, at = physical(b, q, nets, records, oracles)
    require(
        b["rules"].get("routing_keepout")
        == {r: [2200, 2400] for r, m in q["bom"].items() if m == "74437324022"},
        "coil_keepout",
    )
    require(len(at) == len(nets), "placements")
    rows = []
    for row in j["bypass"]:
        if row["kind"] != "c100n" or row["supply"] not in ("VDDS_DDR", "VDD", "VDDQ"):
            continue
        src, _ = row["source"].split(".")
        mpn = parts[src]["mpn"]
        limit = 10160 if mpn == MPU else 3810
        cap = parts[row["part"]]

        def nearest(names):
            return min(
                math.dist(cap["at"], at[f"{src}.{ball}"])
                for ball, (_, _, name) in oracles[mpn].items()
                if name in names
            )

        power = nearest(["VDDS_DDR"] if mpn == MPU else ["VDD", "VDDQ"])
        ground = nearest(["VSS"] if mpn == MPU else ["VSS", "VSSQ"])
        cpu = parts[src]
        body = cpu["package"]["body"]
        if cpu.get("rot", 0) % 180:
            body = body[::-1]
        underneath = bool(cap.get("bottom")) != bool(cpu.get("bottom")) and all(
            abs(x - y) * 2 < w
            for x, y, w in zip(cap["at"], cpu["at"], body, strict=True)
        )
        rows.append(
            dict(
                ref=row["part"],
                mpn=mpn,
                assigned_ball_um=math.dist(at[row["source"]], cap["at"]),
                nearest_supply_um=power,
                nearest_ground_um=ground,
                limit_um=limit,
                under_body=underneath,
            )
        )
    failed = [
        r
        for r in rows
        if max(r["nearest_supply_um"], r["nearest_ground_um"]) > r["limit_um"]
    ]
    return dict(
        nearby_bypass=len(rows),
        over_nearest_limit=failed,
        over_assigned_limit=sum(r["assigned_ball_um"] > r["limit_um"] for r in rows),
        mpu_under_body=sum(r["under_body"] and r["mpn"] == MPU for r in rows),
        proximity_only=True,
    )


def pdf_check(folder, oracles, book):
    # Read whole vendor PDFs only after verifying the pinned edition.
    import fitz

    def document(name, mpn):
        path = folder / name
        require(hashlib.sha256(path.read_bytes()).hexdigest() == PDF[mpn], "pdf", name)
        return fitz.open(path)

    points = {}
    with document("mpu.pdf", MPU) as doc:
        # TI Table 4-2 has the ZCZ terminal numbers in its second column.
        # Multiple power terminals can be a single entry continued over several lines.
        import re

        rows = "ABCDEFGHJKLMNPRTUV"
        for j in range(18, 48):
            words = doc[j].get_text("words")
            names = [
                (y, s) for x, y, _, _, s, *_ in words if 137 <= x < 138 and y > 110
            ]
            for x, y, _, _, s, *_ in words:
                if not (
                    96 <= x <= 134 and y > 110 and re.fullmatch("[A-Z][0-9]{1,2},?", s)
                ):
                    continue
                label = s.rstrip(",")
                name = max((yn, n) for yn, n in names if yn <= y + 2)[1].split("(")[0]
                require(label not in points, "duplicate_ti_ball", label)
                points[label] = [
                    (int(label[1:]) * 2 - 19) * 400,
                    6800 - 800 * rows.index(label[0]),
                    name,
                ]
    require(points == oracles[MPU], "pdf_mpu")
    points = {}
    with document("mem.pdf", MEM) as doc:
        # Figure 1 is laid out by physical row. Ignore the gap between columns 3 and 7.
        words = [
            ((x + r) * 0.5, (y + z) * 0.5, s)
            for x, y, r, z, s, *_ in doc[2].get_text("words")
            if s != "."
        ]
        for i, c in enumerate("ABCDEFGHJKLMNPRT"):
            for x, n in zip(
                [100, 148.6, 197.2, 313, 361.6, 410], [1, 2, 3, 7, 8, 9], strict=True
            ):
                pieces = sorted(
                    (xx, s)
                    for xx, yy, s in words
                    if abs(xx - x) < 18 and abs(yy - (139.4 + 27.2 * i)) < 6
                )
                name = "".join(w for _, w in pieces)
                label = c + str(n)
                require(
                    name == book["interfaces"]["ddr"]["balls"][label]["physical"],
                    "pdf_memory",
                    label,
                )
                points[label] = [(n - 5) * 800, (15 - 2 * i) * 400, name.split("/")[0]]
    require(points == oracles[MEM], "pdf_memory")
    return dict(ti_table=len(oracles[MPU]), alliance_figure=len(points))


def reject(name, f, errors):
    try:
        f()
    except ValueError as err:
        require(str(err).split()[0] == name, "wrong_rejection", err)
        errors.append(str(err))
    else:
        raise ValueError(f"mutation accepted {name}")


def negative(book, oracles):
    cases = []
    for key in ("mpu", "ddr"):
        clone = deepcopy(book)
        clone["interfaces"][key]["package"]["sites"][0][3][0] *= -1
        reject("oracle", lambda: oracle_check(clone, oracles), cases)
        clone = deepcopy(book)
        clone["interfaces"][key]["package"]["sites"].pop()
        reject("bga", lambda: oracle_check(clone, oracles), cases)
    for name, mpn, k, v in [
        ("pmic_package", PMIC, "pads_um", pmic_pads()[:-1] + [[0, 0, 4050, 4050]]),
        (
            "pmic_stencil",
            PMIC,
            "ep",
            dict(book["parts"][PMIC]["ep"], paste_array=[2, 2]),
        ),
        ("source", PMIC, "source_sha256", "0" * 64),
        (
            "clock",
            OSC,
            "limits",
            dict(book["parts"][OSC]["limits"], jitter_pp_24mhz_ps=30),
        ),
        ("inductor", "74437324022", "route_keepout_um", [0, 0]),
    ]:
        clone = deepcopy(book)
        clone["parts"][mpn][k] = v
        reject(name, lambda: parts_check(clone), cases)
    for key, val in [("capacity_mib", 128), ("width", 8), ("rated_mtps", 800)]:
        clone = deepcopy(book)
        clone["interfaces"]["ddr"]["limits"][key] = val
        reject("memory", lambda: speed_check(clone), cases)
    return cases


def swapped(j, x, y):
    copy = deepcopy(j)
    for terminals in copy["schematic"]["nets"].values():
        for i, p in enumerate(terminals):
            if p == x:
                terminals[i] = y
            elif p == y:
                terminals[i] = x
    return copy


def negative_nets(j, book, records, oracles):
    cases = []
    bom = j["schematic"]["bom"]

    def ball(mpn, name):
        ref = next(k for k, v in bom.items() if v == mpn)
        if mpn in oracles:
            name = next(k for k, v in oracles[mpn].items() if v[2] == name)
        return f"{ref}.{name}"

    for reason, mpn, x, y in [
        ("bus_pair", MEM, "DQ0", "DQ1"),
        ("bus_pair", MEM, "UDQS#", "UDQS"),
        ("bus_pair", MPU, "DDR_CK", "DDR_CKn"),
        ("bus_pair", MEM, "A12", "A13"),
        ("bus_pair", MEM, "LDM", "UDM"),
        ("ram_power", MEM, "VSSQ", "VDDQ"),
        ("power", MPU, "VDDS_DDR", "VSS"),
        ("vref", MEM, "ZQ", "VREFCA"),
        ("regulator", PMIC, 23, 31),
        ("pmic_signal", PMIC, 26, 46),
        ("oscillator", book["interfaces"]["clock"]["mpn"], 3, 1),
        ("boot_mode", MPU, "LCD_DATA1", "LCD_DATA2"),
    ]:
        clone = swapped(j, ball(mpn, x), ball(mpn, y))
        reject(reason, lambda: net_check(clone, book, records, oracles), cases)
    return cases


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--book", type=Path, default=Path("library/ddr/parts.json"))
    a.add_argument("--oracle", type=Path, default=Path("knowledge/data22"))
    a.add_argument("--assembly", type=Path)
    a.add_argument("--pdf-dir", type=Path)
    a.add_argument("--stencil", action="store_true")
    a.add_argument("--out", type=Path)
    args = a.parse_args()
    book = reference(args.book)
    records = book["parts"].copy()
    imports = reference(Path("library/bga/parts.json"))
    for part in book["interfaces"]["imports"]["bga"]:
        require(part not in records, "duplicate_import")
        records[part] = imports["parts"][part]
    for code, volts, drop in [("v18", 1.8, 0.4), ("v33", 3.3, 0.238)]:
        reg = records[book["interfaces"]["aux_ldo"][code]]
        require(
            reg["functions"] == ["IN", "GND", "EN", "NC", "OUT"]
            and reg["parameters"]["output_v"] == volts
            and reg["source_sha256"]
            == "45404def9a9117803716726ee36e84a4d53d93bc1e430b5c26859c97bc323438"
            and reg["limits"]["dropout_max_v"] == drop
            and reg["limits"]["c_out_uf"] == [1, 200],
            "ldo_record",
            code,
        )
    expected = {
        m: reference(args.oracle / f"oracle-{m}.json", h) for m, h in ORACLES.items()
    }
    oracle_check(book, expected)
    parts_check(book)
    result = dict(
        records=len(records),
        balls=sum(map(len, expected.values())),
        speed=speed_check(book),
        rejects=negative(book, expected),
        qualified=False,
        measured=False,
        unresolved=[
            "memory land and paste assumptions",
            "125/150 um stencil process combination",
            "DC bias, switch-node keepouts, thermal vias",
            "reset, boot, PMIC loading and clock corner",
            "ODT, VTT omission, SI, VREF, bypass via sharing",
        ],
    )
    if args.pdf_dir:
        result["pdf"] = pdf_check(args.pdf_dir, expected, book)
    if args.stencil:
        result["stencil"] = stencil_test(
            records, reference(Path("library/usb_parts/parts.json"))
        )
    if args.assembly:
        j = loads(args.assembly.read_bytes())
        result["schematic"] = net_check(j, book, records, expected)
        result["rejects"].extend(negative_nets(j, book, records, expected))
        if "request" in j:
            result["placement"] = geometry_check(j, book, records, expected)
    if args.out:
        args.out.write_bytes(
            (json.dumps(result, indent=2, allow_nan=False) + "\n").encode()
        )
    print(json.dumps(result, separators=(",", ":"), allow_nan=False))


if __name__ == "__main__":
    main()
