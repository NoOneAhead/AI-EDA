"""Direct current-injection replay on native copper, independent of response reduction."""

if __package__:
    from . import serial_cpu as serial_cpu
    from .extract import read, write, sha, cases, binding
    from .bank import need
    from .selection import blocked
    from .endpoint import endpoints
    from .loss import confirm
    from .verify_cut import ordering
else:
    import serial_cpu as serial_cpu
    from extract import read, write, sha, cases, binding
    from bank import need
    from selection import blocked
    from endpoint import endpoints
    from loss import confirm
    from verify_cut import ordering
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import splu
from itertools import product
from collections import Counter
from pathlib import Path
import sys


class Direct:
    """No rank updates. Assemble shorts by merging vertices, add finite shunts explicitly."""

    def __init__(self, g, pairs, state):
        self.size = g["nodes"]
        raw = np.asarray(g["conductance_s"])
        self.guide = g["ports"]
        self.i = raw[:, 0].astype(int)
        self.j = raw[:, 1].astype(int)
        self.y = raw[:, 2]
        parent = np.arange(self.size)
        self.extra = []
        for (a, b), value in zip(pairs, state, strict=True):
            i, j = self.guide[a], self.guide[b]
            if value == "short":
                parent[j] = i
            elif value != "open":
                need(value > 0, "shunt")
                self.extra.append((i, j, 1 / value))
        _, self.inv = np.unique(parent, return_inverse=True)
        x, y, z = ([k[t] for k in self.extra] for t in range(3))
        i = self.inv[np.r_[self.i, x].astype(int)]
        j = self.inv[np.r_[self.j, y].astype(int)]
        cond = np.r_[self.y, z]
        distinct = i != j
        i, j, cond = i[distinct], j[distinct], cond[distinct]
        n = len(parent) - state.count("short")
        self.k = coo_matrix(
            (np.r_[cond, cond, -cond, -cond], (np.r_[i, j, i, j], np.r_[i, j, j, i])),
            shape=(n, n),
        ).tocsc()
        self.lu = splu(self.k[:-1, :-1], permc_spec="COLAMD", diag_pivot_thresh=0.0)
        self.residual = 0.0
        self.energy = 0.0

    def solve(self, injection):
        need(abs(sum(injection.values())) < 1e-12, "excitation")
        rhs = np.zeros(self.k.shape[0])
        for k, x in injection.items():
            rhs[self.inv[self.guide[k]]] += x
        sol = np.r_[self.lu.solve(rhs[:-1]), 0.0]
        v = sol[self.inv]
        flows = (v[self.i] - v[self.j]) * self.y
        terminal = np.bincount(
            self.i, weights=flows, minlength=self.size
        ) - np.bincount(self.j, weights=flows, minlength=self.size)
        dissipated = np.sum(flows**2 / self.y) + sum(
            (v[a] - v[b]) ** 2 * y for a, b, y in self.extra
        )
        self.energy = max(self.energy, abs(float(sol @ rhs - dissipated)))
        self.residual = max(self.residual, float(np.max(np.abs(self.k @ sol - rhs))))
        need(self.residual < 1e-8 and self.energy < 1e-10, "KCL or power")
        return {p: (float(v[k]), float(terminal[k])) for p, k in self.guide.items()}


def reverse(g, source, banks, stage):
    pairs = [bank["ports"]["input"] for bank in banks.values()]
    totals = [a["pressure_only_ma"] / 1000 for a in banks.values()]
    rows = []
    for state in product(["open", 0.001, 0.0001, "short"], repeat=len(pairs)):
        direct = Direct(g, pairs, state)
        choices = [(0.5,) if s == "short" else (0.0, 0.5, 1.0) for s in state]
        for split in product(*choices):
            injection = {source: sum(totals)}
            for (a, b), current, share in zip(pairs, totals, split):
                injection[a] = -current * share
                injection[b] = -current * (1 - share)
            values = direct.solve(injection)
            ma = {p: 1000 * values[p][1] for pair in pairs for p in pair}
            for (a, b), current in zip(pairs, totals):
                need(abs(ma[a] + ma[b] + current * 1000) < 1e-8, "aggregate current")
            rows.append(
                dict(
                    shunt_ohm=state,
                    direct_drive_fraction_first=split,
                    ma=ma,
                    kcl_a=direct.residual,
                    power_w=direct.energy,
                )
            )
    worst = {}
    for net, pair in zip(banks, pairs):
        for p in pair:
            low = min(row["ma"][p] for row in rows)
            high = max(row["ma"][p] for row in rows)
            actual = stage[net]["contact_injection_ma_at_zero_aux"][p]
            need(
                max(abs(k - j) for k, j in zip(actual, (low, high))) < 1e-7,
                "reverse extrema",
            )
            finite = [
                row
                for row in rows
                if all(s == 0.001 for s in row["shunt_ohm"])
                and all(y == 0.5 for y in row["direct_drive_fraction_first"])
            ]
            worst[p] = dict(
                extrema_ma=[low, high],
                finite_1mohm_example_ma=finite[0]["ma"][p],
                finite_100uohm_example_ma=next(
                    x["ma"][p]
                    for x in rows
                    if all(v == 0.0001 for v in x["shunt_ohm"])
                    and all(v == 0.5 for v in x["direct_drive_fraction_first"])
                ),
            )
    return dict(
        pins=worst,
        iterations=len(rows),
        residual_a=max(r["kcl_a"] for r in rows),
        energy_w=max(r["power_w"] for r in rows),
    )


