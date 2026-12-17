"""Independent BGA, AF, power and bypass audit. No network, fabrication or hardware access."""

import argparse
import hashlib
import json
import heapq
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path
import math
import subprocess

from common_024 import enc, save, sha
from transceivers_033 import checked, parse, HDI
from usb_parts_032 import contact_gap, preview, rejects, require

MCU = "STM32F413ZHJ6"
LDO = "TLV75533PDBVR"
CAP = "C0805C104K5RACTU"
LOCAL = "C2012X7R1E105K125AB"
VCAP = "C2012X7R1C225K125AB"
BULK = "C2012X7R1E475K125AB"
PULL = "CRCW08054K70FKEA"
HEADER = {n: f"TSM-{n + 100}-01-L-SV" for n in (2, 3, 5, 9)}
PIN_REF = "02293e27183f0bba2ea8bb362d2b183bbed92c9570b82da5db0a069bad273f33"
# DS11581 Fig.17, pin definitions, AF0/5/7 columns, independently checked
# against the ST open pin XML. Keys name requested functions on this design.
MUX = {
    "SWDIO": ("SYS_JTMS-SWDIO", 0, "signal", ["PA13"]),
    "SWCLK": ("SYS_JTCK-SWCLK", 0, "input", ["PA14"]),
    "BOOT1": (None, None, "input", ["PB2"]),
}
for net, names in {
    "SPI1_NSS": "PA4 PA15",
    "SPI1_SCK": "PA5 PB3",
    "SPI1_MISO": "PA6 PB4",
    "SPI1_MOSI": "PA7 PB5",
    "SPI2_NSS": "PA11 PB9 PB12",
    "SPI2_SCK": "PD3 PA9 PC7 PB10 PB13",
    "SPI2_MISO": "PA12 PC2 PB14",
    "SPI2_MOSI": "PA10 PC3 PB15",
    "USART1_RX": "PB3 PB7 PA10",
    "USART1_TX": "PA15 PB6 PA9",
    "USART2_RX": "PD6 PA3",
    "USART2_TX": "PD5 PA2",
}.items():
    MUX[net] = (
        net,
        5 if net.startswith("SPI") else 7,
        "input" if net.endswith(("MISO", "RX")) else "output",
        names.split(),
    )

RAILS = {
    "VDD": "V33",
    "VSS": "GND",
    "VREF+": "V33",
    "VREF-": "GND",
    "VDDA": "V33",
    "VSSA": "GND",
    "VBAT": "V33",
    "VDDUSB": "V33",
    "VCAP_1": "VCAP1",
    "VCAP_2": "VCAP2",
    "BOOT0": "BOOT0",
    "PDR_ON": "V33",
    "BYPASS_REG": "GND",
    "NRST": "NRST",
}
CAPS = {
    "VDD": [CAP],
    "VDDUSB": [CAP, LOCAL],
    "VDDA": [CAP, LOCAL],
    "VREF+": [CAP, LOCAL],
    "VBAT": [CAP],
    "VCAP_1": [VCAP],
    "VCAP_2": [VCAP],
}
GPIO = {f"GPIO{i}" for i in range(1, 17)}


def fields(obj, **values):
    for k, v in values.items():
        require(k in obj and obj[k] == v, "unexpected " + k)


def check_clock(api):
    c = api["clock"]
    fields(c, source="HSI", source_hz=16_000_000, hsi_characterized_pct=4)
    require(
        2 <= c["m"] <= 63 and 50 <= c["n"] <= 432 and c["p"] in (2, 4, 6, 8),
        "PLL divider",
    )
    require(
        c["ahb"] in (1, 2, 4, 8, 16, 64, 128, 256, 512)
        and all(c[k] in (1, 2, 4, 8, 16) for k in ("apb1", "apb2"))
        and all(
            c[k] in (2, 4, 8, 16, 32, 64, 128, 256) for k in ("spi1_div", "spi2_div")
        ),
        "bus divider",
    )
    f = c["source_hz"] / c["m"]
    vco = f * c["n"]
    sys = vco / c["p"]
    p1, p2 = (sys / c["ahb"] / c[k] for k in ("apb1", "apb2"))
    a, b = p2 / c["spi1_div"], p1 / c["spi2_div"]
    require(a == b == 20e6, "nominal dual SPI frequency")
    delta = c["hsi_characterized_pct"] * 0.01
    for scale in (1 - delta, 1 + delta):
        require(
            0.95e6 <= scale * f <= 2.1e6
            and 100e6 <= scale * vco <= 432e6
            and 24e6 <= scale * sys <= 100e6
            and scale * p1 <= 50e6
            and scale * p2 <= 100e6,
            "PLL or bus range",
        )
        require(scale * a <= 50e6 and scale * b <= 25e6, "SPI range")
    return dict(
        pll_input_hz=f,
        vco_hz=vco,
        sys_hz=sys,
        spi_nominal_hz=[a, b],
        sensitivity_hz=[a * (1 - delta), a * (1 + delta)],
        scope="Table 45 HSI sensitivity, not a guaranteed loaded clock. Table 67 30 pF, OSPEEDRy 10. UART host and baud tolerance unknown.",
    )


