"""Independent checks for a shared tri-state SAR bus and two buffered RC channels.

Runs offline. Only the declared linear RC poles are cross-checked with Electrical IR.
The resulting component and timing envelopes are conditional, never qualification.
"""

import argparse
import itertools
import math
import subprocess
from collections import Counter
from copy import deepcopy
from pathlib import Path

from common_024 import EXE, enc, save, sha
from transceivers_033 import HDI, checked, parse
from usb_parts_032 import connected, contact_gap, preview, rejects, require

BOOK = Path("library/analog/parts.json")
ADC, REF, AMP = "AD7476ABRMZ", "REF3433IDBVR", "TLV9002IDR"
TWO, SIX = "TSM-102-01-L-SV", "TSM-106-01-L-SV"
CIN, COUT = "C0805C104K5RACTU", "C2012X7R1E105K125AB"
C0G, PULL = "C0805C103J5GACTU", "CRCW08054K70FKEA"
SOURCE_OHM, SPS = 100, 20_000
# 0..45 C ambient plus 0..30 K self heating. Source impedance is specified.
TEMPS = (0, 25, 75)
V_IN, V_SIGNAL = (4.75, 5.25), (0.2, 3.0)
FREQUENCIES = (100, 10_000)
PASS_DB, STOP_DB = 1, 30


def fields(actual, **wanted):
    for key, value in wanted.items():
        require(actual.get(key) == value, f"{key} expected {value}")


