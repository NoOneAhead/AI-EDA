"""Open-loop electrical port records; no embedded code or motor simulation."""

from complete_028 import *


def bank(energy, n=1, repeats=1, sink=0, brake=False, initial=25.2):
    q = dict(
        op="regeneration",
        detail=True,
        step_s=2e-6,
        initial_v=initial,
        cap_f=220e-6 * n * 0.8,
        esr=0.035 / n,
        max_v=3.3 * 28.7 / 38.7 * 11,
        reverse_block=not sink,
        supply_sink_w=sink,
        pulses=[dict(s=0.001, j=energy), dict(s=0.004, j=0)] * repeats,
    )
    if brake:
        q.update(brake=dict(threshold_v=25.5, max_w=25, ohm=30))
    return q


def regen():
    rows = []
    for name, r in [("E", R), ("F", read(B / "F/system.json")["requirements"])]:
        for repeat in [1, 5]:
            for label, k, p, b in [
                ("single", 1, 0, False),
                ("bank", 2, 0, False),
                ("four", 4, 0, False),
                ("bidirectional", 1, 15, False),
                ("brake", 1, 0, True),
            ]:
                q = bank(r["regeneration_j"], k, repeat, p, b)
                v = run(q)
                d = O / "E" / f"{name}-{repeat}-{label}.json"
                save(d, dict(request=q, result=v))
                rows.append(
                    dict(
                        source=name,
                        path=d.as_posix(),
                        repeats=repeat,
                        option=label,
                        compatible_with_reverse_block=not p,
                        **v["summary"],
                    )
                )
    save(O / "E/regeneration.json", rows)


def tree(driver, supply, amp, external=False):
    def load(name, i, p=None):
        return dict(id=name, mean_a=i, peak_a=i if p is None else p)

    def node(
        id,
        parent,
        mpn,
        v,
        cap,
        lim,
        path,
        loads,
        eff=1,
        iq=0,
        ripple=0.05,
        linear=False,
        lower=1,
        upper=36,
    ):
        return dict(
            id=id,
            parent=parent,
            mpn=mpn,
            v=v,
            min_v=0.95 * v,
            min_input_v=lower,
            max_input_v=upper,
            eff=eff,
            linear=linear,
            iq_a=iq,
            cap_f=cap,
            limit_a=lim,
            path_ohm=path,
            loads=loads,
            ripple_pp_v=ripple,
            ramp_s=0.003,
        )

    rails = []
    if not external:
        rails.append(
            node(
                "V12",
                "BUS",
                "TSR1-24120",
                12,
                1e-6,
                1,
                0.04,
                [load("monitor", 0)],
                0.90,
                0.002,
                lower=15,
            )
        )
    rails.extend(
        [
            node(
                "VDRV",
                "BUS" if external else "V12",
                "external" if external else "LM2940T-10.0/NOPB",
                10,
                51e-6,
                1,
                0.08,
                [
                    load("drive", -driver["mean_a"], driver["peak_a"]),
                    load("bias", 0.003),
                ],
                iq=0 if external else 0.010,
                linear=not external,
                lower=11,
                upper=26,
            ),
            node(
                "V5",
                "BUS",
                "external" if external else "TSR1-2450",
                5,
                12e-6,
                1,
                0.08,
                [
                    load("sensors", amp * 3),
                    load("encoder", 0.05, 0.10),
                    load("RS485", 0.020, 0.04),
                ],
                1 if external else 0.88,
                0 if external else 0.002,
                lower=6.5,
            ),
            node(
                "V33",
                "V5",
                "TLV75533PDBVR",
                3.3,
                20e-6,
                0.5,
                0.09,
                [
                    load("MCU", 0.05, 0.075),
                    load("CAN", 0.02, 0.065),
                    load("logic", 0.028, 0.05),
                    load("reference", 0.002),
                ],
                iq=0.0001,
                linear=True,
                lower=3.6,
                upper=5.5,
            ),
        ]
    )
    return dict(
        op="power_tree",
        source="BUS",
        source_v=supply,
        rails=rails,
        detail=True,
        basis="TSR 1 efficiency at high line approximated, ramp/ripple, coincident loads, ESR, lead resistance and peak demand conditional. External rails represented by ideal isolated power budgets.",
    )


def aux():
    y = read(O / "F/choice.json")
    a = read(O / "F/search" / y["id"] / "result.json")
    rows = []
    for kind, p in [("low", 6e-4), ("inline", 0.0025), ("hall", 0.006)]:
        driver = read(O / f"B/{kind}/result.json")["cycle"]["ledger"]["branches"][
            "drive_supply"
        ]
        for external in (True, False):
            for supply in [22.8, 24, 25.2]:
                q = tree(driver, supply, p, external)
                v = run(q)
                rows.append(
                    dict(
                        kind=kind, external=external, supply=supply, request=q, result=v
                    )
                )
    q = tree(a["cycle"]["ledger"]["branches"]["drive_supply"], 24, 0.0025)
    save(P / "tree.json", q)
    save(O / "E/supplies.json", rows)
    save(O / "E/selected.json", run(q))


