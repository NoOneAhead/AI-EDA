"""Independent linear pressure supports in microvolts.

Three columns are numerical low, midpoint-model prediction and numerical high.
For each pressure endpoint, gains are recomputed after tying input to output.
The IG and enable split follows the two distinct historical pressure definitions.
"""

from itertools import product
import numpy as np

from .plane import need
from .supports import pair, channels


def neg(v):
    return -v[::-1]


def peak(rows):
    return np.max([np.maximum(v, neg(v)) for v in rows], axis=0)


class Pressure:
    def __init__(self, src, model, zeros):
        self.blank = np.zeros(3)
        self.zeros = zeros
        self.p = src["supply_audit"]
        self.maps = {}
        self.where = {}
        self.drives = {}
        refs = {}
        for net, row in model.items():
            ids = row["ids"]
            need(ids == sorted(set(ids)), "pin order")
            for pin in ids:
                need(pin not in self.where, "pin identity")
                self.where[pin] = net
            lo, hi = row["lo"], row["hi"]
            need(lo.shape == hi.shape == (len(ids) - 1,) * 2, "shape")
            self.maps[net] = self.prepare(lo, hi)
            refs[net] = ids
        self.ids = refs
        # The closed-form pressure equations below use one IN/EN/OUT/GND
        # per regulator. Validate both load modes before sharing their ports.
        from mcu_supply_f0 import check

        check(src)
        head = src["headers"]["supply"]["id"]
        self.connector = [head + ".1", head + ".2"]
        self.regs = {"VCC": self.p["regulator_id"]}
        if split := self.p.get("split"):
            self.regs[split["net"]] = split["reg"]
        names = src["terminal_map"]
        need(
            set(refs) == {"VIN", "GND", *self.regs}
            and all(
                ids == sorted(src["schematic"]["nets"][net])
                for net, ids in refs.items()
            )
            and all(
                names.get(reg + "." + role) == reg + suffix
                for reg in self.regs.values()
                for role, suffix in (
                    ("IN", ".1"),
                    ("GND", ".2"),
                    ("EN", ".3"),
                    ("OUT", ".5"),
                )
            ),
            "pressure port model",
        )
        self.out = {}

    def prepare(self, lo, hi):
        width = (hi - lo) / 2
        need(np.linalg.eigvalsh(width)[0] >= 0, "inverted interval")
        return (hi + lo) / 2, width

    def result(self):
        return self.out

    def vector(self, a, b):
        net = self.where[a]
        key = (a, b)
        if key not in self.drives:
            self.drives[key] = pair(self.ids[net], a, b)
        return self.drives[key]

    def response(self, expr):
        entries = {}
        for net, (a, b) in expr.items():
            need(self.where[a] == net == self.where[b], "response net")
            m, w = self.maps[net]
            c = self.vector(a, b)
            entries[net] = (c @ m, c @ w @ c)
        table = {}

        def voltage(start, end):
            key = (*start, *end)
            if key not in table:
                mid = radius = 0.0
                for j, (a, b) in enumerate(zip(start, end, strict=True)):
                    net = self.where[a]
                    need(self.where[b] == net and (net == "GND") == bool(j), "load net")
                    if net not in entries:
                        continue
                    row, t = entries[net]
                    x = self.vector(a, b)
                    projected = (-1 if j else 1) * (row @ x)
                    u = x @ self.maps[net][1] @ x
                    need(t >= 0 and u >= 0, "support energy")
                    error = np.sqrt(t * u)
                    tag = (*expr[net], a, b)
                    if tag in self.zeros:
                        need(
                            abs(projected) <= error + 1e-12,
                            "unexpected gradient on isolated branch",
                        )
                        continue
                    mid += projected
                    radius += error
                table[key] = np.array([mid - radius, mid, mid + radius]) * 1_000_000
            return table[key]

        return voltage

    def limits(self, expr, banks, split):
        voltage = self.response(expr)
        extremes = [self.blank.copy(), self.blank.copy()]

        def add(choices, amp):
            from fractions import Fraction

            need(amp >= 0 and np.isfinite(float(amp)), "load")
            if self.blank.dtype == object and type(amp) is float:
                amp = Fraction(str(amp))
            values = [self.blank, *choices]
            extremes[0] += np.min(values, axis=0) * amp
            extremes[1] += np.max(values, axis=0) * amp

        for net, r in self.regs.items():
            pos = voltage(self.connector, [r + ".1", r + ".2"])
            downstream = [b for b in banks if b["net"] == net]
            for b in downstream:
                add(
                    [
                        pos + voltage(b["source"], pins)
                        for pins in product(b["feed"], b["returns"])
                    ],
                    b["current_a"],
                )
            [amount] = [
                b["current_a"]
                for b in banks
                if b["net"] == "VIN" and b["feed"] == [r + ".1"]
            ]
            iq = amount - sum(b["current_a"] for b in downstream)
            need(abs(iq - 0.00200025) < 1e-12, "input balance")
            if split:
                add([pos], 0.002)
                add([voltage(self.connector, [r + ".3", r + ".2"])], 0.00000025)
            else:
                add([pos], iq)
        return extremes

    def span(self, k, lo, hi):
        self.out[k + "/lo"] = lo
        self.out[k + "/hi"] = hi

    def cases(self, signals):
        for item in self.p["cases"] + [self.p["case_envelope"]]:
            name = item["id"]
            rows = {}
            for tag, expr in signals.items():
                fn = self.response(expr)
                gain = sum(
                    fn(b["source"], b["sink"]) * b["amps"]
                    for b in item["conditions"]["loads"]
                )
                rows[tag] = gain
                self.out[f"case/{name}/{tag}"] = gain
                if tag.startswith("local_"):
                    self.span(
                        "supply/" + name + "/" + tag[6:],
                        *(gain + v * 1_000_000 for v in self.p["source_v"]),
                    )
            self.out["margin/sample/" + name] = np.min(
                [v for k, v in rows.items() if k.startswith("VDDA_minus")], axis=0
            )

    def rails(self, mode, banks):
        maxima = []
        for b in banks:
            a, g = b["source"]
            found = [
                self.limits({b["net"]: (a, p), "GND": (r, g)}, banks, False)
                for p, r in product(b["feed"], b["returns"])
            ]
            lo = np.min([x[0] for x in found], axis=0)
            hi = np.max([x[1] for x in found], axis=0)
            self.span("drop/" + mode + "/" + b["name"], lo, hi)
            if b["net"] != "VIN":
                maxima.extend([lo, hi])
        available = min(
            self.p["source_v"][0] - self.p["output_spec_v"][0],
            self.p["output_spec_v"][1] - self.p["source_v"][1],
        )
        self.out["margin/rail/" + mode] = available * 1_000_000 + neg(peak(maxima))
        a, b = self.connector
        for reg in self.regs.values():
            for key, expr in [
                ("in", {"VIN": (a, reg + ".1"), "GND": (reg + ".2", b)}),
                ("en", {"VIN": (a, reg + ".3"), "GND": (reg + ".2", b)}),
                ("en_minus_in", {"VIN": (reg + ".1", reg + ".3")}),
            ]:
                lo, hi = self.limits(expr, banks, True)
                u, v = (0, 0) if key == "en_minus_in" else self.p["input_connector_v"]
                self.span(
                    "regulator/" + mode + "/" + reg + "/" + key,
                    u * 1_000_000 + neg(hi),
                    v * 1_000_000 + neg(lo),
                )

    def bias(self, banks):
        db = self.p["contacts"]
        [reset] = [v for v in db["legs"] if v["net"] == "NRST"]
        [boot] = [v for v in db["legs"] if v["net"] == "BOOT0"]
        gnd = [reset["common"], boot["rail_pin"]]
        pins = [
            *gnd,
            boot["common"],
            reset["rail_pin"],
            db["boot_divider"]["top"] + ".1",
        ]
        samples = []
        reg = self.regs["VCC"]
        for _, reference in self.p["supply_groups"]["pairs"].values():
            for p in pins:
                expr = (
                    {"GND": (p, reference)}
                    if p in gnd
                    else {"GND": (reg + ".2", reference), "VCC": (p, reg + ".5")}
                )
                samples.extend(self.limits(expr, banks, True))
        self.out["margin/return"] = 50000 + neg(peak(samples))


