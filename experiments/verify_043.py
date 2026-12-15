"""Rebuild physical candidates and all preceding release checks using a single binary."""

from pathlib import Path
import sys
import os
from copy import deepcopy
from common_024 import EXE, sha, read, run, save
from hardware_037 import tokenizer, call, mcp
import verify_042 as old
import fpga_parts_043 as independent
from ddr_access_043 import inspect
from verify_041 import python

EXAMPLES = Path("examples/acceptance")


def configure(root):
    global ROOT, OUT, BOARD, DDR
    ROOT = root
    OUT = root / "results"
    BOARD = OUT / "logic"
    DDR = OUT / "matrix43"
    old.configure(root)


def previous():
    old.previous()
    old.suite()


def layout():
    python(
        "ddr_cluster_043",
        "--exe",
        EXE,
        "--out",
        DDR / "layout",
        "--placements-only",
        "--diagnostics",
    )


def routes():
    python(
        "ddr_access_043",
        "--exe",
        EXE,
        "--placements",
        DDR / "layout",
        "--out",
        DDR / "routes",
    )


def recover():
    python(
        "ddr_access_043",
        "--exe",
        EXE,
        "--placements",
        DDR / "layout",
        "--out",
        DDR / "rescue",
        "--recover",
    )


def compare():
    geo = read(DDR / "layout/summary.json")
    default = read(DDR / "routes/summary.json")
    add = read(DDR / "rescue/summary.json")
    assert (
        geo["placement_binary_sha256"]
        == default["binary_sha256"]
        == add["binary_sha256"]
        == sha(EXE)
    )
    frozen = {r["name"]: r for r in geo["cases"]}
    assert (
        len(frozen) == 40 and geo["per_policy_n"] == 8 and len(geo["exploratory"]) == 33
    )
    names = set(frozen) | {r["name"] for r in geo["exploratory"]}
    assert len(names) == 73
    assert len(default["cases"]) == 219 and len(add["cases"]) == 73
    modes = ["reserve", "cluster", "cluster_match", "recovery"]
    rows = {k: {} for k in names}
    for r in default["cases"] + add["cases"]:
        name = r["case"]
        rescue = r.get("bus_recover", False)
        mode = "recovery" if rescue else r["policy"]
        assert mode not in rows[name] and mode in modes
        assert r["source_sha256"] == sha(DDR / "layout" / name / "request.json")
        assert (
            r["net_count"] == 110
            and r["cold"]
            and r["connected"] == 110 - len(r["open"])
        )
        assert r["expanded"] <= 1500000 and r["per_net_max"] <= 30000
        assert r["length_rules"] == 90 and 0 <= r["matched"] <= r["evaluated"] <= 90
        assert len(r["counterexamples"]) == 3
        if (
            name in frozen
            and frozen[name]["policy"] == "original"
            and mode == "reserve"
        ):
            assert r["connected"] == frozen[name]["historical_connected"]
        rows[name][mode] = r

    def group(cases):
        cases = list(cases)
        res = {}
        for m in modes:
            a = [rows[k][m] for k in sorted(cases)]
            best = max(a, key=lambda r: (r["connected"], r["matched"], -r["expanded"]))
            res[m] = dict(
                best=best["case"],
                peak=best["connected"],
                count=len(a),
                mean=sum(r["connected"] for r in a) / len(a),
                all_length=sum(r["matched"] == 90 for r in a),
                all_planes=sum(r["groups"]["plane"]["accepted"] == 2 for r in a),
                full=sum(r["full"] for r in a),
                work=sum(r["expanded"] for r in a),
                search_us=sum(r["elapsed_us"] for r in a),
            )
        return res

    pairs = {}
    for k in sorted(rows):
        prev = rows[k]["cluster_match"]
        nxt = rows[k]["recovery"]
        pairs[k] = dict(
            connected=nxt["connected"] - prev["connected"],
            matched=nxt["matched"] - prev["matched"],
            new_failures=sorted(set(nxt["open"]) - set(prev["open"])),
            repaired=sorted(set(prev["open"]) - set(nxt["open"])),
        )
    stats = dict(
        engine=sha(EXE),
        historical=group(k for k in frozen if frozen[k]["policy"] == "original"),
        fixed=group(frozen),
        extra=group(names - set(frozen)),
        change=pairs,
        qualified=False,
        measured=False,
    )
    save(DDR / "comparison.json", stats)
    print(stats["fixed"], flush=True)


def rejected(q):
    v = run(q, strict=False)
    assert "error" in v, list(v)
    return v["error"]


