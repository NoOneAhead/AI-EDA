"""Rebuild interleaved receive buses from declared nets, the mux book and physical pads."""

from math import isclose
from common_024 import read


def signals(d, host, inputs, mux, pads):
    port = d["port"]
    buses = port["buses"]
    assert len(buses) == len({u["unit"] for u in buses}) == 2
    bank_keys = [("SCLK", "SDATA"), ("SCLK2", "SDATA2")]
    # Match both wires, even if the board nets have been renamed and the
    # order of CS binding is unrelated to the order of ADC instances.
    assignment = []
    for receiver in inputs:
        (number,) = [
            i
            for i, (clk, data) in enumerate(bank_keys)
            if host[clk] == receiver["SCLK"] and host[data] == receiver["SDATA"]
        ]
        assignment.extend([number] * len(receiver["CS"]))
    assert assignment == d["source"]["composition"]["spi_groups"]
    assert all(assignment.count(i) in (2, 4) for i in range(2))
    expected_keys = set()
    roles = port["roles"]
    for idx, (clk, data) in enumerate(bank_keys):
        lane = buses[idx]
        assert lane["clock"] == clk and lane["data"] == data
        (selected,) = [
            row for row in mux if all(row[k] == lane[k] for k in ("unit", "config"))
        ]
        clk_pin, _, data_pin, select_pin = selected["pins"]
        channels = [i for i, x in enumerate(assignment, 1) if x == idx]
        assert channels == lane["channels"]
        assert lane["select"].startswith("CS")
        for role, pin, direction in [
            (clk, clk_pin, "output"),
            (data, data_pin, "input"),
            (lane["select"], select_pin, "output"),
        ]:
            s = roles[role]
            assert s["pin"] == pin and s["role"] == direction
            assert s["net"] == pads[s["terminal"]]
            expected_keys.add(s["terminal"])
        for role, f in ((clk, "sclk"), (data, "sdata")):
            pin = d["pin_map"][f]
            receivers = {f"AU{i}.{pin}" for i in channels}
            assert set(d["schematic"]["nets"][host[role]]) == receivers | {
                roles[role]["terminal"]
            }
        assert roles[lane["select"]]["net"] in {
            inputs[(i - 1) // 2]["CS"][(i - 1) % 2] for i in channels
        }
    assert len(expected_keys) == 6
    assert all(port[k] == buses[0][k] for k in ("unit", "config", "hz", "divider"))
    for i, net in enumerate(host["CS"], 1):
        r = roles[f"CS{i}"]
        assert r["role"] == "output" and r["net"] == net
    assert len({r["terminal"] for r in roles.values()}) == len(roles)
    assert d["analog"]["spi"]["schedule"] == [
        cs for pair in inputs for cs in pair["CS"]
    ]
    operating_points(d, len(assignment))


def close(x, y):
    assert isclose(x, y, rel_tol=2e-12, abs_tol=1e-11), (x, y)


def operating_points(d, n):
    assert n in (4, 6, 8)
    t = read("library/thermal_parts/parts.json")
    adc = t["interfaces"]["adc"]
    limits = t["parts"][adc["mpn"]]["limits"]
    spec = read("library/mixed_spi/parts.json")["interfaces"]
    ctrl = spec["controller"]
    port = d["port"]
    assert d["adc"] == adc["mpn"] == spec["receiver"]["mpn"]
    assert d["pin_map"] == adc["pin_map"]
    reports = d["spi_screen"]["buses"]
    assert len(reports) == len(port["buses"]) == 2
    analog = d["source"]["analog"]
    assert len(d["mixed_cases"]["cases"]) == 2 * n and n == analog["channels"]
    assert analog["pass_hz"] < analog["stop_hz"] <= analog["rate_hz"] / 2
    host = d["electrical"]
    drift = host["hse"]["frequency_fraction"]
    assert 0 <= drift < 1
    total_hz = analog["rate_hz"] * n
    timing = d["analog"]["spi"]
    assert timing["sclk_hz"] == port["hz"]
    close(timing["slot_ns"], 1e9 / total_hz)
    budget = []
    for b, r in zip(port["buses"], reports, strict=True):
        bank = ctrl["banks"][b["unit"]]
        pclk = host["i2c"][{"PCLK1": "pclk1_hz", "PCLK2": "hclk_hz"}[bank["pclk"]]]
        assert b["divider"] in ctrl["spi_dividers"]
        assert pclk / b["divider"] == b["hz"] == port["hz"]
        assert (
            r["unit"] == b["unit"]
            and r["ok"]
            and not r["verified"]
            and r["status"] == "conditional"
        )
        load = (len(b["channels"]) - 1) * limits["sdata_off_cap_pf"]
        close(r["inactive_pf"], load)
        budget.append(adc["sdata_load_pf_test"] - load)
        close(r["spare_pf_before_pcb_typ"], budget[-1] - ctrl["input_pf_typ"])
        assert r["spare_pf_before_pcb_typ"] > 0
        slow, fast = r["sclk_hz"]
        close(slow, b["hz"] * (1 - drift))
        close(fast, b["hz"] * (1 + drift))
        assert (
            adc["min_sclk_hz"]
            <= slow
            <= fast
            <= min(adc["max_sclk_hz"], ctrl["spi_hz_max"])
        )
        needed = (
            adc["frame_clocks"] * 1e9 / slow
            + adc["release_max_ns"]
            + adc["quiet_min_ns"]
        )
        spare = 1e9 / (total_hz * (1 + drift)) - needed
        assert spare >= 0
        close(r["inter_frame_spare_ns"], spare)
        close(r["nominal_ticks_per_slot"], host["i2c"]["hclk_hz"] / total_hz)
        assert r["nominal_integer_ticks"] == (
            abs(r["nominal_ticks_per_slot"] - round(r["nominal_ticks_per_slot"])) < 1e-8
        )
        high = limits["duty_pct"][1] / 100
        setup = (1 - high) * 1e9 / fast - adc["access_max_ns"] - ctrl["setup_ns"]
        close(r["min_setup_before_pcb_ns"], setup)
        assert setup >= 0
        logic(d, r, ctrl, adc, limits, bank, fast)
    close(timing["nominal_sdata_pf_after_inactive_output"], min(budget))
    for key in (
        "min_setup_before_pcb_ns",
        "min_hold_before_pcb_ns",
        "inter_frame_spare_ns",
    ):
        close(d["spi_screen"][key], min(r[key] for r in reports))
    for k, v in d["spi_screen"]["logic_margin_v"].items():
        close(v, min(r["logic_margin_v"][k] for r in reports))
    for i, row in enumerate(d["mixed_cases"]["cases"]):
        channel = i % n + 1
        assert row["channel"] == channel and row["corner"] == i // n
        (bus,) = [b for b in port["buses"] if channel in b["channels"]]
        terminal = port["roles"][bus["data"]]["terminal"]
        cpu, idx = terminal.split(".")
        (package,) = [
            x["package"]
            for x in d.get("board", d.get("request", {}).get("board"))["parts"]
            if x["id"] == cpu
        ]
        positions = {s[0]: s[3] for s in package["sites"]}
        loads = row["conditions"]["loads"]
        choices = {
            v["sink"][1]
            for v in loads[1 : row["host_load_count"]]
            if v["sink"][1].startswith(cpu + ".")
        }
        _, ret = min(
            (
                sum(
                    abs(x - y)
                    for x, y in zip(
                        positions[idx], positions[p.split(".")[1]], strict=True
                    )
                ),
                p,
            )
            for p in choices
        )
        assert ret == row["return"] == loads[-1]["sink"][1] == loads[-2]["sink"][1]
        assert loads[-1]["sink"][0] == f"AU{channel}.{adc['pin_map']['vdd']}"
        assert loads[-2]["sink"][0] == f"ARP{channel}.1"


def logic(d, report, ctrl, adc, limits, bank, fast):
    supply = d["source"]["digital"]
    rail = supply["rail_v"]
    delta = rail * supply["output_tolerance"]
    lo, hi = rail - delta, rail + delta
    vmin, vmax = d["analog"]["reference_v"]
    for key, expected in [("VCC", (lo, hi)), ("VREF", (vmin, vmax))]:
        for v, ref in zip(report["endpoints_v"][key], expected, strict=True):
            close(v, ref)
    frac = ctrl["vi_ttl_fraction"]
    drop = ctrl["vo_drop_v"]
    maximum = (
        ctrl["ft_ceiling_v"]
        if bank["ft"]
        else lo + ctrl["standard_ceiling_above_vdd_v"]
    )
    bounds = {
        "out_high": lo - drop - limits["vih_min_v_at_3v"],
        "out_low": limits["vil_max_v_at_3v"] - drop,
        "adc_ceiling": limits["v_digital_max_v"] - max(hi, vmax),
        "in_high": vmin - limits["voh_below_vdd_at_200ua"] - frac[1] * hi,
        "in_low": frac[0] * lo - limits["vol_max_v_at_200ua"],
        "host_ceiling": maximum - vmax,
    }
    assert (
        min(bounds.values()) >= 0 and bounds.keys() == report["logic_margin_v"].keys()
    )
    for k, v in bounds.items():
        close(v, report["logic_margin_v"][k])
    hold = (
        min(adc["hold_min_ns"], adc["hold_eoc_min_ns"])
        + limits["duty_pct"][0] * 1e7 / fast
        - ctrl["hold_ns"]
    )
    close(hold, report["min_hold_before_pcb_ns"])
    assert hold >= 0
    assert report["edge_covered_by_test"] == (
        ctrl["edge_ns_max"] <= adc["edge_ns_test"]
    )
    assert report["host_edge_ns_at_test_load"] == ctrl["edge_ns_max"]
    assert report["receiver_test_edge_ns"] == adc["edge_ns_test"]


def projects(groups=(0, 1), ma=25, hz=16000, size=(96, 64)):
    from copy import deepcopy

    q = read("examples/composition/request.json")
    q["brief"]["size_mm"] = list(size)
    host, base = q["brief"]["instances"]
    host["requires"] = "=2.0.0"
    host["params"]["external_ma"] = ma
    host["bind"].update(SCLK2="CLK_B", SDATA2="DATA_B")
    base["params"].update(rate_hz=hz, stop_hz=8000)
    q["brief"]["instances"] = [host]
    host["bind"]["CS"] = []
    for i, g in enumerate(groups):
        unit = deepcopy(base)
        unit["id"] = "sense" + str(i + 1)
        for role in ("SCLK", "SDATA"):
            unit["bind"][role] = host["bind"][role + ("2" if g else "")]
        unit["bind"].update(
            CS=["CS" + str(n) for n in (2 * i + 1, 2 * i + 2)],
            IN1="IN" + str(2 * i + 1),
            IN2="IN" + str(2 * i + 2),
        )
        host["bind"]["CS"] += unit["bind"]["CS"]
        q["brief"]["instances"].append(unit)
    return q


def plan():
    from module_trials import patched

    cases = dict(
        four=projects(),
        six=projects([0, 1, 0]),
        eight=projects([0, 1, 0, 1]),
        move=projects([0, 1, 1]),
    )
    edits = {}

    def rebind(i, bus):
        host = cases["four"]["brief"]["instances"][0]["bind"]
        return dict(
            op="bind",
            id="sense" + str(i),
            ports={k: host[k + ("2" if bus else "")] for k in ("SCLK", "SDATA")},
        )

    for k, parent in (("six", "four"), ("eight", "six")):
        rows = cases[k]["brief"]["instances"]
        edits[k] = (
            parent,
            [
                dict(op="bind", id="cpu", port="CS", net=rows[0]["bind"]["CS"]),
                dict(op="add", instance=rows[-1]),
            ],
        )
    edits["move"] = ("six", [rebind(3, 1)])
    for k, (parent, steps) in edits.items():
        assert cases[k] == patched(cases[parent], steps)

    def change(n, k, v):
        return [
            dict(op="set", id=f"sense{i}", param=k, value=v) for i in range(1, n + 1)
        ]

    misses = {
        "empty": ("four", [rebind(1, 1)], "E_MODULE_NET"),
        "over": ("eight", [rebind(2, 0)], "E_MODULE_NET"),
        "cross": (
            "four",
            [dict(op="bind", id="sense1", port="SCLK", net="CLK_B")],
            "E_MODULE_NET",
        ),
        "nyquist": ("four", change(2, "stop_hz", 10000), "E_MODULE_SAMPLE"),
        "rate": ("eight", change(4, "rate_hz", 20000), "E_MODULE_SCHEDULE"),
    }
    return cases, edits, misses


def outer(d, expected):
    from module_readback import outer_trees

    s = d["solution"]
    assert len(s["board"]["copper"]) == 4
    opens = outer_trees(
        s["board"],
        s["routes"],
        d["schematic"]["nets"],
        {},
        len(d["source"]["composition"]["channels"]),
    )
    assert opens == expected == s["open"]
    assert s["connected"] + len(opens) == len(d["schematic"]["nets"])


def tamper(api, brief, live):
    from copy import deepcopy

    assert api.crosscheck(brief, live)
    faults = [
        (("port", "buses", 0, "channels"), []),
        (("port", "buses", 1, "divider"), 1),
        (("port", "buses", 0, "data"), "SDATA2"),
        (("port", "buses", 1, "unit"), live["port"]["buses"][0]["unit"]),
        (
            ("port", "roles", "SDATA2", "terminal"),
            live["port"]["roles"]["SDATA"]["terminal"],
        ),
        (("port", "roles", "CS3", "net"), "CS1"),
        (("source", "composition", "spi_groups", 0), 1),
        (("analog", "spi", "schedule", 2), "CS1"),
        (("spi_screen", "buses", 0, "spare_pf_before_pcb_typ"), 50),
        (("spi_screen", "buses", 1, "inactive_pf"), 0),
        (("spi_screen", "buses", 1, "inter_frame_spare_ns"), -1),
        (("spi_screen", "buses", 1, "verified"), True),
        (("spi_screen", "min_hold_before_pcb_ns"), 0),
        (("mixed_cases", "cases", 0, "return"), "not-return"),
        (("mixed_cases", "cases", -1, "channel"), 1),
    ]
    for keys, value in faults:
        broken = deepcopy(live)
        target = broken
        for field in keys[:-1]:
            target = target[field]
        assert target[keys[-1]] != value
        target[keys[-1]] = value
        try:
            api.crosscheck(brief, broken)
        except AssertionError:
            continue
        raise AssertionError(keys)
    return len(faults)


def earlier(root, api, cases):
    from hashlib import sha256
    from common_024 import enc

    plan = read(root / "freeze.json")
    previous = {}
    engines = {plan["frozen"]["executable"]}
    for stage in ("baseline", "initial", "reconnect"):
        path = root / stage
        fp = read(path / "frozen.json")
        assert fp == plan["frozen"] | {"executable": fp["executable"]}
        assert fp["executable"] not in engines
        engines.add(fp["executable"])
        previous[stage] = {}
        for k, q in cases.items():
            d = path / k
            if stage == "baseline":
                record = read(path / (k + ".json"))
                assert record["input_sha256"] == sha256(enc(q)).hexdigest()
                assert record["reply"]["code"] == "E_HDI" and not d.exists()
                continue
            assert read(d / "input.json") == q
            build = read(d / "build.json")
            assert build["frozen"] == fp
            reply = build["reply"]
            assert reply["independent_review"] == "UNKNOWN"
            if reply["written"]:
                data = read(d / "package/source.json")
                outer(data, [])
                m = read(d / "check-test.json")["fabrication"]
                review = api.audit(d / "package")
                assert (
                    review["revision"] == m["identity"]["revision"] == reply["revision"]
                )
                for key, value in review["checks"].items():
                    if key != "M09":
                        assert value["status"] == "PASS"
                entry = review["checks"]["M09"]
                assert all(entry[f] == m["checks"]["M09"].get(f) for f in entry)
                if stage == "initial":
                    assert k == "four" and set(entry["gaps"]) == {
                        "SAME_NET_VOID_REVIEW",
                        "COPPER_BALANCE_DENOMINATOR",
                    }
                elif k == "six":
                    assert entry["gaps"] == ["ENCLOSED_SAME_NET_CAVITY"]
                else:
                    assert k == "four" and entry["status"] == "PASS"
            else:
                assert (
                    not (d / "package").exists()
                    and reply["open"]
                    and not reply["artifacts"]
                )
                if stage == "reconnect":
                    assert reply["open"] == previous["initial"][k]["solution"]["open"]
                    continue
                detail = read(d / "blocked.json")
                assert detail["open"] == reply["open"] and not detail["artifacts"]
                data = detail["design"]
                assert (
                    data["source"]["composition"]["instances"]
                    == q["brief"]["instances"]
                )
                api.crosscheck(q["brief"], data)
                outer(data, reply["open"])
            previous[stage][k] = data
    return previous


def repair(before, d):
    from module_trials import verify_reconnect_budget

    a, b = before["solution"], d["solution"]
    assert a["board"] == b["board"] and a["key"] == b["key"]
    assert before["schematic"] == d["schematic"]
    assert b["process_search"]["after"] == {}
    flow = b["history"][-1]
    if flow["stage"] != "reconnect":
        assert not a["open"] and a["history"] == b["history"]
        assert any("moved_via" in e for e in b["process_search"]["edits"])
        return 0
    assert flow["board"] == a["key"] and flow["open"] == []
    if a["open"]:
        assert a["open"] == flow["initial"]["open"]
        assert a["history"] == b["history"][:-1]
        verify_reconnect_budget(a, b, flow)
    else:
        # Prior connected candidate for the same pin assignment. Its
        # pre-repair history is the comparable input to both searches.
        assert a["history"][:-1] == b["history"][:-1]
        last = a["history"][-1]
        assert last["initial"] == flow["initial"]
        counts = a["counts"].copy()
        for r in last["trials"]:
            for key, n in r["counts"].items():
                counts[key] -= n
        assert min(counts.values()) >= 0
        verify_reconnect_budget(dict(a, counts=counts), b, flow)
    left, right = [{v["net"]: v for v in x["routes"]} for x in (a, b)]
    assert all(left[name] == right[name] for name in a["board"]["rules"]["priority"])
    steps = flow["trials"]
    planes = set(a["board"]["planes"].values())
    assert len(steps) <= 96
    for index, r in enumerate(steps):
        assert r["accepted"] == (index + 1 == len(steps))
        assert not planes.intersection(r["counts"])
        for step in r["steps"]:
            assert step["net"] not in planes and not planes.intersection(
                step.get("displaced", [])
            )
        if index >= 2:
            j = r["continued_from"]
            assert 0 <= j < index
            stalled = steps[j]["open"]
            assert 0 < len(stalled) < len(flow["initial"]["open"]) and len(stalled) <= 2
            assert r["steps"][0]["net"] in stalled
    return len(steps)


def audit(root, api):
    import module_ranges as ranges

    cases, edits, misses = plan()
    result = ranges.verify(root, api, cases, edits, misses)
    assert len(result["checks"]) == len(cases) + len(edits)
    assert all(
        len(values) == 6 and set(values.values()) == {"PASS"}
        for values in result["checks"].values()
    )
    return dict(result, **details(root, api, cases))


def details(root, api, cases):
    previous = earlier(root, api, cases)
    counts, connections = {}, {}
    faults = 0
    for k, q in cases.items():
        path = root / k
        d = read(path / "package/source.json")
        outer(d, [])
        reply = read(path / "build.json")["reply"]
        short = reply["port"]
        assert short["interleaved_only"] and reply["risk"] == "application_unverified"
        a = d["port"]["buses"]
        assert len(a) == len(short["buses"]) == 2
        for i, lane in enumerate(a):
            row = short["buses"][i]
            assert all(row[t] == lane[t] for t in ("unit", "hz", "divider", "channels"))
            assert (
                row["spare_pf_before_pcb_typ"]
                == d["spi_screen"]["buses"][i]["spare_pf_before_pcb_typ"]
            )
        connections[k] = {lane["unit"]: lane["channels"] for lane in a}
        faults += tamper(api, q["brief"], read(path / "package/design.json"))
        before = previous["reconnect" if k == "six" else "initial"][k]
        counts[k] = repair(before, d)
    assert connections["six"] != connections["move"]
    return dict(trials=counts, physical_buses=connections, faults=faults)
