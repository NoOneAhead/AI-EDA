"""Materialize a frozen system contract. All analyses use actual routed copper."""

from boards_027 import *
from cycles_027 import deepcopy, os
from engineering_027 import feedback, revised
import csv


def requirements():
    return dict(
        id="E24",
        basis="All parameters except the historical 24V / 3A / 20 kHz label are declared study assumptions, not customer requirements.",
        external_dead_ns=265,
        nominal_v=24,
        min_v=22.8,
        max_v=25.2,
        rms_a=2.12,
        peak_a=3,
        peak_s=0.01,
        bus_envelope_a=3,
        hz=20000,
        regeneration_j=0.002,
        ambient_c=30,
        convection_w_m2k=10,
        external_emf_factor=1.32,
        load="three-phase floating RL, 1 mH 0.3 ohm, constant finite-horizon back EMFs",
        switch="silicon N-channel",
        sensor_accuracy_a=0.10,
        encoder="differential ABZ",
        communication=["CAN", "RS485"],
        io=["isolated input", "sinking optocoupler", "0-3.3V analog"],
        max_width_mm=125,
        max_height_mm=96,
        layers=6,
        process="through vias, two copper weights",
        cost=None,
        reliability=None,
        density_a_mm2=80,
        rise_k=55,
        acquire_s=6e-6,
        qualification="open",
        board_count=2,
        frozen=[
            "mating anchors",
            "all required endpoints",
            "clock pins",
            "NC list",
            "trip chain",
            "6 us / 0.25 us / 0.5 LSB / 100 kHz",
        ],
    )


def plans(r):
    choices = []
    for rg in [33, 39, 47, 51, 56, 68, 82]:
        for um in [35, 70]:
            for width in [0.4, 0.6]:
                for caps in [1, 2]:
                    c = dict(
                        id=f"G{rg}-T{um}-W{int(width * 1000)}-C{caps}",
                        bulk_f=caps * 220e-6,
                        cap_count=caps,
                        trip_v=3.3 * 28.7 / 38.7 * 11,
                        trip_a=(3.3 * 28.7 / 38.7 - 1.65) / 0.2,
                        external_sink_j=0,
                        gate_ohm=rg,
                        mpn="CSD18540Q5B",
                        driver="UCC27211ADRMR",
                        part="EEUFR1H221",
                        drive_v=10,
                        qg_c=45e-9,
                        iq_a=0.001,
                        rds_ohm=0.003,
                        pair_j=2e-6,
                        edge_s=rg * 1e-9,
                        shunt_ohm=0.01,
                        gain=20,
                        adc_v=3.3,
                        codes=4096,
                        swing_v=1.4,
                        shunt_w=1,
                        divider=1 / 11,
                        hole_mm=0.3,
                        wall_mm=0.02,
                        vias=2,
                        width_mm=width,
                        copper_mm=um / 1000,
                        legs=3,
                        aux_w=1.5,
                        board_k_w=18,
                        blank_s=0.5e-6,
                        low_fraction=0.4,
                        boot_f=470e-9,
                        boot_budget_v=0.6,
                        cap_v=50,
                        vds=60,
                        aux_v=26,
                        driver_v=120,
                        board_v=30,
                        connector_a=3,
                        x_mm=122,
                        y_mm=94,
                        lines=168 + caps,
                        price=None,
                    )
                    choices.append(c)
    return dict(
        op="hardware_budget",
        requirements=r,
        detail=True,
        choices=choices,
        minimize=["net_w", "dv_v_s", "stress", "bom_lines"],
        basis="Screen only. Gate charge, loss per pair, current density, price, cold plate absence, edge, board limit, contact capacity, static envelope, IQ and thermal coefficients are uncalibrated design assumptions. Use E replays for selection.",
    )


def contract(b, key):
    pins = {t: k for k, v in b.connections.items() for t in v}
    pins.update({t: "~" + t for t in b.nc})
    bom = {k: s.split('"')[3] for k, s in b.parts.items()}
    assert len(pins) == sum(len(v) for v in b.connections.values()) + len(b.nc)
    return dict(
        id=key,
        text=b.text(),
        plating_um=20,
        expected=pins,
        bom=bom,
        ports={},
        blocks=[dict(id=k, components=refs) for k, refs in b.blocks.items()],
    )


