"""Cross-check F072 carrier catalog, mux and domain geometry without board generation."""

from pathlib import Path
from copy import deepcopy
from collections import Counter
import argparse
import json

from mcu_fab_053 import (
    MCU,
    EXTENT,
    PINS,
    I2C,
    UART,
    COMPACT,
    BOOT_OHM,
    package_frame,
    lands,
    check,
    read,
)
from readback_034 import sha

DS = "b01391f094699aeb6a4d952b587c06d13a81a0d300161342efa0534f6695ef08"


def boot_cards(lib, supply):
    key = supply["interfaces"]["controllers"][MCU]["contacts"]["divider_option"]
    analog = lib / "analog" / "parts.json"
    data = analog.read_bytes()
    check(
        sha(data) == analog.with_suffix(".sha256").read_text("ascii").strip(),
        "E_ANALOG_DIGEST",
    )
    rows = read(data)["parts"]
    tops = [key["top"], *key.get("choices", [])]
    check(
        key["top"] == "CRCW080510K0FKEA"
        and key["bottom"] == "CRCW08051K80FKEA"
        and len(tops) == len(set(tops))
        and set(tops) <= BOOT_OHM.keys(),
        "E_UPPER_SET",
    )

    def validate(part, card, ohm):
        check(
            card["source"] == "https://www.vishay.com/docs/20035/dcrcwe3.pdf"
            and card["maker"] == "Vishay"
            and card["roles"] == ["passive", "passive"],
            "E_R_SOURCE",
        )
        check(
            card["parameters"] == dict(r_ohm=ohm, tolerance_pct=1, tcr_ppm_per_k=100)
            and card["limits"] == dict(rated_w_70c=0.125, rated_v=150),
            "E_R_RATING",
        )
        check(
            (
                card["body_max_um"] + [card["height_um"]],
                card["functions"],
                card["pads_um"],
            )
            == package_frame(key["top"])
            and card["body_um"] == card["body_max_um"]
            and card["origin"] == "center",
            "E_R_LAND",
            part,
        )

    tests = {}
    for mpn, ohm in {**BOOT_OHM, key["bottom"]: 1800}.items():
        card = supply["parts"][mpn] if mpn in (key["top"], key["bottom"]) else rows[mpn]
        validate(mpn, card, ohm)
        if mpn in BOOT_OHM:
            check(package_frame(mpn) == package_frame(key["top"]), "E_R_CONSISTENCY")
        bad = deepcopy(card)
        bad["parameters"]["r_ohm"] *= 10
        try:
            validate(mpn, bad, ohm)
        except ValueError as exc:
            check(str(exc).split()[0] == "E_R_RATING", "E_FAIL_SCOPE")
            tests[mpn] = "E_R_RATING"
        else:
            raise ValueError("E_R_ACCEPTED " + mpn)
    return dict(
        upper_ohm=BOOT_OHM,
        requested_upper=tops,
        lower=key["bottom"],
        analog_book_sha256=sha(data),
        standard_p70_w=0.125,
        limiting_voltage_v=150,
        tolerance_pct=1,
        tcr_ppm_per_k=100,
        mutations=tests,
        scope="Vishay 20035 standard mode. Verify actual switch voltage, hot derating and pulses separately.",
    )


def compact(lib, extra):
    values = {
        "C1005X7R1H104K050BB": (100e-9, 50, "X7R"),
        "C1608X5R1C475K080AC": (4.7e-6, 16, "X5R"),
        "C1005X5R1A475K050BC": (4.7e-6, 10, "X5R"),
        "C1608X7R1V105K080AC": (1e-6, 35, "X7R"),
    }

    def match(k, row):
        outer, names, pads = package_frame(k)
        check(
            row["maker"] == "TDK"
            and row["source"]
            == "https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no="
            + k,
            "E_CAP_SOURCE",
        )
        check(
            (
                row["parameters"]["c_f"],
                row["limits"]["rated_v"],
                row["parameters"]["dielectric"],
            )
            == values[k],
            "E_CAP_VALUE",
        )
        check(
            row["functions"] == names
            and row["roles"] == ["passive"] * 2
            and row["body_um"] + [row["height_um"]] == outer
            and row["pads_um"] == pads
            and not row.get("npth_um")
            and not row.get("pth_um"),
            "E_CAP_FRAME",
        )
        limits = (
            [[600, 800]] * 3
            if row["package"] == "0603"
            else [[300, 500], [350, 450], [400, 600]]
        )
        a, b = pads
        dims = [b[0] - a[0] - a[2], a[2], a[3]]
        check(
            row["land_um"] == limits
            and all(lo <= v <= hi for (lo, hi), v in zip(limits, dims, strict=True)),
            "E_CAP_LAND",
        )

    cards = {}
    tests = {}
    check(set(values) == set(COMPACT), "E_CAP_LIST")
    for k in values:
        path = (
            lib / "ddr" if k == "C1005X7R1H104K050BB" else extra / "mcu_supply_f0"
        ) / "parts.json"
        data = path.read_bytes()
        check(
            path.with_suffix(".sha256").read_text("ascii").strip() == sha(data),
            "E_CAP_DIGEST",
        )
        row = read(data)["parts"][k]
        match(k, row)
        cards[k] = dict(
            source=row["source"], book_sha256=sha(data), frame=package_frame(k)
        )
        for field, code in (
            ("pads_um", "E_CAP_FRAME"),
            ("land_um", "E_CAP_LAND"),
            ("parameters", "E_CAP_VALUE"),
        ):
            clone = deepcopy(row)
            if field == "parameters":
                clone[field]["c_f"] *= 10
            else:
                clone[field][0][0] += 10
            try:
                match(k, clone)
            except ValueError as exc:
                check(str(exc).split()[0] == code, "E_FAIL_SCOPE")
                tests[k + "/" + field] = code
            else:
                raise ValueError("E_ACCEPTED " + k)
    return dict(cards=cards, mutations=tests)


