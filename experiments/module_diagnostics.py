"""Distinguish placement failure from a routed candidate. No test creates a board by hand."""

from copy import deepcopy
from pathlib import Path

from common_024 import read, save
import hardware_037
import module_ranges as ranges
import module_trials as trials


def plan():
    base = read(Path("output/composition-modules/acquisition/quad10/input.json"))
    dims = [(56, 36), (64, 36), (72, 32), (70, 38), (88, 32)]
    return {
        f"q{x}x{y}": trials.patched(base, [dict(op="constrain", size_mm=[x, y])])
        for x, y in dims
    }, dict(quad=base)


def mcp(folder, api, cases, exe=None):
    from branch_048 import Client
    import subprocess

    path = folder / "session.json"
    if exe:
        with subprocess.Popen(
            [exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        ) as proc:
            try:
                client = Client(proc)
                failed = client.call(cases["q88x32"])
                query = failed["next"]
                ports = client.call(query)
                unplaced = client.call(cases["q56x36"])
                client.call(query, fail=True)
                retry = client.call(dict(cases["q56x36"], diagnostic={"view": "ports"}))
                save(
                    path,
                    dict(
                        routing=failed,
                        ports=ports,
                        unplaced=unplaced,
                        retry=retry,
                        transport=client.rows,
                    ),
                )
            finally:
                proc.stdin.close()
    row = read(path)
    routing = row["routing"]
    assert routing["open"] == read(folder / "q88x32/brief.json")["reply"]["open"]
    assert (
        row["ports"]["diagnostic"]["diagnostic_sha256"]
        == routing["next"]["diagnostic_sha256"]
    )
    assert (
        row["unplaced"]["placement"]
        == row["retry"]["placement"]
        == read(folder / "q56x36/brief.json")["reply"]["placement"]
    )
    assert not row["unplaced"]["written"] and not row["unplaced"]["artifacts"]
    assert row["unplaced"]["next"] == {"retry_patch": {"detail": True}}
    assert not row["retry"]["written"] and not row["retry"]["artifacts"]
    assert (
        "diagnostic" not in row["retry"]
        and "No placed board" in row["retry"]["diagnostic_unavailable"]
    )
    assert [r["error"] for r in row["transport"]] == [False, False, False, True, False]
    return api.pipe_cost(row["transport"])


def review(base, key, q):
    def clean(where, what):
        f = where / key
        assert read(f / "input.json") == q and not (f / "absent").exists()
        v = read(f / (what + ".json"))["reply"]
        assert not v["written"] and not v["ok"] and v["artifacts"] == []
        assert v["independent_review"] == "UNKNOWN" and v["risk"] == "design_blocked"
        assert not (v["production"] or v["qualified"] or v["measured"])
        assert v.pop("elapsed_us") >= 0
        return v

    old = clean(base / "previous", "brief")
    prior = clean(base / "previous", "detail")
    brief = clean(base, "brief")
    detail = clean(base, "detail")
    if key == "q88x32":
        assert brief == old and detail == prior
        assert old["open"] == ["BOOT0", "BOOT1", "GND"]
        assert (
            "placement" not in brief
            and brief["next"]["retry_patch"]["diagnostic"]["view"] == "ports"
        )
        return len(old["open"])
    assert old.pop("diagnostic_unavailable").startswith(
        "E_HDI_INPUT invalid type: null"
    )
    info = brief.pop("placement")
    assert "Feasibility is unknown" in brief.pop("hint")
    assert brief == old and brief["next"]["retry_patch"] == {"detail": True}
    d = detail["design"]
    sol = d["solution"]
    stopped = sol.pop("stopped")
    assert prior == detail and sol["status"] == "unplaced" and not detail["review"]
    history = sol["history"]
    board = d["request"]["board"]
    assert info["size_um"] == board["size"] == [v * 1000 for v in q["brief"]["size_mm"]]
    assert info["stage"] == "placement" and info["npth"] == len(board.get("npth", []))
    request = dict(q, books=[], common=d["source"]["common"])
    assert info["source_sha256"] == trials.fab.geo.canonical(request)
    assert info["passes"] == len(history) == len(stopped) == 6
    exhausted = []
    for i, (failure, reason) in enumerate(zip(stopped, history, strict=True)):
        assert failure["pass"] == reason["pass"] == i and reason["stage"] == "placement"
        name, n = failure["part"], failure["tested"]
        assert failure["phase"] in ("anchors", "alignment")
        if failure["stop"] == "budget":
            assert n == d["request"]["placement"]["budget"]
            expected = f"E_BUDGET arrange {name} tested={n}"
        else:
            assert failure["stop"] == "no_candidate"
            expected = f"E_AUTO {name} exhausted geometric candidates after {n} trials"
            exhausted.append(name)
        assert reason["error"] == expected
    sample = deepcopy(info["sample"])
    chosen = sample["part"]
    assert info["geometric_stops"] == len(exhausted) and info["budget_stops"] == len(
        history
    ) - len(exhausted)
    assert (
        sample.pop("occurrences")
        == exhausted.count(chosen)
        == max(map(exhausted.count, exhausted))
    )
    assert sample == stopped[sample["pass"]] and sample["stop"] == "no_candidate"
    assert sample["window_um"] == board["rules"]["window"][chosen]
    assert info["mpn"] == next(p["mpn"] for p in board["parts"] if p["id"] == chosen)
    return chosen


def audit(folder, api):
    cases, wide = plan()
    freeze = read(folder / "freeze.json")
    assert freeze["frozen"] == read(folder / "wider/freeze.json")["frozen"]
    assert freeze["frozen"]["library_json"] == freeze["before"]["library_json"]
    assert freeze["frozen"]["executable"] != freeze["before"]["executable"]
    evidence = {k: review(folder, k, q) for k, q in cases.items()}
    assert read(folder / "summary.json") == dict(
        frozen=freeze["frozen"], stops=evidence
    )
    result = ranges.verify(folder / "wider", api, wide, {}, {})
    checks = result["checks"]["quad"]
    assert len(checks) == 6 and set(checks.values()) == {"PASS"}
    for q in cases.values():
        assert (
            trials.patched(
                q, [dict(op="constrain", size_mm=wide["quad"]["brief"]["size_mm"])]
            )
            == wide["quad"]
        )
    return dict(**result, stops=evidence, session=mcp(folder, api, cases))


def study(folder, api, exe, prior):
    assert __debug__ and not folder.exists()
    cases, wide = plan()
    freeze = dict(
        placement_diagnostics=True,
        frozen=api.fingerprint(exe),
        before=api.fingerprint(prior),
    )
    save(folder / "freeze.json", freeze)
    for root, program in ((folder / "previous", prior), (folder, exe)):
        for k, q in cases.items():
            f = root / k
            save(f / "input.json", q)
            for name, op in [("brief", q), ("detail", dict(q, detail=True))]:
                r, cost = api.measure(
                    program, op, f / "absent", hardware_037.tokenizer()
                )
                save(f / (name + ".json"), dict(reply=r, cost=cost))
    ranges.execute(folder / "wider", api, exe, wide, {}, {}, diagnostic_control=True)
    mcp(folder, api, cases, exe)
    assert freeze["frozen"] == api.fingerprint(exe) and freeze[
        "before"
    ] == api.fingerprint(prior)
    save(
        folder / "summary.json",
        dict(
            frozen=freeze["frozen"],
            stops={k: review(folder, k, q) for k, q in cases.items()},
        ),
    )
    return audit(folder, api)
