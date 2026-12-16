"""Independent DC ledger from the observed terminals of a feedback solve."""

from math import fsum, isfinite, ulp
from collections import defaultdict
from strap_dc_060 import need
from check_mcu_export_053 import check_answer


def number(x):
    need(type(x) in (int, float) and isfinite(x), "invalid number")
    return x


def near(x, y, title, tol=5e-14):
    need(abs(number(x) - number(y)) <= tol, title)


def diode(va, volts, r):
    # Solve Vd + R I(Vd) = V by voltage bisection. Repeated current samples
    # are meaningful, so never attempt to invert an I plateau.
    need(len(va) >= 2 and r > 0 and va[0][0] > 0 and va[0][1] >= 0, "diode model")
    need(all(a < x and b <= y for (a, b), (x, y) in zip(va, va[1:])), "diode order")

    def current(v):
        for (a, b), (x, y) in zip(va, va[1:]):
            if a <= v <= x:
                return b + (y - b) * (v - a) / (x - a)
        raise ValueError("diode domain")

    lo, hi = va[0][0], va[-1][0]
    need(lo + r * current(lo) <= volts <= hi + r * current(hi), "diode bracket")
    for _ in range(64):
        mid = (lo + hi) / 2
        if mid + r * current(mid) > volts:
            hi = mid
        else:
            lo = mid
    vf = (lo + hi) / 2
    amp = current(vf)
    near(vf + amp * r, volts, "diode residual", 1e-12)
    return amp, vf


def inverse(va, amps):
    # Return a voltage interval where the digitized curve is horizontal.
    # Treating a plateau as one point would imply a false precision.
    hits = []
    for (v0, a0), (v1, a1) in zip(va, va[1:]):
        need(v1 > v0 > 0 and a1 >= a0 >= 0, "diode axes")
        if a0 <= amps <= a1:
            if a1 == a0:
                hits.extend([v0, v1])
            else:
                hits.append(v0 + (v1 - v0) * (amps - a0) / (a1 - a0))
    need(hits, "unbracketed solved current")
    return [min(hits), max(hits)]


def ports(q, result, amp):
    loads = q["conditions"]["loads"]
    ports = result["port_volts"]
    net = {
        x["id"] + "." + pin: n
        for x in q["board"]["parts"]
        for pin, n in x["bind"].items()
    }
    source_v = {}
    flow = defaultdict(list)
    volts = []
    for row, x, i in zip(loads, result["terminals"], amp, strict=True):
        need(
            0 < number(i) <= 10
            and row["source"] == x["source"]
            and row["sink"] == x["sink"],
            "terminal identity",
        )
        pair = tuple(row["source"])
        v = number(row["voltage_v"])
        need(
            0.01 <= v <= 100
            and source_v.setdefault(net[pair[0]], (pair, v)) == (pair, v),
            "multiple voltages on one source",
        )
        drop = []
        for (a, b), sign, tag in zip(
            zip(row["source"], row["sink"], strict=True),
            (1, -1),
            ("feed_mv", "return_mv"),
            strict=True,
        ):
            need(
                a != b
                and net[a] == net[b]
                and (net[a] == q["board"]["ground"]) == (sign < 0),
                "disconnected terminal or polarity",
            )
            dv = sign * (ports[a] - ports[b])
            near(1000 * dv, x[tag], "port polarity", 1e-10)
            flow[net[a]].append(i * dv)
            drop.append(dv)
        v = row["voltage_v"] - fsum(drop)
        near(v, x["actual_v"], "terminal voltage")
        need(v > 0, "reverse voltage")
        volts.append(v)
    need(
        ports.keys() == {k for k, n in net.items() if n in flow}
        and all(isfinite(number(v)) for v in ports.values()),
        "supply port coverage",
    )
    conductors = {row["net"]: row for row in result["conductors"]}
    need(
        len(conductors) == len(result["conductors"])
        and conductors.keys() == flow.keys(),
        "net coverage",
    )
    losses = {}
    for name, branch in flow.items():
        row = conductors[name]
        j = row["joule_w"]
        need(
            j.keys() == {"trace", "via", "sheet"}
            and all(number(w) >= 0 for w in j.values()),
            "copper types",
        )
        need(
            0 <= number(row["kcl_a"]) < 1e-7
            and 0 <= number(row["solver"]["residual_inf"]) < 1e-7,
            "KCL",
        )
        e = abs(fsum(branch) - fsum(j.values()))
        near(e, row["energy_error_w"], "per-net energy error")
        need(
            0 <= row["energy_error_w"] < 1e-8 and e < 1e-8 and fsum(branch) >= 0,
            "net imbalance",
        )
        losses[name] = fsum(branch)
    near(result["copper_w"], fsum(losses.values()), "total copper from terminals")
    return volts, losses


