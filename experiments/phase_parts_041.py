"""Independent, offline catalog/land/endpoint audit for the three-phase study."""

import argparse
import itertools
import json
import math
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

DRIVER = "UCC27282DRCR"
SENSOR = "TMCS1123B5AQDVGR"
MOS = "CSD18540Q5B"


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(path, signed=True):
    raw = path.read_bytes()
    if signed:
        need(
            sha256(raw).hexdigest() == path.with_suffix(".sha256").read_text().strip(),
            "integrity " + str(path),
        )
    return json.loads(raw)


def expect(action, message):
    try:
        action()
    except ValueError as err:
        need(message in str(err), "unexpected rejection " + str(err))
        return
    raise ValueError("mutation survived: " + message)


def extents(rect):
    x, y, w, h = rect
    need(
        all(type(z) is int for z in rect)
        and w > 0
        and h > 0
        and not w % 2
        and not h % 2,
        "integer land",
    )
    return x - w // 2, y - h // 2, x + w // 2, y + h // 2


def overlap(a, b):
    return tuple(min(a[i + 2], b[i + 2]) - max(a[i], b[i]) for i in (0, 1))


def check_union(pieces, windows):
    """Independent area proof for non-overlapping, edge-connected pieces."""
    copper = [extents(r) for r in pieces]
    paste = [extents(r) for r in windows]
    links = [set() for _ in copper]
    for a, b in itertools.combinations(range(len(copper)), 2):
        i, j = overlap(copper[a], copper[b])
        need(min(i, j) <= 0, "overlapping copper")
        if min(i, j) == 0 and max(i, j) > 0:
            links[a].add(b)
            links[b].add(a)
    reached = {0}
    for _ in copper:
        reached |= set().union(*(links[i] for i in reached))
    need(len(reached) == len(copper), "disconnected copper")
    for window, (_, _, w, h) in zip(paste, windows):
        clipped = sum(
            max(i, 0) * max(j, 0) for i, j in (overlap(window, p) for p in copper)
        )
        need(clipped == w * h, "paste outside union")
    for a, b in itertools.combinations(paste, 2):
        i, j = overlap(a, b)
        need(min(i, 0) ** 2 + min(j, 0) ** 2 >= 80**2, "stencil gap")
    area = sum(w * h for _, _, w, h in pieces)
    opening = sum(w * h for _, _, w, h in windows)
    return {
        "copper_um2": area,
        "paste_um2": opening,
        "coverage": opening / area,
        "apertures": len(paste),
    }


def shifted(rects, x, y):
    return sorted([cx + x, cy + y, w, h] for cx, cy, w, h in rects)


