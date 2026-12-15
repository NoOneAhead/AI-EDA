"""Harwin M20-876 to M20-787 front entry, power contact and passive bus review.
Read an actual source package. No CAD edits or inherited manufacturing verdict.
"""

from argparse import ArgumentParser
from hashlib import sha256
from itertools import product
import json
from math import hypot
from pathlib import Path

from header_supply_055 import signal_only
from m20_contact_055 import DRAWING, SPEC, PARTS, need, limits, power_contact, per_case
from mcu_demand_054 import resistance, VOUT

RECEPTACLE = "https://content.harwin.com/asset/d14aedc8-1eda-49e7-9bcb-88b15c63376f/DRG-00392-Technical-Drawing-Datasheet-M20-787-pdf.pdf"
RECEPTACLE_HASH = "f0356cb72ac5dc25f6c59e058efb31b740ac9c4b716b92c1c9209dea26a0574e"


def stack(*, legacy=False):
    # Values in micrometres from M20-876 issue 22 and M20-787 issue 10.
    # 876 note 3 defaults to ±0.15. 787 X.XX defaults to ±0.10.
    tip = (5800 - 200, 5800 + 200)
    base = (1270 - 200 + 2540 - 150, 1270 + 200 + 2540 + 150)
    # The lower witness of the 1.27 dimension ends on the SMT tail
    # centreline. Nominal product height is 5800+2540+1270+640/2.
    # TYP is not an explicit tolerance. Apply note 3 as a sensitivity.
    if not legacy:
        base = base[0] + (640 - 150) // 2, base[1] + (640 + 150) // 2
    depth = (3660 - 100, 3660 + 100)
    socket = (7500 - 250, 7500 + 250)
    low = base[1] + socket[1]
    high = base[0] + tip[0] + socket[0] - depth[1]
    return dict(
        **(
            {}
            if legacy
            else dict(
                nominal_total_um=5800 + 2540 + 1270 + 640 // 2,
                heel_half_um=[245, 395],
                condition="M20-876 issue 22 centreline datum. 0.64 TYP screened at +/-0.15 mm. Actual solder gap, wipe and tolerance unspecified.",
                height_source="https://www.harwin.com/products/M20-8760242",
                guaranteed=False,
            )
        ),
        face_height_um=list(base),
        plug_free_um=list(tip),
        contact_depth_um=list(depth),
        socket_height_um=list(socket),
        flush_tip_beyond_point_min_um=tip[0] - depth[1],
        flush_tip_to_remote_pcb_min_um=socket[0] - tip[1],
        full_seat_stack_um=[base[0] + socket[0], low],
        fixed_spacing_no_interference_min_um=low,
        fixed_spacing_reach_exclusive_max_um=high,
        simultaneous_axial_budget_um=high - low,
        scope="Front entry. Geometry only before solder, alignment, flex, component tolerances outside drawings and required wipe. Not an insertion or reliability guarantee.",
    )


