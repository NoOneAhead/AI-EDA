"""DC electrothermal end contacts on one repaired board, never an adoption gate."""

from pathlib import Path
from common_024 import run, save, sha
from supply_trials_056 import audit, load as load_book
from thermal_gate_055 import read, number
from collections import Counter
from itertools import product
from math import fsum, isfinite

from bank_pressure.selection import identity, select
from bank_pressure.extract import binding
from supply_trials_056 import need
from thermal_corner_053 import bind


def same(a, b, label):
    need(isfinite(a) and isfinite(b) and abs(a - b) < 1e-11, label)


def downstream(src, trial, domains, case):
    """Carry only external consumers and heat, never transfer old LDO losses or bias."""
    a = src["supply_audit"]
    rows = src["physical"]["cases"]
    need(
        rows == a["cases"] and len({r["id"] for r in rows}) == len(rows),
        "case identity",
    )
    banks = trial["power_banks"]
    target = case == "domain_pressure"
    [row] = [r for r in rows if r["id"] == ("held_pressure" if target else case)]
    cfg = row["conditions"]
    references = {tuple(d["source"]): d["net"] for d in domains}
    need(
        set(references.values()) == set(banks) and len(references) == len(banks),
        "single old reference",
    )
    owners = {b["id"] for b in banks.values()}
    contact = {pin: n for n, pins in trial["schematic"]["nets"].items() for pin in pins}
    watts = Counter(
        {k: w for k, w in cfg["watts"].items() if k.split(".")[0] not in owners}
    )
    need(
        all(k in contact and w >= 0 for k, w in watts.items()), "old external heat pin"
    )
    controller = a["supply_groups"]["controller"]
    pairs = list(a["supply_groups"]["pairs"].values())
    [core] = [
        d
        for d in domains
        if set(d["feed"]) == {p for p, _ in pairs}
        and set(d["returns"]) >= {g for _, g in pairs}
    ]
    old_core = sum(d["amps"] for d in cfg["loads"] if d["sink"] in pairs)
    need(old_core > 0, "controller sample")
    factor = core["current_a"] / old_core if target else 1.0
    downstream = []
    totals = Counter()
    legacy_inputs = {}
    for load in cfg["loads"]:
        src_pair = tuple(load["source"])
        p, g = load["sink"]
        current = load["amps"]
        need(current > 0, "positive current")
        if src_pair not in references:
            owner = p.split(".")[0]
            need(
                owner in owners
                and owner not in legacy_inputs
                and g.split(".")[0] == owner,
                "unexpected input",
            )
            legacy_inputs[owner] = current
            continue
        rail = references[src_pair]
        need(
            contact[p] == rail and contact[g] == src["board"]["ground"], "external sink"
        )
        amps = current * factor if load["sink"] in pairs else current
        if p.split(".")[0] == controller:
            need(p in watts, "missing controller heat")
            watts[p] += amps * banks[rail]["source_v"][1] - current * a["source_v"][1]
        downstream.append((rail, [p, g], amps))
        totals[rail] += amps
    need(set(legacy_inputs) == owners and set(totals) == set(banks), "unmapped rail")
    for name, b in banks.items():
        expected = legacy_inputs[b["id"]] - row["ground_stress_ua"] * 1e-6
        if target:
            expected = b["pressure_only_ma"] * 1e-3
        same(totals[name], expected, "rail total")
    return cfg, downstream, totals, dict(watts)


