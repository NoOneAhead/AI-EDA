"""Offline fixture and process-window verifier; no commands sent to instruments.
Run from the project root with the same independent parsers as mcu_fab_052.py.
All lengths in micrometres, XY in the artwork's top-view reference frame.
"""

import argparse
import json
import math
import sys
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcu_fab_052 as nominal
import readback_034 as rb
from readback_034 import check, read, sha


# The existing test policy, distinct from the additional tolerance model below.
FIXTURE = dict(
    tip_um=250,
    position_um=60,
    keepout_radius_um=750,
    min_pitch_um=1500,
    edge_um=1500,
    face="both",
    no_access=[],
)
WINDOW = dict(
    outline_um=100,
    mask_axis_um=15,
    hole_axis_um=50,
    bore_diameter_um=75,
    max_tail_um=12000,
    max_sway_deg=2,
    aperture_edge_error_um=10,
)


def window_for(x, w):
    """Historical projects used one 75 um envelope. A new artwork target
    carries *diameter* limits for two distinct manufacturing operations."""
    source = x["source"]
    if "drill_design" not in source:
        return w
    target = source["drill_design"]
    check(
        isinstance(target, dict)
        and target.get("position_axis_um") == w["hole_axis_um"] == 50
        and target.get("tool_plus_um") == 75
        and target.get("finished_plus_um") == 76
        and (
            "tool_diameter_um" not in w
            or (w["tool_diameter_um"] == 75 and w["bore_diameter_um"] == 76)
        ),
        "E_DRILL_TOLERANCE",
    )
    return dict(
        w,
        tool_diameter_um=target["tool_plus_um"],
        bore_diameter_um=target["finished_plus_um"],
    )


def linked(package):
    # Re-read raw Gerber/Excellon, BOM, placements, markings, pin partition,
    # complete same- and cross-net geometry. No Rust pass flag is an oracle.
    fab = nominal.inspect(package)
    receipt = read((package / "receipt.json").read_bytes())
    check(
        fab["package_sha256"] == sha((package / "receipt.json").read_bytes()),
        "E_RECEIPT",
    )
    files = rb.contents(package / "cam")
    sides = (1, len(fab["fab"]["copper_um"]))
    decoded = {
        f"{kind}{i}": list(rb.signals(files, f"{kind}{i}.gbr"))
        for i in sides
        for kind in ("L", "Mask", "Paste")
    }
    packet = {
        k: read((package / (k + ".json")).read_bytes())
        for k in ("design", "assembly", "schematic", "source")
    }
    return dict(
        **packet,
        receipt=receipt,
        process=read(files["process.json"]),
        parsed=decoded,
        fab=fab,
    )