def verify_parts(book, native=False):
    parts, api = book["parts"], book["interfaces"]
    fields(book, schema="AnalogParts/1", units="um", axes="top_view_x_right_y_up")
    for name, p in parts.items():
        fields(p, origin="center", npth_um=[])
        require(
            p["source"].startswith("https://")
            and p["locator"]
            and p["scope"]
            and p["height_um"] > 0,
            name + " source or height",
        )
        pads = p["pads_um"]
        require(
            len(pads) == len(p["roles"]) == len(p["functions"])
            and p["pins"] == [str(i) for i in range(1, len(pads) + 1)],
            name + " missing pin",
        )
        require(
            min(contact_gap(a, b) for a, b in itertools.combinations(pads, 2)) >= 150,
            name + " pad clearance",
        )
        if native:
            preview(p)
    # ADI Fig. 6, TI REF34 Fig. 5-1 and TI TLV9002 Rev R D package.
    ic = [
        (
            ADC,
            "RM-8",
            "VDD SDATA CS_N NC NC SCLK GND VIN",
            "power_in io input nc nc input ground_in input",
            2125,
            650,
            900,
            420,
        ),
        (
            REF,
            "DBV0006A",
            "GND_F GND_S EN IN OUT_S OUT_F",
            "ground_in ground_in input power_in input source(3.3V)",
            1300,
            950,
            1100,
            600,
        ),
        (
            AMP,
            "D0008A",
            "OUTA INA_N INA_P VSS INB_P INB_N OUTB VDD",
            "output input input ground_in input input output power_in",
            2700,
            1270,
            1550,
            600,
        ),
    ]
    for name, package, functions, roles, x, pitch, w, h in ic:
        n = len(functions.split()) // 2
        left = [[-x, (n - 1) * pitch // 2 - i * pitch, w, h] for i in range(n)]
        fields(
            parts[name],
            package=package,
            functions=functions.split(),
            roles=roles.split(),
            pads_um=left + [[x, -p[1], w, h] for p in left],
        )
    for name, count in [(TWO, 2), (SIX, 6)]:
        xs = range((count - 1) * 1270, -count * 1270, -2540)
        fields(
            parts[name],
            roles=["passive"] * count,
            pads_um=[[x, (-1) ** (i + 1) * 1460, 1270, 3430] for i, x in enumerate(xs)],
        )
    fields(api["headers"], two=TWO, six=SIX)
    fields(api["spi"], pullup_mpn=PULL)
    fields(api["buffer"], mpn=AMP, bypass_mpn=CIN)
    fields(
        api["reference"],
        mpn=REF,
        output_v=3.3,
        rated_ma=10,
        dropout_max_v=0.5,
        input_bypass_mpn=CIN,
        output_bypass_mpn=COUT,
    )
    fields(
        api["adc"],
        mpn=ADC,
        bypass_mpn=COUT,
        bits=12,
        frame_clocks=16,
        max_sps=1_000_000,
        setup_min_ns=10,
        enable_max_ns=22,
        hold_min_ns=9.5,
        access_max_ns=40,
        release_max_ns=36,
        quiet_min_ns=50,
        min_sclk_hz=10_000,
        max_sclk_hz=20_000_000,
        iq_test_ma=1.7,
        pin_map={
            "vdd": 1,
            "sdata": 2,
            "cs_n": 3,
            "mandatory_nc": [4, 5],
            "sclk": 6,
            "gnd": 7,
            "vin": 8,
        },
    )
    fields(parts[ADC]["parameters"], serial="tristate_output", reference="VDD")
    fields(
        parts[ADC]["limits"],
        adc_b_grade_tue_lsb=2,
        acquisition_max_ns=250,
        sdata_off_leak_ua=1.0,
        sdata_off_cap_pf=5,
        duty_pct=[40, 60],
        ambient_c=[-40, 85],
        voltage_v=[2.35, 5.25],
    )
    fields(
        parts[REF]["limits"],
        rated_ma=10,
        initial_pct_25c=0.05,
        drift_box_ppm_per_k=6,
        line_ppm_per_v=15,
        source_ppm_per_ma=30,
        ambient_c=[-40, 125],
        output_cap_uf=[0.1, 10],
        voltage_v=[3.8, 12],
    )
    fields(
        parts[AMP]["limits"],
        vos_max_mv_at_5v_midrail=2,
        iq_max_ua_per_channel_at_5v5=85,
    )
    filter_api = api["filter"]
    values = filter_api["resistors"]
    require(
        len(set(v["mpn"] for v in values)) == len(values) and values,
        "duplicate or empty resistance list",
    )
    require(len(filter_api["capacitors"]) == 1, "unsupported capacitor list")
    fields(
        filter_api["capacitors"][0],
        mpn=C0G,
        farad=1e-8,
        tolerance_pct=5,
        tcr_ppm_per_k=30,
    )
    for r in values + [dict(mpn=PULL, ohm=4700, tolerance_pct=1, tcr_ppm_per_k=100)]:
        if r["mpn"] != PULL:
            k = r["ohm"] // 1000
            require(
                k in (39, 43, 47, 51, 56, 62, 68, 75, 82, 91)
                and k * 1000 == r["ohm"]
                and r["mpn"] == f"CRCW0805{k}K0FKEA",
                "E24 code/value",
            )
        fields(r, tolerance_pct=1, tcr_ppm_per_k=100)
        p = parts[r["mpn"]]
        fields(p["parameters"], r_ohm=r["ohm"], tolerance_pct=1, tcr_ppm_per_k=100)
        fields(p["limits"], rated_w_70c=0.125, rated_v=150)
        fields(p, pads_um=[[-975, 0, 950, 1450], [975, 0, 950, 1450]])
    for name, farad, rating, tol in [
        (CIN, 1e-7, 50, 10),
        (COUT, 1e-6, 25, 10),
        (C0G, 1e-8, 50, 5),
    ]:
        p = parts[name]
        fields(p["parameters"], c_f=farad, tolerance_pct=tol)
        fields(p["limits"], rated_v=rating)
        pair = [1000, 900, 1200] if name == COUT else [1025, 1150, 1450]
        fields(p, pads_um=[[-pair[0], 0, *pair[1:]], [pair[0], 0, *pair[1:]]])
    fields(parts[C0G]["parameters"], dielectric="C0G", tcr_ppm_per_k=30)


def values(part, key, temp):
    p = part["parameters"]
    for tol, drift in itertools.product((-1, 1), repeat=2):
        yield (
            p[key]
            * (1 + tol * p["tolerance_pct"] / 100)
            * (1 + drift * p["tcr_ppm_per_k"] * (temp - 25) * 1e-6)
        )


def ac_check(r, c):
    circuit = dict(
        ground="0",
        source="Series source and filter R, shunt C, unloaded.",
        parts=[
            ["VS", "V", "s", "0", 0, {"ac": 1}],
            ["RS", "R", "s", "a", SOURCE_OHM],
            ["R", "R", "a", "b", r],
            ["C", "C", "b", "0", c],
        ],
    )
    query = dict(
        op="ac",
        start=FREQUENCIES[0],
        stop=FREQUENCIES[-1],
        points=2,
        waveform=True,
        out="b",
        **{"in": "s"},
    )
    data = parse(
        subprocess.check_output(
            [EXE, "sim", "-", enc(query).decode()], input=enc(circuit), timeout=20
        )
    )
    require(
        data["status"] == "pass" and data["numeric"]["scaled_residual"] < 1e-10,
        "Electrical IR AC status or residual",
    )
    err = []
    for f, row in zip(FREQUENCIES, data["waveform"], strict=True):
        require(math.isclose(f, row[0]), "unexpected AC frequency")
        theory = 1 / (1 + 2j * math.pi * f * (SOURCE_OHM + r) * c)
        err.append(abs(theory - complex(row[3], row[4])))
    require(max(err) < 1e-10, "AC disagreement")
    return max(err)


def evaluate_rc(resistor, capacitor, native=False):
    cases = []
    for temp in TEMPS:
        for r, c in itertools.product(
            values(resistor, "r_ohm", temp), values(capacitor, "c_f", temp)
        ):
            cases.append(((SOURCE_OHM + r) * c, r, c, temp))
    lo, hi = min(cases), max(cases)

    def loss(f, tau):
        return 10 * math.log10(1 + (2 * math.pi * f * tau) ** 2)

    edge, stop = loss(FREQUENCIES[0], hi[0]), loss(FREQUENCIES[-1], lo[0])
    return dict(
        ohm=resistor["parameters"]["r_ohm"],
        corners=len(cases),
        tau_s=[lo[0], hi[0]],
        pass_loss_db_max=edge,
        stop_loss_db_min=stop,
        min_margin_db=min(PASS_DB - edge, stop - STOP_DB),
        max_complex_error=max(ac_check(r, c) for _, r, c, _ in (lo, hi))
        if native
        else None,
    )


def search(book):
    rows = {}
    filt, parts = book["interfaces"]["filter"], book["parts"]
    for r, c in itertools.product(filt["resistors"], filt["capacitors"]):
        rows[r["mpn"]] = evaluate_rc(parts[r["mpn"]], parts[c["mpn"]], True)
    feasible = [name for name, row in rows.items() if row["min_margin_db"] >= 0]
    require(feasible and len(feasible) < len(rows), "no RC decision boundary")
    return dict(
        rows=rows,
        feasible=feasible,
        max_min_margin=max(feasible, key=lambda k: rows[k]["min_margin_db"]),
    )


def timing(
    book,
    *,
    first_ns=None,
    other_ns=25_000,
    sclk_hz=None,
    frames=16,
    dummy=(True, True),
    duty=0.5,
    host_setup_ns=0,
    host_hold_ns=0,
    skew_ns=0,
    idle_high=True,
    load_pf=50,
):
    a = book["interfaces"]["adc"]
    freq = sclk_hz if sclk_hz is not None else book["interfaces"]["spi"]["sclk_hz"]
    require(
        a["min_sclk_hz"] <= freq <= a["max_sclk_hz"]
        and 0.4 <= duty <= 0.6
        and SPS <= a["max_sps"],
        "clock rate or duty",
    )
    require(
        idle_high and frames == a["frame_clocks"] and dummy == (True, True),
        "require idle high, complete 16 clocks and a discarded frame on each channel",
    )
    require(
        0 < load_pf <= 50 and min(skew_ns, host_setup_ns, host_hold_ns) >= 0,
        "host or test load outside envelope",
    )
    period, repeat = 1e9 / freq, 1e9 / SPS
    lead = duty * period if first_ns is None else first_ns
    last = lead + (frames - 1) * period
    # Idle high. SCLK low interval ends the selected frame. t8 is referenced
    # to the 16th FALLING edge, not the later CS deassertion.
    deassert = last + (1 - duty) * period
    release = last + a["release_max_ns"]
    setup = min(lead - a["enable_max_ns"], period - a["access_max_ns"])
    hold = a["hold_min_ns"]
    require(lead - skew_ns >= a["setup_min_ns"], "CS setup")
    require(
        setup >= host_setup_ns + skew_ns and hold >= host_hold_ns + skew_ns,
        "host setup or hold",
    )
    gaps = (other_ns, repeat - other_ns)
    # Do not use t3 (an upper bound) to hide a conflict. The other converter
    # may enable its output immediately on CS assertion. Check wraparound too.
    release_guard = min(gaps) - release - skew_ns
    require(release_guard >= 0, "tri-state conflict")
    require(min(gaps) - deassert - skew_ns >= 10, "CS overlap or idle guard")
    require(release_guard >= a["quiet_min_ns"], "cross-channel quiet budget")
    # Same-channel tracking resumes on the rising edge following falling edge 13.
    track = lead + 12 * period + (1 - duty) * period
    require(
        repeat - track - skew_ns >= book["parts"][ADC]["limits"]["acquisition_max_ns"],
        "acquisition window",
    )
    return dict(
        sclk_hz=freq,
        sps_per_channel=SPS,
        channel_offset_ns=other_ns,
        last_fall_ns=last,
        cs_high_at_ns=deassert,
        latest_release_ns=release,
        release_guard_ns=release_guard,
        quiet_margin_ns=release_guard - a["quiet_min_ns"],
        same_channel_quiet_margin_ns=repeat - release - skew_ns - a["quiet_min_ns"],
        same_channel_track_ns=repeat - track - skew_ns,
        max_receiver_setup_ns_before_skew=setup,
        max_receiver_hold_ns_before_skew=hold,
        scope="Timing at ADC pins with nominal host schedule. No external receiver, loading or interconnect proof.",
    )


def electrical(book, best, *, vin=V_IN, drop_v=0, external_ma=0, receiver_load_ua=199):
    parts, api = book["parts"], book["interfaces"]
    ref, amp, adc = (parts[i]["limits"] for i in (REF, AMP, ADC))
    v0 = api["reference"]["output_v"]
    vmin = v0 + api["reference"]["dropout_max_v"]
    require(
        0 <= drop_v and vmin <= vin[0] - drop_v <= vin[1] <= ref["voltage_v"][1],
        "reference input headroom",
    )
    require(
        0 <= receiver_load_ua <= 200 - adc["sdata_off_leak_ua"] and 0 <= external_ma,
        "output level or load current",
    )
    # Box method uses full specified interval, not a slope times application swing.
    ppm = dict(
        initial_25c=ref["initial_pct_25c"] * 10000,
        temperature=ref["drift_box_ppm_per_k"]
        * (ref["ambient_c"][1] - ref["ambient_c"][0]),
        # REF34 table 6.5 note 2 uses 50 mV for line regulation. Note 3
        # uses 500 mV for load regulation, also used for loaded headroom.
        line=ref["line_ppm_per_v"] * (ref["voltage_v"][1] - v0 - 0.05),
        load=ref["source_ppm_per_ma"] * ref["rated_ma"],
    )
    ratio = sum(ppm.values()) * 1e-6
    v_low, v_high = v0 * (1 - ratio), v0 * (1 + ratio)
    require(
        2.35 <= v_low < v_high <= 3.6 and V_SIGNAL[0] > 0 and V_SIGNAL[1] < v_low,
        "ADC supply or range",
    )
    resistance = min(x for t in TEMPS for x in values(parts[PULL], "r_ohm", t))
    i_pull = v_high / resistance * 1e3
    current = dict(
        adcs=2 * api["adc"]["iq_test_ma"],
        buffers=2 * amp["iq_max_ua_per_channel_at_5v5"] / 1000,
        adc_input=2 * adc["input_leak_ua"] / 1000,
        active_cs=i_pull,
        # AD7476A Table 1 reserves 1 uA for the inactive SDATA output.
        sdata=(receiver_load_ua + adc["sdata_off_leak_ua"]) / 1000,
        external=external_ma,
    )
    require(sum(current.values()) <= ref["rated_ma"], "reference current")
    # Output cap + two ADC caps + buffer bypass. Initial tolerance only,
    # effective C including bias/aging and trace inductance is unverified.
    bounds = []
    for sign in (-1, 1):
        total = 0
        for pn in [COUT, COUT, COUT, CIN]:
            p = parts[pn]["parameters"]
            total += p["c_f"] * 1e6 * (1 + sign * p["tolerance_pct"] / 100)
        bounds.append(total)
    require(
        ref["output_cap_uf"][0] <= bounds[0] <= bounds[1] <= ref["output_cap_uf"][1],
        "reference capacitance",
    )
    lsb = v0 / (2 ** api["adc"]["bits"])
    # Full-scale conversion assumes a nominal 3.3 V decoder, no calibration.
    # TUE includes gain, offset and INL. Keep quantization as a separate allowance.
    r_max = SOURCE_OHM + max(x for t in TEMPS for x in values(parts[best], "r_ohm", t))
    budget = dict(
        reference=V_SIGNAL[1] * ratio / (1 - ratio),
        adc_tue=adc["adc_b_grade_tue_lsb"] * lsb,
        adc_quantization=0.5 * lsb,
        vos_5v_surrogate=amp["vos_max_mv_at_5v_midrail"] * 1e-3 / (1 - ratio),
        bias_typ=parts[AMP]["parameters"]["input_bias_typ_pa"]
        * 1e-12
        * r_max
        / (1 - ratio),
    )
    remaining = min(V_SIGNAL[1], V_SIGNAL[1] - V_SIGNAL[0]) * 0.01 - sum(
        budget.values()
    )
    return dict(
        vref_estimated_v=[v_low, v_high],
        reference_ppm=ppm,
        input_headroom_v=vin[0] - drop_v - vmin,
        output_cap_uf_initial=bounds,
        i_ma=current,
        total_ma=sum(current.values()),
        current_margin_ma=ref["rated_ma"] - sum(current.values()),
        min_cs_sink_ma_excluding_leak=i_pull,
        pull_power_mw=v_high * i_pull,
        unbuffered_adc_leakage_mv=r_max * adc["input_leak_ua"] * 1e-3,
        terms_mv={k: v * 1e3 for k, v in budget.items()},
        conditional_sum_mv=sum(budget.values()) * 1000,
        remaining_span_mv=remaining * 1000,
        residual_input_leak_budget_na=remaining * (1 - ratio) / r_max * 1e9,
        guaranteed_dc_error_mv=None,
        status="conditional_only",
    )


def topology(q, book, feasible):
    """Recognize the physical graph without requiring particular designators or net names."""
    pin = connected(q, book)
    bom = q["bom"]

    def nets(ref):
        return [pin[ref + "." + i] for i in book["parts"][bom[ref]]["pins"]]

    def group(mpn, count):
        found = [r for r, p in bom.items() if p == mpn]
        require(len(found) == count, mpn + " count")
        return found

    ref, amp, spi = [group(n, 1)[0] for n in (REF, AMP, SIX)]
    g, clk, data, cs1, cs2, vref = nets(spi)
    vin = nets(ref)[3]
    require(
        nets(ref) == [g, g, vin, vin, vref, vref],
        "reference force/sense, enable or supply",
    )
    headers = group(TWO, 3)
    require(all(nets(h)[1] == g for h in headers), "input connector polarity")
    power = [h for h in headers if nets(h)[0] == vin]
    require(len(power) == 1, "supply header")
    inputs = [h for h in headers if h != power[0]]
    a, a_neg, a_pos, vss, b_pos, b_neg, b, vdd = nets(amp)
    require((a, b, g, vref) == (a_neg, b_neg, vss, vdd), "buffer feedback or supply")
    signals = [g, clk, data, cs1, cs2, vref, vin, a, b, a_pos, b_pos] + [
        nets(h)[0] for h in inputs
    ]
    require(
        None not in signals
        and len(set(signals)) == len(signals)
        and set(signals) == set(q["nets"]),
        "merged, floating or extraneous nodes",
    )
    adcs = group(ADC, 2)
    pullups = group(PULL, 2)
    capacitors = group(C0G, 2)
    used = {ref, amp, spi, *headers, *adcs, *pullups, *capacitors}
    channels = []
    for cs, filtered, out in [(cs1, a_pos, a), (cs2, b_pos, b)]:
        matched = [
            r for r in adcs if nets(r) == [vref, data, cs, None, None, clk, g, out]
        ]
        require(len(matched) == 1, "ADC pins, NC, independent CS or shared SPI")
        require(sum(set(nets(r)) == {cs, vref} for r in pullups) == 1, "CS pull-up")
        require(
            sum(set(nets(r)) == {filtered, g} for r in capacitors) == 1, "filter cap"
        )
        routes = [
            (h, r)
            for h in inputs
            for r, p in bom.items()
            if p in feasible and set(nets(r)) == {nets(h)[0], filtered}
        ]
        require(len(routes) == 1, "RC value, source or resistor wiring")
        h, r = routes[0]
        used.add(r)
        channels.append(dict(header=h, resistor=r, mpn=bom[r], cs=cs, adc=matched[0]))
    require({c["header"] for c in channels} == set(inputs), "duplicated channel")
    for mpn, rails in [(CIN, [vin, vref]), (COUT, [vref] * 3)]:
        caps = group(mpn, len(rails))
        require(
            Counter(frozenset(nets(c)) for c in caps)
            == Counter(frozenset([rail, g]) for rail in rails),
            "bypass rails",
        )
        used.update(caps)
    require(used == set(bom) and len(q["nc"]) == 4, "unaccounted component or NC")
    roles = {
        spi: "passive output input output output passive".split(),
        power[0]: ["source", "source"],
        **{r: ["output", "passive"] for r in inputs},
    }
    return dict(
        channels=channels,
        pins=len(pin),
        ground=g,
        roles=roles,
        power=power[0],
        spi=spi,
        reference=ref,
    )


def audit(q, book, feasible, legacy):
    net = topology(q, book, feasible)
    pin = connected(q, book)
    board = q["board"]
    fields(board, size=[48000, 32000], ground=net["ground"])
    require(
        len(board["copper"]) == 2
        and min(board["line"], board["gap"]) >= 150
        and board["min_finished_um"] >= 250,
        "two-layer process",
    )
    deck = {p["id"]: p for p in board["parts"]}
    require(
        len(deck) == len(board["parts"])
        and {r: p["mpn"] for r, p in deck.items()} == q["bom"],
        "PCB and BOM differ",
    )
    notes = []
    for ref, p in deck.items():
        mpn = p["mpn"]
        record = book["parts"][mpn]
        pkg = p.get("package")
        old = pkg is None
        if old:
            require(mpn == AMP, "unreviewed legacy package")
            pkg = legacy[mpn]
        require(
            len(pkg["sites"]) == len(record["pins"])
            and set(s[0] for s in pkg["sites"]) == set(record["pins"]),
            "site cardinality",
        )
        require(
            all(
                v + 2 * pkg["court"] >= w
                for v, w in zip(pkg["body"], record["body_um"], strict=True)
            ),
            "courtyard too small",
        )
        if any(
            v < w
            for v, w in zip(
                pkg["body"] + [pkg["height"]],
                record["body_um"] + [record["height_um"]],
                strict=True,
            )
        ):
            require(old, "body smaller than selected record")
            notes.append(
                dict(
                    ref=ref,
                    legacy_um=pkg["body"] + [pkg["height"]],
                    review_um=record["body_um"] + [record["height_um"]],
                    z_verified=False,
                )
            )
        roles = net["roles"].get(ref, record["roles"])
        names = record["functions"]
        if old:
            names = "OUT1 IN1- IN1+ GND IN2+ IN2- OUT2 V33".split()
            roles = "output signal signal ground signal signal output power".split()
        expected = {}
        masks = []
        for label, name, role, pos, code in pkg["sites"]:
            i = int(label) - 1
            alias = {
                "power_in": "power",
                "ground_in": "ground",
                "io": "signal",
                "source(3.3V)": "source",
            }
            require(
                name == names[i] and role == alias.get(roles[i], roles[i]),
                ref + " function or role",
            )
            value = pin[ref + "." + label]
            if value is not None:
                expected[label] = value
            land = pkg["lands"][code]
            require(
                land["rect"]
                and not land.get("smd")
                and pos + land["size"] == record["pads_um"][i],
                ref + " copper or polarity",
            )
            for k in range(2):
                delta = (land["mask"][k] - land["size"][k]) / 2
                require(
                    0 < land["paste"][k] <= land["size"][k]
                    and 0 < delta <= record.get("mask_clearance_max_um", math.inf),
                    ref + " mask or paste",
                )
            masks.append(pos + land["mask"])
        require(
            min(contact_gap(a, b) for a, b in itertools.combinations(masks, 2)) >= 80,
            ref + " mask web",
        )
        require(p["bind"] == expected, ref + " board binding")
    return dict(**net, parts=len(deck), nets=len(q["nets"]), legacy_review=notes)


def negative(book, best):
    cases = {}
    for name, path, value in [
        ("msop_sc70", ("parts", ADC, "functions", 1), "GND"),
        ("mandatory_nc", ("parts", ADC, "roles", 4), "passive"),
        ("clock_gap", ("interfaces", "adc", "release_max_ns"), 8),
        ("wrong_grade", ("parts", ADC, "limits", "adc_b_grade_tue_lsb"), 0.75),
        ("pad_shift", ("parts", REF, "pads_um", 3, 0), 1250),
        ("filter_value", ("parts", best, "parameters", "r_ohm"), 5600),
        ("overstated_c0g", ("parts", C0G, "parameters", "tolerance_pct"), 1),
        ("rating", ("parts", COUT, "limits", "rated_v"), 2.5),
    ]:
        changed = deepcopy(book)
        at = changed
        for key in path[:-1]:
            at = at[key]
        at[path[-1]] = value
        cases[name] = rejects(lambda: verify_parts(changed))
    for label, config in [
        ("wrong_clock", dict(sclk_hz=21_000_000)),
        ("early_first", dict(first_ns=5)),
        ("duty", dict(duty=0.61)),
        ("missing_dummy", dict(dummy=(True, False))),
        ("partial", dict(frames=15)),
        ("clock_polarity", dict(idle_high=False)),
        ("host_hold", dict(host_hold_ns=8, skew_ns=2)),
        ("heavy_load", dict(load_pf=60)),
        ("other_cs_early", dict(other_ns=7700)),
        ("period_wrap", dict(other_ns=42_260)),
        ("t8_only", dict(sclk_hz=20_000_000, other_ns=810)),
        ("quiet", dict(sclk_hz=20_000_000, other_ns=850)),
    ]:
        cases[label] = rejects(lambda: timing(book, **config))
    for label, config in [
        ("headroom", dict(vin=(3.79, 5.25))),
        ("external_load", dict(external_ma=8)),
        ("digital_load", dict(receiver_load_ua=200)),
    ]:
        cases[label] = rejects(lambda: electrical(book, best, **config))
    return cases


def faults(q, summary, book, feasible, legacy):
    cases = {}
    channel = summary["channels"][0]
    adc, ref = channel["adc"], summary["reference"]

    def fail(name, altered):
        cases[name] = rejects(lambda: audit(altered, book, feasible, legacy))

    for name, a, b in [
        ("clock_data", adc + ".6", adc + ".2"),
        ("sense_to_input", ref + ".5", ref + ".3"),
        ("polarity", summary["power"] + ".1", summary["power"] + ".2"),
        ("analog_to_spi", adc + ".8", adc + ".3"),
    ]:
        changed = deepcopy(q)
        for items in changed["nets"].values():
            items[:] = [a if x == b else b if x == a else x for x in items]
        fail(name, changed)
    changed = deepcopy(q)
    moved = changed["nc"].pop()
    changed["nets"][summary["ground"]].append(moved)
    fail("grounded_nc", changed)
    changed = deepcopy(q)
    changed["bom"][channel["resistor"]] = "CRCW080539K0FKEA"
    fail("wrong_pole", changed)
    changed = deepcopy(q)
    item = next(p for p in changed["board"]["parts"] if p["id"] == adc)
    item["bind"]["2"] = summary["ground"]
    fail("board_only_short", changed)
    changed = deepcopy(q)
    item = next(p for p in changed["board"]["parts"] if p["id"] == adc)
    item["package"]["sites"][0][3][1] += 25
    fail("assembly_shift", changed)
    return cases


def check_report(record, result):
    """Independent comparison for the public 20 kS/s per-channel condition."""
    a = record["electrical"]
    fields(a, bits=12, supply_v=list(V_IN))
    fields(a["dc"], guaranteed=False)
    spi = result["timing"]
    fields(
        a["spi"],
        capture_edge="falling",
        clock_idle="high",
        host_required=True,
        sclk_hz=spi["sclk_hz"],
        slot_ns=spi["channel_offset_ns"],
        last_fall_ns=spi["last_fall_ns"],
        release_margin_ns=spi["release_guard_ns"],
        quiet_margin_ns=spi["quiet_margin_ns"],
        hold_available_ns=spi["max_receiver_hold_ns_before_skew"],
    )
    filters = result["filter"]
    rows = a["filter"]["evaluated"]
    require(
        len(rows) == len(filters["rows"])
        and {row["resistor"] for row in rows} == set(filters["rows"]),
        "RC rows missing",
    )
    for row in rows:
        key = row["resistor"]
        expected = filters["rows"][key]
        fields(row, capacitor=C0G, feasible=key in filters["feasible"])
        require(
            math.isclose(
                row["stop_loss_db"], expected["stop_loss_db_min"], abs_tol=1e-9
            )
            and abs(row["pass_loss_db"] - expected["pass_loss_db_max"]) < 1e-6,
            "RC response differs",
        )
    chosen = a["filter"]["selected"]
    require(
        chosen == rows[a["filter"]["chosen_index"]]
        and chosen["resistor"] == filters["max_min_margin"]
        and all(c["mpn"] == chosen["resistor"] for c in result["assembly"]["channels"]),
        "RC selection or fitted value differs",
    )
    p = record.get("physical")
    if p and max(p["spread_rise_k"], p["single_pin_rise_k"]) > 30:
        require(
            p["all_screens_met"] is False and record["ok"] is False,
            "temperature failure promoted",
        )


def report(assembly=None):
    book = checked(BOOK)
    verify_parts(book, True)
    filters = search(book)
    selected = filters["max_min_margin"]
    result = dict(
        book_sha256=sha(BOOK),
        parts=len(book["parts"]),
        filter=filters,
        timing=timing(book),
        rejected=negative(book, selected),
        qualified=False,
        measured=False,
        scope="Component cross-check, unloaded RC model and pin timing only.",
        unverified=[
            "External controller startup, skew, slew, leakage, thresholds and bus capacitance.",
            "Actual 3.3 V amplifier bias, swing, offset, crossover and sampled load stability.",
            "Effective decoupling versus bias, dynamic VDD error, copper return and thermal rise.",
            "RM-8 assembly profile, package Z, procurement, noise and measured accuracy.",
        ],
    )
    if assembly:
        source = parse(assembly.read_bytes())
        if "schematic" in source:
            q = dict(source["schematic"], board=source["solution"]["board"])
            result["reported_open"] = source["solution"].get("open")
        else:
            q = source
        legacy = checked(HDI)
        summary = audit(q, book, filters["feasible"], legacy)
        result.update(assembly=summary, assembly_sha256=sha(assembly))
        result["rejected"].update(faults(q, summary, book, filters["feasible"], legacy))
        if "electrical" in source:
            check_report(source, result)
            result["reported_status"] = source.get("status")
            result["reported_ok"] = source.get("ok")
            result["reported_physical"] = {
                k: v for k, v in source.get("physical", {}).items() if k != "cases"
            }
            for label in [
                "overstate_release",
                "hide_failed_filter",
                "claim_guaranteed",
            ]:
                broken = deepcopy(source)
                e = broken["electrical"]
                if label == "overstate_release":
                    e["spi"]["release_margin_ns"] += 22
                elif label == "hide_failed_filter":
                    e["filter"]["evaluated"].pop()
                else:
                    e["dc"]["guaranteed"] = True
                result["rejected"][label] = rejects(
                    lambda: check_report(broken, result)
                )
        selected = max(
            (x["mpn"] for x in summary["channels"]),
            key=lambda p: book["parts"][p]["parameters"]["r_ohm"],
        )
    result.update(dc_screen_resistor=selected, dc=electrical(book, selected))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--assembly", type=Path)
    parser.add_argument(
        "--out", type=Path, default=Path("build/s35/catalog/audit.json")
    )
    args = parser.parse_args()
    if (
        args.assembly and args.out.resolve() == args.assembly.resolve()
    ) or args.out.resolve() == BOOK.resolve():
        parser.error("output must not replace an input")
    try:
        result = report(args.assembly)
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
    print(
        enc(
            dict(
                parts=result["parts"],
                feasible=result["filter"]["feasible"],
                rejected=len(result["rejected"]),
                assembly=result.get("assembly"),
                reported_open=result.get("reported_open"),
                reported_status=result.get("reported_status"),
                reported_ok=result.get("reported_ok"),
                qualified=False,
            )
        ).decode()
    )
