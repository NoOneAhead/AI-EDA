"""Independent cold readback of shared-input, separately regulated FPWM branches."""

from copy import deepcopy
from pathlib import Path
from math import dist, ceil
import re

import carrier_physical_061 as carrier
import buck_parts_038 as old
from delivery_042 import digest, verified, partition, footprint, mm
from usb_parts_032 import require, rejects
from usb_review_046 import Paths, pin_xy
from peer_061 import ratings, operating_row


def cards(root=Path("."), drawing_file=None):
    root = Path(root) / "library"
    path = root / "buck/parts.json"
    drawing_file = drawing_file or path.with_name("lands.json")
    b = verified(path)
    head = b["headers"]["power"]
    names = {
        head,
        b["regulator"],
        b["input_bulk"],
        b["input_hf"],
        b["boot"],
        b["output_bulk"],
        *b["resistors"],
        *(t["inductor"] for t in b["recommendations"]),
    }
    require(all(re.fullmatch(r"[A-Za-z0-9_.-]+", m) for m in names), "unsafe MPN")
    paths = {m: (root if m == head else root / "power/devices") / (m + ".json") for m in sorted(names)}
    devices = {m: verified(p) for m, p in paths.items()}
    require(
        b["schema"] == "BuckParts/1" and b["input_qty"] == b["output_qty"] == 2,
        "branch profile",
    )
    require(
        all(x["mpn"] == m and x["sources"][0].startswith("https://") for m, x in devices.items()),
        "unreferenced device",
    )
    table = verified(drawing_file)
    old.fields(table, schema="BookLands/1", units="um", base_sha256=digest(path))
    require(
        set(table["parts"]) == {b[k] for k in ("input_bulk", "input_hf", "boot", "output_bulk")},
        "capacitor coverage",
    )
    return dict(
        book=b,
        devices=devices,
        pads=table["parts"],
        hashes={m: digest(p) for m, p in paths.items()},
        carrier=verified(root / "mcu_carrier/parts.json")["interfaces"],
        carrier_sha256=digest(root / "mcu_carrier/parts.json"),
        book_sha256=digest(path),
        land_sha256=digest(drawing_file),
    )


def lands(mpn, pool):
    card = pool["devices"][mpn]
    p = card["parameters"]
    geometry = card["geometry"]
    header = pool["book"]["headers"]["power"]
    row = pool["pads"].get(mpn)
    drill = None
    if mpn == pool["book"]["regulator"]:
        old.fields(
            card,
            package="DDC0006A",
            geometry="sot(6,0.95mm,2.70mm,1.10mm,0.60mm)",
            source_sha256="8cc7e8bc4ef9adbaaebf47d6059a847796b004ad3cd82ce99102a0fa590693ea",
        )
        old.fields(p, mode="FPWM", body_max_um=[3050, 3050], mask_max_um=70)
        sites = old.standard_sites(old.REG)
        body = p["body_max_um"]
        height = ceil(p["height_max_mm"] * 1000)
    else:
        raw = footprint(geometry)
        sites = [list(x[:4]) for x in raw]
        if mpn == header:
            cfg = pool["carrier"]
            drill = cfg["pth_um"]
            w, h, height = cfg["envelope_um"][mpn]
            body = [w, h]
            require(
                sites == old.standard_sites(old.HEAD)
                and drill == [1060, 1020, 20]
                and all(x[4] == drill[1] for x in raw),
                "TSW positions and finished bore",
            )
        else:
            require(geometry.startswith("chip("), "unsupported land")
            body = [mm(v) for v in geometry[:-1].split(",")[-2:]]
            body = [max(x, y) for x, y in zip(body, p.get("body_max_um", body), strict=True)]
            height = ceil(1000 * p["height_max_mm"]) if "height_max_mm" in p else None
            if "l_h" in p:
                old.fields(card, route_keepout_um=[2500, 3500])
                require(sites == old.standard_sites(old.IND[0]), "inductor drawing")
            if row:
                require(
                    mpn.startswith(("GRM32", "GRM18")) and "cap_f" in p and p["effective_f"] is None,
                    "unsupported capacitor",
                )
                # Murata Table 2 (a,b,c). GRM18 uses the intersection of both tolerance rows.
                v, x, w, h = (
                    ("GRM32-01", 1550, 1100, 2300)
                    if mpn.startswith("GRM32")
                    else ("GRM18-01", 750, 700, 800)
                )
                old.fields(
                    row,
                    version=v,
                    source="https://www.murata.com/-/media/webrenewal/support/faqs/products/capacitor/ceramiccapacitor/cncap.ashx?la=en-us#page=21",
                    source_sha256="0eef1a1ebb224ed3d0372430a29afc1632a084fdba1d229ab553b94e37fb7a1a",
                    pads_um=[[-x, 0, w, h], [x, 0, w, h]],
                    paste_um=[[w, h], [w, h]],
                    mask_clearance_um=50,
                )
                require(
                    [s[:2] for s in sites] == [[-x, 0], [x, 0]],
                    "capacitor ordinal or offset",
                )
                sites = row["pads_um"]
                height = height or 3000
    require(height and height > 0, "body bound")
    return dict(
        sites=sites,
        paste=[[0, 0] if drill else v[2:] for v in sites],
        body=body,
        height=height,
        mask=50,
        pth=drill,
        version=row["version"] if row else None,
    )


