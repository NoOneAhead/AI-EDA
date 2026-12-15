"""Multi-contact pressure probe. Fixed 75 C copper, not an adoption gate."""

if __package__:
    from .matrix import Reduced
    from .bank import System, bundle_set, need
    from .selection import blocked
    from .verify_cut import ordering, replay
    from .loss import all_nets
    from .extract import cases, binding, request, read, dump, sha, write
else:
    from matrix import Reduced
    from bank import System, bundle_set, need
    from selection import blocked
    from verify_cut import ordering, replay
    from loss import all_nets
    from extract import cases, binding, request, read, dump, sha, write
from pathlib import Path
from itertools import product
from collections import Counter, defaultdict
from math import hypot, ceil
from heapq import heappop, heappush
import sys


def build(src, t, row, book, answer):
    vin, ground, source, loads = binding(src, t, row, book)
    ports = {rail: o["ports"] for rail, o in t["power_banks"].items()}
    short = {
        vin: [v["input"] for v in ports.values()],
        ground: [v["ground"] for v in ports.values()],
    }
    short.update({k: [v["output"]] for k, v in ports.items()})
    flows = bundle_set(
        *source,
        ports,
        [
            dict(
                name=d["name"],
                rail=d["net"],
                amps=d["current_a"],
                feed=d["feed"],
                returns=d["returns"],
            )
            for d in loads
        ],
    )
    nets = {
        n: Reduced(answer["conductors"][n], pairs, t["schematic"]["nets"][n])
        for n, pairs in short.items()
    }
    return System(nets, flows), source, loads


def obs(*pairs):
    c = Counter()
    for a, b in pairs:
        c[a] += 1
        c[b] -= 1
    return dict(c)


