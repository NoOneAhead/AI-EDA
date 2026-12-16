"""Nominal readback for F072 and historical F103 carriers. No generator or hardware.
Reference STM32F072x8 DS9826 Rev6, Figures 8, 13, 50; Tables 14-16,78.
"""

from collections import Counter
import sys
import mcu_smt_055 as smt
import mcu_fab_052 as fab
from mcu_fab_052 import oracle, nlist, check, read

SMT_HEADERS = smt.MATCH
MCU = "STM32F072C8T6"
EXTENT = [9200, 9200, 1600]
# Vishay 20035, F K EA. Preserve MPN identity even where lands coincide.
BOOT_OHM = {
    f"CRCW0805{k}K0FKEA": k * 1000 for k in (10, 39, 43, 47, 51, 56, 62, 68, 75, 82, 91)
}
# Assembly maxima and land sizes. Keep distinct part numbers through BOM/CAM.
# Do not apply MCU-only substitutes at the regulator or a different domain.
COMPACT = {
    "C1005X7R1H104K050BB": (oracle.HF, [1050, 550, 550], 400, 400, 600),
    "C1608X5R1C475K080AC": (oracle.T1, [1700, 900, 900], 700, 700, 800),
    "C1005X5R1A475K050BC": (oracle.T1, [1150, 650, 650], 400, 400, 600),
    "C1608X7R1V105K080AC": (oracle.A1, [1700, 900, 900], 700, 700, 800),
}
PINS = (
    "VBAT PC13 PC14 PC15 PF0 PF1 NRST VSSA VDDA PA0 PA1 PA2 PA3 PA4 PA5 PA6 PA7 PB0 PB1 PB2 PB10 PB11 "
    "VSS_1 VDD_1 PB12 PB13 PB14 PB15 PA8 PA9 PA10 PA11 PA12 PA13 VSS_2 VDDIO2 PA14 PA15 PB3 PB4 PB5 "
    "PB6 PB7 BOOT0 PB8 PB9 VSS_3 VDD_2"
).split()
UART = {
    ("PA9", "PA10"): ("USART1", "AF1"),
    ("PA2", "PA3"): ("USART2", "AF1"),
    ("PB6", "PB7"): ("USART1", "AF0"),
}
I2C = {
    ("PB6", "PB7"): ("I2C1", "AF1"),
    ("PB8", "PB9"): ("I2C1", "AF1"),
    ("PB10", "PB11"): ("I2C2", "AF1"),
    ("PB13", "PB14"): ("I2C2", "AF5"),
}


