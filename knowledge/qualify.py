"""Bounded Component IR -> Electrical IR, independent fixture checks, release projections."""

import html
import json
import math
import subprocess
from parts import decode, si
from sheet import checked, dump, atom

# Project assembly policy. Values are pad centre spacing, pad length and width, in mm.
# Reuse qualified project land families; body sizes come from separate mechanical evidence.
CHIP = {"R0805": (1.95, 0.95, 1.45), "C0805": (2, 0.9, 1.2)}
REF = {
    "amplifier": (
        "OUT1:output IN1-:input IN1+:input V-:negative IN2+:input IN2-:input OUT2:output V+:power",
        "OUT A:output|-IN A:input|+IN A:input|V-:negative|+IN B:input|-IN B:input|OUT B:output|V+:power",
    ),
    "ldo": ("IN:power GND:ground EN:input NC:nc OUT:output",),
    "logic": ("NC:nc A:input GND:ground Y:output VCC:power",),
    "resistor": ("A:passive B:passive",),
    "capacitor": ("A:passive B:passive",),
}


def validate(c):
    checked(
        c["order"] == "listed"
        and c["mpn"] == c["evidence"][0]["raw"].splitlines()[0].split(" | ")[0],
        "identity or orderability",
    )
    checked(c["status"] not in ("deprecated", "rejected"), "blocked lifecycle")
    for a in c["evidence"]:
        checked(
            a.get("raw") and len(a["doc"]) == 64 and a["page"] > 0, "missing location"
        )
    for key, values in c["fields"].items():
        for v in values:
            checked(v["state"] not in ("conflicting", "unknown"), "unresolved " + key)
            checked(0 <= v["evidence"] < len(c["evidence"]), "broken evidence")
            if "si" in v:
                checked(math.isfinite(v["si"]), "nonfinite")
    kind = c["category"]
    if kind in REF:
        pins = c["pins"]
        checked(
            [v["number"] for v in pins]
            == list(range(1, c.get("pin_count", len(pins)) + 1)),
            "pin count, gap or duplicate",
        )
        labels = [v["name"] + ":" + v["role"] for v in pins]
        checked(
            any(labels == s.split("|" if "|" in s else " ") for s in REF[kind]),
            "pin role or polarity",
        )
        checked(
            not c.get("ep_required") or any(v["name"] == "EP" for v in pins),
            "missing EP",
        )
        checked(c.get("orientation") not in ("bottom", "mirrored"), "view mismatch")
    if kind in ("resistor", "capacitor"):
        code = decode(c["mpn"])
        checked(
            code.get("order") == "rule_only"
            and c["package"][1:] == code["package"]
            and c["orientation"] == "nonpolar"
            and si(c, "rated_v") > 0
            and math.isclose(si(c, "nominal"), code["nominal"])
            and 0 < si(c, "tolerance") == code["tolerance"] < 1,
            "discrete binding",
        )
        checked(
            c["fields"]["nominal"][0]["dimension"]
            == kind.replace("resistor", "resistance").replace(
                "capacitor", "capacitance"
            ),
            "dimension mismatch",
        )
    if "supply_min" in c["fields"]:
        checked(
            0 < si(c, "supply_min") < si(c, "supply_max")
            and all(
                c["fields"][k][0]["kind"] == "recommended"
                for k in ("supply_min", "supply_max")
            ),
            "operating supply",
        )
    if kind == "capacitor":
        checked(
            si(c, "rated_v") == code["rated_v"]
            and c["fields"]["dielectric"][0]["value"] == code["dielectric"]
            and c["fields"]["nominal"][0]["conditions"]
            == c["fields"]["test"][0]["value"],
            "rating or test conditions",
        )
    if kind == "resistor":
        checked(
            math.isclose(
                si(c, "rated_v"),
                min(si(c, "limit_v"), math.sqrt(si(c, "rated_w") * si(c, "nominal"))),
            )
            and si(c, "tcr") == code["tcr_ppm_k"] / 1e6,
            "power limit or drift",
        )
    if kind == "amplifier":
        checked(
            c["fields"]["gbw"][0]["kind"] == "typical"
            and si(c, "vos_typ") <= si(c, "vos_max")
            and si(c, "gbw") > 0
            and "common_mode" in c["fields"],
            "conditions or bounds",
        )
    if kind in ("amplifier", "ldo", "logic"):
        checked(
            c["mpn"].startswith(c["family"])
            and c["mpn"].endswith(c["package_code"] + c["mpn"][-1])
            and all(p["source"]["doc"] == c["evidence"][0]["doc"] for p in c["pins"]),
            "document or package",
        )
        checked(
            c["temperature_c"][0] < c["temperature_c"][1]
            and ("%s to %s" % tuple(c["temperature_c"]))
            == c["evidence"][0]["raw"].splitlines()[-1],
            "temperature grade",
        )
    if c.get("land"):
        land = c["land"]
        checked(
            (land["type"] == "chip" or land["pitch"] > land["width"] > 0)
            and land["span"] > land["length"] > 0,
            "pad overlap",
        )