def top_ground(access, net, ports):
    board = access["board"]
    pad = {p["id"]: p for p in board["parts"]}

    def point(k):
        owner, pin = k.split(".")
        part = pad[owner]
        [(_, _, _, (x, y), _)] = [z for z in part["package"]["sites"] if z[0] == pin]
        for i in range(part["rot"] // 90):
            x, y = -y, x
        return part["at"][0] + x, part["at"][1] + y

    [r] = [run for run in access["routes"] if run["net"] == net]
    edges = defaultdict(list)
    for a, b, layer in r["lines"]:
        if layer != 1:
            continue
        length = ceil(hypot(a[0] - b[0], a[1] - b[1]))
        edges[tuple(a)].append((tuple(b), length))
        edges[tuple(b)].append((tuple(a), length))
    x, y = map(point, ports)
    heap = [(0, x)]
    dist = {}
    while heap:
        d, k = heappop(heap)
        if k in dist:
            continue
        dist[k] = d
        for p, w in edges[k]:
            if p not in dist:
                heappush(heap, (d + w, p))
    return dict(
        pins=ports,
        top_path_um=dist.get(y),
        same_top_component=y in dist,
        required_review="direct local connection and board ground",
    )


def span(rows, key):
    least = min(rows, key=lambda r: r[key][0])
    most = max(rows, key=lambda r: r[key][1])
    return dict(
        low=least[key][0],
        high=most[key][1],
        low_pins=least["pins"],
        high_pins=most["pins"],
    )


def case(src, t, row, book, answer):
    system, (supply, ground), loads = build(src, t, row, book, answer)
    banks = t["power_banks"]
    audit = src["supply_audit"]
    vlow, vhigh = audit["input_connector_v"]
    omin, omax = audit["output_spec_v"]
    ground_net = system.owner[ground]
    reports = {}
    for name, stage in banks.items():
        ports = stage["ports"]
        limits = book["parts"][stage["mpn"]]["limits"]
        pin_current = {}
        for role in ["input", "ground", "output"]:
            for k in ports[role]:
                n = system.nets[system.owner[k]]
                pin_current[k] = [
                    1000 * float(x) for x in system.range(n.observe_current(k))
                ]
        out = []
        lo, hi = limits["output_v"]
        for d in loads:
            if d["net"] != name:
                continue
            for feed, ret, output, g in product(
                d["feed"], d["returns"], ports["output"], ports["ground"]
            ):
                # Positive increases actual load voltage. Reference is an independent
                # convex choice of output and ground pad under the conditional model.
                gain = obs((feed, output), (g, ret))
                r = system.limits(gain, omin - lo, omax - hi)
                r["pins"] = [feed, ret, output, g]
                r["load_v"] = [lo + r["zero"][0], hi + r["zero"][1]]
                out.append(r)
        inp = []
        for pin, g in product(ports["input"] + ports["enable"], ports["ground"]):
            c = obs((pin, supply), (ground, g))
            is_enable = pin in ports["enable"]
            lower = (
                limits["shdn_rise_max_v"]
                if is_enable
                else limits["tolerance_input_v"][0]
            )
            r = system.limits(c, lower - vlow, limits["tolerance_input_v"][1] - vhigh)
            r["pins"] = [pin, g]
            r["pin_v"] = [vlow + r["zero"][0], vhigh + r["zero"][1]]
            r["enable"] = is_enable
            inp.append(r)
        threshold = min(
            (r["supremum_a"] for r in out + inp if r.get("supremum_a") is not None),
            default=None,
        )
        if any(r["status"] == "INFEASIBLE_AT_ZERO_BIAS" for r in out + inp):
            threshold = None
        reports[name] = dict(
            pressure_only_ma=stage["pressure_only_ma"],
            operating_max_ma=stage["operating_max_ma"],
            ground_tie=top_ground(row["access"], ground_net, ports["ground"]),
            contact_injection_ma_at_zero_aux=pin_current,
            output_at_zero_aux=span(out, "load_v"),
            input_at_zero_aux=span([r for r in inp if not r["enable"]], "pin_v"),
            enable_at_zero_aux=span([r for r in inp if r["enable"]], "pin_v"),
            shared_per_stage_aux_allowance_supremum_a=threshold,
            aux_definition="B+S=total regulator auxiliary current, independent box per stage, not a rating or a load authorization",
            inputs=inp,
            outputs=out,
        )
    mcu = audit["supply_groups"]["pairs"]
    higher, lower = ordering(audit)
    rail = system.owner[higher]
    margin = []
    for key, (pin, ret) in mcu.items():
        if pin not in lower:
            continue
        coeff = obs((higher, pin))
        rows = list(system.extrema(coeff))
        low = max((r for r in rows if r[0] == -1), key=lambda r: r[1])
        flex = list(system.extrema(coeff, relaxed=True))
        margin.append(
            dict(
                higher=higher,
                lower=pin,
                cut=system.nets[rail].dominated(
                    banks[rail]["ports"]["output"], higher, pin
                ),
                fixed_total_uv=[
                    -1e6 * low[1],
                    1e6 * max(v[1] for v in rows if v[0] == 1),
                ],
                relaxed_uv=[
                    -1e6 * max(v[1] for v in flex if v[0] == -1),
                    1e6 * max(v[1] for v in flex if v[0] == 1),
                ],
                worst_pressure_witness=low[3],
            )
        )
    return dict(
        key=answer["board"],
        refinement=answer["plane_refinement"],
        conductors={n: v.evidence for n, v in system.nets.items()},
        pressure=reports,
        copper_loss_zero_aux=all_nets(system),
        vdduv=margin,
        qualified=False,
        status="CONDITIONAL_ONLY",
        unverified=[
            "B+S and SHDN current at actual VIN and loads",
            "new capacitor leakage and pressure distribution",
            "MCU operating ceiling, VBAT, external reference and return loading",
            "feedback reference within terminal hull, passive package and individual contact ratings",
            "temperature, mesh accuracy, package thermals, stability, startup and manufacturing",
        ],
    )


def batch(source, trials, lib, run):
    receipt = read(run / "receipt.json")
    need(
        sha(source) == receipt["source"] and sha(trials) == receipt["trials"],
        "receipt identity",
    )
    src, book, rows = cases(source, trials, lib, receipt.get("stage", "initial"))
    report = []
    for i, ((t, row), saved) in enumerate(zip(rows, receipt["cases"], strict=True)):
        if "blocked" in row:
            need(saved == blocked(i, row), "rejection drift")
            report.append(saved)
            continue
        if "stage" in receipt:
            need(
                saved["trial"] == row["trial"]
                and saved["route"] == row["review"]["routes_sha256"]
                and saved["previous"] == row.get("original_route"),
                "route drift",
            )
        p = run / str(i)
        req = p / "request.json"
        ans = p / "answer.json"
        need(
            saved["index"] == i
            and sha(req) == saved["request"]
            and sha(ans) == saved["answer"]
            and req.read_bytes()
            == dump(request(src, t, row, book, receipt["pitch_um"])),
            "case identity",
        )
        data = read(ans)
        need(
            data["ok"]
            and row["access"]["key"] == saved["key"] == data["board"]
            and data["copper_c"] == 75
            and data["pitch_um"] == receipt["pitch_um"]
            and data["plane_refinement"] in (4, 5),
            "extraction conditions",
        )
        details = case(src, t, row, book, data)
        if "final" in row:
            details["contact_cut"] = replay(
                src["supply_audit"], t, row, data, details["vdduv"]
            )
        write(p / "pressure.json", details)
        for name, r in details["pressure"].items():
            print(
                i,
                name,
                round(r["input_at_zero_aux"]["low"], 7),
                round(r["output_at_zero_aux"]["low"], 7),
                round(r["output_at_zero_aux"]["high"], 7),
                r["shared_per_stage_aux_allowance_supremum_a"],
                r["ground_tie"]["top_path_um"],
                flush=True,
            )
        print([(v["cut"], v["fixed_total_uv"]) for v in details["vdduv"]], flush=True)
        summary = {k: v for k, v in details.items() if k != "pressure"}
        summary["pressure"] = {
            k: {x: y for x, y in v.items() if x not in ("inputs", "outputs")}
            for k, v in details["pressure"].items()
        }
        summary["detail_sha256"] = sha(p / "pressure.json")
        report.append(summary)
    write(
        run / "summary.json",
        dict(receipt_sha256=sha(run / "receipt.json"), cases=report),
    )


if __name__ == "__main__":
    batch(*map(Path, sys.argv[1:]))