def assemble_pair(r, power, ctrl):
    a, b = contract(power, "power"), contract(ctrl, "control")
    links = []
    for ref, x, y, nets in mates():
        row = []
        for i, net in enumerate(nets.split(), 1):
            k = f"{ref}.{i}"
            left, right, domain, current = ("in", "out", "logic", 0.001)
            if net in ["AMP0", "AMP1", "AMP2", "VMON", "TEMP"]:
                left, right, domain, current = "out", "in", "analog", 0.0001
            if net == "INHIBIT":
                left, right = "out", "in"
            if net == "V5":
                left, right, domain, current = "supply", "load", "5V", 0.3
            if net == "V33":
                left, right, domain, current = "load", "supply", "3V3", 0.05
            if net == "GND":
                left, right, domain, current = "return", "return", "common", 0
            pos = [round(1000 * x + 1270 * (2 * i - 1 - len(nets.split()))), y * 1000]
            for z, role in [(a, left), (b, right)]:
                z["ports"][k] = dict(
                    net=net, role=role, domain=domain, reference="GND", at=pos
                )
            row.append(dict(left=k, right=k, net=net, amps=current, max_a=1))
        links.append(
            dict(
                a="power",
                b="control",
                orientation="aligned",
                name=ref,
                map=row,
                lead_h=10e-9,
                contact_ohm=0.02,
                source="https://suddendocs.samtec.com/productspecs/tsw-ssw.pdf",
                assumed=True,
            )
        )
    return dict(
        op="hardware_system",
        schema=1,
        boards=[a, b],
        links=links,
        requirements=r,
        detail=True,
        library="library/power/servo27/modules.json",
        assembly=dict(
            frame="top views in um, TSW power facing SSW on control underside",
            height_mm=11,
            mounting_holes=[],
            installation="external frame pending",
            clearance="insertion along Z, reserve 15 mm above headers",
            bulk="CBUS underside through-hole, polarity by pin number",
            heatsink=None,
            mechanical_fit=None,
        ),
    )


def faults():
    ds = []
    hi = 3.3 * 28.7 / 38.7
    lo = 3.3 - hi
    cases = []
    for name, scale, offset, normal, low, high, delay, levels in [
        *[
            (f"AMP{i}", 0.2, 1.65, 1.65, lo, hi, 3e-6, [-6, -4, 0, 4, 6])
            for i in range(3)
        ],
        ("VMON", 1 / 11, 0, 24 / 11, 1.65, hi, 0.56e-6, [12, 18, 24, 27, 31]),
        ("DMON", 1 / 5.02, 0, 10 / 5.02, lo, hi, 0.56e-6, [3, 7, 10, 13, 16]),
        ("AMON", 0.4, 0, 2, 1.65, hi, 0.56e-6, [2, 4, 5, 6, 7]),
        ("TEMP", 1, 0, 1.65, lo, 10, 0.56e-6, [0.1, 0.85, 1.65, 3.3]),
        ("POR", 1, 0, 3.3, 2.93, 10, 10e-6, [0, 2.8, 3.3]),
    ]:
        ds.append(
            dict(
                id=name,
                low=low,
                high=high,
                scale=scale,
                offset=offset,
                normal_v=normal,
                delay_s=delay,
                uncertainty_v=0.05,
            )
        )
        for mode in [
            "exposure",
            "deviation",
            "short",
            "open",
            "stuck_low",
            "stuck_high",
            "stuck_mid",
            "clear_open",
            "oe_stuck",
            "latch_stuck",
            "logic_loss",
            "cold",
            "input_loss",
        ]:
            for j, x in enumerate(
                levels if mode in ("exposure", "deviation") else levels[:1]
            ):
                for sign in [-1, 0, 1]:
                    cases.append(
                        dict(
                            id=f"{name}/{mode}/{j}/{sign}",
                            channel=name,
                            value=x,
                            mode=mode,
                            error_v=0.12 * sign if mode == "deviation" else 0,
                            corner=sign,
                            current_a=6,
                            bus_v=31,
                            duration_s=20e-6,
                            deadline_s=5e-6,
                            max_j=0.001,
                        )
                    )
    return dict(
        op="fault_injection",
        detail=True,
        chain=dict(
            rail_v=3.3,
            logic_s=50e-9,
            off_s=400e-9,
            detectors=ds,
            scope="TRIP wired active-low to CLR, Qbar disables KE, per-input and per-output pulls. 560ns comparator nominal only. 3us sensing, logic, POR assertion, 50mV total uncertainty and turn-off times are sensitivity assumptions, no guaranteed deadline. TEMP in sensor volts. Independent exposure trials from armed state except cold.",
        ),
        cases=cases,
    )


def inputs():
    r = requirements()
    for k, q in [
        ("requirements", r),
        ("budget", plans(r)),
        ("faults", faults()),
        ("assembly", assemble_pair(r, stage(rg=56, high=56), control())),
    ]:
        save(P / f"{k}.json", q)
    return r


def design(r, choice, v=4):
    b = stage(
        v,
        width=choice["width_mm"],
        copper=choice["copper_mm"],
        rg=choice["gate_ohm"],
        high=choice["gate_ohm"],
    )
    if choice["cap_count"] == 2:
        b.add("input", "CBUS2", "AX", "EEUFR1H221", at(111, 86), "BUS GND")
    return assemble_pair(r, b, control())