def selection(spec, e, pool):
    """Recompute candidates from the signed recommendation table, including rejected pairs."""
    b, parts = pool["book"], pool["devices"]
    require(
        e["interfaces"] == b
        and e["book_sha256"] == pool["book_sha256"]
        and e["parts"] == parts
        and e["sha256"] == pool["hashes"],
        "material sheet, parameters or digest",
    )
    require(
        e["limits"]
        == [
            "CCM screen uses minimum L and switching frequency with typical saturation current; no validated transient or core loss limit",
            "parallel header contacts require independent current and mechanical review",
        ],
        "dropped converter limits",
    )
    old.fields(
        spec,
        op="buck_layout",
        ambient_c=[0, 45],
        vin_v=[12, 18],
        load_fraction=[0.1, 1],
        max_rise_k=30,
        ripple_pp_v=0.05,
        accuracy=0.03,
        bandwidth_hz=20e6,
        min_efficiency=0.8,
    )
    reg = parts[b["regulator"]]
    old.fields(reg, supply_mv=[4500, 36000])
    old.fields(
        reg["constraints"],
        tie=[["VIN", "EN"]],
        bypass=[
            dict(
                pin="VIN",
                value="100nF",
                center_um=5000,
                trace_um=7000,
                **{"return": "GND"},
            )
        ],
    )
    require(
        [t["name"] for t in reg["pins"]] == "GND SW VIN FB EN CB".split()
        and [t["role"] for t in reg["pins"]] == "ground_in output power_in input input passive".split(),
        "regulator pin evidence",
    )
    old.fields(
        reg["parameters"],
        mode="FPWM",
        feedback_v=[0.591, 0.609],
        vfb_v=0.6,
        fb_bias_max_na=50,
        fb_bias_test_v=1.2,
        hz_min=450000,
        hz_max=560000,
        iq_a=None,
    )
    for k, value in (
        ("input_bulk", 4.7e-6),
        ("input_hf", 1e-7),
        ("boot", 1e-7),
        ("output_bulk", 22e-6),
    ):
        m = b[k]
        old.fields(
            parts[m]["parameters"],
            cap_f=value,
            dielectric="X7R",
            tolerance=0.1,
            effective_f=None,
        )
    for m in b["resistors"]:
        old.fields(parts[m]["parameters"], tolerance=0.001, tcr_ppm_per_k=10, reference_c=20)
    rows = e["branches"]
    require(
        len(rows) == len(spec["outputs"])
        and 1 <= len(rows) <= 2
        and [r["id"] for r in rows] == list("AB"[: len(rows)]),
        "supply count",
    )
    reports = {}
    for row, target in zip(rows, spec["outputs"], strict=True):
        v = target["voltage_v"]
        (rec,) = [r for r in b["recommendations"] if r["v"] == v]
        old.fields(
            row,
            **target,
            regulator=b["regulator"],
            inductor=rec["inductor"],
            input_hf=b["input_hf"],
            input_caps=[b["input_bulk"]] * 2,
            output_caps=[b["output_bulk"]] * 2,
            boot=b["boot"],
        )
        div = row["divider"]
        require(
            div["scope"]
            == "VFB range sensitivity only; conditions, input range, copper, regulation, bias and loop stability are not certified by this comparison",
            "divider evidence",
        )
        require(len(div["options"]) == len(rec["allowed_pairs_ohm"]), "candidate inventory")
        spread = 1.001 * 1.00055 - 1
        for opt, (rt, rb) in zip(div["options"], rec["allowed_pairs_ohm"], strict=True):
            m, n = opt["top"], opt["bottom"]
            require(
                m in b["resistors"]
                and n in b["resistors"]
                and b["upper_ohm_range"][0] <= rt <= b["upper_ohm_range"][1]
                and [parts[x]["parameters"]["r_ohm"] for x in (m, n)] == opt["ohm"] == [rt, rb],
                "divider parts",
            )
            old.same(opt["nominal_v"], 0.6 * (1 + rt / rb), "nominal")
            values = [
                u * (1 + rt * (1 + s * spread) / (rb * (1 - s * spread)))
                for u, s in ((0.591, -1), (0.609, 1))
            ]
            for reported, exact in zip(opt["sensitivity_v"], values, strict=True):
                old.same(reported, exact, "divider corner")
            old.same(opt["max_error"], max(abs(x / v - 1) for x in values), "divider error")
        sel = min(div["options"], key=lambda t: t["max_error"])
        require(
            sel == div["selected"] and all(row[k] == sel[k] for k in ("top", "bottom")),
            "selection drift",
        )
        rt, rb = sel["ohm"]
        lo, hi = old.envelope(rt, rb, bias_na=50)
        p = parts[rec["inductor"]]["parameters"]
        old.fields(p, l_h=rec["l_h"], tolerance=0.2)
        peak = target["rated_a"] + v * (1 - v / 18) / (2 * 0.8 * p["l_h"] * 450000)
        old.same(row["ccm_peak_screen_a"], peak, "peak")
        reports[row["id"]] = dict(
            voltage_v=v,
            selected=[row["top"], row["bottom"]],
            tested=len(div["options"]),
            product_v=list(old.envelope(rt, rb)),
            bias_v=[lo, hi],
            lower_drop_margin_mv=1000 * (lo - 0.97 * v),
            upper_headroom_mv=1000 * (1.03 * v - hi),
            ccm_peak_a=peak,
        )
    return reports