def domains(x):
    d = x["design"]
    b = d["board"]
    g = b["ground"]
    netlist = d["schematic"]["nets"]
    pins = nominal.nlist(d["schematic"])
    required = set()
    by_role = set()
    for row in x["schematic"]["terminals"]:
        kind = row["kind"]
        k = row["net"]
        check((pins[row["id"]] or "") == k, "E_TERMINAL_NET", row["id"])
        if row["role"] in {"source", "power", "ground"}:
            by_role.add(k)
        if kind in {"RAIL", "RETURN"}:
            check(k and (kind == "RETURN") == (k == g), "E_RAIL_POLARITY", row["id"])
            required.add(k)
    check(required == by_role and g in required and len(required) > 1, "E_RAIL_ROLE")
    terminal_paths = rb.unique(
        [(p["net"], sorted(p["terminals"])) for p in b["rules"]["power"]["paths"]]
    )
    check(terminal_paths == {k: sorted(netlist[k]) for k in required}, "E_POWER_PATH")
    check(d["physical"]["cases"], "E_NO_LOAD")
    for case in d["physical"]["cases"]:
        seen = set()
        for load in case["conditions"]["loads"]:
            out, ret = map(pins.__getitem__, load["source"])
            dest, back = map(pins.__getitem__, load["sink"])
            check(
                out == dest and out != g and ret == back == g and load["voltage_v"] > 0,
                "E_LOAD_POLARITY",
                load,
            )
            seen.update((out, g))
        check(seen == required, "E_LOAD_RAIL")
    headers = {}
    for part in x["assembly"]["parts"]:
        if not part["header"]:
            continue
        routes = {p["id"]: p["net"] for p in part["pins"]}
        check(
            g in routes.values()
            and all((pins[i] or "") == k for i, k in routes.items()),
            "E_HEADER_REFERENCE",
            part["id"],
        )
        headers[part["id"]] = routes
    contacts = rb.unique([(c["net"], c) for c in d["contacts"]])
    check(
        required == set(contacts) == set(b["probes"]) == set(x["process"]["fixture"])
        and len(b["probes"]) == len(required),
        "E_RAIL_SET",
    )
    check(
        x["process"]["fixture"]
        == {k: [c["at"], c["layer"]] for k, c in contacts.items()},
        "E_REGISTRATION",
    )
    check(
        x["fab"]["assembly"]["ok"]
        and x["fab"]["dft"]["geometry_ok"]
        and not x["receipt"]["access"]["missing"],
        "E_DFT_EVIDENCE",
    )
    return g, headers, contacts


def rect_distance(at, center, half):
    return math.hypot(
        *(max(abs(x - y) - r, 0) for x, y, r in zip(at, center, half, strict=True))
    )