def audit(rows):
    part, caps, mux, profile, time, supply = rows
    check(
        part["mpn"] == caps["id"] == mux["id"] == profile["id"] == time["id"] == MCU,
        "E_ID",
    )
    check(
        part["package"] == caps["package"] == "LQFP48_7"
        and part["geometry"] == "lqfp(48,0.50mm,8.50mm,1.20mm,0.30mm)",
        "E_PACKAGE",
    )
    check(
        profile["envelope_um"] == EXTENT == time["lqfp48_um"]["max_including_leads"]
        and time["lqfp48_um"]["max_body"] == [7200, 7200, 1600]
        and time["lqfp48_um"]["pitch"] == 500
        and time["lqfp48_um"]["land"] == [300, 1200]
        and time["lqfp48_um"]["row_span"] == 8500,
        "E_EXTENT",
    )
    check(
        len(part["pins"]) == len(PINS) == 48
        and all(
            (p["number"], p["name"]) == (i, PINS[i - 1])
            for i, p in enumerate(part["pins"], 1)
        ),
        "E_PIN",
    )
    levels = {
        "power_in": [1, 9, 24, 36, 48],
        "ground_in": [8, 23, 35, 47],
        "io": [5, 6, 7],
        "input": [44],
    }
    roles = {pin: k for k, pins in levels.items() for pin in pins}
    check(
        all(p["role"] == roles.get(p["number"], "gpio") for p in part["pins"]), "E_ROLE"
    )
    check(
        caps["boot"] == profile["boot_inputs"] == ["BOOT0"]
        and mux["clock"] == ["PF0", "PF1"],
        "E_BOOT",
    )
    check(
        caps["bits"] == 32
        and caps["flash_kib"] == part["parameters"]["flash_kib"] == 64
        and caps["sram_kib"] == part["parameters"]["sram_kib"] == 16,
        "E_MEMORY",
    )
    check(
        time["supply_pins"]
        == {
            "VDD": [24, 48],
            "VDDIO2": [36],
            "VDDA": [9],
            "VBAT": [1],
            "VSS": [23, 35, 47],
            "VSSA": [8],
        }
        and time["io_domain"]["VDDIO2"] == [29, 30, 31, 32, 33, 34, 37, 38],
        "E_VDDIO",
    )
    check(
        mux["groups"]["debug"]
        == [dict(unit="SWD", config="preserve reset defaults", pins=["PA13", "PA14"])],
        "E_SWD",
    )
    for bus, pairs in [("uart", UART), ("i2c", I2C)]:
        routes = mux["groups"][bus]
        check(
            len(routes) == len(pairs)
            and {tuple(r["pins"]): (r["unit"], r["config"]) for r in routes} == pairs,
            "E_ALTERNATE",
        )
    ctrl = supply["interfaces"]["controllers"][MCU]
    check(
        ctrl["source_sha256"] == DS
        and ctrl["mpn"] == MCU
        and ctrl["family"] == "separate_io",
        "E_DS",
    )
    check(
        ctrl["bypass_nf"]
        == {
            "VDD_1": [100],
            "VDD_2": [100, 100, 4700],
            "VDDIO2": [100, 4700],
            "VDDA": [10, 1000],
        }
        and time["external_capacitors_nf"]
        == {
            "VDD": [100, 100, 100, 4700],
            "VDDA": [10, 1000],
            "VDDIO2": [100, 4700],
            "NRST": [100],
        },
        "E_BYPASS_COUNTS",
    )
    returns = {"VDD_1": "VSS_1", "VDD_2": "VSS_3", "VDDIO2": "VSS_2", "VDDA": "VSSA"}
    values = {100: "100nF", 4700: "4.7uF", 10: "10nF", 1000: "1uF"}
    expected = Counter(
        (key, returns[key], values[v])
        for key, pop in ctrl["bypass_nf"].items()
        for v in pop
    )
    b = part["constraints"]["bypass"]
    check(
        Counter((row["pin"], row["return"], row["value"]) for row in b) == expected,
        "E_BYPASS_TERMINALS",
    )
    mapping = Counter({(k, "VDD_1"): 1 for k in ("VDD_2", "VDDA", "VDDIO2", "VBAT")})
    mapping.update((k, "VSS_1") for k in ("VSS_2", "VSS_3", "VSSA"))
    check(Counter(map(tuple, part["constraints"]["tie"])) == mapping, "E_POWER_TIE")
    return dict(
        terminal_count=len(PINS),
        bypass_count=len(b),
        pins=PINS,
        pad_rectangles_um=lands(),
        alternate_groups=len(UART) + len(I2C),
    )


