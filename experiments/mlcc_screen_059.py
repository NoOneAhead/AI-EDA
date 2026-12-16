"""DC screening evidence for rated X7R chips. Never treats production IR as an in-service limit."""

import argparse
import json
import re
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path

import mcu_leakage_056 as base

# Manufacturer literature. Not distributed with the verifier.
MD = "https://info.knowlescapacitors.com/hubfs/KPD_Hi%20Rel%20Medical_09%2023.pdf"
CAT = "https://www.knowlescapacitors.com/getmedia/092ca658-af19-46bf-82db-149c2edc538a/KNO_MLCC_Catalog_1-24_R11_sm.pdf"
TECH = "https://www.knowlescapacitors.com/getmedia/341043ef-5f2f-4411-8fe1-dad1c4157fa8/tech_brochure.pdf"
RAW = {
    "knowles-md.pdf": (
        MD,
        "37b47f98a995eceae26e9059f432fd9f2da8a9d5f80d6101e433f67faf110ef3",
    ),
    "knowles-mlcc.pdf": (
        CAT,
        "1cced80e55ad7e7fe3dd1eec3b6eb292235ec2a0d2ee4d8c13f3fb457f837598",
    ),
}
# Intersection of 2023 p.3 and 2024 p.80, restricted to X7R, for the reviewed sizes.
# P -> B (PME). B -> BB (BME). The A cells in the first document accept either electrode.
CELLS = {
    ("0402", 10): ("B", "A", "103", 25),
    ("0805", 100): ("B", "P", "104", 25),
    ("0805", 1000): ("BB", "B", "105", 25),
    ("0805", 4700): ("BB", "B", "475", 10),
}
VOLTS = {6300: "6R3", 10000: "100", 16000: "160", 25000: "250"}
SCREEN = {
    "EM": "absent",
    **dict.fromkeys(("BA", "BB", "BC"), "lot_sample"),
    **dict.fromkeys(("SA", "SB", "SC", "SD"), "every_unit"),
}


def need(ok, reason):
    if not ok:
        raise ValueError("E_MLCC_SCREEN " + reason)


def one(seq):
    seq = list(seq)
    need(len(seq) == 1, "non-unique row or column")
    return seq[0]


def unique(items):
    d = dict(items)
    need(len(d) == len(items), "duplicate field")
    return d


def dec(value):
    need(type(value) in (int, float), "number required")
    return F(str(value))


def q(x):
    """Lossless machine representation for threshold arithmetic."""
    return str(F(x))


def table(page, old):
    """Read text by two axes. A flat PDF-to-text stream can shift sparse columns."""
    words = [
        ((x + x2) / 2, (y + y2) / 2, a)
        for x, y, x2, y2, a, *_ in page.get_text("words")
    ]
    columns = sorted(
        (x, y, a)
        for x, y, a in words
        if re.fullmatch(r"(?:6\.3|10|16|25|50|100|200)V", a)
    )
    # The table has six case-size groups, each starting with 6.3V.
    heading = one(y for x, y, a in words if a == "0201")
    starts = [(x, y) for x, y, a in columns if a == "6.3V" and y > heading]
    need(len(starts) == 6, "column groups")
    cases = sorted(
        (x, y, a)
        for x, y, a in words
        if abs(y - heading) < 4
        and a in ("0201", "0402", "0603", "0805", "1206", "1210")
    )
    need(
        [a for x, y, a in cases] == ["0201", "0402", "0603", "0805", "1206", "1210"],
        "case order",
    )
    for (case, nf), (kind, mark, code, max_v) in CELLS.items():
        k = one(i for i, (_, _, a) in enumerate(cases) if a == case)
        x0, y0 = starts[k]
        cols = [
            (x, a)
            for x, y, a in columns
            if x0 - 1 < x < starts[k + 1][0] - 1 and abs(y - y0) < 5
        ]
        need(
            [a for _, a in cols]
            == ["6.3V", "10V", "16V", "25V", "50V", "100V", "200V"],
            "missing voltage column",
        )
        need(abs(cases[k][0] - cols[3][0]) < 4, "case-voltage alignment")
        row = one(
            y for x, y, a in words if a == code and y > y0 + 5 and x < starts[0][0]
        )
        for x, label in cols:
            cell = [a for u, v, a in words if abs(x - u) < 4 and abs(row - v) < 3]
            v = F(label[:-1])
            need(
                cell == ([mark if old else kind] if v <= max_v else []),
                f"catalog intersection: {case} {nf} nF {label}",
            )


