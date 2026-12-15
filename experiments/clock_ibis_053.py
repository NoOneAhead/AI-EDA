"""Offline two-fixture sensitivity. ST's silicon model is not a guarantee."""

from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
from hashlib import sha256
from itertools import product
from math import isfinite, exp, log
from pathlib import Path
import json
import re
from zipfile import ZipFile

from clock_feedback_053 import catalogs, inspect, need, one, packet, sha

ARCHIVE = "891293d518a8ae6063a24e353630f05f0cf50b4aa9bd7fdbd4b6524c3eb4b756"
MEMBER = "stm32f0_448_lqfp48.ibs"
MODEL = "0abe9f219730edcfcc56ac454afca4f14eb2149af05b9f56802323e2e0586586"
GROUP = "io8p_sudq_i2cin_lv_ft"


def value(x):
    g = re.fullmatch(r"([+-]?[0-9.]+)([fpnumk]?)[VASFs]?", x)
    need(g, "expected IBIS unit")
    return float(g[1]) * dict(f=1e-15, p=1e-12, n=1e-9, u=1e-6, m=1e-3, k=1e3).get(
        g[2], 1
    )


def source(path):
    need(sha(path) == ARCHIVE, "archive identity")
    with ZipFile(path) as z:
        raw = z.read(MEMBER)
    need(sha256(raw).hexdigest() == MODEL, "member identity")
    return raw.decode("latin1").splitlines()


def pins(lines, d, bus):
    port = one(p for p in d["mux"]["selected"] if p["unit"].startswith("I2C"))
    q = one(x for x in d["board"]["parts"] if x["id"] == port["header"])
    found = []
    for i, key in enumerate(("SCL", "SDA")):
        p = port["assignments"][key]
        need(
            q["bind"][str(p["header_pin"])] == p["net"] and p["role"] == "open_drain",
            "header mapping",
        )
        pin = one(
            s.split() for s in lines if s.split()[:2] == [str(p["pad"]), p["pin"]]
        )
        need(pin[2] == GROUP, "unsupported driver")
        found.append(
            dict(
                pin=p["pin"],
                number=p["pad"],
                net=p["net"],
                signal=key,
                lead_ohm=float(pin[3]),
                lead_nh=float(pin[4]) * 1e9,
                lead_pf=float(pin[5]) * 1e12,
                wire_ohm=bus["wire_ohm"][i],
            )
        )
    return found


def table(rows, col):
    x, y = [], []
    for line in rows:
        tok = line.split()
        if not tok or tok[0][0] in "|[" or "=" in line:
            continue
        need(len(tok) == 4, "table width")
        x.append(value(tok[0]))
        y.append(value(tok[col + 1]))
    need(len(x) > 8 and all(b > a for a, b in zip(x, x[1:])), "table order")
    return x, y


def lookup(line, x):
    a, b = line
    i = min(len(a) - 2, max(0, bisect_right(a, x) - 1))
    return b[i] + (x - a[i]) * (b[i + 1] - b[i]) / (a[i + 1] - a[i])


def read_model(lines, code, col):
    name = GROUP.replace("io8p", "io8p" + code)
    need(
        any(s.split() == [name, '"SPEED' + code + '"'] for s in lines), "speed selector"
    )
    begins = one(i for i, s in enumerate(lines) if s.split() == ["[Model]", name])
    ends = next(
        i for i in range(begins + 1, len(lines)) if lines[i].startswith("|End [Model]")
    )
    rows = lines[begins:ends]

    def get(key):
        return value(one(s.split()[-3 + col] for s in rows if s.startswith(key)))

    need("Model_type I/O" in (s.strip() for s in rows), "not I/O")
    ref = get("[Pullup Reference]")
    cap = get("C_comp")
    temp = get("[Temperature Range]")

    def block(token):
        return [
            rows[
                i + 1 : next(
                    (j for j in range(i + 1, len(rows)) if rows[j].startswith("[")),
                    len(rows),
                )
            ]
            for i, line in enumerate(rows)
            if line.startswith("[" + token + "]")
        ]

    pd = table(one(block("Pulldown")), col)
    pu = table(one(block("Pullup")), col)
    for key in ["GND_clamp", "POWER_clamp"]:
        x = [s.split() for s in one(block(key)) if s.strip() and not s.startswith("|")]
        y = col + 1
        need(
            all(
                value(row[y]) == 0
                for row in x
                if (value(row[0]) >= 0 if key == "GND_clamp" else value(row[0]) == 0)
            ),
            "clamp leakage",
        )
    a, b = block("Falling Waveform")
    for blockrows, e in [(a, ref), (b, 0)]:
        vals = [value(v.split()[-1]) for v in blockrows[:4]]
        need(vals[0] == 50 and vals[col + 1] == e, "fixture voltage")
    return dict(
        name=name,
        speed=code,
        corner=["typ", "min", "max"][col],
        ref_v=ref,
        temp_c=temp,
        die_pf=cap * 1e12,
        die_f=cap,
        pd=pd,
        pu=pu,
        traces=[table(q, col) for q in (a, b)],
    )