def verify(book, oracle, native=False):
    fields(book, schema="BgaParts/1", axes="top_view_x_right_y_up", units="um")
    a = book["interfaces"]
    m = a["mcu"]
    fields(
        m,
        mpn=MCU,
        flash_kib=1536,
        sram_kib=320,
        pitch_um=800,
        ball_count=144,
        pad_trace_recommended_um=120,
        stencil_um=[100, 125],
    )
    fields(
        m["limits"],
        temperature_c=[-40, 85],
        vdda_pll_ma=0.85,
        vdda_adc_ma=1.8,
        vref_adc_ma=0.5,
        vbat_backup_ua=3.8,
        external_pll_100mhz_3v6_art_off_85c_idd_ma=43.17,
    )
    fields(
        m["limits"]["absolute_max_ma"],
        vdd_total=180,
        vdd_pin=100,
        vss_total=180,
        vss_pin=100,
        vddusb=25,
    )
    pkg = m["package"]
    fields(pkg, kind="BGA", body=[10050, 10050], height=600)
    fields(
        pkg["source"],
        revision="DS11581 Rev 7",
        pin_sha256="e2239411848f1db8799e28a0d5999149cb61c528a267cdabf7cb7e80535abbad",
        af_sha256="2de0145d11fec3f269144e7d1c88f006fa3155926a395b2a3f2be7627373128a",
    )
    fields(
        pkg["lands"]["ball"],
        rect=False,
        smd=False,
        size=[400, 400],
        mask=[550, 550],
        paste=[400, 400],
    )
    require(
        len(oracle) == len(pkg["sites"]) == 144
        and {s[0] for s in pkg["sites"]} == set(oracle) == set(m["balls"]),
        "ball cardinality",
    )
    required = {}
    for label, name, role, pos, land in pkg["sites"]:
        require(
            land == "ball" and pos + [name] == oracle[label], "ball mapping " + label
        )
        p = m["balls"][label]
        fields(p, name=name, role=role, gpio=name not in RAILS)
        expected = "signal"
        if name in RAILS:
            required[label] = RAILS[name]
            if name in ("PDR_ON", "BYPASS_REG", "BOOT0"):
                expected = "input"
            elif name.startswith("VCAP_"):
                expected = "source"
            elif name != "NRST":
                expected = "ground" if RAILS[name] == "GND" else "power"
        require(role == expected, "unqualified power or signal role")
        for signal, af, _, pins in MUX.values():
            if signal:
                require(
                    (p["af"].get(signal) == af)
                    if name in pins
                    else (signal not in p["af"]),
                    "AF eligibility " + name + " " + signal,
                )
    require(m["required"] == required, "power, ground, reset or boot")
    fields(
        a["power"],
        ldo=LDO,
        need_per_ball=CAPS,
        vcap_max_esr_ohm_exclusive=2,
        vdd_extra_mpn=BULK,
        bulk_mpn=BULK,
        vcap_mpn=VCAP,
        bypass_mpn=CAP,
        local_mpn=LOCAL,
    )
    fields(a["boot"], boot1_ball="J5", pulldown_mpn=PULL, reset_cap_mpn=CAP)
    fields(
        a["spi"],
        pullup_mpn=PULL,
        max_hz_by_controller={"SPI1": 50000000, "SPI2": 25000000},
    )
    fields(a["headers"], two=HEADER[2], three=HEADER[3], five=HEADER[5], nine=HEADER[9])
    parts = book["parts"]
    require(
        set(parts) == {CAP, LOCAL, BULK, VCAP, PULL, LDO, *HEADER.values()},
        "peripheral list",
    )
    for name, p in parts.items():
        require(
            p["locator"]
            and p["source"].startswith("https://")
            and p["origin"] == "center"
            and not p["npth_um"],
            "part record",
        )
        if native:
            preview(p)
        pads = p["pads_um"]
        require(
            len(p["functions"]) == len(p["pins"]) == len(p["roles"]) == len(pads)
            and min(contact_gap(x, y) for i, x in enumerate(pads) for y in pads[:i])
            >= 120,
            "part lands",
        )
    for n, mpn in HEADER.items():
        fields(
            parts[mpn],
            pads_um=[
                [(n - 1 - 2 * i) * 1270, 1460 if i % 2 else -1460, 1270, 3430]
                for i in range(n)
            ],
            roles=["passive"] * n,
        )
    fields(parts[LDO], functions=["IN", "GND", "EN", "NC", "OUT"])
    fields(parts[LDO]["limits"], input_v=[1.45, 5.5], rated_ma=500, dropout_max_v=0.238)
    for name, c, v in [
        (CAP, 1e-7, 50),
        (LOCAL, 1e-6, 25),
        (VCAP, 2.2e-6, 16),
        (BULK, 4.7e-6, 25),
    ]:
        fields(parts[name]["parameters"], c_f=c, tolerance_pct=10)
        fields(parts[name]["limits"], rated_v=v)
    fields(parts[VCAP]["limits"], esr_max_ohm=None)
    fields(parts[PULL]["parameters"], r_ohm=4700, tolerance_pct=1, tcr_ppm_per_k=100)
    return check_clock(a)


