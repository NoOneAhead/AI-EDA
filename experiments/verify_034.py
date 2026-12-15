"""Build evidence from editable sources and compare two separate CAM readers."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from common_024 import EXE, deepcopy, enc, read, run, save, sha
from readback_034 import audit
import verify_033 as old


def configure(root):
    global ROOT, OUT, ACCESS, LINES
    ROOT = root
    OUT = ROOT / "results"
    ACCESS = OUT / "access"
    LINES = OUT / "corridor"
    old.ROOT = old.previous.ROOT = old.previous.history.WORK = ROOT
    old.OUT = old.previous.OUT = old.previous.history.OUT = OUT
    old.previous.history.REPLAY = ROOT / "replay"
    old.CAN, old.FOLD, old.RAIL = (OUT / n for n in ("bus", "fold", "rail"))


def previous():
    old.previous.history.suite()
    old.previous.suite()
    old.suite()


def inspect(folder, source, output):
    design = read(source)
    after = read(folder / "result.json")
    query = dict(op="fabrication_review", design=design, repair=True)
    before = run(dict(query, repair=False), output / "denied")
    assert not before["ok"] and not (output / "denied").exists()
    artifact = output / "review"
    review = run(dict(query, detail=True), artifact)
    assert review["ok"] and not review["production"] and not review["qualified"]
    for key in ("board", "routes"):
        assert review["candidate"][key] == after[key]
    files = {p.name: p.read_bytes().decode() for p in artifact.iterdir()}
    assert files == {p.name: p.read_bytes().decode() for p in (folder / "cam").iterdir()}
    exact = run(dict(query, files=files))
    assert exact["ok"] and exact["artifact"]["status"] == "exact"
    assert exact["board"] == review["board"]
    assert exact["artifact"]["manifest_sha256"] == sha(artifact / "manifest.json")
    assert "candidate" not in exact and len(enc(exact)) <= 2048
    bad = {}
    for key in ("BOM.csv", "placement.csv", "L1.gbr", "process.json"):
        changed = files.copy()
        changed[key] = changed[key].replace("true", "false") if key == "process.json" else changed[key] + "x"
        manifest = json.loads(files["manifest.json"])
        manifest[key] = hashlib.sha256(changed[key].encode()).hexdigest()
        changed["manifest.json"] = enc(manifest).decode()
        z = run(dict(query, files=changed, detail=True))
        assert z["holds"] == ["artifact_mismatch"] and not z["ok"]
        assert {d["file"] for d in z["artifact"]["differences"]} == {key, "manifest.json"}
        bad[key] = z["holds"]
    for kind in ("pin_swap", "nc", "mpn", "duplicate", "extra_file", "missing_file", "upstream"):
        trial = deepcopy(query)
        d = trial["design"]
        s = d.get("schematic", d)
        a, b = list(s["nets"].values())[:2]
        if kind == "pin_swap":
            a[0], b[0] = b[0], a[0]
        elif kind == "nc":
            s["nc"].pop()
        elif kind == "duplicate":
            a.append(a[0])
        elif kind == "mpn":
            s["bom"][next(iter(s["bom"]))] += "-alternate"
        elif kind == "upstream":
            d["ok"] = False
        else:
            trial["files"] = files.copy()
            if kind == "extra_file":
                trial["files"]["../external"] = "untrusted"
            else:
                del trial["files"]["Mask1.gbr"]
        z = run(trial, strict=False)
        assert z.get("error") or (not z["ok"] and z["holds"])
        bad[kind] = z.get("error", z.get("holds"))
    check = audit(artifact, folder / "result.json", True, source, output)
    assert check["manifest_sha256"] == exact["artifact"]["manifest_sha256"]
    assert check["circuits"]["net_count"] == exact["assembly"]["nets"]
    assert len(check["access"]["dedicated"]) == 3 and not check["access"]["missing_dedicated"]
    save(output / "independent.json", check)
    return dict(source=sha(source), result=sha(folder / "result.json"), independent=sha(output / "independent.json"),
                manifest=sha(artifact / "manifest.json"), exact=exact, rejected=bad, bytes=len(enc(exact)))


def controls(folder, output):
    d = read(folder / "source.json")
    query = dict(op="fabrication_review", design=d, repair=True)
    z = run(query, output / "rejected")
    assert not z["ok"] and "upstream" in z["holds"] and z["artifact"]["status"] == "blocked"
    assert not (output / "rejected").exists()
    if folder.name == "can485":
        assert "power_or_thermal" in z["holds"]
        assert z["power"]["max_rise_k"] == read(folder / "repaired-thermal.json")["max_rise_k"]
        del d["recommended_conditions"]
        assert "missing power conditions" in run(query, strict=False)["error"]
    else:
        assert z["access"]["status"] == "input_open"
        del d["link"]
        assert "original link spec" in run(query, strict=False)["error"]
    return z


def review():
    data = dict(engine=sha(EXE), cases={}, blocked={})
    for name in ("can485", "usb4000", "usb8000", "usblaunch"):
        print("checking", name, flush=True)
        folder = ACCESS / name
        output = folder / "verification"
        output.mkdir()
        if name in ("can485", "usb4000"):
            data["blocked"][name] = controls(folder, output)
        if name == "usb4000":
            continue
        source = folder / ("geometry-only-source.json" if name == "can485" else "source.json")
        data["cases"][name] = inspect(folder, source, output)
    save(ACCESS / "binding.json", data)


def baseline():
    for name, path, src, cam in [
        ("can485", "v0.33.0/bus", "carrier.json", "geometry-cam"),
        ("usb8000", "v0.32.0/exploration", "candidate.json", "cam"),
        ("usblaunch", "v0.33.0/fold/launch", "candidate.json", "cam"),
    ]:
        root = Path("output") / path
        verify = ACCESS / name / "verification"
        orig = audit(root / cam, root / src, True, None, verify)
        assert len(orig["access"]["missing_dedicated"]) == 3
        assert len(orig["negative"]) == 20 and len(orig["comparison"]["accepted_mutations"]) == 12
        save(verify / "before.json", orig)


def suite():
    env = dict(os.environ, AIEDA_EXE=str(EXE), CORRIDOR_BASE=os.environ["AIEDA_033"], CORRIDOR_OUT=str(LINES))
    subprocess.run([sys.executable, "-B", "experiments/corridor_034.py"], check=True, env=env)
    subprocess.run([sys.executable, "-B", "experiments/dft_034.py", "--exe", EXE, "--out", ACCESS], check=True, env=env)
    review()
    baseline()


def gate(version="0.34.0"):
    old.gate(version)
    v = read(OUT / "validation.json")
    link = read(LINES / "evidence.json")
    checks = read(ACCESS / "binding.json")
    summary = read(ACCESS / "summary.json")
    assert v["engine"] == checks["engine"] == link["engines"]["current"] == sha(EXE)
    assert link["engines"]["baseline"] == sha(os.environ["AIEDA_033"])
    assert link["original"]["current"] == v["transfer_link"]["routed"] == 8
    assert link["original"]["baseline"] == 3 and len(link["rejections"]) == 6 and len(link["cases"]) == 40
    assert set(checks["cases"]) == {"can485", "usb8000", "usblaunch"}
    assert set(checks["blocked"]) == {"can485", "usb4000"}
    assert not summary["can485"]["thermal"]["repaired_ok"]
    assert summary["usb4000"]["status"] == "input_open"
    v.update(corridor=dict(original=link["original"], extra=link["other"]), fabrication={})
    files = [ACCESS / "binding.json", ACCESS / "summary.json", LINES / "evidence.json"]
    for name, row in checks["cases"].items():
        p = ACCESS / name
        f = p / "verification/independent.json"
        m = p / "verification/review/manifest.json"
        assert sha(f) == row["independent"] and sha(m) == row["manifest"]
        assert sha(p / "result.json") == row["result"]
        source = p / ("geometry-only-source.json" if name == "can485" else "source.json")
        assert sha(source) == row["source"]
        files.extend([source, f, m, p / "result.json"])
        previous_file = f.with_name("before.json")
        files.append(previous_file)
        orig = read(previous_file)
        assert len(orig["negative"]) == 20 and len(orig["comparison"]["accepted_mutations"]) == 12
        assert len(orig["access"]["missing_dedicated"]) == 3
        z = read(f)
        assert len(z["negative"]) == 23 and len(z["comparison"]["accepted_mutations"]) == 14
        assert row["exact"]["access"]["added"] == 3 and len(row["rejected"]) == 11
        v["fabrication"][name] = dict(nets=z["circuits"]["net_count"], bytes=row["bytes"],
                                     probes=len(z["access"]["dedicated"]), injected=len(z["negative"]))
    for path in files:
        v["files"][path.relative_to(ROOT).as_posix()] = sha(path)
    save(OUT / "validation.json", v)
    print(v["corridor"], v["fabrication"])


configure(Path("build/s34"))
if __name__ == "__main__":
    actions = {"previous":previous, "current":suite, "review":review, "gate":gate}
    if not __debug__ or len(sys.argv) != 2 or sys.argv[1] not in (*actions, "all"):
        raise SystemExit("python experiments/verify_034.py all|previous|current|review|gate")
    if sys.argv[1] == "all":
        previous()
        suite()
        gate()
    else:
        actions[sys.argv[1]]()