def coefficients(m):
    # Interpolate the two traces on their common time breakpoints.
    # One fixture stays at the supply, the other at zero. Solve for both
    # switch weights before suppressing the PMOS for open-drain analysis.
    a, b = m["traces"]
    seq = sorted(set(a[0] + b[0]))
    need(seq[0] == 0, "initial time")
    result = []
    for t0, t1 in zip(seq, seq[1:]):
        rows = []
        for curve, f in zip((a, b), (m["ref_v"], 0)):
            v0 = lookup(curve, min(t0, curve[0][-1]))
            v1 = lookup(curve, min(t1, curve[0][-1]))
            v = (v0 + v1) * 0.5
            load = (f - v) / 50 - m["die_f"] * (v1 - v0) / (t1 - t0)
            rows.append((lookup(m["pd"], v), lookup(m["pu"], m["ref_v"] - v), load))
        (d1, u1, j1), (d2, u2, j2) = rows
        delta = d1 * u2 - d2 * u1
        need(abs(delta) > 1e-6, "ill-conditioned fixture projection")
        kd = (u2 * j1 - u1 * j2) / delta
        ku = (d1 * j2 - d2 * j1) / delta
        need(max(abs(kd * d + ku * u - j) for d, u, j in rows) < 1e-12, "fixture KCL")
        result.append((t1 * 1e9, kd, ku))
    need(abs(result[-1][1] - 1) < 0.02 and abs(result[-1][2]) < 0.02, "final pull-down")
    return result


def coupled_line(pd, k, series):
    x, y = pd
    v, i = [], []
    for a, b in zip(x, y):
        if 0 <= a <= 4:
            v.append(a + series * k * b)
            i.append(k * b)
    need(all(d > c for c, d in zip(v, v[1:])), "nonmonotonic line map")
    return v, i


def propagate(m, c, cap, e, r, series, rx, step=None):
    # Fold the series loss into each pulldown segment, then integrate
    # the exact linear RC flow up to the next V-I knot, crossing or time
    # boundary. All 120 pF are represented once on the bus side.
    need(
        0 < cap and 0 < r and 0 <= series and e > 0.7 * rx and 0.3 * rx > 0.4,
        "load domain",
    )
    events = [0.7 * rx, 0.3 * rx, 0.4]
    crossed = []
    v = e
    t = 0.0
    for stop, k, _ in c + [(1500.0, 1.0, 0.0)]:
        k = max(0, min(k, 1))
        vs, ii = coupled_line(m["pd"], k, series)
        if not k:
            need(v > 0.7 * rx, "late pull-down dropout")
            v = e + (v - e) * exp((t - stop) / (r * cap * 1e-3))
            t = stop
            continue
        if step:

            def slope(w):
                return ((e - w) / r - lookup((vs, ii), w)) * 1e3 / cap

            while t < stop:
                dt = min(stop - t, step)
                new = v + dt * slope(v + dt * slope(v) / 2)
                while events and new <= events[0]:
                    crossed.append(t + dt * (v - events.pop(0)) / (v - new))
                v = new
                t += dt
                if not events:
                    break
        else:
            while t < stop:
                j = bisect_left(vs, v) - 1
                need(0 <= j < len(vs) - 1, "voltage outside IBIS range")
                ratio = (ii[j + 1] - ii[j]) / (vs[j + 1] - vs[j])
                g = ratio + 1 / r
                eq = (e / r - ii[j] + ratio * vs[j]) / g
                target = max(vs[j], events[0])
                tau = cap * 1e-3 / g
                until = (
                    tau * log((v - eq) / (target - eq)) if eq < target else float("inf")
                )
                if until > stop - t:
                    finish = eq + (v - eq) * exp((t - stop) / tau)
                    need(
                        (finish <= v + 1e-9 or v > 0.7 * rx)
                        and finish > target - 1e-10,
                        "unexpected rebound",
                    )
                    v, t = finish, stop
                else:
                    need(until >= 0, "negative crossing")
                    v, t = target, t + until
                    if events[0] == target:
                        crossed.append(t)
                        events.pop(0)
                        if not events:
                            break
        if not events:
            break
    need(
        len(crossed) == 3 and all(isfinite(x) for x in crossed),
        "did not settle under 400mV",
    )
    return dict(
        fall_ns=crossed[1] - crossed[0],
        t70_ns=crossed[0],
        t30_ns=crossed[1],
        t400mv_ns=crossed[2],
    )


def span(values):
    values = list(values)
    return [min(values), max(values)]