def package_audit(book):
    parts = book["parts"]
    switch = parts[MOS]
    need(
        switch["physical_leads"]
        == {"1": [1], "2": [2], "3": [3], "4": [4], "5": [5, 6, 7, 8]}
        and switch["functions"] == ["S", "S", "S", "G", "D"],
        "physical terminals",
    )
    # TI SLPS488B p.9. Derive global edges rather than using generated offsets.
    site = {}
    for key, r in parts.items():
        need(
            r["source"].startswith("https://") and r["locator"] and r["scope"], "source"
        )
        need(
            len(r["functions"])
            == len(r["roles"])
            == len(r["pads_um"])
            == len(r["pins"]),
            "pin count",
        )
        for label, c in r.get("composite", {}).items():
            need(
                str(int(label)) == label and 1 <= int(label) <= len(r["pads_um"]),
                "composite site",
            )
            x, y, w, h = r["pads_um"][int(label) - 1]
            extra = shifted(c["extra_copper_um"], x, y)
            paste = shifted(c["paste_windows_um"], x, y)
            site[key + "." + label] = check_union([[x, y, w, h], *extra], paste)
    y4 = [(2 * i - 3) * 635 for i in range(4)]
    for n, y in enumerate(y4, 1):
        x0, y0, w, h = switch["pads_um"][n - 1]
        need(
            extents([x0, y0, w, h]) == (2084, y - 355, 3456, y + 355),
            "source/gate land",
        )
        win = shifted(switch["composite"][str(n)]["paste_windows_um"], x0, y0)
        need(win == [[3293 - 536, y, 1072, 562]], "source/gate paste")
    d = switch["pads_um"][4]
    need(extents(d) == (-3456 + 590, -2260, 984, 2260), "drain body")
    c = switch["composite"]["5"]
    need(
        shifted(c["extra_copper_um"], d[0], d[1])
        == [[-3456 + 295, y, 590, 710] for y in y4],
        "drain fingers",
    )
    fingers = [[-3293 + 383, y, 766, 508] for y in y4]
    array = [
        [-3293 + 766 + 286 + 647 + ix * (1294 + 350), cy, 1294, 746]
        for ix in (0, 1)
        for cy in (-1569, -523, 523, 1569)
    ]
    need(
        shifted(c["paste_windows_um"], d[0], d[1]) == sorted(fingers + array),
        "drain paste",
    )
    driver = parts[DRIVER]
    need(
        driver["functions"] == "VDD NC HB HO HS EN HI LI VSS LO EP".split(),
        "driver mapping",
    )
    need(
        driver["pads_um"]
        == [
            [
                (-1 if i < 5 else 1) * 1400,
                500 * ((2 - i) if i < 5 else (i - 7)),
                600,
                240,
            ]
            for i in range(10)
        ]
        + [[0, 0, 1650, 2400]],
        "DRC footprint",
    )
    ep = driver["composite"]["11"]
    need(
        sorted(ep["extra_copper_um"])
        == [[x, y, 250, 500] for x in (-250, 250) for y in (-1450, 1450)],
        "DRC tie bars",
    )
    need(
        sorted(ep["paste_windows_um"])
        == sorted(
            [[0, y, 1500, 1060] for y in (-630, 630)]
            + [[x, y, 250, 340] for x in (-250, 250) for y in (-1530, 1530)]
        ),
        "DRC stencil",
    )
    sensor = parts[SENSOR]
    need(
        sensor["functions"] == "IN+ IN- GND ALERT VREF VOUT OC VS VOC NC".split(),
        "sensor polarity",
    )
    need(
        sensor["pads_um"]
        == [[-4650, 2540, 2000, 4410], [-4650, -2540, 2000, 4410]]
        + [[4650, 635 * (2 * i - 7), 2000, 600] for i in range(8)],
        "DVG footprint",
    )
    for n, key in ((2, "1715721"), (3, "1715734")):
        p = parts[key]
        need(
            p["pads_um"] == [[2540 * (2 * i + 1 - n), 0, 2500, 2500] for i in range(n)]
            and p["pth_um"] == [[1340, 1300, 20]] * n,
            "terminal drill",
        )
        need(p["limits"]["nominal_a"] == 17.5, "terminal nominal")
    return site


def land_audit(assembly, book):
    tally = {}
    for inst in assembly:
        key = inst["mpn"]
        if key not in book["parts"]:
            continue
        rec = book["parts"][key]
        pkg = inst["package"]
        tally[key] = tally.get(key, 0) + 1
        need(len(pkg["sites"]) == len(rec["pads_um"]), "site census")
        for idx, (pin, function, _, xy, name) in enumerate(
            sorted(pkg["sites"], key=lambda t: int(t[0]))
        ):
            land = pkg["lands"][name]
            need(
                pin == str(idx + 1)
                and function == rec["functions"][idx]
                and [*xy, *land["size"]] == rec["pads_um"][idx],
                "site binding",
            )
            if rec.get("pth_um"):
                need(
                    land["pth_um"] == rec["pth_um"][idx]
                    and not land["rect"]
                    and land["paste"] == [0, 0]
                    and not land.get("paste_offsets")
                    and not land.get("paste_windows_um"),
                    "PTH paste",
                )
            else:
                need(land["rect"], "rectangular land")
                need(
                    land["mask"]
                    == [
                        z + 2 * rec.get("mask_clearance_min_um", 30)
                        for z in land["size"]
                    ],
                    "mask",
                )
            c = rec.get("composite", {}).get(pin)
            if c:
                need(
                    land["paste"] == [0, 0] and land.get("paste_offsets") == [],
                    "ambiguous windows",
                )
                need(
                    land.get("extra_copper_um", []) == c["extra_copper_um"]
                    and land.get("paste_windows_um") == c["paste_windows_um"],
                    "composite transfer",
                )
            else:
                need(
                    not land.get("extra_copper_um")
                    and not land.get("paste_windows_um"),
                    "unexpected composite",
                )
    need(
        all(k in tally for k in (DRIVER, SENSOR, MOS, "1715721", "1715734")),
        "core parts missing",
    )
    return tally


