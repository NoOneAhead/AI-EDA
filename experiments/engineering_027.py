"""Closed loop on the board temperature proxy, no package/qualification inference."""

from cycles_027 import (
    scenario,
    execute,
    run,
    save,
    read,
    B,
    O,
    Path,
    ThreadPoolExecutor,
)
from boards_027 import stage
import math


def plant(text, vdc=24, rg=47, temp=30, emf=1):
    q = scenario(0)
    q.update(
        text=text,
        rg_ohm=rg,
        rg_high_ohm=rg,
        conditioned=True,
        bus_v=vdc,
        temp_c=temp,
        reservoir=dict(
            site="CBUS",
            mpn="EEUFR1H221",
            esr_ohm=0.035,
            c_f=220e-6,
            basis="Terminal shunt, scenario ESR, no external cable or regenerative clamp dynamics.",
        ),
    )
    for p in q["phases"]:
        p["emf_v"] *= emf
    q["pss"]["cycles"] = 28
    return q


def heat(q, v, amps=3, ambient=30):
    a = read(B / "D/pcb4/hardware/thermal-request.json")
    a["text"] = q["text"]
    t = a["conditions"]
    for s in ["devices", "switching"]:
        del t[s]
    t.update(
        ambient_c=ambient,
        basis="Period-integrated heat sources. Simultaneous static envelope for copper (no duplicate loop R), ambient convection. Gate series R includes gate copper. No junction model. Input Schottky Vf assumed 0.45V at the declared input budget. POR and small logic excluded.",
    )
    for x in t["flows"]:
        x["amps"] *= amps / 3
    l = v["cycle"]["ledger"]["branches"]
    w = {}
    if "reservoir" in q:
        t["flows"][0]["from"] = "JPRE.2"
        t["flows"].extend(
            [
                {"from": "JB.1", "to": "DREV.2", "amps": amps},
                {"from": "DREV.1", "to": "JPRE.1", "amps": amps},
            ]
        )
        w.update(
            CBUS=l["reservoir_r"]["w"], DREV=0.45 * amps, RBLEED=q["bus_v"] ** 2 / 1e4
        )
        if "CBUS2 =" in q["text"]:
            w["CBUS"] *= 0.5
            w["CBUS2"] = w["CBUS"]
    for i in range(3):

        def watts(*names):
            return sum(l[str(i) + n]["w"] for n in names)

        for side, k in [("H", "hi"), ("L", "lo")]:
            w[f"Q{side}{i}"] = watts(k + "_channel", k + "_body")
            w[f"R{side}{i}"] = watts(k + "_series")
            w[f"D{side}{i}"] = watts(k + "_pull")
        w["U" + str(i)] = watts(
            "hi_down", "hi_up", "lo_down", "lo_up", "boot_d", "drive_r", "boot_bleed"
        )
        w["RS" + str(i)] = watts("shunt")
        w["CIN" + str(i)] = watts("esr")
    t.update(watts=w, thermal_um=1450, h_um=1550, field=False, flux=False)
    return a


def feedback(q, d, amps=3, ambient=30, exe=None, prior=None):
    rows = []
    extra = dict(exe=exe) if exe else {}
    for k in range(6):
        path = d / str(k)
        if k == 0 and prior:
            v = read(prior / "result.json")
            save(path / "reference.json", dict(path=prior.as_posix()))
        else:
            execute(q, path, True, **extra)
            v = read(path / "result.json")
        if not v.get("cycle", {}).get("ok"):
            rows.append(dict(failure=v.get("error", "period not verified")))
            break
        a = heat(q, v, amps, ambient)
        save(path / "heat-input.json", a)
        r = run(a, strict=False, **extra)
        if not r.get("ok"):
            save(path / "heat-error.json", r)
            rows.append(dict(failure=str(r)[:175]))
            break
        z = r["results"][0]
        save(path / "thermal.json", z)
        assert r["revision"] == v["revision"]
        target = max(t for n, t in z["temperature_c"].items() if n.startswith("Q"))
        err = target - q["temp_c"]
        rows.append(
            dict(
                temperature_c=q["temp_c"],
                proxy_c=target,
                error_k=err,
                metrics=z["metrics"],
                peaks_v=v["peaks_v"],
                converged=abs(err) < 0.15,
                within_ratings=v["ok"],
                revision=r["revision"],
            )
        )
        if abs(err) < 0.15:
            break
        q = dict(
            q,
            temp_c=target,
            pss=dict(
                q["pss"], initial={"names": v["cycle"]["names"], "x": v["cycle"]["end"]}
            ),
        )
    print(d, str(rows[-1])[:130], flush=True)
    save(d / "history.json", rows)
    return rows


def revised(text, rg, emf=1.32, dead_ns=450):
    q = plant(text, rg=rg, emf=emf)
    for p in q["phases"]:
        for edge in p["edges"]:
            edge[1] = dead_ns * 1e-9
    q["monitor"]["samples_s"] = [
        (base + z) * 1e-6
        for base in (9, 34)
        for z in (1.2, 4.5, 6.022 + dead_ns / 1000)
    ]
    q["basis"] = (
        "External 20kHz shifted commands, declared dead time and constant line EMFs, terminal source 24V behind input circuit. No control loop."
    )
    return q