def requests(src, trial, row, book, profile):
    """Deterministic 2^(2*rails) contact cases. Ground return cancels at the shared EP."""
    x = select(trial, row, "repair")
    need("blocked" not in x, "blocked repair")
    access = x["access"]
    vin, _, source, domains = binding(src, trial, x, book)
    banks = trial["power_banks"]
    names = sorted(banks)
    a = src["supply_audit"]
    vmin, vmax = a["input_connector_v"]
    need(
        set(profile)
        == {
            "case",
            "pitch",
            "h",
            "plane",
            "heat",
            "projection",
            "bias_ua",
            "enable_ua",
        },
        "profile fields",
    )
    cfg, legs, totals, external = downstream(src, trial, domains, profile["case"])
    projection = profile["projection"]
    need(projection in ("ep", "groups") and len(names) == 2, "contact model")
    bias, shdn = [profile[k] * 1e-6 for k in ("bias_ua", "enable_ua")]
    need(all(isfinite(k) and k >= 0 for k in (bias, shdn)), "unknown bias")
    options = []
    mapping = {}
    for n in names:
        b = banks[n]
        ports = b["ports"]
        card = book["parts"][b["mpn"]]
        ep = b["id"] + "." + str(card["ep"]["pin"])
        need(
            ep in ports["ground"]
            and len(ports["input"]) == len(ports["output"]) == 2
            and len(ports["enable"]) == 1,
            "contact groups",
        )
        mapping[n] = (ports, ep)
        options.append(list(product(ports["input"], ports["output"])))
    for i, combo in enumerate(product(*options)):
        contacts = {}
        loads = []
        watts = Counter(external)
        for n, (pin, pout) in zip(names, combo, strict=True):
            ports, ep = mapping[n]
            low = banks[n]["source_v"][0]
            power = (vmax - low) * totals[n] + vmax * (bias + shdn)
            loads.append(
                dict(
                    source=list(source),
                    sink=[pin, ep],
                    amps=totals[n] + bias,
                    voltage_v=vmin,
                )
            )
            if shdn:
                loads.append(
                    dict(
                        source=list(source),
                        sink=[ports["enable"][0], ep],
                        amps=shdn,
                        voltage_v=vmin,
                    )
                )
            contacts[n] = dict(
                input=pin, output=pout, reference=ep, amps=totals[n], watts=power
            )
            if projection == "ep":
                watts[ep] += power
            else:
                for k in ("input", "output", "ground"):
                    for p in ports[k]:
                        watts[p] += power / (3 * len(ports[k]))
        for n, pair, amps in legs:
            ct = contacts[n]
            loads.append(
                dict(
                    source=[ct["output"], ct["reference"]],
                    sink=pair,
                    amps=amps,
                    voltage_v=banks[n]["source_v"][0],
                )
            )
        same(
            sum(watts.values()),
            sum(external.values()) + sum(x["watts"] for x in contacts.values()),
            "heat total",
        )
        for name, c in contacts.items():
            delta = sum(
                d["amps"]
                * (
                    (d["sink"][1] == c["reference"])
                    - (d["source"][1] == c["reference"])
                )
                for d in loads
            )
            same(delta, bias + shdn, "ground return")
        basis = (
            f"Single-contact pressure {profile['case']}, index {i}, {projection}; separate high VIN heat and low voltage limits. "
            f"Each bias/SHDN {profile['bias_ua']}/{profile['enable_ua']} uA hypothetical. Trial {row['trial']}. No internal shunt, no qualification."
        )
        conditions = dict(
            cfg,
            loads=loads,
            watts=dict(watts),
            basis=basis,
            pitch_um=profile["pitch"],
            plane_refinement=profile["plane"],
            heat_model=profile["heat"],
            h_w_m2k=profile["h"],
        )
        meta = dict(
            index=i,
            key=access["key"],
            route=x["review"]["routes_sha256"],
            trial=row["trial"],
            contacts=contacts,
            profile=profile,
            vin=vin,
            source=list(source),
            external_w=sum(external.values()),
        )
        query = bind(
            dict(
                op="rail_audit",
                detail=True,
                board=access["board"],
                routes=access["routes"],
                conditions=conditions,
            )
        )
        yield meta, query


