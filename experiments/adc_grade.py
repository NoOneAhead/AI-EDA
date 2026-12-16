"""Offline AD7476AYRMZ grade and interface audit. No solver, board or network access."""

import argparse
from copy import deepcopy
from itertools import combinations
from pathlib import Path

from analog_parts_035 import ADC, COUT, SPS, fields, timing, verify_parts
from common_024 import save, sha
from transceivers_033 import checked
from usb_parts_032 import contact_gap, rejects, require

Y = "AD7476AYRMZ"
PDF = "f7084789e08c0a5a8dd439319087211e679a6240e518fe57225c1a44edb498c9"
LAND = "5d6ce46e17233ee7d6c3b17c1d3dfd16bb3a6ec8bd84845a3eeedc7a8a467453"


def documents(directory):
    """Coordinates refer to the retained ADI revisions. Reject changed files."""
    import fitz

    adc, land = directory / "adc.pdf", directory / "rm.pdf"
    require((sha(adc), sha(land)) == (PDF, LAND), "vendor PDF digest")
    with fitz.open(adc) as d:

        def cell(page, x, y, expected):
            words = [
                w[4]
                for w in d[page - 1].get_text("words")
                if abs(w[0] - x) < 2 and abs(w[1] - y) < 2
            ]
            require(words == [expected], f"source p{page} ({x},{y})")

        for p, x, cells in [
            (
                3,
                315,
                {
                    157: "Y",
                    414: "12",
                    426: "±1.5",
                    474: "±1.5",
                    499: "±1.5",
                    523: "±2",
                    560: "±0.5",
                },
            ),
            (
                4,
                297,
                {
                    80: "Y",
                    130: "±1",
                    142: "5",
                    191: "250",
                    203: "1",
                    228: "2.35/5.25",
                    289: "1.7",
                },
            ),
            (
                8,
                95,
                {
                    149: "10",
                    161: "20",
                    173: "20",
                    186: "16",
                    222: "50",
                    260: "10",
                    273: "22",
                    286: "40",
                    335: "10",
                    347: "9.5",
                    371: "36",
                },
            ),
        ]:
            for y, expected in cells.items():
                cell(p, x, y, expected)
        cell(8, 331, 161, "Y")
        for k, name in enumerate(["VDD", "SDATA", "CS", "NC"]):
            cell(11, 425, 117 + 12 * k, str(k + 1))
            cell(11, [409, 401, 411, 411][k], 117 + 12 * k, name)
        for k, name in enumerate(["VIN", "GND", "SCLK", "NC"]):
            cell(11, 475, 117 + 12 * k, str(8 - k))
            cell(11, 482, 116 + 12 * k, name)
        for x, expected in [
            (36, Y),
            (142, "–40°C"),
            (175, "+125°C"),
            (237, "±1.5"),
            (337, "8-Lead"),
            (364, "MSOP"),
            (435, "RM-8"),
            (518, "C45"),
        ]:
            cell(26, x, 712, expected)
    with fitz.open(land) as d:
        text = d[25].get_text()
        require(
            all(
                w in text
                for w in (
                    "Figure 77",
                    "RM-8",
                    "5.10",
                    "3.20",
                    "3.45",
                    "0.42",
                    "0.038",
                    "0.65",
                )
            ),
            "ADI RM-8 reference",
        )
    return {"adc": PDF, "land_example": LAND}


