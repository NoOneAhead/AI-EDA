"""Fixed independent expectations. Only standard-library arithmetic and transcribed holdout oracles."""

import json
from decimal import Decimal
from pathlib import Path

P = Path("examples/component21")
rows = []


def case(group, query, expected):
    rows.append(
        dict(
            id=f"{group}-{len(rows) + 1:03}", group=group, input=query, expect=expected
        )
    )


def generate():
    for name, unit, factor in [
        ("µF", "F", "1e-6"),
        ("μH", "H", "1e-6"),
        ("mΩ", "Ohm", ".001"),
        ("kHz", "Hz", "1000"),
        ("mA", "A", ".001"),
        ("ns", "s", "1e-9"),
        ("mW", "W", ".001"),
        ("mm", "m", ".001"),
        ("kΩ", "Ohm", "1000"),
        ("ppm/K", "1/K", ".000001"),
        ("pF", "F", "1e-12"),
        ("%", "ratio", ".01"),
        ("MHz", "Hz", "1e6"),
        ("nV/√Hz", "V/√Hz", "1e-9"),
        ("nC", "C", "1e-9"),
    ]:
        for n in ["1", "4.7", "10", "22", "100", "1.5e2", "220", "3.3"]:
            case(
                "units",
                dict(op="quantity", text=n + " " + name),
                dict(
                    value=float(Decimal(n) * Decimal(factor)),
                    unit=unit,
                    guaranteed=False,
                ),
            )
    for amp in ["1", "3.3", "4.7", "5", "10", "12", "24", "35"]:
        for detail, lo, hi in [
            ("±10%", 0.9, 1.1),
            ("+2%/-1%", 0.99, 1.02),
            ("±5%", 0.95, 1.05),
        ]:
            case(
                "tolerance",
                dict(op="quantity", text=f"{amp} V {detail}"),
                dict(low=float(amp) * lo, high=float(amp) * hi),
            )
        for left, right in [("[", ")"), ("(", "]"), ("(", ")"), ("[", "]")]:
            case(
                "interval",
                dict(op="quantity", text=left + amp + " A, 40 A" + right),
                dict(
                    value=None,
                    low=float(amp),
                    high=40,
                    closed=[left == "[", right == "]"],
                ),
            )
    for f in [
        "1 V ±1 A",
        "0 H",
        "3 MAP",
        "NaN V",
        "1e400 A",
        "-1 mF",
        "1 V ±-1%",
        "[3 mW,2 mW]",
        "[1 V,2 F]",
        "[3 V,3 V)",
        "-274°C",
        "[2 A,3 volts)",
        "1 µ",
        "1 Ω +10%/-3s",
        "1 M",
        "1 V ±100%",
        "--5 mV",
        "1 mV +/-2H",
        "1.1.1 F",
        "1 KV",
        "5 uAmp",
        "2.0 v",
        "-12 W",
        "1 dBm ±5m",
        "[0 V,4 V)",
    ]:
        case("invalid", dict(op="quantity", text=f, positive=True), "reject")
    for raw, expected in [
        ("220 mΩ at 25°C", dict(condition="25°C", value=0.22)),
        ("2 A peak under 1 ms", dict(kind="peak", condition="1 ms")),
        ("1 A continuous", dict(kind="continuous", value=1)),
        ("3 A RMS", dict(kind="RMS")),
        ("25°C ±5°C", dict(low=293.15, high=303.15)),
        ("-20 dB", dict(value=-20, unit="dB")),
        ("12 mA typical", dict(kind="typical", guaranteed=False)),
    ]:
        case("conditions", dict(op="quantity", text=raw), expected)
    for m, maker, package in [
        ("LMR54410DBVR", "Texas Instruments", "DBV0006A"),
        ("TPS7A2033PDBVR", "Texas Instruments", "DBV0005A"),
        ("SN65HVD72DR", "Texas Instruments", "D0008A"),
        ("OPA2376AIDR", "Texas Instruments", "D0008A"),
        ("CL31A226KAHNNNE", "Samsung Electro-Mechanics", "C1206"),
        ("CL32B475KBJNNNE", "Samsung Electro-Mechanics", "C1210"),
        ("CL10B104KB8NNNC", "Samsung Electro-Mechanics", "C0603"),
        ("IHLP2525CZER100M01", "Vishay", "IHLP2525CZ"),
        ("IHLP2525CZER100M11", "Vishay", "IHLP2525CZ"),
    ]:
        case(
            "identity",
            dict(op="inspect", mpn=m),
            dict(mpn=m, maker=maker, package=package),
        )
        case("suffix", dict(op="inspect", mpn=m + "Z"), "reject")
        case("revision", dict(op="inspect", mpn=m, revision="stale"), "reject")
        case("lab", dict(op="qualify", mpn=m, field="measured"), dict(status="unknown"))
        case("evidence", dict(op="verify", mpn=m), dict(mpn=m))
    for m, o in json.loads(
        Path("knowledge/data21/oracles_holdout.json").read_bytes()
    ).items():
        for k, n in o["facts"].items():
            case("parameters", dict(op="inspect", mpn=m, field="parameters"), {k: n})
        for i, n in enumerate(o.get("names", "A B").split(), 1):
            case(
                "pin",
                dict(op="inspect", mpn=m, field="pins"),
                [i, n, o.get("roles", "passive passive").split()[i - 1]],
            )
        for mode in ["flip", "count", "pin1", "stencil", "scale", "mask"]:
            case("land", dict(mpn=m, mutation=mode), "reject")
    for i in range(1, 6):
        for q in (
            dict(x=-1),
            dict(x=1),
            dict(x=0.25, guaranteed=True),
            dict(x=0.25, condition="different"),
            dict(x="10 V"),
        ):
            case(
                "domain",
                dict(op="curve", mpn="TLV75533PDBVR", id=f"TLV755P-5-13-{i}", **q),
                "reject",
            )
    for m in [
        "LMR54410DBVR",
        "TPS7A2033PDBVR",
        "OPA2376AIDR",
        "SN65HVD72DR",
        "IHLP2525CZER100M01",
    ]:
        for mode in [
            "no_source",
            "changed_parameter",
            "junction",
            "wrong_role",
            "broken_pin",
        ]:
            case("fault", dict(mode=mode, mpn=m), "guarded")
    for mode in (
        "A",
        "p06",
        "holdout",
        "eco",
        "current",
        "power",
        "typical",
        "corrupt",
        "cross_page",
        "footnote",
        "ground",
        "assembly",
        "orientation",
        "wrong_role",
        "invalid_rating",
        "false_review",
        "table",
        "scanned",
        "external",
        "voltages",
        "energy",
        "thermals",
        "tabs",
        "schema",
    ):
        case("integration", dict(mode=mode), "guarded")
    out = P / "oracles.json"
    data = (
        json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        + "\n"
    ).encode()
    if out.exists() and out.read_bytes() != data:
        raise ValueError("frozen cases changed")
    out.write_bytes(data)
    print(len(rows))


if __name__ == "__main__":
    generate()