def phase_ratings(book, devices):
    p = book["parts"]
    s = p[SENSOR]
    d = p[DRIVER]["limits"]
    q = p[MOS]["limits"]
    a = s["parameters"]
    sense_limits = s["limits"]
    need(
        a["sensitivity_v_per_a"] == 0.15
        and a["zero_v"] == 1.65
        and sense_limits["linear_a"] == [-10.3, 10.3],
        "B5A range",
    )
    need(
        sense_limits["voc_input_min_ohm"] == 120000
        and sense_limits["oc_max_ns"] == 250
        and sense_limits["oc_step_ratio"] == 1.2
        and sense_limits["oc_error_pct"] == 10
        and sense_limits["voc_min_v"] == 0.3
        and "nonlinearity_pct" not in sense_limits,
        "OC conditions",
    )
    need(
        d["disable_max_us"] is None
        and d["disable_typ_us"] == 1.5
        and d["propagation_max_ns"] == 30,
        "driver dynamic bound",
    )
    need(
        q["vds_v"] == 60 and q["vgs_abs_v"] == 20 and q["qg_10v_max_nc"] == 53,
        "FET rating",
    )
    we = devices["74437349220"]
    need(
        we["route_keepout_um"] == [2500, 3500]
        and we["parameters"]["dcr_max_ohm"] == 0.17
        and we["parameters"]["isat_typ_a"] == 4.15
        and we["parameters"]["l_h"] == 22e-6,
        "WE rating",
    )
    need(devices["TNPW06035K23BYEA"]["parameters"]["r_ohm"] == 5230, "feedback")
    for mpn, r in p.items():
        if not mpn.startswith("TNPW0402"):
            continue
        value = 1000 * float(mpn[8:12].replace("K", "."))
        need(
            47 <= value <= 100000
            and mpn.endswith("BEED")
            and r["parameters"]["r_ohm"] == value
            and r["parameters"]["tolerance_pct"] == 0.1
            and r["parameters"]["tcr_ppm_per_k"] == 25,
            "Vishay range",
        )
    lo = 6 / (1 - 0.10)
    hi = 8 / (1.2 * (1 + 0.10))
    corners = {}
    for label in ("r3k65", "r3k"):
        rt = p[book["interfaces"]["passives"][label]]["parameters"]["r_ohm"]
        thresholds = []
        for tu, tl, vr, z, terr in itertools.product(
            (0.999, 1.001),
            (0.999, 1.001),
            (0.9985, 1.0015),
            (0, 1 / 120000),
            (0.9, 1.1),
        ):
            vo = 1.65 * vr / (1 + rt * tu * (1 / (1000 * tl) + z))
            need(vo >= 0.3, "VOC range")
            thresholds.append((2.5 * vo / 0.15) * terr)
        minimum, maximum = min(thresholds), max(thresholds)
        corners[label] = {
            "rt_ohm": rt,
            "rb_ohm": 1000,
            "n": len(thresholds),
            "nominal_unloaded_a": 1.65 * 2.5 / 0.15 / (1 + rt / 1000),
            "trip_a": [minimum, maximum],
            "peak_3arms_below_min": 3 * math.sqrt(2) < minimum,
            "six_a_below_min": 6 < minimum,
            "eight_a_at_least_120pct": 8 >= maximum * 1.2,
        }
    return {
        "ideal_trip_target_min_exclusive_a": lo,
        "ideal_trip_target_max_a": hi,
        "simultaneous_sufficient_conditions": hi > lo,
        "static_sensitivity_25c": corners,
        "measurement_nominal_v": [1.65 - 0.15 * 6, 1.65 + 0.15 * 6],
        "shutdown_bound_us": None,
    }