def verify_raw(folder):
    import fitz

    for name, (_, digest) in RAW.items():
        data = (Path(folder) / name).read_bytes()
        need(sha256(data).hexdigest() == digest, "re-review changed PDF: " + name)
        old = name == "knowles-md.pdf"
        with fitz.open(stream=data, filetype="pdf") as doc:
            table(doc[2 if old else 79], old)
            if old:
                suffix = " ".join(doc[4].get_text().split())
                need(
                    "-EM -BA -BB -BC -SA -SB -SC -SD" in suffix
                    and "125C (X5R 85C), 100%. NR NR NR NR X X X X" in suffix
                    and "on lot size**) NR X X X NR NR NR NR" in suffix,
                    "screening options",
                )
                detail = " ".join(doc[5].get_text().split())
                need(
                    all(
                        t in detail
                        for t in [
                            "Test potential: Rated voltage.",
                            "Insulation Resistance @ 125°C",
                            "PME >10 Giga-Ohm or 100ΩF",
                            "BME >1 Giga-Ohm or 10ΩF",
                        ]
                    ),
                    "hot IR",
                )


def evidence(case, nf, mv, suffix="SA"):
    """Generate a catalog order string, not a claim of availability or mechanical fit."""
    need(type(nf) is int and (case, nf) in CELLS, "unreviewed capacitance/case")
    kind, _, code, max_v = CELLS[case, nf]
    need(
        type(mv) is int and mv in VOLTS and mv <= 1000 * max_v and suffix in SCREEN,
        "invalid X7R voltage or suffix",
    )
    prefix = f"MD{case}{kind}{code}K{VOLTS[mv]}NHT"
    # IR formula with nominal C. Product R(ohm)*C(F) = R(Mohm)*C(uF).
    c = F(nf, 1000)
    hot = min(F(10000), 100 / c) if kind == "B" else min(F(1000), 10 / c)
    test = F(mv, 1000) / hot
    return dict(
        catalog_code=f"{prefix}-{suffix}",
        case=case,
        nf=nf,
        initial_tolerance_pct=10,
        electrode="PME" if kind == "B" else "BME",
        nameplate_c=[-55, 125],
        rated_mv=mv,
        hot_screen=SCREEN[suffix],
        hot_c=125,
        hot_test_mv=mv,
        hot_point_nominal_basis_ir_mohm=q(hot),
        room_point_nominal_basis_ir_mohm=q(hot * 10),
        hot_point_nominal_basis_ua=q(test),
        in_service_max_ma=None,
    )


def eligible(case, nf, required_mv, suffix):
    """Keep all screened options. Descending voltage avoids arbitrary board-specific choices."""
    need(type(required_mv) is int and required_mv > 0, "invalid DC envelope")
    need(
        type(nf) is int and (case, nf) in CELLS and suffix in SCREEN,
        "unreviewed screen",
    )
    _, _, _, maximum = CELLS[case, nf]
    return [
        evidence(case, nf, mv, suffix)
        for mv in sorted(VOLTS, reverse=True)
        if required_mv <= mv <= 1000 * maximum and SCREEN[suffix] == "every_unit"
    ]


def requirement(allowable_ua, anchor_ua, reserved_ua):
    """Gap to fill. No operation is certified by this arithmetic."""
    need(
        all(type(x) is F and x >= 0 for x in (allowable_ua, anchor_ua, reserved_ua))
        and anchor_ua > 0,
        "invalid current",
    )
    if allowable_ua < reserved_ua:
        return None
    return (allowable_ua - reserved_ua) / anchor_ua


def headroom(rail, *, replace_caps=False):
    # Upper round each verified load to the next microamp before subtracting.
    from math import ceil

    need(
        rail["rated_ma"] == 300 and (rail["upper_ma"] is None) == bool(rail["missing"]),
        "unexpected ledger",
    )
    charged = 0
    for b in rail["branches"].values():
        if b["max_ma"] is not None:
            scope = b["scope"]
            need(
                scope
                in {
                    "series_resistance",
                    "external_request",
                    base.demand.TAP,
                    base.demand.MCU,
                    base.demand.CAP,
                }
                and (
                    dec(b["max_ma"]) > 0
                    or (scope == base.demand.TAP and b["max_ma"] == 0)
                ),
                "new load class",
            )
            if not replace_caps or scope != base.demand.CAP:
                charged += ceil(dec(b["max_ma"]) * 1000)
    free = dec(rail["rated_ma"]) * 1000 - charged
    return free


