"""Rebuild unchanged v0.8 requirements and audit new CAM, network, corners and extra stresses."""

from collections import Counter
from itertools import product
import base64
import json
import zlib
import math
import re
import sys
from pathlib import Path
import verify_080 as independent
from verify_050 import check
from verify_stm32 import um

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "knowledge"))
from qualify import run
from sheet import load, sha, dump
from parts import decode

QUERY = dict(
    catalog="qualified",
    corners=True,
    budget=dict(parameters=5000000, candidates=1, beam=6),
)


def verify_case(folder):
    """Independent pad decoder and NumPy AC stamps, plus closed-form feedback analysis."""
    spec = load(folder / "source.intent")
    report = load(folder / "search.json")
    row = report["candidates"][0]
    board = folder / row["id"]
    bom, nets, pads = independent.decode(board)
    result = independent.analog(spec, bom, nets, row)
    conf = spec["board"]
    supplied = dict(
        size=tuple(independent.quantity(x) for x in conf["size"]),
        layers=conf["layers"],
        pads=pads,
    )
    rail = re.search(
        r"^class rail power width=([0-9.]+)mm gap=([0-9.]+)mm = (.+)$",
        (board / "source.board").read_text(encoding="utf8"),
        re.M,
    )
    assert float(rail[2]) == 0.2 and float(rail[1]) >= 0.25
    supplied.update(power_width_um=um(float(rail[1])), rail_nets=rail[3].split(","))
    result["cam"] = check(board, supplied=supplied)
    mpns = {s["Ref"]: s["MPN"] for s in bom}
    # Recover component roles from actual terminal pairs; do not assume reference numbers.
    (u,) = [ref for ref in mpns if mpns[ref] == "TLV9002IDR"]
    assert nets[u, 7] == "OUT" and nets[u, 5] == nets[u, 1] == nets[u, 2]
    midpoint, minus = nets[u, 3], nets[u, 6]

    def find(type_, a, b):
        (ref,) = [
            ref
            for ref in mpns
            if ref.startswith(type_) and {nets[ref, 1], nets[ref, 2]} == {a, b}
        ]
        return ref

    keys = [
        find("R", "VREF" if "VREF" in nets.values() else "VCC", midpoint),
        find("R", midpoint, "GND"),
        find("R", "IN", minus),
        find("R", "OUT", minus),
        find("C", "OUT", minus),
    ]
    axes = {a[1]: (j, a[2], a[3]) for j, a in enumerate(row["electrical"]["axes"])}
    assert set(keys) == set(axes) and len(axes) == 5
    result["parts"] = {k: mpns[k] for k in keys}
    for name in keys:
        id = mpns[name]
        _, v, t = axes[name]
        if id.startswith("C2012"):
            # TDK C-series capacitance code in pF and K tolerance; independent of solver axes.
            x = id[10:13]
            assert id[13] == "K"
            expected = (int(x[:2]) * 10 ** (int(x[-1]) - 12), 0.1)
        else:
            order = decode(id)
            expected = (order["nominal"], order["tolerance"])
        assert math.isclose(v, expected[0]) and t == expected[1], (
            name,
            id,
            v,
            t,
            expected,
        )
    dc, rs = map(
        independent.quantity, [spec["input"]["bias"], spec["input"]["resistance"]]
    )
    supply = independent.quantity(spec["rail"])
    load_ohm = independent.quantity(spec["output"]["load"])
    limits = {
        k: tuple(map(independent.quantity, spec["output"][k]))
        for k in ("gain", "bias", "cutoff")
    }

    def calc(values, rail=supply, vos1=0, vos2=0, output_factor=1):
        top, bot, rin, rf, cf = values
        a = 1e5
        ref = (rail * bot / (top + bot) + vos1) / (1 + 1 / a)
        yi = 1 / (rs + rin)
        yf = 1 / rf
        den = yf + (yi + yf) / a
        gain = -yi / den
        bias = ((yi + yf) * (ref + vos2) - yi * dc) / den
        cutoff = den / (math.tau * cf * (1 + 1 / a))
        return dict(gain=gain * output_factor, bias=bias * output_factor, cutoff=cutoff)

    def failures(v):
        return [k for k, (lo, hi) in limits.items() if not lo <= v[k] <= hi]

    def signs(mask):
        return [
            axes[k][1] * (1 + axes[k][2] * (1 if mask & (1 << axes[k][0]) else -1))
            for k in keys
        ]

    samples = row["electrical"]["corners"]
    assert sorted(x["mask"] for x in samples) == list(range(32))
    all_rows = []
    for s in samples:
        z = calc(signs(s["mask"]))
        missed = failures(z)
        assert (not missed) == s["in_mask"]
        assert abs(z["gain"] - s["gain"]) < 1e-8 and abs(z["bias"] - s["bias_v"]) < 1e-8
        for edge, magnitude in zip(limits["cutoff"], s["edge_magnitudes"]):
            assert (
                abs(abs(z["gain"]) / math.hypot(1, edge / z["cutoff"]) - magnitude)
                < 1e-8
            )
        all_rows.append(dict(mask=s["mask"], values=z, failed=missed))
    result.update(
        metrics=row["metrics"],
        corners=all_rows,
        limits=limits,
        misses=sum(bool(v["failed"]) for v in all_rows),
        causes=dict(Counter(k for v in all_rows for k in v["failed"])),
        ranges={
            k: [f(r["values"][k] for r in all_rows) for f in (min, max)] for k in limits
        },
    )
    nominal = [axes[k][1] for k in keys]
    result["sensitivity"] = {}
    for n, key in enumerate(keys):
        values = nominal.copy()
        values[n] *= 1 + axes[key][2]
        result["sensitivity"][key] = {
            k: x - calc(nominal)[k] for k, x in calc(values).items()
        }
    assert result["misses"] == row["metrics"]["corner_misses"]
    return result, calc, signs, failures, load_ohm, supply