def ac(level, periods=1):
    from math import sin, cos, pi

    cycles = []
    f = 50
    w = 2 * pi * f
    T = 1 / R["hz"]
    n = round(R["hz"] / f)
    for j in range(n * periods):
        phases = [w * (j + 0.5) * T - k * 2 * pi / 3 for k in range(3)]
        drive = level(j / n) if callable(level) else level
        emf = [R["external_emf_factor"] * sin(t) for t in phases]
        v = [
            12 + e + drive * (0.3 * sin(t) + 0.001 * w * cos(t))
            for e, t in zip(emf, phases)
        ]
        assert 0 < min(v) <= max(v) < 24
        starts = [(1 - u / 24) * T / 2 for u in v]
        edges = sorted(set([0, *starts, *[T - s for s in starts], T]))
        z = []
        for x, y in zip(edges, edges[1:]):
            if y - x < 1e-17:
                continue
            z.append(
                dict(
                    s=y - x,
                    terminal_v=[24 if a < (x + y) / 2 < T - a else 0 for a in starts],
                    emf_v=emf,
                )
            )
        cycles.append(dict(segments=z))
    return cycles


def record(cycles, init):
    return dict(
        op="electrical_record",
        detail=True,
        bus_v=24,
        load_h=0.001,
        load_ohm=0.3,
        threshold_a=R["peak_a"],
        tolerance_a=0,
        fundamental_hz=50,
        initial_a=init,
        cycles=cycles,
    )


def direct(q):
    # Independent RK4 in the original three coordinates, not the analytic RL kernel.
    i = q["initial_a"]
    end = []
    r = q["load_ohm"]
    l = q["load_h"]
    for cycle in q["cycles"]:
        for z in cycle["segments"]:
            u = [a - b for a, b in zip(z["terminal_v"], z["emf_v"])]
            mean = sum(u) / 3
            h = z["s"] / 4
            for j in range(3):
                for _ in range(4):
                    k1 = (u[j] - mean - r * i[j]) * h / l
                    k2 = k1 - 0.5 * h * r * k1 / l
                    k3 = k1 - 0.5 * h * r * k2 / l
                    k4 = k1 - h * r * k3 / l
                    i[j] += (k1 + 2 * k2 + 2 * k3 + k4) / 6
        end.append(i.copy())
    return end


def long():
    t = 1 / R["hz"]
    n = round(R["peak_s"] / t)
    q0 = R["peak_a"]
    start = [q0, -q0 / 2, -q0 / 2]

    def piece(dt, u):
        return dict(s=dt, terminal_v=u, emf_v=[0, 0, 0])

    duty = q0 * 0.3 * 1.5 / 24
    data = {
        "dc": [dict(segments=[piece(t, [q0 * 0.45, 0, 0])])] * n,
        "pulse": [
            dict(
                segments=[
                    piece((1 - duty) * t / 2, [0] * 3),
                    piece(t * duty, [24, 0, 0]),
                    piece((1 - duty) * t / 2, [0] * 3),
                ]
            )
        ]
        * n,
        "rated": ac(R["rms_a"] * math.sqrt(2)),
        "light": ac(0.5),
        "sequence": ac(lambda f: 0 if f < 0.25 or f > 2.5 else 0.5 if f < 1 else 3, 3),
    }
    rows = {}
    for name, cycles in data.items():
        q = record(cycles, start if name in ["dc", "pulse"] else [0, 0, 0])
        if name in ["rated", "light"]:
            # Fixed point of the linear period map. It is not a steady-state shortcut for switching losses.
            first = run(q)
            q["initial_a"] = [
                x / -math.expm1(-0.3 / 0.001 / 50) for x in first["cycles"][-1]["end_a"]
            ]
        v = run(q)
        assert v["ok"]
        other = direct(deepcopy(q))
        err = max(
            abs(x - y)
            for a, b in zip(other, v["cycles"], strict=True)
            for x, y in zip(a, b["end_a"])
        )
        assert err < 1e-7
        rows[name] = dict(rk4_max_a=err, **v["summary"])
        save(O / f"E/records/{name}.json", dict(request=q, result=v, reference=other))
    save(O / "E/long.json", rows)
    print(rows["rated"], rows["dc"])


def package():
    # Uncalibrated thermal interface network. A proxy source node, never Tj.
    loss = read(O / "C/ideal/1050/history.json")[-1]["entry_w"]
    examples = []
    for sink in [None, 20, 8]:
        nodes = [
            dict(name=n, j_k=c, initial_c=30)
            for n, c in zip(
                ["source", "lead", "land", "tab", "sheet", "air_path"],
                [0.02, 0.04, 0.05, 0.15, 2, 0.4],
            )
        ]
        nodes[4]["boundary"] = dict(temp_c=30, k_w=23)
        nodes[0]["boundary"] = dict(temp_c=30, k_w=300)
        if sink:
            nodes[5]["boundary"] = dict(temp_c=30, k_w=sink)
        q = dict(
            op="thermal_network",
            nodes=nodes,
            links=[
                [0, 1, 1.2],
                [1, 2, 0.25],
                [0, 3, 0.8],
                [3, 4, 0.25],
                [2, 4, 3],
                [3, 5, 1.8],
            ],
            step_s=0.005,
            power=[
                dict(duration_s=0.1, w=[loss if j % 5 else loss * 2, 0, 0, 0, 0.6, 0])
                for j in range(600)
            ],
            detail=True,
            basis="Declared thermal interface scenarios only. Multiple contacts, solder and TIM paths. No die or fixture calibration.",
        )
        examples.append(dict(request=q, result=run(q)))
    save(O / "C/interfaces.json", examples)


if __name__ == "__main__":
    for n in sys.argv[1:]:
        globals()[n]()
