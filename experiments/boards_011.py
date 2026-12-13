"""Build and independently audit the 0.11 manufacturing corpus. No external services."""

from pathlib import Path
from hashlib import sha256
from collections import Counter
import json
import os
import subprocess
import sys
import tempfile

from verify_011 import verify

ROOT = Path(__file__).resolve().parents[1]
OLD = ROOT / "output/v0.7.0"
B2 = ROOT / "output/v0.10.0/optimization/3"
DESIGNS = {
    k: OLD / k / "source.board"
    for k in ("mcu", "stm32", "stm32-4", "f405", "distribution")
}
for name, folder in [
    ("B1", ROOT / "output/v0.9.0/sensor"),
    ("B2", ROOT / "output/v0.9.0/sensor_gain"),
    ("B2opt", B2),
]:
    (DESIGNS[name],) = folder.glob("*/source.board")
SUPPLY = dict(snapshot="market", as_of=1797168660, policy=dict(allow_estimates=True))
EXE = ROOT / "target/release/aieda.exe"
load = lambda name: json.loads(Path(name).read_bytes())


def save(file, v):
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(
        json.dumps(v, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def run(*args, fail=False):
    cmd = [
        EXE,
        *[
            json.dumps(s, separators=(",", ":")) if isinstance(s, dict) else s
            for s in args
        ],
    ]
    r = subprocess.run(
        cmd,
        capture_output=True,
        env=dict(os.environ, AIEDA_LIBRARY=str(ROOT / "library")),
    )
    if fail:
        assert r.returncode != 0, (args, r.stdout[:200])
        return json.loads(r.stdout or r.stderr)
    assert not r.returncode, (args[:2], r.stdout[:400], r.stderr[:400])
    return json.loads(r.stdout)


def audit(src, q, dest, replay=True):
    summary = run("manufacture", src, q, "--out", dest)
    summary.pop("elapsed_us")
    result = {"summary": summary}
    if replay:
        result["replay"] = run("manufacturing_verify", dest)
    result["decoded"] = verify(dest, sha256(src.read_bytes()).hexdigest())
    for k in ("dfm", "dfa"):
        raw = load(dest / (k + ".json"))
        result[k] = dict(
            issues=dict(Counter(x["rule"] for x in raw["issues"])),
            margins=raw["min_margin"],
        )
    result["panel"] = load(dest / "panel.json")
    result["cost"] = load(dest / "cost.json")
    result["missing"] = load(dest / "dft.json")["missing"]
    return result


def historical(out):
    records = {}
    with tempfile.TemporaryDirectory() as temp:
        for k, board in DESIGNS.items():
            for profile in ("conservative", "economy", "fine"):
                print(k, profile, flush=True)
                q = dict(profile=profile)
                key = k + "-" + profile
                dest = Path(temp) / key
                try:
                    data = audit(board, q, dest)
                    if data["summary"]["repairable"]:
                        change = audit(
                            board,
                            dict(q, op="manufacturing_repair"),
                            Path(temp) / (key + "-repair"),
                        )
                        trial = load(Path(temp) / (key + "-repair") / "repair.json")
                        data["repair"] = dict(
                            result=trial["result"],
                            after=change["summary"],
                            actions=trial["actions"],
                            decoded=change["decoded"],
                        )
                    else:
                        data["repair"] = dict(result="none_in_safe_scope")
                    records[key] = data
                except Exception as e:
                    records[key] = {"error": repr(e)}
                    print("FAILED", repr(e)[:360], flush=True)
                save(out / "history.json", records)
    assert not any("error" in v for v in records.values())


def campaign(out):
    from reference_010 import prev, sweep

    src = ROOT / "examples/industrial.board"
    base = DESIGNS["B2opt"]
    assert [
        x for x in src.read_text().splitlines() if not x.startswith("manufacture ")
    ] == base.read_text().splitlines()
    report, *ctx = prev.verify_case(B2)
    spec = load(B2 / "source.intent")
    model = load(ROOT / "library/options/electrical/REF3433IDBVR.json")
    nominal = sweep(spec, ctx, model, mode="nominal_reference")
    extended = sweep(spec, ctx, model)
    assert (
        len(report["corners"]) == 32
        and nominal["samples"] == 65536
        and extended["samples"] == 2097152
    )
    result = dict(
        scope="same verified topology; new PCB parasitics evaluated separately at nominal load",
        source_sha256=sha256(src.read_bytes()).hexdigest(),
        baseline_sha256=sha256(base.read_bytes()).hexdigest(),
        requirements=spec["output"],
        corners=report["corners"],
        nominal_reference=nominal,
        extended=extended,
    )
    old = load(B2 / "search.json")["candidates"][0]
    raw = {}
    with tempfile.TemporaryDirectory() as tmp:
        for key, path in [("original", base), ("industrial", src)]:
            data = {}
            q = old["physical"]["annotate"]["request"]
            annotated = run("physics", path, q)
            assert annotated["status"] == "pass", annotated
            ir = annotated["circuit"]
            (terminal,) = [
                x["p"] for x in ir["parts"] if isinstance(x, dict) and x["id"] == "Load"
            ]
            file = Path(tmp) / "ac.json"
            save(file, ir)
            ac = run(
                "sim",
                file,
                dict(
                    op="ac",
                    out=terminal,
                    start=0.001,
                    stop=old["physical"]["loaded_ac"]["waveform"][-1][0],
                    points=241,
                    waveform=True,
                ),
            )
            assert len(ac.get("waveform", [])) == 241, str(ac)[:300]
            data.update(
                output_parasitics=annotated["extracted"],
                gain=ac["waveform"][0][3],
                bias=annotated["metrics"]["i:Load"] * 100000,
                cutoff=ac["metrics"]["high_3db_hz"],
                ac_points=241,
            )
            data["nominal_with_copper"] = all(
                float(pair[0].rstrip("HzV") if isinstance(pair[0], str) else pair[0])
                <= data[k]
                <= float(pair[1].rstrip("HzV") if isinstance(pair[1], str) else pair[1])
                for k, pair in spec["output"].items()
                if k in {"bias", "gain", "cutoff"}
            )
            for label in ["coupled", "power"]:
                job = old["physical"]["thermal"]["request"].copy()
                if label == "power":
                    job["op"] = label
                    for name in ("ambient_c", "h_w_m2k", "watts"):
                        job.pop(name, None)
                v = run("physics", path, job)
                assert v["status"] in ("computed", "pass"), v
                data[label] = dict(
                    request=job,
                    **{
                        k: v.get(k)
                        for k in [
                            "status",
                            "metrics",
                            "numeric",
                            "feedback",
                            "cold_delta",
                            "balance_w",
                            "scope",
                        ]
                    },
                )
            data["geometry"] = {
                k: v
                for k, v in run("eval", path).items()
                if k in ("parts", "nets", "length_um", "vias")
            }
            result[key] = data
            raw[key] = (
                load(out / "industrial" / "pins.json")
                if key == "industrial"
                else prev.independent.decode(base.parent)[1]
            )
    pins = {
        (x["id"].split(".")[0], int(x["id"].split(".")[1])): x["net"]
        for x in raw["industrial"]
        if not x["id"].startswith("TPM")
    }
    assert all(
        pins[k] == v for k, v in raw["original"].items() if v and not v.startswith("~")
    )
    result["unchanged_mapped_terminals"] = len(raw["original"])
    result["length_delta_um"] = (
        result["industrial"]["geometry"]["length_um"]
        - result["original"]["geometry"]["length_um"]
    )
    save(out / "electrical.json", result)
    print(
        "stress",
        nominal["failed"],
        extended["failed"],
        "gain",
        result["industrial"]["gain"],
        flush=True,
    )


def samples(out):
    src = ROOT / "examples/industrial.board"
    sense = ROOT / "examples/sense.board"
    records = {}
    for name, path, q in [
        ("industrial", src, dict(finish="ENIG", supply=SUPPLY, quantity=10)),
        ("sense", sense, dict(finish="ENIG", coordinates="component")),
        ("sense-variant", sense, dict(finish="ENIG", dnp=["C2"], coordinates="top")),
        (
            "sense-panel",
            sense,
            dict(
                finish="ENIG",
                coordinates="component",
                panel=dict(method="route", rotation=90, alternate=True, rows=2, cols=2),
            ),
        ),
    ]:
        print(name, flush=True)
        records[name] = audit(path, q, out / name)
    for count in (10, 100, 1000):
        q = dict(
            op="panelize",
            finish="ENIG",
            panel=dict(
                method="route", max=[180000, 140000], alternate=True, max_count=12
            ),
            supply=SUPPLY,
            quantity=count,
        )
        name = "batch-" + str(count)
        records[name] = audit(src, q, out / name)
        print(name, records[name]["panel"]["production"], flush=True)
    records["public_profile"] = run(
        "manufacture", src, dict(profile="jlc", detail=True, finish="ENIG")
    )
    records["public_profile"].pop("elapsed_us")
    save(out / "samples.json", records)
    campaign(out)


def panels(out):
    records = {}
    for k in ("distribution", "B2opt"):
        for name, config in [
            ("single", None),
            (
                "2x2",
                dict(
                    rows=2,
                    cols=2,
                    method="route",
                    mouse_bites=dict(diameter=500, pitch=800),
                ),
            ),
            (
                "rotated",
                dict(
                    rows=3,
                    cols=3,
                    rotation=90,
                    alternate=True,
                    max=[172000, 187000],
                    method="route",
                ),
            ),
            ("vcut", dict(rows=2, cols=3, method="vcut")),
            ("auto", dict(max=[195000, 153000], max_count=16)),
        ]:
            key = k + "-" + name
            q = dict(
                quantity=100,
                finish="ENIG",
                panel=config,
                test=dict(mode="bed", diameter=1300, crown=True, face="bottom"),
            )
            print(key, flush=True)
            with tempfile.TemporaryDirectory() as tmp:
                path = out / key if name in ("2x2", "vcut") else Path(tmp) / key
                records[key] = audit(DESIGNS[k], q, path)
            save(out / "panels.json", records)


def followup(out):
    # Physical trials are opt-in, use the exact locked loads and a separate review directory.
    design = ROOT / "examples/industrial.board"
    data = load(out / "electrical.json")
    metrics = data["industrial"]
    scenario = metrics["coupled"]["request"]
    cfg = dict(
        profile="conservative",
        op="manufacturing_repair",
        finish="ENIG",
        supply=SUPPLY,
        quantity=100,
        route_trial=dict(
            physical=[dict(query=scenario, metric=k) for k in ["max_drop_v", "rise_k"]]
        ),
    )
    candidate = run("manufacture", design, cfg)["route_trial"]
    assert candidate["result"] == "proposed_only", candidate
    with tempfile.TemporaryDirectory() as temp:
        source = Path(temp) / "repaired.board"
        source.write_text(candidate.pop("source"), encoding="utf8", newline="\n")
        q = dict(profile="conservative", finish="ENIG", supply=SUPPLY, quantity=100)
        before = run("manufacture", design, q)
        before.pop("elapsed_us")
        verified = audit(source, q, out / "repair")
        job = load(B2 / "search.json")["candidates"][0]["physical"]["annotate"][
            "request"
        ]
        contact = run("physics", source, job)
        assert contact["status"] == "pass"
        ckt = contact["circuit"]
        (node,) = [
            x["p"] for x in ckt["parts"] if isinstance(x, dict) and x["id"] == "Load"
        ]
        model = Path(temp) / "trial.json"
        save(model, ckt)
        ac = run(
            "sim",
            model,
            dict(op="ac", out=node, start=0.001, stop=20000, points=241, waveform=True),
        )
        values = dict(
            gain=ac["waveform"][0][3],
            bias=contact["metrics"]["i:Load"] * 100000,
            cutoff=ac["metrics"]["high_3db_hz"],
        )
        for k, x in values.items():
            low, high = map(
                lambda v: float(str(v).rstrip("VHz")), data["requirements"][k]
            )
            assert low <= x <= high
        save(
            out / "repair-evidence.json",
            dict(
                before=before,
                candidate=candidate,
                verified=verified,
                loaded=values,
                extracted=contact["extracted"],
                status="proposal; no production release",
            ),
        )
    plan = dict(
        mode="bed",
        face="top",
        nets=["VIN", "GND", "VCC", "VREF", "IN", "REF", "OUT"],
        measure=[],
    )
    for k, unit, error in [
        ("bias", "V", 0.001),
        ("gain", "V/V", 0.002),
        ("cutoff", "Hz", 1.0),
    ]:
        dev = max(abs(c["values"][k] - metrics[k]) for c in data["corners"])
        plan["measure"].append(
            dict(
                net="OUT",
                function=k,
                condition="VIN nominal 5 V, input bias 1.65 V, 100 kOhm load; small-signal scan for gain and cutoff",
                stimulus="small signal AC" if k != "bias" else "DC",
                instrument="network analyzer" if k != "bias" else "DMM",
                units=unit,
                prediction=metrics[k],
                part_error=dev,
                measurement_error=error,
                model_source="electrical.json/industrial and 32 R/C scenarios",
                limitations="instrument assumptions, additional reference/temperature errors, fixture and limits unapproved",
                failure="wrong passive, open feedback, power or probe error",
            )
        )
    for net, task in [
        ("VIN", "unpowered resistance to GND"),
        ("VREF", "independent reference"),
        ("VCC", "rail voltage"),
        ("REF", "buffered divider"),
        ("IN", "input bias"),
    ]:
        plan["measure"].append(
            dict(
                net=net,
                function=task,
                condition="unpowered" if net == "VIN" else "nominal model",
                instrument="DMM",
                stimulus="candidate only",
                model_source="source.board",
                limitations="no validated excitation or acceptance limits",
            )
        )
    evidence = audit(design, dict(test=plan, finish="ENIG"), out / "test-plan")
    save(
        out / "review.json",
        dict(
            testplan=evidence,
            environment="software only",
            physical_model_checked=["original", "industrial", "repair"],
            cam_verified="independent nominal subset in history, panels, samples, repair-evidence and review",
            factory_review_required=True,
            prototype_required=True,
            hardware_verified=False,
        ),
    )


if __name__ == "__main__":
    EXE = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2])
    jobs = {
        "history": historical,
        "samples": samples,
        "panels": panels,
        "followup": followup,
    }
    for arg in sys.argv[3:] or jobs:
        jobs[arg](out)
