"""Independent routed ERC and declared-clock limits for a held x16 controller."""
from copy import deepcopy
from math import dist, isclose, nextafter
from pathlib import Path

from carrier_physical_061 import check, document, package
from contract_051 import FAIL, UNKNOWN, PASS, combine
import ddr_parts_039 as parts
from ddr_readback import binding, circuit_facts
from usb_review_046 import Paths, pin_xy


def copper(d, src):
    b = d["board"]
    logical = d["schematic"]
    nets = logical["nets"]
    solution = src["solution"]
    pins = {p["id"]: p for p in solution["pins"]}
    pos = pin_xy(b)
    owner = {p: n for n, group in nets.items() for p in group}
    check(all(logical[k] == src["schematic"][k] for k in ("bom", "nets", "nc"))
          and len(pins) == len(solution["pins"])
          and set(pins) == set(owner) | set(logical["nc"])
          and all(pos[k] == (*p["at"], p["l"]) and owner.get(k, "") == p["net"]
                  and ((k not in owner) == (p["role"] in ("unused", "nc")))
                  for k, p in pins.items()), "E_PIN_GROUP")
    drivers = {}
    for pin in pins.values():
        if pin["role"] in ("source", "output"):
            name = pin["net"]
            check(name not in drivers, "E_DRIVER", name)
            drivers[name] = pin["id"]
    rails = {p["net"] for p in pins.values() if p["role"] == "source"}
    references = set(solution["diagnostic"]["domains"]["references"])
    check(rails | references == set(b["probes"]) == {v["net"] for v in d["contacts"]}
          and all(p["net"] in rails | references for p in pins.values()
                  if p["role"] in ("power", "ground")), "E_SUPPLY")
    check(not any(v.get("nfp") for r in d["routes"] for v in r["vias"]), "E_NFP")
    graphs = {r["net"]: Paths(b, r, {p: pos[p] for p in nets[r["net"]]}) for r in d["routes"]}
    check(graphs.keys() == nets.keys() and len(graphs) == len(d["routes"]), "E_ROUTE_SET")
    exits = {}
    for net, graph in graphs.items():
        if net in b["planes"].values():
            exits[net] = {p: graph.exit(p) for p in nets[net]}
            check(None not in exits[net].values(), "E_PLANE_ACCESS", net)
        else:
            reached = graph.shortest(nets[net][0])
            check(all(pos[p] in reached for p in nets[net]), "E_TRACE", net)

    ground = b["ground"]
    check(src["bypass"] == d["bypass"] and ground in exits, "E_BYPASS_SOURCE")
    rows = {}
    for row in d["bypass"]:
        ref, pad, target, net = row["part"], row["part"] + ".1", row["source"], row["rail"]
        back = ref + ".2"
        check(ref not in rows and owner[pad] == owner[target] == net and owner[back] == ground
              and pins[target]["name"] == row["supply"] and pins[target]["role"] in ("source", "power"),
              "E_BYPASS_TARGET", ref)
        path = graphs[net].shortest(pad).get(pos[target])
        check(path is not None or net in exits, "E_BYPASS_PATH", pad)
        rows[ref] = dict(
            target=target, net=net, center_um=dist(pos[pad][:2], pos[target][:2]),
            trace_um=None if path is None else path[0],
            pad_plane_um=exits.get(net, {}).get(pad), target_plane_um=exits.get(net, {}).get(target),
            first_ground_plane_um=exits[ground][back],
        )
    return dict(status=PASS, rows=rows, sources={k: drivers[k] for k in sorted(rails)},
                plane_access={n: len(v) for n, v in exits.items()}, nets=len(graphs),
                scope="Bypass pins and routed paths to source pads or first plane. "
                      "CAM checks plane continuity separately. No loop inductance or ripple claim.")


def demand(mpn, cards):
    fixed = {
        parts.MPU: ["simultaneous currents and heat", "pin modes and power sequence"],
        parts.MEM: ["IDD, case temperature and refresh", "VREF, ODT and timing corners"],
        parts.OSC: ["jitter and startup", "actual output load"],
        parts.PMIC: ["switching mode and rail loading", "dropout, sequencing and heat"],
    }
    if mpn in fixed:
        return fixed[mpn]
    if cards[mpn].get("source_sha256") == parts.PDF[parts.OSC]:
        return fixed[parts.OSC] + ["custom order confirmation and lifetime drift"]
    choices = {
        "c_f": ["voltage and ripple", "effective capacitance over bias, temperature and age"],
        "r_ohm": ["voltage and pulse power", "thermal derating"],
        "l_h": ["saturation and RMS current", "core and winding temperature"],
        "output_v": ["dropout and available current", "stability and thermal margin"],
        "pitch_um": ["contact current and mating conditions"],
    }
    (answer,) = [v for k, v in choices.items() if k in cards[mpn]["parameters"]]
    return answer