def stresses(result, calc, signs, failures, load, supply):
    # Explicit what-if conditions, independent of the five tolerance axes.
    # Independent resistor drift signs allow tracking errors. The ADC series R
    # represents an external 50 ohm network beyond the feedback sense point.
    ids = list(result["parts"].values())
    assert (
        all(k.startswith("ERA") for k in ids[:4])
        and decode(ids[-1])["dielectric"] == "C0G"
    )
    summary = {}
    # Keep the original ±1% joint case. Evaluate a separate proposed ±0.5% rail budget.
    for label in (
        "rail",
        "offset",
        "temperature",
        "effective_C",
        "load",
        "joint",
        "rail_budget_0p5",
    ):
        joint = label in ("joint", "rail_budget_0p5")
        rail_error = 0.005 if label == "rail_budget_0p5" else 0.01

        def choose(name, lo, hi, base):
            return [lo, hi] if joint or label == name else [base]

        misses = Counter()
        worst = {}
        count = bad = 0
        acceptable = 1.0
        offenders = bytearray()
        for mask, drift, rail, va, vb, temp, cap, rl in product(
            range(32),
            range(32 if joint or label == "temperature" else 1),
            choose("rail", 1 - rail_error, 1 + rail_error, 1),
            choose("offset", -0.0016, 0.0016, 0),
            choose("offset", -0.0016, 0.0016, 0),
            choose("temperature", -20, 70, 25),
            choose("effective_C", 0.98, 1, 1),
            choose("load", 0.5, 2, 1),
        ):
            v = signs(mask)
            if temp != 25:
                for i in range(5):
                    v[i] *= 1 + (1 if drift & (1 << i) else -1) * (
                        30e-6 if i == 4 else 25e-6
                    ) * abs(temp - (25 if i == 4 else 20))
            v[4] *= cap
            z = calc(
                v, supply * rail, va, vb, 1 if rl == 1 else load * rl / (50 + load * rl)
            )
            fail = failures(z)
            misses.update(fail)
            count += 1
            bad += bool(fail)
            offenders.append(
                sum(1 << i for i, k in enumerate(result["limits"]) if k in fail)
            )
            if label == "joint" and rail > 1:
                # Vout is affine in the supply for this linear network.
                base = calc(v, supply, va, vb, load * rl / (50 + load * rl))["bias"]
                slope = (z["bias"] - base) / (rail - 1)
                lo, hi = result["limits"]["bias"]
                acceptable = min(acceptable, (base - lo) / slope, (hi - base) / slope)
            for k, (lo, hi) in result["limits"].items():
                slack = min(hi - z[k], z[k] - lo)
                if k not in worst or slack < worst[k]["slack"]:
                    worst[k] = dict(
                        slack=slack,
                        actual=z[k],
                        mask=mask,
                        drift=drift,
                        rail=rail,
                        offset_v=[va, vb],
                        ambient_c=temp,
                        cap_factor=cap,
                        load_factor=rl,
                    )
        summary[label] = dict(
            samples=count,
            failed=bad,
            causes=dict(misses),
            worst=worst,
            fail_bits=list(result["limits"]),
            fail_map_b64_zlib=base64.b64encode(zlib.compress(offenders)).decode(),
        )
        if label == "joint":
            summary[label]["symmetric_rail_error_fraction_bound"] = acceptable
    return summary


def main(exe, dest):
    dest.mkdir(parents=True, exist_ok=True)
    evidence = {}
    for name in ("sensor", "sensor_gain"):
        src = ROOT / "examples/intent" / (name + ".intent")
        old = ROOT / "output/v0.8.0" / name
        new = dest / name
        if not new.exists():
            print(
                name,
                run(exe, "generate", src, json.dumps(QUERY), "--out", new)["status"],
            )
        assert (
            (new / "source.intent").read_bytes()
            == src.read_bytes()
            == (old / "source.intent").read_bytes()
        )
        before = run(exe, "designcheck", old)
        after = run(exe, "designcheck", new)
        assert after["search_status"] == "feasible"
        a, *_ = verify_case(old)
        b, *context = verify_case(new)
        assert b["misses"] == 0
        extra = stresses(b, *context)
        evidence[name] = dict(
            intent_sha256=sha(src.read_bytes()),
            request=QUERY,
            legacy=before,
            current=after,
            before=a,
            after=b,
            additional_scenarios=extra,
        )
        print(
            name,
            a["misses"],
            a["causes"],
            b["misses"],
            b["ranges"],
            {k: v["failed"] for k, v in extra.items()},
        )
    dump(dest / "engineering.json", evidence)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires assertions")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