def analog(g, source_audit, banks, rail, expected):
    pp = source_audit["supply_groups"]["pairs"]
    high, lower = ordering(source_audit)
    mcu = [v[0] for k, v in pp.items()]
    sources = banks[rail]["ports"]["output"]
    a, b = sources
    primary = next(iter(source_audit["cases"]))
    old = {d["source"][0] for d in source_audit["domains"] if d["net"] == rail}
    fixed = Counter()
    for d in primary["conditions"]["loads"]:
        if d["source"][0] in old:
            fixed[d["sink"][0]] += d["amps"]
    current = sum(fixed[p] for p in mcu)
    need(current > 0 and all(fixed[p] > 0 for p in mcu), "MCU reference")
    samples = []
    stress = {p: [] for p in lower}
    domains = [
        d for d in source_audit["domains"] if d["net"] == rail and d["current_a"] > 0
    ]
    direct_count = 0
    errors = []
    for state, fraction in [("open", 0.0), ("open", 1.0), ("short", 0.5), (0.001, 0.5)]:
        solver = Direct(g, [sources], [state])

        def run(pulls):
            nonlocal direct_count
            demand = sum(pulls.values())
            feed = {k: -v for k, v in pulls.items()}
            feed[a] = demand * fraction
            feed[b] = demand * (1 - fraction)
            v = solver.solve(feed)
            direct_count += 1
            return {x: 1e6 * (v[high][0] - v[x][0]) for x in lower}

        for choice in product(*(d["feed"] for d in domains)):
            pulls = Counter()
            for k, d in zip(choice, domains):
                pulls[k] += d["current_a"]
            for pin, gap in run(pulls).items():
                stress[pin].append(gap)
        equal = run(fixed)

        def ramp(ma):
            point = dict(fixed)
            for p in mcu:
                point[p] = (
                    ma / 1000 if p == high else (current - ma / 1000) / (len(mcu) - 1)
                )
            return run(point)

        start = ramp(0.0)
        end = ramp(current * 1000)
        middle = ramp(current * 500)
        samples.append(
            dict(
                shunt_ohm=state,
                direct_drive_first=fraction,
                declared_uv=equal,
                analog_half_uv=middle,
                analog_threshold_ma={
                    p: 1000 * current * start[p] / (start[p] - end[p])
                    if start[p] * end[p] < 0
                    else None
                    for p in lower
                },
            )
        )
        errors.append([solver.residual, solver.energy])
    for p, val in stress.items():
        prior = next(x["fixed_total_uv"] for x in expected if x["lower"] == p)
        need(
            max(abs(v - u) for v, u in zip(prior, [min(val), max(val)])) < 1e-5,
            "VDDA extreme",
        )
    return dict(
        case=primary["id"],
        total_ma=current * 1000,
        sweep=samples,
        iterations=direct_count,
        residual_a=max(k for k, v in errors),
        energy_w=max(v for k, v in errors),
    )


def batch(source, trials, lib, out):
    prior = read(out / "summary.json")
    need(prior["receipt_sha256"] == sha(out / "receipt.json"), "receipt drift")
    receipt = read(out / "receipt.json")
    src, book, rows = cases(source, trials, lib, receipt.get("stage", "initial"))
    checks = []
    need(
        sha(source) == receipt["source"] and sha(trials) == receipt["trials"],
        "stale bind",
    )
    for i, ((t, row), report, entry) in enumerate(
        zip(rows, prior["cases"], receipt["cases"], strict=True)
    ):
        if "blocked" in row:
            need(entry == blocked(i, row) == report, "rejection drift")
            checks.append(entry)
            continue
        layout = binding(src, t, row, book)
        vin, ground, source_pair, _ = layout
        file = out / str(i) / "answer.json"
        need(sha(file) == entry["answer"], "reply")
        actual = read(file)
        need(
            entry["key"] == actual["board"] == report["key"] == row["access"]["key"],
            "layout",
        )
        g = actual["conductors"]
        u = src["supply_audit"]
        owner = next(n for n, v in g.items() if ordering(u)[0] in v["ports"])
        inv = reverse(g[vin], source_pair[0], t["power_banks"], report["pressure"])
        ref = analog(g[owner], u, t["power_banks"], owner, report["vdduv"])
        detail = out / str(i) / "pressure.json"
        need(sha(detail) == report["detail_sha256"], "pressure evidence")
        boundary = endpoints(
            Direct, g, t["power_banks"], layout, read(detail)["pressure"]
        )
        checks.append(
            dict(
                key=entry["key"],
                vin=inv,
                analog=ref,
                bounds=boundary,
                loss=confirm(Direct, g, report["copper_loss_zero_aux"])
                if "copper_loss_zero_aux" in report
                else None,
            )
        )
        point = ref["sweep"][-1]
        print(
            i,
            round(max(x["finite_1mohm_example_ma"] for x in inv["pins"].values()), 5),
            point["declared_uv"],
            point["analog_half_uv"],
            point["analog_threshold_ma"],
            flush=True,
        )
    write(
        out / "primal.json",
        dict(summary_sha256=sha(out / "summary.json"), cases=checks),
    )


if __name__ == "__main__":
    batch(*map(Path, sys.argv[1:]))
