"""Supplemental independent time, mixed-mode and rejection tests. Inputs derived before requesting solutions."""

import math
import re

import numpy as np
from cluster_019 import emquery
from common_019 import CFG, EXE, OUT, digest, physics, read, save


def time_cases():
    rows = []
    f = np.arange(257) * 5e7
    for z in [25, 45, 50, 75]:
        for r in [10, 22, 33, 50]:
            q = dict(
                op="sparam",
                z0=z,
                hz=f.tolist(),
                chain=[dict(kind="series", r_ohm=r)],
                rise_s=4e-10,
                time=True,
                detail=True,
            )
            n = len(f) * 2 - 1
            # Independent analytic convolution of a smoothed step with a purely resistive two-port.
            sigma = q["rise_s"] / 2.5631
            t = (np.arange(n) + 0.5) / f[1] / n
            unit = np.array(
                [0.5 * math.erfc((4 * sigma - x) / (sigma * math.sqrt(2))) for x in t]
            )
            a = physics(None, q)["time"]
            error = max(
                float(max(abs(unit * gain - np.asarray(a[k]))))
                for k, gain in [
                    ("tdr_gamma", r / (2 * z + r)),
                    ("tdt_v", z / (2 * z + r)),
                ]
            )
            rows.append(dict(case="step", z=z, r=r, delta=error, ok=error < 0.001))
    for skew in [0, 1e-12, 1e-11, 2e-11, 4e-11, 7e-11]:
        for freq in [1e8, 2e9, 5e9]:
            # Independent balanced launch on two matched, uncoupled through lines.
            t = 1e-10
            samples = []
            for i in range(4):
                for j in range(4):
                    theta = 2 * math.pi * freq * (t + skew * (i % 2))
                    samples.extend(
                        [math.cos(theta), -math.sin(theta)]
                        if abs(i - j) == 2
                        else [0, 0]
                    )
            q = dict(
                op="touchstone",
                ports=4,
                detail=True,
                text="# Hz S RI R 50\n" + " ".join(map(str, [freq, *samples])),
            )
            expected = abs(math.sin(math.pi * freq * skew))
            a = physics(None, q)
            err = abs(math.hypot(*a["mixed_ddcc"][0][3][0]) - expected)
            rows.append(
                dict(
                    case="skew",
                    freq=freq,
                    skew=skew,
                    delta=err,
                    ok=err < 1e-10 and a["passive_samples"],
                )
            )
    return rows


def main():
    rows = time_cases()
    save(OUT / "time_checks.json", rows)
    print(
        "supplemental",
        len(rows),
        sum(a["ok"] for a in rows),
        max(a["delta"] for a in rows),
    )
    board = OUT / "cluster"
    data = {}
    for k in "ABCDE":
        f = board / k / "system.board"
        base = read(board / k / "emc.json")
        fine = physics(f, dict(emquery(), pitch_um=100))
        assert sorted(x["id"] for x in fine["cuts"]) == sorted(
            x["id"] for x in base["cuts"]
        )
        section = physics(
            f,
            dict(
                op="impedance",
                layers=[1, 6],
                width_um=200,
                target_ohm=50,
                detail=True,
                corners=[
                    dict(er=4.0),
                    dict(er=4.4),
                    dict(width_um=180),
                    dict(width_um=220),
                    dict(copper_um=30),
                    dict(copper_um=40),
                ],
            ),
        )
        records = read(board / k / "validation.json")
        dc = read(board / k / "pi.json")
        # Check conserved rail domains and drill/copper/readback on every branch.
        assert records["engine"] == digest(EXE)
        assert (
            records["info"]["erc"] == "pass"
            and records["external"]["cam_verified"]
            and records["readback"]["status"] == "exact_replay"
        )
        assert (
            records["external"]["placements"] == 532
            and records["info"]["parts"] == 628
            and records["info"]["nets"] == 286
        )
        source = f.read_text()
        zones = re.findall(r"(?m)^zone (N\d_VCC) (L\d) ", source)
        assert len(zones) == 4 and {x[0] for x in zones} == {
            f"N{i}_VCC" for i in range(4)
        }
        domain = sorted(re.findall(r"(?m)^net .*", source))
        if k == "A":
            netlist = domain
        assert domain == netlist
        assert len(dc["coarser"]) == 3
        audit = []
        prev = {}
        steps = dc["coarser"] + [dc]
        for i, t in enumerate(steps):
            metrics = t["numeric"]
            pins = {p["pin"]: p["drop_v"] for p in t["ports"]}
            assert (
                len(pins) == 4
                and metrics["reference_kcl_a"] < CFG["kcl_a"]
                and metrics["balance_w"] < CFG["energy_w"]
            )
            if i:
                step = max(abs(pins[x] / prev[x] - 1) for x in pins)
                assert abs(step - t["max_step"]) < 1e-10
                audit.append(step)
            prev = pins
        assert (dc["status"] == "computed") == all(
            t < CFG["max_step"] for t in audit[-2:]
        )
        data[k] = dict(
            fine=fine,
            section=section,
            measured=False,
            zones=zones,
            steps=audit,
            unknown_after=fine["metrics"]["unknown"],
        )
        print(k, dc["status"], data[k]["unknown_after"])
    save(OUT / "crosscheck.json", data)
    assert all(x["ok"] for x in rows)


if __name__ == "__main__":
    main()
