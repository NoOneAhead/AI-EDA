"""Independent checks on a placement diagnostic. No CAM, probe, release or acceptance status inferred."""

from collections import Counter
from copy import deepcopy
from itertools import combinations
from pathlib import Path
import argparse
import json
import math
import mcu_fab_053 as f
from mcu_fab_053 import check, read, fab


def normalized(x):
    pl = x["placement"]
    b = pl["board"]
    pins = {p["id"] + "." + s[0] for p in b["parts"] for s in p["package"]["sites"]}
    nc = {
        p["id"] + "." + s[0]
        for p in b["parts"]
        for s in p["package"]["sites"]
        if s[2] in ("unused", "nc")
    }
    q = dict(nets=x["nets"], bom=x["bom"], nc=sorted(nc))
    check(set(f.nlist(q)) == pins, "E_PIN_SET")
    d = dict(
        schematic=q,
        board=b,
        bypass=[
            [r[k] for k in ["from", "to", "radius_um", "trace_limit_um"]]
            for r in pl["bypass"]
        ],
    )
    return d


def inspect(x):
    d = normalized(x)
    b = d["board"]
    q = d["schematic"]
    spec, units = f.family_contract(d)
    links = f.nlist(q)
    gaps = {}
    pinmap = {}
    headers = {}
    for p in b["parts"]:
        k = p["id"]
        o = p["package"]
        r = p["rot"]
        cx, cy = p["at"]
        check(type(r) is int and r in (0, 90, 180, 270) and not p["bottom"], "E_FACE")
        check(k not in gaps and p["mpn"] == q["bom"][k], "E_PART")
        family = spec[k]
        m = f.package_frame(p["mpn"])
        if m:
            ext, names, lands = m
        else:
            name = f.oracle.SERIES if family == fab.SWITCH_SERIES else family
            ext = (
                [1050, 550, 550]
                if family == fab.ANALOG_BYPASS
                else f.oracle.EXTENT[name]
            )
            names = f.oracle.ordinal_names(family)
            lands = (
                [[-400, 0, 400, 600], [400, 0, 400, 600]]
                if family == fab.ANALOG_BYPASS
                else f.oracle.footprint(name)
            )
        check(
            o["body"] + [o["height"]] == ext
            and o["court"] >= 200
            and o["tolerance"] >= 50,
            "E_EXTENT",
            k,
        )
        w, h = fab.flip(o["body"], r)
        e = o["court"] + o["tolerance"]
        rect = (cx - w // 2 - e, cy - h // 2 - e, cx + w // 2 + e, cy + h // 2 + e)
        gaps[k] = rect
        for a, z in [
            ([300, 300], [v - 300 for v in b["size"]]),
            b["rules"]["window"].get(k, [[0, 0], b["size"]]),
        ]:
            check(
                all(rect[i] >= a[i] and rect[i + 2] <= z[i] for i in (0, 1)),
                "E_WINDOW",
                k,
            )

        def rotate(u, v):
            return [(u, v), (-v, u), (-u, -v), (v, -u)][r // 90]

        header = family in (f.oracle.TSW, f.oracle.TSW6)
        check(
            len(names) == len(lands) == len(o["sites"]) == len(o["lands"])
            and p["bind"].keys() <= o["lands"].keys(),
            "E_LENGTH",
        )
        for j, (n, land, site) in enumerate(
            zip(names, lands, o["sites"], strict=True), 1
        ):
            t = f"{k}.{j}"
            u, v, w, h = land
            check(
                site[0] == site[4] == str(j)
                and site[1] == n
                and site[3] == [u, v]
                and o["lands"][str(j)]["size"] == [w, h],
                "E_SHAPE",
                t,
            )
            check(links[t] == p["bind"].get(str(j)), "E_BIND", t)
            dx, dy = rotate(u, v)
            pinmap[t] = [cx + dx, cy + dy]
            if header:
                dx, dy = rotate(2540 * ((j - 1) // 2), -2540 * ((j - 1) % 2))
                first = pinmap[k + ".1"]
                check([first[0] + dx, first[1] + dy] == pinmap[t], "E_PITCH", t)
        if header:
            headers[k] = dict(rotation=r, pin1=pinmap[k + ".1"])
    check(
        len(gaps) == len(q["bom"])
        and len(set(map(tuple, pinmap.values()))) == len(links),
        "E_UNIQUE",
    )
    gap = min(
        (max(a[0] - z[2], z[0] - a[2], a[1] - z[3], z[1] - a[3]), k, owner)
        for (k, a), (owner, z) in combinations(gaps.items(), 2)
    )
    check(gap[0] > 0, "E_COURT", gap)
    radii = []
    for cap, endpoint, limit, _ in d["bypass"]:
        radius = math.dist(pinmap[cap], pinmap[endpoint])
        check(radius <= limit, "E_RADIUS", (cap, endpoint))
        radii.append((limit - radius, cap, endpoint))
    lineends = Counter(
        (tuple(pt), r["net"])
        for r in x["placement"]["routes"]
        for a, z, _ in r["lines"]
        for pt in [a, z]
    )
    # Contact elsewhere on a pad or a direct plane connection can be legal.
    # Report exact coincidences without treating misses as open nets.
    endpoints = {
        k: lineends[(tuple(at), links[k])] for k, at in pinmap.items() if links[k]
    }
    return dict(
        input_status=x["placement"]["ok"],
        reported_connected=x["placement"]["connected"],
        reported_open=x["placement"]["open"],
        reported_missed=x["placement"]["missed"],
        pads=len(pinmap),
        nets=len(q["nets"]),
        pins_um=pinmap,
        headers=headers,
        controllers=units,
        boot=f.boot_reference(d),
        bypass=len(radii),
        least_bypass_center_margin_um=min(radii),
        least_axis_separation_after_allowances_um=gap,
        window_count=len(b["rules"]["window"]),
        pins_on_same_net_line_end=sum(v > 0 for v in endpoints.values()),
        other_pins=sorted(k for k, v in endpoints.items() if not v),
        scope="Placement diagnostic only. Unused site labels are cross-checked against the controller policy. No net connectivity, manufacturing or test evidence inferred.",
    )


def mutate(x):
    tests = {}

    def edit(label, fn, code):
        trial = deepcopy(x)
        fn(trial)
        check(trial != x, "E_NOOP")
        try:
            inspect(trial)
        except ValueError as exc:
            check(str(exc).split()[0] == code, "E_UNEXPECTED", (label, str(exc)))
            tests[label] = code
        else:
            raise ValueError("E_ACCEPTED " + label)

    def mcu(t):
        return next(p for p in t["placement"]["board"]["parts"] if p["mpn"] == f.MCU)

    def header(t):
        return next(
            p
            for p in t["placement"]["board"]["parts"]
            if p["mpn"] in (f.oracle.TSW, f.oracle.TSW6)
        )

    edit(
        "undersized", lambda t: mcu(t)["package"].update(body=[9000, 9000]), "E_EXTENT"
    )
    edit("clockwise_swap", lambda t: header(t)["package"]["sites"].reverse(), "E_SHAPE")
    edit("non_orthogonal", lambda t: header(t).update(rot=45), "E_FACE")
    edit("out_of_window", lambda t: header(t).update(at=[0, 0]), "E_WINDOW")
    edit("missing_binding", lambda t: header(t)["bind"].pop("1"), "E_BIND")
    edit("vddio2_open", lambda t: mcu(t)["bind"].pop("36"), "E_BIND")
    return tests


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--capture", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    data = args.capture.read_bytes()
    capture = read(data)
    result = inspect(capture)
    result["mutations"] = mutate(capture)
    result["capture_sha256"] = fab.sha(data)
    result["dependencies"] = {
        k.name: fab.sha(k.read_bytes())
        for k in (Path(__file__), Path(f.__file__), Path(fab.__file__))
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf8", newline="\n") as fp:
        json.dump(result, fp, allow_nan=False, indent=2)
        fp.write("\n")
    print(
        result["pads"],
        result["reported_connected"],
        "of",
        result["nets"],
        result["reported_open"],
        len(result["mutations"]),
    )
