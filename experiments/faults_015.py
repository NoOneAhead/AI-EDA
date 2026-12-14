"""Black-box CLI/MCP negative cases. Each assertion operates only on disposable files."""

from pathlib import Path
import tempfile
import struct
import math
from lab_015 import EXE, OUT, DUT, EX, run, lab, capture, channel, read, dump
from bench_040 import Probe


def check(root):
    tests = []

    def reject(name, q):
        r = run(q, fail=True)
        assert r["status"] in ("error", "fail"), r
        tests.append([name, r.get("code", r.get("error", "fail"))])

    cfg = read(EX / "instrument.json")
    cfg["out"] = str(root / "transcript")
    r = run(cfg)
    z = lab("instrument", mode="replay", record=cfg["out"], view="full")
    assert z["replayed"] == r["record"] and math.isclose(
        z["log"][0]["result"]["value"], 3.3662
    )
    reject("no overwrite", cfg)
    for mode in ["live_readonly", "live_control", "offline", "unsafe"]:
        reject(mode, dict(cfg, mode=mode))
    for key in ["authorize", "device", "raw_command", "address", "commit", "promote"]:
        reject(key, dict(cfg, **{key: "synthetic"}))
    for idx, block in enumerate(["#0", "#", "#21", "#12x", "#11ab", '"unfinished']):
        reject(f"bad scpi {idx}", dict(op="scpi", response=block))
    raw = root / "in.bin"
    dst = root / "trace"
    q = capture(raw, dst)
    for name, b in [
        ("short", b"123"),
        ("nan", struct.pack("<2d", 0, float("nan"))),
        ("infinite", struct.pack("<2d", 0, math.inf)),
        ("single", struct.pack("<d", 1.0)),
    ]:
        raw.write_bytes(b)
        reject(name, q)
        assert not dst.exists()
    reject("missing template data", read(EX / "capture-template.json"))
    raw.write_bytes(struct.pack("<4d", 0, 1, 2, 3))
    reject("channel identity", dict(q, channels=[channel(net="NOT_A_TEST_NET")]))
    reject("evidence escalation", dict(q, evidence_source="calibrated_measurement"))
    reject("zero attenuation", dict(q, channels=[channel(attenuation=0)]))
    reject("duplicate channel", dict(q, channels=[channel(), channel()]))
    valid = run(q)
    assert (
        lab("inspect", record=dst, count=4, step_s=1 / 16384, shift_s=0.01)["rows"][1][
            1
        ]
        == 0.5
    )
    reject("over-read", dict(op="inspect", record=dst, start=3, count=2))
    reject("fft too long", dict(op="spectrum", record=dst, channel="OUT"))
    append = dict(
        q,
        op="append",
        previous=str(dst),
        previous_sha256=valid["record"],
        out=str(root / "next"),
    )
    reject("overlapping samples", append)
    append["start_s"] = 4 / 8192
    reject("wrong append anchor", dict(append, previous_sha256="stale"))
    ext = run(append)
    assert ext["record"] != valid["record"]
    raw.write_text("time_s,OUT\n1,1\n1,1\n")
    reject("duplicate timestamp", dict(q, format="csv", out=root / "dup"))
    raw.write_text("time_s,IN\n1,1\n2,2\n")
    reject("CSV order", dict(q, format="csv", out=root / "badcsv"))
    dump(
        raw,
        [
            [0, 1],
            [0.0001, 2],
            [0.00035, 2],
            [0.00045, 2],
            [0.00055, 0],
            [0.00065, 2],
            [0.00075, 1],
            [0.00085, 0],
        ],
    )
    dst2 = root / "json"
    r = run(dict(q, format="json", out=dst2, rate_hz=10000))
    assert r["irregular"] and r["gaps"] == 1
    reject("irregular FFT", dict(op="spectrum", fft=8, channel="OUT", record=dst2))
    for f, op in [
        ("rows.f64", dict(op="inspect", count=1)),
        ("source.bin", dict(op="replay")),
        ("record.json", dict(op="inspect")),
        ("review.sha256", dict(op="inspect")),
    ]:
        path = dst / f
        b = path.read_bytes()
        path.write_bytes(bytes([b[0] ^ 1]) + b[1:])
        reject("corrupt " + f, dict(op, record=dst))
        path.write_bytes(b)
    assert lab("replay", record=dst)["status"] == "reproduced"
    data = root / "dc"
    pred = root / "prediction"
    req = read(EX / "import.json")
    run(dict(req, out=data))
    sim = read(EX / "simulate.json")
    run(dict(sim, out=pred))
    compare = dict(
        read(EX / "report.json"),
        prediction=str(pred),
        observation=str(data),
        out=root / "html",
    )
    report = run(compare)
    assert report["status"] == "deviation"
    assert (
        lab("assess", dut=DUT, conditions=req["conditions"], capture=data)["status"]
        == "outside"
    )
    assert lab("diagnose", dut=DUT, capture=data)["top"][0] == "reference"
    reject(
        "refuse automatic assembly edit",
        dict(
            op="repair",
            dut=DUT,
            evidence=root / "html",
            evidence_sha256=report["record"],
            classification="assembly",
            out=root / "eco",
        ),
    )
    for axis in [
        "temp_c",
        "reference",
        "model_scope",
        "probe_load",
        "load_ohm",
        "window_s",
        "stimulus",
    ]:
        c = req["conditions"].copy()
        c[axis] = (
            [0, 2]
            if axis == "window_s"
            else 2000
            if axis == "load_ohm"
            else "different"
            if isinstance(c[axis], str)
            else 12
        )
        target = root / axis
        run(dict(req, conditions=c, out=target))
        z = run(dict(compare, observation=target))
        assert z["status"] == "incomparable" and "conditions." + axis in z["reasons"]
        tests.append([axis, "incomparable"])
    p = Probe(EXE)
    try:
        x, meta = p.call(
            "inspect",
            topic="experiment",
            query={"op": "instrument", "mode": "live_control"},
        )
        assert not meta["ok"], x
        x, meta = p.call(
            "inspect", topic="experiment", query={"op": "replay", "record": str(data)}
        )
        assert meta["ok"] and x["status"] == "reproduced" and not x["hardware_verified"]
    finally:
        p.close()
    return dict(
        rejected=tests,
        count=len(tests),
        virtual_replay=True,
        mcp_after_rejection=True,
        physical=False,
    )


def main():
    with tempfile.TemporaryDirectory() as name:
        result = check(Path(name))
        dump(OUT / "faults.json", result)
        print(result["count"], "negative cases")


if __name__ == "__main__":
    main()