def fixture(x, w):
    w = window_for(x, w)
    tool_delta = w.get("tool_diameter_um", w["bore_diameter_um"])
    g, headers, contacts = domains(x)
    b = x["design"]["board"]
    q = x["design"]["fixture"]
    check(q == FIXTURE, "E_PROBE_POLICY")
    face = len(b["copper"])
    mask_err = math.sqrt(2) * w["mask_axis_um"]
    hole_err = math.sqrt(2) * w["hole_axis_um"]
    tip = q["tip_um"] / 2 + q["position_um"]
    radius = q["keepout_radius_um"] + q["position_um"]
    # A normal-entry cylindrical keepout extends through the whole assembly.
    # Opposite-face probes are in disjoint half-spaces. Translation of each
    # probe, drill and mask is taken independently in the restrictive direction.
    results = {}
    for k, c in sorted(contacts.items()):
        a = c["at"]
        i = c["layer"]
        check(i in (1, face) and c["contact"] == "probe", "E_FACE")
        check(
            x["parsed"][f"L{i}"].count(nominal.flash(a, c["copper_um"])) == 1,
            "E_TP_COPPER",
            k,
        )
        aperture = nominal.flash(a, c["opening_um"])
        openings = x["parsed"][f"Mask{i}"]
        check(openings.count(aperture) == 1, "E_TP_OPENING", k)
        metrics = {
            "copper": c["copper_um"] / 2 - tip,
            "mask": c["opening_um"] / 2 - mask_err - tip,
            "edge": min(*a, *(v - j for v, j in zip(b["size"], a, strict=True)))
            - q["edge_um"]
            - q["position_um"]
            - w["outline_um"],
        }
        for rail, other in contacts.items():
            if rail != k and i == other["layer"]:
                metrics["pitch/" + rail] = (
                    math.dist(a, other["at"])
                    - 2 * q["position_um"]
                    - max(q["min_pitch_um"], 2 * q["keepout_radius_um"])
                )
        for part in b["parts"]:
            if part["bottom"] != (i == face):
                continue
            pkg = part["package"]
            half = [
                n / 2 + pkg["court"] + pkg["tolerance"]
                for n in nominal.flip(pkg["body"], part["rot"])
            ]
            metrics["part/" + part["id"]] = rect_distance(a, part["at"], half) - radius
        for j, cmd in enumerate(openings):
            if cmd == aperture:
                continue
            dark, shape, width, height, center, to = cmd
            check(dark and to is None and shape in ("rect", "round"), "E_MASK_SHAPE")
            clear = (
                math.dist(a, center) - width / 2
                if shape == "round"
                else rect_distance(a, center, (width / 2, height / 2))
            )
            metrics[f"other_opening/{j}"] = clear - mask_err - radius
        for j, hole in enumerate(x["process"]["drill_table"]):
            h = hole["hole"]
            # A through lead that fits must be inside the finished aperture
            # at exit. Reserve its full swept disc for the specified tail.
            bore = (h["finished"] + w["bore_diameter_um"]) / 2
            dist = math.dist(a, h["at"]) - hole_err - radius
            metrics[f"drill/{j}"] = dist - (h["tool"] + tool_delta) / 2
            if i == face and hole.get("component_terminal"):
                metrics["tail/" + hole["component_terminal"]] = (
                    dist
                    - bore
                    - w["max_tail_um"] * math.tan(math.radians(w["max_sway_deg"]))
                )
        # Demand that the complete tip area is paste-free, not just its centre.
        for cmd in x["parsed"][f"Paste{i}"]:
            check(cmd[0] and cmd[1] == "rect" and cmd[5] is None, "E_PASTE_SHAPE")
            check(
                rect_distance(a, cmd[4], (cmd[2] / 2, cmd[3] / 2))
                > tip + w["aperture_edge_error_um"],
                "E_TP_PASTE",
            )
        minima = {}
        for name, v in metrics.items():
            label = name.split("/")[0]
            check(math.isfinite(v) and v >= 0, "E_PROBE_" + label.upper(), (k, name, v))
            if label not in minima or minima[label]["margin_um"] > v:
                minima[label] = dict(feature=name, margin_um=v)
        results[k] = dict(
            face=i,
            at_um=a,
            checks=len(metrics),
            minimum_margin_um=min(metrics.values()),
            bounds=minima,
            pins=sorted(x["design"]["schematic"]["nets"][k]),
        )
    return dict(
        reference=g,
        pairs=[[k, g] for k in results if k != g],
        contacts=results,
        header_map=headers,
        untested_signals=sorted(set(x["design"]["schematic"]["nets"]) - set(results)),
        model="simultaneous normal cylindrical envelope, both faces, top-view XY",
        required_test_fixture=q,
        max_tube_radius_um=q["keepout_radius_um"],
    )