def circuit(d, e, pool):
    """Pin partition, package metadata and independent branch connectivity."""
    q, b = d["schematic"], d["board"]
    pins = partition(q["nets"], q["nc"])
    by_id = {p["id"]: p for p in b["parts"]}
    require(
        not q["nc"]
        and len(by_id) == len(b["parts"])
        and {x: p["mpn"] for x, p in by_id.items()} == q["bom"],
        "device inventory",
    )
    header = pool["book"]["headers"]["power"]
    terminals = {}

    def component(ref, mpn, *nodes):
        require(ref in by_id and by_id[ref]["mpn"] == mpn, ref + " material")
        for i, node in enumerate(nodes, 1):
            terminals[f"{ref}.{i}"] = node

    g = b["ground"]
    vin = pins["J0.1"]
    require((vin, g) == ("VIN", "GND"), "input and reference labels")
    component("J0", header, vin, g, vin, g)
    rails = [vin, g]
    for row in e["branches"]:
        s = row["id"]
        sw, fb, boot, out = [pins[t] for t in (f"U{s}.2", f"U{s}.4", f"U{s}.6", f"L{s}.2")]
        require(
            [sw, fb, boot, out] == [name + s for name in ("SW", "FB", "BOOT", "OUT")], "output group label"
        )
        rails.extend([sw, fb, boot, out])
        component("U" + s, row["regulator"], g, sw, vin, fb, vin, boot)
        component("J" + s, header, out, g, out, g)
        for i, m in enumerate(row["input_caps"]):
            component(f"I{i}{s}", m, vin, g)
        for i, m in enumerate(row["output_caps"]):
            component(f"O{i}{s}", m, out, g)
        for ref, field, a, z in [
            ("C", "input_hf", vin, g),
            ("B", "boot", boot, sw),
            ("L", "inductor", sw, out),
            ("T", "top", out, fb),
            ("R", "bottom", fb, g),
        ]:
            component(ref + s, row[field], a, z)
    require(
        pins == terminals and len(set(rails)) == len(rails) == len(q["nets"]),
        "short, open, bootstrap, header polarity or feedback",
    )
    for ref, part in by_id.items():
        m = part["mpn"]
        pkg = part["package"]
        dev = pool["devices"][m]
        rev = lands(m, pool)
        sig = pool["hashes"][m]
        proof = f"catalog:{m} SHA256 {sig}" if m == header else f"power/devices/{m}.json sha256={sig}"
        require(
            not part["bottom"]
            and part["rot"] in (0, 90, 180, 270)
            and pkg["source"]["ref"] == proof
            and pkg["source"].get("land_revision") == rev["version"],
            ref + " source",
        )
        old.fields(pkg, body=rev["body"], height=rev["height"], kind=dev["package"])
        labels = {str(i + 1) for i in range(len(rev["sites"]))}
        require(set(part["bind"]) == set(pkg["lands"]) == labels, "package coverage")
        for i, (raw, pad, site, paste) in enumerate(
            zip(dev["pins"], rev["sites"], pkg["sites"], rev["paste"], strict=True), 1
        ):
            x, y, w, h = pad
            t = str(i)
            role = {"ground_in": "ground", "power_in": "power"}.get(raw["role"], raw["role"])
            if ref == "J0" and i in (1, 2):
                role = "source"
            require(
                raw["number"] == i
                and site == [t, raw["name"], role, [x, y], t]
                and part["bind"][t] == pins[ref + "." + t],
                ref + " pin map",
            )
            land = pkg["lands"][t]
            old.fields(
                land,
                size=[w, h],
                rect=m != header,
                mask=[w + 100, h + 100],
                paste=paste,
            )
            require(
                land.get("pth_um") == rev["pth"]
                and not any(
                    land.get(k)
                    for k in (
                        "smd",
                        "paste_offsets",
                        "chamfer_um",
                        "vip_um",
                        "extra_copper_um",
                        "paste_windows_um",
                    )
                ),
                ref + " altered land",
            )
    return pins


