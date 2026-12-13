"""Component IR and manufacturer profiles. Never infer an order from a grammar match."""

import math
import re
from sheet import checked, quantity, unique, locate

STATES = {
    "verified_source",
    "extracted",
    "derived",
    "estimated",
    "assumed",
    "conflicting",
    "unknown",
}
KINDS = {
    "maximum",
    "minimum",
    "typical",
    "nominal",
    "absolute",
    "recommended",
    "curve",
    "computed",
    "fitted",
    "inferred",
    "assumption",
    "measurement",
    "unknown",
    "identity",
    "geometry",
    "tolerance",
}


def blank(meta, mpn, anchor, package):
    checked(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+_-]{1,39}", mpn), "unsafe identifier")
    checked(mpn in anchor["raw"].split("\n")[0].split(" | "), "unconfirmed identity")
    return dict(
        format=1,
        revision="1.0.0",
        mpn=mpn,
        manufacturer=meta["manufacturer"],
        family=meta["family"],
        category=meta["category"],
        package=package,
        status="parsed",
        lifecycle="unknown",
        order="listed",
        evidence=[anchor],
        pins=[],
        fields={},
        missing=[],
        capabilities=["search"],
        model_level=0,
    )


def field(c, key, value, ref, kind, conditions="", state="extracted", note=None):
    checked(state in STATES and kind in KINDS, "field provenance")
    checked("doc" in ref and "raw" in ref and ref["page"] > 0, "field anchor")
    checked(
        not (ref.get("section") == "absolute" and kind != "absolute"),
        "absolute ≠ operating",
    )
    if ref not in c["evidence"]:
        c["evidence"].append(ref)
    obs = dict(
        kind=kind, conditions=conditions, state=state, evidence=c["evidence"].index(ref)
    )
    if isinstance(value, dict):
        obs.update(value)
    else:
        obs["value"] = value
    if note:
        obs["derivation"] = note
    items = c["fields"].setdefault(key, [])
    for old in items:
        if (
            old["kind"] == kind
            and old["conditions"] == conditions
            and any(old.get(k) != obs.get(k) for k in ("si", "dimension", "value"))
        ):
            old["state"] = obs["state"] = "conflicting"
    items.append(obs)


def si(c, key):
    items = c["fields"].get(key, [])
    checked(
        len(items) == 1
        and items[0]["state"] not in ("unknown", "conflicting", "assumed"),
        "ambiguous " + key,
    )
    return items[0]["si"]


def page(doc, n):
    return dict(doc, pages=[p for p in doc["pages"] if p["page"] == n])


def decode(mpn):
    r = {"mpn": mpn, "order": "unconfirmed"}
    if m := re.fullmatch(r"ERA6AEB([1-9]\d{2,3})V", mpn):
        x = m[1]
        r.update(
            package="0805",
            family="ERA6AEB",
            tolerance=0.001,
            nominal=int(x[:-1]) * 10 ** int(x[-1]),
            tcr_ppm_k=25,
            packing="paper tape",
            unit="Ω",
        )
    if m := re.fullmatch(
        r"C(0402|0603|0805|1206)C([1-9]\d)(\d)([FGJK])5([GR])ACTU", mpn
    ):
        r.update(
            package=m[1],
            family="SMD Comm",
            nominal=int(m[2]) * 10.0 ** (int(m[3]) - 12),
            tolerance={"F": 0.01, "G": 0.02, "J": 0.05, "K": 0.1}[m[4]],
            rated_v=50,
            dielectric={"G": "C0G", "R": "X7R"}[m[5]],
            unit="F",
        )
    if m := re.fullmatch(r"CRCW0805(\d+)([RK])(\d*)FKEA", mpn):
        if len(m[1] + m[3]) == 3:
            r.update(
                package="0805",
                family="CRCW0805",
                nominal=float(m[1] + "." + m[3]) * (1000 if m[2] == "K" else 1),
                unit="Ω",
                tolerance=0.01,
            )
    if "nominal" in r:
        r["order"] = "rule_only"
    return r


def terminals(c, ref):
    c["pins"] = [dict(number=i + 1, name=v, role="passive") for i, v in enumerate("AB")]
    c["orientation"] = "nonpolar"
    c["pin_basis"] = "two interchangeable terminations, project pad names A/B"
    field(c, "terminations", 2, ref, "computed", state="derived", note=c["pin_basis"])


def dimension(c, key, value, delta, ref):
    checked(value > delta >= 0, "mechanical interval")
    field(
        c, key + "_m", [(value - delta) / 1000, (value + delta) / 1000], ref, "geometry"
    )


