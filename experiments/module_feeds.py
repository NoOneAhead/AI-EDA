"""Reconstruct passive regulator feeds using the exported pin partition.

Eliminate the ideal regulators before solving for voltages on the resistor
network. No solver-side power path, element orientation or current is trusted.
"""

from collections import defaultdict
from math import fsum, isclose


def confirm(actual, expected):
    if isinstance(expected, dict):
        assert actual.keys() == expected.keys()
        for key, value in expected.items():
            confirm(actual[key], value)
    elif isinstance(expected, list):
        assert isinstance(actual, list)
        for a, b in zip(actual, expected, strict=True):
            confirm(a, b)
    elif isinstance(expected, str):
        assert actual == expected
    else:
        assert type(actual) in (float, int) and isclose(
            actual, expected, abs_tol=1e-10, rel_tol=1e-9
        ), (actual, expected)


def discover(cards, nets, upstream, supplies, driven):
    needs = {v for group in upstream.values() for v in group} - supplies.keys()
    external = supplies.keys() - upstream.keys()
    assert needs.isdisjoint(driven | {"GND"})
    feeds = {}
    for name in needs:
        parents = set()
        for ref, card in cards.items():
            pins = {
                p["name"]: nets.get(ref + "." + str(p["number"])) for p in card["pins"]
            }
            if name not in pins.values():
                continue
            order = card["package"]
            if order.startswith(("R", "C")) and len(order) == 5 and order[1:].isdigit():
                (other,) = set(pins.values()) - {name}
                if order[0] == "C":
                    assert other == "GND"
                else:
                    assert other in external
                    parents.add(other)
            else:
                assert any(
                    pins[p["name"]] == name and p["role"] == "power_in"
                    for p in card["pins"]
                ) and any(
                    pins[p["name"]] in upstream and p["role"].startswith("source(")
                    for p in card["pins"]
                )
        (feeds[name],) = parents
    return feeds


def draws(feeds, ledger, rails):
    inputs = defaultdict(float)
    for net, reg in ledger["outputs"].items():
        if reg["cp"] in feeds:
            assert rails[net]["amp_draw_ma"] == 0
            inputs[reg["cp"]] += rails[net]["modeled_ma"] / 1000 + reg["iq"]
    assert inputs.keys() == feeds.keys()
    return inputs


def verify(t, transfer, cards, nets, devices, passive, ledger, feeds, values, rails):
    from module_transfer import _device

    assert bool(feeds) == ("series_feeds" in transfer)
    if not feeds:
        return {}
    assert "input" not in t
    currents = draws(feeds, ledger, rails)
    verified = {}
    for name, source in sorted(feeds.items()):
        i = currents[name]
        assert 0 < i <= 10
        vin = float(values[source].real)
        u = float(values[name].real)
        assert 0 < u < vin
        arms = {}
        for ref, p, n, kind, r, rating in passive:
            if kind != "R" or name not in (p, n):
                continue
            assert {p, n} == {name, source}
            mpn = cards[ref]["mpn"]
            params = _device(mpn)[0]["parameters"]
            tol = params["tolerance"]
            assert 0 < tol < 1
            pads = {nets[ref + suffix]: ref + suffix for suffix in (".1", ".2")}
            assert devices[mpn]["p70"]["standard_w"] == rating["rated_w"]
            arms[ref] = dict(
                pads=[pads[source], pads[name]],
                ohm=r,
                tolerance=tol,
                current_a=(vin - u) / r,
                loss_w=(vin - u) ** 2 / r,
                limit_w=rating["rated_w"],
                rated_v=rating["rated_v"],
            )

        def equivalent(factor, skip=None):
            g = fsum(
                1 / (a["ohm"] * (1 + factor * a["tolerance"]))
                for k, a in arms.items()
                if k != skip
            )
            return 1 / g if g else float("inf")

        lo, hi = [vin - i * equivalent(k) for k in (1, -1)]
        confirm(u, vin - i * equivalent(0))
        confirm(fsum(a["current_a"] for a in arms.values()), i)
        for ref, a in arms.items():
            assert 0 < vin - lo <= a["rated_v"]
            # Replace the remaining parallel elements with a Thevenin
            # resistance. Compare both endpoints and the matched load.
            rest = equivalent(1, ref)
            rmin, rmax = [a["ohm"] * (1 + k * a["tolerance"]) for k in (-1, 1)]
            trials = [rmin, rmax]
            if rmin <= rest <= rmax:
                trials.append(rest)
            a["max_loss_w"] = max(r * (i / (1 + r / rest)) ** 2 for r in trials)
            assert a["max_loss_w"] <= a["limit_w"]

        regulators = {}
        for reg in ledger["outputs"].values():
            if reg["cp"] != name:
                continue
            ref = reg["id"]
            low, high = cards[ref]["supply_mv"]
            knee = (reg["value"] + reg["dropout"]) * 1000
            assert max(low, knee) <= lo * 1000 <= hi * 1000 <= high
            regulators[ref] = dict(
                limit_mv=[low, high],
                min_headroom_mv=lo * 1000 - knee,
                lower_margin_mv=lo * 1000 - max(knee, low),
                upper_margin_mv=high - hi * 1000,
            )
        proof = transfer["series_feeds"][name]
        assert proof["scope"] and "Inrush" in proof["scope"]
        verified[name] = dict(
            source=source,
            source_v=vin,
            input_v=u,
            input_range_v=[lo, hi],
            current_a=i,
            equivalent_ohm=equivalent(0),
            loss_w=(vin - u) * i,
            resistors=arms,
            regulators=regulators,
            scope=proof["scope"],
        )
    confirm(transfer["series_feeds"], verified)
    return verified