def reproduce(q, amps, volts, copper):
    loads = q["conditions"]["loads"]
    models = q["feedback"]
    rows = list(zip(loads, models, amps, volts, strict=True))
    heat = defaultdict(float)
    external = {}
    target = [None] * len(rows)
    loops = []
    regulators = {}
    for k, (original, z, i, v) in enumerate(rows):
        need(z["sink"] == original["sink"], "model sink")
        kind = z["kind"]
        if kind == "linear":
            out = tuple(z["output"])
            need(
                out not in regulators and out[1] == original["sink"][1],
                "regulator mapping",
            )
            regulators[out] = k
            continue
        if kind in ("external", "device"):
            # A binary64 value parsed from the same JSON decimal can differ
            # by one representable step across the two runtimes.
            near(i, original["amps"], "fixed pressure changed", ulp(original["amps"]))
            target[k] = i
        if kind == "device":
            heat[z["at"]] += i * v
            continue
        need(kind in ("series", "external"), "model kind")
        resistors = z.get("ohm", {})
        need(all(number(r) > 0 for r in resistors.values()), "nonpositive resistance")
        total = fsum(resistors.values())
        dv = z["drop"]["volts"] if "drop" in z else 0.0
        need(0 <= dv < v, "driver headroom")
        if kind == "external":
            exported = (v - dv - i * total) * i
            need(exported > 0 and "diode" not in z, "off-board load")
            external[str(k)] = exported
        else:
            need(total > 0, "series resistance")
            vf = 0.0
            solved = [0.0, 0.0]
            if "diode" in z:
                target[k], vf = diode(z["diode"]["va"], v - dv, total)
                heat[z["diode"]["at"]] += target[k] * vf
                solved = inverse(z["diode"]["va"], i)
            else:
                target[k] = (v - dv) / total
            loops.append(
                dict(
                    index=k,
                    sink=z["sink"],
                    diode="diode" in z,
                    ohm=total,
                    target_vf=vf,
                    solved_vf=solved,
                    target_residual_v=target[k] * total + dv + vf - v,
                    native_definition_v=i * total + dv + vf - v,
                    solved_definition_v=[i * total + dv + x - v for x in solved],
                )
            )
        if "drop" in z:
            heat[z["drop"]["at"]] += target[k] * dv
        for pad, r in resistors.items():
            heat[pad] += target[k] ** 2 * r
    # Losses use the next target currents. Terminal power and copper use
    # the solved currents. Their small difference is part of the residual.
    for out, k in regulators.items():
        row, z, _, vin = rows[k]
        children = [
            j for j, physical in enumerate(loads) if tuple(physical["source"]) == out
        ]
        need(
            children
            and tuple(row["source"]) not in regulators
            and all(vin >= loads[j]["voltage_v"] for j in children),
            "linear headroom",
        )
        target[k] = fsum(target[j] for j in children) + z["ground_a"]
        net = vin * target[k] - fsum(
            loads[j]["voltage_v"] * target[j] for j in children
        )
        need(net >= 0 and len(set(z["heat"])) == len(z["heat"]) > 0, "regulator heat")
        for pad in z["heat"]:
            heat[pad] += net / len(z["heat"])
    input_w = fsum(
        i * physical["voltage_v"]
        for physical, _, i, _ in rows
        if tuple(physical["source"]) not in regulators
    )
    exported = fsum(external.values())
    error = fsum([input_w, -exported, -copper, -fsum(heat.values())])
    return dict(
        input_w=input_w,
        external_w=exported,
        energy_error_w=error,
        target_a=target,
        watts=dict(heat),
        loops=loops,
        max_loop_v=max(abs(x["native_definition_v"]) for x in loops),
        max_solved_loop_v=max(abs(v) for x in loops for v in x["solved_definition_v"]),
        max_change_a=max(abs(a - b) for a, b in zip(amps, target, strict=True)),
    ), external