def mlcc(meta, doc):
    d = page(doc, 1)
    identity = unique(d, r"\A[A-Z0-9]+$", label="heading")
    mpn = identity["raw"]
    code = decode(mpn)
    checked(code.get("family") == "SMD Comm", "unsupported capacitor code")
    pkg = unique(d, r"^Case Code .*\n(\d{4}) / \d+$", group=1)
    c = blank(meta, mpn, identity, "C" + pkg["raw"])
    field(c, "case", pkg["raw"], pkg, "geometry")
    rating = unique(d, r"^Measurement Condition\n(.+)$", group=1)
    for name, key, unit, kind in [
        ("Capacitance", "nominal", "capacitance", "nominal"),
        ("Tolerance", "tolerance", "fraction", "tolerance"),
        ("Voltage DC", "rated_v", "voltage", "maximum"),
    ]:
        a = unique(d, "^" + name + r"\n(.+)$", group=1, label="Specifications")
        raw = re.sub(r"(?<=\d),(?=\d{3}(?: |$))", "", a["raw"])
        field(
            c,
            key,
            quantity(raw, unit),
            a,
            kind,
            rating["raw"] if key != "rated_v" else "DC",
        )
    field(c, "test", rating["raw"], rating, "identity")
    mat = unique(d, r"^Temp\. Coefficient\n(\w+)$", group=1)
    field(c, "dielectric", mat["raw"], mat, "identity")
    temp = unique(d, r"^Applied \(TCC\)\n([^,]+),.*$", group=1)
    field(
        c,
        "thermal_bound",
        quantity(temp["raw"]),
        temp,
        "maximum",
        "relative to 25°C / 0 VDC, " + rating["raw"],
    )
    for label, key in [
        ("L", "length"),
        ("W", "width"),
        ("T", "height"),
        ("B", "termination"),
    ]:
        a = unique(
            d, "^" + label + r"\n([\d.]+mm \+/-[\d.]+mm)$", group=1, label="Dimensions"
        )
        v, t = [float(z.removesuffix("mm")) for z in a["raw"].split(" +/-")]
        dimension(c, key, v, t, a)
    terminals(c, a)
    q = unique(d, r"^Packaging Quantity\n(\d+)$", group=1)
    field(c, "reel_qty", int(q["raw"]), q, "identity")
    checked(
        pkg["raw"] == code["package"]
        and mat["raw"] == code["dielectric"]
        and all(
            math.isclose(si(c, k), code[k], rel_tol=1e-10)
            for k in ("nominal", "tolerance", "rated_v")
        ),
        "part code vs specifications",
    )
    c["missing"] = ["ESR", "ESL", "DC bias curve", "leakage model"]
    return c


def precision(meta, doc, family, drawing):
    a = unique(doc, r"^ERA[A-Z0-9]+ \| .+$", label="Specification")
    mpn, power, length, width, size, ohms, tol, tcr = a["raw"].split(" | ")
    c = blank(meta, mpn, a, "R" + size)
    code = decode(mpn)
    spec = unique(family, r"^" + code["family"] + r" \| .+$", label="Specifications")
    _, pkg, w, v, t, span, ppm = spec["raw"].split(" | ")
    checked(
        (size, power, float(tol), int(tcr))
        == (pkg, w, float(t.strip("± ")), int(ppm.strip("± ")))
        and pkg == code["package"]
        and float(ohms) == code["nominal"]
        and float(tol) / 100 == code["tolerance"]
        and int(tcr) == code["tcr_ppm_k"],
        "family mismatch",
    )
    field(c, "case", size, a, "geometry")
    field(c, "nominal", quantity(ohms + "Ω"), a, "nominal", "20°C")
    field(c, "tolerance", quantity(tol + "%"), a, "tolerance", "20°C")
    field(
        c,
        "rated_w",
        quantity(power + "W"),
        a,
        "maximum",
        "at most 85°C, check derating",
    )
    field(c, "limit_v", quantity(v + "V"), spec, "maximum", "limiting element voltage")
    field(c, "tcr", quantity(tcr + "ppm/K"), a, "maximum", "magnitude")
    rule = unique(drawing, r"^.*RCWV=.*$", label="Ratings note 2")
    field(
        c,
        "rated_v",
        quantity(f"{min(float(v), math.sqrt(float(power) * float(ohms)))}V"),
        rule,
        "computed",
        "nominal at rated power",
        "derived",
        "min(limit_v, sqrt(rated_w * nominal))",
    )
    dims = unique(
        drawing, r"^ERA6A\n(?:[\d.]+±[\d.]+\n){4}[\d.]+±[\d.]+$", label="Dimensions, mm"
    )
    for i, key in enumerate(
        ["length", "width", "top_terminal", "termination", "height"]
    ):
        value, delta = map(float, dims["raw"].splitlines()[i + 1].split("±"))
        if i < 2:
            checked(float([length, width][i]) == value, "variant size")
        dimension(c, key, value, delta, dims)
    terminals(c, dims)
    c["missing"] = ["pulse rating", "noise", "self-heating"]
    return c


