"""Cold copper loss upper bound for a fixed pressure and B=S=0 only."""

from itertools import product
from math import prod
from collections import Counter

if __package__:
    from .bank import need
else:
    from bank import need


def peak(net, terms):
    """Unshunted network dominates passive shunts by Rayleigh monotonicity."""
    choices = [(amount, keys) for amount, keys in terms if amount]
    size = prod(len(ps) for _, ps in choices)
    need(0 < size <= 4096, "Joule corner budget")
    worst = -1.0
    certificate = None
    for points in product(*(ps for _, ps in choices)):
        rhs = Counter()
        for (amps, _), p in zip(choices, points, strict=True):
            rhs[p] += amps
        need(abs(float(sum(rhs.values()))) < 1e-12, "unbalanced Joule current")
        # Apply the grounded terminal map directly. No package bridge. Numerical
        # KCL is checked before selecting a reference conductor terminal.
        v = [float(rhs[p]) for p in net.nodes]
        watts = float(v @ (net.z @ v))
        need(watts >= 0, "negative Joule loss")
        if watts > worst:
            worst = watts
            certificate = {k: float(x) for k, x in rhs.items() if x}
    return dict(upper_w=worst, witness_a=certificate, vertices=size)


def all_nets(system):
    reports = {}
    for name, net in system.nets.items():
        # Same LDO and same net direction share one distribution. Group equal
        # simplex legs. A common distribution can still attain all net extrema.
        terms = Counter()
        for b in system.bundles:
            if b.aux is not None:
                continue
            for sign, ps in b.legs:
                if system.owner[ps[0]] == name:
                    key = tuple(sorted(ps))
                    need(
                        len(ps) == 1 or sign * terms[key] >= 0,
                        "opposed uncertain directions",
                    )
                    terms[key] += sign * b.amount
        reports[name] = peak(net, [(x, ps) for ps, x in terms.items()])
    return dict(
        conductors=reports,
        sum_independent_upper_w=sum(r["upper_w"] for r in reports.values()),
        scope="Fixed copper only. Prescribed downstream pressure; zero auxiliary current. Excludes regulator, package, leakage and dynamic heat.",
    )


def confirm(cls, graphs, loss):
    observed = {}
    for name, item in loss["conductors"].items():
        model = cls(graphs[name], [], [])
        h = item["witness_a"]
        sol = model.solve(h)
        watts = sum(sol[k][0] * amp for k, amp in h.items())
        need(abs(watts - item["upper_w"]) < 1e-11, "Joule mismatch")
        observed[name] = dict(
            watts=watts, kcl_a=model.residual, power_residual_w=model.energy
        )
        del model
    return observed