def balanced(f):
    need(
        number(f["max_loop_v"]) >= 0 and number(f["max_change_a"]) >= 0, "unsigned norm"
    )
    return (
        f["max_loop_v"] <= 1e-6
        and f["max_change_a"] <= 1e-9
        and abs(number(f["energy_error_w"])) <= 1e-8
    )


def convergence(q, r):
    log = r["iteration_log"]
    need(
        type(r["iterations"]) is int
        and 2 <= r["iterations"] == len(log) <= q["conditions"]["max_iterations"],
        "iteration count",
    )
    for k, z in enumerate(log, 1):
        b = z["feedback"]
        need(
            z["i"] == k
            and abs(number(z["heat_error_w"])) < 1e-6
            and number(z["change_k"]) >= 0
            and number(z["copper_w"]) >= 0
            and number(z["rise_k"]) >= 0,
            "thermal loop",
        )
        need(
            (z["change_a"] is None if k == 1 else number(z["change_a"]) >= 0)
            and b["balanced"] is balanced(b),
            "iteration status",
        )
        done = k > 1 and z["change_a"] < 1e-6 and z["change_k"] < 0.01 and b["balanced"]
        need(done is (k == len(log)), "premature convergence")
    last = log[-1]
    for left, right in (
        ("rise_k", "max_rise_k"),
        ("heat_error_w", "balance_w"),
        ("copper_w", "copper_w"),
    ):
        near(last[left], r[right], "final thermal state")
    for field in (
        "input_w",
        "external_w",
        "energy_error_w",
        "max_change_a",
        "max_loop_v",
    ):
        near(last["feedback"][field], r["feedback"][field], "final electrical state")
    need(
        r["converged"] is True
        and r["qualified"] is r["measured"] is r["mesh_qualified"] is False
        and r["feedback"]["balanced"] is True,
        "convergence or scope",
    )
    need(0 <= number(r["thermal"]["residual_inf"]) < 1e-6, "thermal solver residual")


def audit(q, r, key):
    f = r["feedback"]
    a = f["amps"]
    need(type(a) is list and type(f["target_a"]) is list, "current format")
    eff = dict(
        q["conditions"],
        loads=[
            dict(physical, amps=i)
            for physical, i in zip(q["conditions"]["loads"], a, strict=True)
        ],
        watts=f["watts"],
    )
    check_answer(dict(q, conditions=eff), r, key)
    convergence(q, r)
    v, loss = ports(q, r, a)
    g, external = reproduce(q, a, v, fsum(loss.values()))
    need(balanced(g) and balanced(f), "load line closure")
    provided_error = fsum(
        [f["input_w"], -f["external_w"], -r["copper_w"], -fsum(f["watts"].values())]
    )
    near(provided_error, f["energy_error_w"], "reported power sum")
    need(abs(provided_error) <= 1e-8, "reported closure")
    for field in (
        "input_w",
        "external_w",
        "energy_error_w",
        "max_change_a",
        "max_loop_v",
    ):
        near(g[field], f[field], field)
    for observed, expected in zip(f["target_a"], g["target_a"], strict=True):
        near(observed, expected, "target current")
    need(f["watts"].keys() == g["watts"].keys(), "pad coverage")
    for name, x in f["watts"].items():
        need(number(x) >= 0, "negative heat")
        near(x, g["watts"][name], "pad heat")
    return dict(
        g,
        fixed_input_delta_a=max(
            (
                abs(i - row["amps"])
                for i, row, z in zip(
                    a, q["conditions"]["loads"], q["feedback"], strict=True
                )
                if z["kind"] in ("device", "external")
            ),
            default=0.0,
        ),
        amps=a,
        actual_v=v,
        export_w=external,
        copper_w=loss,
        board_w=fsum(g["watts"].values()) + fsum(loss.values()),
        kcl_a=max(z["kcl_a"] for z in r["conductors"]),
        rise_k=r["max_rise_k"],
        hotspot=r["hotspot"],
        status=r["status"],
        iterations=r["iterations"],
        thermal_error_w=r["balance_w"],
    )