def near_hot(board, watts, hot):
    from math import dist

    items = []
    for part in board["parts"]:
        need(not part["bottom"] and part["rot"] in (0, 90, 180, 270), "top profile")
        for site in part["package"]["sites"]:
            name = part["id"] + "." + str(site[0])
            if name not in watts:
                continue
            x, y = site[3]
            for _ in range(part["rot"] // 90):
                x, y = -y, x
            xy = [part["at"][0] + x, part["at"][1] + y]
            items.append((dist(xy, hot), name, xy, watts[name]))
    need(len(items) == len(watts), "heat site identity")
    d, p, xy, w = min(items)
    return dict(nearest_heat_site=p, center_um=xy, horizontal_um=d, watts=w)


def electrical(src, trial, book, m, z, ans):
    cfg = z["conditions"]
    a = src["supply_audit"]
    banks = trial["power_banks"]
    v = ans["port_volts"]
    nets = {m["vin"], z["board"]["ground"], *banks}
    need(
        set(v) == {p for n in nets for p in trial["schematic"]["nets"][n]}
        and all(map(isfinite, v.values())),
        "ports",
    )
    wires = {r["net"]: r for r in ans["conductors"]}
    need(
        set(wires) == nets and len(wires) == len(ans["conductors"]),
        "conductor coverage",
    )
    joule = {}
    kcl = max(r["kcl_a"] for r in wires.values())
    for n, r in wires.items():
        w = r["joule_w"]
        need(
            set(w) == {"via", "trace", "sheet"}
            and min(w.values()) >= 0
            and 0 <= r["kcl_a"] < 1e-7
            and 0 <= r["energy_error_w"] < 1e-8,
            "conductor residual",
        )
        joule[n] = sum(w.values())
    need(abs(sum(joule.values()) - ans["copper_w"]) < 1e-8, "Joule balance")
    passive = {}
    drives = {pair["output"]: n for n, pair in m["contacts"].items()}
    lower, upper = a["output_spec_v"]
    load_min = []
    power = 0.0
    margin = float("inf")
    for d, t in zip(cfg["loads"], ans["terminals"], strict=True):
        need(d["source"] == t["source"] and d["sink"] == t["sink"], "load contacts")
        p, g = d["source"]
        x, y = d["sink"]
        feed = v[p] - v[x]
        ret = v[y] - v[g]
        loss = feed + ret
        useful = d["voltage_v"] - loss
        same(feed * 1000, t["feed_mv"], "positive drop")
        same(ret * 1000, t["return_mv"], "ground rise")
        same(useful, t["actual_v"], "actual voltage")
        head = 1000 * (d["voltage_v"] * cfg["max_drop_fraction"] - abs(loss))
        same(head, t["drop_margin_mv"], "drop budget")
        margin = min(margin, head)
        power += loss * d["amps"]
        if p in drives:
            n = drives[p]
            high = banks[n]["source_v"][1] - loss
            item = dict(
                rail=n,
                source=[p, g],
                sink=[x, y],
                feed_mv=feed * 1000,
                return_mv=ret * 1000,
                load_v=[useful, high],
                margin_mv=1000 * min(useful - lower, upper - high),
            )
            load_min.append(item)
            if n not in passive or item["margin_mv"] < passive[n]["margin_mv"]:
                passive[n] = item
    same(power, ans["copper_w"], "terminal work")
    need(set(passive) == set(banks), "loaded rails")
    plug, return_pin = m["source"]
    vmin, vmax = a["input_connector_v"]
    headroom = {}
    for n, b in banks.items():
        ports = b["ports"]
        limits = book["parts"][b["mpn"]]["limits"]
        low, high = limits["tolerance_input_v"]

        def rows(group):
            for x, y in product(ports[group], ports["ground"]):
                shift = (v[x] - v[plug]) + (v[return_pin] - v[y])
                yield vmin + shift, vmax + shift, x, y

        inp = list(rows("input"))
        lo = min(inp)
        hi = max(inp)
        ena = min(rows("enable"))
        amin, amax = limits["tolerance_load_ma"]
        base = m["contacts"][n]
        headroom[n] = dict(
            input_min_v=lo[0],
            input_max_v=hi[1],
            limiting_pair=list(lo[2:]),
            input_margin_mv=1000 * min(lo[0] - low, high - hi[1]),
            enable_margin_mv=1000 * (ena[0] - limits["shdn_rise_max_v"]),
            load_margin_ma=min(base["amps"] * 1000 - amin, amax - base["amps"] * 1000),
            input_delta_uv=1e6 * (v[ports["input"][0]] - v[ports["input"][1]]),
            output_delta_uv=1e6 * (v[ports["output"][0]] - v[ports["output"][1]]),
        )
    return dict(
        max_kcl_a=kcl,
        loss_w=joule,
        terminal_work_w=power,
        drop_budget_mv=margin,
        conditional_headroom=headroom,
        worst_load=min(load_min, key=lambda x: x["margin_mv"]),
        loads=passive,
    )


def check_iterations(board, cfg, ans):
    """Verify what follows from the two-face thermal balance and the damped trace.

    These are necessary conditions on a reported solution, not a fresh field solve.
    A legitimate divergent or iteration-limited answer remains a failed screen.
    """
    log = ans["iteration_log"]
    count = ans["iterations"]
    cap = cfg.get("max_iterations", 15)
    damping = number(cfg.get("damping", 0.8))
    need(
        type(count) is type(cap) is int
        and 1 <= count == len(log) <= cap <= 40
        and 0.1 <= damping <= 1
        and type(ans["level"]) is int
        and ans["level"] == 3,
        "iteration domain",
    )
    watts = fsum(number(w) for w in cfg["watts"].values())
    width, height = board["size"]
    pitch = cfg["pitch_um"]
    sink = 2 * width * height * 1e-12 * number(cfg["h_w_m2k"])
    need(
        sink > 0 and watts >= 0 and width % pitch == height % pitch == 0,
        "thermal boundaries",
    )
    last_rise = last_change = 0.0
    for i, row in enumerate(log, 1):
        change = number(row["change_k"])
        current = row["change_a"]
        rise = number(row["rise_k"])
        copper = number(row["copper_w"])
        error = abs(number(row["heat_error_w"]))
        need(
            type(row["i"]) is int
            and row["i"] == i
            and row["warm"] is (i > 1)
            and type(row["iterations"]) is int
            and 0 <= row["iterations"] <= 4000
            and change >= 0
            and copper >= 0
            and error < 1e-6
            and (current is None if i == 1 else number(current) >= 0),
            "iteration deltas",
        )
        # Both board faces exchange heat at h. No node can be hotter than the peak.
        floor = (watts + copper - error) / sink
        need(rise >= 0 and rise + 1e-8 >= floor, "peak below area mean")
        # rail_audit starts at uniform ambient with nonnegative injection.
        if i == 1:
            need(
                abs(rise - change) <= 1e-8, "cold peak inconsistent with initial change"
            )
        # x[i] = x[i-1] + damping*(u[i]-x[i-1]); change = ||u[i]-x[i-1]||inf.
        # Triangle inequality on u[i]-u[i-1] also covers a moving hotspot.
        need(
            abs(rise - last_rise) <= change + (1 - damping) * last_change + 1e-8,
            "peak inconsistent with damping",
        )
        stop = (
            (current is not None and change < 0.01 and current < 1e-6)
            or rise + cfg["ambient_c"] > 200
            or change > 1000
            or i == cap
        )
        need(stop == (i == count), "invalid stopping step")
        last_rise, last_change = rise, change
    stats = ans["thermal"]
    nodes = (
        ans["refined"]["cells"]
        if cfg["heat_model"] == "refined"
        else (width // pitch) * (height // pitch) * len(board["copper"])
    )
    need(
        type(stats["nodes"]) is type(stats["nonzero"]) is int
        and 0 < nodes == stats["nodes"] <= stats["nonzero"]
        and (stats["nonzero"] - nodes) % 2 == 0
        and 0 <= number(stats["residual_inf"]) <= 1e-10
        and number(stats["initial_inf"]) >= 0
        and type(stats["iterations"]) is int
        and stats["iterations"] == log[-1]["iterations"]
        and stats["warm"] is log[-1]["warm"],
        "thermal matrix or residual",
    )


def validate(src, trial, book, m, z, ans):
    cfg = z["conditions"]
    need(
        ans["board"] == m["key"]
        and ans["basis"] == cfg["basis"]
        and ans["pitch_um"] == cfg["pitch_um"]
        and ans.get("heat_model", "point") == cfg["heat_model"]
        and ans.get("plane_refinement", 1) == cfg["plane_refinement"],
        "request binding",
    )
    need(
        ans["measured"] is False
        and ans.get("production", False) is False
        and ans["qualified"] is False
        and ans.get("mesh_qualified", False) is False,
        "promotion",
    )
    v = electrical(src, trial, book, m, z, ans)
    rise = ans["max_rise_k"]
    hot, layer, temp = ans["hotspot"]
    log = ans["iteration_log"]
    tail = log[-1]
    need(
        len(log) == ans["iterations"]
        and all(s["i"] == i for i, s in enumerate(log, 1))
        and all(abs(s["heat_error_w"]) < 1e-6 for s in log),
        "thermal iterations",
    )
    same(tail["rise_k"], rise, "final rise")
    same(tail["copper_w"], ans["copper_w"], "final loss")
    same(tail["heat_error_w"], ans["balance_w"], "heat balance")
    same(temp, cfg["ambient_c"] + rise, "hotspot temperature")
    same(ans["thermal_margin_k"], cfg["max_rise_c"] - rise, "thermal margin")
    pitch = cfg["pitch_um"]
    need(
        type(layer) is int
        and 1 <= layer <= len(z["board"]["copper"])
        and all(
            type(x) is int and 0 <= x < w
            for x, w in zip(hot, z["board"]["size"], strict=True)
        ),
        "hotspot bounds",
    )
    if cfg["heat_model"] != "refined":
        need(all(x % pitch == pitch // 2 for x in hot), "cell center")
    outside = temp > 200 or tail["change_k"] > 1000
    converged = (
        not outside
        and tail["change_k"] < 0.01
        and tail["change_a"] is not None
        and tail["change_a"] < 1e-6
    )
    ok = converged and rise <= cfg["max_rise_c"] and v["drop_budget_mv"] >= 0
    expected = (
        "outside_thermal_domain"
        if outside
        else "not_converged"
        if not converged
        else "screened"
        if ok
        else "limit_exceeded"
    )
    need(
        ans["status"] == expected and ans["converged"] is converged and ans["ok"] is ok,
        "native decision",
    )
    check_iterations(z["board"], cfg, ans)
    return dict(
        index=m["index"],
        contacts=m["contacts"],
        status=expected,
        converged=converged,
        rise_k=rise,
        thermal_margin_k=ans["thermal_margin_k"],
        hotspot=ans["hotspot"],
        nearest=near_hot(z["board"], cfg["watts"], hot),
        device_w=sum(cfg["watts"].values()),
        copper_w=ans["copper_w"],
        heat_balance_w=ans["balance_w"],
        iterations=len(log),
        last_change_k=tail["change_k"],
        last_change_a=tail["change_a"],
        **v,
    )


DEFAULT = dict(
    case="io_hse_32_stress",
    pitch=500,
    h=7,
    plane=1,
    heat="slices",
    projection="ep",
    bias_ua=0,
    enable_ua=0,
)


def inputs(pkg, trials):
    file = pkg / "source.json"
    src = read(file)
    receipt = read(pkg / "receipt.json")
    obj = read(trials)
    need(
        sha(file) == receipt["entries"]["source.json"] == obj["source_sha256"]
        and src["key"] == receipt["board"] == obj["baseline"],
        "package",
    )
    need(
        src["timing"]["routes_sha256"] == obj["routes_sha256"]
        and obj["eligible_count"] == 0,
        "old route",
    )
    book = load_book()
    audit(src, obj, book)
    need(
        len(obj["layout"]) == len(obj["alternatives"]) == 4
        and len({x["trial"] for x in obj["layout"]}) == 4,
        "four candidate denominator",
    )
    return src, obj, book


def generate(src, obj, book, profile):
    options = DEFAULT if profile is None else DEFAULT | profile
    for i, (t, row) in enumerate(zip(obj["alternatives"], obj["layout"], strict=True)):
        need(row["trial"] == identity(t), "case order")
        for m, z in requests(src, t, row, book, options):
            yield i * 16 + m["index"], dict(m, layout=i), z


def jobs(pkg, trials, profile=None):
    yield from generate(*inputs(pkg, trials), profile)


def emit(pkg, trials, folder, profile=None):
    """Write requests only. Never overwrite an existing archive."""
    folder.mkdir()
    records = []
    for index, m, z in jobs(pkg, trials, profile):
        path = folder / f"case-{index}" / "request.json"
        save(path, z)
        records.append(dict(index=index, meta=m, file_sha256=sha(path)))
    need(len(records) == 64, "endpoint denominator")
    return records


def summary(rows):
    need(
        len(rows) == 16 and {r["index"] for r in rows} == set(range(16)),
        "contact coverage",
    )
    converged = [r for r in rows if r["converged"]]
    total = dict(
        corners=len(rows),
        states=dict(Counter(r["status"] for r in rows)),
        complete=len(converged) == len(rows),
    )
    for name, f in [
        ("rise_k", lambda r: r["rise_k"]),
        ("copper_w", lambda r: r["copper_w"]),
        ("supply_margin_mv", lambda r: r["worst_load"]["margin_mv"]),
        (
            "min_input_v",
            lambda r: min(h["input_min_v"] for h in r["conditional_headroom"].values()),
        ),
    ]:
        if converged:
            lo, hi = min(converged, key=f), max(converged, key=f)
            total[name] = dict(
                min=f(lo), max=f(hi), argmin=lo["index"], argmax=hi["index"]
            )
    return total


def review(pkg, trials, folder, engine, exe=None, profile=None, *, compact=False):
    need(
        len(engine) == 64 and all(c in "0123456789abcdef" for c in engine),
        "engine token",
    )
    src, obj, book = inputs(pkg, trials)
    if exe is not None:
        need(sha(exe) == engine, "executable")
        folder.mkdir()
    entries = [[] for _ in obj["layout"]]
    for index, m, z in generate(src, obj, book, profile):
        pos = m["layout"]
        path = folder / f"case-{index}"
        req, ans = path / "request.json", path / "answer.json"
        if exe is not None:
            if not compact:
                save(req, z)
            save(ans, run(z, exe=exe, strict=False))
        if not compact:
            need(identity(read(req)) == identity(z), "request mismatch")
        else:
            need(not req.exists(), "unexpected external request")
        result = validate(src, obj["alternatives"][pos], book, m, z, read(ans))
        entries[pos].append(
            dict(
                **result,
                case_index=index,
                request_sha256=identity(z) if compact else sha(req),
                answer_sha256=sha(ans),
            )
        )
    need(
        {p.name for p in folder.glob("case-*")} == {f"case-{i}" for i in range(64)},
        "case inventory",
    )
    result = []
    for original, rows in zip(obj["layout"], entries, strict=True):
        repair = original["repair"]
        result.append(
            dict(
                trial=original["trial"],
                board=repair["access"]["key"],
                routes_sha256=repair["review"]["routes_sha256"],
                summary=summary(rows),
                rows=rows,
            )
        )
    return dict(
        schema="BankHeat/1",
        engine=engine,
        method_sha256=sha(Path(__file__)),
        source_sha256=obj["source_sha256"],
        trials_sha256=sha(trials),
        profile=m["profile"],
        layouts=result,
        qualified=False,
        measured=False,
        mesh_qualified=False,
        scope="Fixed consumer samples, single-contact IN/OUT, EP reference, no package shunts. High VIN and low VOUT heat pressure independent of DC voltage screen. Auxiliary currents and projections are hypotheses. No operating upper bound, thermal signoff, internal sharing, stability, junction or hardware proof. In replay the engine digest is supplied externally.",
    )


if __name__ == "__main__":
    import argparse
    import json

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("package", type=Path)
    p.add_argument("trials", type=Path)
    p.add_argument("folder", type=Path)
    p.add_argument("--profile", type=Path)
    modes = p.add_mutually_exclusive_group(required=True)
    modes.add_argument("--emit", action="store_true")
    modes.add_argument("--engine")
    modes.add_argument("--exe", type=Path)
    args = p.parse_args()
    options = read(args.profile) if args.profile else None
    if args.emit:
        answer = emit(args.package, args.trials, args.folder, options)
    else:
        answer = review(
            args.package,
            args.trials,
            args.folder,
            args.engine or sha(args.exe),
            args.exe,
            options,
        )
    print(json.dumps(answer, allow_nan=False, indent=2))