def lands():
    # DS9826 Fig50 bottom-to-top side spacing 9.70 outside / 7.30 inside.
    outer, inner, pitch, width = 9700, 7300, 500, 300
    r = (outer + inner) // 4
    length = (outer - inner) // 2
    return [
        [
            *oracle.dt.turn(-r, (11 - 2 * j) * pitch // 2, turn * 90),
            *([length, width] if turn % 2 == 0 else [width, length]),
        ]
        for turn in range(4)
        for j in range(12)
    ]


def package_frame(mpn):
    if mpn in SMT_HEADERS:
        return smt.frame(mpn)
    if mpn == MCU:
        return EXTENT, PINS, lands()
    if mpn in BOOT_OHM:
        return (
            [2200, 1400, 600],
            ["A", "B"],
            [[-975, 0, 950, 1450], [975, 0, 950, 1450]],
        )
    if mpn in COMPACT:
        _, outer, offset, w, h = COMPACT[mpn]
        return outer, ["A", "B"], [[-offset, 0, w, h], [offset, 0, w, h]]


def single(items, code):
    seq = list(items)
    check(len(seq) == 1, code, seq)
    return seq[0]


def controller(part, links):
    chip = part["id"]
    pins = {i: links[f"{chip}.{i}"] for i in range(1, 49)}
    fixed = {
        1: "VCC",
        5: "OSCIN",
        6: "OSCOUT",
        7: "NRST",
        8: "GND",
        9: "VCC",
        20: None,
        23: "GND",
        24: "VCC",
        34: "DEBUG_SWDIO",
        35: "GND",
        36: "VCC",
        37: "DEBUG_SWCLK",
        44: "BOOT0",
        47: "GND",
        48: "VCC",
    }
    for i, k in fixed.items():
        check(pins[i] == k, "E_F072_STATIC", (i, pins[i], k))
    check("BOOT1" not in links.values(), "E_F072_BOOT1")
    mux = {"DEBUG": dict(pads=["PA13", "PA14"], peripheral="SWD")}

    def only(net):
        return single((i for i, n in pins.items() if n == net), "E_F072_FUNCTION")

    def assign(index, net):
        check(index not in fixed, "E_F072_REUSE", index)
        fixed[index] = net

    led = only("STATUS_N")
    check(10 <= led <= 19, "E_F072_STATUS", led)
    assign(led, "STATUS_N")
    for bus, table, signals in (
        ("UART1", UART, ("TX", "RX")),
        ("UART2", UART, ("TX", "RX")),
        ("I2C1", I2C, ("SCL", "SDA")),
    ):
        pair = []
        for signal in signals:
            k = bus + "_" + signal
            i = only(k)
            pair.append(PINS[i - 1])
            assign(i, k)
        check(tuple(pair) in table, "E_F072_AF", (bus, pair))
        unit, config = table[tuple(pair)]
        mux[bus] = dict(pads=pair, peripheral=unit, config=config)
    check(mux["UART1"]["peripheral"] != mux["UART2"]["peripheral"], "E_F072_USART")
    check(all(net == fixed.get(i) for i, net in pins.items()), "E_F072_NC")
    roles = {
        "VCC": "power",
        "GND": "ground",
        "BOOT0": "input",
        "OSCIN": "signal",
        "OSCOUT": "signal",
        "STATUS_N": "output",
        "DEBUG_SWDIO": "signal",
        "DEBUG_SWCLK": "input",
        "NRST": "signal",
        "I2C1_SDA": "signal",
        "I2C1_SCL": "signal",
        "UART1_TX": "output",
        "UART2_TX": "output",
        "UART1_RX": "input",
        "UART2_RX": "input",
        None: "unused",
    }
    sites = part["package"]["sites"]
    check(
        len(sites) == 48
        and all(roles[pins[i]] == site[2] for i, site in enumerate(sites, 1)),
        "E_F072_ROLE",
    )
    return mux


def bypass(d, chip, bom, links, supplies):
    # Two physical VDD pins. The third 100 nF in DS9826 Fig13 is additional,
    # with no fictitious third VDD pin. Validate each capacitor terminal.
    expected = [
        (f"{chip}.24", oracle.HF),
        (f"{chip}.48", oracle.HF),
        (f"{chip}.48", oracle.HF),
        (f"{chip}.48", oracle.T1),
        (f"{chip}.36", oracle.HF),
        (f"{chip}.36", oracle.T1),
        (f"{chip}.9", fab.ANALOG_BYPASS),
        (f"{chip}.9", oracle.A1),
    ]
    for ref in supplies:
        expected.extend((f"{ref}.{pin}", oracle.T1) for pin in (1, 5))
    seen = set()
    rows = []
    for pos, t, max_center, max_trace in d["bypass"]:
        ref, terminal = pos.rsplit(".", 1)
        check(
            ref not in seen and terminal == "1" and ref in bom and pos in links,
            "E_F072_CAP_ID",
            ref,
        )
        check(
            t in links
            and links[t] == links[pos]
            and links[t] in {"VIN", "VCC", "VEXT"}
            and links.get(ref + ".2") == "GND",
            "E_F072_CAP_RAIL",
            (pos, t),
        )
        check(max_center > 0 and max_trace > 0, "E_F072_CAP_POLICY")
        seen.add(ref)
        mpn = bom[ref]
        if mpn in COMPACT:
            check(
                t
                in {
                    f"{chip}.{pin}"
                    for pin in ((9,) if COMPACT[mpn][0] == oracle.A1 else (24, 36, 48))
                },
                "E_F072_COMPACT_SCOPE",
                t,
            )
            mpn = COMPACT[mpn][0]
        rows.append((t, mpn))
    check(
        Counter(rows) == Counter(expected),
        "E_F072_BYPASS",
        (
            list((Counter(expected) - Counter(rows)).elements()),
            list((Counter(rows) - Counter(expected)).elements()),
        ),
    )
    return seen


def external_strap(q, links):
    """Only the characterized six-contact, power-off strap is supported."""
    found = []
    for ref, mpn in q["bom"].items():
        if mpn != "M20-8760342":
            continue
        pins = tuple(links.get(f"{ref}.{i}") for i in range(1, 7))
        if "BOOT0_SW" not in pins:
            continue
        check(
            pins[:4] == ("VCC", "GND", "DEBUG_SWDIO", "DEBUG_SWCLK")
            and pins[4] in ("NRST", "NRST_SW")
            and pins[5] == "BOOT0_SW"
            and (pins[4] == "NRST_SW") == ("NRST_SW" in q["nets"])
            and oracle.BUTTON not in q["bom"].values(),
            "E_F072_STRAP",
        )
        found.append((ref, pins))
    check(len(found) <= 1, "E_F072_STRAP")
    return found[0] if found else None


def boot_reference(d):
    """Return actual references only after checking every BOOT0 branch."""
    q = d["schematic"]
    links = nlist(q)
    guarded = "BOOT0_SW" in q["nets"]
    branches = {}
    for ref, mpn in q["bom"].items():
        if mpn == MCU:
            continue
        pair = tuple(links.get(f"{ref}.{i}") for i in (1, 2))
        if "BOOT0" not in pair and "BOOT0_SW" not in pair:
            continue
        check(pair not in branches, "E_F072_DUP_BOOT", pair)
        branches[pair] = (mpn, ref)
    top, bottom = ("VCC", "BOOT0"), ("BOOT0", "GND")
    has_divider = guarded and top in branches
    if guarded:
        port = external_strap(q, links)
        want = {
            ("BOOT0_SW", "BOOT0"): fab.SWITCH_SERIES,
            bottom: oracle.SERIES if has_divider else oracle.PULL,
        }
        if port:
            check(has_divider, "E_F072_BOOT_LEGS")
        else:
            want[("VCC", "BOOT0_SW")] = oracle.BUTTON
        if has_divider:
            check(branches[top][0] in BOOT_OHM, "E_F072_BOOT_LEGS", branches[top])
            want[top] = branches[top][0]
    else:
        want = {top: oracle.BUTTON, bottom: oracle.TEN}
    check({k: v[0] for k, v in branches.items()} == want, "E_F072_BOOT_LEGS", branches)
    return dict(
        top=branches[top][1] if has_divider else None,
        top_mpn=branches[top][0] if has_divider else None,
        top_ohm=BOOT_OHM[branches[top][0]] if has_divider else None,
        bottom=branches[bottom][1],
        bottom_mpn=branches[bottom][0],
        guarded=guarded,
    )


def family_contract(d):
    q = d["schematic"]
    bom = q["bom"]
    links = nlist(q)
    chip = single((k for k, v in bom.items() if v == MCU), "E_F072_SINGLE")
    part = single((p for p in d["board"]["parts"] if p["id"] == chip), "E_F072_OWNER")
    mux = controller(part, links)
    split = "VEXT" in q["nets"]
    guarded = "NRST_SW" in q["nets"]
    port = external_strap(q, links)
    check(port or guarded == ("BOOT0_SW" in q["nets"]), "E_F072_SWITCH_SET")
    if port:
        head = single(
            (p for p in d["board"]["parts"] if p["id"] == port[0]), "E_F072_STRAP"
        )
        check(
            all(site[2] == "passive" for site in head["package"]["sites"][4:6])
            and head["bind"].get("5") == port[1][4]
            and head["bind"].get("6") == port[1][5],
            "E_STRAP_ROLE",
        )
    boot = boot_reference(d)
    check(split == ("U3" in bom), "E_F072_DOMAIN")
    supplies = {k for k, m in bom.items() if m in ("TPS7A2033PDBVR", oracle.LDO)}
    check(len(supplies) == (2 if split else 1), "E_F072_SUPPLY")
    caps = bypass(d, chip, bom, links, supplies)
    pin_tuples = {}
    expected = {}
    for ref, mpn in bom.items():
        family = fab.ALIAS.get(mpn, mpn)
        expected[ref] = family
        frame = package_frame(mpn)
        n = len(frame[1]) if frame else len(oracle.ordinal_names(family))
        contacts = tuple(links[f"{ref}.{i}"] for i in range(1, n + 1))
        pin_tuples[ref] = contacts
    check(
        {
            f"{ref}.{i}"
            for ref, pins in pin_tuples.items()
            for i in range(1, len(pins) + 1)
        }
        == set(links),
        "E_F072_PIN_COUNT",
    )

    # Compare a multiset of complete package functions and both ends of each passive.
    # No significance is attached to R/C identifiers or order in the source.
    def matching(pair, accepted):
        return single(
            (bom[k] for k, v in pin_tuples.items() if v == pair and bom[k] in accepted),
            "E_F072_COMPONENT",
        )

    from header_supply_055 import signal_only

    # design.json deliberately excludes the edit trace. Reconstruct its
    # contact partition, then cross-check that trace separately on source.
    isolated = signal_only(d) if split and "supply_audit" in d else None

    def reference(port, signal):
        header = single(
            (
                pins
                for k, pins in pin_tuples.items()
                if SMT_HEADERS.get(bom[k], bom[k]) == oracle.TSW
                and len(pins) == 4
                and pins[2] == signal
            ),
            "E_F072_NETWORK",
        )
        is_nc = header[0] is None
        check(not is_nc or split, "E_F072_NETWORK")
        check(isolated is None or is_nc == (port in isolated), "E_F072_NETWORK")
        return None if is_nc else "VCC"

    rails = "VEXT" if split else "VCC"
    ldo = matching(("VIN", "GND", "VIN", None, "VCC"), {oracle.LDO, "TPS7A2033PDBVR"})
    load = {m for m, v in fab.ALIAS.items() if v == oracle.K1} | {oracle.K1}
    hse = matching(("OSCIN", "GND"), load)
    crystal = matching(("OSCIN", "OSCOUT"), {oracle.X1, "ABM7-8.000MHZ-D2Y-T"})
    pull = matching(("VCC", "I2C1_SCL"), {oracle.PULL, oracle.SERIES})
    spec = [
        (ldo, ("VIN", "GND", "VIN", None, "VCC")),
        (oracle.TSW, ("VIN", "GND", rails, "GND")),
        (
            oracle.TSW6,
            port[1]
            if port
            else ("VCC", "GND", "DEBUG_SWDIO", "DEBUG_SWCLK", "NRST", None),
        ),
        (oracle.TSW, (reference("i2c1", "I2C1_SCL"), "GND", "I2C1_SCL", "I2C1_SDA")),
        (oracle.TSW, (reference("uart1", "UART1_TX"), "GND", "UART1_TX", "UART1_RX")),
        (oracle.TSW, (reference("uart2", "UART2_TX"), "GND", "UART2_TX", "UART2_RX")),
        (crystal, ("OSCIN", "OSCOUT")),
        (hse, ("OSCIN", "GND")),
        (hse, ("OSCOUT", "GND")),
        (oracle.HF, ("NRST", "GND")),
        (pull, ("VCC", "I2C1_SCL")),
        (pull, ("VCC", "I2C1_SDA")),
        (oracle.LED, ("STATUS_N", "LIGHT")),
        (oracle.SERIES, ("VCC", "LIGHT")),
    ]
    if split:
        check(ldo == "TPS7A2033PDBVR", "E_F072_SPLIT_PART")
        spec.extend(
            [(ldo, ("VIN", "GND", "VIN", None, "VEXT")), (oracle.PULL, ("VEXT", "GND"))]
        )
    if split or any(
        v == ("VCC", "GND") and bom[ref] == oracle.PULL for ref, v in pin_tuples.items()
    ):
        spec.append((oracle.PULL, ("VCC", "GND")))
    if boot["top"]:
        spec.append((boot["top_mpn"], ("VCC", "BOOT0")))
    for k, net in (("BOOT0", "GND"), ("NRST", "VCC")):
        limited = guarded or (port and k == "BOOT0")
        wire = k + "_SW" if limited else k
        if limited:
            spec.append((fab.SWITCH_SERIES, (wire, k)))
        if not port:
            spec.append(
                (oracle.BUTTON, (wire, "GND") if k == "NRST" else ("VCC", wire))
            )
        spec.append(
            (
                boot["bottom_mpn"]
                if k == "BOOT0"
                else oracle.PULL
                if guarded or port
                else oracle.TEN,
                (k, net) if k == "BOOT0" else (net, k),
            )
        )
    other = Counter(
        (SMT_HEADERS.get(bom[k], bom[k]), v)
        for k, v in pin_tuples.items()
        if k != chip and k not in caps
    )
    check(
        other == Counter(spec),
        "E_F072_NETWORK",
        (
            list((Counter(spec) - other).elements()),
            list((other - Counter(spec)).elements()),
        ),
    )
    return expected, mux


def extra_negatives(d, change, mutate, part):
    chip = single(
        (k for k, v in d["schematic"]["bom"].items() if v == MCU), "E_F072_SINGLE"
    )

    def edit(label, f, expected):
        change(label, mutate("design.json", f), expected)

    for ref, mpn in d["schematic"]["bom"].items():
        if mpn in SMT_HEADERS:
            edit(
                "smt_header_source",
                lambda x: part(x, ref)["package"]["source"].update(ref="missing"),
                "E_SMT_ORIGIN",
            )
            edit(
                "smt_no_paste",
                lambda x: part(x, ref)["package"]["lands"]["1"].update(
                    paste_offsets=[]
                ),
                "E_LAND",
            )
            edit(
                "smt_post_as_tail",
                lambda x: part(x, ref)["package"]["sites"][0][3].__setitem__(1, 1270),
                "E_SITE",
            )

            def wrong_post(a):
                row = next(p for p in a["parts"] if p["id"] == ref)["pins"][0]
                row["post_um"] = row["at"]

            change("smt_tail_as_post", mutate("assembly.json", wrong_post), "E_POST")

            def shift_post(v):
                old = v["header_design"]["mating"][ref][0]
                old["post_um"] = old["pad_um"]

            change("smt_trace_stale", mutate("source.json", shift_post), "E_SMT_STALE")
            change(
                "fabrication_policy_relaxed",
                mutate("cam/process.json", lambda x: x["policy"].update(ring=0)),
                "E_PROCESS_POLICY",
            )
            change(
                "fabrication_release_claim",
                mutate("cam/process.json", lambda x: x.update(review_only=False)),
                "E_PROCESS_PROMOTION",
            )
            for key in ("qualified", "measured", "production", "contacts_requalified"):
                change(
                    "smt_false_" + key,
                    mutate(
                        "source.json",
                        lambda x, k=key: x["header_design"].update({k: True}),
                    ),
                    "E_SMT_EVIDENCE",
                )
            break

    def detach(x, index):
        pin = f"{chip}.{index}"
        q = x["schematic"]
        net = nlist(q)[pin]
        q["nets"][net].remove(pin)
        q["nc"].append(pin)

    def pin_swap(x):
        q = x["schematic"]
        a, b = "I2C1_SCL", "I2C1_SDA"
        for k in (a, b):
            line = q["nets"][k]
            index = next(j for j, pin in enumerate(line) if pin.startswith(chip + "."))
            line[index] = hold[b if k == a else a]

    def force_strap(x):
        q = x["schematic"]
        pin = chip + ".20"
        q["nc"].remove(pin)
        q["nets"].setdefault("BOOT1", []).append(pin)

    def remap(x):
        row = next(
            row
            for row in x["bypass"]
            if row[1] == chip + ".36"
            and x["schematic"]["bom"][row[0].split(".")[0]]
            in {oracle.T1, *(k for k, v in COMPACT.items() if v[0] == oracle.T1)}
        )
        row[1] = chip + ".48"

    def wrong(value):
        return lambda x: part(x, chip)["package"]["sites"][35].__setitem__(1, value)

    def wrong_pull(x):
        q = x["schematic"]
        pin = next(
            p
            for p in q["nets"]["I2C1_SDA"]
            if q["bom"][p.split(".")[0]] in (oracle.PULL, oracle.SERIES)
        )
        q["bom"][pin.split(".")[0]] = oracle.TEN

    hold = {
        k: next(z for z in d["schematic"]["nets"][k] if z.startswith(chip + "."))
        for k in ("I2C1_SCL", "I2C1_SDA")
    }
    edit("f072_boot1", force_strap, "E_F072_STATIC")
    edit("f072_boot0_removed", lambda x: detach(x, 44), "E_F072_STATIC")
    edit("f072_vddio2_open", lambda x: detach(x, 36), "E_F072_STATIC")
    edit("f072_vddio2_name", wrong("VDD_2"), "E_SITE")
    edit(
        "f072_vddio2_role",
        lambda x: part(x, chip)["package"]["sites"][35].__setitem__(2, "unused"),
        "E_F072_ROLE",
    )
    edit("f072_vddio2_bulk", remap, "E_F072_BYPASS")
    edit("f072_i2c_swap", pin_swap, "E_F072_AF")
    edit("f072_pull_change", wrong_pull, "E_F072_NETWORK")
    boot = boot_reference(d)

    port = external_strap(d["schematic"], nlist(d["schematic"]))
    if port:
        ref, pins = port

        def swap_controls(x):
            q = x["schematic"]["nets"]
            for i, j in ((5, 6), (6, 5)):
                pads = q[pins[i - 1]]
                pads[pads.index(f"{ref}.{i}")] = f"{ref}.{j}"

        edit("f072_strap_control_swap", swap_controls, "E_F072_STRAP")
        edit(
            "f072_strap_unused",
            lambda x: part(x, ref)["package"]["sites"][5].__setitem__(2, "unused"),
            "E_STRAP_ROLE",
        )

    def substitute(ref, mpn):
        return lambda x: x["schematic"]["bom"].__setitem__(ref, mpn)

    ldo_cap = next(
        row[0].split(".")[0] for row in d["bypass"] if not row[1].startswith(chip + ".")
    )
    edit(
        "f072_compact_on_regulator",
        substitute(ldo_cap, "C1608X5R1C475K080AC"),
        "E_F072_COMPACT_SCOPE",
    )
    for mpn in COMPACT:
        ref = next((k for k, v in d["schematic"]["bom"].items() if v == mpn), None)
        if ref:
            edit(
                "f072_wrong_cap_frame_" + mpn,
                lambda x, ref=ref: part(x, ref)["package"].update(body=[2200, 1450]),
                "E_ENVELOPE",
            )

    def duplicate(x):
        q = x["schematic"]
        ref = "REXTRA"
        check(ref not in q["bom"], "E_TEST_ID")
        q["bom"][ref] = boot["bottom_mpn"]
        q["nets"]["BOOT0"].append(ref + ".1")
        q["nets"]["GND"].append(ref + ".2")

    edit("f072_duplicate_bias", duplicate, "E_F072_DUP_BOOT")
    edit(
        "f072_boot_wrong_bias",
        substitute(boot["bottom"], fab.SWITCH_SERIES),
        "E_F072_BOOT_LEGS",
    )
    if boot["top"]:
        edit(
            "f072_boot_wrong_top",
            substitute(boot["top"], oracle.PULL),
            "E_F072_BOOT_LEGS",
        )

        def disconnected(x):
            q = x["schematic"]
            pin = boot["top"] + ".1"
            q["nets"]["VCC"].remove(pin)
            q["nc"].append(pin)

        edit("f072_boot_open_top", disconnected, "E_F072_BOOT_LEGS")
    edit(
        "f072_nominal_body",
        lambda x: part(x, chip)["package"].update(body=[9000, 9000]),
        "E_ENVELOPE",
    )
    edit(
        "f072_wrong_pitch",
        lambda x: part(x, chip)["package"]["sites"][0][3].__setitem__(1, 2250),
        "E_SITE",
    )
    for ref, mpn in d["schematic"]["bom"].items():
        if mpn == oracle.PULL:
            p = part(d, ref)
            if p["bind"] == {"1": "VCC", "2": "GND"}:
                edit(
                    "shunt_short",
                    lambda x, ref=ref: part(x, ref)["bind"].update({"2": "VCC"}),
                    "E_SITE",
                )
                break


def postprocess(d, root, supplier, leads):
    parts = d["board"]["parts"]
    smt_set = {p["id"] for p in parts if p["mpn"] in SMT_HEADERS}
    source = read(root["source.json"].read_bytes())
    if "VEXT" in d["schematic"]["nets"]:
        from header_supply_055 import signal_only

        signal_only(source)
        check(source["schematic"] == d["schematic"], "E_SUPPLY_SOURCE")
    if not smt_set:
        return
    placed = {p["id"]: p for p in source["board"]["parts"]}
    check(
        all(placed.get(p["id"]) == p for p in parts if p["id"] in smt_set),
        "E_HEADER_SOURCE",
    )
    smt.trace(source, parts)
    check(
        all(
            source["header_design"].get(k) is False
            for k in ("measured", "qualified", "production", "contacts_requalified")
        ),
        "E_SMT_EVIDENCE",
    )
    supplier["smt_headers"] = sorted(smt_set)
    if not leads:
        supplier["assumptions"] = {
            k: v for k, v in supplier["assumptions"].items() if not k.startswith("Tsw_")
        }
        supplier["build"].pop("header_tail_beyond_max_board_ref_um", None)
        supplier["assembly_constraints"] = [
            "Reflow process requires independent review, maximum solder exposure 260 C for 10 s on these headers.",
            "No PTH header bores. The signal and power vias remain subject to drilling and tenting checks.",
        ]
        supplier["unverified"] = [
            s for s in supplier["unverified"] if not s.startswith("header post maximum")
        ]
    supplier["unverified"].append(
        "SMT header wetting, mating envelope, coplanarity and retention"
    )


def select(package):
    d = read((package / "design.json").read_bytes())
    return sys.modules[__name__] if MCU in d["schematic"]["bom"].values() else None


def inspect(package):
    return fab.inspect(package, select(package))


def mutations(package, out):
    return fab.mutations(package, out, select(package))


if __name__ == "__main__":
    fab.main(select)
