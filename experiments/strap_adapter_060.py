"""Power-off debug adapter compatibility for a matched six-contact pair.
Logical socket slots are numbered from the interposer side, not cable colors.
"""

from copy import deepcopy
from itertools import permutations


def need(condition, reason):
    if not condition:
        raise ValueError("E_PASSIVE_ADAPTER_" + reason)


def decode(v):
    top = v["topology"]
    hdr = top["header"]
    need(top["mode"] in ("series", "direct"), "TYPE")
    rst = "NRST_SW" if top["mode"] == "series" else "NRST"
    signals = ["VCC", "GND", "DEBUG_SWDIO", "DEBUG_SWCLK", rst, "BOOT0_SW"]
    need(top["contacts"] == signals, "FUNCTIONS")
    ports = v["mating"]
    request = ports["remote_proposal"]
    need(
        request["candidate"] == "M20-7870342" and not ports["adapter_installed"],
        "CANDIDATE",
    )
    pads = {p["id"]: p for p in ports["plug_pins"]}
    slots = request["pins"]
    need(
        len(slots) == len(pads) == 6
        and [s["socket_slot"] for s in slots] == list(range(1, 7)),
        "SLOTS",
    )
    need(len({tuple(s["socket_post_um"]) for s in slots}) == 6, "REPEATED")
    order = [5, 6, 3, 4, 1, 2]
    assignment = {}
    datum = set()
    for idx, actual in zip(order, slots, strict=True):
        ref = hdr + "." + str(idx)
        need(
            ref == actual["plug_pin"]
            and actual["net"] == pads[ref]["net"] == signals[idx - 1],
            "MAP",
        )
        post = pads[ref]["post_um"]
        face = actual["socket_post_um"]
        need(post[1] == face[1], "FACE")
        datum.add(post[0] + face[0])
        assignment[signals[idx - 1]] = actual["socket_slot"]
    need(len(datum) == 1, "MIRROR")
    for i, pin in enumerate(slots):
        for j, other in enumerate(slots[:i]):
            a = pin["socket_post_um"]
            b = other["socket_post_um"]
            d = (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
            need(
                d == 2540**2 * ((i // 2 - j // 2) ** 2 + (i % 2 - j % 2) ** 2), "PITCH"
            )
    bridge = sorted([assignment["VCC"], assignment["BOOT0_SW"]])
    need(
        ports["optional_bridge_slots"] == bridge
        and not ports["direct_2540_cap_possible"],
        "BRIDGE",
    )
    roles = {s["net"]: s["remote_role"] for s in slots}
    need(
        roles
        == {
            "VCC": "sense_and_strap_source",
            "GND": "return",
            "DEBUG_SWDIO": "bidirectional",
            "DEBUG_SWCLK": "drive",
            rst: "release_or_sink",
            "BOOT0_SW": "open_or_bridge_to_pin1_unpowered",
        },
        "ROLE",
    )
    return slots, assignment, bridge, rst


def evaluate(v, adapter):
    slots, expected, bridge, rst = decode(v)
    need(
        adapter["power_off_selection_only"] is True
        and adapter["drive_vref"] is False
        and adapter["reset_sink_only"] is True,
        "CONDITION",
    )
    need(
        len(adapter["wiring"]) == 6
        and set(adapter["wiring"]) == set(expected)
        and sorted(adapter["wiring"].values()) == list(range(1, 7)),
        "ONE_TO_ONE",
    )
    need(adapter["wiring"] == expected, "FUNCTION")
    need(sorted(adapter["link"]) == bridge, "WRONG_LINK")
    states = []
    for linked in (False, True):
        for held in (False, True):
            groups = {s["socket_slot"]: {s["net"]} for s in slots}

            def join(a, b):
                u = groups[a] | groups[b]
                groups[a] = groups[b] = u

            if linked:
                join(*bridge)
            if held:
                join(expected[rst], expected["GND"])

            def group(name):
                return groups[expected[name]]

            need(
                group("VCC") == ({"VCC", "BOOT0_SW"} if linked else {"VCC"}),
                "REFERENCE",
            )
            need(group("GND") == ({"GND", rst} if held else {"GND"}), "RETURN")
            need(
                all(group(net) == {net} for net in ("DEBUG_SWCLK", "DEBUG_SWDIO")),
                "SWD",
            )
            states.append(
                dict(
                    bridge=linked,
                    reset_sink=held,
                    debug_pins_independent=True,
                    reference_connected_to=sorted(group("VCC")),
                    return_request=sorted(group("GND")),
                    processor_in_reset_requested=held,
                )
            )
    return states


def check(v):
    slots, wires, bridge, rst = decode(v)
    adapter = dict(
        power_off_selection_only=True,
        drive_vref=False,
        reset_sink_only=True,
        wiring=wires,
        link=bridge,
    )
    states = evaluate(v, adapter)
    wrong = {}
    for name in ("live", "vref", "drive", "mislink", "reverse", "swapped"):
        a = deepcopy(adapter)
        if name == "live":
            a["power_off_selection_only"] = False
        elif name == "vref":
            a["drive_vref"] = True
        elif name == "drive":
            a["reset_sink_only"] = False
        elif name == "mislink":
            a["link"][1] = a["wiring"]["DEBUG_SWCLK"]
        elif name == "reverse":
            a["wiring"] = {k: 7 - i for k, i in a["wiring"].items()}
        elif name == "swapped":
            a["wiring"]["GND"], a["wiring"][rst] = a["wiring"][rst], a["wiring"]["GND"]
        try:
            evaluate(v, a)
        except ValueError as ex:
            wrong[name] = str(ex)
        else:
            raise AssertionError(name)
    accepted = rejected = 0
    for seq in permutations(wires.values()):
        a = dict(adapter, wiring=dict(zip(wires, seq, strict=True)))
        try:
            evaluate(v, a)
        except ValueError as ex:
            need(str(ex) == "E_PASSIVE_ADAPTER_FUNCTION", "REJECTION")
            rejected += 1
        else:
            accepted += 1
    need(accepted == 1, "PINMAP")
    return dict(
        board=v["board"],
        routes=v["route_sha"],
        mode=v["topology"]["mode"],
        adapter=adapter,
        states=states,
        rejected=wrong,
        rejected_slot_permutations=rejected,
        scope="Symbolic passive topology. The independent pins remain assigned during reset. No assurance of debug communication while reset is asserted. Neither boot memory choices nor nBOOT1 option state are inferred. No commercial cable fit, series impedance, timing or thermal qualification.",
        qualification="UNKNOWN",
        production=False,
        measured=False,
    )