def phase_circuit(obj, book):
    s = obj["schematic"]
    bom = s["bom"]
    wires = {}
    for net, terms in [*s["nets"].items(), (None, s["nc"])]:
        for pin in terms:
            need(pin not in wires, "duplicate pin")
            wires[pin] = net

    def assignment(ref):
        pins = {
            int(p.split(".")[1]): v for p, v in wires.items() if p.startswith(ref + ".")
        }
        need(sorted(pins) == list(range(1, len(pins) + 1)), "nonordinal " + ref)
        return [pins[i] for i in sorted(pins)]

    def verify(ref, items):
        need(assignment(ref) == items, "pin order " + ref)

    need(
        obj.get("offline_only")
        and not obj.get("qualified")
        and not obj.get("measured"),
        "scope",
    )
    verify("JPWR", ["BUS", "GND"])
    verify("JM", ["OUTU", "OUTV", "OUTW"])
    choices = []
    for x in "UVW":
        ph = "PH" + x
        need(
            bom["QH" + x] == bom["QL" + x] == MOS
            and bom["UD" + x] == DRIVER
            and bom["AI" + x] == SENSOR,
            "core identity",
        )
        verify("QH" + x, [ph, ph, ph, "GH" + x, "BUS"])
        verify("QL" + x, ["GND"] * 3 + ["GL" + x, ph])
        gate = assignment("UD" + x)[6].removesuffix("H" + x)
        need(gate in ("SAFE", "IN"), "gate source")
        verify(
            "UD" + x,
            [
                "VDRV",
                None,
                "HB" + x,
                "HO" + x,
                ph,
                "ARMED",
                gate + "H" + x,
                gate + "L" + x,
                "GND",
                "LO" + x,
                "GND",
            ],
        )
        verify(
            "AI" + x,
            [
                ph,
                "OUT" + x,
                "GND",
                "GND",
                "REF" + x,
                "I" + x,
                "CLEAR_N",
                "V33",
                "VOC" + x,
                None,
            ],
        )
        verify("RHI" + x, ["REF" + x, "VOC" + x])
        verify("RLO" + x, ["VOC" + x, "GND"])
        verify("CS" + x, ["V33", "GND"])
        need(bom["RLO" + x] == "TNPW04021K00BEED", "VOC bottom")
        top = bom["RHI" + x]
        need(
            top
            in (
                book["interfaces"]["passives"]["r3k"],
                book["interfaces"]["passives"]["r3k65"],
            ),
            "VOC top",
        )
        choices.append((gate, top))
        for half, path in (("H", ph), ("L", "GND")):
            verify("RG" + half + x, [half + "O" + x, "G" + half + x])
            verify("RP" + half + x, ["G" + half + x, path])
        for k in ("CB", "CFB"):
            verify(k + x, ["HB" + x, ph])
        for k in ("CD", "CFD"):
            verify(k + x, ["VDRV", "GND"])
    need(len(set(choices)) == 1, "asymmetric controls")
    need(bom["FF"] == "SN74HCS74DR", "latch identity")
    verify(
        "FF",
        [
            "CLEAR_N",
            "V33",
            "ARM",
            "V33",
            "ARMED",
            "TRIPPED",
            "GND",
            None,
            None,
            "V33",
            "GND",
            "GND",
            "GND",
            "V33",
        ],
    )
    verify("RCLR", ["V33", "CLEAR_N"])
    verify("RARM", ["ARM", "GND"])
    verify("JPWM", "GND INHU INLU INHV INLV INHW INLW ARM TRIPPED".split())
    verify("JMEAS", "GND IU REFU IV REFV IW REFW V33 VDRV".split())
    # TPS3808 SBVS050N pp.4,7,11. Only the logic monitor has an
    # alternative CT strap. Never infer the state from the file name.
    delayed = "RTRIP" in bom
    if delayed:
        need(bom["RTRIP"] == "TNPW0402100KBEED", "CT pull-up identity")
        verify("RTRIP", ["CTLOG", "V33"])
        need(
            sorted(s["nets"].get("CTLOG", [])) == ["RTRIP.1", "UMLOG.4"], "CT isolation"
        )
    else:
        need(
            "CTLOG" not in s["nets"]
            and not any(pin.startswith("RTRIP.") for pin in wires),
            "unexpected CT",
        )
    logic_delay = [180, 420] if delayed else [12, 28]
    report = obj.get("review") or {}
    if (
        obj.get("selected") is not None
        or "selected" in report
        or "undervoltage" in report
    ):
        for rec in (obj, report):
            need(
                (rec.get("selected") or {}).get("reset_delay_ms") == logic_delay,
                "logic CT timing",
            )
        rails = report.get("undervoltage", [])
        need(
            len(rails) == 3
            and {x["net"]: x.get("reset_delay_ms") for x in rails}
            == {"BUS": [12, 28], "VDRV": [12, 28], "V33": logic_delay},
            "per-rail CT timing",
        )
    else:
        need(not delayed, "missing logic CT timing")
    for uv in ("BUS", "DRV", "LOG"):
        ref = "UM" + uv
        need(
            bom[ref] == ("TPS3808G33DBVR" if uv == "LOG" else "TPS3808G01DBVR"),
            "monitor identity",
        )
        verify(
            ref,
            [
                "CLEAR_N",
                "GND",
                "V33",
                "CTLOG" if delayed and uv == "LOG" else None,
                "V33" if uv == "LOG" else "S" + uv,
                "V33",
            ],
        )
    if choices[0][0] == "SAFE":
        for k in ("H", "L"):
            need(bom["UG" + k] == "SN74LVC08ADR", "fast gate identity")
            verify(
                "UG" + k,
                [
                    "IN" + k + "U",
                    "ARMED",
                    "SAFE" + k + "U",
                    "IN" + k + "V",
                    "ARMED",
                    "SAFE" + k + "V",
                    "GND",
                    "SAFE" + k + "W",
                    "IN" + k + "W",
                    "ARMED",
                    None,
                    "GND",
                    "GND",
                    "V33",
                ],
            )
    boards = [obj["request"]["board"]]
    if obj.get("placement", {}).get("board"):
        boards.append(obj["placement"]["board"])
    for b in boards:
        tally = land_audit(b["parts"], book)
        need(
            tally[MOS] == 6 and tally[SENSOR] == tally[DRIVER] == 3, "phase part count"
        )
        actual = {inst["id"]: inst["mpn"] for inst in b["parts"]}
        need(actual == bom and len(b["parts"]) == len(bom), "BOM projection")
        for inst in b["parts"]:
            net_map = {
                str(i): net
                for i, net in enumerate(assignment(inst["id"]), 1)
                if net is not None
            }
            need(net_map == inst.get("bind", {}), "net binding " + inst["id"])
    return {
        "driver_command": choices[0][0],
        "voc_upper": choices[0][1],
        "logic_ct": "100k_to_vdd" if delayed else "open",
        "logic_reset_test_ms": logic_delay,
        "boards": len(boards),
        "pins": len(wires),
        "parts": len(bom),
        "nets": len(s["nets"]),
        "nc": len(s["nc"]),
    }