def turn(x, y, degrees):
    need(degrees in (0, 90, 180, 270), "ROT")
    return ((x, y), (-y, x), (-x, -y), (y, -x))[degrees // 90]


def aligned(p):
    rows = PARTS[p["mpn"]] // 2
    return [
        (2540 * i - 1270 * (rows - 1), sign * 1270)
        for i, sign in product(range(rows), (1, -1))
    ]


def geometry(p, parts, assembly, ports, board, *, legacy=False):
    ref = p["id"]
    n = PARTS[p["mpn"]]
    a = assembly["ratings"][ref]
    r = limits(p["mpn"])
    mate = r["mate_candidate"]
    params = a["parameters"]
    need(
        a["mpn"] == p["mpn"]
        and a["source"] == DRAWING
        and params["mate_candidate"] == mate
        and params["mate_page"] == r["mate_page"]
        and params["mate_candidate"].endswith("42")
        and params["keyed"] is False
        and params["mating_pitch_um"] == params["mating_row_pitch_um"] == 2540
        and params["positions_per_row"] == n // 2
        and params["rows"] == 2
        and not p["bottom"],
        "MATE",
    )
    for key in (
        "per_contact_a_max",
        "ta_c",
        "conditioned_mohm_max",
        "initial_mohm_max",
        "insulation_mohm_min",
        "simultaneous_current_verified",
        "verified_array_current_a",
        "verified_temperature_rise_k",
    ):
        need(
            a["limits"][key] == r[key] and type(a["limits"][key]) is type(r[key]),
            "RATINGS",
        )
    need(
        assembly["sources"]["drawing"]["sha256"] == r["drawing_sha256"]
        and assembly["sources"]["drawing"]["url"] == DRAWING
        and assembly["sources"]["spec"]["sha256"] == r["spec_sha256"]
        and assembly["sources"]["spec"]["url"] == SPEC,
        "PROVENANCE",
    )
    at = p["at"]
    posts = aligned(p)
    need([list(z) for z in posts] == params["mating_post_centers_um"], "POST_CENTRES")
    need(
        len(assembly["mating"][ref]) == len(posts) == len(p["package"]["sites"]),
        "PINCOUNT",
    )
    for i, (post, row, site) in enumerate(
        zip(posts, assembly["mating"][ref], p["package"]["sites"], strict=True), 1
    ):
        label = str(i)

        def absolute(u):
            return [v + w for v, w in zip(at, turn(*u, p["rot"]), strict=True)]

        need(
            row["pin"] == site[0] == label
            and row["name"] == site[1] == "P" + label
            and row["net"] == p["bind"].get(label) == ports[ref + "." + label]
            and row["role"] == site[2]
            and row["post_um"] == absolute(post)
            and row["pad_um"] == absolute(site[3]),
            "MATING_MAP",
        )
    # Include socket SMT tails as a full-height conservative AABB.
    width = (2540 * n // 2 + 200 + 300, 6500 + 250)
    envelope = tuple(abs(z) for z in turn(*width, p["rot"]))
    edge = min(
        min(v, h - v) - s / 2 for v, h, s in zip(at, board, envelope, strict=True)
    )
    gaps = {}
    for name, part in parts.items():
        if (
            name == ref
            or part["bottom"]
            or part["package"]["height"] < stack(legacy=legacy)["face_height_um"][0]
        ):
            continue
        size = part["package"]["body"]
        if part["mpn"] in PARTS:
            size = [
                max(size[0], 2540 * PARTS[part["mpn"]] // 2 + 500),
                max(size[1], 6750),
            ]
        span = turn(*size, part["rot"])
        gaps[name] = hypot(
            *(
                max(0, abs(a - b) - (c + abs(d)) / 2)
                for a, b, c, d in zip(at, part["at"], envelope, span, strict=True)
            )
        )
    nearest = min(gaps, key=gaps.get) if gaps else None
    return dict(
        plug=p["mpn"],
        mate=mate,
        front_entry=True,
        post_square_nominal_um=640,
        socket_envelope_um=list(envelope),
        edge_margin_um=edge,
        nearest=nearest,
        nearest_gap_um=gaps.get(nearest),
        nominal_clear=edge >= 0 and all(x > 0 for x in gaps.values()),
        insertion_n_max=n * 2,
        withdrawal_n_min=round(n * 0.3, 6),
        note="Ideal centered counterpart, maximum drawn body and tail width. Board envelope and SMT joint force tolerance not established.",
    )


def misplug(source, target):
    # Same-size openings only. Angle is measured from the intended orientation
    # of a correctly wired, face-to-face harness after matching pin 1.
    centers = aligned(target)
    wrong = []
    for theta in (0, 90, 180, 270):
        loc = turn(*aligned(source)[0], theta)
        if theta and loc not in centers:
            continue
        if not theta and source["id"] == target["id"]:
            continue
        ordinal = str(1 + centers.index(loc))
        wrong.append(
            dict(
                relative_deg=theta,
                pin=target["id"] + "." + ordinal,
                vin_would_meet=target["bind"].get(ordinal),
            )
        )
    return wrong


def rigid_option(power, heads):
    # A harness plate spanning two different array sizes has fewer possible
    # complete alignments. Check the nominal rigid transforms, not partial entry.
    candidates = []
    for anchor in heads.values():
        if PARTS[anchor["mpn"]] != 6 or PARTS[power["mpn"]] != 4:
            continue
        delta = [a - b for a, b in zip(power["at"], anchor["at"], strict=True)]
        errors = []
        for a, b in product(heads.values(), repeat=2):
            if PARTS[a["mpn"]] != 6 or PARTS[b["mpn"]] != 4:
                continue
            # A fully seated 2 x 3 rectangular array only admits a half-turn.
            for choice in (0, 180):
                theta = (a["rot"] - anchor["rot"] + choice) % 360
                if not theta and a == anchor and b == power:
                    continue
                projected = [
                    v + w for v, w in zip(a["at"], turn(*delta, theta), strict=True)
                ]
                err = hypot(*(q - z for q, z in zip(projected, b["at"], strict=True)))
                errors.append((err, a["id"], b["id"], theta))
        worst = min(errors)
        candidates.append(
            dict(
                anchor=anchor["id"],
                supply=power["id"],
                center_delta_um=delta,
                alternative_transforms=len(errors),
                nearest_misalignment_um=worst[0],
                alternative_anchor=worst[1],
                alternative_supply=worst[2],
                angle_deg=worst[3],
                insertion_n_max=20,
                withdrawal_n_min=3,
                scope="Proposed dual-socket rigid accessory, full nominal seating only. No key, no protection against partial entry or off-grid contact. No assembly changed.",
            )
        )
    return sorted(candidates, key=lambda x: -x["nearest_misalignment_um"])


def contact_screen(source):
    p = source["supply_audit"]
    ref = source["headers"]["supply"]["id"]
    sample = power_contact(source["physical"]["cases"], ref)
    need(p["cases"] == source["physical"]["cases"], "CURRENT_SOURCE")
    margin_mv = 1000 * min(p["source_v"][0] - VOUT[0], VOUT[1] - p["source_v"][1])
    need(margin_mv > 0, "BUDGET")
    i, o = sample["vin_a"], sample["external_a"]
    # C00120 does not specify all loaded contacts vs ambient. 60 mΩ is
    # a sensitivity that conservatively charges 30 mΩ to each half.
    scenarios = []
    hot = source["source"]["ambient_c"][1] + source["source"]["max_rise_c"]
    for r in (20, 30, 60):
        t = per_case(i, o, r)
        relaxed = r * (i * i + o * o + 2 * (i + o) ** 2)
        t.update(
            assumed_path_mohm=r,
            broad_heat_mw=relaxed,
            required_hotspot_k_per_w_max_if_preheated=(105 - hot) * 1000 / relaxed,
            assumed_local_preheat_c=hot,
            paired_remaining_mv=margin_mv - t["external_pair_mv"],
            broad_remaining_mv=margin_mv - t["relaxed_external_pair_mv"],
            broad_extra_loop_ohm_if_ideal_copper=(
                margin_mv - t["relaxed_external_pair_mv"]
            )
            / (1000 * o),
        )
        scenarios.append(t)
    return dict(
        ref=ref,
        pressure_case=sample["sample"],
        input_a=i,
        external_a=o,
        scenarios=scenarios,
        precontact_budget_mv=margin_mv,
        scope="Optional downstream voltage budget. Excludes PCB loss and any cable beyond these contacts. Assumes valid regulation and no other return current. Not an actual maximum.",
    )


def passive_bus(d, ports):
    q = d["schematic"]
    matched = [
        i for i in d["mux"]["selected"] if set(i["assignments"]) == {"SCL", "SDA"}
    ]
    need(len(matched) == 1, "BUS")
    item = matched[0]
    rail = VOUT[1]
    need(
        d["timing"]["conditions"]["design_key"] == d["key"]
        and d["timing"]["conditions"]["bus_pf"] > 0
        and d["timing"]["bus"]["nominal_hz"] > 0,
        "BUS_CONDITIONS",
    )
    results = {}
    for signal, assignment in item["assignments"].items():
        net = assignment["net"]
        pad = item["header"] + "." + str(assignment["header_pin"])
        chip = d["mux"]["controller"] + "." + str(assignment["pad"])
        others = set(q["nets"][net]) - {pad, chip}
        need(
            ports[pad] == ports[chip] == net
            and assignment["role"] == "open_drain"
            and len(others) == 1,
            "OD",
        )
        pin = others.pop()
        ref, ordinal = pin.split(".")
        need(ordinal == "2" and ports[ref + ".1"] == "VCC", "PULL")
        low, _ = resistance(q["bom"][ref])
        results[signal] = dict(pull=ref, low_ohm=low, steady_ma=1000 * rail / low)
    total = sum(v["steady_ma"] for v in results.values())
    # In a sink-only network, mean dissipation across all contacts cannot
    # exceed power supplied by the two resistors over a periodic steady state.
    # The resistor-limited source bound covers capacitive recharge too.
    return dict(
        ref=item["header"],
        signals=results,
        single_ground_ma=total,
        static_heat_mw_at_30mohm=30e-6
        * (total**2 + sum(z["steady_ma"] ** 2 for z in results.values())),
        source_power_mw=rail * total,
        # At a passive load node v, v*(V-v)/R <= V^2/(4R). Stored energy
        # cancels in a full period. This bounds aggregate dissipation in
        # everything downstream of both resistors even if edge shapes vary.
        passive_post_pull_mean_power_mw=rail * total / 4,
        bus_pf=d["timing"]["conditions"]["bus_pf"],
        target_hz=d["timing"]["bus"]["nominal_hz"],
        peak_discharge_ma=None,
        scope="Static low with both sinks off-board, only local pulls. Passive periodic charging with no other sources, no negative potentials and one return. No peak current or simultaneous cable guarantee.",
    )


def study(d, *, legacy=False):
    q = d["schematic"]
    ports = {pad: n for n, g in q["nets"].items() for pad in g}
    ports.update(dict.fromkeys(q["nc"]))
    need(len(ports) == sum(map(len, q["nets"].values())) + len(q["nc"]), "TERMINAL")
    signal_only(d)
    parts = {p["id"]: p for p in d["board"]["parts"]}
    heads = {ref: p for ref, p in parts.items() if p["mpn"] in PARTS}
    need(
        set(heads)
        == set(d["header_design"]["ratings"])
        == set(d["header_design"]["mating"])
        and set(heads) == {h["id"] for h in d["headers"].values()}
        and all(q["bom"][ref] == p["mpn"] for ref, p in heads.items()),
        "CONNECTORS",
    )
    fit = {
        ref: geometry(
            p, parts, d["header_design"], ports, d["board"]["size"], legacy=legacy
        )
        for ref, p in heads.items()
    }
    power = heads[d["headers"]["supply"]["id"]]
    risks = [
        v
        for p in heads.values()
        if PARTS[p["mpn"]] == PARTS[power["mpn"]]
        for v in misplug(power, p)
    ]
    return dict(
        board=d["key"],
        stack=stack(legacy=legacy),
        fit=fit,
        wrong_vin_alignments=risks,
        optional_rigid_alignment=rigid_option(power, heads),
        power=contact_screen(d),
        passive_bus=passive_bus(d, ports),
        socket=dict(
            drawing=RECEPTACLE,
            source_sha256=RECEPTACLE_HASH,
            locator="M20-787XXXX issue 10, 01.08.2017, sheet 2. C00120 section 2.4.",
            proof_vac_1min=[500, 600],
            insulation_mohm_min=1000,
            note="Series and drawing dielectric proof levels differ. Neither is the rated working voltage.",
        ),
        qualified=False,
        measured=False,
        unresolved=[
            "mating tolerance stack, pin chamfer and wipe",
            "assembly retention and alignment",
            "external interface loads, pulse current and ground differences",
            "array current derating and installed thermal rise",
            "keying and incorrect plug orientation",
        ],
    )


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--out", type=Path)
    arg = cli.parse_args()
    raw = arg.source.read_bytes()
    result = study(json.loads(raw))
    result["source_sha256"] = sha256(raw).hexdigest()
    body = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    if arg.out:
        arg.out.write_text(body + "\n", encoding="utf8")
    else:
        print(body)