def sweep(src, model, *, structural=False, kind=Pressure):
    from .cuts import proof

    calc = kind(src, model, proof(src) if structural else {})
    signals = dict(channels(src))
    calc.cases(signals)
    for mode in ["domains", "declared_domains"]:
        banks = calc.p[mode]
        calc.rails(mode, banks)
        least = []
        spread = []
        for tag, expr in signals.items():
            lo, hi = calc.limits(expr, banks, False)
            if tag.startswith("local_"):
                v0, v1 = calc.p["source_v"]
                calc.span(
                    "local/" + mode + "/" + tag[6:],
                    lo + v0 * 1_000_000,
                    hi + v1 * 1_000_000,
                )
            elif tag.startswith("VDDA_minus"):
                calc.span("differential/" + mode + "/" + tag, lo, hi)
                least.append(lo)
            else:
                spread.extend([lo, hi])
        calc.out["margin/vdda/" + mode] = np.min(least, axis=0)
        calc.out["margin/bank/" + mode] = calc.p["source"]["controller"][
            "max_pin_difference_mv"
        ] * 1000 + neg(peak(spread))
    calc.bias(calc.p["domains"])
    need(
        all(
            np.isfinite(row.astype(float)).all() and row[0] <= row[1] <= row[2]
            for row in calc.out.values()
        ),
        "non-monotone",
    )
    return calc.result()
