"""Three-way trials. Oracle comes from independent locks, disjoint edits and measured branch controls."""

from review_013 import (
    OUT,
    job,
    save,
    review,
    revision,
    branch,
    edit,
    decision,
    tempfile,
    Path,
    time,
)
from verify_011 import verify


def one(k, v=None):
    return branch(edit(k, v))


def part(name, mpn):
    return one("/board/part~1" + name + "/device", f'device("{mpn}")')


def pose(name, value):
    return one("/board/pose~1" + name, value)


def wall(y, z):
    row = f"keepout route 15.500mm,{y}mm,15.750mm,{z}mm"
    return one("/board/constraint~1" + row, row)


def scenario():
    def base(name):
        return dict(
            job=job(name),
            contract=dict(
                limits={"VCC_uA": 3000, "stock_CAP": 160},
                loads={},
                allocations={},
                reservations={},
            ),
        )

    f, e, d = map(base, ["probe-stm32", "edge-25", "adc-4"])
    note = one("/input/title", "documented change")
    priority = one("/input/objectives", ["vias", "length_um", "cash"])

    def load_id(name, key, v):
        return one("/contract/loads/" + name, {key: v})

    def reserve(name, res):
        return one("/contract/allocations/" + name, [res])

    def feature(k, net):
        item = review(op="snapshot", base=e, view="document")["board"]["net/" + net]
        return branch(
            edit(
                "/board/part~1" + k, dict(device='part("TP")', placement="at(6mm,10mm)")
            ),
            edit("/board/net~1" + net, sorted(item + [k + ".1"])),
        )

    ten = "CRCW080510K0FKEA"
    other = "CRCW08054K70FKEA"
    yield "disjoint_resistors", "allow", f, part("R5", ten), part("R6", ten)
    yield (
        "part_and_position",
        "explore",
        f,
        part("R7", other),
        pose("R1", "49.500mm,50.125mm,270"),
    )
    yield "same_resistor", "block", e, part("R4", "ERA6AEB473V"), part("R4", ten)
    yield (
        "functional_tests",
        "allow",
        d,
        one("/contract/tests", ["CH2_IN"]),
        one("/contract/no_stub", ["CH4_REF"]),
    )
    yield "pin", "block", f, reserve("serial", "U1.PA9"), reserve("timer", "U1.PA9")
    yield "spatial_overlap", "block", e, feature("TPX", "VIN"), feature("TPY", "GND")
    yield "route_barrier", "block", e, wall(0, 19), wall(19, 36)
    yield (
        "rail_joint",
        "block",
        d,
        load_id("sense", "VCC_uA", 1760),
        load_id("digital", "VCC_uA", 1540),
    )
    yield (
        "stack_impedance",
        "block",
        d,
        one(
            "/board/constraint~1dielectric L1", "dielectric L1 thickness=0.18mm er=4.2"
        ),
        one("/contract/impedance", {"OUT": 50}),
    )
    yield (
        "model_reference",
        "block",
        e,
        one("/data", dict(model="updated")),
        one("/contract/evidence", {"solver": "0.12.0"}),
    )
    yield (
        "stock_joint",
        "block",
        e,
        load_id("line1", "stock_CAP", 91),
        load_id("line2", "stock_CAP", 74),
    )
    yield "weaken_margin", "block", e, one("/input/goals/0/min", 0), note
    yield (
        "probe_protect",
        "block",
        f,
        one("/contract/tests", ["OSC_IN"]),
        one("/contract/no_stub", ["OSC_IN"]),
    )
    pins = review(op="snapshot", base=f, view="document")["board"]["net/SDA"]
    yield (
        "remove_reconnect",
        "block",
        f,
        one("/board/part~1R6"),
        one("/board/net~1SDA", [v for v in pins if v != "R6.2"]),
    )
    yield "add_vin_probe", "explore", e, feature("TPX", "VIN"), priority
    yield "probe_gnd", "explore", e, feature("TPY", "GND"), priority
    yield (
        "freeze_move",
        "block",
        e,
        one("/contract/freeze", ["J1"]),
        pose("J1", "10.625mm,17.250mm,180"),
    )
    yield (
        "double_move",
        "block",
        d,
        pose("J1", "12.500mm,10.125mm,180"),
        pose("J1", "12.875mm,10.125mm,180"),
    )
    yield "overlapping_parts", "block", e, pose("C5", "18.000mm,14.625mm,270"), priority
    yield (
        "disjoint_moves",
        "explore",
        e,
        pose("C5", "18.125mm,8.250mm,0"),
        pose("C6", "32.625mm,11.875mm,270"),
    )
    yield "comment_and_criteria", "allow", e, note, priority
    yield (
        "separate_criteria",
        "allow",
        e,
        one("/contract/tests", ["REF"]),
        one("/input/priority_nets", ["OUT"]),
    )
    yield (
        "mask_and_stencil",
        "explore",
        e,
        one("/input/manufacturing/mask_um", 45),
        one("/input/manufacturing/paste_ppm", 940000),
    )
    yield "no_price", "block", e, one("/input/manufacturing/supply"), priority
    yield "routing_min", "block", d, one("/board/rules/gap", "0.12mm"), priority
    yield (
        "edge_joint",
        "allow",
        e,
        one("/board/rules/edge", "0.550mm"),
        one("/input/goals/0/min", 50),
    )
    yield (
        "units_held",
        "allow",
        e,
        load_id("A", "stock_CAP", 90),
        load_id("B", "stock_CAP", 70),
    )
    yield "missing_capacity", "block", f, load_id("A", "flash_bytes", 10), note
    yield (
        "peripheral",
        "block",
        f,
        reserve("digital", "USART1"),
        reserve("stdio", "USART1"),
    )
    yield "stimulus", "block", e, one("/board/stimulus/extra/1/4", 1.64), note
    yield "supply_axes", "block", d, one("/input/requirements/supply_v", [5, 5]), note
    yield (
        "test_denominator",
        "block",
        d,
        one("/input/requirements/required_probes", ["OUT"]),
        priority,
    )
    yield (
        "protect_removal",
        "block",
        f,
        one("/input/protect", []),
        reserve("clock", "TIM2"),
    )
    yield (
        "test_duplicate",
        "allow",
        e,
        one("/contract/tests", ["VCC"]),
        one("/contract/tests", ["VCC"]),
    )
    yield (
        "test_harder",
        "block",
        e,
        one("/input/requirements/known", ["registration"]),
        priority,
    )
    yield "delete_modify", "block", f, one("/board/part~1R1"), part("R1", other)
    yield "decouple", "block", f, one("/board/bypass~1C1.1"), note
    yield (
        "remove_constraint",
        "block",
        f,
        one("/board/constraint~1hard length OSC_IN"),
        priority,
    )
    yield "no_reference", "block", d, one("/input/intent/parts/reference"), note
    yield "catalog", "block", d, one("/contract/library", "unqualified"), priority
    yield (
        "price_policy",
        "block",
        e,
        one("/input/manufacturing/supply/policy/allow_estimates", False),
        note,
    )
    yield (
        "incompatible_configuration",
        "block",
        e,
        one("/input/manufacturing/profile", "economy"),
        one("/input/manufacturing/finish", "HASL"),
    )
    yield (
        "joint_scalar",
        "block",
        d,
        one("/input/goals/0/max", 0.005),
        one("/input/goals/0/max", 0.002),
    )
    yield "freeze_relaxation", "block", e, one("/input/freeze/parts", ["J1"]), priority
    yield (
        "invalid_probe_contract",
        "block",
        d,
        one("/contract/tests", ["NO_SUCH_NET"]),
        priority,
    )
    yield (
        "channel_tighter",
        "explore",
        d,
        one("/input/goals/0/max", 0.008),
        one("/input/goals/1/max", 0.008),
    )
    yield (
        "compatible_share",
        "allow",
        d,
        load_id("left", "VCC_uA", 750),
        load_id("right", "VCC_uA", 800),
    )
    yield (
        "duplicate_mcu_pin_wire",
        "block",
        f,
        one("/board/net~1SDA", sorted(pins + ["U1.PC13"])),
        one("/board/net~1SCL", ["J3.3", "R5.2", "U1.PB6", "U1.PC13"]),
    )