def mapping(doc, meta, package):
    d = page(doc, meta["pins"])
    typ = meta["category"]
    start = 0
    if typ == "amplifier":
        pattern = r"^(IN[12][+-]|[+-]IN [AB]|OUT[12]|OUT [AB]|V[+-])\n(\d)\n(?:(\d)\n)?(I or —|I|O|—)\n[^\n]+$"
        start = unique(d, r"^.*Pin Functions: " + meta["family"] + "$")["lines"][0]
    elif typ == "ldo":
        pattern = r"^(EN|IN|GND|OUT|NC|DNC)\n(?:N/A|—|\d)\n(\d)\n(?:\d\n[\d, ]+\n)?(I|O|—)\n[^\n]+$"
    else:
        pattern = r"^(A|Y|GND|VCC|NC|DNC)\n(\d)\n(?:[A-Z\d, -]+\n){4}(Input|Output|Ground|Power terminal|No connect)$"
    pins = []
    for r in locate(d, pattern, label="Pin Functions " + package):
        if r["lines"][0] <= start:
            continue
        m = re.fullmatch(pattern, r["raw"])
        label = m[1]
        if typ == "amplifier" and m[3]:
            checked(m[2] == m[3], "multiple package assignments")
        role = {
            "NC": "nc",
            "DNC": "dnc",
            "GND": "ground",
            "V-": "negative",
            "V+": "power",
            "VCC": "power",
            "IN": "power",
        }.get(label, "output" if m.groups()[-1] in ("Output", "O") else "input")
        pins.append(dict(number=int(m[2]), name=label, role=role, source=r))
    return sorted(pins, key=lambda p: p["number"])


def lands(doc, meta, pkg):
    d = page(doc, meta["land"])
    if pkg == "D":
        a = unique(
            d,
            r"^\[[\d.]+\]\n6X .*\n\[[\d.]+\]\n8X .*\n\[[\d.]+\]\n8X .*\n\[[\d.]+\]$",
            label="D0008A example board layout",
        )
        span, pitch, length, width = map(float, re.findall(r"\[([\d.]+)\]", a["raw"]))
        typ = "soic"
    elif pkg == "DBV":
        a = unique(
            d,
            r"^5X .*?\n5X .*?\n\([\d.]+\)\n\([\d.]+\)\n2X \([\d.]+\)$",
            label="DBV0005A example board layout",
        )
        length, width, span, outer, pitch = map(
            float, re.findall(r"\(([\d.]+)\)", a["raw"])
        )
        checked(abs(outer - 2 * pitch) < 1e-6, "pitch check")
        typ = "sot"
    else:
        return None
    unique(d, "^" + pkg + ("0008A" if typ == "soic" else "0005A") + "$")
    return dict(
        origin="vendor example",
        pitch=pitch,
        span=span,
        length=length,
        width=width,
        type=typ,
        unit="mm",
        source=a,
    )


