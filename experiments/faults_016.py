"""Frozen scenario list. Cause edits, never hand the detector a fault ID."""

from copy import deepcopy
from common_016 import OUT, freeze, product, read, system, write


def inject(req, name, fw):
    p = deepcopy(req)
    changes = {}
    expected = set(name.split("+"))
    for fault in name.split("+"):
        if fault == "pin":
            changes["pins"] = dict(fw["pins"], DIR=fw["pins"]["TX"])
            expected.add("firmware")
        if fault == "dma":
            changes["dma"] = dict(fw["dma1"], TX=1)
        if fault == "acquisition":
            changes["cycles"] = 1.5
        if fault == "residue":
            changes["hold_extra_v"] = 0.003
        if fault == "range":
            changes["stimuli"] = [0.0, 1.65, 1.65, 1.65]
        if fault == "reference":
            changes["reference"] = "REF3433"
        if fault == "drive":
            changes["settle_available_ms"] = 0.01
        if fault == "capacity":
            changes["capacity_a"] = 0.03
        if fault == "temperature":
            changes["theta_k_w"] = 400.0
        if fault == "drift":
            changes["bias_ref_v"] = 3.31
        if fault == "alias":
            changes["filter_nf"] = 3.0
            expected.add("cutoff_hz")
        if fault == "throughput":
            p["allow"]["baud"] = [115200]
        if fault == "direction":
            changes["direction"] = False
        if fault == "level":
            changes["level_v"] = 5.0
        if fault == "termination":
            changes["termination"] = 1
        if fault == "decoupling":
            changes["decoupling"] = False
        if fault == "return_path":
            changes["return_path"] = False
        if fault == "coupling":
            changes["coupling_clear"] = False
        if fault == "probe":
            changes["probe_access"] = False
        if fault == "enclosure":
            changes["case_clear"] = False
        if fault == "stock":
            changes["stock"] = False
        if fault == "firmware":
            changes["firmware"] = dict(fw["pins"], ADC0="PA7")
    return p, changes, expected


def run():
    spec = freeze()["expectations"]
    req = product("A")
    base = read(OUT / "A" / "system.json")
    fault_cases = {}
    for name in spec["faults"]:
        p, state, expected = inject(req, name, base["fw"])
        v = system(p, "repair", view="full", state=state)
        found = {r["code"] for r in v["analysis"]["violations"]}
        repair = v["repair"]
        rechecked = False
        if repair["status"] == "model_rechecked":
            branch = state.copy()
            for patch in repair["patch"]:
                branch[patch["field"]] = patch["after"]
            rechecked = (
                system(p, "verify" if not branch else "budget", state=branch)["status"]
                == "candidate"
            )
            assert rechecked
        fault_cases[name] = dict(
            expected=sorted(expected),
            found=sorted(found),
            missed=sorted(expected - found),
            extra=sorted(found - expected),
            passed=found == expected,
            cost=repair["cost_fields"],
            rechecked=rechecked,
            remaining=[x["code"] for x in repair["remaining"]],
            scope="scenario overrides or requirement, no hardware",
        )
    fault_cases["clean"] = dict(passed=system(req, "diagnose")["failures"] == [])
    lab = {}
    original = read(OUT / "A" / "scanner.json")["frames"]
    for name in spec["lab"] + ["clean"]:
        data = deepcopy(original)
        expected = set() if name == "clean" else set(name.split("+"))
        for frame in data:
            rows = frame["samples"]
            if "gain" in expected:
                rows[0]["code"] = round(2048 + 0.8 * (rows[0]["code"] - 2048))
            if "bias" in expected:
                for row in rows:
                    row["code"] += 30
            if "acquisition" in expected:
                rows[1]["first_code"] = rows[1]["code"] + 40
            if "order" in expected:
                rows[0]["pad"], rows[1]["pad"] = rows[1]["pad"], rows[0]["pad"]
            if "swap" in expected:
                rows[0]["channel"], rows[1]["channel"] = 1, 0
            if "clock" in expected:
                frame["time_s"] *= 1.05
        if "loss" in expected:
            del data[3]
        v = system(req, "diagnose", capture=data, field="/lab")
        found = set(v["findings"])
        lab[name] = dict(
            expected=sorted(expected),
            found=sorted(found),
            missed=sorted(expected - found),
            extra=sorted(found - expected),
            passed=expected == found,
            fit=v["calibration"],
        )
    return dict(design=fault_cases, offline=lab)


if __name__ == "__main__":
    write(OUT / "faults.json", run())