def geometry(c):
    kind = c["package"]
    if kind in CHIP:
        span, length, width = CHIP[kind]

        def size(k):
            return [round(v * 1000, 6) for v in c["fields"][k + "_m"][0]["value"]]

        low, high = size("length")
        w = size("width")[1]
        checked(
            span - length < low
            and span + length > high
            and w < width + 0.31
            and 0 < size("termination")[0] <= size("termination")[1] < low / 2,
            "project land envelope",
        )
        c["land"] = dict(
            origin="project rule v1, not manufacturer",
            type="chip",
            unit="mm",
            span=span,
            length=length,
            width=width,
            gap=round(span - length, 5),
        )
        return f"chip({span}mm,{length}mm,{width}mm,{high}mm,{math.ceil(w * 100 - 1e-6) / 100}mm)"
    if a := c.get("land"):
        return f"{a['type']}({len(c['pins'])},{a['pitch']}mm,{a['span']}mm,{a['length']}mm,{a['width']}mm)"


def fixture(c):
    kind = c["category"]
    parts = [["Vin", "V", "in", "0", 0, {"ac": 1}]]
    test = dict(op="ac", start=1000, stop=1000, points=1, out="out", waveform=True)
    note = "linear unloaded, 25 C"
    if kind == "resistor":
        r = si(c, "nominal")
        parts.extend([["Rx", "R", "in", "out", r], ["Load", "R", "out", "0", 1000]])
        expected = 1000 / (r + 1000)
    elif kind == "capacitor":
        cap = si(c, "nominal")
        parts.extend([["R", "R", "in", "out", 1000], ["Cx", "C", "out", "0", cap]])
        expected = 1 / math.hypot(1, math.tau * 1e6 * cap)
    elif kind == "inductor":
        v = si(c, "nominal")
        r = si(c, "dcr")
        parts.extend(
            [
                ["Lx", "L", "in", "x", v],
                ["R", "R", "x", "out", r],
                ["Load", "R", "out", "0", 1],
            ]
        )
        test.update(start=2e6, stop=2e6)
        expected = 1 / math.hypot(1 + r, math.tau * 2e6 * v)
    elif kind == "amplifier":
        gain = 10 ** (si(c, "open_loop_typ") / 20)
        pole = si(c, "gbw") / gain
        parts.extend(
            [
                dict(
                    id="A", type="E", p="internal", n="0", cp="in", cn="0", value=gain
                ),
                ["R", "R", "internal", "out", 1000],
                ["C", "C", "out", "0", 1 / (math.tau * 1000 * pole)],
            ]
        )
        expected = gain / math.hypot(1, 1000 / pole)
        note = "one channel open-loop AC only, dominant pole from typical Aol and GBW at their respective test points; mixed conditions, no DC swing or phase guarantee"
    elif kind == "ldo":
        expected = si(c, "output_v")
        checked(
            si(c, "supply_min") <= 5 <= si(c, "supply_max")
            and expected + si(c, "dropout_max") < 5,
            "headroom",
        )
        parts = [
            ["Vin", "V", "in", "0", 5],
            dict(
                id="Reg",
                type="ldo",
                p="out",
                n="0",
                cp="in",
                value=expected,
                iq=si(c, "iq"),
                dropout=si(c, "dropout_max"),
                rated_a=si(c, "current_max"),
            ),
            ["Load", "R", "out", "0", expected * 1000],
        ]
        test = dict(op="dc", select=["v:out"])
        note = "EN high, regulated DC, 1mA, no-load typical Iq, full-load max VDO as screen. No UVLO/startup/stability"
    elif kind == "diode":
        x = [v["si"] for v in c["fields"]["forward_v"] if v["kind"] == "typical"]
        slope = (x[2] - x[1]) / math.log(10)
        sat = 0.001 / math.expm1(x[1] / slope)
        parts = [
            ["I", "I", "0", "out", 0.01],
            dict(
                id="D",
                type="D",
                p="out",
                n="0",
                value=sat,
                n_factor=slope / (8.617333262145e-5 * 298.15),
            ),
        ]
        test = dict(op="dc", select=["v:out"])
        expected = x[2]
        note = "one junction, two-point log fit 1..10mA only, 25 C typical"
    else:
        return None
    return dict(
        ground="0", temp_c=25, source=c["mpn"] + " " + note, parts=parts, analysis=test
    ), expected


