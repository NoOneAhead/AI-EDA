"""Rebuild original, recovery and independent evidence using the shipping executable."""
from pathlib import Path
import sys
from common_024 import EXE, read, save, sha
from hardware_037 import mcp, tokenizer
from verify_041 import python
import verify_046 as old
from matrix_047 import run_set


def configure(root):
    global ROOT, OUT, CAN, ADC, PORT
    ROOT = root
    OUT = root / "results"
    CAN = OUT / "field47"
    ADC = OUT / "filter47"
    PORT = OUT / "multiport47"
    old.configure(root)


def history():
    old.old.previous()


def features():
    old.old.revisions()
    old.old.bridge()
    old.old.sampling()
    old.old.sheets()
    old.old.systems()


def delivery():
    old.packages()
    old.usb()
    old.contacts()
    old.sections()


def matrices():
    run_set(OUT, True)
    run_set(OUT, False)


def previous():
    history()
    features()
    delivery()
    matrices()


def comparison(directory, name, q, expected, fields):
    reply, costs = mcp(EXE, q, tokenizer())
    for k in fields:
        assert reply[k] == expected[k], k
    save(directory / (name + ".json"), dict(engine=sha(EXE), mcp=costs, response=reply))


def field():
    python("carrier_recovery_047", "--exe", EXE, "--out", CAN, "--short")
    python("can_evidence_047", "--design", CAN / "result.json", "--cam", CAN / "CAM",
           "--exe", EXE, "--refined", "--faults", "--out", CAN / "independent.json")
    compact = read(CAN / "compact.json")
    q = read(CAN / "request.json")
    q.pop("detail")
    comparison(CAN, "mcp", q, compact, ["ok", "qualified", "acceptance", "key", "status"])


def ports():
    python("reference_047", "--exe", EXE, "--out", PORT)
    q = read("examples/acceptance/precision-review.json")
    nominal = read(PORT / "summary.json")["cases"]["nominal"]
    comparison(PORT, "mcp", q, nominal,
               ["board", "worst_mv", "remaining_na", "pulse_mv_pp", "status"])


def precision():
    python("precision_recovery_047", "--exe", EXE, "--out", ADC)
    for label in ("baseline", "leak", "hysteresis", "ripple", "replay"):
        extra = ["--cam", ADC / "CAM"] if label == "replay" else []
        python("precision_evidence_047", "--design", ADC / (label + ".json"),
               "--source", ADC / (label + ".source.json"), "--faults", *extra,
               "--out", ADC / (label + ".check.json"))
    brief = read(ADC / "leak.source.json")
    brief.pop("detail")
    comparison(ADC, "mcp", brief, read(ADC / "leak.json"),
               ["baseline_review_ok", "ok", "acceptance", "key", "status"])
    a = read(ADC / "mcp.json")["response"]["recovery"]
    b = read(ADC / "leak.json")["recovery"]
    for key in ("selected", "key", "worst_mv", "conditional_screen"):
        assert a[key] == b[key], key


def current():
    field()
    ports()
    precision()


def gate(version="0.47.0"):
    old.gate(version)
    v = read(OUT / "validation.json")
    eng = sha(EXE)
    assert eng == v["engine"]
    for folder in (PORT, CAN, ADC):
        assert read(folder / "mcp.json")["engine"] == eng
    z = read(PORT / "summary.json")
    assert z["engine"] == eng and len(z["checks"]) == 2 and len(z["rejected"]) >= 11
    assert all(len(x["checks"]) == 2 and x["max_matrix_error_ohm"] < 1e-8
               for x in z["checks"])
    assert z["batch"]["primary_ok"] and not z["batch"]["ok"]
    assert len(z["batch"]["sweep"]) == 3 and z["batch"]["cost"]["electrothermal_runs"] == 2
    for family in ("lanes", "mesh"):
        path = OUT / family
        campaign=read(path / "summary.json")
        shards=campaign["shards"]
        assert sum(part["count"] for part in shards)==len(campaign["cases"])==73
        for part in shards:
            assert part["digest"]==sha(path/"_shards"/str(part["index"])/"summary.json")
    f = read(CAN / "independent.json")
    s = read(CAN / "summary.json")
    assert f["status"] == "HOLD" and len(f["faults"]) >= 43
    assert f["pressure"]["executable"] == eng and s["cam"]["nets"] == 15
    assert s["original_k"] > 30 and len(s["rejected"]) >= 5
    assert read(CAN / "result.json")["recovery"]["candidate"]["access"]["key"] == s["key"]
    v["field_recovery"] = dict(key=s["key"], status=f["status"], rejected=len(f["faults"]),
                               original_k=s["original_k"], sweep_k=s["sweep_k"])
    cases = {}
    for label in ("baseline", "leak", "hysteresis", "ripple", "replay"):
        audit = read(ADC / (label + ".check.json"))
        assert audit["status"] == "HOLD" and not audit["qualified"] and len(audit["faults"]) >= 34
        if label == "replay":
            continue
        r = read(ADC / (label + ".json"))["recovery"]
        assert len(r["rows"]) == 9
        assert r["conditional_screen"] == (label in ("leak", "baseline"))
        cases[label] = {k: r.get(k) for k in ("key", "selected", "worst_mv", "baseline", "status")}
    assert read(ADC / "leak.json")["ok"] is False
    assert read(ADC / "replay.json")["worst_mv"] == cases["leak"]["worst_mv"]
    v["precision_recovery"] = cases
    v["multiport"] = z["checks"]
    for folder in (PORT, CAN, ADC):
        for p in sorted(folder.rglob("*")):
            if p.is_file():
                v["files"][p.relative_to(ROOT).as_posix()] = sha(p)
    save(OUT / "validation.json", v)
    print(v["field_recovery"], cases)


configure(Path("build/s47"))
if __name__ == "__main__":
    actions = {f.__name__: f for f in (previous, history, features, delivery, matrices, field, ports, precision, current, gate)}
    if not __debug__ or len(sys.argv) != 2 or sys.argv[1] not in (*actions, "all"):
        raise SystemExit("python -B experiments/verify_047.py all|" + "|".join(actions))
    if sys.argv[1] == "all":
        previous()
        current()
        gate()
    else:
        actions[sys.argv[1]]()
