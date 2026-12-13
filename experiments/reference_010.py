"""Replay both locked designs and independently evaluate separated supply and reference errors."""

import base64
import itertools
import json
import sys
import zlib
from pathlib import Path
import numpy as np
import boards_090 as prev
from verify_080 import quantity
from sheet import load, dump, checked, sha
from qualify import run

ROOT = Path(__file__).resolve().parents[1]


def bind(folder):
    report = load(folder / "search.json")
    board = folder / report["candidates"][0]["id"]
    spec = load(folder / "source.intent")
    src = (board / "source.board").read_text(encoding="utf8")
    extra = json.loads(next(s[3:] for s in src.splitlines() if s.startswith("#@ ")))[
        "extra"
    ]
    (load_r,) = [v[4] for v in extra if v[:4] == ["Load", "R", "OUT", "GND"]]
    checked(quantity(spec["output"]["load"]) == load_r, "intent vs generated load")
    return spec, board, load_r


def sweep(case, context, ref=None, mode="actual"):
    _, signs, _, load_r, rail = context
    # Same enumeration order as the 0.9 stress bitmap.
    combinations = list(
        itertools.product(
            range(32),
            range(32),
            [0.99, 1.01],
            [-0.0016, 0.0016],
            [-0.0016, 0.0016],
            [-20, 70],
            [0.98, 1],
            [0.5, 2],
        )
    )
    m, d, scale, v1, v2, temp, eff, load = np.array(combinations).T
    table = np.array([signs(i) for i in range(32)])
    top, bot, rin, rf = (
        table[m.astype(int), :4]
        * (
            1
            + np.where(d.astype(int)[:, None] & (1 << np.arange(4)), 1, -1)
            * np.abs(temp[:, None] - 20)
            * 25e-6
        )
    ).T
    cap = (
        table[m.astype(int), 4]
        * (1 + np.where(d.astype(int) & 16, 1, -1) * abs(temp - 25) * 30e-6)
        * eff
    )
    dc = quantity(case["input"]["bias"])
    amp = quantity(case["input"]["peak"])
    a = 100000
    yi = 1 / (rin + quantity(case["input"]["resistance"]))
    yf = 1 / rf
    den = yf + (yi + yf) / a
    atten = load_r * load / (load_r * load + 50)
    if mode == "zero_offset":
        v1 = v2 = 0
    if mode == "matched":
        top = bot
    if mode == "nominal_supply":
        scale = np.ones_like(scale)
    if mode == "unloaded":
        atten = 1

    def calc(divider):
        mid = divider * bot / (top + bot)
        bias = (((yi + yf) * ((mid + v1) / (1 + 1 / a) + v2) - yi * dc) / den) * atten
        return {
            "gain": -yi / den * atten,
            "bias": bias,
            "cutoff": den / (2 * np.pi * cap * (1 + 1 / a)),
        }

    limits = {
        k: list(map(quantity, case["output"][k])) for k in ("gain", "bias", "cutoff")
    }
    worst = {}
    count = bad = 0
    events = {k: 0 for k in limits}
    swing = 0
    bits = bytearray()
    if ref:
        # Full temperature box, independent signs. VIN and post-regulator VCC vary separately.
        p = ref["parameters"]
        axes = (
            [(0, 0, 0, 0, 0)]
            if mode == "nominal_reference"
            else list(itertools.product([-1, 1], repeat=5))
        )
        assert p["vout_v"] == rail
    else:
        axes = [()]
    for axis in axes:
        divider = scale * rail
        if axis:
            initial, drift, line, reg, vin = axis
            start, end = p["range_c"]
            input_v = quantity(case["supply"]) * (1 + vin * 0.01)
            assert input_v >= rail + 0.5
            base = rail * (
                1
                + initial * p["tolerance"]
                + drift * (end - start) * p["box_ppm_c"] * 1e-6
                + line * (input_v - rail - 0.05) * p["line_ppm_v"] * 1e-6
            )
            # Solve Vref=base+Vnom*k*Iload with Iload=Vref/(R1+R2).
            divider = base / (1 - reg * rail * p["load_ppm_ma"] * 1e-3 / (top + bot))
            assert (divider / (top + bot)).max() < p["rated_a"]
        z = calc(divider)
        flags = np.zeros(len(m), dtype=np.uint8)
        for i, (k, (low, high)) in enumerate(limits.items()):
            slack = np.minimum(z[k] - low, high - z[k])
            j = int(np.argmin(slack))
            flags |= (slack < 0).astype(np.uint8) << i
            events[k] += int(np.count_nonzero(slack < 0))
            if k not in worst or slack[j] < worst[k]["margin"]:
                worst[k] = dict(
                    value=float(z[k][j]),
                    margin=float(slack[j]),
                    input=combinations[j],
                    reference=axis,
                )
        edge = (z["bias"] + abs(z["gain"]) * amp > rail * scale) | (
            z["bias"] - abs(z["gain"]) * amp < 0
        )
        swing += int(np.count_nonzero(edge))
        bad += int(np.count_nonzero(flags))
        count += len(flags)
        bits.extend(flags.tobytes())
    return dict(
        samples=count,
        failed=bad,
        causes=events,
        worst=worst,
        rail_crossings=swing,
        fail_map_b64_zlib=base64.b64encode(zlib.compress(bits)).decode(),
    )


