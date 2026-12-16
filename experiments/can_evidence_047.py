"""Independent offline audit of differential bus adapters and their real copper. Run from repository root."""

import argparse
from copy import deepcopy
import hashlib
from itertools import product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path("experiments").resolve()))

import delivery_042 as dt
import thermal_parts_042 as prior
import transceivers_033 as bus
from thermal_parts_042 import CAN, RS, BUCK, need

COMMON = Path("examples/acceptance/public.json")
BASE = Path("examples/acceptance/can485.json")
REVISION = "D0008A-01"
DC_LIMITS = dict(
    can=dict(
        page=[4, 5, 6, 7, 8, 9],
        dominant_v=[1.6, 3],
        dominant_ohm=[50, 65],
        dominant_pf="open",
        t_prop_ns_at_60r_100pf_15pf=135,
        t_prop_ns_at_120r_200pf_15pf=180,
        txd_timeout_ms=[1.2, 3.8],
        avg_dissipation_mw_27c_60r_500khz=65,
        shdn_pin=None,
        scope="TCAN332DR. 3.3 V and 15 pF RXD for average PD only. No continuous dominant state.",
    ),
    rs=dict(
        page=[5, 6, 7, 8, 15, 16],
        min_load_ohm=54,
        nominal_load_ohm=60,
        nominal_cl_pf=50,
        driver_limit_ma=60,
        driver_min_v_at_54r=1.5,
        receiver_delay_ns_15pf=70,
        driver_delay_ns_54r_50pf=17,
        d_and_re_pullup_equiv_ohm=3e6,
        de_pulldown_equiv_ohm=1e6,
        series_equiv_ohm=1500,
        driver_off_ns=50,
        receiver_off_ns=30,
        driver_on_ns_receiver_enabled=20,
        driver_on_us_receiver_disabled=7,
        receiver_on_ns_driver_enabled=50,
        receiver_on_us_driver_disabled=8,
        dissipation_mw_3v6_150c_20mbps_54r_50pf_both_enabled=230,
        scope="SLLSE11H. Fig 18 resistor values are equivalent, no tolerance. Tables 7.6, 7.8 cannot guarantee dynamic ICC or direction turnaround on a cable.",
    ),
    buck=dict(
        page=[3, 4, 5, 8, 9, 13, 25, 34, 35, 36],
        rds_max_ohm_above_6v=[0.6, 0.2],
        rds_max_ohm_at_5v=None,
        scope="SLVSAT8E. PG may float. Fixed FB grounded. EP soldered to AGND. Load regulation not guaranteed. Use actual terminations.",
    ),
)