def split(feeds, recorded, sinks, heat):
    offsets, paths = {}, {}
    for name, bank in feeds.items():
        for arm in bank["resistors"].values():
            for pad in arm["pads"]:
                heat[pad] = arm["loss_w"] / 2
            offsets[arm["pads"][1]] = arm["current_a"]
        for (pin, ret), (net, draw) in list(sinks.items()):
            if net != name:
                continue
            del sinks[(pin, ret)]
            offsets[pin] = -draw
            branches = []
            for _, arm in sorted(bank["resistors"].items()):
                start, end = arm["pads"]
                sinks[start, ret] = (
                    bank["source"],
                    draw * arm["current_a"] / bank["current_a"],
                )
                branches.append([start, end])
            paths[pin] = dict(
                ground=ret,
                branches=branches,
                source_v=bank["source_v"],
                window=bank["regulators"][pin.rsplit(".", 1)[0]],
            )
    confirm(recorded["bias_injections_a"], offsets)
    confirm(recorded["feed_paths"], paths)


def copper(model, result, row, fraction, headroom, gaps):
    assert ("feed_paths" in model) == ("series_feeds" in row)
    if "feed_paths" not in model:
        return
    ports = result["bias_port_offset_v"]
    by_sink = {tuple(p["sink"]): p for p in result["terminals"]}
    measured = {}
    for pin, data in model["feed_paths"].items():
        window = data["window"]
        drops = []
        for hi, lo in data["branches"]:
            leg = by_sink[hi, data["ground"]]
            dv = (leg["feed_mv"] + leg["return_mv"]) + 1000 * (ports[lo] - ports[pin])
            drops.append(dv)
            gaps.append(data["source_v"] * 1000 * fraction - abs(dv))
        reserve = min(
            window["lower_margin_mv"] - max(drops),
            window["upper_margin_mv"] + min(drops),
        )
        headroom.append(reserve)
        measured[pin] = dict(
            copper_mv=[min(drops), max(drops)],
            input_margin_mv=reserve,
            dropout_margin_mv=window["min_headroom_mv"] - max(drops),
        )
    confirm(row["series_feeds"], measured)