def assess(src):
    old = base.assess(src)
    ledger = base.demand.verify(src)
    railbook = ledger["rails"]
    cases = {part["id"]: part["package"]["kind"] for part in src["board"]["parts"]}
    need(
        src["supply_audit"]["contacts"]["reference_allowance_mv"] == 50
        and src["source"]["max_rise_c"] == 30
        and src["source"]["ambient_c"] == [0, 45]
        and src["regulation"]["rail_v"] == 3.3
        and src["regulation"]["output_tolerance"] == 0.03,
        "DC domain",
    )
    high_mv = 3399
    need(old["operating_upper_ma"] == ledger["output_upper_ma"], "operating total")
    models = {}
    rails = {}
    for net in ("VCC", "VEXT"):
        caps = old["rails"][net]["items"]
        labels = {
            k
            for k, v in railbook[net]["branches"].items()
            if v["scope"] == base.demand.CAP
        }
        need(labels == set(caps) and caps, "direct load mapping")
        anchor = F()
        tdk = F()
        present = {}
        for pad, part in caps.items():
            name = part["mpn"]
            case = part["case"]
            nf = dec(part["nominal_uf"]) * 1000
            need(
                cases[pad.split(".")[0]] in (case, "C" + case)
                and nf.denominator == 1
                and part["approved_ma"] == railbook[net]["branches"][pad]["max_ma"]
                and (case, nf) in CELLS,
                "case, value, or prior rating changed",
            )
            options = eligible(case, int(nf), high_mv + 50, "SA")
            need(options, "no candidate at required voltage")
            alt = options[0]
            point = dec(part["rated_v"]) / dec(part["ir_min_mohm"])
            models[name] = dict(
                original_page=part["source"],
                original_rated_v=part["rated_v"],
                original_ir_min_mohm=part["ir_min_mohm"],
                original_60s_point_ua=q(point),
                same_eia_only=alt,
                reduced_nameplate_voltage=alt["rated_mv"] < 1000 * part["rated_v"],
                alternative_codes=[v["catalog_code"] for v in options[1:]],
            )
            anchor += F(alt["hot_point_nominal_basis_ua"])
            tdk += point
            present[pad] = dict(original=name, supply=part["supply"])
            if part["approved_ma"] is not None:
                present[pad]["original_approved_ma"] = part["approved_ma"]
        # A substitution removes the old shunts. Do not transfer their
        # operating evidence to the proposed parts or charge them twice.
        remaining = headroom(railbook[net])
        free = headroom(railbook[net], replace_caps=True)
        factor = requirement(free, anchor, F()) if free >= 0 else None
        rails[net] = dict(
            pads=present,
            other_unbounded=sorted(set(railbook[net]["missing"]) - labels),
            free_for_all_unproven_ua=int(remaining),
            **(dict(replacement_free_ua=int(free)) if free != remaining else {}),
            original_sum_at_test_points_ua=q(tdk),
            candidate_sum_at_hot_points_ua=q(anchor),
            maximum_k_if_no_other_load=q(factor) if factor is not None else None,
            room_for_other_ua_if_k_one=q(free - anchor),
            proof_needed=(
                "K*sum_hot_point_uA + other_uA <= replacement_free_uA. No transfer of prior capacitor limits."
                if remaining != free
                else "K*sum_hot_point_uA + other_uA <= free_uA. K and other loads still need independent evidence."
            ),
            warranted_k=None,
            operating_ua=None,
        )
    return dict(
        schema="MLCCHotScreen/1",
        board=old["board"],
        base=old["test_condition"],
        unknown=old["unknown"],
        library=old["library_sha256"],
        raw={name: dict(url=url, sha256=d) for name, (url, d) in RAW.items()},
        md_locator="KPD Hi Rel Med 09/23 pp.1,3,5-6. MLCC catalog pp.78,80,82.",
        physical_background=TECH + "#page=15",
        rails=rails,
        parts=models,
        ambient_c=[0, 45],
        assumed_part_c=[0, 75],
        required_output_mv=[3201, high_mv],
        alternative_screen_mv_max=high_mv + 50,
        duty="Conditional load accounting in the original rail window. Screening allows a further 50 mV, not added to the resistor ledger.",
        excluded=[
            "no post-assembly in-service DC limit",
            "temperature/voltage monotonicity and time unverified",
            "nominal capacitance basis for IR product, no DC bias or aging bound",
            "stock, body, land, mounting, ESR, effective C, transients and stability unverified",
        ],
        approved_output_ma=old["operating_upper_ma"],
        adopted=False,
        measured=False,
    )


def verify(pkg, expected_source_sha256, raw=None):
    path = Path(pkg)
    data = (path / "source.json" if path.is_dir() else path).read_bytes()
    need(sha256(data).hexdigest() == expected_source_sha256, "source mismatch")
    if raw is not None:
        verify_raw(raw)
    report = assess(json.loads(data, object_pairs_hook=unique))
    return dict(report, source_sha256=expected_source_sha256)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("package", type=Path)
    ap.add_argument("--expect-source", required=True)
    ap.add_argument("--raw", type=Path)
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--out", type=Path)
    group.add_argument("--check", type=Path)
    args = ap.parse_args()
    report = verify(args.package, args.expect_source, args.raw)
    encoded = (
        json.dumps(
            report, allow_nan=False, sort_keys=True, ensure_ascii=False, indent=2
        )
        + "\n"
    ).encode()
    if args.check:
        need(args.check.read_bytes() == encoded, "report mismatch")
        print("matched", sha256(encoded).hexdigest())
    elif args.out:
        args.out.write_bytes(encoded)
    else:
        print(encoded.decode(), end="")


if __name__ == "__main__":
    main()