def memory():
    base = read(EXAMPLES / "ddr-recover.json")
    d = DDR / "review"
    full, cpu = call(EXE, dict(base, detail=True), None)
    short, cost = mcp(EXE, base, tokenizer())
    assert full["branch"] == short["branch"] and short["branch"]["adopted"] is False
    assert not short["qualified"] and not short["ok"] and short["hard_failures"]
    study = full["design"]["optimization"]
    assert study["expanded"] == sum(row.get("expanded", 0) for row in study["history"])
    for row in study["history"]:
        assert row.get("expanded", 0) <= study["per_board_limit"]
    pick = study["best"]
    assert (
        pick["summary"] in study["history"]
        and pick["summary"]["connected"] == full["branch"]["connected"]
    )
    assert pick["request"]["board"] == run(pick["source"])["request"]["board"]
    sol = pick["solution"]
    board = sol["board"]
    replay = run(dict(op="check", board=board, routes=sol["routes"]))
    assert replay["open"] == sol["open"] == inspect(sol)["remaining"]
    assert sol["connected"] == sol["nets"] - len(sol["open"])
    bad = []
    for patch in [
        dict(attempts=0),
        dict(bus_access="first"),
        dict(termination_exit="near"),
        dict(bypass_retreat_um=50),
        dict(board_limit=1),
        dict(placement_policy="legacy"),
    ]:
        bad.append(
            rejected(dict(base, stage="compile", portfolio=base["portfolio"] | patch))
        )
    for patch in [dict(full_trunk=False), dict(min_ohm=80), dict(max_ohm=120)]:
        q = deepcopy(base)
        q["portfolio"]["link"].update(patch)
        bad.append(rejected(dict(q, stage="compile")))
    save(d / "result.json", full)
    save(
        d / "summary.json",
        dict(
            engine=sha(EXE),
            source=sha(EXAMPLES / "ddr-recover.json"),
            reply=short,
            history=study["history"],
            cli=cpu,
            mcp=cost,
            digest=sha(d / "result.json"),
            refused=bad,
        ),
    )


def dispatch():
    # Explicitly verify both historical meanings of repair and reject ambiguity.
    q = read(OUT / "sar/selected.json")["solution"]
    wire = dict(
        op="repair",
        board=q["board"],
        previous=dict(routes=q["routes"]),
        dirty=[],
        detail=True,
    )
    fixed = run(wire)
    assert (
        fixed["routes"] == q["routes"]
        and fixed["retained"] == len(q["routes"])
        and fixed["ok"]
    )
    cold = run(dict(op="check", board=fixed["board"], routes=fixed["routes"]))
    assert cold["ok"]
    assert (
        rejected(dict(op="repair", state={}, transaction=dict(base="wrong")))
        == "E_CONFLICT branch"
    )
    assert rejected(dict(wire, state={})).startswith("E_CONFLICT")
    assert "dirty" in rejected(dict(wire, dirty=["missing.net"]))
    regressed = run(wire, strict=False, exe=Path(os.environ["AIEDA_042"]))
    assert regressed.get("error") == "E_STATE"
    save(
        BOARD / "repair.json",
        dict(before=regressed, after=cold, retained=fixed["retained"]),
    )


def logic():
    q = read(EXAMPLES / "fpga.json")
    short = read(EXAMPLES / "fpga-brief.json")
    bpe = tokenizer()
    compile = run(dict(short, stage="compile"))
    ref = deepcopy(q)
    ref.pop("detail")
    for port in ref["ports"]:
        port.setdefault("bank", None)
    assert compile["spec"] == ref
    rejected_cases = [
        rejected(dict(q, stage="schematic", **patch))
        for patch in [
            dict(supply_v=2.8),
            dict(input_tolerance=0.06),
            dict(clock_pin=89),
            dict(clock_pin=46),
            dict(jtag_hz=25_000_001),
            dict(clock_hz=0),
            dict(attempts=9),
            dict(budget=1),
            dict(layers=2),
            dict(ports=[dict(name="A", bits=12, bank="0")]),
            dict(ports=[dict(name="a", bits=2), dict(name="A", bits=4)]),
        ]
    ]
    for clause in [
        "隔离",
        "外部时钟 10 MHz",
        "JTAG 1 MHz",
        "普通去耦",
        "4 位 GPIO 组 A",
    ]:
        rejected_cases.append(
            rejected(dict(short, stage="compile", text=short["text"] + clause + "。"))
        )
    rows = {}
    for name, opts in [
        ("original", {}),
        (
            "compact",
            dict(
                size_um=[60000, 46000],
                high_load=False,
                clock_hz=8000000,
                ports=[
                    dict(name="control", bits=5),
                    dict(name="data", bits=6, bank="2"),
                ],
            ),
        ),
        (
            "wide",
            dict(
                size_um=[78000, 60000],
                ports=[
                    dict(name="data", bits=12, bank="1"),
                    dict(name="aux", bits=4, bank="0"),
                    dict(name="enable", bits=2),
                ],
            ),
        ),
    ]:
        source = q | opts
        folder = BOARD / name
        save(folder / "input.json", source)
        raw, stat = call(EXE, source, None)
        save(folder / "design.json", raw)
        assert not raw["measured"] and not raw["qualified"]
        assert len(raw["history"]) == raw["attempts"]
        for row in raw["history"]:
            assert row.get("expanded", 0) <= 550000
        if "board" in raw:
            cold = run(dict(op="check", board=raw["board"], routes=raw["routes"]))
            assert raw["open"] == cold["open"] and cold["ok"] == raw["ok"]
        cam = None
        access = None
        review = None
        if raw["ok"]:
            review = run(
                dict(op="fabrication_review", design=raw, repair=True, detail=True),
                folder / "CAM",
            )
            save(folder / "review.json", review)
            if review["ok"]:
                access = folder / "access.json"
                save(access, review["candidate"])
                cam = folder / "CAM"
                tested = run(
                    dict(
                        op="power_access",
                        board=review["candidate"]["board"],
                        routes=review["candidate"]["routes"],
                    )
                )
                assert tested["ok"]
                assert run(
                    dict(
                        op="check",
                        board=review["candidate"]["board"],
                        routes=review["candidate"]["routes"],
                    )
                )["ok"]
            else:
                assert not (folder / "CAM").exists()
        audit = independent.report(
            Path("library/fpga/parts.json"),
            request=folder / "input.json",
            assembly_path=folder / "design.json",
            cam=cam,
            access=folder / "review.json" if access else None,
        )
        save(folder / "audit.json", audit)
        assert (
            audit["assembly"]["terminal_check"] == "PASS"
            and audit["acceptance"] != "PASS"
        )
        assert not cam or audit["cam"] == "PASS"
        assert raw["ok"] or audit["acceptance"] == "FAIL"
        rows[name] = dict(
            cli=stat,
            history=raw["history"],
            selected=raw["selected"],
            connected=raw.get("connected"),
            nets=raw["net_count"],
            parts=raw["parts"],
            cam=audit["cam"],
            status=audit["acceptance"],
            source=sha(folder / "input.json"),
            design=sha(folder / "design.json"),
            audit=sha(folder / "audit.json"),
        )
        if name == "original":
            cmd = dict(short, detail=True)
            result = run(cmd)
            assert (
                result["design"]["board"] == raw["board"]
                and result["design"]["routes"] == raw["routes"]
            )
            reply, sizes = mcp(EXE, short, bpe)
            assert reply["ok"] == result["ok"] and not reply["qualified"]
            assert (
                reply["evidence_gaps"] == raw["holds"]
                and result["key"] == raw["key"] == reply["key"]
            )
            assert reply["connected"] == raw["connected"]
            rows[name].update(mcp=sizes, reply=reply)
        print(name, raw.get("connected"), raw["net_count"], audit["cam"], flush=True)
    save(
        BOARD / "summary.json",
        dict(
            engine=sha(EXE),
            cases=rows,
            rejected=rejected_cases,
            qualified=False,
            measured=False,
        ),
    )