def application(d, spec, e, pool, pins):
    rec = {}
    vin_min, vin_max = spec["vin_v"]
    upper = {pins["J0.1"]: vin_max}
    regulators = {}
    current = {}
    for row in e["branches"]:
        s = row["id"]
        v = row["voltage_v"]
        upper[pins[f"L{s}.2"]] = v * (1 + spec["accuracy"])
        upper[pins[f"U{s}.4"]] = pool["devices"][row["regulator"]]["parameters"]["feedback_v"][1]
        current["L" + s] = row["rated_a"]
        regulators["U" + s] = row["rated_a"]
    for ref, m in d["schematic"]["bom"].items():
        card = pool["devices"][m]
        p = card["parameters"]
        stress = {}
        limit = {}
        if ref in regulators:
            low, high = card["supply_mv"]
            limit.update(
                vin_low_v=vin_min - low / 1000,
                vin_high_v=high / 1000 - vin_max,
                load_a=p["rated_a"] - regulators[ref],
            )
            stress["mask_high_um"] = p["mask_max_um"] - (50 + 20 + 1)
            gap = "Switch and bootstrap transients, FPWM loss, Tj, DDC example R50 and registration"
        elif ref in current:
            limit["irp_a"] = p["irp_40k_a"] - current[ref]
            gap = "IRP is a reference-board rating. Actual biased L, saturation, winding rise and core loss"
        elif "cap_f" in p:
            voltage = upper.get(pins[ref + ".1"])
            if voltage is None:
                voltage = pool["devices"][pool["book"]["regulator"]]["parameters"]["bootstrap_min_rated_v"]
            limit["rated_v"] = p["rated_v"] - voltage
            gap = "Nominal X7R only. Ordering suffix, envelope, effective C, ESR/ESL, ripple current, mounting"
        elif "r_ohm" in p:
            v = upper[pins[ref + ".1"]]
            limit["rated_v"] = p["rated_v"] - v
            stress["p70_w"] = p["rated_w"] - v**2 / (
                p["r_ohm"] * (1 - p["tolerance"]) * (1 - p["tcr_ppm_per_k"] * 55e-6)
            )
            gap = "Actual film temperature, derating and transient stress"
        else:
            require(m == pool["book"]["headers"]["power"], "unsupported application")
            limit["pitch_um"] = -abs(p["pitch_um"] - 2540)
            stress["ref_diagonal_clearance_um"] = p["hole_um"] - 76 - 640 * 2**0.5
            gap = "Nominal square post only. Mating, polarization, simultaneous current, insertion and separate wave assembly"
        bad = sorted(k for k, v in limit.items() if v < 0)
        rec[ref] = dict(
            mpn=m,
            limits=p,
            source=card["sources"],
            sha256=pool["hashes"][m],
            margins=limit,
            violations=bad,
            requires=[gap],
            pressure=stress,
            status="FAIL" if bad else "UNKNOWN",
        )
    failed = sorted(k for k, v in rec.items() if v["violations"])
    a = dict(
        components=rec,
        failed=failed,
        missing=sorted(rec.keys() - set(failed)),
        status="FAIL" if failed else "UNKNOWN",
    )
    ratings(a, d["schematic"]["bom"])
    return a