def mutations(x, supplemental=None):
    failures = {}

    def reject(label, code, fn=None, w=WINDOW):
        data = deepcopy(x)
        if fn is not None:
            fn(data)
            check(data != x, "E_NO_MUTATION", label)
        try:
            fixture(data, w)
        except ValueError as exc:
            check(str(exc).split()[0] == code, "E_WRONG_DIAGNOSTIC", (label, str(exc)))
            failures[label] = code
            return
        raise ValueError("accepted mutation " + label)

    def point(data, bottom=False):
        contacts = data["design"]["contacts"]
        return next((c for c in contacts if (c["layer"] == 1) != bottom), contacts[0])

    def alter(data, field):
        c = point(data)
        key, diameter = {"L": "copper_um", "Mask": "opening_um"}[field], 100
        group = data["parsed"][field + str(c["layer"])]
        index = group.index(nominal.flash(c["at"], c[key]))
        c[key] = diameter
        group[index] = nominal.flash(c["at"], diameter)

    def obstruction(data):
        c = point(data)
        part = next(p for p in data["design"]["board"]["parts"] if not p["bottom"])
        part["bottom"] = c["layer"] != 1
        part["at"] = c["at"]

    def adjacent(data):
        contacts = data["design"]["contacts"]
        c, z = next(
            (a, b)
            for a in contacts
            for b in contacts
            if a != b and a["layer"] == b["layer"]
        )
        z["at"] = [c["at"][0] + 690, c["at"][1]]
        data["process"]["fixture"][z["net"]][0] = z["at"]
        for layer, key in (
            (f"L{z['layer']}", "copper_um"),
            (f"Mask{z['layer']}", "opening_um"),
        ):
            data["parsed"][layer].append(nominal.flash(z["at"], z[key]))

    def unplug(data):
        pin = next(
            s
            for p in data["assembly"]["parts"]
            if p["header"]
            for s in p["pins"]
            if s["net"] == data["design"]["board"]["ground"]
        )
        pin["net"] = ""

    def fake_mask(data):
        c = point(data)
        data["parsed"][f"Mask{c['layer']}"].append(
            nominal.flash([c["at"][0] + 400, c["at"][1]], 100)
        )

    def tail(data):
        c = point(data, True)
        if c["layer"] == 1:
            # A top-only board still needs a unit counterexample for the
            # bottom lead model. Move a single probe only in this throwaway
            # copy. Verify the new pose before injecting the actual fault.
            bottom = len(data["design"]["board"]["copper"])
            for old in data["design"]["contacts"]:
                trial = deepcopy(data)
                temp = next(
                    v for v in trial["design"]["contacts"] if v["net"] == old["net"]
                )
                temp["layer"] = bottom
                trial["process"]["fixture"][temp["net"]][1] = bottom
                for base, key in (("L", "copper_um"), ("Mask", "opening_um")):
                    flash = nominal.flash(temp["at"], temp[key])
                    trial["parsed"][base + "1"].remove(flash)
                    trial["parsed"][base + str(bottom)].append(flash)
                try:
                    fixture(trial, WINDOW)
                except ValueError:
                    continue
                data.update(trial)
                c = temp
                if supplemental is not None:
                    supplemental.append(
                        dict(
                            test="protruding_tail",
                            net=c["net"],
                            source_layer=1,
                            mutant_layer=bottom,
                            scope="Additional geometry-only negative fixture. Original probe and acceptance results unchanged.",
                        )
                    )
                break
            else:
                raise ValueError("E_TEST_TAIL_SEED")
        lead = next(
            (r for r in data["process"]["drill_table"] if r.get("component_terminal")),
            None,
        )
        if lead is None:
            lead = deepcopy(data["process"]["drill_table"][0])
            lead["component_terminal"] = "X1.1"
            # A routed via has no tail. Inject an actual reference header
            # bore into this throwaway fixture, not a narrower via bore.
            lead["hole"].update(tool=1060, finished=1020, land=1800)
            lead.update(finish="plated_open", assembly="lead", annulus_um=370)
            data["process"]["drill_table"].append(lead)
            if supplemental is not None:
                supplemental.append(
                    dict(
                        test="injected_tail",
                        net=c["net"],
                        scope="Negative control only. No solder tails on the submitted assembly.",
                    )
                )
        lead["hole"]["at"] = [c["at"][0] + 1600, c["at"][1]]

    def shift_drill(data):
        data["process"]["drill_table"][0]["hole"]["at"] = point(data, True)["at"]

    if "drill_design" in x["source"]:
        reject(
            "tool_vs_bore",
            "E_DRILL_TOLERANCE",
            lambda y: y["source"]["drill_design"].update(tool_plus_um=76),
        )
        reject(
            "understated_bore",
            "E_DRILL_TOLERANCE",
            lambda y: y["source"]["drill_design"].update(finished_plus_um=75),
        )
    reject("no_probe", "E_RAIL_SET", lambda y: y["design"]["contacts"].pop())
    reject(
        "no_path",
        "E_POWER_PATH",
        lambda y: y["design"]["board"]["rules"]["power"]["paths"].pop(),
    )
    reject(
        "no_aperture",
        "E_TP_OPENING",
        lambda y: y["parsed"][f"Mask{point(y)['layer']}"].clear(),
    )
    reject(
        "no_copper",
        "E_TP_COPPER",
        lambda y: y["parsed"][f"L{point(y)['layer']}"].clear(),
    )
    reject("shrink_copper", "E_PROBE_COPPER", lambda y: alter(y, "L"))
    reject("shrink_opening", "E_PROBE_MASK", lambda y: alter(y, "Mask"))
    reject(
        "wrong_cam_map",
        "E_REGISTRATION",
        lambda y: y["process"]["fixture"][point(y)["net"]][0].reverse(),
    )
    reject(
        "partial_claim",
        "E_DFT_EVIDENCE",
        lambda y: y["receipt"]["access"].update(missing=["?"]),
    )
    reject(
        "reversed_source",
        "E_LOAD_POLARITY",
        lambda y: y["design"]["physical"]["cases"][0]["conditions"]["loads"][0][
            "source"
        ].reverse(),
    )
    reject("header_return", "E_HEADER_REFERENCE", unplug)
    reject(
        "terminal_flip",
        "E_RAIL_POLARITY",
        lambda y: next(
            s for s in y["schematic"]["terminals"] if s["kind"] == "RETURN"
        ).update(kind="RAIL"),
    )
    reject(
        "changed_tip",
        "E_PROBE_POLICY",
        lambda y: y["design"]["fixture"].update(tip_um=300),
    )
    reject(
        "prohibited_region",
        "E_PROBE_POLICY",
        lambda y: y["design"]["fixture"].update(no_access=[[0, 0]]),
    )
    reject(
        "one_face",
        "E_PROBE_POLICY",
        lambda y: y["design"]["fixture"].update(face="top"),
    )
    reject(
        "missing_ground_pin",
        "E_RAIL_ROLE",
        lambda y: [
            r.update(role="passive")
            for r in y["schematic"]["terminals"]
            if r["kind"] == "RETURN"
        ],
    )
    reject(
        "solder_on_test_pad",
        "E_TP_PASTE",
        lambda y: y["parsed"][f"Paste{point(y)['layer']}"].append(
            nominal.flash(point(y)["at"], 100, 100, True)
        ),
    )
    reject("occupied_column", "E_PROBE_PART", obstruction)
    reject("pitch", "E_PROBE_PITCH", adjacent)
    reject("adjacent_opening", "E_PROBE_OTHER_OPENING", fake_mask)
    reject("drill_overlap", "E_PROBE_DRILL", shift_drill)
    reject("protruding_tail", "E_PROBE_TAIL", tail)
    reject(
        "outline_shift",
        "E_PROBE_EDGE",
        w=dict(WINDOW, outline_um=max(x["design"]["board"]["size"])),
    )
    return failures


def audit(package, mutate=False):
    x = linked(package)
    result = fixture(x, WINDOW)
    return dict(
        board=x["design"]["key"],
        revision=x["receipt"]["revision"],
        receipt_sha256=x["fab"]["package_sha256"],
        method_sha256=sha(Path(__file__).read_bytes()),
        units="um",
        tolerance_window=window_for(x, WINDOW),
        coverage=result,
        m11="PASS"
        if result["contacts"] and len(result["pairs"]) + 1 == len(result["contacts"])
        else "UNKNOWN",
        mutations=mutations(x) if mutate else {},
        production="UNKNOWN",
        functional_test="UNKNOWN",
        certification="UNKNOWN",
        excluded=[
            "fixture force, board bow and contact resistance",
            "electrical operating margins",
            "non-power ICT",
        ],
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--mutate", action="store_true")
    args = p.parse_args()
    check(not args.out.resolve().is_relative_to(args.package.resolve()), "E_OUTPUT")
    report = audit(args.package, args.mutate)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf8", newline="\n") as fp:
        json.dump(report, fp, ensure_ascii=False, allow_nan=False, indent=2)
        fp.write("\n")
    print(report["revision"], report["m11"], len(report["mutations"]))
