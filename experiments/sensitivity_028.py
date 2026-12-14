"""Follow-up ablation with the frozen compiler, at the revised heavy-load corner."""

from complete_028 import *


def ablate():
    d = O / "F/revised"
    state = read(O / "F/voltage/choice.json")["state"]
    base = max(read(d / "report.json")["rows"], key=lambda row: row["peak"])["name"]
    p = end(d / "cases" / base)
    orig = read(p / "result.json")
    menu = []
    for amp, cin, cout in [
        ("inline", 0.1, 47),
        ("inline", 1, 220),
        ("inline", 2.2, 470),
        ("fast", 1, 100),
    ]:
        menu.append(
            dict(
                id=f"{amp}-{cin}-{cout}",
                when="observability",
                operation="replace_filter_or_amplifier",
                risk="input loading, EMI and settling",
                estimate=dict(ri_times_cin_ns=10 * cin),
                edits=[
                    dict(path="/" + k, to=n)
                    for k, n in dict(sense=amp, cin=cin, cout=cout).items()
                    if state[k] != n
                ],
            )
        )
    q = proposal(
        state,
        question(dict(coverage=read(d / "samples.json")["summary"]["combined"] / 1080)),
        menu,
    )
    x = run(q)
    dest = d / "ablation"
    save(dest / "changes.json", dict(request=q, result=x))

    def inspect(v):
        return dict(
            joint=audit(list(samples(base, v)), 108)["summary"],
            peak=max(v["peaks_v"]),
            revision=v["revision"],
            closed=v["cycle"]["ok"],
        )

    def one(b):
        s = apply(state, b)
        path = dest / b["candidate"]
        pair = build(path, None, s)
        deck = convert(read(p / "request.json"), pair["boards"][0]["text"], s["sense"])
        deck["pss"]["initial"] = initial(orig)
        execute(deck, path, True)
        v = read(path / "result.json")
        return dict(change=b["candidate"], **inspect(v))

    with ThreadPoolExecutor(2) as pool:
        rows = list(pool.map(one, x["branches"]))
    save(
        dest / "results.json",
        dict(
            corner=base,
            before=inspect(orig),
            after=rows,
            scope="One thermal operating point. Does not change the selection without a complete sweep.",
        ),
    )


def follow():
    # Follow up any improving branch without changing the frozen G transfer.
    from boundaries_028 import tree
    from transfer_028 import verify_lock

    verify_lock()
    base = O / "F/revised"
    tab = read(base / "ablation/results.json")
    before = tab["before"]["joint"]["combined"]
    feasible = [
        r
        for r in tab["after"]
        if r["closed"] and r["peak"] <= 58 and r["joint"]["combined"] > before
    ]
    if not feasible:
        return
    best = max(
        feasible, key=lambda x: (x["joint"]["combined"], -x["joint"]["worst_valid"])
    )
    selected = best["change"]
    menu = read(base / "ablation/changes.json")["result"]["branches"]
    state = next(x["state"] for x in menu if x["candidate"] == selected)
    d = O / "F/follow"
    s = build(d, None, state)
    assert s == read(base / "ablation" / selected / "system.json")
    info = {
        "AD8410AWBRZ": (
            0.0108,
            "AD8410A Rev D table 1, 5 V / 2.5 V output, load scenario, not a startup model",
        ),
        "INA241A2IDR": (0.0025, "existing budget"),
    }
    amp = s["boards"][0]["bom"]["A0"]
    iq, basis = info[amp]
    save(
        d / "selection.json",
        dict(
            selected=selected,
            mpn=amp,
            iq_a=iq,
            basis=basis,
            scope="Extra sampling and electrothermal candidate only. Changed amplifier invalidates protection characterization; system release blocked.",
        ),
    )

    def one(path):
        previous = base / "hotspot" / path
        prev = read(previous / "history.json")[-1]
        mesh = prev["mesh"]
        old = end(previous)
        q = convert(read(old / "request.json"), s["boards"][0]["text"], state["sense"])
        q["pss"]["initial"] = initial(read(old / "result.json"))
        temp = prev["entry_c"]
        history = []
        for j in range(7):
            dest = d / path / str(j)
            if (
                not (dest / "request.json").exists()
                or not (dest / "result.json").exists()
                or read(dest / "request.json") != q
            ):
                execute(q, dest, True)
            v = read(dest / "result.json")
            assert v["cycle"]["ok"]
            delta = 3 * (iq - 0.0025) * 5
            w = aux_losses(v)
            w["PS5"] += delta * (1 / 0.88 - 1)
            a = thermal(q, v, state["entry"], mesh, temp, R["bus_envelope_a"], w)
            c = a["conditions"]
            for i in range(3):
                c["watts"][f"A{i}"] = 5 * iq
            for flow in c["flows"]:
                if flow["to"] in [f"A{i}.6" for i in range(3)]:
                    flow["amps"] = iq
                if flow["to"] == "PS5.1":
                    flow["amps"] += delta / 0.88 / q["bus_v"]
            save(dest / "heat-input.json", a)
            r = run(a)
            z = r["results"][0]
            assert r["ok"] and r["revision"] == v["revision"]
            save(dest / "thermal.json", z)
            rail = tree(
                v["cycle"]["ledger"]["branches"]["drive_supply"], q["bus_v"], iq
            )
            save(dest / "tree.json", dict(request=rail, result=run(rail)))
            t = z["temperature_c"]
            target = max(t[f"{n}{i}"] for i in range(3) for n in ["QL", "QH"])
            err = max(abs(target - q["temp_c"]), abs(t["QIN"] - temp))
            history.append(
                dict(
                    mesh=mesh,
                    step=j,
                    revision=v["revision"],
                    metrics=z["metrics"],
                    temperature_c=q["temp_c"],
                    input_c=temp,
                    proxy_c=target,
                    entry_c=t["QIN"],
                    entry_w=c["watts"]["QIN"],
                    hot=max(t, key=t.get),
                    peaks_v=v["peaks_v"],
                    error_k=err,
                    converged=err < 0.15,
                    within_ratings=v["ok"],
                )
            )
            save(d / path / "history.json", history)
            print(path, j, err, z["metrics"]["rise_k"], flush=True)
            if err < 0.15:
                return True
            temp = t["QIN"]
            q = dict(q, temp_c=target, pss=dict(q["pss"], initial=initial(v)))
        return False

    with ThreadPoolExecutor(5) as pool:
        ok = list(
            pool.map(
                one, [f"cases/{n}" for n, _ in records()] + ["mesh/1200", "mesh/900"]
            )
        )
    if all(ok):
        collect(d)
    verify_lock()