def option(meta, doc):
    family, kind = meta["family"], meta["category"]
    roc = page(doc, meta["roc"])
    a = unique(
        roc,
        r"^MIN\n(?:NOM\n)?MAX\nUNIT\n(?:VS|VIN|VCC|Input range, VIN)\n(?:Supply voltage[^\n]*\n|Input voltage\n)?(?:Operating\n)?[\d.]+\n[\d.]+\nV$",
        scope="recommended",
        label="Recommended Operating Conditions",
    )
    lo, hi = map(float, a["raw"].splitlines()[-3:-1])
    checked(0 < lo < hi, "supply range")
    pattern = (
        r"^([A-Z0-9]+)\n(Active)\nProduction\n([A-Z0-9-]+) \(([A-Z]+)\) \| (\d+)\n"
        r"(\d+) \| ([A-Z &]+)\nYes\n(?:[^\n]+\n){1,5}?(-?\d+) to (-?\d+)$"
    )
    items = []
    allowed = {
        "amplifier": r"I(?:D|DGK|PW)[RT]",
        "ldo": r"(?:12|18|28|33)PDBV[RT]",
        "logic": r"(?:DBV|DCK)[RT]",
    }
    for n in meta["order"]:
        for row in locate(page(doc, n), pattern, label="Package option addendum"):
            mpn, status, pkg, code, num, qty, carrier, cold, hot = re.fullmatch(
                pattern, row["raw"]
            ).groups()
            if not re.fullmatch(family + allowed[kind], mpn):
                continue
            checked(mpn.endswith(code + mpn[-1]), "package code mismatch")
            c = blank(meta, mpn, row, pkg + "-" + num)
            c.update(
                package_code=code,
                lifecycle=status.lower(),
                suffix=mpn[len(family) :],
                reel_qty=int(qty),
                carrier=carrier,
                temperature_c=[int(cold), int(hot)],
                pin_count=int(num),
            )
            for key, value in [("supply_min", lo), ("supply_max", hi)]:
                field(
                    c,
                    key,
                    quantity(str(value) + "V"),
                    a,
                    "recommended",
                    "normal operation, see table header",
                )
            c["pins"] = mapping(doc, meta, code)
            c["land"] = lands(doc, meta, code)
            c["orientation"] = "unverified"
            if kind == "amplifier":
                ec = page(doc, meta["ec"])
                ref = unique(
                    ec,
                    r"^GB[WP]\nGain[- ]bandwidth product\n(?:VS = [^\n]+\n)?[\d.]+\nMHz$",
                    label="Frequency response",
                )
                field(
                    c,
                    "gbw",
                    quantity("".join(ref["raw"].splitlines()[-2:])),
                    ref,
                    "typical",
                    "TA=25°C; "
                    + (" / ".join(ref["raw"].splitlines()[2:-2]) or "EC header"),
                )
                ref = unique(
                    ec,
                    r"^VOS\nInput offset voltage\n(?:VS = .+\n)?±?[\d.]+\n±?[\d.]+\nmV$",
                    label="Electrical characteristics",
                )
                lines = ref["raw"].splitlines()
                cond = "TA=25°C RL=10kΩ VCM=Vout=VS/2; " + (
                    lines[2] if len(lines) == 6 else "see EC header"
                )
                for key, v, k in [
                    ("vos_typ", lines[-3], "typical"),
                    ("vos_max", lines[-2], "maximum"),
                ]:
                    field(c, key, quantity(v.lstrip("±") + "mV"), ref, k, cond)
                common = unique(
                    ec,
                    r"^VCM\nCommon-mode voltage.*\n.*\n\(V-\) - [\d.]+\n\(V\+\) \+ [\d.]+\nV$",
                    label="Common mode",
                )
                field(
                    c,
                    "common_mode",
                    [
                        float(line[5:].replace(" ", ""))
                        for line in common["raw"].splitlines()[-3:-1]
                    ],
                    common,
                    "recommended",
                    "offsets from V-,V+ at EC header, V",
                )
                field(
                    c,
                    "channels",
                    len([p for p in c["pins"] if p["role"] == "output"]),
                    row,
                    "computed",
                    state="derived",
                    note="count OUT in Pin Functions",
                )
                c["missing"] = [
                    "guaranteed output swing under user load",
                    "slew and stability model",
                    "noise model",
                ]
            elif kind == "ldo":
                ref = unique(
                    roc,
                    r"^(?:IOUT\n(?:Output current\n)?|Output current, IOUT\n)0\n[\d.]+\nmA$",
                    scope="recommended",
                )
                field(
                    c,
                    "current_max",
                    quantity(ref["raw"].splitlines()[-2] + "mA"),
                    ref,
                    "recommended",
                    "see thermal and dropout limits",
                )
                field(
                    c,
                    "output_v",
                    quantity(str(int(c["suffix"][:2]) / 10) + "V"),
                    row,
                    "computed",
                    "fixed, screening only",
                    "derived",
                    "two-digit output option, tenths of V",
                )
                c["missing"] = [
                    "dropout vs current",
                    "stability",
                    "startup",
                    "thermal envelope",
                ]
            else:
                c["missing"] = ["timing and IO transfer model"]
            behavior_fields(c, doc, meta)
            items.append(c)
    checked(items, "no bound options")
    return items


