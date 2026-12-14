"""D four-terminal bidirectional shunts and E open-loop buck power stage."""

from engineering_025 import (
    board,
    archive,
    parallel,
    P,
    OUT,
    read,
    run,
    save,
    SRC,
    np,
    itertools,
    sys,
)
from cases_025 import part
from kelvin_025 import phase
from math import pi, log


def three():
    d = read(P / "D.json")
    a = board(d, OUT / "D")
    pads = {id: net for id, net, *_ in a["ir"]["pads"]}
    assert pads["JP.4"] == "VREF"
    inputs = []
    for i in range(3):
        for n, pair in [
            (f"KP{i}", [f"RS{i}.3", f"A{i}.3"]),
            (f"KN{i}", [f"RS{i}.4", f"A{i}.4"]),
        ]:
            assert sorted(p for p, net in pads.items() if net == n) == sorted(pair)
        assert pads[f"A{i}.5"] == "VREF" and pads[f"A{i}.6"] == "V5"
        q = read(P / "C.json")
        q.update(phase(d, i))
        q.update(
            op="dpt",
            bind=dict(low=f"QL{i}", high=f"QH{i}", gate_r=f"RL{i}", driver=f"U{i}"),
        )
        inputs.append((f"D/leg{i}", q))
    trials = parallel(archive, inputs)
    data = read(P / "sense.json")
    amp, sh, bc = data["amp"], data["shunt"], data["boundary"]
    one = 1 / (2 * pi * amp["bw_hz"])
    dt = bc["acquisition_us"] * 1e-6
    rows = []
    for i, tr in enumerate(trials):
        raw = read(OUT / f"D/leg{i}/result.json")
        old = run(phase(read(SRC / "D.json"), i))
        em = raw["extraction"]
        j = em["kinds"].index("sense")
        assert all(k[0] in (f"KP{i}", f"KN{i}") for k in em["paths"][j]["paths"])
        couple = em["l_h"][j][0]
        # The DC drop is bounded by the full sense loop resistance times bias.
        err = amp["bias_abs_a"] * em["r_ohm"][j][j]
        wave = np.load(OUT / f"D/leg{i}/trace.npz")["si"]
        time = wave[:, 0]
        h = np.diff(time)
        emf = couple * np.diff(wave[:, 24]) / h
        filt = 0.0
        y = []
        for u, b in zip(emf, h):
            step = (u * amp["gain"] - filt) * -np.expm1(-b / one)
            filt += np.clip(step, -b * 2e6, b * 2e6)
            y.append(filt)
        corner = []
        for temp, amps, sign in itertools.product(
            [0, 25, 70, 100], [-3, -1.5, 0, 1.5, 3], [-1, 0, 1]
        ):
            ohms = sh["r"] * (
                1 + sign * (sh["tolerance"] + abs(temp - 25) * sh["ppm"] * 1e-6)
            )
            sense = amps * ohms
            cm = abs(sense / 2) * 10 ** (-amp["cmrr_db"] / 20)
            offset = amp["offset_limit_v"] + amp["drift_v_c"] * abs(temp - 25)
            gain = amp["gain"] * (1 + sign * amp["gain_limit"])
            v = (
                bc["ref_v"]
                + sign * bc["ref_error_v"]
                + gain * (sense + sign * (offset + cm + err))
            )
            p = amps**2 * ohms
            corner.append(
                dict(
                    temp_c=temp,
                    current_a=amps,
                    corner=sign,
                    adc_v=v,
                    range_ok=0.5 < v < min(4.5, bc["adc_v"]),
                    common_mode_bound_v=cm,
                    cmrr_extrapolated=amps < 0,
                    bias_drop_v=err,
                    offset_v=offset,
                    gain=gain,
                    error_a=(v - bc["ref_v"]) / (amp["gain"] * sh["r"]) - amps,
                    shunt_w=p,
                    margin_w=sh["rated_at70_w"] - p if temp <= 70 else None,
                )
            )
        settle = 1.2 / amp["slew_v_us"] * 1e-6 + one * log(
            1.2 / (bc["adc_v"] / 2 ** (1 + bc["bits"]))
        )
        rows.append(
            dict(
                phase=i,
                old_l_h=old["l_h"][j][j],
                kelvin_l_h=em["l_h"][j][j],
                old_m_h=old["l_h"][j][0],
                mutual_h=couple,
                loop_r=em["r_ohm"][j][j],
                induced_peak_v=max(abs(emf)),
                linear_output_peak_v=max(abs(np.array(y))),
                tail_after_quiet_v=abs(y[-1]) * np.exp(-dt / one),
                settle_us=settle * 1e6,
                static_range=all(v["range_ok"] for v in corner),
                dynamic_qualified=False,
                loss_j=tr["summary"]["eon_j"] + tr["summary"]["eoff_j"],
                corners=corner,
            )
        )
    save(
        OUT / "D/measurement.json",
        dict(
            rows=rows,
            scope="Independent leg excitations, mutual emf envelope before clamp, single pole and slew screen. Saturation, reference wiring and ADC kickback unresolved. Negative common mode extrapolated.",
        ),
    )
    print([(r["static_range"], r["settle_us"], r["induced_peak_v"]) for r in rows])


