"""Independent sinusoidal ODE and complex feedback checks; conditional model errors, no hardware."""

from pathlib import Path
import tempfile
import numpy as np
from lab_015 import DUT, OUT, CONDITIONS, lab, capture, channel, run, dump


def response(d, mode):
    step = 1e-5
    volt = mode == "tran"
    params = dict(
        CONDITIONS,
        stimulus="archived 78.26237921249263 Hz sine"
        if volt
        else "linear frequency response",
    )
    if volt:
        params["window_s"] = [0, 0.025]
        a = dict(
            op="tran", method="trap", step=step, stop=0.025, out="OUT", waveform=True
        )
    else:
        params["frequency_hz"] = [10, 1000]
        a = dict(op="ac", start=10, stop=1000, points=101, out="OUT", waveform=True)
    z = lab("simulate", dut=DUT, analysis=a, conditions=params, out=d / "p")
    assert z["status"] == "predicted"
    tau = 0.001
    gain = -100000 / 47010
    if volt:
        t = np.arange(2501) * step
        omega = 2 * np.pi * 78.26237921249263
        b = omega * tau
        # Solution of tau dy/dt+y = gain*A*sin(omega*t) with y(0) = 0.
        u = 1.65 + 0.35 * gain * (
            np.sin(omega * t) - b * np.cos(omega * t) + b * np.exp(-t / tau)
        ) / (1 + b * b)
        data = np.column_stack([t, u])
        channels = [channel()]
        cases = [("OUT", "V", 1)]
    else:
        hz = np.geomspace(10, 1000, 101)
        tf = gain / (1 + 2j * np.pi * tau * hz)
        data = np.column_stack([hz, abs(tf), np.angle(tf, deg=True) - 360])
        channels = [
            channel(id="magnitude", unit="V/V"),
            channel(id="phase", unit="deg", sigma=0.02),
        ]
        cases = [("magnitude", "V/V", 1), ("phase", "deg", 2)]
    f = d / "capture.bin"
    data.astype("<f8").tofile(f)
    run(
        capture(
            f,
            d / "r",
            implicit_time=False,
            channels=channels,
            conditions=params,
            rate_hz=1 / step,
            bandwidth_hz=1000,
            axis="time_s" if volt else "frequency_hz",
            evidence_source="independent_simulation",
        )
    )
    rows = []
    for name, unit, col in cases:
        r = lab(
            "report",
            prediction=d / "p",
            observation=d / "r",
            channel=name,
            column=col,
            unit=unit,
            out=d / name,
        )
        assert r["status"] == "within_screen", r
        rows.append(r)
    return rows


def main():
    out = {}
    for k in ["tran", "ac"]:
        with tempfile.TemporaryDirectory() as tmp:
            out[k] = response(Path(tmp), k)
    tcr = []
    for t in (-20, 25, 70):
        for sign in (-1, 1):
            c = dict(
                CONDITIONS,
                temp_c=t,
                assumed_tc_per_k=dict(R3=sign * 25e-6, R4=-sign * 25e-6),
            )
            r = lab("simulate", dut=DUT, conditions=c)
            delta = 25e-6 * (t - 25) * sign
            ideal = -100000 * (1 - delta) / (47000 * (1 + delta) + 10)
            actual = r["metrics"]["gain"]
            assert abs(actual - ideal) < 0.0002, (actual, ideal)
            tcr.append(dict(temp=t, sign=sign, ideal=ideal, model=actual))
    out["tcr_bound_scenarios"] = tcr
    dump(OUT / "signals.json", out)
    print([(k, [x["max_abs"] for x in out[k]]) for k in ("tran", "ac")])


if __name__ == "__main__":
    main()