def verify_returns(brief, d, src, setup, watts):
    """Verify the pre-probe return paths and account for each new stroke once."""
    from copy import deepcopy
    from math import dist
    from carrier_physical_061 import canonical
    from module_readback import declarations
    import readback_034 as rb

    surface = src.get("cleanup", {}).get("surface", {})
    limit = setup.get("thermal_vias", 0)
    assert type(limit) is int and (limit != 0) == ("return_vias" in surface)
    if not limit:
        return
    assert 0 < limit <= 4 and setup["spread"] and len(d["board"]["copper"]) == 4
    trace = surface["return_vias"]
    assert limit == trace["limit"] and trace["scope"]
    assert trace["before_sha256"] == surface["spread"]["after_sha256"]
    assert trace["after_sha256"] == canonical(src["routes"])
    _, positions, _, _, logical = declarations(brief, d)
    pins = rb.assign(logical)
    board, actions = src["board"], trace["actions"]
    net = board["ground"]
    stats = trace["search"]
    assert 0 <= len(actions) <= limit and len(actions) <= stats["checks"] <= 64
    assert len(actions) <= stats["clear_drills"] <= stats["drill_trials"] <= 48_000
    assert stats["checks"] <= stats["paths"] <= 8192 * 8 * limit
    rejected = stats["rejected"]
    assert rejected.keys() <= {
        "surface",
        "parallel_or_duplicate",
        "geometry_power_or_bypass",
    }
    assert all(type(n) is int and n > 0 for n in rejected.values())
    assert stats["checks"] == len(actions) + sum(
        n for why, n in rejected.items() if why != "parallel_or_duplicate"
    )
    assert type(stats["truncated"]) is bool and type(trace["eligible"]) is bool
    assert not stats["leaves"] and not stats["detours"]
    if not actions:
        assert trace["before_sha256"] == trace["after_sha256"]
        return
    assert (
        trace["eligible"]
        and net in board["planes"].values()
        and net not in board["locked"]
    )
    assert not board["pairs"] and not board.get("coupled")
    tool, finished, land = board["through_um"]
    min_width = board["rules"]["width_um"][net]
    max_width = board["rules"]["power"]["spread_max_um"]
    earlier = deepcopy(src["routes"])
    (wire,) = [r for r in earlier if r["net"] == net]
    (live,) = [r for r in d["routes"] if r["net"] == net]
    assert wire["probe"] is None
    # Test access may append to the original route. No pre-probe segment
    # used by a thermal path may be inferred from a later probe.
    for field in ("vias", "lines"):
        assert live[field][: len(wire[field])] == wire[field]
    assert all(live["width_um"][k] == v for k, v in wire["width_um"].items())

    def on(a, z, p):
        return all(
            min(x, y) <= t <= max(x, y) for x, y, t in zip(a, z, p, strict=True)
        ) and ((z[0] - a[0]) * (p[1] - a[1]) == (z[1] - a[1]) * (p[0] - a[0]))

    for action in reversed(actions):
        pin = action["pin"]
        assert pins[pin] == net == action["net"] and watts[pin] > 0
        confirm(action["dissipated_w"], watts[pin])
        at = action["via"]["at_um"]
        via = wire["vias"].pop()
        assert at == via["at"] and not any(v["at"] == at for v in wire["vias"])
        assert via["drill"] == "through" and (via["first"], via["last"]) == (1, 4)
        assert [via["tool"], via["finished"], via["land"]] == [tool, finished, land]
        assert not any(via[f] for f in ("nfp", "vip", "backdrill", "filled", "capped"))
        leg = action["via"]
        nodes, widths = leg["front"], leg["front_um"]
        assert 2 <= len(nodes) <= 3 and not leg["back"] and not leg["back_um"]
        assert tuple(nodes[0]) == tuple(positions[pin]) and nodes[-1] == at
        for x, y in zip(nodes[0], at, strict=True):
            assert abs(x - y) <= 2000 and (y - x + 2000) % board["grid"] == 0
        count = action["added_strokes"]
        end = len(wire["lines"])
        assert type(count) is int and 1 <= count <= end <= 880
        cut = end - count
        unseen = set(range(cut, end))
        squares = 0.0
        for a, z, width in zip(nodes[:-1], nodes[1:], widths, strict=True):
            dx, dy = [abs(x - y) for x, y in zip(a, z, strict=True)]
            assert a != z and (dx == dy or dx * dy == 0)
            assert (
                type(width) is int
                and width % 2 == 0
                and min_width <= width <= max_width
            )
            squares += dist(a, z) / width
            # Project existing and added collinear copper onto one axis.
            # Existing centreline intervals may overlap each other. Every
            # added interval must contribute previously uncovered length.
            axis = int(dx == 0)
            lo, hi = sorted((a[axis], z[axis]))
            spans = []
            for j, (p, q, layer) in enumerate(wire["lines"]):
                if layer != 1 or (z[0] - a[0]) * (q[1] - p[1]) != (z[1] - a[1]) * (
                    q[0] - p[0]
                ):
                    continue
                if not (on(p, q, a) or on(p, q, z) or on(a, z, p) or on(a, z, q)):
                    continue
                low, high = sorted((p[axis], q[axis]))
                if max(lo, low) >= min(hi, high):
                    continue
                if j >= cut:
                    assert lo <= low < high <= hi and wire["width_um"][str(j)] == width
                    unseen.remove(j)
                spans.append((max(lo, low), min(hi, high), j >= cut))
            pos = lo
            previous_new = False
            for start, stop, new in sorted(spans):
                assert start <= pos
                if new or previous_new:
                    assert start == pos
                pos = max(pos, stop)
                previous_new = new
            assert pos == hi
        assert not unseen
        confirm(leg["path_squares"], squares)
        del wire["lines"][cut:]
        for i in range(cut, end):
            del wire["width_um"][str(i)]
    assert trace["before_sha256"] == canonical(earlier)