def transform(item, point, thickness):
    x, y = point
    if item["bottom"]:
        x = -x
    require(item["rot"] in (0, 90, 180, 270), "invalid rotation")
    for _ in range(item["rot"] // 90):
        x, y = -y, x
    return (x + item["at"][0], y + item["at"][1], thickness if item["bottom"] else 0)


def pairing(records, xyz, u, bom):
    """Minimize worst direct 3D pad separation with distinct equal-value caps.

    Binary search edge lengths and use augmenting paths. Does not claim that a
    straight-line lower bound on distance equals a routed loop length.
    """
    edges = []
    for r in records:
        costs = {}
        for other in records:
            j = other["part"]
            if (
                r["net"] == other["net"]
                and r["supply"] == other["supply"]
                and bom[r["part"]] == bom[j]
            ):
                costs[j] = math.dist(xyz[u + "." + r["ball"]], xyz[j + ".1"])
        edges.append(costs)

    def match(limit):
        owner = {}

        def claim(i, seen):
            for part, cost in sorted(edges[i].items(), key=lambda v: (v[1], v[0])):
                if cost <= limit and part not in seen:
                    seen.add(part)
                    if part not in owner or claim(owner[part], seen):
                        owner[part] = i
                        return True
            return False

        if all(claim(i, set()) for i in range(len(edges))):
            return {i: part for part, i in owner.items()}

    choices = sorted({v for row in edges for v in row.values()})
    low, high = 0, len(choices) - 1
    while low < high:
        mid = (low + high) // 2
        if match(choices[mid]) is None:
            low = mid + 1
        else:
            high = mid
    best = match(choices[low])
    require(best is not None, "no unique decoupling assignment")
    return dict(
        installed_largest_um=max(edges[i][r["part"]] for i, r in enumerate(records)),
        alternative_largest_um=choices[low],
        pairs=[
            dict(
                ball=r["ball"],
                mpn=bom[r["part"]],
                supply=r["supply"],
                net=r["net"],
                part=r["part"],
                separation_um=edges[i][r["part"]],
                alternative=best[i],
                alternative_um=edges[i][best[i]],
            )
            for i, r in enumerate(records)
        ],
        scope="Direct pad center 3D distance only. Fixed copper, no change to fitted design. Does not establish loop inductance or decoupling effectiveness.",
    )


def domains(record, oracle, u, ldo, bom, terminals):
    if not ({"power_domains", "sensitivity_domains"} & set(record)):
        return None
    power = next(r for r, pn in bom.items() if pn == HEADER[2])
    pulls = [
        r + "." + pin
        for r, pn in bom.items()
        if pn == PULL
        for pin in ("1", "2")
        if terminals[r + "." + pin] == "V33"
    ]
    nominal_pull = 3.3 * 1.015 / (4700 * 0.99 * 0.994)

    def balls(function):
        return [u + "." + k for k, (_, _, n) in oracle.items() if n == function]

    summary = {}
    for name, key, extra in [
        ("power_domains", "recommended_conditions", 0),
        ("sensitivity_domains", "sensitivity_conditions", 0.025),
    ]:
        controls = record[key]
        d = record[name]
        expected = dict(
            VDD=0.04317, VDDA=0.00265, VBAT=3.8e-6, VDDUSB=extra, NSS=2 * nominal_pull
        )
        expected["VREF+"] = 0.0005
        expected["VIN"] = sum(expected.values()) + 40e-6
        require(
            len(d) == len(expected) and set(expected) == {row["name"] for row in d},
            "domain set",
        )
        currents = {}
        for row in d:
            n = row["name"]
            source = [ldo + ".5", ldo + ".2"]
            feed = balls(n) if n != "NSS" else pulls
            returns = balls({"VDDA": "VSSA", "VREF+": "VREF-"}.get(n, "VSS"))
            if n == "VIN":
                source = [power + ".1", power + ".2"]
                feed, returns = [ldo + ".1"], [ldo + ".2"]
            require(
                sorted(row["feed"]) == sorted(feed)
                and sorted(row["returns"]) == sorted(returns)
                and row["source"] == source
                and row["basis"]
                and math.isclose(row["current_a"], expected[n], rel_tol=1e-9),
                "domain pin or current " + n,
            )
            fields(
                row,
                net="VIN" if n == "VIN" else "V33",
                nominal_v=5 if n == "VIN" else 3.3,
            )
            if n == "NSS":
                require(
                    math.isclose(row["per_feed_max_a"], nominal_pull), "pull-up ceiling"
                )
            if n == "VDD":
                fields(row, per_feed_max_a=0.1, per_return_max_a=0.1)
            if n == "VDDUSB":
                fields(row, per_feed_max_a=0.025)
            for pin in feed:
                currents[pin] = [source, returns, n, expected[n] / len(feed)]
        positive = Counter()
        negative = Counter()
        for row in controls["loads"]:
            (p, g) = row["sink"]
            require(p in currents, "unknown sink")
            source, returns, n, _ = currents[p]
            require(
                row["source"] == source and g in returns and row["amps"] > 0,
                "domain return or source",
            )
            positive[p] += row["amps"]
            negative[n, g] += row["amps"]
        for pin, (_, returns, n, current) in currents.items():
            require(
                math.isclose(positive[pin], current, abs_tol=1e-12),
                "unbalanced feed " + pin,
            )
            for pad in returns:
                require(
                    math.isclose(
                        negative[n, pad], expected[n] / len(returns), abs_tol=1e-12
                    ),
                    "unbalanced return " + pad,
                )
        summary[name] = dict(
            source_a=expected["VIN"],
            feed_pins=len(currents),
            branches=len(controls["loads"]),
            usb_assumed_a=extra,
            verified_conditions_only=True,
        )
    return summary


def vcap_paths(board, solution, terminals, xyz):
    """Trace only the isolated regulator outputs. Include layer-to-layer
    distance at vias, without attributing the unused barrel to the DC path.
    """
    tracks = solution.get("routes")
    if not tracks:
        return {}
    copper = board["copper"]
    z = [0.0]
    for i, dielectric in enumerate(board["dielectric"]):
        z.append(z[-1] + dielectric + (copper[i] + copper[i + 1]) / 2)
    result = {}
    for name in ("VCAP1", "VCAP2"):
        nets = [r for r in tracks if r["net"] == name]
        if not nets and name in solution.get("open", []):
            result[name] = {"unrouted": True}
            continue
        require(len(nets) == 1, "isolated regulator output")
        r = nets[0]
        adj = defaultdict(dict)

        def link(a, b):
            gap = math.dist(a, b)
            require(gap > 0, "zero length segment")
            adj[a][b] = adj[b][a] = gap

        def metric(p, layer):
            require(1 <= layer <= len(copper), "VCAP layer")
            return (*p, z[layer - 1])

        def distance(a, b):
            pending = [(0.0, a)]
            visited = set()
            while pending:
                cost, key = heapq.heappop(pending)
                if key == b:
                    return cost
                if key in visited:
                    continue
                visited.add(key)
                for nxt, w in adj[key].items():
                    if nxt not in visited:
                        heapq.heappush(pending, (cost + w, nxt))
            raise ValueError("VCAP path broken " + name)

        endpoints = [
            metric(xyz[k][:2], 1 if not xyz[k][2] else len(copper))
            for k, net in terminals.items()
            if net == name
        ]
        require(len(endpoints) == 2, "VCAP external load or missing cap")
        points = set(endpoints)
        for v in r["vias"]:
            require(
                not v["backdrill"]
                and not v["nfp"]
                and v["drill"] == "through"
                and v["first"] == 1
                and v["last"] == len(copper),
                "VCAP drilling",
            )
            for layer in range(1, len(copper)):
                link(metric(v["at"], layer), metric(v["at"], layer + 1))
        points.update(adj)
        if r.get("probe"):
            pt, lvl = r["probe"]
            probe = metric(pt, lvl)
            points.add(probe)
        for p, q, layer in r["lines"]:
            points.update((metric(p, layer), metric(q, layer)))
        for p, q, layer in r["lines"]:
            a, b = metric(p, layer), metric(q, layer)
            require(a != b, "invalid VCAP trace")
            vertices = sorted(
                v
                for v in points
                if math.isclose(
                    math.dist(a, v) + math.dist(v, b), math.dist(a, b), rel_tol=1e-12
                )
            )
            for start, end in zip(vertices, vertices[1:]):
                link(start, end)
        feed = distance(*endpoints)
        row = dict(
            ball_cap_um=feed, via_count=len(r["vias"]), probe_added_length_um=None
        )
        if r.get("probe"):
            # On a tree this half-sum is distance to the tap point.
            require(
                sum(len(v) for v in adj.values()) == 2 * (len(adj) - 1),
                "VCAP network not a tree",
            )
            row["tap_to_probe_including_barrel_um"] = (
                sum(distance(x, probe) for x in endpoints) - feed
            ) / 2
            pos = probe
            seen = {probe}
            planar = 0.0
            while True:
                onward = set(adj[pos]) - seen
                if len(onward) != 1:
                    break
                nxt = onward.pop()
                if nxt[2] != probe[2]:
                    break
                planar += adj[pos][nxt]
                pos = nxt
                seen.add(pos)
            row["probe_added_length_um"] = planar
        result[name] = row
    return result


def inspect(record, book, oracle, physical=None):
    mcu = book["interfaces"]["mcu"]
    q = record["schematic"]
    b = (physical or record.get("solution", record))["board"]
    require(
        record.get("qualified") is not True and record.get("measured") is not True,
        "geometry is not measured evidence",
    )
    fields(b, size=[80000, 60000], ground="GND")
    require(
        len(b["copper"]) == 8
        and len(b["dielectric"]) == 7
        and min(b["copper"] + b["dielectric"]) > 0
        and min(b["gap"], b["line"]) >= 100
        and b["through_um"][1] >= b["min_finished_um"] >= 200,
        "process or outline",
    )
    fields(
        record["selected"],
        mpn=MCU,
        balls=144,
        pitch_um=800,
        spi_hz=[20e6, 20e6],
        flash_kib=1536,
        input_v=[4.75, 5.25],
    )
    expected_clock = check_clock(book["interfaces"])
    fields(
        record["selected"],
        nominal_hz=expected_clock["sys_hz"],
        spi_sensitivity_hz=expected_clock["sensitivity_hz"],
    )
    deck = {p["id"]: p for p in b["parts"]}
    bom = q["bom"]
    require(
        len(deck) == len(b["parts"]) and {k: p["mpn"] for k, p in deck.items()} == bom,
        "BOM and placement differ",
    )

    def unique(pn):
        found = [ref for ref, w in bom.items() if w == pn]
        require(len(found) == 1, pn + " count")
        return found[0]

    u = unique(MCU)
    ldo = unique(LDO)
    terminals = {}
    for net, keys in q["nets"].items():
        require(len(keys) >= 2, "floating endpoint")
        for key in keys:
            require(key not in terminals, "duplicate endpoint")
            terminals[key] = net
    for key in q["nc"]:
        require(key not in terminals, "duplicate or connected NC")
        terminals[key] = None
    mux = record["mux"]
    require(set(mux) == set(MUX) | GPIO, "function count")
    needed = dict(mcu["required"])
    roles = {k: v["role"] for k, v in mcu["balls"].items() if k in needed}
    shared = []
    for net, v in mux.items():
        ball = v["ball"]
        p = mcu["balls"][ball]
        name = p["name"]
        require(ball not in needed and p["gpio"], "duplicate or non-IO mux")
        if net in GPIO:
            role = "signal"
            fields(v, role=role, af=None, function=None, pin=name)
            require("OSC" not in name and name != "PC13", "restricted GPIO")
        else:
            func, af, role, allowed = MUX[net]
            fields(v, role=role, af=af, function=func, pin=name)
            require(
                name in allowed and (func is None or p["af"].get(func) == af),
                "wrong AF route",
            )
        if name in ("PA15", "PB3", "PB4"):
            shared.append(dict(ball=ball, pin=name, function=net))
        needed[ball] = net
        roles[ball] = role
    require(len(needed) == 61 and deck[u]["bind"] == needed, "MCU binding or pin count")
    pkg = deck[u]["package"]
    ref = mcu["package"]
    for key in ("kind", "body", "height", "court", "tolerance"):
        require(pkg[key] == ref[key], "package " + key)
    require(
        set(pkg["lands"]) == {"ball"}
        and set(pkg["lands"]["ball"]) <= set(ref["lands"]["ball"]) | {"paste_offsets"}
        and pkg["lands"]["ball"].get("paste_offsets") is None
        and pkg.get("body_offset") is None,
        "package land groups",
    )
    require(pkg.get("source") == ref["source"], "MCU land source or mask revision")
    fields(pkg["lands"]["ball"], **ref["lands"]["ball"])
    require(
        len(pkg["sites"]) == 144 and {s[0] for s in pkg["sites"]} == set(oracle),
        "MCU physical site count",
    )
    xyz = {}
    t = sum(b["copper"] + b["dielectric"])
    for label, name, role, pos, land in pkg["sites"]:
        key = u + "." + label
        require(
            pos + [name] == oracle[label]
            and land == "ball"
            and role == roles.get(label, "unused"),
            "misassigned or transformed ball",
        )
        require(terminals[key] == needed.get(label), "schematic ball differs")
        xyz[key] = transform(deck[u], pos, t)
    header_nets = Counter()
    passive = Counter()
    old = checked(HDI)
    revision = record.get("package_revisions", {}).get(LDO)
    if revision is not None:
        index = checked(HDI.with_name("revisions.json"))
        require(
            index.get("schema") == "PackageRevisions/1"
            and revision in index["entries"].get(LDO, {}),
            "unregistered LDO package",
        )
        spec = index["entries"][LDO][revision]

        def stamp(value):
            raw = json.dumps(
                value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            )
            return hashlib.sha256(raw.encode("utf-8")).hexdigest()

        require(
            stamp(old[LDO]) == spec["base_sha256"]
            and spec["source_sha256"] == old[LDO]["source"]["sha256"],
            "LDO library revision",
        )
    for ident, item in deck.items():
        if ident == u:
            continue
        pn = item["mpn"]
        part = book["parts"][pn]
        labels = part["pins"]
        binding = {s: terminals[ident + "." + s] for s in labels}
        require(
            item["bind"] == {s: n for s, n in binding.items() if n is not None},
            "assembly or netlist pin",
        )
        pkg = item.get("package")
        if pn == LDO:
            if revision is None:
                require(pkg is None, "legacy LDO shadowed")
                pkg = old[pn]
            else:
                require(
                    pkg is not None
                    and pkg["source"].get("footprint_revision") == revision
                    and stamp(pkg) == spec["package_sha256"]
                    and pkg["kind"] == part["package"]
                    and pkg["body"] == part["body_um"]
                    and pkg["height"] == part["height_um"],
                    "LDO registered geometry",
                )
        require(bool(pkg), "unknown legacy device")
        require(
            len(pkg["sites"]) == len(labels)
            and {s[0] for s in pkg["sites"]} == set(labels),
            "missing peripheral pin",
        )
        for s, func, role, pos, group in pkg["sites"]:
            key = ident + "." + s
            n = int(s) - 1
            land = pkg["lands"][group]
            require(
                land["rect"] and pos + land["size"] == part["pads_um"][n],
                "peripheral geometry",
            )
            if pn == LDO:
                if revision is not None:
                    w, h = land["size"]
                    opening = 2 * part["mask_clearance_um"]
                    require(
                        func == part["functions"][n]
                        and land["mask"] == [w + opening, h + opening]
                        and land["paste"] == [w, h],
                        "registered LDO pin or stencil",
                    )
                enable = "input" if revision is not None else "signal"
                require(
                    role == ["power", "ground", enable, "nc", "source"][n],
                    "LDO pin role",
                )
            else:
                require(
                    func == part["functions"][n]
                    and role == ("source" if pn == HEADER[2] else "passive"),
                    "header or passive role",
                )
            xyz[key] = transform(item, pos, t)
        nets = tuple(binding[s] for s in labels)
        if pn in HEADER.values():
            header_nets[nets] += 1
        elif pn == LDO:
            require(
                nets == ("VIN", "GND", "VIN", None, "V33"), "LDO enable, polarity or NC"
            )
        else:
            require(None not in nets, "open passive")
            passive[(pn, tuple(sorted(nets)))] += 1
    require(set(terminals) == set(xyz), "spurious endpoint")
    branches = [("VIN", "GND"), ("V33", "SWDIO", "GND", "SWCLK", "NRST")]
    for n in (1, 2):
        branches.extend(
            [
                (*(f"SPI{n}_{x}" for x in ("NSS", "SCK", "MISO", "MOSI")), "GND"),
                (f"USART{n}_TX", f"USART{n}_RX", "GND"),
                (*(f"GPIO{i}" for i in range(8 * n - 7, 8 * n + 1)), "GND"),
            ]
        )
    require(Counter(branches) == header_nets, "header sequence, polarity or return")
    # Reconstruct the load of each rail using manufacturer pin classes.
    expected = Counter()
    for pn, s, g in [
        (BULK, "VIN", "GND"),
        (BULK, "V33", "GND"),
        (BULK, "V33", "GND"),
        (CAP, "NRST", "GND"),
        (PULL, "BOOT0", "GND"),
        (PULL, "BOOT1", "GND"),
        (PULL, "V33", "SPI1_NSS"),
        (PULL, "V33", "SPI2_NSS"),
    ]:
        expected[(pn, tuple(sorted([s, g])))] += 1
    demand = Counter()
    for ball, (_, _, pin_name) in oracle.items():
        for pn in CAPS.get(pin_name, []):
            demand[ball, pn] += 1
            expected[pn, tuple(sorted([needed[ball], "GND"]))] += 1
    require(expected == passive, "missing or miswired capacitor or resistor")
    assignments = record["decoupling"]
    counts = Counter((r["ball"], bom[r["part"]]) for r in assignments)
    require(
        counts == demand and len(assignments) == len({r["part"] for r in assignments}),
        "shared or missing physical capacitor",
    )
    worst = 0
    for r in assignments:
        ball = r["ball"]
        ref = r["part"]
        fields(r, supply=oracle[ball][2], net=needed[ball])
        require(
            terminals[ref + ".1"] == needed[ball] and terminals[ref + ".2"] == "GND",
            "capacitor domain differs",
        )
        d = math.dist(xyz[ref + ".1"][:2], xyz[u + "." + ball][:2])
        require(0 < r["max_um"] and d <= r["max_um"], "declared bypass placement bound")
        worst = max(worst, d)
    proximity = pairing(assignments, xyz, u, bom)
    # No fabricated performance thresholds for the alternative assignment.
    return dict(
        components=len(deck),
        nets=len(q["nets"]),
        mcu_bound=len(needed),
        unused_balls=144 - len(needed),
        nc_total=len(q["nc"]),
        assigned_mux=len(mux),
        decouplers=len(assignments),
        worst_declared_xy_um=worst,
        proximity=proximity,
        regulator_output_centerlines=vcap_paths(
            b, physical or record.get("solution", record), terminals, xyz
        ),
        domain_cases=domains(record, oracle, u, ldo, bom, terminals),
        jtag_multiplex=shared,
        status="startup_review" if shared else "pin_checks_consistent",
        limits=[
            "Functional pinmux only. Startup, external host, output loading and loop parasitics not verified.",
            "VCAP ESR and effective capacitance not established by nominal ratings.",
            "No physical connection to a board and no manufacturing authorization.",
        ],
        mcu_ref=u,
        ldo_ref=ldo,
        qualified=False,
        measured=False,
    )


def edits(book, oracle):
    rejected = {}
    for label, path, value in [
        ("pitch", ("mcu", "pitch_um"), 1000),
        ("ghost_ball", ("mcu", "package", "sites", 0, 3, 0), 4400),
        ("wrong_mask", ("mcu", "package", "lands", "ball", "mask", 0), 490),
        ("swd_af", ("mcu", "balls", "A11", "af", "SYS_JTCK-SWCLK"), 1),
        ("invented_spi", ("mcu", "balls", "A2", "af", "SPI1_SCK"), 5),
        ("flash_short", ("mcu", "flash_kib"), 128),
        ("bad_bypass", ("mcu", "required", "H5"), "V33"),
        ("disabled_supervisor", ("mcu", "required", "E5"), "GND"),
        ("incorrect_sense", ("mcu", "required", "L1"), "GND"),
        ("missing_per_ball", ("power", "need_per_ball", "VDD"), []),
        ("wrong_vcap", ("power", "vcap_mpn"), LOCAL),
        ("invalid_prescaler", ("clock", "spi2_div"), 3),
        ("clock_off_target", ("clock", "n"), 201),
        ("vdda_typical", ("mcu", "limits", "vdda_adc_ma"), 1.6),
    ]:
        changed = deepcopy(book)
        p = changed["interfaces"]
        for k in path[:-1]:
            p = p[k]
        p[path[-1]] = value
        rejected[label] = rejects(lambda: verify(changed, oracle))
    return rejected


def defects(book, oracle, q, detail):
    rejected = {}
    u, ldo = detail["mcu_ref"], detail["ldo_ref"]
    for label in (
        "duplicate_mux",
        "missing_gpio",
        "wrong_af",
        "swapped_miso_mosi",
        "grounded_unused",
        "missing_vcap",
        "missing_vref",
        "vsense_link",
        "boot_strap",
        "reused_bypass",
        "missing_cap",
        "mcu_geometry",
        "ldo_disabled",
        "header_ground",
    ):
        changed = deepcopy(q)
        pins = changed["mux"]
        deck = {p["id"]: p for p in changed["solution"]["board"]["parts"]}
        bypass = changed["decoupling"]
        if label == "duplicate_mux":
            pins["GPIO1"] = pins["GPIO2"]
        elif label == "missing_gpio":
            del pins["GPIO16"]
        elif label == "wrong_af":
            pins["SPI1_SCK"]["af"] = 0
        elif label == "swapped_miso_mosi":
            pins["SPI2_MISO"], pins["SPI2_MOSI"] = pins["SPI2_MOSI"], pins["SPI2_MISO"]
        elif label == "grounded_unused":
            terminal = next(
                k for k in changed["schematic"]["nc"] if k.startswith(u + ".")
            )
            changed["schematic"]["nc"].remove(terminal)
            changed["schematic"]["nets"]["GND"].append(terminal)
        elif label == "missing_vcap":
            del deck[u]["bind"]["H7"]
        elif label == "missing_vref":
            del deck[u]["bind"]["L1"]
        elif label == "vsense_link":
            deck[u]["bind"]["K1"] = "V33"
        elif label == "boot_strap":
            deck[u]["bind"]["J5"] = "V33"
        elif label == "reused_bypass":
            x, y = [r for r in bypass if r["supply"] == "VDD"][:2]
            x["part"] = y["part"]
        elif label == "missing_cap":
            bypass.pop()
        elif label == "mcu_geometry":
            deck[u]["package"]["sites"][0][3][1] -= 75
        elif label == "ldo_disabled":
            deck[ldo]["bind"]["3"] = "GND"
        elif label == "header_ground":
            next(p for p in deck.values() if p["mpn"] == HEADER[3])["bind"]["3"] = "V33"
        rejected[label] = rejects(lambda: inspect(changed, book, oracle))
    if detail["domain_cases"] is not None:
        for label in (
            "usb_working_claim",
            "drop_domain",
            "wrong_return",
            "stale_split",
        ):
            changed = deepcopy(q)
            if label == "usb_working_claim":
                next(d for d in changed["power_domains"] if d["name"] == "VDDUSB")[
                    "current_a"
                ] = 0.025
            elif label == "drop_domain":
                changed["sensitivity_domains"].pop()
            elif label == "wrong_return":
                changed["sensitivity_conditions"]["loads"][0]["sink"][1] = u + ".F1"
            else:
                changed["recommended_conditions"]["loads"][0]["amps"] *= 2
            rejected[label] = rejects(lambda: inspect(changed, book, oracle))
    changed = deepcopy(q)
    changed["measured"] = True
    rejected["fabricated_bench_result"] = rejects(
        lambda: inspect(changed, book, oracle)
    )
    for net, case in detail["regulator_output_centerlines"].items():
        if case.get("unrouted"):
            continue
        changed = deepcopy(q)
        branch = next(x for x in changed["solution"]["routes"] if x["net"] == net)
        branch["lines"].clear()
        rejected["open_" + net] = rejects(lambda: inspect(changed, book, oracle))
    return rejected


def report(book_path, oracle_path, assembly=None, routed=None):
    book = checked(book_path)
    require(sha(oracle_path) == PIN_REF, "pin oracle digest")
    oracle = parse(oracle_path.read_bytes())
    result = dict(
        book_sha256=sha(book_path),
        oracle_sha256=sha(oracle_path),
        balls=len(oracle),
        clock=verify(book, oracle, True),
        rejected=edits(book, oracle),
        qualified=False,
        measured=False,
    )
    if assembly:
        source = parse(assembly.read_bytes())
        detail = inspect(source, book, oracle)
        result.update(
            assembly=detail,
            assembly_sha256=sha(assembly),
            reported_status=source.get("status"),
            reported_ok=source.get("ok"),
            reported_open=source.get("open"),
        )
        result["rejected"].update(defects(book, oracle, source, detail))
        if routed:
            full = parse(routed.read_bytes())
            solution = full.get("solution", full)
            selected = inspect(source, book, oracle, solution)
            result.update(
                routed=selected,
                routed_sha256=sha(routed),
                reported_ok=full.get("ok"),
                reported_open=solution.get("open"),
                reported_status=full.get("status"),
            )
            broken = deepcopy(solution)
            ref = next(
                p for p in broken["board"]["parts"] if p["id"] == detail["mcu_ref"]
            )
            ref["bind"]["C11"] = "GND"
            result["rejected"]["routed_only_short"] = rejects(
                lambda: inspect(source, book, oracle, broken)
            )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--book", type=Path, default=Path("library/bga/parts.json"))
    parser.add_argument(
        "--oracle", type=Path, default=Path(f"knowledge/data22/oracle-{MCU}.json")
    )
    parser.add_argument("--assembly", type=Path)
    parser.add_argument("--routed", type=Path)
    parser.add_argument("--out", type=Path, default=Path("build/bga-parts-036.json"))
    args = parser.parse_args()
    if args.routed and not args.assembly:
        parser.error("--routed requires --assembly")
    if any(
        f and f.resolve() == args.out.resolve()
        for f in (args.book, args.oracle, args.assembly, args.routed)
    ):
        parser.error("choose a separate output path")
    try:
        result = report(args.book, args.oracle, args.assembly, args.routed)
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        failure = dict(error=type(exc).__name__, message=str(exc), qualified=False)
        save(args.out, failure)
        print(enc(failure).decode())
        raise SystemExit(2)
    save(args.out, result)
    info = result.get("routed", result.get("assembly", {}))
    print(
        enc(
            dict(
                balls=result["balls"],
                rejected=len(result["rejected"]),
                paired=info.get("decouplers"),
                status=info.get("status", "parts_only"),
                qualified=False,
            )
        ).decode()
    )
