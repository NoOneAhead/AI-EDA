"""Offline audit of the three-phase, shared-fault-bus assembly and its installed copper."""

from collections import Counter
from copy import deepcopy
from decimal import localcontext
from math import ceil, dist, sqrt
from pathlib import Path

import buck_parts_038 as buck
import phase_parts_041 as phase
import power_041
from common_024 import sha
from compose_review_050 import top
from delivery_042 import footprint, mm, partition
from peer_origin_061 import digest
from usb_parts_032 import require, rejects
from usb_review_046 import Paths, pin_xy


def catalog(root=Path(".")):
    base = Path(root) / "library"
    hashes = {}

    def load(key):
        file = base / key / "parts.json"
        hashes[key] = sha(file)
        return phase.read(file)

    primary, control, book = map(load, ("phase", "phase_control", "phase_control/buck"))
    require(
        [p["schema"] for p in (primary, control, book)] == ["PhaseParts/1", "PhaseControl/1", "BuckParts/1"]
        and primary["parts"].keys().isdisjoint(control["parts"]),
        "book schema or duplicate",
    )
    phase.package_audit(primary)
    ctrl = control["interfaces"]
    cards = primary["parts"] | control["parts"]
    for name, names in ctrl["imports"].items():
        require(name in {"ddr", "ether", "bga"} and cards.keys().isdisjoint(names), "import")
        idx = load(name)
        cards.update({m: idx["parts"][m] for m in names})
    keys = {book[k] for k in ("input_bulk", "output_bulk", "input_hf", "regulator", "boot")}
    keys.update(row["inductor"] for row in book["recommendations"])
    keys.update(book["resistors"] + [book["headers"]["power"]])
    paths = {
        m: (base if m == book["headers"]["power"] else base / "power/devices") / (m + ".json")
        for m in sorted(keys)
    }
    devices = {m: phase.read(path) for m, path in paths.items()}
    evidence = {m: sha(path) for m, path in paths.items()}
    phase.phase_ratings(primary, devices)
    for m, p in devices.items():
        require(p["mpn"] == m and m not in cards, "device identity or duplicate")
        if m == book["headers"]["power"]:
            continue  # the embedded supplies do not have a second power inlet
        pads = (
            buck.standard_sites(m) if m == buck.REG else [list(row[:4]) for row in footprint(p["geometry"])]
        )
        data = p["parameters"]
        body = data["body_max_um"] if m == buck.REG else [mm(v) for v in p["geometry"][:-1].split(",")[-2:]]
        high = data.get("height_max_mm")
        require(high or "cap_f" in data, "missing power device height")
        cards[m] = dict(
            source=f"power/devices/{m}.json sha256={evidence[m]}",
            package=p["package"],
            pads_um=pads,
            mask_clearance_um=50,
            origin="center",
            npth_um=[],
            body_um=body,
            locator=p["sources"][0],
            height_um=ceil(high * 1000) if high else 3000,
            height_basis="card_limit" if high else "engineering_envelope",
            pins=[str(pin["number"]) for pin in p["pins"]],
            functions=[pin["name"] for pin in p["pins"]],
            roles=[pin["role"] for pin in p["pins"]],
            limits={},
            parameters=p["parameters"],
        )
    return dict(
        primary=primary,
        ctrl=ctrl,
        cards=cards,
        devices=devices,
        book=book,
        hashes=hashes,
        sources=evidence,
        values=primary["interfaces"]["passives"] | ctrl["passives"],
    )