def run(exe, *args):
    result = subprocess.run(
        [str(exe), *map(str, args)], capture_output=True, timeout=20
    )
    checked(
        result.returncode == 0,
        "solver error " + str(result.stdout[:250]) + str(result.stderr[:120]),
    )
    return json.loads(result.stdout)


def drawing(c, pads, path):
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="-4700 -3600 9400 7200">',
        '<rect x="-4700" y="-3600" width="9400" height="7200" fill="#111e31"/>',
        '<g font-family="monospace" font-size="320" text-anchor="middle" fill="white">',
        f'<text y="-2910">{html.escape(c["mpn"])} / {c["status"]}</text>',
    ]
    for row, pad in zip(c["pins"], pads):
        x, y, w, h = pad["copper"][0]
        out.append(
            f'<rect x="{x - w / 2}" y="{-y - h / 2}" width="{w}" height="{h}" fill="#167369"/>'
        )
        a = x + (1170 if x > 0 else -1170)
        out.append(
            f'<text x="{a}" y="{105 - y}">{row["number"]} {html.escape(row["name"])}</text>'
        )
    out.append(
        '<text y="3000">Pad review / '
        + html.escape(c["land"]["origin"])
        + "</text></g></svg>"
    )
    atom(path, ("\n".join(out) + "\n").encode())


def qualify(c, exe, dest, documents):
    """No side effects in the live library. Stage into a new, separately selected tree."""
    validate(c)
    mpn = c["mpn"]
    c["capabilities"].append("selection")
    c["status"] = "validated"
    c["geometry"] = geometry(c)
    validate(c)
    if target := fixture(c):
        circuit, expected = target
        f = dest / "fixtures" / (mpn + ".circuit")
        digest = dump(f, circuit)
        response = run(exe, "sim", f)
        checked(response["status"] == "pass", "fixture did not converge")
        actual = (
            response["metrics"]["v:out"]
            if circuit["analysis"]["op"] == "dc"
            else response["waveform"][0][1]
        )
        checked(
            math.isclose(expected, actual, rel_tol=1e-5, abs_tol=1e-10),
            "independent response mismatch",
        )
        c.update(
            model_level=1,
            test=dict(
                status="pass",
                expected=expected,
                observed=actual,
                sha256=digest,
                scope=circuit["source"],
            ),
        )
        c["capabilities"].append("simulation")
    if c["geometry"]:
        pads = run(exe, "footprint", c["geometry"])["pads"]
        checked(len(pads) == len(c["pins"]), "pad count")
    if c["package"] in CHIP and c.get("test", {}).get("status") == "pass":
        # No polarized part can inherit this exception for interchangeable terminals.
        checked(
            c["orientation"] == "nonpolar"
            and c["category"] in ("capacitor", "resistor"),
            "not a two-terminal device",
        )
        for i, pad in enumerate(pads):
            t = c["land"]
            checked(
                pad["copper"]
                == [
                    [
                        round((2 * i - 1) * 500 * t["span"]),
                        0,
                        round(1000 * t["length"]),
                        round(1000 * t["width"]),
                    ]
                ],
                "independent footprint mismatch",
            )
        c["status"] = "qualified"
        c["capabilities"].extend(["synthesis", "layout", "export"])
        unit = "F" if c["category"] == "capacitor" else ""
        v = si(c, "nominal")
        value = f"{v * 1e9:.9g}nF" if unit else f"{v:g}"
        common = dict(
            format=1,
            mpn=mpn,
            revision=c["revision"],
            sources=[
                documents[s]["url"] for s in sorted({r["doc"] for r in c["evidence"]})
            ],
        )
        dev = dict(
            common,
            manufacturer=c["manufacturer"],
            package=c["package"],
            geometry=c["geometry"],
            pins=c["pins"],
            constraints={},
            parameters=dict(value=value),
        )
        param = dict(
            nominal=value, tolerance=si(c, "tolerance"), rated_v=si(c, "rated_v")
        )
        if not unit:
            param.update(rated_w=si(c, "rated_w"), tcr_bound=si(c, "tcr"))
        else:
            param.update(dielectric=c["fields"]["dielectric"][0]["value"])
        model = dict(
            common,
            parameters=param,
            level=1,
            validation="source cross-check and ideal fixture only",
            scope="initial tolerance at reference conditions only, not temperature/aging/assembly",
        )
        c["projections"] = {}
        for group, obj in [("devices", dev), ("electrical", model)]:
            digest = dump(dest / group / (mpn + ".json"), obj)
            atom(dest / group / (mpn + ".sha256"), (digest + "\n").encode())
            c["projections"][group] = digest
    else:
        c["missing"].append(
            "not released for PCB: land policy, orientation or model incomplete"
        )
    if c["geometry"]:
        drawing(c, pads, dest / "views" / (mpn + ".svg"))
    return c
