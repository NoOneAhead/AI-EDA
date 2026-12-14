"""Feedback uses a new copper/terminal field inside every fixed-point iteration."""

from boards_028 import *
from engineering_027 import heat
import numpy as np
from common_024 import EXE


def diode(entry, temp, i):
    d = read(LIB / "input.json")[entry]
    if entry == "ideal":
        return max(d["reg_v"], i * d["r25"] * (1 + d["alpha"] * (temp - 25)))
    # Estimate local T dependence relative to the tabulated hot test.
    _, volts = zip(*d["max_v"])
    return (
        d["intercept"] + d["slope"] * i + np.interp(temp, *zip(*d["max_v"])) - volts[-1]
    )


def thermal(q, v, key, mesh, temp, amps, extra):
    a = heat(q, v, amps)
    a["loops"] = [
        dict(kind=f"{i}/" + l["kind"], paths=l["paths"])
        for i, z in enumerate(q["phases"])
        for l in z["loops"]
        if l["kind"] != "bootstrap"
    ]
    t = a["conditions"]
    h, k, c = mesh[:3]
    pin = "QIN.1" if key == "ideal" else "DREV.1"
    t.update(
        thermal_nodes=500000,
        thermal_um=h,
        limit=500000,
        flux_limit=500000,
        integrate="polygon",
        spread="area",
        copper_faces=True,
        refine=dict(
            pin=mesh[3] if len(mesh) > 3 else pin,
            anchored=True,
            radius_um=3800,
            factor=k,
            contact_um=c,
        ),
        basis="Cycle loss plus separate 3A copper stress. Local contact solve in feedback. Input conduction law per input.json w/ terminal temperature proxy; no junction or case boundary.",
    )
    w = t["watts"]
    del w["DREV"]
    w[pin.split(".")[0]] = float(amps * diode(key, temp, amps))
    if key == "ideal":
        w["DIR"] = q["bus_v"] * 80e-6
    count = round(q["reservoir"]["c_f"] / 220e-6)
    if count > 1:
        w["CBUS"] = v["cycle"]["ledger"]["branches"]["reservoir_r"]["w"] / count
        for j in range(2, count + 1):
            w[f"CBUS{j}"] = w["CBUS"]
    w.update(extra)
    flows = []

    def flow(x, y, z):
        flows.append({"from": x, "to": y, "amps": z})

    flow("JPRE.2", "QH0.9", amps)
    for i in range(3):
        w["A" + str(i)] = 5 * 0.0025
        r = f"RS{i}"
        if i == 0:
            flow("QH0.1", r + ".2", amps)
            flow(r + ".1", "P0.1", amps)
        else:
            flow(f"P{i}.1", r + ".1", amps / 2)
            flow(r + ".2", f"QL{i}.9", amps / 2)
            flow(f"QL{i}.1", "JB.2", amps / 2)
    an, ca = dict(
        ideal=("QIN.1", "QIN.9"), series=("DREV.2", "DREV.1"), tab=("DREV.1", "DREV.2")
    )[key]
    if key == "ideal":
        t["contacts"].append(
            dict(port=an, pins=[dict(id=f"QIN.{j}", ohm=0.0003) for j in range(1, 4)])
        )
    flow("JB.1", an, amps)
    flow(ca, "JPRE.1", amps)
    if extra:
        ig = -v["cycle"]["ledger"]["branches"]["drive_supply"]["mean_a"] + 0.003
        flow("PS12.3", "REG.1", ig + 0.01)
        flow("PS5.3", "JX.1", 0.17)
        for j in range(3):
            flow("PS5.3", f"A{j}.6", 0.0025)
            flow("REG.3", f"U{j}.1", ig / 3)
        flow("JPRE.2", "PS12.1", ((ig + 0.01) * 12 / 0.90 + 0.048) / q["bus_v"])
        flow("JPRE.2", "PS5.1", (0.1775 * 5 / 0.88 + 0.048) / q["bus_v"])
    t["flows"] = flows
    return a


def initial(v):
    return dict(names=v["cycle"]["names"], x=v["cycle"]["end"])