def timing(src, book, clock):
    cfg = src["conditions"]["ddr"]
    c = cfg["clock_sensitivity"]
    w = clock["proportional_clock_assumption"]
    grades = book["interfaces"]
    ratio = grades["mpu"]["limits"]["ddr_clock_hz"]
    lo, hi = grades["ddr"]["limits"]["tck_cl6_cwl5_ns"]
    osc = src["conditions"]["oscillator"]
    spec = parts.oscillator(book)
    stop = ratio * spec["frequency_hz"] / 24_000_000 * (1 + w["ppm"] / 1e6)
    check(osc["mpn"] == grades["clock"]["mpn"] and osc["frequency_hz"] == spec["frequency_hz"]
          and (osc["mpn"] == parts.OSC or (c["reference_hz"] == 24_000_000
               and isclose(c["min_hz"], 1e9 / w["longest_ns"], rel_tol=1e-12))),
          "E_TIMING_OSCILLATOR")
    check((cfg["cl"], cfg["cwl"]) == (clock["cl"], clock["cwl"])
          and cfg["nominal_tck_ns"] == clock["cycle_ns"]
          and isclose(c["max_hz"], stop, rel_tol=1e-12)
          and isclose(c["min_tck_ns"], w["shortest_ns"], rel_tol=1e-12)
          and src["conditions"]["oscillator"]["stability_ppm"] == w["ppm"]
          and c["max_grade_exceeded"] is (stop > ratio)
          and c["cl6_window_met"] is (lo <= w["shortest_ns"] and w["longest_ns"] < hi),
          "E_TIMING_CONDITION")
    # Upper endpoint is exclusive. Preserve a distinct violation at equality.
    margins = dict(mpu_frequency_hz=ratio-stop, memory_period_ps=(w["shortest_ns"]-lo)*1000,
                   memory_upper_open_ps=(nextafter(hi, 0)-w["longest_ns"])*1000)
    return margins


def negatives(d, src, review, receipt, book, clock):
    from general_fab_061 import mutation

    bad = {}

    def case(label, code, change):
        obj = deepcopy(d)
        change(obj)
        mutation(label, code, lambda: copper(obj, src), bad)

    case("missing_component", "E_BYPASS_SOURCE", lambda r: r["bypass"].pop())
    case("no_route", "E_ROUTE_SET", lambda r: r["routes"].pop())
    case("return_cut", "E_PLANE_ACCESS",
         lambda r: next(x for x in r["routes"] if x["net"] == r["board"]["ground"])["vias"].clear())
    case("supply_cut", "E_TRACE",
         lambda r: next(x for x in r["routes"] if x["net"] == next(
             row["rail"] for row in r["bypass"] if row["rail"] not in d["board"]["planes"].values()
         ))["lines"].clear())
    mixed = deepcopy(d["bypass"])
    mixed[1] = mixed[0]
    mutation("duplicate", "E_BYPASS_TARGET", lambda: copper(dict(d, bypass=mixed),
                                                           dict(src, bypass=mixed)), bad)
    changed = deepcopy(src)
    drift = changed["conditions"]["ddr"]["clock_sensitivity"]
    drift["max_grade_exceeded"] = not drift["max_grade_exceeded"]
    mutation("nominal_only", "E_TIMING_CONDITION", lambda: timing(changed, book, clock), bad)
    if book["interfaces"]["clock"]["mpn"] != parts.OSC:
        wrong_clock = deepcopy(src)
        wrong_clock["conditions"]["oscillator"]["frequency_hz"] += 1
        mutation("unbound_frequency", "E_TIMING_OSCILLATOR",
                 lambda: timing(wrong_clock, book, clock), bad)
    mutation("release", "E_MEMORY_SOURCE",
             lambda: binding(d, src, review, dict(receipt, engineering_hold=False)), bad)
    wrong = deepcopy(review)
    wrong["candidate"]["added"][0]["added_um"] += 1
    mutation("shortened_probe", "E_PROBE_PATH", lambda: binding(d, src, wrong, receipt), bad)
    skew = deepcopy(review)
    skew["bus"]["pairs"]["routes_sha256"] = "0"*64
    mutation("unbound_link", "E_MEMORY_SIGNALS", lambda: binding(d, src, skew, receipt), bad)
    return bad


def audit(pkg, mutate=True, root=Path(".")):
    from peer_061 import operating_row

    d, src, receipt, ids = package(pkg)
    review = document(pkg / "review.json")
    binding(d, src, review, receipt)
    book, circuit, placement, clock, cards, _ = circuit_facts(root, src)
    result = copper(d, src)
    check(len(result["rows"]) == circuit["bypass"] and result["nets"] == circuit["nets"]
          and src["solution"]["erc"] is True, "E_COVERAGE")
    margins = timing(src, book, clock)
    components = {}
    missing, failed = [], []
    for ref, mpn in d["schematic"]["bom"].items():
        violations = [key for key, value in margins.items() if value < 0 and
                      ((key.startswith("mpu_") and mpn == parts.MPU)
                       or (key.startswith("memory_") and mpn == parts.MEM))]
        components[ref] = dict(mpn=mpn, requires=demand(mpn, cards), violations=violations,
                               status=FAIL if violations else UNKNOWN)
        (failed if violations else missing).append(ref)
    keys = dict(board=ids["board"], revision=ids["revision"], receipt=ids["receipt_sha256"],
                routes_sha256=ids["routes_sha256"])
    app = dict(status=combine(r["status"] for r in components.values()),
               binding=keys, components=components, missing=sorted(missing), failed=sorted(failed),
               scope="Application conflicts at the specified nominal ratio with clock tracking "
                     "the full oscillator tolerance. No jitter or measured clock.")
    checks = {
        "M03": ["simultaneous loads and startup peaks"],
        "M04": ["rail and return drops at temperature", "VREF error including pin currents"],
        "M05": ["airflow, loss and boundary conditions"],
        "M06": ["ODT, effective bypass and analog tolerances over life"],
        "M07": ["clock jitter, loads, package delays, eyes, training and calibrated stackup"],
        "M08": ["sequencing, reset, ROM straps and transient modes"],
    }
    operating = {k: operating_row(requires, {}, margins if k == "M07" else {})
                 for k, requires in checks.items()}
    rejected = negatives(d, src, review, receipt, book, clock) if mutate else {}
    check(package(pkg)[3] == ids, "E_CHANGED_PACKAGE")
    return dict(erc=True, status=PASS, application=app, operating=operating, m14=result,
                circuit=circuit, placement=placement, clock=clock, rejected=rejected,
                measured=False, qualified=False, production=False)