def canonical(x):
    return hashlib.sha256(
        json.dumps(
            x,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()


def books(index):
    def read(key):
        return dt.verified(Path("library") / key / "parts.json")

    versions = dt.verified(index)["entries"]
    section = read("can485")
    heat = read("thermal_parts")
    components = section["parts"].copy()
    components[BUCK] = heat["parts"][BUCK]
    ddr = read("ddr")
    for m in heat["interfaces"]["imports"]["ddr"]:
        components[m] = ddr["parts"][m]
    legacy = dt.verified(Path("library/hdi/parts23.json"))
    return dict(
        parts=components,
        interfaces=section["interfaces"],
        accessories=section["accessories"],
        revision=versions[CAN][REVISION],
        canonical=legacy[CAN],
        policy=legacy["ML23"],
    )


def validate_book(b):
    p = b["parts"]
    c = p[CAN]
    q = b["revision"]
    need(
        q["base_sha256"] == canonical(b["canonical"])
        and q["source_sha256"]
        == b["canonical"]["source"]["sha256"]
        == prior.HASH[CAN][1],
        "stale base package",
    )
    need(
        q["source"] == c["source"]
        and (q["court_um"], q["mask_max_um"], q["stencil_example_um"])
        == (400, 70, 125),
        "revision provenance",
    )
    need(
        (c["body_um"], c["height_um"]) == ([6200, 5010], 1760),
        "controlling inch envelope",
    )
    need(
        p[CAN]["functions"] == ["TXD", "GND", "VCC", "RXD", "NC", "CANL", "CANH", "NC"],
        "wrong transceiver variant",
    )
    need(
        p[RS]["limits"]["i_cc_max_ma"] is None
        and p[BUCK]["limits"]["efficiency_min"] is None,
        "unsupported guarantee",
    )
    for k, v in ((CAN, 60), (RS, None)):
        a = p[k]["limits"]
        need(
            (a["voltage_v"], a["ambient_c"], a["i_cc_max_ma"])
            == ([3, 3.6], [-40, 125], v),
            "receiver limits",
        )
    term = b["interfaces"]["termination"]
    need(
        term["r_ohm"] == 120 and term["jumper"] == b["interfaces"]["headers"]["two"],
        "wrong termination",
    )
    accessory = b["accessories"][term["accessory"]]
    pin = p[term["jumper"]]["parameters"]
    need(
        accessory["mates"] == term["jumper"]
        and pin["pitch_um"] == accessory["pitch_um"] == 2540
        and pin["post_height_um"] >= accessory["min_insertion_um"],
        "jumper mismatch",
    )
    need(
        accessory["contact_resistance_max_ohm"] is None
        and accessory["qualified_current_a"] is None,
        "unverified shunt rating",
    )


def check_order(doc, b):
    """The manufacturer's SOIC stencil is a rectangular approximation in this PCB IR."""
    s = doc["schematic"]
    dev = {p["id"]: p for p in doc["solution"]["board"]["parts"]}
    need(
        s["accessory"] == b["interfaces"]["termination"]["accessory"]
        and s["accessory_count"] == 2,
        "jumper accessory count",
    )
    need(set(s["nc"]) == {"UC.5", "UC.8", "UP.8"}, "NC assignment")
    need(
        dev["UC"]["mpn"] == CAN and dev["UR"]["mpn"] == RS and dev["UP"]["mpn"] == BUCK,
        "different component selection",
    )
    for ref, card in {
        "JBC": "three",
        "JBR": "three",
        "JTC": "two",
        "JTR": "two",
        "JTEST": "two",
        "JPWR": "two",
        "JLC": "three",
        "JLR": "four",
    }.items():
        need(dev[ref]["mpn"] == b["interfaces"]["headers"][card], "wrong header " + ref)
    pins = dt.partition(s["nets"], s["nc"])
    for a, z in [
        ("JBC.1", "UC.7"),
        ("JBC.2", "UC.6"),
        ("JBR.1", "UR.6"),
        ("JBR.2", "UR.7"),
        ("JLR.4", "UR.2"),
        ("JLR.4", "UR.3"),
        ("JLC.2", "UC.1"),
        ("JLC.3", "UC.4"),
        ("JLR.2", "UR.4"),
        ("JLR.3", "UR.1"),
        ("UP.1", "UP.9"),
        ("UP.4", "UP.9"),
        ("UP.5", "UP.9"),
        ("UP.3", "UP.2"),
        ("UP.7", "LP.1"),
        ("UP.6", "COUT.1"),
    ]:
        need(pins[a] and pins[a] == pins[z], "polarity " + a)
    need(
        pins["JLC.2"] != pins["JLR.2"] and pins["JLC.3"] != pins["JLR.3"],
        "shared logic",
    )
    info = {}
    for ref, part in dev.items():
        mpn = part["mpn"]
        item = b["parts"][mpn]
        pkg = part.get("package")
        if ref == "UC":
            if pkg:
                need(
                    pkg["source"]["footprint_revision"] == REVISION
                    and canonical(pkg) == b["revision"]["package_sha256"],
                    "changed revision",
                )
            else:
                pkg = b["canonical"]
        need(
            pkg and len(pkg["sites"]) == len(item["pads_um"]), "component sites " + ref
        )
        for i, site in enumerate(pkg["sites"]):
            pin, _, _, position, key = site
            land = pkg["lands"][key]
            need(
                pin == str(i + 1) and position + land["size"] == item["pads_um"][i],
                "pin geometry " + ref,
            )
            need(part["bind"].get(pin) == pins[ref + "." + pin], "pin owner " + ref)
        info[ref] = dict(
            mpn=mpn,
            source=item["source"],
            pins=len(pkg["sites"]),
            height_um=pkg["height"],
            actual_rating_proven=False,
        )
    uc = dev["UC"].get("package")
    need(
        (doc.get("package_revisions") or {}) == ({CAN: REVISION} if uc else {}),
        "revision selection does not match installed package",
    )
    m = uc or b["canonical"]
    expansion = sorted(
        set(
            (x - y) / 2
            for land in m["lands"].values()
            for x, y in zip(land["mask"], land["size"], strict=True)
        )
    )
    max_exp = max(expansion) + b["policy"]["registration"] + b["policy"]["etch"]
    return dict(
        devices=info,
        accessory=b["accessories"][s["accessory"]],
        revision=REVISION if uc else None,
        mechanical=dict(
            nominal_um=m["body"] + [m["height"]],
            required_envelope_um=[6200, 5010, 1760],
            height_margin_um=m["height"] - 1760,
            nominal_expansion_um=expansion,
            max_expansion_sensitivity_um=max_exp,
            nsmd_margin_sensitivity_um=b["revision"]["mask_max_um"] - max_exp,
            nominal_stencil_match=all(
                land["size"] == land["paste"] and not land.get("paste_offsets")
                for land in m["lands"].values()
            ),
            r50_exact=False,
            stencil_example_um=125,
            stencil_built_um=None,
        ),
    )


def electrical(b, request, common):
    cfg = request["screening"]
    p = b["parts"]
    hi = request["supply_v"] * (1 + request["input_tolerance"])
    lo = request["supply_v"] * (1 - request["input_tolerance"])
    check = (
        lo,
        hi,
        request["logic_v"],
        request["can_bps"],
        request["rs485_bps"],
        request["termination_ohm"],
        request["termination_tolerance"],
    )
    need(
        check == (4.75, 5.25, 3.3, 1000000, 1000000, 120, 0.01), "public specification"
    )
    need(
        (cfg["can_ma"], cfg["rs485_ma"], cfg["ambient_c"], cfg["h_w_m2k"])
        == (60, 50, 45, 10),
        "load basis changed",
    )
    train = b["interfaces"]
    thermal = common["ambient_c"][1] + common["max_temperature_rise_c"]
    delta = thermal - common["ambient_c"][0]
    can = p[CAN]["limits"]
    rs = p[RS]["limits"]
    up = p[BUCK]["limits"]
    resistance = bus.range_ohm(p[train["can"]["bias_mpn"]], delta)
    output = [3.3 * (1 + x / 100) for x in up["psm_initial_pct"]]
    budget = common["dc_path_drop_fraction_max"]
    feed = output[0] * (1 - budget)
    min_input = lo * (1 - budget)
    need(
        feed >= max(can["voltage_v"][0], rs["voltage_v"][0])
        and output[1] <= min(can["voltage_v"][1], rs["voltage_v"][1]),
        "rail corner",
    )
    need(
        min_input >= max(up["voltage_v"][0], up["en_vih_min_v"])
        and hi <= up["voltage_v"][1],
        "buck input",
    )
    dir_pin_ua = 2 * rs["input_leakage_abs_ua"]
    default_v = dir_pin_ua * 1e-6 * resistance[1]
    max_leak = rs["v_il_max_v"] / resistance[1] * 1e6 - dir_pin_ua
    need(default_v < rs["v_il_max_v"] and max_leak > 0, "default receive")
    bias_max = output[1] / resistance[0] * 1000
    c_ma = cfg["can_ma"]
    r_ma = cfg["rs485_ma"]
    peak_ma = c_ma + r_ma + 2 * bias_max
    need(peak_ma <= up["rated_ma"], "output current")
    return dict(
        inputs=dict(
            input_v=[lo, hi],
            buck_min_guard_v=min_input,
            pwm_start_headroom_v=min_input - output[1] - up["pwm_headroom_v"],
            rail_initial_v=output,
            receiver_guard_v=[feed, output[1]],
            remaining_initial_voltage_margin_v=[feed - 3, 3.6 - output[1]],
            driver_ma=[c_ma, r_ma],
            pulldown_ma_at_rail_max=bias_max,
            worst_trial_ma=peak_ma,
            buck_capacity_ma=up["rated_ma"],
            ambient_c=common["ambient_c"],
            delta_k=delta,
            board_limit_c=thermal,
            buck_limit_junction_c=up["junction_c"],
            can_rs_ambient_c=can["ambient_c"],
            efficiency_guarantee=up["efficiency_min"],
            conditional_input_ma={
                str(eta): peak_ma * output[1] / eta / min_input
                for eta in (0.90, 0.85, 0.80)
            },
        ),
        logic=dict(
            low_v=0.8,
            high_v=2,
            logic_tx_low_ma_required_with_pullup=bias_max
            + max(4, rs["input_leakage_abs_ua"]) * 1e-3,
            can_recessive_high_sensitivity_v=feed
            - resistance[1] * max(can["txd_input_high_ua"]) * 1e-6,
            can_rx_high_v=feed * can["voh_min_vcc_fraction"],
            rs_rx_high_v=rs["voh_min_v"],
            rx_max_low_v=max(rs["vol_max_v"], can["vol_max_v"]),
            bias_ohm=resistance,
            dir_nominal_uA_budget=max_leak,
            dir_undriven_worst_v=default_v,
            dir_high_drive_min_ma=2 / resistance[0] * 1000 + dir_pin_ua * 1e-3,
            dir_excess_at_200ua_v=(200 + dir_pin_ua) * 1e-6 * resistance[1]
            - rs["v_il_max_v"],
            logic_vmax_allowed_at_rs_input_v=feed,
            external_3v3_overdrive_at_lowest_vcc_v=3.3 - feed,
            scope="After valid supply with controller high-Z. Input bias extracted from equivalent circuit not added twice. TXD leakage test at 3.6V only. External controller, timing and overdrive unknown.",
        ),
        cases=dict(
            can_50ohm_dominant_max_ma=can["i_cc_max_ma"],
            can_60ohm_dominant_max_ma=can["dominant_max_ma_at_60_ohm"],
            can_50ohm_recessive_max_ma=can["recessive_max_ma_at_50_ohm"],
            rs_unloaded_rx_max_ma=rs["receive_no_load_max_ma"],
            rs_unloaded_tx_max_ma=rs["transmit_no_load_max_ma"],
            rs_switching_max_ma=rs["i_cc_max_ma"],
            dynamic_current_bound=None,
            buck_min_loaded_v=None,
            wire_latency_budget=None,
            rs_guard_proven=False,
        ),
    )


def termination(doc, b, scan, request, common):
    pack = doc["solution"]
    board = pack["board"]
    mat = dt.verified(Path("library/materials/standard.json"))["materials"]["copper"]
    rho = mat["rho"] * (1 + mat["alpha"] * (scan["inputs"]["board_limit_c"] - 20))
    thick = sum(board["copper"]) + sum(board["dielectric"])
    pins = bus.physical_pins(board, b)
    nets = {p["net"]: p for p in pack["routes"]}
    names = dt.partition(doc["schematic"]["nets"], doc["schematic"]["nc"])
    p = b["parts"][b["interfaces"]["termination"]["resistor"]]
    lo, hi = bus.range_ohm(p, scan["inputs"]["delta_k"])
    target = request["termination_ohm"]
    limit = request["termination_tolerance"]
    need(target * (1 - limit) <= lo and hi <= target * (1 + limit), "resistor corner")
    pairs = {}
    for system, suffix in [("can", "C"), ("rs", "R")]:
        header, shunt, r = "JB" + suffix, "JT" + suffix, "RT" + suffix
        terms = [
            (header + ".1", r + ".1"),
            (r + ".2", shunt + ".1"),
            (shunt + ".2", header + ".2"),
        ]
        branches = []
        for start, end in terms:
            need(names[start] == names[end], "resistor or shunt wiring")
            net = names[start]
            trace = nets[net]
            need(
                not trace.get("width_um")
                and net not in board["rules"].get("width_um", {}),
                "mixed termination widths",
            )
            r_path, length, spurs = bus.network_cost(
                trace, board, pins[net], start, end, rho, thick
            )
            branches.append(
                dict(
                    start=start,
                    end=end,
                    net=net,
                    nominal_path_ohm=r_path,
                    unique_trace_um=length,
                    dangling_vias=spurs,
                )
            )
        copper = sum(branch["nominal_path_ohm"] for branch in branches)
        allowed = target * (1 + limit) - hi - copper
        need(allowed >= 0, "termination too resistive before contacts")
        v = 3.0 if system == "can" else 3.6
        max_w = v * v / lo
        # Vishay 28758, 10-Apr-2026, pp. 2, 6-7. Do not mix advanced P70
        # with the lower film limits of the general or power grade curves.
        derating = {
            k: dict(
                p70_w=p70,
                film_limit_c=t,
                trial_w=p70
                * min(1, max(0, (t - scan["inputs"]["board_limit_c"]) / (t - 70))),
            )
            for k, p70, t in (
                ("general", 0.270, 125),
                ("power", 0.420, 155),
                ("advanced", 0.520, 175),
            )
        }
        need(p["limits"]["rated_w_70c"] == derating["advanced"]["p70_w"], "P70 scope")
        film_lo, film_hi = bus.range_ohm(p, 125)
        worst = target * (1 + limit) - film_hi - copper
        need(worst >= 0, "film temperature sensitivity")
        derated = derating["general"]["trial_w"]
        need(
            0 < max_w <= derated and v <= p["limits"]["rated_v"],
            "local termination rating",
        )
        pairs[system] = dict(
            branches=branches,
            drop_copper_ohm=copper,
            remaining_for_contacts_and_other_ohm=allowed,
            remaining_125k_sensitivity_ohm=worst,
            dc_ohm_no_contact=[lo + copper, hi + copper],
            dc_125k_sensitivity_ohm=[film_lo + copper, film_hi + copper],
            active_resistance_guarantee=None,
            shunt_break_opens_only_local=True,
            assumed_max_differential_v=v,
            resistor_max_w=max_w,
            derated_w_at_75c=derated,
            derating=derating,
            max_branch_ma=1000 * v / lo,
        )
    states = []
    for c, r in product((False, True), repeat=2):
        entry = dict(can_local=c, rs_local=r)
        for k, present in (("can", c), ("rs", r)):
            # Illustrative remote node, distinct from the prescribed on-board resistor.
            rfar = [target * (1 - limit), target * (1 + limit)]
            rload = (
                [
                    1 / (1 / a + 1 / z)
                    for a, z in zip(pairs[k]["dc_ohm_no_contact"], rfar)
                ]
                if present
                else rfar
            )
            entry[k + "_with_far_ohm_illustration"] = rload
        entry["can_dominant_rl_in_50_to_65_ohm"] = (
            entry["can_with_far_ohm_illustration"][1] <= 65
            and entry["can_with_far_ohm_illustration"][0] >= 50
        )
        entry["rs_at_least_54_ohm"] = entry["rs_with_far_ohm_illustration"][0] >= 54
        states.append(entry)
    return dict(
        local_only_ohm=[lo, hi],
        copper_at_c=common["ambient_c"][1] + common["max_temperature_rise_c"],
        copper_rho_ohm_m=rho,
        paths=pairs,
        states=states,
        limits="Nominal-width orthogonal centre lines. Solder and contact, thickness tolerance, cable, other nodes, branch pad spreading and AC excluded. CAN 3 V is conditioned on RL and CL, RS 3.6 V an external envelope only.",
    )


def thermal_case(e, mode, eta, request, common):
    """Explicit DC loads and heating. No change to the frozen original request."""
    need(mode in ("all_die", "line_load") and 0.5 <= eta <= 1, "DC scenario")
    ac = mode == "line_load"
    vi = e["inputs"]["input_v"][0]
    vo = e["inputs"]["rail_initial_v"][1]
    can, rs = [ma / 1e3 for ma in e["inputs"]["driver_ma"]]
    rmin = e["logic"]["bias_ohm"][0]
    ipull = vo / rmin
    iout = can + rs + 2 * ipull
    need(iout <= e["inputs"]["buck_capacity_ma"] / 1000, "buck load")
    bias_power = ipull * vo
    # DIR high is from the controller. It heats RDIR but is absent from the DC-DC output budget.
    out = iout * vo
    total = out / eta
    loads = [
        dict(
            source=["JPWR.1", "JPWR.2"],
            sink=["UP.2", "UP.1"],
            voltage_v=vi,
            amps=total / vi,
        )
    ]
    for sink, amps in [
        (["UC.3", "UC.2"], can),
        (["UR.8", "UR.5"], rs),
        (["RPC.1", "JLC.1"], ipull),
        (["RPR.1", "JLR.1"], ipull),
    ]:
        loads.append(dict(source=["LP.2", "UP.1"], sink=sink, voltage_v=vo, amps=amps))
    case = dict(
        ambient_c=common["ambient_c"][1],
        h_w_m2k=request["screening"]["h_w_m2k"],
        pitch_um=500,
        plane_refinement=4,
        loads=loads,
        watts={},
        max_rise_c=common["max_temperature_rise_c"],
        max_drop_fraction=common["dc_path_drop_fraction_max"],
        heat_model="slices",
        basis="CAN and RS currents fixed. Include both externally low TXD pulls plus external DIR high heat. No measured efficiency or package model.",
    )
    diff = [1.6, 1.5] if ac else [0.0, 0.0]
    end = request["termination_ohm"]
    remote = [v * v / end for v in diff]
    for v, current in zip(diff, (can, rs), strict=True):
        need(2 * v / end <= current, "bus DC would exceed rail current")

    def rebalance(terminal_v):
        """All active thermal nodes are connected. Converter loss includes filter losses once."""
        feed, *term = terminal_v
        need(
            0 < feed <= vi and all(3 <= value <= 3.6 for value in term[:2]),
            "port voltage",
        )
        watts = {}

        def share(ref, pins, value):
            need(value >= 0, "negative allocated dissipation")
            for n in pins:
                watts[f"{ref}.{n}"] = value / len(pins)

        share("UP", [9], total - out)
        share("UC", [1, 2, 3, 4, 6, 7], term[0] * can - 2 * remote[0])
        share("UR", range(1, 9), term[1] * rs - 2 * remote[1])
        for k, u in zip(("RPC", "RPR"), term[2:]):
            share(k, [1, 2], u * ipull)
        share("RDIR", [1, 2], bias_power)
        for ref, w in zip(("RTC", "RTR"), remote, strict=True):
            if w > 0:
                share(ref, [1, 2], w)
        case["loads"][0]["amps"] = total / feed
        case["watts"] = watts

    rebalance([vi, vo, vo, vo, vo])
    plan = dict(
        mode=mode,
        efficiency_trial=eta,
        output_a=iout,
        output_w=out,
        converter_input_w=total,
        converter_loss_w=total - out,
        differential_v=diff,
        local_load_w=remote,
        external_load_w=sum(remote),
        external_dir_heat_w=bias_power,
        trial_scope="All_die keeps branch dissipation at the dies. Line_load transfers power to ideal local and remote 120 ohm resistors. Bias trial uses equivalent fixed currents. DIR heat is a thermal ceiling only, actual high drive must stay within local receiver VCC. Signal and contact losses omitted.",
    )
    return case, plan, rebalance


def thermal(
    q,
    report,
    request,
    common,
    exe,
    efficiencies,
    models=((500, "slices", 4),),
    *,
    provenance=None,
):
    from common_024 import run

    pack = q["solution"]
    data = []
    for eta, (pitch, model, refine) in product(efficiencies, models):
        for mode in ("all_die", "line_load"):
            case, entry, update = thermal_case(
                report["electrical"], mode, eta, request, common
            )
            case.update(heat_model=model, pitch_um=pitch, plane_refinement=refine)
            packet = dict(
                op="rail_audit",
                board=pack["board"],
                routes=pack["routes"],
                conditions=case,
                detail=True,
            )
            history = []
            for _ in range(7):
                if provenance is not None:
                    # Feedback mutates packet.conditions. Capture this request
                    # before dispatch, not the last state of that shared dict.
                    request_digest = canonical(packet)
                obs = run(packet, exe=exe)
                need(
                    obs["board"] == pack["key"]
                    and not obs["measured"]
                    and not obs["qualified"],
                    "unbound simulation",
                )
                ports = obs["terminals"]
                actual = [p["actual_v"] for p in ports]
                for d, row in zip(case["loads"], ports, strict=True):
                    need(
                        row["source"] == d["source"] and d["sink"] == row["sink"],
                        "unexpected load order",
                    )
                    a, g = d["source"]
                    z, h = d["sink"]
                    v = obs["port_volts"]
                    diff = v[a] - v[z] + v[h] - v[g]
                    need(
                        abs(diff + row["actual_v"] - d["voltage_v"]) < 1e-8,
                        "drop check",
                    )
                p = case["loads"][0]
                cabinet = p["voltage_v"] * p["amps"] + entry["external_dir_heat_w"]
                residue = (
                    cabinet
                    - entry["external_load_w"]
                    - obs["copper_w"]
                    - sum(case["watts"].values())
                )
                conv = actual[0] * p["amps"] - entry["converter_input_w"]
                history.append(
                    dict(
                        rise_k=obs["max_rise_k"],
                        source_error_w=residue,
                        converter_error_w=conv,
                        thermal_balance_w=obs["balance_w"],
                        status=obs["status"],
                    )
                )
                if provenance is not None:
                    history[-1].update(request_sha256=request_digest, response=obs)
                if not obs["converged"] or max(abs(residue), abs(conv)) < 1e-8:
                    break
                update(actual)
            need(
                not obs["converged"] or max(abs(residue), abs(conv)) < 1e-8,
                "energy feedback failed",
            )
            entry.update(
                conditions=case,
                feedback=history,
                result={
                    k: obs[k]
                    for k in (
                        "status",
                        "ok",
                        "converged",
                        "board",
                        "max_rise_k",
                        "thermal_margin_k",
                        "terminals",
                        "hotspot",
                        "copper_w",
                        "balance_w",
                        "iterations",
                    )
                },
            )
            if provenance is not None:
                entry["binding"] = dict(
                    provenance,
                    routes_sha256=canonical(packet["routes"]),
                    case_sha256=canonical([provenance, entry]),
                )
            data.append(entry)
    return dict(executable=dt.digest(exe), cases=data)


def inspect(doc, b, request, common):
    validate_book(b)
    order = check_order(doc, b)
    counts = prior.assembly(doc, b)
    board = doc["solution"]["board"]
    need(
        doc["rate_bps"] == {"can": request["can_bps"], "rs485": request["rs485_bps"]},
        "rate",
    )
    need(
        board["size"] == request["size_um"]
        and len(board["copper"]) == request["layers"],
        "board",
    )
    need(sum(board["copper"] + board["dielectric"]) == 1600, "stack thickness")
    need(
        board["gap"] >= 150
        and board["line"] >= 150
        and board["min_finished_um"] >= 250,
        "geometry rules",
    )
    need(not doc["measured"] and not doc["qualified"], "offline boundary")
    need(
        len(doc["solution"]["routes"]) == len(doc["schematic"]["nets"]),
        "incomplete solution",
    )
    e = electrical(b, request, common)
    terms = termination(doc, b, e, request, common)
    return dict(
        schema="DualBusEvidence/1",
        status="HOLD",
        qualification=False,
        measured=False,
        references=DC_LIMITS,
        book=order,
        components=counts,
        electrical=e,
        termination=terms,
        unknown=[
            "loaded regulator accuracy and output ripple",
            "5V conversion efficiency lower bound",
            "dynamic RS current and cable",
            "shunt contact resistance and current rating",
            "controller leakage, timing and power order",
            "factory mask, stencil, tolerances and assembly",
            "thermal resistance distribution, PCB material, junction, validation and measurement",
        ],
    )


def ownership(v, a):
    output = deepcopy(v)
    original = output["solution"]
    part = a.get("candidate", a)
    need(original["key"] == part["base_key"], "wrong probe parent")
    z, zz = [deepcopy(v["board"]) for v in (original, part)]
    z.pop("probes", None)
    zz.pop("probes", None)
    need(z == zz, "probe changed design")
    for route in original["routes"]:
        if route["net"] not in part["board"]["probes"]:
            need(route in part["routes"], "unrelated copper changed")
    output["solution"] = part
    return output


def primary(candidate, b, request, common):
    """Check the released bundle at its own 20 C reference before alternate temperature trials."""
    q = candidate["source"]
    need({k: q.get(k) for k in request} == request, "source changed public request")
    z = ownership(candidate["design"], candidate["access"])
    outer = q["converter_outer_um"]
    need(
        z["solution"]["board"]["dielectric"] == [outer, 1460 - 2 * outer, outer],
        "source stack",
    )
    need(
        q["package_revisions"] == z["package_revisions"] and q["local_pickup"],
        "unlinked package or sense",
    )
    e = electrical(b, request, common)
    delta = max(25, e["inputs"]["board_limit_c"] - 20)
    rc = bus.range_ohm(b["parts"][b["interfaces"]["can"]["bias_mpn"]], delta)
    e["logic"]["bias_ohm"] = rc
    limits = candidate["limits"]
    need(
        limits["component_delta_k"] == delta
        and all(abs(x - y) < 1e-8 for x, y in zip(rc, limits["bias_ohm"], strict=True)),
        "driver bias range",
    )
    expected = {("point", 500), ("slices", 500), ("point", 250)}
    measured = []
    for row in candidate["stress"]:
        d = row["conditions"]
        name = d["heat_model"], d["pitch_um"]
        need(name in expected, "missing or repeated grid")
        expected.remove(name)
        eta = row["efficiency_assumed"]
        need(eta == q["buck_efficiency"] == 0.8, "efficiency")
        plan, reference, update = thermal_case(e, "all_die", eta, request, common)
        for k in ("ambient_c", "h_w_m2k", "max_rise_c", "max_drop_fraction"):
            need(d[k] == plan[k], "thermal condition: " + k)
        f = row["audit"]
        need(
            f["board"] == z["solution"]["key"]
            and not f["measured"]
            and not f["qualified"],
            "unbound pressure",
        )
        v = []
        for ref, load, result in zip(
            plan["loads"], d["loads"], f["terminals"], strict=True
        ):
            for k in ("source", "sink"):
                need(ref[k] == load[k] == result[k], "thermal terminal: " + k)
            drop = (result["feed_mv"] + result["return_mv"]) * 0.001
            actual = ref["voltage_v"] - drop
            need(
                load["voltage_v"] == ref["voltage_v"]
                and abs(actual - result["actual_v"]) < 1e-8,
                "reported voltage",
            )
            v.append(actual)
        update(v)
        for ref, load in zip(plan["loads"], d["loads"], strict=True):
            need(abs(load["amps"] - ref["amps"]) <= 1e-7, "pressure current")
        need(
            d["watts"].keys() == plan["watts"].keys()
            and all(abs(y - d["watts"][k]) <= 1e-7 for k, y in plan["watts"].items()),
            "allocation changed or heat double counted",
        )
        external = reference["external_dir_heat_w"]
        need(abs(external - row["external_dir_w"]) < 1e-8, "direction power")
        src = d["loads"][0]
        error = (
            src["voltage_v"] * src["amps"]
            + external
            - sum(d["watts"].values())
            - f["copper_w"]
        )
        need(
            abs(error) <= 1e-7
            and abs(src["amps"] * v[0] - reference["converter_input_w"]) <= 1e-7,
            "source energy",
        )
        need(
            abs(d["max_rise_c"] - f["max_rise_k"] - f["thermal_margin_k"]) < 1e-7,
            "temperature margin",
        )
        measured.append(
            dict(
                model=name[0],
                pitch_um=name[1],
                refinement=d.get("plane_refinement", 1),
                source_error_w=error,
                reported_rise_k=f["max_rise_k"],
                reported_convergence=f["converged"],
            )
        )
    need(not expected, "missing grid")
    return z, dict(
        component_delta_k=delta,
        bias_ohm=rc,
        validated_dc_energy=measured,
        scope="Rebuilt loads and balance from supplied terminal observations. Numerical recomputation uses independent 75 K TCR trials when --exe is provided.",
    )


def bundle_faults(candidate, b, request, common):
    faults = {}
    trials = [
        ("thermal_budget", lambda q: q["source"]["screening"].update(can_ma=50)),
        ("eta", lambda q: q["stress"][0].update(efficiency_assumed=0.88)),
        ("dir_power", lambda q: q["stress"][0].update(external_dir_w=0)),
        (
            "thermal_nc",
            lambda q: q["stress"][1]["conditions"]["watts"].update({"UC.5": 1e-3}),
        ),
        ("unreported_copper", lambda q: q["stress"][0]["audit"].update(copper_w=0)),
        (
            "load_current",
            lambda q: q["stress"][2]["conditions"]["loads"][1].update(amps=0.055),
        ),
        ("missing_pitch", lambda q: q["stress"].pop()),
        ("probe_parent", lambda q: q["access"].update(base_key="f" * 64)),
        ("thermal_board", lambda q: q["stress"][0]["audit"].update(board="f" * 64)),
        ("stack_claim", lambda q: q["source"].update(converter_outer_um=888)),
        (
            "thermal_voltage",
            lambda q: q["stress"][2]["audit"]["terminals"][1].update(actual_v=3.3),
        ),
        (
            "thermal_margin",
            lambda q: q["stress"][0]["audit"].update(thermal_margin_k=9),
        ),
    ]
    for name, edit in trials:
        q = deepcopy(candidate)
        edit(q)
        try:
            primary(q, b, request, common)
        except (ValueError, dt.AuditError) as exc:
            faults[name] = str(exc)
        else:
            raise ValueError("accepted invalid pressure " + name)
    return faults


def negative(doc, b, request, common):
    def device(q, ref):
        return next(p for p in q["solution"]["board"]["parts"] if p["id"] == ref)

    faults = {}
    checks = [
        ("missing_jumper", 0, lambda q: q["schematic"].update(accessory_count=1)),
        ("jumper_mpn", 0, lambda q: q["schematic"].update(accessory="TSM-102-01-L-SV")),
        ("CAN_SHDN", 0, lambda q: q["schematic"]["nc"].remove("UC.5")),
        ("wrong_controller", 0, lambda q: device(q, "UR").update(mpn="SN65HVD72DR")),
        ("crossed_shunt", 0, lambda q: device(q, "JTR")["bind"].update({"2": "CAN_L"})),
        ("open_DIR", 0, lambda q: device(q, "UR")["bind"].pop("3")),
        (
            "reversed_CAN",
            0,
            lambda q: device(q, "UC")["bind"].update({"6": "CAN_H", "7": "CAN_L"}),
        ),
        (
            "grounded_receiver",
            0,
            lambda q: device(q, "UR")["bind"].update({"2": "GND"}),
        ),
        ("shunt_bypass", 0, lambda q: q["schematic"]["nets"]["CAN_H"].append("JTC.1")),
        (
            "misrouted_feedback",
            0,
            lambda q: device(q, "UP")["bind"].update({"6": "SW"}),
        ),
        ("input_polarity", 0, lambda q: device(q, "JPWR")["bind"].update({"1": "GND"})),
        ("incorrect_rate", 0, lambda q: q["rate_bps"].update(rs485=250000)),
        (
            "changed_board",
            0,
            lambda q: q["solution"]["board"].update(size=[67000, 40000]),
        ),
        (
            "changed_stack",
            0,
            lambda q: q["solution"]["board"]["dielectric"].__setitem__(1, 1777),
        ),
        ("eased_rule", 0, lambda q: q["solution"]["board"].update(gap=140)),
        ("false_evidence", 0, lambda q: q.update(measured=True)),
        ("old_package_digest", 1, lambda q: q["canonical"].update(height=1760)),
        ("invalid_source", 1, lambda q: q["revision"].update(source_sha256="0" * 64)),
        (
            "guarantee_invented",
            1,
            lambda q: q["parts"][BUCK]["limits"].update(efficiency_min=0.9),
        ),
        (
            "RS_Icc_invented",
            1,
            lambda q: q["parts"][RS]["limits"].update(i_cc_max_ma=50),
        ),
        (
            "jumper_unmatched",
            1,
            lambda q: q["accessories"]["SNT-100-BK-G"].update(mates="TSW"),
        ),
        (
            "contact_assumed_ideal",
            1,
            lambda q: q["accessories"]["SNT-100-BK-G"].update(
                contact_resistance_max_ohm=0
            ),
        ),
        (
            "termination_out_of_range",
            1,
            lambda q: q["parts"][q["interfaces"]["termination"]["resistor"]][
                "parameters"
            ].update(tolerance_pct=1),
        ),
        (
            "bias_leak",
            1,
            lambda q: q["parts"][RS]["limits"].update(input_leakage_abs_ua=100),
        ),
        ("overstated_termination", 2, lambda q: q.update(termination_tolerance=0.03)),
        ("reduced_load", 2, lambda q: q["screening"].update(rs485_ma=35)),
        ("lower_ambient", 2, lambda q: q["screening"].update(ambient_c=25)),
    ]
    if device(doc, "UC").get("package"):
        checks.extend(
            [
                ("unbound_revision", 0, lambda q: q.update(package_revisions={})),
                (
                    "unauthorized_height",
                    0,
                    lambda q: device(q, "UC")["package"].update(height=1750),
                ),
                (
                    "withdrawn_revision",
                    0,
                    lambda q: device(q, "UC")["package"]["source"].update(
                        footprint_revision="D0008A-invalid"
                    ),
                ),
                (
                    "legacy_stencil",
                    0,
                    lambda q: device(q, "UC")["package"]["lands"]["1"].update(
                        paste=[1530, 580]
                    ),
                ),
            ]
        )
    for name, i, edit in checks:
        params = deepcopy([doc, b, request, common])
        edit(params[i])
        try:
            inspect(*params)
        except (ValueError, dt.AuditError) as exc:
            faults[name] = str(exc)
        else:
            raise ValueError("accepted invalid input " + name)
    return faults


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--design", type=Path, required=True)
    parser.add_argument("--access", type=Path)
    parser.add_argument("--cam", type=Path)
    parser.add_argument(
        "--exe",
        type=Path,
        help="Optional native rail_audit comparison at 80 percent assumed efficiency",
    )
    parser.add_argument(
        "--refined",
        action="store_true",
        help="Also evaluate 250 um point heat sensitivity",
    )
    parser.add_argument("--faults", action="store_true")
    parser.add_argument("--vendor-dir", type=Path)
    parser.add_argument(
        "--index", type=Path, default=Path("library/hdi/revisions.json")
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    b = books(args.index)
    common = dt.read(COMMON)["common"]
    request = dt.read(BASE)
    doc = dt.read(args.design)
    check = None
    original = None
    if "recovery" in doc:
        need(
            doc["spec"] == request and doc["screen"] == request["screening"],
            "different baseline",
        )
        need(
            not doc["qualified"] and not doc["production"] and not doc["measured"],
            "unverified real board",
        )
        prev = doc["design"]
        need(prev["solution"]["key"] == doc["key"], "baseline key")
        deck = dict(prev["schematic"], board=prev["solution"]["board"])
        base = bus.audit_deck(deck, bus.checked(bus.BOOK), bus.checked(bus.HDI))
        original = dict(
            assembly=base,
            key=doc["key"],
            pre_probe_rise_k=prev["rise_c"],
            upstream_power=doc["power"],
            status=doc["status"],
        )
        doc = doc["recovery"]
        original["search"] = [
            dict(
                outer_um=row["outer_um"],
                reported=row.get("sweep"),
                reason=row.get("reason"),
            )
            for row in doc.get("history", [])
        ]
    if "candidate" in doc:
        need(not args.access, "access already included")
        candidate = doc["candidate"]
        doc, check = primary(candidate, b, request, common)
    if args.access:
        doc = ownership(doc, dt.read(args.access))
    report = inspect(doc, b, request, common)
    report["key"] = doc["solution"]["key"]
    if original:
        report["baseline"] = original
    if check:
        report["portfolio"] = check
    report["digests"] = {
        k: dt.digest(path)
        for k, path in dict(
            design=args.design,
            access=args.access,
            book=Path("library/can485/parts.json"),
            thermal=Path("library/thermal_parts/parts.json"),
            ddr=Path("library/ddr/parts.json"),
            index=args.index,
            request=BASE,
            common=COMMON,
        ).items()
        if path
    }
    if args.cam:
        from cam_022 import verify

        s = doc["solution"]
        lib = dt.read(Path("library/hdi/index.json"))["entries"] | dt.verified(
            Path("library/hdi/parts23.json")
        )
        report["cam"] = verify(args.cam, s["board"], s["routes"], lib)
    if args.vendor_dir:
        report["source_sha256"] = {}
        for mpn in (CAN, RS, BUCK):
            stem, expected = prior.HASH[mpn]
            actual = dt.digest(args.vendor_dir / (stem + ".pdf"))
            need(actual == expected, "datasheet " + mpn)
            report["source_sha256"][mpn] = actual
    if args.faults:
        report["faults"] = negative(doc, b, request, common)
        if check:
            report["faults"].update(bundle_faults(candidate, b, request, common))
    if args.exe:
        models = [(500, "point", 1), (500, "slices", 4)]
        if args.refined:
            models.append((250, "point", 1))
        report["pressure"] = thermal(
            doc, report, request, common, args.exe.resolve(), [0.8], models
        )
    dt.save(args.out, report)
    print(
        json.dumps(
            dict(
                status=report["status"],
                revision=report["book"]["revision"],
                faults=len(report.get("faults", {})),
                pressures=[
                    (
                        row["conditions"]["pitch_um"],
                        row["conditions"]["heat_model"],
                        row["mode"],
                        row["result"]["status"],
                        row["result"]["max_rise_k"],
                    )
                    for row in report.get("pressure", {}).get("cases", [])
                ],
            )
        )
    )


if __name__ == "__main__":
    main()