def confirm():
    from cam_028 import integrate
    from qualification_028 import report

    path = O / "F/follow"
    info = read(path / "selection.json")
    integrate(path, path / "cases/graph-24-1")
    f = read(P / "faults.json")
    board = read(path / "system.json")["boards"][0]
    deck = read(end(path / "cases/graph-24-1") / "request.json")
    model = deck["monitor"]
    device = model["amp"]
    assert all(board["bom"][f"A{i}"] == device["mpn"] == info["mpn"] for i in range(3))
    f["sources"]["bom"]["A0"] = device["mpn"]
    f["sources"]["devices"].pop("ina241a", None)
    f["sources"]["devices"][device["mpn"]] = device["url"]
    assert all(board["bom"][k] == v for k, v in f["sources"]["bom"].items())
    f["sources"]["board"] = sha(path / "system.json")
    f["dynamics"]["gate_ohm"] = 1 + float(board["bom"]["RL0"])
    for x in f["chain"]["detectors"]:
        if x["id"].startswith("AMP"):
            x["tau_s"] = (
                1 / (2 * math.pi * device["bw_hz"]) + 72 * model["filters"][0]["cout_f"]
            )
    a = run(f)
    save(path / "faults.json", dict(request=f, result=a))
    stresses = [
        dict(
            id=x["id"],
            voltage_v=x["peak_v"],
            pulse_a=x["peak_a"],
            gate_v=f["dynamics"]["gate_v"],
            duration_s=x["condition"]["duration_s"],
            power_w=x["peak_w"],
            single=True,
        )
        for x in a["rows"]
        if x["peak_v"] > 0
    ]
    for label in sorted((path / "cases").glob("*")):
        v = read(end(label) / "result.json")
        for j, (peak, gate) in enumerate(zip(v["peaks_v"], v["gates_v"], strict=True)):
            ch = v["cycle"]["ledger"]["branches"][
                str(j // 2) + ("hi" if j % 2 else "lo") + "_channel"
            ]
            stresses.append(
                dict(
                    id=label.name + "/" + str(j),
                    voltage_v=peak,
                    gate_v=gate,
                    pulse_a=ch["peak_a"],
                    continuous_a=ch["rms_a"],
                    power_w=ch["max_w"],
                    duration_s=v["cycle"]["period_s"],
                    single=False,
                )
            )
    q = dict(
        op="rating_audit",
        rating=read(LIB / "rating.json"),
        stresses=stresses,
        detail=True,
    )
    save(path / "rating.json", dict(request=q, result=run(q)))
    report(path, info["iq_a"])


if __name__ == "__main__":
    for operation in sys.argv[1:] or ["ablate"]:
        {"ablate": ablate, "follow": follow, "confirm": confirm}[operation]()
