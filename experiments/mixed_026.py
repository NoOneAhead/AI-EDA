"""p06 startup stimulus and eight-layer industrial analog ports. No common PCB is inferred."""

from field_026 import *

E = O / "E"


def main():
    a = read("examples/power24/A-review.json")
    b = read("examples/power24/E-review.json")
    b["loops"].insert(0, dict(kind="input", paths=[["J1.1", "C1.1"], ["C1.2", "J1.2"]]))
    q = dict(
        b,
        op="distributed",
        switch_net="VIN",
        reference="GND",
        plating_um=20,
        detail=True,
        mesh_um=1000,
        hz=[0, 5e5, 1e6, 5e6, 25e6, 1e8],
    )
    u = dict(
        a, op="distributed", switch_net="SW", reference="GND", mesh_um=650, detail=True
    )
    save(P / "E.json", q)
    f = run(q)
    e = run(u)
    save(E / "analog.json", f)
    save(E / "input.json", dict(request=u, result=e))
    summary = []
    for i in range(3):
        z = read(B / f"E/{i}/request.json")
        for c in z["parts"]:
            if c["id"] == "trace":
                c["value"] = e["r_ohm"][0][0]
            if c["id"] == "loop":
                c["value"] = e["l_h"][0][0]
            if c["id"] == "outcap" and i < 2:
                c["value"] = (
                    read("examples/pulse25/E.json")["device_f"] + e["reference_f"]
                )
        ans = run(z)
        w = ans.pop("wave")
        t = np.array([r[0] for r in w])
        x = np.array([r[1] for r in w])
        vin, sw, source = [x[:, ans["names"].index(k)] for k in ["vin", "sw", "@bus"]]
        current = -source
        derivative = np.diff(current) / np.diff(t)
        result = dict(
            job=z,
            result=ans,
            vin_span_v=np.ptp(vin),
            sw_peak_v=max(sw),
            port_pp_a=np.ptp(current),
            loads=[],
        )
        data = dict(time=t, state=x)
        for j, load in [(1, "100k+10k divider"), (2, "120 ohm receiver")]:
            shared = f["r_ohm"][j][0] * current[1:]
            induced = f["l_h"][j][0] * derivative
            error = (shared + induced) / (11 if j == 1 else 1)
            data[f"error{j}"] = error
            result["loads"].append(
                dict(
                    name=load,
                    return_max_v=max(abs(shared)),
                    magnetic_max_v=max(abs(induced)),
                    total_peak_v=max(abs(error)),
                )
            )
        summary.append(result)
        np.savez_compressed(E / f"{i}.npz", **data)
    save(
        E / "response.json",
        dict(
            engine=sha(EXE),
            rows=summary,
            scope="p06 terminal current replayed as 1:1 stimulus on separate J1-C1 port. Infinite impedance pickup, divider ratio, no board-to-board field or saturation model.",
        ),
    )


if __name__ == "__main__":
    main()
