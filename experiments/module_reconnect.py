"""Independent accounting for four-layer negotiations within each pin assignment."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import hardware_037
import module_trials as trials
from common_024 import enc, read, save, sha


def transaction(event, board):
    start = event["initial"]["open"]
    blocked = set(board["planes"].values())
    assert 1 <= len(start) <= 6 and blocked.isdisjoint(start)
    assert event["trials"] and event["ok"] == (not event["open"])
    for i, t in enumerate(event["trials"]):
        assert t["accepted"] == (i + 1 == len(event["trials"]) and event["ok"])
        assert blocked.isdisjoint(t["counts"])
        assert len(t["steps"]) <= 32 and max(t["counts"].values()) <= board["budget"]
        assert sum(t["counts"].values()) == t["expanded"] <= 350_000
        assert sum(x["used"] for x in t["steps"]) == t["expanded"]
        assert all(0 <= x <= board["budget"] for x in t["counts"].values())
        for step in t["steps"]:
            assert step["net"] not in blocked and blocked.isdisjoint(
                step.get("displaced", [])
            )
            assert 0 <= step["used"] <= board["budget"]
        if i >= 2:
            j = t["continued_from"]
            assert 0 <= j < i
            stalled = event["trials"][j]["open"]
            assert 0 < len(stalled) < len(start) and len(stalled) <= 2
            assert t["steps"][0]["net"] in stalled


def trace(source):
    result, variants = source["solution"], source["variants"]
    board = result["board"]
    assert len(board["copper"]) == 4 and board["budget"] == 32000
    assert result["ok"] and not result["open"]
    assert variants[-1]["history"] == result["history"]
    assert result["process_search"]["after"] == {}
    assert result["process_search"]["balance"]["after"]["all_within_15"]
    total = dict(routes=0, trials=0, expanded=0, early=0, deferred=0, selected=0)
    for v, variant in enumerate(variants):
        history = variant["history"]
        rank, left, fallback = (7, 0), 96, False
        for i, row in enumerate(history):
            if row["stage"] == "route":
                total["routes"] += 1
                total["expanded"] += row["expanded"]
                n = len(row.get("repair", {}).get("trials", []))
                left -= n
                total["trials"] += n
                assert left >= 0 and not fallback
                continue
            if row["stage"] == "placement":
                assert not fallback
                continue
            assert row["stage"] == "reconnect"
            transaction(row, board)
            steps = row["trials"]
            total["expanded"] += sum(t["expanded"] for t in steps)
            total["trials"] += len(steps)
            left -= len(steps)
            assert left >= 0
            if "source_trial" in row:
                j = row["source_trial"]
                assert 0 <= j < i
                origin = history[j]
                assert origin["stage"] == "route" and origin["board"] == row["board"]
                assert row["initial"] == dict(
                    open=origin["open"], failed=origin["failed"]
                )
            if not row.get("early"):
                fallback = True
                continue
            total["early"] += 1
            assert row["source_trial"] == i - 1 and row["remaining"] == left >= 48
            assert not fallback and all(c["ok"] for c in origin["clock"])
            next_rank = (len(origin["open"]), len(origin["failed"]))
            assert next_rank < rank
            rank = next_rank
            if not row["selected"]:
                total["deferred"] += int(row["ok"])
                continue
            assert row["ok"] and i + 1 == len(history) and v + 1 == len(variants)
            total["selected"] += 1
            assert (
                result["key"] == row["board"]
                and result["connected"] == row["connected"]
            )
            assert result["expanded"] == origin["expanded"] + sum(
                t["expanded"] for t in steps
            )
            assert result["expanded"] == sum(result["counts"].values())
            assert all(
                n >= sum(t["counts"].get(k, 0) for t in steps)
                for k, n in result["counts"].items()
            )
    assert total["selected"] == 1
    return total


def controls(source):
    count = 0
    for field, wrong in (
        ("remaining", 47),
        ("source_trial", 0),
        ("selected", False),
        ("board", "other"),
        ("expanded", 350001),
        ("steps", []),
        ("accepted", False),
    ):
        broken = deepcopy(source)
        candidate = broken["solution"]["history"][-1]
        if field in ("expanded", "steps", "accepted"):
            candidate["trials"][-1][field] = wrong
        else:
            candidate[field] = wrong
        broken["variants"][-1]["history"] = broken["solution"]["history"]
        try:
            trace(broken)
        except AssertionError:
            count += 1
        else:
            raise AssertionError("accepted " + field)
    return count


SEED = ("four", "six", "eight", "move", "dual", "full", "can", "triple")
PAIRS = ("four", "can", "triple", "move")


def inputs(cases):
    return {k: sha256(enc(q)).hexdigest() for k, q in cases.items()}


def stable(base, other):
    # No board files from either directory are used as solver input.
    assert sha(base / "receipt.json") == sha(other / "receipt.json")
    entries = read(base / "receipt.json")["entries"]
    assert all(sha(base / f) == sha(other / f) for f in entries)
    return 1 + len(entries)


def measure(
    root, api, before, current, archive=Path("output/composition-modules/early-route")
):
    import psutil

    assert __debug__ and not root.exists()
    bpe = hardware_037.tokenizer()
    main, crossed = root / "primary", root / "crossed"
    engines = dict(A=api.fingerprint(before), B=api.fingerprint(current))
    cases = {k: read(archive / "primary" / k / "input.json") for k in SEED}
    lock = read(archive / "primary/freeze.json")
    assert lock["inputs"] == inputs(cases)
    save(
        main / "freeze.json",
        dict(frozen=engines["B"], inputs=inputs(cases), tokenizer=bpe.name),
    )

    def project(key, exe, folder, letter):
        assert api.fingerprint(exe) == engines[letter]
        result = trials._two_face_project(
            exe, folder, cases[key], api, bpe, engines[letter]
        )
        save(folder / "outcome.json", result)
        assert api.fingerprint(exe) == engines[letter]

    for key in SEED:
        project(key, current, main / key, "B")
    proc = psutil.Process()
    prior = proc.cpu_affinity()
    take = sorted(prior)[:8]
    plan = {k: cases[k] for k in PAIRS}
    save(
        crossed / "freeze.json",
        dict(engines=engines, order="ABBA", affinity=take, inputs=inputs(plan)),
    )
    try:
        proc.cpu_affinity(take)
        for k in PAIRS:
            for index, letter in enumerate("ABBA"):
                project(
                    k,
                    before if letter == "A" else current,
                    crossed / k / f"{letter}{index}",
                    letter,
                )
    finally:
        proc.cpu_affinity(prior)
    return audit(root, api)


def audit(root, api):
    main, crossed = root / "primary", root / "crossed"
    lock, order = (read(f / "freeze.json") for f in (main, crossed))
    assert lock["tokenizer"] == "o200k_base"
    assert (
        order["order"] == "ABBA"
        and 1 <= len(set(order["affinity"])) == len(order["affinity"]) <= 8
    )
    engines = order["engines"]
    assert (
        engines["B"] == lock["frozen"]
        and engines["A"]["executable"] != engines["B"]["executable"]
    )
    assert engines["A"]["library_json"] == engines["B"]["library_json"]
    cases = {k: read(main / k / "input.json") for k in SEED}
    assert lock["inputs"] == inputs(cases) and order["inputs"] == inputs(
        {k: cases[k] for k in PAIRS}
    )
    todo = [(k, cases[k], read(main / k / "outcome.json"), engines["B"]) for k in SEED]
    checks = trials._audit_projects(main, api, todo)
    stats = {}
    rejected = 0
    for key, row in checks.items():
        assert len(row) == 6 and set(row.values()) == {"PASS"}
        source = read(main / key / "package/source.json")
        stats[key] = trace(source)
        rejected += controls(source)
    groups, replayed = [], 0
    for k in PAIRS:
        for i, letter in enumerate(order["order"]):
            name = f"{k}/{letter}{i}"
            expected = read(crossed / name / "outcome.json")
            assert (
                expected["written"]
                and expected["cost"]["seconds"] < cases[k]["common"]["budget"]["time_s"]
            )
            groups.append((name, cases[k], expected, engines[letter]))
        for a, b in (("A0", "A3"), ("B1", "B2")):
            replayed += stable(crossed / k / a / "package", crossed / k / b / "package")
        stable(main / k / "package", crossed / k / "B1/package")
    extra = trials._audit_projects(crossed, api, groups)
    for name, row in extra.items():
        gaps = read(crossed / name / "audit.json")["checks"]["M09"]["gaps"]
        prior = name.startswith("triple/A")
        assert gaps == (["ENCLOSED_SAME_NET_CAVITY"] if prior else [])
        assert len(row) == 6 and row["M09"] == ("UNKNOWN" if prior else "PASS")
        assert all(s == "PASS" for k, s in row.items() if k != "M09")
    return dict(
        works=stats,
        refused=rejected,
        repeated_files=replayed,
        checks=checks,
        crossed=extra,
    )