def bypass(d, e, pool, pins):
    b = d["board"]
    q = d["schematic"]
    pos = pin_xy(b)
    ground = b["ground"]
    planes = set(b["planes"].values())
    graphs = {}
    exits = {}
    traces = {r["net"]: r for r in d["routes"]}
    for r in d["routes"]:
        net = r["net"]
        terms = {k: pos[k] for k in q["nets"][net]}
        # The mounted header barrels are additional through paths, not routed vias.
        barrels = [
            dict(at=pt[:2], first=1, last=len(b["copper"]))
            for k, pt in terms.items()
            if q["bom"][k.split(".")[0]] == pool["book"]["headers"]["power"]
        ]
        g = graphs[net] = Paths(b, dict(r, vias=r["vias"] + barrels), terms)
        if net in planes:
            exits[net] = {k: g.exit(k) for k in terms}
            require(None not in exits[net].values(), "no plane path " + net)
        else:
            reached = g.shortest(next(iter(terms)))
            require(all(x in reached for x in terms.values()), "open " + net)
    require(
        len(graphs) == len(d["routes"]) == len(q["nets"]) and ground in planes,
        "missing rails",
    )
    near = b["rules"]["near"]
    supply = pins["J0.1"]
    top = Paths(b, dict(traces[supply], vias=[]), graphs[supply].terminals)
    checks = []
    issues = []
    unseen = []
    caps = set()
    for row in e["branches"]:
        s = row["id"]
        for a, t in (
            ("C.1", "U.3"),
            ("C.2", "U.1"),
            ("B.1", "U.6"),
            ("B.2", "U.2"),
            ("O0.1", "L.2"),
            ("O1.1", "L.2"),
            ("I0.1", "U.3"),
            ("I1.1", "U.3"),
        ):
            x, y = (u.replace(".", s + ".") for u in (a, t))
            caps.add(x.split(".")[0])
            require(pins[x] == pins[y], "bypass net")
            path = graphs[pins[x]].shortest(x).get(pos[y])
            center = dist(pos[x][:2], pos[y][:2])
            result = dict(
                cap=x,
                to=y,
                center_um=center,
                trace_um=None if path is None else path[0],
                via_steps=None if path is None else path[1],
                plane=pins[x] in planes,
            )
            if a == "C.1":
                rule = pool["devices"][row["regulator"]]["constraints"]["bypass"][0]
                require([x, y, rule["center_um"]] in near, "missing bypass rule")
                path = top.shortest(x).get(pos[y])
                result["top_trace_um"] = None if path is None else path[0]
                result["trace_limit_um"] = rule["trace_um"]
                if center > rule["center_um"] or (path and path[0] > rule["trace_um"]):
                    issues.append(x)
                elif not path:
                    unseen.append(x)
            checks.append(result)
    required = {k for k, m in q["bom"].items() if "cap_f" in pool["devices"][m]["parameters"]}
    require(caps == required, "missing bypass")
    for a, t, limit in near:
        require(dist(pos[a][:2], pos[t][:2]) <= limit, "distance " + a)
    return dict(
        status="FAIL" if issues or unseen else "PASS",
        capacitors=len(caps),
        rows=checks,
        first_plane_um=exits,
        missing=unseen,
        violations=issues,
        scope="VIN bypass requires an L1 centreline path. Plane distances end at the first connection. No current-sharing, EMI or effective capacitance proof.",
    )


