"""Independent direct-superposition check of every reported zero-aux pin window."""

from itertools import product
from math import inf

if __package__:
    from .bank import need
else:
    from bank import need


def direct_span(cls, conductor, pairs, domains, obs):
    corners = {o: [inf, -inf] for o in obs}
    peak_i = peak_w = 0.0
    solves = 0
    for state in product(["open", "short"], repeat=len(pairs)):
        model = cls(conductor, pairs, state)
        extent = {o: [0.0, 0.0] for o in obs}
        for current, source, sink in domains:
            if current == 0:
                continue
            samples = []
            for a, b in product(source, sink):
                need(a != b, "duplicate endpoint")
                values = model.solve({a: current, b: -current})
                samples.append(values)
                solves += 1
            for u, v in obs:
                diffs = [x[u][0] - x[v][0] for x in samples]
                extent[(u, v)][0] += min(diffs)
                extent[(u, v)][1] += max(diffs)
        for o, values in extent.items():
            corners[o][0] = min(values[0], corners[o][0])
            corners[o][1] = max(values[1], corners[o][1])
        peak_i = max(model.residual, peak_i)
        peak_w = max(model.energy, peak_w)
        del model
    return corners, dict(iterations=solves, residual_a=peak_i, energy_w=peak_w)


def endpoints(cls, graphs, banks, layout, pressure):
    vin, ground, (supply, common), loads = layout
    ports = {name: bank["ports"] for name, bank in banks.items()}
    pairs = {
        vin: [p["input"] for p in ports.values()],
        ground: [p["ground"] for p in ports.values()],
    }
    observations = {n: set() for n in graphs}
    terms = {n: [] for n in graphs}
    for rail, p in ports.items():
        pairs[rail] = [p["output"]]
        total = sum(row["current_a"] for row in loads if row["net"] == rail)
        terms[vin].append((total, [supply], p["input"]))
        for pin in p["input"] + p["enable"]:
            observations[vin].add((pin, supply))
        for g in p["ground"]:
            observations[ground].add((common, g))
        for row in pressure[rail]["outputs"]:
            f, r, o, g = row["pins"]
            observations[rail].add((f, o))
            observations[ground].add((g, r))
    for row in loads:
        n = row["net"]
        terms[n].append((row["current_a"], ports[n]["output"], row["feed"]))
        terms[ground].append((row["current_a"], row["returns"], [common]))
    bounds = {}
    evidence = {}
    for net, g in graphs.items():
        bounds[net], evidence[net] = direct_span(
            cls, g, pairs[net], terms[net], observations[net]
        )
    error = 0.0
    count = 0
    for rail, p in ports.items():
        for key in ("inputs", "outputs"):
            for item in pressure[rail][key]:
                if key == "inputs":
                    f, g = item["pins"]
                    first = bounds[vin][f, supply]
                    back = bounds[ground][common, g]
                else:
                    f, r, o, g = item["pins"]
                    first = bounds[rail][f, o]
                    back = bounds[ground][g, r]
                for expected, x, y in zip(item["zero"], first, back, strict=True):
                    error = max(error, abs(expected - x - y))
                    count += 1
    need(error < 1e-10 and count > 0, "direct window mismatch")
    return dict(boundaries=count, max_delta_v=error, conductors=evidence)
