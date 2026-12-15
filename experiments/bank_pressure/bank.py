"""Exact small positive resistor graphs, floating differential observations.
For larger graphs use the same bounds on a reduced terminal matrix.
"""

from collections import Counter, defaultdict
from fractions import Fraction as F
from functools import lru_cache
from itertools import product


def need(test, message):
    if not test:
        raise ValueError(message)


def q(x):
    return F(str(x))


def linear(m, rhs):
    """Gauss-Jordan, exact rational inputs only."""
    a = [list(row) + [z] for row, z in zip(m, rhs, strict=True)]
    for i, pivot in enumerate(a):
        div = pivot[i]
        need(div > 0, "nonpositive pivot/disconnected graph")
        pivot[:] = [v / div for v in pivot]
        for j, row in enumerate(a):
            if i == j or not row[i]:
                continue
            f = row[i]
            row[:] = [y - f * x for x, y in zip(pivot, row)]
    return [row[-1] for row in a]


class Net:
    def __init__(self, edges, pairs):
        self.edges = tuple((a, b, q(r)) for a, b, r in edges)
        self.pairs = tuple(tuple(p) for p in pairs)
        self.nodes = sorted({v for a, b, _ in self.edges for v in (a, b)})
        flat = [p for pair in self.pairs for p in pair]
        need(
            2 <= len(self.nodes) <= 40
            and 1 <= len(self.edges) <= 150
            and len(pairs) <= 6,
            "exact probe budget",
        )
        need(all(a != b and r > 0 for a, b, r in self.edges), "invalid copper")
        need(
            all(len(pair) == 2 for pair in self.pairs)
            and len(flat) == len(set(flat))
            and set(flat) <= set(self.nodes),
            "invalid pair",
        )
        self.response = lru_cache(maxsize=1024)(self._solve)
        self.response((False,) * len(pairs), ())

    def _solve(self, shorts, coeff):
        need(len(shorts) == len(self.pairs), "short count")
        rep = {k: k for k in self.nodes}
        for short, (a, b) in zip(shorts, self.pairs):
            if short:
                rep[b] = a
        need(
            sum(v for _, v in coeff) == 0 and all(p in rep for p, _ in coeff),
            "floating functional",
        )
        idx = {k: i for i, k in enumerate(sorted(set(rep.values())))}
        n = len(idx)
        a = [[F(0)] * n for _ in range(n)]
        rhs = [F(0)] * n
        for p, u, r in self.edges:
            i, j = idx[rep[p]], idx[rep[u]]
            if i == j:
                continue
            a[i][i] += 1 / r
            a[j][j] += 1 / r
            a[i][j] -= 1 / r
            a[j][i] -= 1 / r
        for p, v in coeff:
            rhs[idx[rep[p]]] += v
        z = linear([r[1:] for r in a[1:]], rhs[1:])
        z.insert(0, F(0))
        need(
            all(sum(v * x for v, x in zip(row, z)) == y for row, y in zip(a, rhs)),
            "residual",
        )
        return {k: z[idx[rep[k]]] for k in self.nodes}

    def observe_current(self, p):
        """Net current INTO board at terminal p, before adding any package shunt."""
        need(p in self.nodes, "terminal")
        coeff = Counter()
        for a, b, r in self.edges:
            if p == a or p == b:
                coeff[p] += 1 / r
                coeff[b if p == a else a] -= 1 / r
        return coeff

    def dominated(self, sources, via, lower):
        """Sufficient cut for nonnegative board loads. All sources on upstream side."""
        need(
            set(sources + [via, lower]) <= set(self.nodes)
            and len(set(sources + [via, lower])) == len(sources) + 2
            and sources,
            "cut ports",
        )
        adj = defaultdict(set)
        for a, b in [e[:2] for e in self.edges] + list(self.pairs):
            if via not in (a, b):
                adj[a].add(b)
                adj[b].add(a)
        seen = set(sources)
        for _ in self.nodes:
            for p in tuple(seen):
                seen.update(adj[p])
        return lower not in seen


class Bundle:
    """One physical current, several linked signed contributions on different nets."""

    def __init__(self, name, amount, legs, aux=None):
        self.name = name
        self.amount = q(amount) if amount is not None else None
        self.aux = aux
        need(
            (aux is None) == (amount is not None)
            and (amount is None or self.amount >= 0),
            "unknown auxiliary or negative load",
        )
        self.legs = tuple(
            (sign, (p,) if isinstance(p, str) else tuple(p)) for sign, p in legs
        )
        need(
            all(t in (-1, 1) and len(ps) == len(set(ps)) and ps for t, ps in self.legs),
            "polarity/empty group",
        )