def stencil_cards(root, pool, source):
    """Accept a new stencil only after deriving its constraints from the signed card."""
    from itertools import combinations

    path = Path(root) / "library/process/stencil.json"
    rules = phase.read(path)
    proof = source["stencil"]
    require(
        rules["schema"] == "CompoundApertures/1" and rules["unit"] == "um"
        and [rules[k] for k in ("thickness_um", "edge_loss_um", "minimum_ratio_pct",
                                "web_um", "end_margin_um")] == [110, 10, 66, 80, 50]
        and proof["rule_sha256"] == sha(path)
        and proof["revision"] == rules["revision"] and proof["scope"] == rules["scope"]
        and set(proof) == {"changed","qualified","revision","rule_sha256","scope","unresolved"}
        and proof["qualified"] is False and proof["unresolved"] == [],
        "stencil process or unresolved aperture")
    cards = deepcopy(pool["cards"])
    entries = {}
    for change in proof["changed"]:
        require(set(change) == {"part","mpn","update"}
                and set(change["update"]) == {"land","before","after","total_um2"},
                "unknown stencil claim")
        key = change["part"], change["update"]["land"]
        require(key not in entries, "duplicate stencil change")
        entries[key] = change

    def passes(r):
        w,h = r[2]-20, r[3]-20
        return min(w,h)>0 and 100*w*h >= 66*220*(w+h)

    for p in source["request"]["board"]["parts"]:
        original = pool["cards"][p["mpn"]]
        for pin, c in original.get("composite", {}).items():
            old = c["paste_windows_um"]
            if all(map(passes,old)):
                continue
            label = (p["id"], pin)
            require(label in entries, "missing aperture derivation")
            row = entries.pop(label)
            data = row["update"]
            new = data["after"]
            x, y, w, h = original["pads_um"][int(pin)-1]
            land = p["package"]["lands"][pin]
            tabs = c["extra_copper_um"]
            require(
                row["mpn"] == p["mpn"] and data["before"] == old and land["paste_windows_um"] == new
                and (x,y) == (0,0) and tabs and land["extra_copper_um"] == tabs
                and len(new) == len(old) == len(tabs)+2
                and all([u,-v,a,b] in tabs and [-u,v,a,b] in tabs
                        and 2*abs(v)-b == h and 2*abs(u)+a <= w-100 for u,v,a,b in tabs),
                "stencil source")
            footprint = [[x,y,w,h],*tabs]
            start = phase.check_union(footprint, old)
            end = phase.check_union(footprint, new)
            require(start["paste_um2"] == data["total_um2"] == end["paste_um2"]
                    and all(map(passes,new)), "stencil area or stressed release")
            # Check actual boundaries instead of relying on the proposed dimensions.
            bounds = list(map(phase.extents,new))
            for a,b in combinations(bounds,2):
                require(sum(min(v,0)**2 for v in phase.overlap(a,b)) >= 100**2,
                        "stencil web after growth")
            inner = [a for a in bounds if a[0]<0<a[2]]
            require(len(inner)==2 and inner[0][0]==inner[1][0]==-inner[0][2]==-inner[1][2]
                    and inner[0][1]==-inner[1][3] and inner[0][3]==-inner[1][1]==-50
                    and 2*inner[0][2] <= w-100, "central aperture bounds")
            for u,v,a,b in tabs:
                edges = [(left,r,t if v>0 else -bottom) for left,bottom,r,t in bounds
                         if left+r==2*u and (bottom+t)*v>0 and t-bottom==b]
                require(edges == [(u-a//2+10,u+a//2-10,abs(v)+b//2-50)], "tab aperture")
            spec=cards[p["mpn"]]["composite"][pin]
            require(spec["paste_windows_um"] in (old,new), "repeated part inconsistency")
            spec["paste_windows_um"] = new
    require(not entries, "unbound aperture changes")
    if "stock" in source:
        # Reconstruct the actual expansion applied before placement.
        from heavy_stock import declaration
        declaration({"board": source["solution"]["board"]}, source, root)
        mask = phase.read(Path(root) / "library/laminate/heavy.json")["screen"]["mask_expansion_min_um"]
        require(mask == 50, "unsupported heavy mask")
        for card in cards.values():
            key = "mask_clearance_um" if "mask_clearance_um" in card else "mask_clearance_min_um"
            card[key] = max(mask, card.get(key, 30))
    primary = dict(pool["primary"], parts={m: cards[m] for m in pool["primary"]["parts"]})
    return dict(pool, cards=cards, primary=primary)


def supply(src, pins, pool, spec):
    """Embedded BuckParts selection, checked against its own signed list and source cards."""
    b, dev, table = pool["book"], pool["devices"], src["supply"]
    require(
        table["book_sha256"] == pool["hashes"]["phase_control/buck"] and table["sources"] == pool["sources"],
        "auxiliary book or device digest",
    )
    bom = src["schematic"]["bom"]
    rules = []
    for row, rail, rec in zip(table["branches"], ("V33", "VDRV"), b["recommendations"], strict=True):
        k, v = row["id"], rec["v"]
        buck.fields(
            row,
            regulator=b["regulator"],
            inductor=rec["inductor"],
            voltage_v=v,
            rated_a=0.2,
            boot=b["boot"],
            input_hf=b["input_hf"],
            input_caps=[b["input_bulk"]] * 2,
            output_caps=[b["output_bulk"]] * 2,
        )
        reg, ind = dev[row["regulator"]], dev[row["inductor"]]
        (rule,) = reg["constraints"]["bypass"]
        buck.fields(rule, pin="VIN", value="100nF", **{"return": "GND"})
        require(dev[row["input_hf"]]["parameters"]["cap_f"] == 1e-7, "input bypass value")
        rules.append([f"C{k}.1", f"U{k}.3", rule["center_um"], rule["trace_um"]])
        sw, fb, boot = [name + k for name in ("SW", "FB", "BOOT")]
        for kind, part, nodes in (
            ("U", "regulator", ("GND", sw, "BUS", fb, "BUS", boot)),
            ("C", "input_hf", ("BUS", "GND")),
            ("B", "boot", (boot, sw)),
            ("L", "inductor", (sw, rail)),
            ("T", "top", (rail, fb)),
            ("R", "bottom", (fb, "GND")),
            ("I0", "input_bulk", ("BUS", "GND")),
            ("I1", "input_bulk", ("BUS", "GND")),
            ("O0", "output_bulk", (rail, "GND")),
            ("O1", "output_bulk", (rail, "GND")),
        ):
            ref = kind + k
            require(
                bom[ref] == (b[part] if part in ("input_bulk", "output_bulk") else row[part])
                and all(pins[f"{ref}.{i}"] == net for i, net in enumerate(nodes, 1)),
                "supply " + ref,
            )
        opts = row["divider"]["options"]
        for option, pair in zip(opts, rec["allowed_pairs_ohm"], strict=True):
            rt, rb = [dev[option[n]]["parameters"]["r_ohm"] for n in ("top", "bottom")]
            require([rt, rb] == pair == option["ohm"], "divider inventory")
            # Rust uses the larger product tolerance on both signs.
            delta = max(20 - spec["ambient_c"][0], spec["ambient_c"][1] + spec["max_rise_k"] - 20)
            spread = 1.001 * (1 + delta * 1e-5) - 1
            corners = [
                fb * (1 + rt * (1 + j * spread) / (rb * (1 - j * spread)))
                for j, fb in zip((-1, 1), reg["parameters"]["feedback_v"], strict=True)
            ]
            for m in (option["top"], option["bottom"]):
                require(m in b["resistors"], "resistor approval")
                buck.fields(dev[m]["parameters"], tolerance=0.001, reference_c=20, tcr_ppm_per_k=10)
            buck.same(option["nominal_v"], reg["parameters"]["vfb_v"] * (1 + rt / rb), "nominal")
            for reported, actual in zip(option["sensitivity_v"], corners, strict=True):
                buck.same(reported, actual, "feedback")
            buck.same(option["max_error"], max(abs(a / v - 1) for a in corners), "feedback error")
        sel = min(opts, key=lambda o: o["max_error"])
        require(
            sel == row["divider"]["selected"] and all(sel[a] == row[a] for a in ("top", "bottom")),
            "divider selection",
        )
        inductance = ind["parameters"]
        buck.same(inductance["l_h"], rec["l_h"], "inductor")
        peak = row["rated_a"] + v * (1 - v / spec["vin_v"][1]) / (
            2 * rec["l_h"] * (1 - inductance["tolerance"]) * reg["parameters"]["hz_min"]
        )
        buck.same(row["ccm_peak_screen_a"], peak, "inductor pressure")
    require(
        [r["id"] for r in table["branches"]] == ["A", "B"]
        and [r["voltage_v"] for r in table["branches"]] == [3.3, 12]
        and src["review"]["bias_v"] == [r["divider"]["selected"]["sensitivity_v"] for r in table["branches"]],
        "rail assignment",
    )
    return rules


def wiring(src, b, pool):
    """Reuse the phase endpoint map. Bind remaining monitors, passives and physical roles."""
    q, ctrl, vals = src["schematic"], pool["ctrl"], pool["values"]
    result = phase.phase_circuit(src, pool["primary"])
    pins = partition(q["nets"], q["nc"])
    bom = q["bom"]

    def pair(ref, key, *nets):
        require(
            bom[ref] == vals[key] and [pins[ref + ".1"], pins[ref + ".2"]] == list(nets), "passive " + ref
        )

    term = pool["primary"]["interfaces"]["terminals"]
    buck.fields(bom, JPWR=term["two"], JM=term["three"], JMEAS=ctrl["header9"], JPWM=ctrl["header9"])
    pair("RCLR", "r24k9", "V33", "CLEAR_N")
    pair("RARM", "r10k", "ARM", "GND")
    for tag, rail, top_r in (("BUS", "BUS", "r43k2"), ("DRV", "VDRV", "r24k9")):
        pair("M" + tag + "T", top_r, rail, "S" + tag)
        pair("M" + tag + "B", "r1k", "S" + tag, "GND")
    for label in ("FF", "MBUS", "MDRV", "MLOG", "GH", "GL"):
        if label in ("GH", "GL") and result["driver_command"] != "SAFE":
            continue
        pair("C" + label, "c100n", "V33", "GND")
    for x in "UVW":
        require(
            bom["CIN" + x] == pool["book"]["input_bulk"]
            and [pins[f"CIN{x}.{n}"] for n in (1, 2)] == ["BUS", "GND"],
            "leg bulk",
        )
        for k, v in (("CB", "c100n"), ("CD", "c1u"), ("CFD", "c470p"), ("CFB", "c470p"), ("CS", "c100n")):
            require(bom[k + x] == vals[v], "leg bypass " + k + x)
        for side in "HL":
            pair("RIN" + side + x, "r10k", "IN" + side + x, "GND")
            require(
                bom["RG" + side + x] == vals["r33"] and bom["RP" + side + x] == vals["r100k"],
                "gate resistors",
            )
    roles = {"ground_in": "ground", "power_in": "power", "io": "signal"}
    special = {
        "JPWR": ["source"] * 2,
        "JMEAS": ["ground"] + ["input"] * 8,
        "JPWM": ["ground"] + ["output"] * 7 + ["input"],
    }
    for row in src["supply"]["branches"]:
        special["L" + row["id"]] = ["passive", "source"]
    expanded = {
        k: dict(c, mask_clearance_min_um=c.get("mask_clearance_um", c.get("mask_clearance_min_um", 30)))
        for k, c in pool["cards"].items()
    }
    phase.land_audit(b["parts"], {"parts": expanded})
    physical = {}
    for p in b["parts"]:
        ref, pkg = p["id"], p["package"]
        card = expanded[bom[ref]]
        require(
            pkg["source"]["ref"] == card["source"]
            and pkg["kind"] == card["package"]
            and pkg["body"] == card["body_um"]
            and pkg["height"] == card["height_um"]
            and not p["bottom"],
            "footprint source " + ref,
        )
        for number, _, role, _, key in pkg["sites"]:
            name = ref + "." + number
            raw = special.get(ref, card["roles"])[int(number) - 1]
            physical[name] = p["bind"].get(number)
            expect = "unused" if physical[name] is None and raw != "nc" else roles.get(raw, raw)
            require(number == key and role == expect, "terminal role " + name)
    require(physical == pins and b["ground"] == "GND", "actual board pin partition")
    return result, pins


def copper(b, runs, pins, rules):
    """Rebuild heavy and bypass networks from poses and final runs, never historical pin positions."""
    policy = b["rules"]["power"]
    heavy = {"BUS": ["JPWR.1"], "GND": ["JPWR.2"]}
    for i, x in enumerate("UVW", 1):
        heavy["BUS"].append(f"QH{x}.5")
        heavy["GND"].extend(f"QL{x}.{j}" for j in range(1, 4))
        heavy["PH" + x] = [f"QH{x}.{j}" for j in range(1, 4)] + [f"QL{x}.5", f"AI{x}.1"]
        heavy["OUT" + x] = [f"AI{x}.2", f"JM.{i}"]
    require(
        {r["net"]: r["terminals"] for r in policy["paths"]} == heavy
        and all(r["vias"] == 3 for r in policy["paths"])
        and policy["neck_max_um"] == 1200
        and b["rules"]["width_um"] == {n: 1200 if n in ("BUS", "GND") else 1000 for n in heavy},
        "weakened trunk constraints",
    )
    pos, traces = pin_xy(b), {r["net"]: r for r in runs}
    require(
        __debug__ and len(traces) == len(runs) and set(traces) == set(pins.values()) - {None},
        "route inventory or assertions disabled",
    )
    actual = [
        dict(id=k, net=pins[k], at=pos[k][:2], l=pos[k][2], land=p["package"]["lands"][key])
        for p in b["parts"]
        for label, _, _, _, key in p["package"]["sites"]
        for k in [p["id"] + "." + label]
    ]
    for net in heavy:
        vias = traces[net]["vias"]
        require(
            len({tuple(v["at"]) for v in vias}) == len(vias)
            and all(v["first"] == 1 and v["last"] == len(b["copper"]) and not v["nfp"] for v in vias),
            "barrel overlap or unsupported stack",
        )
    try:
        paths = power_041.review(dict(board=b, pins=actual, routes=runs))
    except AssertionError as err:
        raise ValueError("full-width centre graph " + str(err)) from err
    rows, failed = [], []
    for a, z, radius, limit in rules:
        start, end = pos[a][:2], pos[z][:2]
        require(
            pos[a][2] == pos[z][2] == 1
            and pins[a] == pins[z]
            and [z, a.split(".")[0], radius] in b["rules"]["near"],
            "input bypass constraints",
        )
        try:
            length = top(traces[pins[a]], start, end)
        except ValueError as err:
            if str(err) != "missing explicit top path":
                raise
            length = None
        center = dist(start, end)
        if center > radius or length is None or length > limit:
            failed.append(a)
        rows.append(
            {
                "from": a,
                "to": z,
                "center_um": center,
                "radius_um": radius,
                "upper_um": length,
                "limit_um": limit,
            }
        )
    return paths, dict(
        status="FAIL" if failed else "PASS",
        rows=rows,
        violations=failed,
        scope="VIN top endpoints only. No plane shortcuts, return impedance or HF qualification.",
    )


def connected(b, runs, pins):
    positions = pin_xy(b)
    planes = set(b["planes"].values())
    require(planes == {"BUS", "GND"}, "supply planes")
    exits = {}
    for run in runs:
        k = run["net"]
        terms = {n: positions[n] for n in positions if pins[n] == k}
        barrels = [
            dict(at=pt[:2], first=1, last=len(b["copper"]))
            for n, pt in terms.items()
            if n.startswith(("JPWR.", "JM."))
        ]
        graph = Paths(b, dict(run, vias=run["vias"] + barrels), terms)
        if k in planes:
            exits[k] = {n: graph.exit(n) for n in terms}
            require(None not in exits[k].values(), "no plane access " + k)
        else:
            reached = graph.shortest(next(iter(terms)))
            require(all(p in reached for p in terms.values()), "open centre graph " + k)
    return exits


def faults(src, pool, spec, info):
    # The existing independent Decimal check is calibrated to this acquisition range and temperature span.
    buck.fields(spec, range_a=6, ambient_c=[0, 45], max_rise_k=30)
    r, selected = src["review"], src["selected"]
    d = r["dynamic"]
    alt = r["alternatives"][selected["index"]]
    require(
        selected == r["selected"]
        and selected["status"] == "BLOCKED"
        and selected["trip_a"] == alt["threshold_a"]
        and selected["divider_ohm"]
        == alt["divider_ohm"]
        == [pool["cards"][info["voc_upper"]]["parameters"]["r_ohm"], 1000]
        and pool["values"][alt["candidate"]["upper"]] == info["voc_upper"]
        and selected["enable_and_pwm_inhibit"]
        == alt["candidate"]["fast"]
        == (info["driver_command"] == "SAFE")
        and d["summary"]["qualified"] is False,
        "candidate or fault claim",
    )
    require(
        "dynamic_faults_and_startup" in src["holds"]
        and "power_thermal_and_emc" in src["holds"]
        and "independent_review_required" in src["holds"]
        and selected["functional_step_screen"] == ("step_screen" not in src["holds"])
        and (selected["error_margin_a"] >= 0) == ("current_error" not in src["holds"]),
        "dropped holds",
    )
    require(
        r["scope"]
        and r["measurement"]["scope"]
        and r["switching"]["scope"]
        and r["conditions"]["request_target_a"] == spec["trip_a"]
        and r["conditions"]["deadline_us"] == spec["shutdown_us"]
        and r["conditions"]["sine_rms_a"] == spec["phase_rms_a"],
        "missing fault scope",
    )
    modes = "positive negative load_positive load_negative open clear_open latch_stuck stuck_mid pull_open oe_stuck supply_loss"
    expected = {x + "." + m for x in "UVW" for m in modes.split()}
    rows = d["rows"]
    counts = Counter(row["conditional"] for row in rows)
    require(
        len(rows) == len(expected) == d["summary"]["cases"]
        and {v["id"] for v in rows} == expected
        and counts == selected["faults"] == d["summary"]["counts"],
        "fault census",
    )
    devices = d["request"]["chain"]["detectors"]
    detectors = {item["id"]: item for item in devices}
    require(set(detectors) == set("UVW") and len(devices)==3, "detector inventory")
    sensor = pool["cards"][phase.SENSOR]
    gates = ["UGH","UGL"] if info["driver_command"] == "SAFE" else []
    for x, item in detectors.items():
        buck.fields(item, object="AI"+x, path=["AI"+x,"CLEAR_N","FF","ARMED",*gates,"UD"+x],
                    scale=sensor["parameters"]["sensitivity_v_per_a"],
                    offset=sensor["parameters"]["zero_v"])
        buck.same(item["delay_s"], sensor["limits"]["oc_max_ns"]*1e-9, "detector timing assumption")
    for row, case in zip(rows, d["request"]["cases"], strict=True):
        channel, test = row["id"].split(".")
        normal = test.startswith("load_")
        value = spec["phase_rms_a"] * sqrt(2) if normal else spec["trip_a"]
        mode = "deviation" if test.endswith(("positive", "negative")) else test
        require(
            row["condition"] == case
            and row["path"] == detectors[channel]["path"]
            and row["object"] == detectors[channel]["object"]
            and row["channel"] == case["channel"] == channel
            and row["id"] == case["id"]
            and row["mode"] == case["mode"] == mode
            and row["qualification"] == ("FAIL" if row["conditional"] == "FAIL" else "BLOCKED")
            and case["bus_v"] == spec["vin_v"][1]
            and case["affected"] == list("UVW")
            and case["corner"] == (-1 if normal else 1),
            "fault condition",
        )
        buck.same(case["deadline_s"], spec["shutdown_us"] * 1e-6, "shutdown deadline")
        buck.same(case["value"], -value if test.endswith("negative") else value, "fault amplitude")
        if normal:
            require(row["enabled"] and not row["latched"] and row["conditional"] == "PASS", "nominal PWM")
        if test in ("positive", "negative"):
            buck.same(row["gate_off_s"] * 1e6, selected["gate_off_screen_us"], "model gate time")
            require(
                (row["conditional"] == "PASS") == (row["gate_off_s"] <= case["deadline_s"]),
                "model response claim",
            )
    with localcontext() as ctx:
        ctx.prec = 42
        from phase_041 import verify

        proof = verify(src, spec)
    monitor = pool["cards"][pool["ctrl"]["logic_uv"]]
    lim = monitor["limits"]
    release = (
        monitor["parameters"]["trip_v"]
        * (1 + lim["accuracy_pct"] / 100)
        * (1 + lim["hysteresis_max_pct"] / 100)
    )
    (logic,) = [x for x in r["undervoltage"] if x["net"] == "V33"]
    recovery = 3.3 * (1 - 0.06) - release
    buck.same(logic["release_max_screen_v"], release, "logic release")
    buck.same(logic["startup_margin_v"], recovery, "recovery pressure")
    buck.same(selected["rail_recovery_margin_v"], recovery, "recovery bound")
    buck.same(selected["error_margin_a"], spec["error_a"] - selected["error_screen_a"], "error margin")
    ratio = pool["cards"][phase.SENSOR]["limits"]["oc_step_ratio"]
    buck.same(selected["step_margin_a"], spec["trip_a"] - ratio * selected["trip_a"][1], "step margin")
    require(
        selected["full_range_below_trip"]
        == (selected["trip_a"][0] > spec["range_a"])
        == ("measurement_trip_overlap" not in src["holds"]),
        "trip overlap",
    )
    return dict(
        **proof,
        cases={v["id"]: v["conditional"] for v in rows},
        recovery_v=recovery,
        limitations=r["scope"],
        measurement=r["measurement"]["scope"],
        switching=r["switching"]["scope"],
        scope="Netlist-level conditional faults only. No post-route switching or shutdown guarantee.",
    )


def application(src, pool, spec):
    """Nominal hard limits are distinct from thermal, transient or bias pressures."""
    from peer_061 import ratings

    bom = src["schematic"]["bom"]
    lo, bus = spec["vin_v"]
    logic, drive = [r["voltage_v"] for r in src["supply"]["branches"]]
    records = {}
    for ref, m in bom.items():
        card = pool["cards"][m]
        p = card["parameters"]
        lim = card["limits"] | {k: p[k] for k in ("rated_v", "rated_w", "rated_a") if k in p}
        known, pressure = {}, {}
        if m == phase.MOS:
            known = dict(vds_v=lim["vds_v"] - bus, vgs_v=lim["vgs_abs_v"] - drive)
            gap = "Spikes, SOA, Miller turn-on, pulse loss and junction"
        elif m == phase.DRIVER:
            known = dict(
                vdd_v=min(drive - lim["input_v"][0], lim["input_v"][1] - drive), hs_v=lim["hs_v"][1] - bus
            )
            pressure["charge_v"] = src["review"]["switching"]["hb_at_end_v"] - lim["hb_hs_v"][0]
            gap = "Deadtime, actual gate charge, dv/dt and enable delay bound"
        elif m == pool["book"]["regulator"]:
            vmin, vmax = pool["devices"][m]["supply_mv"]
            known = dict(
                input_v=min(lo - vmin / 1000, vmax / 1000 - bus),
                rated_a=lim["rated_a"]
                - next(y["rated_a"] for y in src["supply"]["branches"] if ref == "U" + y["id"]),
            )
            gap = "Startup, transient duty, load envelope, losses and stability"
        elif "l_h" in p:
            (row,) = [r for r in src["supply"]["branches"] if ref == "L" + r["id"]]
            pressure["typical_isat_a"] = p["isat_typ_a"] - row["ccm_peak_screen_a"]
            gap = "Hot DCR, actual ripple, core loss and minimum saturation"
        elif "supply_v" in lim or m == phase.SENSOR:
            low, high = lim["input_v"] if m == phase.SENSOR else lim["supply_v"]
            known["supply_v"] = min(logic - low, high - logic)
            if m == phase.SENSOR:
                known["range_a"] = min(-lim["linear_a"][0], lim["linear_a"][1]) - spec["range_a"]
            gap = "Loaded rails, temperature, transient timing and interface margins"
        elif "rated_v" in lim:
            if ref.startswith(("CIN", "MBUST", "I0", "I1")) or (
                m == pool["book"]["input_hf"] and ref.startswith("C")
            ):
                voltage = bus
            elif ref.startswith(("CB", "CD", "CF", "RG", "RP", "MDRVT")):
                voltage = drive
            elif ref in ("BA", "BB"):
                voltage = pool["devices"][pool["book"]["regulator"]]["parameters"]["bootstrap_min_rated_v"]
            elif ref.startswith(("T", "O")) or ref in ("RA", "RB"):
                voltage = next(r["voltage_v"] for r in src["supply"]["branches"] if ref.endswith(r["id"]))
            else:
                voltage = logic
            known["rated_v"] = lim["rated_v"] - voltage
            gap = "Transient voltage, RMS current, effective C or resistor pulse/temperature derating"
        else:
            if ref == "JM":
                known["nominal_a"] = lim["nominal_a"] - spec["phase_rms_a"]
            gap = "Actual mating, creepage, simultaneous current and contact heating"
        bad = sorted(k for k, v in known.items() if v < 0)
        records[ref] = dict(
            mpn=m,
            source=card["source"],
            locator=card.get("locator"),
            limits=lim,
            margins=known,
            pressure=pressure,
            status="FAIL" if bad else "UNKNOWN",
            violations=bad,
            requires=[gap],
        )
    failed = sorted(k for k, row in records.items() if row["violations"])
    app = dict(
        status="FAIL" if failed else "UNKNOWN",
        components=records,
        failed=failed,
        missing=sorted(records.keys() - set(failed)),
    )
    ratings(app, bom)
    return app


def claims(src, b, runs, rules, m14):
    s = src["solution"]
    rails = sorted({b["ground"], "BUS", "V33", "VDRV"})
    require(
        src["required_access"] == sorted(b["probes"]) == rails == s["dft"]["nets"]
        and s["dft"]["ok"] is True
        and s["dft"]["key"] == s["key"]
        and s["dft"]["base_key"] == src["initial"]["solution"]["key"]
        and [r["net"] for r in sorted(runs, key=lambda r: r["net"]) if r.get("probe")] == rails,
        "probe and rail revision",
    )
    require(src["bypass"] == rules and s["bypass"] == m14["rows"], "bypass claim")
    trunk_claims(b, runs, s["trunks"])


def trunk_claims(b, runs, report):
    paths = b["rules"]["power"]["paths"]
    traces = {r["net"]: r for r in runs}
    require(
        report["ok"] is True and report["neck_max_um"] == b["rules"]["power"]["neck_max_um"]
        and len(report["paths"]) == len(paths),
        "trunk result",
    )
    for claim, path in zip(report["paths"], paths, strict=True):
        net = path["net"]
        run = traces[net]
        width = b["rules"]["width_um"][net]
        buck.fields(
            claim,
            net=net,
            terminals=path["terminals"],
            required_parallel_vias=path["vias"],
            routed_vias=len(run["vias"]),
            width_um=width,
        )
        sums = [0.0, 0.0]
        for i, (a, z, _) in enumerate(run["lines"]):
            sums[run.get("width_um", {}).get(str(i), width) < width] += dist(a, z)
        buck.same(claim["full_length_um"], sums[0], "trunk length")
        buck.same(claim["subwidth_length_um"], sums[1], "auxiliary length")


def evidence(src, spec, pool, final=None):
    from peer_061 import operating_row

    s = src["solution"]
    b, runs = s["board"], s["routes"]
    req = src["request"]
    require(
        digest(req) == src["revision"]
        and src["routed"] is True
        and src["release"] is False
        and src["qualified"] is False
        and src["measured"] is False
        and s["ok"]
        and not s["open"]
        and req["board"]["rules"]["power"] == b["rules"]["power"],
        "input revision",
    )
    info, pins = wiring(src, b, pool)
    rules = supply(src, pins, pool, spec)
    paths, m14 = copper(b, runs, pins, rules)
    m14["first_plane_um"] = connected(b, runs, pins)
    if final is not None:
        require(
            final["key"] == src["key"] == s["key"]
            and b == final["board"]
            and runs == final["routes"]
            and final["bypass"] == rules
            and final["required_access"] == src["required_access"]
            and src["placement"]["board"]
            == src["route_request"]["board"]
            == src["initial"]["solution"]["board"]
            and dict(src["placement"]["board"], probes=b["probes"]) == b
            and final["schematic"]["bom"] == src["schematic"]["bom"]
            and partition(final["schematic"]["nets"], final["schematic"]["nc"]) == pins,
            "same revision and copper",
        )
        claims(src, b, runs, rules, m14)
    dynamic = faults(src, pool, spec, info)
    app = application(src, pool, spec)
    sel = src["selected"]
    operating = dict(
        M06=operating_row(
            ["Typical nonlinearity, host, ground and magnetic coupling"], dict(error_a=sel["error_margin_a"])
        ),
        M07=operating_row(
            ["No load, phase current, delay spread or external deadtime guarantee"],
            dict(gate_model_us=spec["shutdown_us"] - sel["gate_off_screen_us"]),
        ),
        M08=operating_row(
            ["Conditional fault failures, unbounded shutdown, startup and rearm"],
            dict(
                rail_recovery_v=dynamic["recovery_v"],
                step_a=sel["step_margin_a"],
                optional_nuisance_free_a=sel["trip_a"][0] - spec["range_a"],
            ),
        ),
    )
    return dict(
        erc=True,
        status="FAIL" if app["failed"] else "PASS",
        application=app,
        operating=operating,
        m14=m14,
        trunks=paths,
        assembly=info,
        faults=dynamic,
        holds=src["holds"],
        books=pool["hashes"],
        devices=pool["sources"],
        qualified=False,
        measured=False,
        offline_only=True,
        scope="Structural ERC. Trunk cuts are centre-graph tests. No PI, SOA, fault or switching certification.",
    )


def controls(src, spec, pool):
    """Local negative controls. Never invoke the router, power simulation or a historical binary."""
    s = src["solution"]
    b = s["board"]
    info, pins = wiring(src, b, pool)
    rules = supply(src, pins, pool, spec)
    blocked = {}
    for pin, net in (
        ("QLV.5", "BUS"),
        ("AIU.7", "V33"),
        ("UDW.6", "GND"),
        ("FF.1", "V33"),
        ("UMDRV.5", "SBUS"),
        ("JPWM.2", "INLU"),
        ("JM.2", "OUTU"),
    ):
        q = deepcopy(src["schematic"])
        q["nets"][pins[pin]].remove(pin)
        q["nets"][net].append(pin)
        blocked[pin] = rejects(lambda: wiring(dict(src, schematic=q), b, pool))
    for pin, net in (("UA.5", "GND"), ("TB.2", "FBA"), ("LB.1", "SWA"), ("CA.2", "BUS")):
        blocked[pin] = rejects(lambda: supply(src, pins | {pin: net}, pool, spec))
    altered = deepcopy(src["supply"])
    altered["branches"][1]["inductor"] = altered["branches"][0]["inductor"]
    blocked["wrong_inductor"] = rejects(lambda: supply(dict(src, supply=altered), pins, pool, spec))
    altered = deepcopy(src["review"])
    altered["dynamic"]["rows"].pop()
    blocked["missing_fault"] = rejects(lambda: faults(dict(src, review=altered), pool, spec, info))
    weakened = deepcopy(b)
    weakened["rules"]["power"]["paths"][0]["vias"] -= 1
    blocked["weakened"] = rejects(lambda: copper(weakened, s["routes"], pins, rules))
    altered = deepcopy(pool)
    mpn = pool["book"]["input_bulk"]
    altered["cards"][mpn]["parameters"]["rated_v"] = spec["vin_v"][1] - 1
    app = application(src, altered, spec)
    require(
        app["status"] == "FAIL"
        and set(app["failed"]) == {k for k, v in src["schematic"]["bom"].items() if v == mpn},
        "silent rating conflict",
    )
    blocked["underrated_inputs"] = app["failed"]
    # Remove only auxiliary top-side segments. Full-width cuts must still pass.
    lines = deepcopy(s["routes"])
    (feed,) = [r for r in lines if r["net"] == pins[rules[0][0]]]
    base = b["rules"]["width_um"][feed["net"]]
    keep = [
        i
        for i, line in enumerate(feed["lines"])
        if line[2] != 1 or feed["width_um"].get(str(i), base) >= base
    ]
    feed["lines"] = [feed["lines"][i] for i in keep]
    feed["width_um"] = {
        str(j): feed["width_um"][str(i)] for j, i in enumerate(keep) if str(i) in feed["width_um"]
    }
    _, faults14 = copper(b, lines, pins, rules)
    require(faults14["status"] == "FAIL", "plane substituted for bypass")
    blocked["plane_shortcut"] = faults14["violations"]
    return blocked


def audit(pkg, mutate=True, root=Path(".")):
    import carrier_physical_061 as carrier

    d, src, idx, proof = carrier.package(Path(pkg))
    require(
        idx["engine"] == "phase_bridge" and proof["engineering_hold"] and d["status"] == "structure_only",
        "phase release scope",
    )
    pool = stencil_cards(root, catalog(root), src)
    spec = idx["design_spec"]
    require(
        set(idx["books"]) == set(pool["hashes"])
        and spec
        == dict(
            idx["base_spec"],
            max_rise_k=min(
                idx["base_spec"]["max_rise_k"], idx["execution"]["common"]["max_temperature_rise_c"]
            ),
        ),
        "phase spec or catalog",
    )
    result = evidence(src, spec, pool, d)
    require(result["m14"]["rows"] == idx["links"], "receipt bypass projections")
    state = dict(
        board=proof["board"],
        revision=proof["revision"],
        receipt=proof["receipt_sha256"],
        routes_sha256=proof["routes_sha256"],
    )
    result.update(state)
    result["application"]["binding"] = state
    if mutate:
        result["rejected"] = controls(src, spec, pool)
    return result
