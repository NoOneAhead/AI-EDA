"""Optional paired-side bridge solver. Hold the same FPGA geometry and per-board work cap."""

import argparse
from contextlib import chdir
from pathlib import Path

from common_024 import read, run, save, sha
from fpga_parts_043 import report

CAP = 550_000
WORK = ("guided_work", "anchor_work", "signal_work", "plane_work", "final_work")


def samples(root):
    base = read(root / "examples/acceptance/fpga.json")
    return {
        "wide": base
        | dict(
            size_um=[78000, 60000],
            ports=[
                dict(name="data", bits=12, bank="1"),
                dict(name="aux", bits=4, bank="0"),
                dict(name="enable", bits=2),
            ],
        ),
        "compact": base
        | dict(
            size_um=[60000, 46000],
            clock_hz=8_000_000,
            high_load=False,
            ports=[dict(name="control", bits=5), dict(name="data", bits=6, bank="2")],
        ),
        "original": base,
    }


def verify_log(row):
    history = row.get("bridge")
    assert row["expanded"] <= CAP
    if history:
        assert sum(history.get(k, 0) for k in WORK) == row["expanded"]
        assert history["method"] == "bridge"


def guards(board, request, exe, d):
    for limit in (0, 1, 3, 100):
        q = board | dict(board_limit=limit)
        out = run(q, strict=False, exe=exe)
        assert not out["ok"] and 0 <= out["expanded"] <= limit
        assert sum(out["diagnostic"].get(k, 0) for k in WORK) == out["expanded"]
    for reject in (
        request | dict(signal_policy="auto"),
        request | dict(stage="schematic", signal_policy="bridge"),
        board | dict(board_limit=-1),
        board | dict(routes=[]),
        board | dict(board=board["board"] | dict(pairs=[["TDI", "TDO", 800]])),
    ):
        assert "error" in run(reject, strict=False, exe=exe)
    assert d["ok"]
    bad = run(
        dict(op="check", board=d["board"], routes=d["routes"][:-1]),
        strict=False,
        exe=exe,
    )
    assert d["routes"][-1]["net"] in bad["open"]
    assert "error" in run(
        dict(op="check", board=d["board"], routes=d["routes"] + [d["routes"][0]]),
        strict=False,
        exe=exe,
    )
    return 11


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--exe", type=Path, required=True)
    p.add_argument("--root", type=Path, default=Path.cwd())
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--cases", nargs="+", default=["wide", "compact", "original"])
    args = p.parse_args()
    exe = args.exe.resolve()
    root = args.root.resolve()
    dest = args.out.resolve()
    inputs = samples(root)
    result = dict(binary_sha256=sha(exe), cases={}, measured=False, qualified=False)
    for name in args.cases:
        base = inputs[name]
        entry = result["cases"][name] = {}
        variants = {}
        for policy in ("guided", "bridge"):
            case = dest / name / policy
            q = base if policy == "guided" else base | dict(signal_policy=policy)
            save(case / "input.json", q)
            d = run(q, path=case / "cam", strict=False, exe=exe)
            save(case / "design.json", d)
            assert (
                "error" not in d and d["measured"] is False and d["qualified"] is False
            )
            variants[policy] = d
            cold = run(
                dict(op="check", board=d["board"], routes=d["routes"]),
                strict=False,
                exe=exe,
            )
            save(case / "cold.json", cold)
            assert (
                cold["open"] == d["open"]
                and cold["geometry_drc"]
                and cold["ok"] == d["ok"]
            )
            attempts = d["history"]
            for row in attempts:
                if "expanded" in row:
                    verify_log(row)
            summary = dict(
                connected=d["connected"],
                total=d["net_count"],
                open=d["open"],
                selected=d["selected"],
                via=d["vias"],
                length_um=d["length_um"],
                work=[x.get("expanded") for x in attempts],
                status=d["status"],
            )
            entry[policy] = summary
            print(name, policy, summary, flush=True)
            with chdir(root):
                review = report(
                    Path("library/fpga/parts.json"),
                    request=case / "input.json",
                    assembly_path=case / "design.json",
                    cam=case / "cam" if d["ok"] else None,
                )
            save(case / "review.json", review)
            if d["ok"]:
                assert review["acceptance"] != "FAIL" and review["cam"] != "UNKNOWN"
        old = variants["guided"]
        new = variants["bridge"]
        request = dict(
            op="solve",
            solver="bridge",
            detail=True,
            board_limit=CAP,
            board=old["board"],
        )
        outcome = run(request, strict=False, exe=exe)
        save(dest / name / "direct.json", outcome)
        assert outcome["geometry_drc"] and outcome["expanded"] <= CAP
        verify_log(dict(bridge=outcome["diagnostic"], expanded=outcome["expanded"]))
        entry["same_board"] = dict(
            connected=outcome["connected"],
            expanded=outcome["expanded"],
            open=outcome["open"],
        )
        print(name, "same_board", entry["same_board"], flush=True)
        if name == "wide":
            assert old["open"] == ["TDI", "V33"] and old["connected"] == 29
            assert (
                new["board"] == old["board"]
                and new["allocation"] == old["allocation"]
                and new["nets"] == old["nets"]
            )
            assert outcome["ok"] and new["ok"] and new["connected"] == 31
            result["guards"] = guards(request, base, exe, new)
        save(dest / "summary.json", result)


if __name__ == "__main__":
    main()