def sweep(m, bus, links, rails, series):
    cap = bus["bus_pf"]
    need(cap == 120 and series >= 0 and len(links) == 2, "unsupported load")
    k = coefficients(m)
    i = bus["total_leakage_ua"] * 1e-6
    a = bus["pull_ohm"]
    low = a * 0.99 * 0.9945
    high = a * 1.01 * 1.0055
    rows = []
    for s, r, u, w, rx in product(links, (low, high), rails, (-i, i), rails):
        path = series + s["lead_ohm"] + s["wire_ohm"]
        model = propagate(m, k, cap, u - w * r, r, path, rx)
        model["min_fall_slack_ns"] = model["fall_ns"] - 20 * rx / 5.5
        rows.append(model)
    electrical = {name: span(row[name] for row in rows) for name in rows[0]}
    # Repeat a nominal flow with the explicit midpoint method.
    test = (
        m,
        k,
        cap,
        sum(rails) / 2,
        a,
        series + links[0]["lead_ohm"] + links[0]["wire_ohm"],
        sum(rails) / 2,
    )
    exact = propagate(*test)
    check = propagate(*test, step=0.01)
    mismatch = max(abs(check[p] - exact[p]) for p in check)
    need(mismatch < 0.001, "PWL vs midpoint integration")
    return dict(
        **{p: m[p] for p in ("name", "corner", "speed", "ref_v", "temp_c", "die_pf")},
        raw_kd_span=span(v[1] for v in k),
        projection_samples=len(k),
        clipped_intervals=sum(1 for v in k if not 0 <= v[1] <= 1),
        kcl_integrator_delta_ns=mismatch,
        sensitivity_cases=len(rows),
        nominal_rail_case=exact,
        corner_sensitivity=electrical,
    )


def series_window(bus, rails, offset, far_pf, nominal):
    # Independent of ELDO. Treat the MCU as capable of pulling all
    # the way to its ground instantaneously. Only the far capacitance
    # sees the full damping. The rest of 120 pF is on the near side.
    lo, hi = rails
    need(
        0 <= offset < lo * 0.1 and 0 < far_pf <= bus["bus_pf"] and nominal > 0,
        "exposure",
    )
    a, b = 0.99 * 0.9945, 1.01 * 1.0055
    rp = bus["pull_ohm"]
    wire = max(bus["wire_ohm"])
    leak = bus["total_leakage_ua"] * 1e-6
    ideal = 20 * hi / 5.5

    # Clearance versus device-ground mismatch and *minimum* threshold
    # swing at the most demanding independent minimum fall-time corner.
    def bound(rs):
        r = a * rs
        g = 2 * offset + leak * r
        return far_pf * 0.001 * r * log((0.7 * lo + g) / (0.3 * lo + g))

    def low(rs):
        r = b * rs + wire
        vout = 0.4 + offset
        v = vout + (hi + leak * rp * a - vout) * r / (rp * a + r)
        return 0.2 * lo - v - offset

    def high(rs):
        return lo - offset - leak * (rp * b + wire + b * rs) - 0.9 * hi

    def rise(rs):
        # Single capacitor at the end of the complete series path.
        r = rp * b + wire + b * rs
        final = lo - offset - leak * r
        need(final > 0.7 * hi, "rail cannot reach high")
        return r * 0.001 * bus["bus_pf"] * log((final - 0.3 * hi) / (final - 0.7 * hi))

    def lower(rs):
        return bound(rs) >= ideal

    def upper(rs):
        return min(low(rs), high(rs), 300 - rise(rs)) >= 0

    need(upper(0), "fitted noise or rise margin")
    x, y = 0, 1000000
    need(not upper(y / 1000) and lower(y / 1000), "search span")
    while y > x + 1:
        mid = (x + y) // 2
        if upper(mid / 1000):
            x = mid
        else:
            y = mid
    ceiling = x / 1000
    x, y = 0, 1000000
    while y > x + 1:
        mid = (x + y) // 2
        if lower(mid / 1000):
            y = mid
        else:
            x = mid
    base = y / 1000
    return dict(
        far_load_pf=far_pf,
        each_reference_offset_v=offset,
        min_for_remote_fall_ohm=base,
        max_for_noise_and_lumped_rise_ohm=ceiling,
        overlaps=base <= ceiling,
        probe_nominal_ohm=nominal,
        margins_at_probe=dict(
            remote_fall_ns=bound(nominal) - ideal,
            noise_low_v=low(nominal),
            noise_high_v=high(nominal),
            lumped_rise_ns=300 - rise(nominal),
        ),
    )


