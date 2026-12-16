"""Derive probe-side DC reference limits from the physical SWD interface and reviewed profiles."""

from argparse import ArgumentParser
from hashlib import sha256
from itertools import combinations
from pathlib import Path
import json
import math
import sys

BOOK = Path(__file__).with_name("swd_probes_057.json")
REVIEW = "83318974436f1169d98d41687eaf8bba39925b172a0bb95607d3a05a19f49c83"
SCHEMA = "AI-EDA.swd-vtref/1"


def need(ok, why):
    if not ok:
        raise ValueError(why)


def canonical(obj):
    return json.dumps(
        obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def digest(obj):
    return sha256(canonical(obj)).hexdigest()


def interval(x):
    need(
        len(x) == 2
        and all(type(t) in (int, float) and math.isfinite(t) for t in x)
        and x[0] <= x[1],
        "invalid interval",
    )
    return tuple(x)


def catalog():
    raw = BOOK.read_bytes().replace(b"\r\n", b"\n")
    need(sha256(raw).hexdigest() == REVIEW, "unreviewed probe library")
    return json.loads(raw)["profiles"]


def cover(probes, ambient, voltage):
    """Minimise number of accessories, then worst draw. Verify closed intervals without sampling."""
    lo, hi = interval(ambient)
    u, v = interval(voltage)
    need(0 < u, "invalid rail")
    usable = []
    for p in probes:
        a, b = interval(p["ambient_c"])
        x, y = interval(p["sense_v"])
        need(p["draw_strict_lt_ua"] > 0, "invalid current")
        if x <= u <= v <= y and max(a, lo) <= min(b, hi):
            usable.append(p)
    need(
        len(usable) <= 12 and len({p["model"] for p in usable}) == len(usable),
        "probe identities",
    )
    for size in range(1, len(usable) + 1):
        candidates = []
        for subset in combinations(usable, size):
            cursor = lo
            selected = []
            for p in sorted(subset, key=lambda v: (v["ambient_c"][0], v["model"])):
                a, b = interval(p["ambient_c"])
                if a > cursor:
                    break
                stop = min(hi, b)
                if stop < cursor or (stop == cursor and lo != hi):
                    continue
                selected.append(
                    dict(
                        probe=p["model"],
                        probe_ambient_c=[cursor, stop],
                        strict_lt_ua=p["draw_strict_lt_ua"],
                    )
                )
                cursor = stop
                if cursor == hi:
                    score = (
                        max(z["strict_lt_ua"] for z in selected),
                        tuple(z["probe"] for z in selected),
                    )
                    candidates.append((score, selected))
                    break
        if candidates:
            return min(candidates, key=lambda v: v[0])[1]
    return []


def identify(src):
    a = src["supply_audit"]
    from mcu_demand_054 import verify as demand

    # Reconstruct the application's actual cap, if any, from the pinned
    # supply book. A probe-side profile never upgrades that authority.
    ledger = demand(src)
    [mux] = [x for x in src["mux"]["selected"] if x["unit"] == "SWD"]
    header = mux["header"]
    mcu = src["mux"]["controller"]
    groups = a["supply_groups"]
    need(
        mcu == groups["controller"] and set(mux["assignments"]) == {"SWCLK", "SWDIO"},
        "controller",
    )
    [head] = [v for v in src["headers"].values() if v["id"] == header]
    partmap = {p["id"]: p for p in src["board"]["parts"]}
    connector = partmap[header]
    schematic = src["schematic"]
    need(
        len(partmap) == len(src["board"]["parts"])
        and {i: p["mpn"] for i, p in partmap.items()} == schematic["bom"],
        "BOM",
    )
    nets = schematic["nets"]
    net = {p: k for k, pins in nets.items() for p in pins}
    need(
        len(net) == sum(map(len, nets.values()))
        and not set(net) & set(schematic["nc"]),
        "net identity",
    )
    need(
        net
        == {
            owner + "." + pad: n
            for owner, part in partmap.items()
            for pad, n in part["bind"].items()
            if n
        },
        "physical copper binding",
    )
    contact = {header + "." + str(i): n for i, n in enumerate(head["pins"], 1)}
    need(
        contact == {header + "." + p: n for p, n in connector["bind"].items() if n},
        "header pinout",
    )
    ground = src["board"]["ground"]
    [ret] = [k for k, v in contact.items() if v == ground]
    [branch] = [
        (r, key, b)
        for r, rail in ledger["rails"].items()
        for key, b in rail["branches"].items()
        if key in contact
        and b["scope"] == "reference_port_nonnegative_signals_no_backdrive"
    ]
    rail, feed, load = branch
    need(load["mpn"] == connector["mpn"] and contact[feed] == rail, "reference scope")
    unknown = load["max_ma"] is None
    need(
        unknown
        == (load["evidence"] is None)
        == (rail + "/" + feed in ledger["output_missing"]),
        "reference evidence drift",
    )
    details = ledger["rails"][rail]
    missing = sorted(k for k, v in details["branches"].items() if v["max_ma"] is None)
    need(
        missing == sorted(details["missing"]) and (feed in missing) == unknown,
        "rail missing",
    )
    subtotal = math.fsum(
        b["max_ma"] for b in details["branches"].values() if b["max_ma"] is not None
    )
    need(abs(details["bounded_subtotal_ma"] - subtotal) < 1e-9, "subtotal")
    target = {"VTref": feed, "GND": ret}
    for name, role in [("SWDIO", "io"), ("SWCLK", "input")]:
        link = mux["assignments"][name]
        pin = mcu + "." + str(link["pad"])
        plug = header + "." + str(link["header_pin"])
        n = link["net"]
        need(
            link["role"] == src["roles"][pin] == role and set(nets[n]) == {pin, plug},
            "SWD terminal",
        )
        [g] = [
            g for g in groups["signals"] if g["unit"] == "SWD" and g["signal"] == name
        ]
        need(
            (g["pin"], g["header"], g["net"], g["return"], g["role"])
            == (pin, plug, n, ret, role)
            and net[g["feed_sample"]] == rail,
            "SWD domain",
        )
        target[name] = plug
    need(len(set(target.values())) == 4, "aliased SWD pin")
    pins = {header + "." + p[0] for p in connector["package"]["sites"]}
    need(
        pins
        == set(contact) | {p for p in schematic["nc"] if p.startswith(header + ".")},
        "untracked pin",
    )
    ratings = src["header_design"]["ratings"][header]
    mating = src["header_design"]["mating"][header]
    need(
        ratings["mpn"] == connector["mpn"]
        and len(mating) == len(pins)
        and {header + "." + p["pin"]: p["net"] for p in mating}
        == {p: net.get(p) for p in pins},
        "mating mismatch",
    )
    return dict(
        rail=rail,
        branch=rail + "/" + feed,
        header=header,
        mpn=connector["mpn"],
        mate_candidate=ratings["parameters"]["mate_candidate"],
        posts=mating,
        target=target,
        open_target=sorted(pins - set(target.values())),
        known_subtotal_ma=subtotal,
        **(
            {}
            if unknown
            else dict(
                approved_application_upper_ma=load["max_ma"],
                reviewed_source_sha256=load["evidence"]["source_sha256"],
                other_subtotal_ma=math.fsum(
                    x["max_ma"]
                    for k, x in details["branches"].items()
                    if k != feed and x["max_ma"] is not None
                ),
            )
        ),
    )


def assess(src):
    port = identify(src)
    profiles = catalog()
    temp = src["source"]["ambient_c"]
    volts = src["supply_audit"]["output_spec_v"]
    policy = cover(profiles, temp, volts)
    by_name = {p["model"]: p for p in profiles}
    selected = []
    for s in policy:
        p = by_name[s["probe"]]
        electrical = {
            pnum: port["target"][k] for k, nums in p["wires"].items() for pnum in nums
        }
        need(
            len(electrical) == sum(map(len, p["wires"].values()))
            and not set(electrical).intersection(
                i for v in p["must_open"].values() for i in v
            ),
            "supply or reset collision",
        )
        selected.append(
            {
                **s,
                "ratings": p,
                "wire_to_target": {str(i): k for i, k in electrical.items()},
                "open_probe": [i for i in range(1, 21) if i not in electrical],
                "reference_external_drop_budget_v": volts[0] - p["sense_v"][0],
                "reference_external_rise_budget_v": p["sense_v"][1] - volts[1],
            }
        )
    ua = max((s["strict_lt_ua"] for s in policy), default=None)
    ledger = src["supply_audit"]["demand"]
    data = dict(
        schema=SCHEMA,
        source_canonical_sha256=digest(src),
        board_key=src["key"],
        review_sha256=REVIEW,
        port=port,
        policy="One passive direct harness and one powered probe per static setup. Probe ambient follows board ambient. No target power, no reset wire, no series resistor or added VTref loads.",
        probe_ambient_c=temp,
        required_reference_v=volts,
        assignments=selected,
        covers_ambient=bool(selected),
        one_model_full_range=len(selected) == 1,
        conditional_probe_reference_upper_ma=None if ua is None else ua / 1000,
        conditional_rail_subtotal_ma=None
        if ua is None
        # Replace the optional fitted reference by this profile once.
        else port.get("other_subtotal_ma", port["known_subtotal_ma"]) + ua / 1000,
        conditional_reference_load_uw=None if ua is None else volts[1] * ua,
        original_missing=ledger["output_missing"],
        conditional_remaining=[
            x for x in ledger["output_missing"] if not selected or x != port["branch"]
        ],
        external_probe_only=True,
        unconditional_reference_upper_ma=None,
        unverified=[
            "probe-side VIF including cable drop and ground offset",
            "no backfeed, signal voltage and timing, attach and power sequencing",
            "harness fabrication, insulation, keying, contact fit and leakage",
            "actual workload, rail bounds, thermal design, production and hardware tests",
        ],
        status="CONDITIONAL_PROFILE" if selected else "NO_COVER",
        qualified=False,
    )
    if "approved_application_upper_ma" in port:
        # This profile is a different accessory scenario. Even an adequate
        # numerical current cap cannot prove cable and startup compatibility.
        data["application_current_cap_covers_profile"] = (
            None if ua is None else ua / 1000 <= port["approved_application_upper_ma"]
        )
    data["configuration_sha256"] = digest(data)
    return data


def verify(src, report):
    expected = assess(src)
    need(canonical(expected) == canonical(report), "changed probe plan or evidence")
    return expected


if __name__ == "__main__":
    cli = ArgumentParser()
    cli.add_argument("source", type=Path)
    group = cli.add_mutually_exclusive_group()
    group.add_argument("--out", type=Path)
    group.add_argument("--check", type=Path)
    args = cli.parse_args()
    try:
        src = json.loads(args.source.read_bytes())
        report = (
            assess(src)
            if not args.check
            else verify(src, json.loads(args.check.read_bytes()))
        )
        if args.out:
            args.out.write_bytes(
                json.dumps(
                    report,
                    ensure_ascii=False,
                    sort_keys=True,
                    allow_nan=False,
                    indent=2,
                ).encode()
                + b"\n"
            )
        print(
            json.dumps(
                {
                    k: report[k]
                    for k in [
                        "status",
                        "configuration_sha256",
                        "conditional_probe_reference_upper_ma",
                        "covers_ambient",
                        "one_model_full_range",
                        "qualified",
                    ]
                }
            )
        )
    except Exception as exc:
        print(json.dumps(dict(qualified=False, error=str(exc)[:280])))
        sys.exit(1)