def evaluate(d, src, spec, pool):
    e = src["electrical"]
    selected, pins = binding(d, src, spec, pool)
    m14 = bypass(d, e, pool, pins)
    direct = {t["cap"]: t for t in m14["rows"] if "top_trace_um" in t}
    claims = src["solution"]["bypass"]
    require(
        {x["from"] for x in claims} == set(direct) and len(claims) == len(direct),
        "reported bypass coverage",
    )
    for claim in claims:
        t = direct[claim["from"]]
        old.fields(claim, to=t["to"], limit_um=t["trace_limit_um"], radius_um=5000)
        old.same(claim["center_um"], t["center_um"], "bypass centre")
        if t["top_trace_um"] is not None:
            require(
                ceil(t["top_trace_um"]) <= claim["upper_um"] <= claim["limit_um"],
                "unsubstantiated bypass trace",
            )
    app = application(d, spec, e, pool, pins)
    output = sum(x["voltage_v"] * x["rated_a"] for x in spec["outputs"])
    rails = dict(
        input=pins["J0.1"],
        ground=pins["J0.2"],
        outputs={s: pins[f"L{s}.2"] for s in selected},
    )
    return dict(
        erc=True,
        status="FAIL" if app["failed"] else "PASS",
        m14=m14,
        application=app,
        rails=rails,
        electrical=selected,
        operating={
            "M04": operating_row(
                ["Closed-loop regulation, copper, connectors, current sharing and FB bias at nominal VFB"],
                {
                    s + "_fb_pressure_mv": min(x["lower_drop_margin_mv"], x["upper_headroom_mv"])
                    for s, x in selected.items()
                },
            ),
            "M05": operating_row(
                ["FPWM input current, core loss, ambient model, 40 K IRP test board and junction rise"],
                {},
            ),
            "M06": operating_row(
                ["Reverse current, bias, ESR, ESL, loop response and bandwidth-limited ripple"],
                {},
            ),
        },
        nominal_w=output,
        loss_budget_w=output * (1 / spec["min_efficiency"] - 1),
        scope="Offline checks. VFB bias pressure uses 1.2 V test, not a bound at 0.6 V. Mask stress includes 20 um shift and 1 um etch. No thermal, measured, manufacturing or efficiency pass.",
    )


def inventory(spec, e, pool):
    """Data-only checks. Runnable before any new layout exists."""
    # Verify revisions for unselected parts too. Never require the historical winner.
    raw = {m: lands(m, pool) for m in pool["devices"]}
    candidates = selection(spec, e, pool)
    bad = {}
    for m in pool["pads"]:
        for k in ("pads_um", "paste_um"):
            copy = deepcopy(pool)
            copy["pads"][m][k][0][0] += 2
            bad[m + "/" + k] = rejects(lambda: lands(m, copy))
    for s, k in (
        ("different_value", "selected"),
        ("wrong_bound", "sensitivity_v"),
        ("extra_choice", "options"),
    ):
        copy = deepcopy(e)
        f = copy["branches"][0]["divider"]
        if k == "selected":
            f[k]["top"] = "R"
        elif k == "options":
            f[k].append(deepcopy(f[k][0]))
        else:
            f["options"][0][k][0] += 0.0001
        bad[s] = rejects(lambda: selection(spec, copy, pool))
    copy = deepcopy(e)
    copy["parts"][pool["book"]["regulator"]]["parameters"]["iq_a"] = 0
    bad["missing_iq_zero"] = rejects(lambda: selection(spec, copy, pool))
    return dict(catalog=raw, selection=candidates, rejected=bad)