def controls(d, lines, bus, one_model):
    def expect(label, fn):
        try:
            fn()
        except ValueError:
            return label
        raise AssertionError(label)

    bad = d["mux"]["selected"]
    m = one(i for i in bad if i["unit"].startswith("I2C"))
    pin = m["assignments"]["SCL"]
    invalid = [s.replace(" " + pin["pin"] + " ", " INVALID ") for s in lines]
    tests = [
        expect("pin", lambda: pins(invalid, d, bus)),
        expect("speed", lambda: read_model(lines, "00", 0)),
        expect(
            "nonphysical_load", lambda: series_window(bus, [3.201, 3.399], 0, 121, 100)
        ),
        expect(
            "singular",
            lambda: coefficients(dict(one_model, traces=[one_model["traces"][0]] * 2)),
        ),
        expect(
            "source",
            lambda: read_model(
                [s.replace("Model_type I/O", "Model_type Input") for s in lines],
                "01",
                0,
            ),
        ),
        expect(
            "wide_reference", lambda: series_window(bus, [3.201, 3.399], 0.15, 100, 100)
        ),
    ]
    return tests


def run(d, books, lines, series, mutate):
    f = inspect(d, books)
    need(f["substitution"]["fitted"], "fitted package")
    bus = f["bus"]
    links = pins(lines, d, bus)
    rails = d["timing"]["contract"]["limits"]["rail_v"]
    samples = []
    for code, col in product(("01", "10", "11"), range(3)):
        m = read_model(lines, code, col)
        samples.append(
            dict(
                fitted=sweep(m, bus, links, rails, 0),
                counterfactual=sweep(m, bus, links, rails, series),
            )
        )

    def summarize(key):
        items = [row[key] for row in samples]
        return dict(
            cases=sum(row["sensitivity_cases"] for row in items),
            fall_range_ns=span(
                v for row in items for v in row["corner_sensitivity"]["fall_ns"]
            ),
            min_fall_slack_ns=span(
                v
                for row in items
                for v in row["corner_sensitivity"]["min_fall_slack_ns"]
            ),
            max_integrator_delta_ns=max(
                row["kcl_integrator_delta_ns"] for row in items
            ),
            settling_400mv_ns=span(
                v for row in items for v in row["corner_sensitivity"]["t400mv_ns"]
            ),
        )

    return dict(
        schema="F0-IBIS-sensitivity/1",
        qualified=False,
        measured=False,
        ibs_url="https://www.st.com/resource/en/ibis_model/stm32f0_ibis.zip",
        archive_sha256=ARCHIVE,
        member=MEMBER,
        member_sha256=MODEL,
        model_group=GROUP,
        pins=links,
        rails_v=rails,
        pull_ohm=bus["pull_ohm"],
        bus_pf=bus["bus_pf"],
        assumed_leak_ua=bus["total_leakage_ua"],
        fitted=summarize("fitted"),
        series_nominal_ohm=series,
        counterfactual=summarize("counterfactual"),
        samples=samples,
        series_window=[
            dict(
                series_window(dict(bus, pull_ohm=pull), rails, g, cap, probe),
                pull_ohm=pull,
            )
            for g, cap, (pull, probe) in product(
                [0.0, 0.01, 0.025, 0.05],
                [100.0, 110.0],
                [(bus["pull_ohm"], series), (2200, 165)],
            )
        ],
        rejected=controls(d, lines, bus, m) if mutate else [],
        limitations=[
            "ST ELDO I/O model. No dedicated open-drain V-T, guaranteed receiver thresholds, OSPEED bit mapping or silicon accuracy.",
            "Two-fixture PWL reconstruction. Clamp terms near rail neglected. Pulldown weight clipped to [0,1] and pullup removed.",
            "Sensitivity only. Process columns projected unchanged onto independent board rail and load corners, not production bounds.",
            "All 120 pF lumped once. The fixture C_comp is used only in coefficient extraction. Lead inductance and near/far split omitted in dynamics.",
            "No board or BOM change. Hypothetical series part assumes pull-up on remote side. Remote falling only, no pin-side qualification.",
            "No proof of target ACK, actual data service, mounted oscillator or full I2C compliance.",
        ],
    )


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--package", required=True, type=Path)
    p.add_argument(
        "--library", type=Path, default=Path(__file__).resolve().parents[1] / "library"
    )
    p.add_argument("--ibis", required=True, type=Path)
    p.add_argument("--series-ohm", type=float, default=120)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--mutate", action="store_true")
    a = p.parse_args()
    need(isfinite(a.series_ohm) and 0 < a.series_ohm, "series domain")
    d, proof = packet(a.package)
    report = run(d, catalogs(a.library, None), source(a.ibis), a.series_ohm, a.mutate)
    report["inputs"] = proof
    report["script_sha256"] = sha(Path(__file__))
    with a.out.open("x", encoding="utf8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")
    print(
        proof["revision"],
        report["fitted"]["fall_range_ns"],
        report["counterfactual"]["fall_range_ns"],
        len(report["rejected"]),
    )


if __name__ == "__main__":
    main()
