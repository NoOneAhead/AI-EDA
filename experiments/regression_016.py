"""Secondary release guards. These trials are kept outside the frozen denominator."""

from common_016 import OUT, EXE, read, product, system, write, freeze
from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
import subprocess
import json
import shutil


def main():
    freeze()
    src = (OUT / "A/system.board").read_text(encoding="utf8")
    isolation = {}

    def run(*args, input=None):
        p = subprocess.run(
            [EXE, *args],
            input=input,
            text=True,
            capture_output=True,
            encoding="utf8",
            timeout=120,
        )
        return p.returncode, json.loads(p.stdout or p.stderr)

    for name, wrong in {
        "duplicate_owner": src.replace("net ADC0 = [U1.PA0", "net ADC0 = [U1.PA9"),
        "bypass_wrong_value": src.replace(
            'C1 = device("C2012X7R2A104K125AA")', 'C1 = device("C2012X7R1C105K125AA")'
        ),
        "bad_polarity": src.replace("pin U1.PA10 = input", "pin U1.PA10 = output"),
    }.items():
        assert wrong != src
        status, defect = run("eval", "-", input=wrong)
        assert status, (name, defect)
        isolation[name] = defect
    base = product("A")
    with TemporaryDirectory() as d:
        history = Path(d) / "legacy"
        shutil.copytree("output/v0.15.0/capture", history)
        q = json.dumps({"record": str(history)})
        status, old = run("experiment", "replay", q)
        assert not status and old["status"] == "reproduced"
        record = read(history / "record.json")
        record["index"]["metrics"]["IN"]["short_pulses"] += 1
        write(history / "record.json", record)
        (history / "review.sha256").write_text(
            sha256((history / "record.json").read_bytes()).hexdigest(), encoding="ascii"
        )
        status, expected = run("experiment", "replay", q)
        assert status and "recomputed index differs" in expected["error"]
        isolation["legacy_index"] = dict(
            original=old["samples"], resealed=expected["error"]
        )
        path = Path(d) / "branch"
        shutil.copytree(OUT / "A", path)
        fw = read(path / "firmware.json")
        fw["pins"]["ADC0"] = "PA7"
        write(path / "firmware.json", fw)
        # Also recompute the outer checksum. Contract replay still has to reject.
        inventory = read(path / "inventory.json")
        inventory["firmware.json"] = sha256(
            (path / "firmware.json").read_bytes()
        ).hexdigest()
        write(path / "inventory.json", inventory)
        try:
            system(base, "verify", dir=path)
        except ValueError as e:
            assert "firmware changed" in str(e), e
            isolation["resealed_firmware"] = "rejected"
        else:
            raise AssertionError("tampered firmware admitted")
        try:
            system(base, "export", out=path)
        except ValueError as e:
            assert "new output" in str(e), e
            isolation["overwrite"] = "rejected"
        else:
            raise AssertionError("overwrote a candidate")
        assert read(path / "firmware.json") == fw
        assembly = read(OUT / "A/assembly.json")
        assembly["case"]["top"] = 4000
        status, case = run(
            "assembly", json.dumps(dict(op="check", design=assembly, view="full"))
        )
        assert not status and case["counts"]["fail"] == 0
        isolation["lid_4mm_control"] = case["counts"]
        assembly["case"]["top"] = 1000
        status, case = run(
            "assembly", json.dumps(dict(op="check", design=assembly, view="full"))
        )
        assert status != 0 and case["counts"]["fail"] > 0, str(case)[:150]
        isolation["low_lid"] = case["counts"]
        # Reallocate a real peripheral and rebuild all domains in a fresh branch.
        p = dict(base, reserve=[dict(unit="USART1")])
        branch = Path(d) / "remap"
        candidate = system(p, "export", out=branch)
        if candidate["status"] == "review_required":
            result = system(p, "verify", dir=branch)
            assert result["delivery"]["evidence"]["status"] == "consistent"
            contract = read(branch / "firmware.json")
            assert contract["uart"]["unit"] == "USART2"
            isolation["reallocation"] = dict(
                verified=True,
                pins=contract["pins"],
                dma=contract["dma1"],
                trial=result["delivery"]["trial"],
            )
        else:
            isolation["reallocation"] = dict(verified=False, candidate=candidate)
    # Additional channel counts are a non-frozen software challenge.
    # Keep every failure and never use these counts to select board heuristics.
    variants = {}
    for count in [1, 5, 6, 7]:
        req = dict(base, channels=count, id=f"extra-{count}")
        try:
            candidate = system(req, "solve", view="full", trials=8)
            variants[count] = dict(
                status=candidate["status"],
                violations=candidate["analysis"]["violations"],
                firmware=candidate["fw"]["pins"],
                delivery=candidate.get("delivery"),
                geometry=candidate.get("verification", {}).get("geometry"),
                trials=candidate.get("trials", []),
            )
        except ValueError as exc:
            variants[count] = dict(status="error", reason=str(exc)[:500])
    search = system(base, "optimize", trials=10, view="full")
    assert search["status"] == "candidate"
    result = dict(
        engine=sha256(EXE.read_bytes()).hexdigest(),
        guards=isolation,
        additional_channels=variants,
        optimized=search["delivery"],
        trials=search["trials"],
        limits="Software checks only, all auxiliary challenges outside the frozen 154.",
    )
    write(OUT / "regression.json", result)
    print("Supplementary trials", isolation, search["delivery"])


if __name__ == "__main__":
    main()