def current():
    layout()
    routes()
    recover()
    compare()
    memory()
    logic()
    dispatch()


def gate(version="0.43.0"):
    old.gate(version)
    v = read(OUT / "validation.json")
    compare()
    report = read(DDR / "comparison.json")
    assert v["engine"] == report["engine"] == sha(EXE)
    assert report["historical"]["reserve"]["peak"] == 45
    assert report["fixed"]["cluster"]["peak"] > report["fixed"]["reserve"]["peak"]
    assert report["fixed"]["recovery"]["all_planes"] > 0
    fpga = read(BOARD / "summary.json")
    assert fpga["engine"] == sha(EXE) and len(fpga["cases"]) == 3
    assert fpga["cases"]["original"]["cam"] == "PASS"
    assert len(fpga["rejected"]) >= 16
    assert read(BOARD / "repair.json")["after"]["ok"]
    assert read(DDR / "review/summary.json")["engine"] == sha(EXE)
    files = [
        BOARD / "summary.json",
        BOARD / "repair.json",
        DDR / "comparison.json",
        DDR / "review/summary.json",
        DDR / "review/result.json",
    ]
    for key, row in fpga["cases"].items():
        for filename, attr in [
            ("design", "design"),
            ("input", "source"),
            ("audit", "audit"),
        ]:
            p = BOARD / key / (filename + ".json")
            assert row[attr] == sha(p)
            files.append(p)
        if row["cam"] == "PASS":
            cam = BOARD / key / "CAM"
            for name, h in read(cam / "manifest.json").items():
                assert sha(cam / name) == h
            files.extend([BOARD / key / "access.json", cam / "manifest.json"])
    for name in ("layout", "routes", "rescue"):
        files.append(DDR / name / "summary.json")
    for p in files:
        v["files"][p.relative_to(ROOT).as_posix()] = sha(p)
    v["fpga_carrier"] = {
        k: {f: t[f] for f in ("connected", "nets", "parts", "cam", "status")}
        for k, t in fpga["cases"].items()
    }
    v["memory_cluster"] = report["fixed"]
    save(OUT / "validation.json", v)
    print(v["fpga_carrier"], flush=True)


configure(Path("build/s43"))
if __name__ == "__main__":
    actions = {
        a.__name__: a
        for a in [
            previous,
            layout,
            routes,
            recover,
            compare,
            memory,
            logic,
            dispatch,
            current,
            gate,
        ]
    }
    if not __debug__ or len(sys.argv) != 2 or sys.argv[1] not in (*actions, "all"):
        raise SystemExit("python -B experiments/verify_043.py all|" + "|".join(actions))
    if sys.argv[1] == "all":
        previous()
        current()
        gate()
    else:
        actions[sys.argv[1]]()