def verify(exe, out):
    root = ROOT / "output/v0.9.0"
    old = load(root / "engineering.json")
    result = {}
    doc = (ROOT / "docs/boards-090.md").read_text(encoding="utf8")
    for name, number in (("sensor", 1), ("sensor_gain", 2)):
        folder = root / name
        assert run(exe, "designcheck", folder)["status"] == "verified"
        spec, board, rl = bind(folder)
        assert (
            sha((ROOT / "examples/intent" / (name + ".intent")).read_bytes())
            == old[name]["intent_sha256"]
        )
        assert (ROOT / "examples/intent" / (name + ".intent")).read_bytes() == (
            folder / "source.intent"
        ).read_bytes()
        assert (
            "B%d 负载 %s"
            % (
                number,
                spec["output"]["load"]
                .replace("Ohm", "Ω")
                .replace("MΩ", " MΩ")
                .replace("kΩ", " kΩ"),
            )
            in doc
        )
        assert f"B{number} 负载 {rl / 2000:g}、{rl / 500:g} kΩ" in doc
        report, *ctx = prev.verify_case(folder)
        assert ctx[-2] == rl and report["misses"] == 0 and len(report["corners"]) == 32
        original = old[name]["additional_scenarios"]["joint"]
        v = sweep(spec, ctx)
        assert (
            v["fail_map_b64_zlib"] == original["fail_map_b64_zlib"]
            and v["failed"] == original["failed"]
        )
        assert (
            abs(v["worst"]["bias"]["value"] - original["worst"]["bias"]["actual"])
            < 1e-10
        )
        result[name] = dict(
            load_ohm=rl,
            scan_ohm=[rl / 2, rl * 2],
            nominal=report["ranges"],
            joint=v,
            legacy=report["metrics"],
            one_factor_removed={
                k: sweep(spec, ctx, mode=k)["failed"]
                for k in ["zero_offset", "matched", "nominal_supply", "unloaded"]
            },
        )
    target = out / "reference"
    request = dict(**prev.QUERY, reference="REF3433IDBVR")
    if not target.exists():
        v = run(
            exe,
            "generate",
            ROOT / "examples/intent/sensor_gain.intent",
            json.dumps(request),
            "--out",
            target,
        )
        checked(v["status"] == "feasible", str(v))
    assert (target / "source.intent").read_bytes() == (
        root / "sensor_gain/source.intent"
    ).read_bytes()
    assert run(exe, "designcheck", target)["status"] == "verified"
    spec, new, rl = bind(target)
    report, *ctx = prev.verify_case(target)
    assert {
        ("C4" if key == "C6" else key): v for key, v in report["parts"].items()
    } == old["sensor_gain"]["after"]["parts"] and ctx[-2] == rl
    assert report["misses"] == 0 and len(report["corners"]) == 32
    ref = load(ROOT / "library/options/electrical/REF3433IDBVR.json")
    zero = sweep(spec, ctx, mode="nominal_supply")
    # Check the original 65,536 combinations at nominal VREF with actual VCC limits.
    nominal = sweep(spec, ctx, ref, mode="nominal_reference")
    assert nominal["failed"] == zero["failed"]
    full = sweep(spec, ctx, ref)
    result["candidate"] = dict(
        report=report,
        load_ohm=rl,
        nominal_reference=nominal,
        full=full,
        axes=["initial", "box", "line", "load", "VIN"],
        source=new.name,
        request=request,
    )
    dump(out / "reference.json", result)
    for k in ["sensor", "sensor_gain"]:
        print(k, result[k]["joint"]["failed"], result[k]["one_factor_removed"])
    print(
        new.name,
        nominal["failed"],
        full["samples"],
        full["failed"],
        full["worst"]["bias"],
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires checks")
    verify(*map(Path, sys.argv[1:]))