def junction(meta, doc):
    diode = meta["category"] == "diode"
    name = meta["id"]
    identity = unique(
        page(doc, 1),
        r"^"
        + name
        + (r"\nSOT-23" if diode else r"\n[\d.]+ x [\d.]+ mm SMD Chip LED Lamp")
        + "$",
        label="Ordering" if diode else "Heading",
    )
    c = blank(meta, name, identity, "SOT-23" if diode else "LED0805")
    if diode:
        a = unique(
            page(doc, 1),
            r"^Reverse Voltage\nVR\n\d+\nV(?:olts)?$",
            label="Maximum Ratings",
        )
        field(
            c,
            "reverse_v",
            quantity(a["raw"].splitlines()[2] + "V"),
            a,
            "absolute",
            "maximum ratings, p1",
        )
        vf = unique(
            page(doc, 2),
            r"^Forward Voltage\n(?:\(IF = [\d.]+ mA\)\n){5}VF\n(?:-\n){5}(?:[\d.]+\n){10}V$",
            label="Electrical Characteristics",
        )
        z = vf["raw"].splitlines()
        for i in range(5):
            for k, idx in [("typical", 12), ("maximum", 17)]:
                field(
                    c,
                    "forward_v",
                    quantity(z[idx + i] + "V"),
                    vf,
                    k,
                    "TA=25°C " + z[i + 1],
                )
    else:
        vf = unique(
            page(doc, 2),
            r"^Forward Voltage IF = .+\nVF.*\n.+\n[\d.]+\n[\d.]+\nV$",
            label="Electrical / Optical",
        )
        for kind, x in zip(["typical", "maximum"], vf["raw"].splitlines()[-3:-1]):
            field(
                c,
                "forward_v",
                quantity(x + "V"),
                vf,
                kind,
                "TA=25°C " + vf["raw"].splitlines()[0],
            )
    c["missing"] = [
        "polarity review",
        "leakage and breakdown model",
        "temperature response",
    ]
    return c


def behavior_fields(c, doc, meta):
    if c["category"] == "amplifier":
        d = page(doc, meta["ec"])
        unique(d, r"^PARAMETER\nTEST CONDITIONS\nMIN\nTYP\nMAX\nUNIT$")
        a = unique(
            d,
            r"^AOL\nOpen-loop voltage gain\n(?:.*\n){1,6}?\d{2,3}\n\d{3}$",
            label="Open-loop gain",
        )
        field(
            c,
            "open_loop_typ",
            quantity(a["raw"].splitlines()[-1] + "dB"),
            a,
            "typical",
            "TA=25°C, " + " ".join(a["raw"].splitlines()[-4:-2]),
        )
        for key, pattern, u in [
            ("slew", r"^SR\nSlew rate\n(?:[^\n]*\n)?[\d.]+\nV/μs$", "V/μs"),
            ("bias_i", r"^IB\nInput bias current\n±?[\d.]+\npA$", "pA"),
        ]:
            rows = locate(d, pattern, label="Electrical characteristics")
            if len(rows) == 1:
                a = rows[0]
                field(
                    c,
                    key,
                    quantity(a["raw"].splitlines()[-2].lstrip("±") + u),
                    a,
                    "typical",
                    "EC header, see row",
                )
            else:
                c["missing"].append(key)
    if c["category"] == "ldo":
        a = unique(
            doc,
            r"^xx\(x\) is the nominal output voltage\..*two digits are used$",
            label="Device nomenclature",
        )
        field(c, "encoding", "100mV", a, "identity")
        r = unique(
            doc,
            r"^IGND\nGround (?:pin )?current\n(?:TJ = 25°C, )?IOUT = 0 ?mA\n(?:[\d.]+\n){2,3}μA$",
            label="Ground current",
        )
        field(
            c,
            "iq",
            quantity(r["raw"].splitlines()[-3] + "μA"),
            r,
            "typical",
            "0 mA load, 25°C",
        )
        vs = si(c, "output_v")
        rows = locate(
            doc,
            r"^(?:[\d.]+ ?V ≤ ?VOUT < [\d.]+ ?V|VOUT = [\d.]+ V)(?:, -40°C ≤TJ ≤125°C)?\n(?:\d+\n)?\d+$(?!\n\d+$)",
            label="VDO, mV",
        )
        for a in rows:
            cond = a["raw"].splitlines()[0]
            bounds = [float(x) for x in re.findall(r"([\d.]+) ?V", cond)]
            if not bounds or not (
                bounds[0] <= vs < bounds[1] if len(bounds) == 2 else vs == bounds[0]
            ):
                continue
            if "TJ" not in cond:
                lines = page(doc, a["page"])["pages"][0]["lines"]
                head = "\n".join(x["text"] for x in lines[: a["lines"][0]])
                if (
                    "Dropout voltage" not in head
                    or "+125°C" not in head.split("Dropout voltage")[-1]
                ):
                    continue
            field(
                c,
                "dropout_max",
                quantity(a["raw"].splitlines()[-1] + "mV"),
                a,
                "maximum",
                f"DBV at {si(c, 'current_max')} A, TJ -40..125°C, see VDO row",
            )
