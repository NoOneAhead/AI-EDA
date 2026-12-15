"""Cross-check the selected circuit from exported PCB connections with NumPy."""
import itertools
import json
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from common_024 import EXE, enc, read, run, save, sha
from acceptance_029 import OUT

SAMPLE = Path("examples/acceptance/brief.json")


def check_geometry(v, folder, targets, rs, rl, peak):
    source = (folder / "source.board").read_text("utf8")
    assert v["design"]["text"] == source
    assert v["selected"]["source_sha256"] == sha(folder / "source.board")
    assert " at(" not in source and "pose " not in source
    verified = json.loads(subprocess.check_output([EXE, "verify", folder]))
    assert verified["status"] == v["export"]["readback"]
    sku = {s["mpn"]: s for s in v["pool"]}
    pads = {}
    for net, pins in re.findall(r"^net (\w+) = \[([^\]]+)\]", source, re.M):
        for pin in pins.split(", "):
            assert pin not in pads
            pads[pin] = net
    for net in ("IN", "GND", "OUT"):
        assert pads.pop("TP_" + net + ".1") == net
    names = sorted(set(pads.values()) - {"GND"})
    circuit = []
    for ref, mpn in re.findall(r'^([RC]\d+) = part\("[^"]+", "([^"]+)"\)', source, re.M):
        pair = (pads.pop(ref + ".1"), pads.pop(ref + ".2"))
        s = sku[mpn]
        assert ref[0] == v["profiles"][s["profile"]]["kind"]
        circuit.append((ref[0], pair, s))
    assert not pads and len(circuit) >= 2
    max_delta = 0
    margins = []
    for corner in [(0,) * len(circuit), *itertools.product((-1, 1), repeat=len(circuit))]:
        for i, (hz, lo, hi) in enumerate(targets):
            size = len(names)
            y = np.zeros((size, size), dtype=complex)
            inj = np.zeros(size)
            inj[names.index("IN")] = 1 / rs
            for name, r in [("IN", rs), ("OUT", rl)]:
                y[names.index(name), names.index(name)] += 1 / r
            checks = []
            for (kind, pair, s), offset in zip(circuit, corner, strict=True):
                incidence = np.array([int(n == pair[0]) - int(n == pair[1]) for n in names])
                value = s["value"] * (1 + offset * s["tolerance_pct"] / 100)
                adm = 1 / value if kind == "R" else 2j * np.pi * hz * value
                y += adm * np.outer(incidence, incidence)
                checks.append((incidence, s, adm))
            voltages = np.linalg.solve(y, inj)
            for basis, s, adm in checks:
                volts = peak * abs(basis @ voltages)
                assert volts <= s["rated_v"]
                if s["rated_w"] is not None:
                    assert volts**2 * adm.real / (2 if hz else 1) <= s["rated_w"]
            gain = abs(voltages[names.index("OUT")])
            assert lo <= gain <= hi
            margins.append(min(gain - lo, hi - gain) / (hi - lo))
            if not corner[0]:
                max_delta = max(max_delta, float(abs(gain - v["selected"]["gain"][i])))
    assert abs(min(margins) - v["selected"]["margin"]) < 1e-9
    assert max_delta < 1e-10
    return dict(max_gain_delta=max_delta, samples=len(margins), readback=verified["status"])


def main():
    if not __debug__:
        raise RuntimeError("requires assertions")
    low = read(SAMPLE)
    high = dict(op="passive_brief", text="无源RC网络；板尺寸30毫米x22毫米，两层，输入峰值1伏，信号源内阻120欧，负载电阻100千欧，10Hz增益0~0.15，20kHz增益0.8~1.05，最多2个元件")
    divide = dict(op="passive_brief", text="设计无源分压板，板框26mm×18mm，双层，峰值电压5V，源阻抗10Ω，负载1MΩ，直流增益0.47~0.53，最多2个元件")
    rows = []
    OUT.mkdir(parents=True, exist_ok=True)
    for request, response, rs, rl, peak in [
        (low, [(100, .9, 1.03), (100000, 0., .05)], 50, 1e6, 3.3),
        (high, [(10, 0, .15), (20000, .8, 1.05)], 120, 1e5, 1.),
        (divide, [(0, .47, .53)], 10, 1e6, 5.),
    ]:
        with tempfile.TemporaryDirectory(dir=OUT) as td:
            folder = Path(td) / "pcb"
            compact = run(request)
            assert compact["ok"] and len(enc(compact)) <= 2048, compact
            assert not compact["qualified"] and not compact["measured"]
            v = run(dict(request, detail=True), folder)
            assert compact["selected"] == v["selected"]
            independent = check_geometry(v, folder, response, rs, rl, peak)
            rows.append(dict(request=request, compact=compact, independent=independent,
                             request_bytes=len(enc(request)), response_bytes=len(enc(compact))))
            print(independent, compact["selected"], flush=True)
    rejected = {}
    for k, text in {
        "E_CONFLICT": low["text"] + "100Hz增益0至0.3",
        "E_MISSING": "双层，1000Hz增益0至1",
        "E_UNIT": low["text"].replace("50Ω", "50V"),
        "E_UNSUPPORTED": low["text"] + "必须隔离",
    }.items():
        msg = run(dict(low, text=text), strict=False)["error"]
        assert k in msg, msg
        rejected[k] = msg
    save(OUT / "brief.json", dict(engine=sha(EXE), cases=rows, rejected=rejected))


if __name__ == "__main__":
    main()