def fixture_tests(book, devices):
    failures = []
    for msg, mut in (
        (
            "disconnected copper",
            lambda p: p[MOS]["composite"]["5"]["extra_copper_um"][0].__setitem__(
                0, -2221
            ),
        ),
        (
            "paste outside union",
            lambda p: p[MOS]["composite"]["5"]["paste_windows_um"][0].__setitem__(
                1, -1480
            ),
        ),
        (
            "stencil gap",
            lambda p: p[MOS]["composite"]["5"]["paste_windows_um"].append(
                [-653, 523, 100, 100]
            ),
        ),
        ("physical terminals", lambda p: p[MOS]["physical_leads"]["5"].pop()),
        ("sensor polarity", lambda p: p[SENSOR]["functions"].reverse()),
        ("terminal drill", lambda p: p["1715721"]["pth_um"][0].__setitem__(0, 1300)),
        ("driver mapping", lambda p: p[DRIVER]["functions"].__setitem__(5, "NC")),
        ("OC conditions", lambda p: p[SENSOR]["limits"].update(oc_step_ratio=1)),
        (
            "driver dynamic bound",
            lambda p: p[DRIVER]["limits"].update(disable_max_us=1.5),
        ),
    ):
        bad = deepcopy(book)
        mut(bad["parts"])
        expect(lambda: (package_audit(bad), phase_ratings(bad, devices)), msg)
        failures.append(msg)
    return failures


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--book", type=Path, default=Path("library/phase/parts.json"))
    cli.add_argument("--devices", type=Path, default=Path("library/power/devices"))
    cli.add_argument("--lands", type=Path)
    cli.add_argument("--assembly", type=Path, nargs="+", default=[])
    a = cli.parse_args()
    b = read(a.book)
    devices = {
        k: read(a.devices / (k + ".json")) for k in ("74437349220", "TNPW06035K23BYEA")
    }
    result = {
        "book_sha256": sha256(a.book.read_bytes()).hexdigest(),
        "geometry": package_audit(b),
        "ratings": phase_ratings(b, devices),
        "rejected": fixture_tests(b, devices),
        "qualified": False,
        "hardware": False,
        "scope": "offline only; no load-current dynamic guarantee, thermal or fault certification",
        "assemblies": [],
    }
    if a.lands:
        result["land_projection"] = land_audit(read(a.lands, False), b)
    for file in a.assembly:
        obj = read(file, False)
        entry = phase_circuit(obj, b)
        rejected = []
        for msg, net, other, pin in (
            ("pin order AIU", "CLEAR_N", "V33", "AIU.7"),
            ("pin order QLV", "PHV", "BUS", "QLV.5"),
            ("pin order UDW", "GND", "VDRV", "UDW.11"),
            ("pin order FF", "CLEAR_N", "V33", "FF.1"),
            ("pin order UMDRV", "SDRV", "SBUS", "UMDRV.5"),
        ):
            bad = deepcopy(obj)
            nets = bad["schematic"]["nets"]
            nets[net].remove(pin)
            nets[other].append(pin)
            expect(lambda: phase_circuit(bad, b), msg)
            rejected.append(msg)
        bad = deepcopy(obj)
        if entry["logic_ct"] == "open":
            bad["schematic"]["nc"].remove("UMLOG.4")
            bad["schematic"]["nets"]["V33"].append("UMLOG.4")
            msg = "pin order UMLOG"
        else:
            bad["schematic"]["bom"]["RTRIP"] = "TNPW040210K0BEED"
            msg = "CT pull-up identity"
        expect(lambda: phase_circuit(bad, b), msg)
        rejected.append(msg)
        if obj.get("selected") is not None:
            bad = deepcopy(obj)
            bad["selected"]["reset_delay_ms"] = (
                [180, 420] if entry["logic_ct"] == "open" else [12, 28]
            )
            expect(lambda: phase_circuit(bad, b), "logic CT timing")
            rejected.append("logic CT timing")
        result["assemblies"].append(
            {
                **entry,
                "input_sha256": sha256(file.read_bytes()).hexdigest(),
                "rejected": rejected,
            }
        )
    print(json.dumps(result, allow_nan=False, ensure_ascii=False))


if __name__ == "__main__":
    main()