def bundle_set(supply, ground, banks, loads):
    result = []
    # Every downstream current contributes ONCE to input and output. Its ground
    # return goes to connector ground. Only regulator bias leaves the GND pins.
    for row in loads:
        p = banks[row["rail"]]
        result.append(
            Bundle(
                row["name"],
                row["amps"],
                [
                    (1, supply),
                    (-1, p["input"]),
                    (1, p["output"]),
                    (-1, row["feed"]),
                    (1, row["returns"]),
                    (-1, ground),
                ],
            )
        )
    for rail, p in banks.items():
        for port in ("input", "enable"):
            result.append(
                Bundle(
                    f"{rail}/{port}",
                    None,
                    [(1, supply), (-1, p[port]), (1, p["ground"]), (-1, ground)],
                    aux=rail,
                )
            )
    return result


class System:
    def __init__(self, nets, bundles):
        self.nets = nets
        self.bundles = bundles
        self.owner = {p: n for n, m in nets.items() for p in m.nodes}
        need(
            len(self.owner) == sum(len(m.nodes) for m in nets.values()), "ambiguous pin"
        )
        need(len({b.name for b in bundles}) == len(bundles), "duplicate current")
        self.groups = {
            set_key
            for m in nets.values()
            for pair in m.pairs
            for set_key in [frozenset(pair)]
        }
        self.aux = sorted({b.aux for b in bundles if b.aux is not None})
        kinds = {}
        for b in bundles:
            kcl = Counter()
            for sign, ps in b.legs:
                names = {self.owner[p] for p in ps}
                need(len(names) == 1, "mixed net")
                kcl[next(iter(names))] += sign
                for group in self.groups:
                    if group.intersection(ps):
                        need(
                            group == frozenset(ps)
                            and kinds.setdefault(group, sign) == sign,
                            "ambiguous package injection",
                        )
            need(not any(kcl.values()), "KCL")
        need(sum(len(m.pairs) for m in nets.values()) <= 8, "corner budget")

    def extrema(self, coeff, relaxed=False):
        need(set(coeff) <= set(self.owner), "unknown observation")
        relevant = sorted({self.owner[p] for p in coeff})
        data = {}
        for n in relevant:
            m = self.nets[n]
            key = tuple(
                sorted((p, q(x)) for p, x in coeff.items() if self.owner[p] == n)
            )
            data[n] = [
                (bits, m.response(bits, key))
                for bits in product([False, True], repeat=len(m.pairs))
            ]
        for choice in product(*(data[n] for n in relevant)):
            value = {p: v for _, table in choice for p, v in table.items()}
            shorts = {
                n: [list(p) for p, yes in zip(self.nets[n].pairs, bits) if yes]
                for n, (bits, _) in zip(relevant, choice)
            }
            for sign in (-1, 1):
                offset = F(0)
                # For each regulator a joint unknown budget B+S<=h. B draws from
                # IN, S from enable. They are never double counted as two h's.
                derivatives = {n: (F(0), None) for n in self.aux}
                picks = {}
                for b in self.bundles:
                    amps = F(0)
                    for direction, ps in b.legs:
                        if ps[0] not in value:
                            continue
                        gain, selected = max(
                            (sign * direction * value[k], k) for k in ps
                        )
                        amps += gain
                        if len(ps) > 1:
                            picks[b.name + "@" + "|".join(sorted(ps))] = selected
                    if b.aux is None:
                        offset += (max(0, amps) if relaxed else amps) * b.amount
                    elif derivatives[b.aux][0] < amps:
                        derivatives[b.aux] = (amps, b.name)
                slope = sum((v[0] for v in derivatives.values()), F(0))
                yield (
                    sign,
                    offset,
                    slope,
                    {
                        "short": shorts,
                        "pick": picks,
                        "aux": {n: v[1] for n, v in derivatives.items()},
                    },
                )

    def range(self, coeff, h=0):
        h = q(h)
        need(h >= 0, "aux budget")
        rows = list(self.extrema(coeff))
        return tuple(
            sign * max(x + y * h for side, x, y, _ in rows if side == sign)
            for sign in (-1, 1)
        )

    def limits(self, coeff, lo, hi):
        """Required relative interval. Compute supremum of a common B+S ceiling."""
        lo, hi = q(lo), q(hi)
        need(lo <= hi, "window")
        zero = self.range(coeff)
        if zero[0] < lo or zero[1] > hi:
            return dict(status="INFEASIBLE_AT_ZERO_BIAS", zero=list(map(float, zero)))
        worst = None
        for side, x, y, proof in self.extrema(coeff):
            if y <= 0:
                continue
            threshold = ((hi if side == 1 else -lo) - x) / y
            if worst is None or threshold < worst[0]:
                worst = threshold, side, x, y, proof
        return dict(
            status="FINITE_BUDGET" if worst else "INDEPENDENT_OF_BIAS",
            zero=list(map(float, zero)),
            supremum_a=float(worst[0]) if worst else None,
            bound=dict(
                side=worst[1],
                offset_v=float(worst[2]),
                slope_ohm=float(worst[3]),
                witness=worst[4],
            )
            if worst
            else None,
        )