def buck():
    q = read(P / "E.json")
    source = read(SRC / "A-review.json")
    em = run(dict(source, op="peec", switch_net="SW", reference="GND"))
    save(OUT / "E/extraction.json", em)
    rows = []
    for cap, wire in [(0, True), (1e-7, True), (1e-7, False)]:
        h = q["period_s"]
        u = h * q["duty"]
        wave = [[0, 0]]
        for j in range(3):
            start = (j + 0.1) * h
            wave += [
                [start, 0],
                [start + q["edge_s"], 1],
                [start + u, 1],
                [start + u + q["edge_s"], 0],
            ]
        parts = []

        def add(k, name, p, n, value, **kwargs):
            parts.append(dict(part(k, p, n, value, **kwargs), id=name))

        add("V", "bus", "src", "0", q["bus_v"])
        add("R", "port", "src", "in", q["supply_ohm"])
        add("C", "input", "in", "0", 9.4e-6)
        if cap:
            add("C", "hf", "in", "0", cap)
        if wire:
            add("R", "trace", "in", "lead", em["r_ohm"][0][0])
        if wire:
            add("L", "loop", "lead", "vin", em["l_h"][0][0])
        else:
            add("V", "short", "in", "vin", 0)
        add("V", "pwm", "p", "0", 0, pwl=wave)
        for k, p, n, cp, cn in [
            ("up", "vin", "sw", "p", "0"),
            ("down", "sw", "0", "0", "p"),
        ]:
            add(
                "S",
                k,
                p,
                n,
                0,
                cp=cp,
                cn=cn,
                ron=q["on_ohm"],
                roff=1e8,
                threshold=0.7 if k == "up" else -0.3,
                slope_v=0.035,
            )
        add("body", "freewheel", "0", "sw", 0, knee_v=0.65, rd_ohm=0.04, tau_s=0)
        add(
            "C", "outcap", "sw", "0", q["device_f"] + (em["reference_f"] if wire else 0)
        )
        add("L", "output", "sw", "out", q["output_h"])
        add("R", "load", "out", "0", q["load_ohm"])
        add("C", "filter", "out", "0", 44e-6)
        spec = dict(
            op="pulse_mna",
            parts=parts,
            method="trbdf2",
            detail=True,
            stop_s=h * 3,
            step_s=5e-9,
            rtol=0.002,
            atol=0.0002,
            min_s=1e-14,
            max_steps=120000,
        )
        ans = run(spec)
        t = np.array([w[0] for w in ans["wave"]])
        x = np.array([w[1] for w in ans.pop("wave")])
        vin, sw, port = [x[:, ans["names"].index(k)] for k in ["vin", "sw", "@bus"]]
        folder = OUT / "E" / str(len(rows))
        save(folder / "request.json", spec)
        save(folder / "result.json", ans)
        np.savez_compressed(folder / "trace.npz", time=t, state=x)
        rows.append(
            dict(
                input_f=cap,
                pcb=wire,
                vin_max=vin.max(),
                vin_min=vin.min(),
                peak_v=sw.max(),
                undershoot_v=sw.min(),
                port_pp_a=np.ptp(port),
                converged=ans["numeric"]["converged"],
            )
        )
    save(OUT / "E/compare.json", rows)
    print(rows)


if __name__ == "__main__":
    for mode in sys.argv[1:] or ["buck", "three"]:
        globals()[mode]()
