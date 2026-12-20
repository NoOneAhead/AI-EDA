"""Cross checks for interacting module features. No solver input is taken from a PCB."""

from copy import deepcopy
from hashlib import sha256

import hardware_037
import module_buses as spi
import module_drives as drives
import module_networks as resistor
import module_ranges
import module_trials as trials
from common_024 import enc, read, save


def projects():
    """Use the published module declarations as building blocks."""
    interfaces = resistor.plan()[0]["interface"]["brief"]["instances"]
    pairs = spi.plan()[0]

    def extend(project, options):
        out = deepcopy(pairs[project])
        chips = out["brief"]["instances"]
        if options:
            control = chips[0]
            for pin in ("VCC", "CAN_RX", "CAN_TX"):
                control["bind"][pin] = interfaces[0]["bind"][pin]
            control["params"] = deepcopy(interfaces[0]["params"])
            for adc in chips[1:]:
                adc["params"]["supply_v"] = control["params"]["supply_v"]
            if options == "both":
                control["mux"] = deepcopy(interfaces[0]["mux"])
                chips.extend(deepcopy(interfaces[2:4]))
            chips.extend(deepcopy(interfaces[4:6]))
        chips.extend(deepcopy(interfaces[6:]))
        return out

    analog = deepcopy(drives.sources()[0]["third"])
    analog["brief"]["size_mm"] = [54, 40]
    analog["brief"]["electrical"]["drives"]["C"]["ac_ratio"] = -0.55
    return dict(
        dual=extend("four", None),
        full=extend("four", "both"),
        can=extend("four", "can"),
        triple=extend("six", None),
        analog=analog,
    )


def boards():
    return spi.plan()[0] | {k: v for k, v in projects().items() if k != "analog"}


def batch(folder, api, cases, exe=None):
    inputs = {k: sha256(enc(q)).hexdigest() for k, q in cases.items()}
    plan = folder / "freeze.json"
    if exe:
        assert __debug__ and not folder.exists()
        bpe = hardware_037.tokenizer()
        frozen = api.fingerprint(exe)
        save(plan, dict(frozen=frozen, inputs=inputs, tokenizer=bpe.name))
        for k, q in cases.items():
            row = trials._two_face_project(exe, folder / k, q, api, bpe, frozen)
            save(folder / k / "outcome.json", row)
            assert api.fingerprint(exe) == frozen
    ledger = read(plan)
    assert inputs == ledger["inputs"] and ledger["tokenizer"] == "o200k_base"
    results = {k: read(folder / k / "outcome.json") for k in cases}
    assert all(row["written"] for row in results.values())
    groups = [(k, q, results[k], ledger["frozen"]) for k, q in cases.items()]
    return ledger["frozen"], results, trials._audit_projects(folder, api, groups)


def local_change(before, after):
    # Both packages have already passed physical binding and connectivity.
    # Isolate surface repairs from changes in placement or search order.
    assert before["schematic"] == after["schematic"] and before["port"] == after["port"]
    a, b = (x["solution"] for x in (before, after))
    for key in ("key", "board", "history", "expanded", "counts", "open", "missed"):
        assert a[key] == b[key]
    old, new = [{r["net"]: r for r in s["routes"]} for s in (a, b)]
    assert old.keys() == new.keys()
    assert all(old[k]["vias"] == new[k]["vias"] for k in old)
    assert b["process_search"]["after"] == {} and b["process_search"]["tried"] <= 384
    assert b["process_search"].get("screened", 0) <= 6000
    return sorted(k for k in old if old[k] != new[k])


def entries(root, api, exe=None, before=None):
    base, current = root / "initial", root / "entry"
    assert bool(exe) == bool(before)
    old, _, prior = batch(base, api, projects(), before)
    new, cases, results = batch(current, api, boards(), exe)
    assert old["executable"] != new["executable"]
    assert old["library_json"] == new["library_json"]
    expected = dict(dual="SAME_NET_VOID_REVIEW", triple="ENCLOSED_SAME_NET_CAVITY")
    for checks in results.values():
        assert len(checks) == 6 and set(checks.values()) == {"PASS"}
    changes = {}
    for name, checks in prior.items():
        assert len(checks) == 6
        held = read(base / name / "audit.json")["checks"]["M09"]
        assert held["gaps"] == ([expected[name]] if name in expected else [])
        assert checks["M09"] == ("UNKNOWN" if name in expected else "PASS")
        assert all(v == "PASS" for k, v in checks.items() if k != "M09")
        if name in results:
            a, b = (
                read(path / name / "package/source.json") for path in (base, current)
            )
            changes[name] = local_change(a, b)
            if name not in expected:
                assert not changes[name] and a == b
    assert changes["dual"] == ["GND", "IN2"] and changes["triple"] == ["SDATA"]
    current_cases = boards()
    selected = {k: current_cases[k] for k in expected}
    cold = module_ranges.repeat(current, api, selected, cases, exe)
    return dict(before=prior, after=results, changed=changes, cold_files=cold)