def verify(lib, pdf):
    rows = []
    checksums = {}
    for name in (
        f"options/devices/{MCU}",
        f"mux_caps/{MCU}",
        f"options/mux/{MCU}",
        f"options/controllers/{MCU}",
        f"timing/{MCU}",
        "mcu_supply_f0/parts",
    ):
        path = lib / (name + ".json")
        digest = sha(path.read_bytes())
        check(path.with_suffix(".sha256").read_text("ascii").strip() == digest, "E_SHA")
        rows.append(read(path.read_bytes()))
        checksums[name] = digest
    check(
        rows[3]["device_sha256"] == checksums[f"options/devices/{MCU}"]
        and rows[3]["capability_sha256"] == checksums[f"mux_caps/{MCU}"],
        "E_CONTROLLER_DIGEST",
    )
    for path, digest in rows[4]["files"].items():
        name = path.removesuffix(".json")
        if name.startswith("mux/"):
            name = "options/" + name
        check(
            checksums["options/devices/" + name if name == MCU else name] == digest,
            "E_TIMING_DIGEST",
        )
    if pdf is not None:
        check(sha(pdf.read_bytes()) == DS, "E_REFERENCE_PDF")
    summary = audit(rows)
    rejected = {}
    for label, index, code, edit in [
        ("height", 3, "E_EXTENT", lambda x: x.update(envelope_um=[9000, 9000, 1600])),
        ("sram", 1, "E_MEMORY", lambda x: x.update(sram_kib=12)),
        ("io_supply", 0, "E_PIN", lambda x: x["pins"][35].update(name="VDD_2")),
        ("pb2_strap", 1, "E_BOOT", lambda x: x["boot"].append("PB2")),
        ("role", 0, "E_ROLE", lambda x: x["pins"][19].update(role="input")),
        ("oscillator", 2, "E_BOOT", lambda x: x["clock"].reverse()),
        ("extra_vdd", 4, "E_VDDIO", lambda x: x["supply_pins"]["VDD"].append(36)),
        (
            "swapped_pair",
            2,
            "E_ALTERNATE",
            lambda x: x["groups"]["uart"][0]["pins"].reverse(),
        ),
        (
            "i2c_af",
            2,
            "E_ALTERNATE",
            lambda x: x["groups"]["i2c"][-1].update(config="AF1"),
        ),
        (
            "floating_io",
            0,
            "E_POWER_TIE",
            lambda x: x["constraints"]["tie"].remove(["VDDIO2", "VDD_1"]),
        ),
        (
            "wrong_ground",
            0,
            "E_BYPASS_TERMINALS",
            lambda x: x["constraints"]["bypass"][0].update(**{"return": "VSSA"}),
        ),
        (
            "missing_bulk",
            5,
            "E_BYPASS_COUNTS",
            lambda x: x["interfaces"]["controllers"][MCU]["bypass_nf"]["VDDIO2"].pop(),
        ),
    ]:
        case = deepcopy(rows)
        edit(case[index])
        try:
            audit(case)
        except ValueError as ex:
            check(str(ex).split()[0] == code, "E_WRONG_TEST")
            rejected[label] = code
        else:
            raise ValueError("accepted " + label)
    return dict(
        summary,
        boot_cards=boot_cards(lib, rows[5]),
        files=checksums,
        method_sha256=sha(Path(__file__).read_bytes()),
        mutations=rejected,
        reference_sha256=DS,
        reference_verified=pdf is not None,
        scope="catalog and geometry only; excludes electrical, timing, physical and production approval",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--lib", default=Path("library"), type=Path)
    p.add_argument("--datasheet", type=Path)
    p.add_argument(
        "--compact",
        type=Path,
        help="Optional root containing mcu_supply_f0/parts.json with compact bypass alternatives",
    )
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    report = verify(args.lib, args.datasheet)
    if args.compact:
        report["optional_compact"] = compact(args.lib, args.compact)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")
    print(report["terminal_count"], report["bypass_count"], len(report["mutations"]))
