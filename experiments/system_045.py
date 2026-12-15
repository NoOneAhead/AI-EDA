"""Verify discovery by compiling each board independently, tracing the cables,
and checking that a changed binding cannot inherit a generation claim."""

from pathlib import Path
from copy import deepcopy
import argparse
import json
from common_024 import read, sha, save, EXE, run
from hardware_037 import call, mcp, tokenizer
from harness_parts_044 import canonical
from verify_041 import python


def offline(request, response, folder, exe):
    materialized = response["materialized"]
    nested = deepcopy(materialized)
    resolved = {b["id"]: b["design"] for b in materialized["boards"]}
    for text, b in zip(request["boards"], nested["boards"], strict=True):
        assert text["id"] == b["id"]
        q = dict(
            op="hardware_brief",
            stage="compile",
            text=text["text"],
            size_mm=text["size_mm"],
            layers=text["layers"],
        )
        spec = run(q, exe=exe)["spec"]
        if spec["op"] == "sensor_interface":
            clk = next(
                link["rate_hz"]
                for link in request["links"]
                if link["device"] == b["id"]
            )
            assert spec.get("sclk_hz", clk) == clk
            spec["sclk_hz"] = clk
        assert canonical(spec) == response["generation"][b["id"]]["request_sha256"]
        b["design"] = spec
        sol = resolved[b["id"]]["solution"]
        check = run(dict(op="check", board=sol["board"], routes=sol["routes"]), exe=exe)
        assert check["ok"] and not check["open"]
    assert len(nested["links"]) == len(request["links"])
    for a, z in zip(request["links"], nested["links"], strict=True):
        for key in ("id", "length_mm", "rate_hz", "protocol"):
            assert a[key] == z[key]
        assert a["controller"] == z["a"]["board"] and a["device"] == z["b"]["board"]
    save(folder / "expanded.json", nested)
    save(folder / "boards.json", materialized)
    python(
        "harness_parts_044",
        "--input",
        folder / "expanded.json",
        "--materialized",
        folder / "boards.json",
        "--response",
        folder / "result.json",
        "--out",
        folder / "audit.json",
    )
    review = read(folder / "audit.json")
    assert review["review"] == "MATCH" and not review["qualified"]
    assert review["system"]["system_status"] == response["status"]
    # Replaying actual board data must not elevate an imported board's trust.
    again = run(materialized, exe=exe)
    assert again["key"] == response["key"] and again["cables"] == response["cables"]
    assert sum(i.get("issue") == "upstream_unreplayed" for i in again["holds"]) == len(
        resolved
    )
    return review["system"]


def trial(source, exe, path):
    save(path / "source.json", source)
    r, cost = call(exe, dict(source, detail=True), None)
    save(path / "result.json", r)
    assert not r["qualified"] and not r["measured"] and not r["production"]
    assert r["wiring_ok"] and r["status"] == "electrical_hold" and not r["ok"]
    proof = offline(source, r, path, exe)
    return dict(
        key=r["key"],
        status=r["status"],
        connected=proof["conductors"],
        boards=r["discovery"]["boards"],
        holds=r["holds"],
        source=sha(path / "source.json"),
        result=sha(path / "result.json"),
        audit=sha(path / "audit.json"),
        cli=cost,
    )


def replay(exe, source, root):
    cases = {}
    for n, idx in (("all", None), ("uart", 0), ("spi", 1)):
        q = deepcopy(source)
        if idx is not None:
            q["links"] = q["links"][idx : idx + 1]
            link = q["links"][0]
            q["boards"] = [
                b
                for b in reversed(q["boards"])
                if b["id"] in [link["controller"], link["device"]]
            ]
            link["length_mm"] += 50
        cases[n] = trial(q, exe, root / n)
    result, metrics = mcp(exe, source, tokenizer())
    assert (
        result["key"] == cases["all"]["key"]
        and result["holds"] == cases["all"]["holds"]
    )
    assert "materialized" not in result and not result["qualified"]
    denied = []
    for idx, key, value in [
        (0, "protocol", "can"),
        (0, "rate_hz", 2000000),
        (1, "rate_hz", 0),
        (1, "length_mm", 0),
        (1, "controller", "sample"),
        (0, "device", "unknown"),
        (1, "allow_prescaler", False),
        (1, "id", "serial"),
        (1, "force", True),
    ]:
        bad = deepcopy(source)
        bad["links"][idx][key] = value
        error = run(bad, strict=False, exe=exe)
        assert "error" in error
        denied.append(dict(field=key, value=value, diagnostic=error["error"]))
    tight = run(dict(source, generation_budget=12), strict=False, exe=exe)
    assert "aggregate nested" in tight["error"]
    # A valid channel definition with no achievable burden must stop board
    # generation before any wiring assertion can escape.
    unachievable = deepcopy(source)
    sensor = unachievable["boards"].pop()
    sensor["text"] = sensor["text"].replace("负担≤4 V", "负担≤1 V")
    unachievable["boards"].insert(0, sensor)
    failed = run(unachievable, exe=exe)
    assert failed["status"] == "generation_failed" and not failed["wiring_ok"]
    assert failed["cause"]["status"] == "sensor_constraints"
    save(
        root / "summary.json",
        dict(
            engine=sha(exe),
            cases=cases,
            rejections=denied,
            budget=tight["error"],
            infeasible=failed,
            mcp=metrics,
            reply=result,
            measured=False,
            qualified=False,
        ),
    )
    print(json.dumps({k: c["connected"] for k, c in cases.items()}), flush=True)


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--exe", type=Path, default=EXE)
    a.add_argument("--out", required=True, type=Path)
    args = a.parse_args()
    replay(args.exe.resolve(), read("examples/acceptance/system-brief.json"), args.out)
