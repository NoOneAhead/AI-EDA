"""Integrate exported samples independently and compare ledger and layout identities."""

from system_027 import emit, O, save, read
from common_024 import EXE, sha
import numpy as np


def verify():
    items = []
    for path in [
        "B/7/12",
        "B/27/12",
        "C/conditioned/0",
        "C/conditioned/7",
        "E/mid/56/2",
        "F/feedback/2",
    ]:
        p = O / path
        q = read(p / "request.json")
        v = read(p / "result.json")
        a = np.load(p / "trace.npz")["power"]
        c = v["cycle"]
        l = c["ledger"]
        b = l["branches"]
        t = a[:, 0]
        assert t[0] == 0 and t[-1] == c["period_s"] and (np.diff(t) > 0).all()

        def rms(x):
            return np.sqrt(np.trapezoid(x * x, t) / t[-1])

        if path.startswith("B"):
            n = c["names"]
            current = a[:, n.index("@snub_l") + 1]
            dv = a[:, n.index("hd") + 1] - a[:, n.index("rc") + 1]
            r = q["snubber"]["r_ohm"]
            w = np.trapezoid(dv * dv / r, t) / t[-1]
            e = rms(current) ** 2 * r
            name = "snub_r"
            z = dict(
                from_voltage_w=w,
                from_current_w=e,
                branch_w=b[name]["w"],
                rms_a=rms(current),
                kcl=np.max(abs(dv / r - current)),
                bins_j=b[name]["interval_j"],
                surge_w=b[name]["max_w"],
            )
            assert np.isclose(e, w, rtol=1e-6) and np.isclose(
                w, b[name]["w"], rtol=1e-6
            )
            job = read(p / "heat.json")["request"]
            identity = emit(job, p.parent / "hardware")["revision"]
            assert v["extraction"]["revision"] == identity
        else:
            cur = a[:, [6, 16, 26]]
            z = dict(
                rms_a=[rms(i) for i in cur.T],
                kcl=np.max(abs(cur.sum(axis=1))),
                high_low_v=v["peaks_v"],
                ripple_pp_v=np.ptp(a[:, 1] - a[:, 2]),
                bootstrap_v=[b[f"{i}bootstrap"]["v"] for i in range(3)],
            )
            assert np.allclose(
                z["rms_a"], [b[f"{i}phase"]["rms_a"] for i in range(3)], rtol=1e-6
            )
            assert z["kcl"] < 1e-6
        z.update(
            path=path,
            points=len(t),
            positive_input_w=l["input_w"],
            export_w=l["export_w"],
            heat_w=l["heat_w"],
            error_j=l["error_j"],
            delta_j=l["delta_j"],
            limit_j=l["limit_j"],
        )
        print(path, z["kcl"], z["rms_a"])
        items.append(z)
    save(
        O / "accounting.json",
        dict(
            engine=sha(EXE),
            rows=items,
            scope="Independent quadrature on the solver time axis, not an independent device model.",
        ),
    )


if __name__ == "__main__":
    verify()