def check(book, base):
    fields(book, schema="AnalogParts/1", units="um", axes="top_view_x_right_y_up")
    require(
        list(book["parts"]) == [Y] and list(book["interfaces"]) == ["adc"],
        "one Y grade device and one interface",
    )
    card, spec = book["parts"][Y], book["interfaces"]["adc"]
    fields(
        card,
        maker="Analog Devices",
        package="RM-8",
        source_sha256=PDF,
        land_sha256=LAND,
        functions="VDD SDATA CS_N NC NC SCLK GND VIN".split(),
        roles="power_in io input nc nc input ground_in input".split(),
        body_um=[5150, 3200],
        body_max_um=[5150, 3200],
        height_um=1100,
    )
    fields(
        card["order"],
        mpn=Y,
        family="AD7476A",
        grade="Y",
        marking="C45",
        manufacturer_status="PRODUCTION",
        stock=None,
        lead_time_days=None,
    )
    fields(
        card["parameters"],
        grade="Y",
        bypass_nf=1000,
        bits=12,
        leading_zeros=4,
        serial="tristate_output",
        reference="VDD",
    )
    require("adc_b_grade_tue_lsb" not in card["limits"], "mislabelled B grade")
    fields(
        card["limits"],
        tue_lsb=2,
        adc_y_grade_tue_lsb=2,
        inl_lsb=1.5,
        offset_lsb=1.5,
        gain_lsb=1.5,
        input_leak_ua=0.5,
        sdata_off_leak_ua=1,
        sdata_off_cap_pf=5,
        voltage_v=[2.35, 5.25],
        model_voltage_v=[2.35, 3.6],
        ambient_c=[-40, 125],
        duty_pct=[40, 60],
        acquisition_max_ns=250,
    )
    fields(
        spec,
        mpn=Y,
        pin_map={
            "vdd": 1,
            "sdata": 2,
            "cs_n": 3,
            "mandatory_nc": [4, 5],
            "sclk": 6,
            "gnd": 7,
            "vin": 8,
        },
        min_sclk_hz=20000,
        max_sclk_hz=20000000,
        bits=12,
        frame_clocks=16,
        max_sps=1000000,
        quiet_min_ns=50,
        setup_min_ns=10,
        enable_max_ns=22,
        access_max_ns=40,
        release_max_ns=36,
        hold_min_ns=9.5,
        edge_ns_test=5,
        bypass_mpn=COUT,
        iq_test_ma=1.7,
        iq_test_v_range=[2.35, 3.6],
        iq_test_sps=1000000,
        iq_test_sclk_hz=20000000,
        sdata_load_pf_test=50,
    )
    require(
        "iq_target_max_ma" in spec
        and spec["iq_target_max_ma"] is None
        and "conversion_min_ns" not in spec,
        "unverified current or timing family",
    )
    b = base["parts"][ADC]
    for key in (
        "source",
        "land_source",
        "geometry",
        "pads_um",
        "pins",
        "origin",
        "npth_um",
    ):
        require(card[key] == b[key], f"RM-8 {key}")
    for key, value in b["limits"].items():
        if key not in ("adc_b_grade_tue_lsb", "ambient_c"):
            require(card["limits"][key] == value, f"shared Rev G limit {key}")
    require(
        base["parts"][COUT]["parameters"]["c_f"] * 1e9
        == card["parameters"]["bypass_nf"],
        "nominal bypass",
    )
    pads = card["pads_um"]
    gap = min(contact_gap(i, j) for i, j in combinations(pads, 2))
    require(gap >= 150, "land separation")
    # Compare the existing shared-bus timing witness with independently derived Y timings.
    s = base["interfaces"]["spi"]["sclk_hz"]
    require(s == 2000000 and SPS == 20000, "public rate")
    half = 0.5e9 / s
    slot = 1e9 / (2 * SPS)
    last = (2 * spec["frame_clocks"] - 1) * half
    guard = slot - last - spec["release_max_ns"]
    baseline = timing(base)
    fields(
        baseline,
        last_fall_ns=last,
        release_guard_ns=guard,
        quiet_margin_ns=guard - spec["quiet_min_ns"],
        max_receiver_setup_ns_before_skew=min(
            half - spec["enable_max_ns"], 2 * half - spec["access_max_ns"]
        ),
        max_receiver_hold_ns_before_skew=spec["hold_min_ns"],
    )
    return dict(
        land_gap_um=gap,
        temperature_margin_at_75_c=card["limits"]["ambient_c"][1] - 75,
        grade_min_clock_hz=spec["min_sclk_hz"],
        timing=baseline,
        cs_setup_margin_ns=half - spec["setup_min_ns"],
        first_valid_margin_ns=half - spec["enable_max_ns"],
        next_bit_setup_ns=2 * half - spec["access_max_ns"],
        extra_guard_after_cs_ns=slot
        - 32 * half
        - spec["release_max_ns"]
        - spec["quiet_min_ns"],
        unchanged_pinout=True,
        new_electrical_family=False,
        stock_checked=False,
        full_board_verified=False,
        measured=False,
        qualified=False,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--card", type=Path, default=Path("examples/adc_data/adc_extended/parts.json")
    )
    parser.add_argument("--base", type=Path, default=Path("library/analog/parts.json"))
    parser.add_argument("--vendor-dir", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    base, book = checked(args.base), checked(args.card)
    verify_parts(base)
    result = check(book, base)
    result.update(
        card_sha256=sha(args.card),
        base_sha256=sha(args.base),
        vendor=documents(args.vendor_dir) if args.vendor_dir else None,
    )
    bad = {}
    for field, key, value in [
        ("limits", "ambient_c", [-40, 85]),
        ("limits", "adc_b_grade_tue_lsb", 2),
        ("limits", "model_voltage_v", [2.35, 5.25]),
        ("limits", "tue_lsb", 0.75),
        ("order", "marking", "C3W"),
        ("parameters", "bypass_nf", 680),
        ("adc", "min_sclk_hz", 10000),
        ("adc", "release_max_ns", 22),
        ("adc", "hold_min_ns", 10),
        ("adc", "quiet_min_ns", 10),
        ("adc", "pin_map", dict(book["interfaces"]["adc"]["pin_map"], cs_n=6, sclk=3)),
        ("adc", "iq_target_max_ma", 1.7),
        ("adc", "conversion_min_ns", 3824),
    ]:
        mutated = deepcopy(book)
        obj = mutated["interfaces"] if field == "adc" else mutated["parts"][Y]
        obj[field][key] = value
        bad[key] = rejects(lambda: check(mutated, base))
    result["rejected"] = bad
    save(args.out, result)
    print(Y, "offline match", result["card_sha256"], "negative tests", len(bad))


if __name__ == "__main__":
    main()
