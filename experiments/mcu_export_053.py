"""Conditional DS9826 T54 static-high heat allocation, separate from the original stress."""

from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from math import dist, isclose, pi
from pathlib import Path


ST = "b01391f094699aeb6a4d952b587c06d13a81a0d300161342efa0534f6695ef08"
TAG = "io_hse_32_stress"
BASIS = (
    "CMOS_high_export sensitivity. DS9826 Rev 6 T54, 8 mA per source with VDDIOx >= 2.7 V. "
    "Retain mixed 32 MHz bypass, HSE startup and connector current pressure. "
    "Only the high-side conduction bound stays at the power pad. Signal copper at 125 C "
    "is booked at its MCU signal pad. Off-board power leaves the heat model. "
    "Separate upper voltage envelopes, no dynamic, startup or package guarantee."
)


def need(ok, why):
    if not ok:
        raise ValueError(why)


def same(a, b, why):
    need(isclose(a, b, abs_tol=1e-12, rel_tol=1e-11), why)


def one(seq):
    (x,) = seq
    return x


def digest(value):
    return sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()


def land(board, point, net):
    ref, pad = point.split(".")
    comp = one(x for x in board["parts"] if x["id"] == ref)
    pkg = comp["package"]
    need(
        comp["bind"][pad] == net
        and not comp["bottom"]
        and comp["rot"] in (0, 90, 180, 270),
        "pad binding",
    )
    _, _, _, (x, y), key = one(i for i in pkg["sites"] if i[0] == pad)
    for _ in range(comp["rot"] // 90):
        x, y = -y, x
    px, py = comp["at"]
    return (x + px, y + py), pkg["lands"][key].get("pth_um")


def wire(q, port):
    """Check a simple series path from a top MCU to its actual header land."""
    b = q["board"]
    name = port["net"]
    route = one(x for x in q["routes"] if x["net"] == name)
    speed = b["rules"]["width_um"].get(name, b["line"])
    widths = route.get("width_um", {})
    need(set(widths) <= {str(i) for i in range(len(route["lines"]))}, "unknown segment")
    layers = b["copper"]
    n = len(layers)
    height = sum(layers) + sum(b["dielectric"])
    pos, pth = land(b, port["pin"], name)
    end, barrel = land(b, port["header"], name)
    from mcu_smt_055 import MATCH, check_part

    connector = one(p for p in b["parts"] if p["id"] == port["header"].split(".")[0])
    if connector["mpn"] in MATCH:
        check_part(connector)
        need(barrel is None, "unexpected contact barrel")
    else:
        need(bool(barrel), "unknown surface terminal")
    need(not pth and height > 0, "terminal type")
    graph = {}

    def edge(a, z):
        need(a != z and z not in graph.get(a, set()), "overlapping segment")
        graph.setdefault(a, set()).add(z)
        graph.setdefault(z, set()).add(a)

    def wall(tool, finished, plate):
        need(
            tool - finished == 2 * plate and plate > 0 and finished > 0,
            "barrel geometry",
        )
        return 4 * height / (pi * (tool**2 - finished**2))

    line = via = length = 0.0
    for i, (x, y, layer) in enumerate(route["lines"]):
        width = widths.get(str(i), speed)
        need(1 <= layer <= n and width > 0 and layers[layer - 1] > 0, "track section")
        length += dist(x, y)
        line += dist(x, y) / (width * layers[layer - 1])
        edge((*x, layer), (*y, layer))
    for v in route["vias"]:
        need(
            v["first"] == 1 and v["last"] == n and not v.get("backdrill"), "through via"
        )
        via += wall(v["tool"], v["finished"], v["plate"])
        edge((*v["at"], 1), (*v["at"], n))
    start = (*pos, 1)
    stop = one(pt for pt in graph if pt[:2] == end)
    need(stop[2] == 1 or (barrel and stop[2] == n), "unreachable mounting face")
    need(
        start in graph
        and start != stop
        and all(
            len(edges) == (1 if k in (start, stop) else 2) for k, edges in graph.items()
        ),
        "not a two-port series chain",
    )
    seen = set()
    current = start
    while current != stop:
        seen.add(current)
        current = one(graph[current] - seen)
    need(len(seen) + 1 == len(graph), "disconnected segments")
    rho = 0.01724 * (1 + 0.00393 * (125 - 20))  # ohm um, engineering copper model
    # Only drilled contact lands have plated barrel resistance. Retain the
    # historical full-barrel stress for PTH, including same-face arrivals.
    pth = wall(*barrel) if barrel else 0.0
    return dict(
        length_um=length,
        line_ohm=line * rho,
        via_ohm=via * rho,
        pth_ohm=pth * rho,
        hot_series_ohm=(line + via + pth) * rho,
    )


def allocation(q, ports):
    c = q["conditions"]
    loads = c["loads"]
    watts = dict(c["watts"])
    pairs = set()
    rows = []
    for port in ports:
        pad = port["feed_sample"]
        pin = port["pin"]
        ret = port["return"]
        need(pin not in watts and (pad, ret) not in pairs, "duplicate IO heat or load")
        pairs.add((pad, ret))
        need(ret.split(".")[0] == port["header"].split(".")[0], "load return")
        load = one(x for x in loads if x["sink"] == [pad, ret])
        current = load["amps"]
        same(current, 0.008, "test IO current")
        need(load["voltage_v"] >= 2.7, "IO voltage")
        geometry = wire(q, port)
        booked = 3.3 * 1.015 * current
        driver = current * 0.4
        signal = current**2 * geometry["hot_series_ohm"]
        exported = booked - driver - signal
        need(exported > 0 and watts[pad] >= booked, "inconsistent IO pressure")
        watts[pad] -= booked - driver
        watts[pin] = signal
        rows.append(
            dict(
                net=port["net"],
                io=pin,
                supply=pad,
                return_pin=ret,
                source_w=booked,
                conduction_w=driver,
                trace_w=signal,
                off_board_w=exported,
                geometry=geometry,
            )
        )
    need(
        len(rows) == 3 and len({x["net"] for x in rows}) == 3,
        "expected independent output paths",
    )
    total = sum(c["watts"].values())
    after = sum(watts.values())
    out = sum(x["off_board_w"] for x in rows)
    same(total, after + out, "heat attribution")
    return watts, dict(
        original_pad_w=total,
        trial_pad_w=after,
        off_board_w=out,
        signal_w=sum(x["trace_w"] for x in rows),
        conduction_w=sum(x["conduction_w"] for x in rows),
        paths=rows,
    )


def generate(source, design, h=7, pitch=200, refine=1):
    need(
        all(source[k] == design[k] for k in ("key", "routes", "board", "schematic")),
        "source/design drift",
    )
    p = source["supply_audit"]
    card = p["source"]["controller"]
    g = p["supply_groups"]
    m = g["controller"]
    need(
        card["source_sha256"] == ST
        and card["io_source_test_ma"] == 8
        and source["schematic"]["bom"][m] == card["mpn"] == "STM32F072C8T6",
        "controller proof",
    )
    rows = one(x for x in p["cases"] if x["id"] == TAG)
    need(
        rows == one(x for x in source["physical"]["cases"] if x["id"] == TAG),
        "different stress",
    )
    cond = deepcopy(rows["conditions"])
    need(
        cond["max_rise_c"] == 30
        and cond["ambient_c"] == 45
        and cond["heat_model"] == "slices"
        and TAG in cond["basis"]
        and TAG != p["case_envelope"]["id"],
        "original pressure",
    )
    need(
        h > 0 and pitch > 0 and refine in (1, 2, 4, 5, 8) and pitch % refine == 0,
        "mesh",
    )
    cond.update(h_w_m2k=h, pitch_um=pitch, plane_refinement=refine)
    base = dict(
        op="rail_audit",
        board=deepcopy(source["board"]),
        routes=deepcopy(source["routes"]),
        conditions=cond,
    )
    need(
        digest(base["routes"]) == source["timing"]["routes_sha256"], "routing identity"
    )
    ports = deepcopy(g["outputs"])
    need(
        Counter(x["signal"] for x in ports) == {"TX": 2, "SWDIO": 1},
        "CMOS source roles",
    )
    nets = source["schematic"]["nets"]
    for port in ports:
        need(
            sorted(nets[port["net"]]) == sorted([port["pin"], port["header"]])
            and port["pin"].startswith(m + ".")
            and port["return"] in nets["GND"]
            and port["feed_sample"] in nets["VCC"],
            "interface binding",
        )
        io2 = int(port["pin"].split(".")[1]) in card["io2_pads"]
        bank = "VDDIO2" if io2 else "VDD_1"
        need(port["feed_sample"] == g["pairs"][bank][0], "IO bank")
    core = Counter()
    for load in cond["loads"]:
        a = load["sink"][0]
        if a.startswith(m + "."):
            core[a] += load["amps"]
    same(sum(core.values()) * 1e3, rows["core_ma"], "core pressure")
    for feed, current in core.items():
        same(cond["watts"][feed], current * 3.3 * 1.015, "original MCU heat")
    watts, book = allocation(base, ports)
    trial = deepcopy(base)
    trial["conditions"].update(watts=watts, basis=BASIS)
    evidence = dict(
        board=source["key"],
        routes_sha256=digest(base["routes"]),
        original_sha256=digest(base),
        trial_sha256=digest(trial),
        controller_sha256=ST,
        ports=ports,
        account=book,
        source="https://www.st.com/resource/en/datasheet/stm32f072c8.pdf#page=81",
        pressure=TAG,
        measured=False,
        qualified=False,
        actual_load_known=False,
        scope="Static CMOS-high term only, not total supply closure. Voltages and losses are separate "
        "pressure envelopes. Full nominal via and header barrels, no solder or package. "
        "Rail and ground copper remain in rail_audit. The accounting remainder is referenced "
        "to the original high-power envelope and does not establish the receiver's actual power.",
    )
    verify(base, trial, evidence)
    return base, trial, evidence


def verify(old, trial, evidence):
    new_w, book = allocation(old, evidence["ports"])
    expected = deepcopy(old)
    expected["conditions"].update(watts=new_w, basis=BASIS)
    need(trial == expected and book == evidence["account"], "heat allocation mismatch")
    need(
        evidence["routes_sha256"] == digest(old["routes"])
        and evidence["original_sha256"] == digest(old)
        and evidence["trial_sha256"] == digest(trial),
        "request digest",
    )
    return True


def main():
    parser = ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--design", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--h", type=float, default=7)
    parser.add_argument("--pitch", type=int, default=200)
    parser.add_argument("--refine", type=int, default=1)
    a = parser.parse_args()
    data = generate(
        json.loads(a.source.read_bytes()),
        json.loads(a.design.read_bytes()),
        a.h,
        a.pitch,
        a.refine,
    )
    a.out.mkdir(parents=True)
    for name, value in zip(("old", "trial", "evidence"), data, strict=True):
        (a.out / (name + ".json")).write_text(
            json.dumps(value, allow_nan=False, ensure_ascii=False), encoding="utf8"
        )
    print(json.dumps(data[-1]["account"]))


if __name__ == "__main__":
    main()
