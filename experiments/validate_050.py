"""Export all accepted benchmark edits. Check both paths independently.
Usage: python experiments/validate_050.py dist/aieda.exe output/v0.5.0/benchmark.json
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from bench_040 import Probe, ROOT, edited_code
from verify_050 import check


def validate(exe, fixture, pairs, folder):
    probe = Probe(exe, cwd=folder)
    source = (ROOT / "examples" / (fixture + ".board")).read_text(encoding="utf-8")

    def call(tool, ok=True, **args):
        data, item = probe.call(tool, **args)
        assert item["ok"] == ok, (fixture, tool, data)
        return data

    def audit(path, edits):
        assert json.loads(subprocess.check_output([exe, "verify", path]))["status"] == "pass"
        poses = json.loads(subprocess.check_output([exe, "place", path / "source.board"]))["parts"]
        for edit in edits:
            assert poses[edit["id"]] == [*edit["at_um"], edit["rot"]]
        return check(path, fixture)

    results = {}
    try:
        rev = call("eval", code=source)["rev"]
        call("tx", action="checkpoint", base=rev, tag="initial")
        original = call("inspect", topic="quality")
        for case in pairs:
            name, edits = case["name"], case["edits"]
            current = case["trials"][0]
            print(f"{fixture} {name}", file=sys.stderr, flush=True)
            step = results[name] = {}
            ok = current["inc"]["ok"]
            preview = call("eval", ok, base=rev, edits=edits, preview=True, delta=True)
            assert preview["rev"] == rev
            branch = call("eval", ok, base=rev, edits=edits, branch=name, delta=True)
            assert call("inspect", topic="source")["code"] == source
            base = Path(folder) / name
            if ok:
                assert preview["delta"] == branch["delta"]
                assert call("tx", action="compare", base=rev, tag=name)["delta"] == preview["delta"]
                rev = call("tx", action="checkout", base=rev, tag=name)["rev"]
                call("export", dir=name, base=rev)
                step["inc"] = audit(base, edits)
                step["cost"] = branch["cost"]
                rev = call("tx", action="rollback", tag="initial", base=rev)["rev"]
            else:
                assert preview["code"] == branch["code"] == current["inc"]["code"]
                step["inc"] = dict(rejected=preview["code"], error=preview["error"])
            assert call("inspect", topic="source")["code"] == source
            reset = call("inspect", topic="quality")
            assert all(v == reset[k] for k, v in original.items() if k not in ("us", "rev"))
            step["state_restored"] = True
            full = Path(folder) / (name+"-cold")
            src = full.with_suffix(".board")
            src.write_text(edited_code(source, edits), encoding="utf-8", newline="\n")
            run = subprocess.run([exe, "export", src, "--out", full], capture_output=True)
            assert (run.returncode == 0) == current["full"]["ok"], run.stdout
            if run.returncode:
                err = json.loads(run.stdout)
                assert err["code"] == current["full"]["code"]
                step["full"] = dict(rejected=err["code"], error=err["error"])
                continue
            step["full"] = audit(full, edits)
            if ok:
                for k in ("nets", "terminals", "layers", "connectivity", "geometry", "mask_paste"):
                    assert step["inc"][k] == step["full"][k]
                assert (base / "bom.csv").read_bytes() == (full / "bom.csv").read_bytes()
                a, b = [json.loads((p / "erc.json").read_bytes()) for p in (base, full)]
                for k in ("devices", "issues", "pins", "status", "pullups"):
                    assert a[k] == b[k], (fixture, name, k)
                step["same_logic_bom_and_requested_poses"] = True
        bad = call("eval", False, base=rev, edits=[*pairs[0]["edits"], {"id": "missing", "rot": 90}])
        assert bad["rev"] == rev and call("inspect", topic="source")["code"] == source
        results["failed_batch"] = dict(code=bad["code"], unchanged=True)
        return results
    finally:
        probe.close()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Requires assertions enabled")
    binary = Path(sys.argv[1]).resolve()
    data = json.loads(Path(sys.argv[2]).read_bytes())["sessions"]
    evidence = {}
    for key in ("stm32", "stm32-4", "f405"):
        with tempfile.TemporaryDirectory() as work:
            evidence[key] = validate(binary, key, data[key]["pairs"], work)
    print(json.dumps(evidence, indent=2))