def exercise(case, folder):
    name, label, base, a, b = case
    dest = folder / name
    q = dict(op="merge", base=base, a=a, b=b, revision=revision(base))
    s = time.monotonic()
    result = review(**q, out=dest.as_posix())
    data = decision(dest)
    assert data["accepted"] == result["accepted"]
    rec = dict(
        name=name,
        expected=label,
        request=q,
        status=result["status"],
        accepted=result["accepted"],
        conflicts=data["conflicts"],
        reason=(data.get("solver") or {}).get("reason"),
        metrics=(data.get("solver") or {}).get("metrics"),
        error=data.get("error"),
        ms=(time.monotonic() - s) * 1000,
        edits=data["changes"],
        state=result["state"],
    )
    assert q["revision"] == revision(base)
    if rec["accepted"]:
        assert data["cold"]["match"] and data["replay"]["status"] == "exact_replay"
        assert data["solver"]["quality"]["eligible"]
        rec["readback"] = verify(dest / "cam")
        rec["receipt"] = result["record"]
        rec["unknown"] = data["assurance"]["unknown"]
        rec["supply_requested"] = bool(
            review(op="snapshot", base=base, view="document")["input"]
            .get("manufacturing", {})
            .get("supply")
        )
    if name in ("route_barrier", "rail_joint", "stock_joint", "spatial_overlap"):
        for k in ["a", "b"]:
            test = dict(q)
            test["b" if k == "a" else "a"] = branch()
            data = review(**test, out=str(dest) + "-" + k)
            rec["control_" + k] = data["accepted"]
            rec["control_" + k + "_detail"] = data.get("error")
    print(name, rec["accepted"], rec["error"], str(rec["reason"])[:96], flush=True)
    return rec


def run(folder, out, select=()):
    rows = []
    names = set()
    folder.mkdir(exist_ok=True, parents=True)
    for case in scenario():
        if select and case[0] not in select:
            continue
        assert case[0] not in names
        names.add(case[0])
        rows.append(exercise(case, folder))
        save(out, rows)
    counts = {}
    for key in ("allow", "block", "explore"):
        subset = [r for r in rows if r["expected"] == key]
        counts[key] = dict(
            total=len(subset), accepted=sum(r["accepted"] for r in subset)
        )
    save(out, dict(counts=counts, cases=rows))
    print(counts)
    assert counts["block"]["accepted"] == 0
    if not select:
        assert len(rows) >= 48
        assert counts["allow"]["total"] == counts["allow"]["accepted"] >= 8
        assert counts["block"]["total"] >= 34
        for case in rows:
            if "control_a" in case:
                assert case["control_a"] and case["control_b"]
        wall = next(x for x in rows if x["name"] == "route_barrier")
        assert wall["control_a"] and wall["control_b"] and "E_ROUTE" in wall["reason"]


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        run(Path(work), OUT / "merges.json")
