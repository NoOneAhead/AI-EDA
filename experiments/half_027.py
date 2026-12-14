"""High-fidelity DPT gates and continuous RC heating use disjoint stimuli."""

from cycles_027 import *
from robust_026 import setup


def dpt(j):
    q = setup(7, j)
    q["candidates"][0]["snubber"]["c_f"] = 4.7e-9
    v = run(q, strict=False)
    z = v.get("trials", [v])[0]
    save(O / f"B/27/dpt/{j}.json", dict(request=q, trial=z))
    return dict(
        corner=j,
        ok=z.get("ok", False),
        limits=q["limits"],
        metrics=z.get("metrics"),
        violations=z.get("violations"),
        error=z.get("error"),
    )


def powers(pair):
    i, j = pair
    p = O / f"B/{i}/{j}"
    q, v = read(p / "request.json"), read(p / "result.json")
    c = v["cycle"]
    l = c["ledger"]
    b = l["branches"]
    s = b["snub_r"]

    def heat(*names):
        return sum(b[n]["w"] for n in names)

    job = read(B / "C/hardware/7/thermal-request.json")
    job["text"] = q["text"]
    a = job["conditions"]
    del a["devices"]
    a.update(
        ambient_c=max(30, q["temp_c"]),
        field=False,
        flux=False,
        basis="Full-cycle dissipative work at declared device temperature plus DC 3 A copper envelope. Proxy board temperature only.",
        watts=dict(
            QH0=heat("hi_channel", "hi_body"),
            QL0=heat("lo_channel", "lo_body"),
            CIN0=heat("esr"),
            RS0=heat("shunt"),
            Rsn=s["w"],
            Csn=s["rms_a"] ** 2 * q["snub_esr_ohm"],
            RL0=heat("lo_series"),
            RH0=heat("hi_series"),
            DH0=heat("hi_pull"),
            DL0=heat("lo_pull"),
            U0=heat("hi_up", "hi_down", "lo_up", "lo_down", "drive_r", "boot_d"),
        ),
    )
    r = run(job, strict=False)
    if not r.get("ok"):
        raise ValueError(str(r)[:200])
    assert r["revision"] == v["extraction"]["revision"]
    z = r["results"][0]
    save(p / "heat.json", dict(request=job, thermal=z))
    rated = 0.125 * max(0, min(1, (155 - a["ambient_c"]) / 85))
    return dict(
        id=i,
        corner=j,
        passed=c["ok"] and s["w"] <= q["limits"]["snubber_w"],
        pss_w=s["w"],
        rms_a=s["rms_a"],
        peak_w=s["max_w"],
        effective_f=q["snubber"]["c_f"] * q["snub_cap_scale"],
        volts=b["snub_c"]["v"],
        startup_j=c["startup"]["branches"]["snub_r"]["j"],
        rise_k=z["temperature_c"]["Rsn"] - a["ambient_c"],
        derated_w=rated,
        average_margin_w=rated - s["w"],
        pulse_margin=None,
        ripple_rating=None,
        measured=False,
    )


def main():
    with ThreadPoolExecutor(5) as pool:
        save(O / "B/dpt.json", list(pool.map(dpt, range(16))))
        save(
            O / "B/snubber.json",
            list(pool.map(powers, [(i, j) for i in [7, 27] for j in range(16)])),
        )


if __name__ == "__main__":
    main()