def controls(d, src, spec, pool, z):
    e = src["electrical"]
    bad = inventory(spec, e, pool)["rejected"]
    branches = e["branches"]
    a = branches[0]["id"]

    def part(clone, ref):
        return next(x for x in clone["board"]["parts"] if x["id"] == ref)

    for label, ref in (
        ("reverse_supply", "J0"),
        ("switch_polarity", "B" + a),
        ("feedback_lower", "R" + a),
        ("reversed_inductor", "L" + a),
        ("two_input_pins", "I0" + a),
        ("output_group", "O0" + a),
    ):
        alt = deepcopy(d)
        terms = part(alt, ref)["bind"]
        terms["1"], terms["2"] = terms["2"], terms["1"]
        bad[label] = rejects(lambda: circuit(alt, e, pool))
    for label, ref, key in (
        ("header_drill", "J0", "pth_um"),
        ("header_paste", "J0", "paste"),
        ("regulator_clearance", "U" + a, "mask"),
        ("bypass_copper", "C" + a, "size"),
        ("bulk_paste", "O0" + a, "paste"),
    ):
        alt = deepcopy(d)
        part(alt, ref)["package"]["lands"]["1"][key][0] += 2
        bad[label] = rejects(lambda: circuit(alt, e, pool))
    alt = deepcopy(d)
    part(alt, "U" + a)["package"]["sites"][0][2] = "source"
    bad["false_return"] = rejects(lambda: circuit(alt, e, pool))
    alt = deepcopy(d)
    alt["schematic"]["bom"]["U" + a] += "-MISSING"
    bad["unknown_mpn"] = rejects(lambda: circuit(alt, e, pool))
    pins = partition(d["schematic"]["nets"], [])
    alt = deepcopy(d)
    next(x for x in alt["routes"] if x["net"] == pins["U" + a + ".6"])["lines"].clear()
    bad["open_bootstrap"] = rejects(lambda: bypass(alt, e, pool, pins))
    copy = deepcopy(pool)
    copy["devices"][pool["book"]["input_bulk"]]["parameters"]["rated_v"] = spec["vin_v"][1] - 1
    test = application(d, spec, e, copy, pins)
    require(
        set(test["failed"]) - set(z["application"]["failed"])
        == {"I" + i + r["id"] for i in "01" for r in branches},
        "missed capacitor overstress",
    )
    bad["bulk_stress"] = "FAIL"
    return bad


def sources(pool):
    return dict(
        buck=pool["book_sha256"],
        drawings=pool["land_sha256"],
        mcu_carrier=pool["carrier_sha256"],
        devices=pool["hashes"],
    )


def binding(d, src, spec, pool):
    e = src["electrical"]
    rows = selection(spec, e, pool)
    pins = circuit(d, e, pool)
    require(
        not d["open"]
        and d["schematic"] == src["schematic"]
        and src["bypass"] == d["bypass"] == [[f"C{s}.1", f"U{s}.3", 5000, 7000] for s in rows]
        and src["required_access"]
        == d["required_access"]
        == sorted(["GND", "VIN", *("OUT" + s for s in rows)]),
        "branch contract or required access",
    )
    hdr = src["header_design"]
    m = pool["book"]["headers"]["power"]
    header = lands(m, pool)
    holes = hdr["annulus"]
    old.fields(hdr, mpn=m, positive=[1, 3], pth_um=header["pth"], **{"return": [2, 4]})
    base = header["pth"][:2] + [header["sites"][0][2]]
    old.fields(
        holes,
        from_um=base,
        through_um=base,
        tool_plus_um=75,
        finished_plus_um=76,
        position_axis_um=50,
        ring_um=50,
        edge_loss_um=15,
    )
    pressure = (base[2] - max(base[0] + 75, base[1] + 76)) / 2 - 50 * 2**0.5 - 65
    old.same(holes["margin_um"], pressure, "annular pressure")
    require(hdr["fit_verified"] is False and pressure >= 0, "header fit or pressure")
    versions = {m: x["version"] for m, x in pool["pads"].items() if m in d["schematic"]["bom"].values()}
    require(
        src["book_lands"] == dict(versions=versions, sha256=pool["land_sha256"]),
        "drawing identity",
    )
    return rows, pins


def audit(pkg, mutate=True, root=Path(".")):
    from buck_origin import contract
    from common_024 import read

    d, src, idx, proof = carrier.package(Path(pkg))
    pool = cards(root)
    require(read(Path(pkg) / "request.json") == idx["execution"]["brief"], "source brief")
    spec = contract(
        dict(op="hardware_project", common=idx["execution"]["common"], brief=idx["execution"]["brief"]),
        idx,
        Path(root) / "library/brief/screen.json",
    )
    state = dict(
        board=proof["board"],
        revision=proof["revision"],
        receipt=proof["receipt_sha256"],
        routes_sha256=proof["routes_sha256"],
    )
    z = evaluate(d, src, spec, pool)
    z.update(state)
    z["application"]["binding"] = state
    z["books"] = sources(pool)
    if mutate:
        z["rejected"] = controls(d, src, spec, pool, z)
    return z