def feedback(q, d, key, mesh, extra=None, amps=3, prior=None, reuse=True):
    start = time.perf_counter()
    if (
        reuse
        and (d / "history.json").exists()
        and read(d / "history.json")[-1].get("converged")
        and read(d / "0/request.json") == q
    ):
        prev = read(d / "history.json")
        if list(mesh) == prev[-1]["mesh"] and read(d / "0/heat-input.json") == thermal(
            q,
            read(d / "0/result.json"),
            key,
            mesh,
            q["temp_c"],
            amps,
            extra(read(d / "0/result.json")) if callable(extra) else extra or {},
        ):
            return prev
    temp = q["temp_c"]
    history = []
    for j in range(7):
        path = d / str(j)
        if (
            j == 0
            and prior
            and (prior / "result.json").exists()
            and q == read(prior / "request.json")
        ):
            v = read(prior / "result.json")
            save(path / "request.json", q)
            save(path / "result.json", v)
            save(
                path / "reuse.json",
                dict(source=prior.as_posix(), digest=sha(prior / "result.json")),
            )
        elif (
            reuse
            and (path / "result.json").exists()
            and q == read(path / "request.json")
        ):
            v = read(path / "result.json")
        else:
            execute(q, path, True)
            v = read(path / "result.json")
        if not v.get("cycle", {}).get("ok"):
            history.append(dict(error=v.get("error", "closure")))
            break
        a = thermal(
            q, v, key, mesh, temp, amps, extra(v) if callable(extra) else extra or {}
        )
        save(path / "heat-input.json", a)
        r = run(a, strict=False)
        if not r.get("ok"):
            save(path / "heat-error.json", r)
            history.append(dict(error=str(r)[:175]))
            break
        z = r["results"][0]
        save(path / "thermal.json", z)
        assert r["revision"] == v["revision"]
        t = z["temperature_c"]
        target = max(t[n + str(i)] for n in ["QH", "QL"] for i in range(3))
        hot = "QIN" if key == "ideal" else "DREV"
        err = max(abs(target - q["temp_c"]), abs(t[hot] - temp))
        history.append(
            dict(
                mesh=mesh,
                step=j,
                temperature_c=q["temp_c"],
                input_c=temp,
                proxy_c=target,
                entry_c=t[hot],
                entry_w=a["conditions"]["watts"][hot],
                hot=max(t, key=t.get),
                metrics=z["metrics"],
                matrix=z["thermal"],
                peaks_v=v["peaks_v"],
                error_k=err,
                converged=err < 0.15,
                within_ratings=v["ok"],
                revision=v["revision"],
            )
        )
        print(d, j, round(err, 4), round(z["metrics"]["rise_k"], 5), flush=True)
        save(d / "history.json", history)
        if err < 0.15:
            break
        temp = t[hot]
        q = dict(q, temp_c=target, pss=dict(q["pss"], initial=initial(v)))
    save(d / "history.json", history)
    save(d / "elapsed.json", dict(s=time.perf_counter() - start, engine=sha(EXE)))
    if "error" in history[-1]:
        print(d, history[-1], flush=True)
    return history


meshes = [(1200, 4, 120), (1050, 6, 100), (900, 8, 80)]


def request(text, drive, caps=1):
    return convert(read(D / drive / "60.4/0/request.json"), text, "inline", caps)


def protection():
    def one(z):
        entry, mesh = z
        d = O / "C" / entry
        b, c = board("inline", entry)
        q = request(b.text(), "graph-24-1")
        base = d / str(mesh[0])
        if mesh == meshes[0]:
            s = assemble_pair(R, b, c)
            save(d / "system.json", s)
            save(d / "erc.json", run(s))
        prior = O / "B/inline" if entry == "series" else d / str(meshes[0][0]) / "0"
        return feedback(q, base, entry, mesh, prior=prior)

    with ThreadPoolExecutor(7) as pool:
        list(
            pool.map(one, [(k, h) for h in meshes for k in ["ideal", "series", "tab"]])
        )


if __name__ == "__main__":
    for n in sys.argv[1:]:
        globals()[n]()