def plan(r, d, gate):
    q = plans(r)
    budget = run(q)
    save(d / "screen.json", dict(request=q, result=budget))
    # Require a minimum-area copper solution to the density bound then
    # minimize extra reservoir count, preferring the established stack.
    eligible = [
        (c, z)
        for c, z in zip(q["choices"], budget["rows"])
        if z["pass"] and c["gate_ohm"] == gate
    ]
    assert eligible
    c = min(
        eligible,
        key=lambda t: (t[0]["cap_count"], t[0]["copper_mm"] * t[0]["width_mm"]),
    )[0]
    variants = [dict(id=c["id"], system=design(r, c))]
    trial = dict(
        op="hardware_synthesize",
        budget=q,
        requirements=r,
        variants=variants,
        detail=True,
    )
    checked = run(trial, strict=False)
    save(d / "compile.json", dict(request=trial, result=checked))
    assert checked["ok"], str(checked)[:350]
    s = variants[0]["system"]
    save(d / "system.json", s)
    return c, s


def emit(a, d):
    from cam_024 import audit
    from review_024 import render

    d.mkdir(exist_ok=True, parents=True)
    a["conditions"].update(field=True, flux=True, limit=300000, flux_limit=350000)
    save(d / "thermal-request.json", a)
    (d / "source.board").write_bytes(a["text"].encode())
    cam = d / "cam"
    v = run(a, cam if not cam.exists() else None)
    g = v["ir"]
    assert g == read(cam / "physical.json")
    check = audit(cam)
    assert check["status"] == "consistent"
    save(d / "verified.json", check)
    save(d / "fields.json", render(d, g, v["results"][0], v.get("loops", [])))
    save(d / "thermal.json", v)
    return v


def deliver(s, d, branch, ctrl):
    from common_024 import env

    snap = run(s)
    assert snap["ok"]
    save(d / "erc.json", snap)
    power, control = s["boards"]
    if not (ctrl / "verified.json").exists():
        t = env(
            [
                ("JX.1", "UREG.1", 0.14),
                ("UREG.5", "MC.24", 0.05),
                ("MC.23", "UREG.2", 0.05),
                ("UREG.2", "JX.2", 0.14),
            ],
            watts={"MC": 0.165, "UREG": 0.238, "CAN": 0.06, "RS": 0.04, "ENC": 0.04},
            thermal_um=1500,
            h_um=1600,
        )
        emit(
            dict(
                op="power_board",
                text=control["text"],
                detail=True,
                plating_um=20,
                conditions=t,
            ),
            ctrl,
        )
    path = branch / str(len(read(branch / "history.json")) - 1)
    a = read(path / "heat-input.json")
    assert a["text"] == power["text"]
    v = emit(a, d / "power")
    assert (
        v["revision"]
        == snap["boards"][0]["revision"]
        == read(path / "result.json")["revision"]
    )
    assert read(ctrl / "thermal.json")["revision"] == snap["boards"][1]["revision"]
    save(
        d / "assembly.json",
        dict(
            ports=s["links"],
            installation=s["assembly"],
            controller=ctrl.as_posix(),
            power=(d / "power").as_posix(),
            phase_study=path.as_posix(),
            conditions=s["requirements"],
            approval=False,
        ),
    )
    with (d / "bom.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(
            [
                "board",
                "block",
                "ref",
                "footprint",
                "mpn_or_value",
                "x_um",
                "y_um",
                "rot",
                "layer",
            ]
        )
        for b, root in zip(s["boards"], [d / "power", ctrl]):
            owner = {v: t["id"] for t in b["blocks"] for v in t["components"]}
            for ref, kind, mpn, xy, rotation, face in read(root / "cam/physical.json")[
                "parts"
            ]:
                w.writerow([b["id"], owner[ref], ref, kind, mpn, *xy, rotation, face])


def migrate(requirement, d, gate):
    c, s = plan(requirement, d, gate)
    q = revised(
        s["boards"][0]["text"],
        gate,
        emf=requirement["external_emf_factor"],
        dead_ns=requirement["external_dead_ns"],
    )
    q["bus_v"] = requirement["nominal_v"]
    q["reservoir"].update(
        c_f=c["bulk_f"], esr_ohm=0.035 / c["cap_count"], parallel=c["cap_count"]
    )
    branch = d / "feedback"
    rows = feedback(q, branch, requirement["bus_envelope_a"], requirement["ambient_c"])
    if rows[-1].get("converged"):
        deliver(s, d, branch, O / "D")
    else:
        save(d / "blocked.json", rows)
    return rows
