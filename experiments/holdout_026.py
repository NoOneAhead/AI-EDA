"""Replay a new independent hardware declaration through the frozen APIs."""

from field_026 import *
from engineering_025 import board
from freeze_026 import manifest

if __name__ == "__main__":
    before = read(O / "freeze-before.json")
    assert manifest() == before
    q = read(P / "F.json")
    path = O / "F"
    rows = []
    for mesh, sectors in [(1200, 8), (850, 12), (540, 16)]:
        job = dict(q, mesh_um=mesh, sectors=sectors)
        rows.append(dict(mesh_um=mesh, sectors=sectors, field=run(job)))
    v = rows[1]["field"]
    job = {k: q[k] for k in ["conditions", "text", "loops", "plating_um"]}
    job["op"] = "power_board"
    a = board(job, path)
    assert a["revision"] == v["revision"]
    # Small-signal terminal response of this board only. One simultaneous ramp.
    ports = v["network"]["parts"]
    for j, f in [(0, 1), (2, 0.5)]:
        ports = ports + [
            dict(
                type="I",
                id="exc" + str(j),
                p="0",
                n="p" + str(j),
                value=0,
                pwl=[[0, 0], [2e-7, 0], [1.2e-6, f], [1.6e-6, f]],
            )
        ]
    deck = dict(
        op="pulse_mna",
        parts=ports,
        step_s=1e-8,
        stop_s=1.6e-6,
        estimator="storage",
        detail=True,
    )
    pulse = run(deck, strict=False)
    current = np.array([1, 0, 0.5, 0])
    dc = np.asarray(v["r_ohm"]) @ current
    report = dict(
        request=sha(P / "F.json"),
        engine=sha(EXE),
        source=sha(O / "freeze-before.json"),
        rows=rows,
        loss_w=current @ dc,
        dc_v=dc.tolist(),
        power1_span=float(
            np.ptp([a["field"]["l_h"][0][0] for a in rows]) / v["l_h"][0][0]
        ),
        ramp_response_v=(np.asarray(v["l_h"]) @ current / 1e-6).tolist(),
        copper_only=True,
        qualified=False,
    )
    if "wave" in pulse:
        ports = [pulse["names"].index("p" + str(j)) for j in range(4)]
        assert np.max(abs(np.array(pulse["end"])[ports] - dc)) < 1e-7
        sample = min(pulse["wave"], key=lambda e: abs(e[0] - 7e-7))
        calculated = dc * (sample[0] - 2e-7) / 1e-6 + report["ramp_response_v"]
        report["ramp_check_v"] = float(
            np.max(abs(calculated - np.array(sample[1])[ports]))
        )
    save(path / "pulse.json", dict(request=deck, result=pulse))
    report["alternatives"] = []
    for method in ["trap", "trbdf2", "be"]:
        z = dict(deck, method=method, estimator="all")
        v = run(z, strict=False)
        data = dict(method=method, error=v.get("error"), numeric=v.get("numeric"))
        if "wave" in v:
            diff = []
            for t, u in v["wave"]:
                if 2.3e-7 < t < 1.17e-6:
                    theory = dc * (t - 2e-7) / 1e-6 + report["ramp_response_v"]
                    diff.append(np.max(abs(np.asarray(u)[ports] - theory)))
            data["interior_worst_v"] = float(max(diff))
            assert data["interior_worst_v"] < 1e-8
        save(path / (method + ".json"), dict(request=z, result=v))
        report["alternatives"].append(data)
    save(path / "check.json", report)
    assert manifest() == before
    print(
        report["dc_v"],
        report["power1_span"],
        pulse.get("error"),
        report.get("ramp_check_v"),
    )
