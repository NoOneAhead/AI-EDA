"""Fixed-probe review edits on the same requests and within the original step budget."""

from collections import Counter
from copy import deepcopy
from hashlib import sha256
from math import dist
from pathlib import Path
import subprocess

import branch_048
import hardware_037
import module_layers as layers
import module_screen as grid
import module_trials as trials
from common_024 import enc, read, save, sha

REFERENCE = Path("output/composition-modules/rail-grid")
SIZES = ((52, 38), (50, 36), (56, 40), (44, 32), (40, 30), (36, 28), (38, 52))
STEPS = [
    [k * x, k * y] for k in (100, 200) for x, y in ((1, 0), (-1, 0), (0, 1), (0, -1))
]


def inputs():
    parents = grid.inputs()[0]
    shunt = next(
        v for v in parents["shunt_two"]["brief"]["instances"] if v["id"] == "Rtest"
    )
    jobs = {}
    for circuit, name in (
        ("dual", "shunt_two"),
        ("single", "single"),
        ("ref", "precision"),
    ):
        q = layers.change(parents[name], layers=2)
        if circuit != "dual":
            out = "REF" if circuit == "ref" else "V33"
            q["brief"]["instances"].append(dict(shunt, bind={"1": out, "2": "GND"}))
            if circuit == "single":
                q["brief"]["electrical"]["rail_load_ma"]["V33"] = 10
        for w, h in SIZES:
            jobs[f"{circuit}_{w}_{h}"] = layers.change(q, size_mm=[w, h])
    return jobs


def step(base, offset, budget=3000):
    return {
        "from": base,
        "shifts": [dict(id="Rtest", delta_um=offset)],
        "budget": budget,
    }


def inspect_sessions(q, program, api, head, offsets=STEPS, *, budget=3000):
    with subprocess.Popen(
        [program, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:
        try:
            c = branch_048.Client(proc)
            opened = c.call(dict(op="review_open", package=q))
            assert opened["revision"] == head
            trials = []
            for delta in offsets:
                request = step(head, delta, budget)
                v = c.call(dict(op="review_move", step=request, preview=True))
                assert v["head"] == head and not v["committed"]
                trials.append(dict(step=request, reply=v))
            current = c.call(dict(op="review_read", revision=head))
            assert current["revision"] == head
            c.call(dict(op="review_close", revision=head))
        finally:
            proc.stdin.close()
    return dict(
        opened=opened,
        current=current,
        previews=trials,
        transport=c.rows,
        cost=api.pipe_cost(c.rows),
    )


def series(root, api, exe, side):
    plan = read(root / "freeze.json")
    program = plan[side]
    assert api.fingerprint(exe) == program
    bpe = hardware_037.tokenizer()
    rows = {}
    for name, q in inputs().items():
        folder = root / name
        if side == "before":
            save(folder / "input.json", q)
            answer, cost = api.measure(exe, q, folder / "package", bpe)
            save(folder / "build.json", dict(reply=answer, cost=cost, frozen=program))
            if answer["written"]:
                report = api.audit(folder / "package", folder / "independent.json")
                save(folder / "audit.json", report)
            else:
                assert not (folder / "package").exists()
                detail, expense = api.measure(exe, dict(q, detail=True), None, bpe)
                save(folder / "blocked.json", dict(detail=detail, cost=expense))
        else:
            answer, cost = api.measure(exe, q, folder / "repeat", bpe)
            if answer["written"]:
                trials._same_files(folder / "package", folder / "repeat")
            else:
                assert not (folder / "repeat").exists()
        item = rows[name] = dict(direct=answer, cost=cost)
        if answer["ok"]:
            item["session"] = inspect_sessions(q, exe, api, answer["revision"])
        print(side, name, answer["status"], flush=True)
    assert api.fingerprint(exe) == program
    save(root / (side + ".json"), rows)


def changed(old, new):
    a, b = old["reply"], new["reply"]
    assert old["step"] == new["step"] and a["ok"] == b["ok"]
    if not a["ok"]:
        assert a["rejection"] == b["rejection"]
        return False
    if a["revision"] != b["revision"]:
        return True
    for k in (
        "receipt_sha256",
        "design_sha256",
        "manifest_sha256",
        "rail_screen",
        "board",
        "schematic_sha256",
    ):
        assert a[k] == b[k]
    return False


def record(root, api, exe, before):
    """Verify every accepted preview. Replay both versions if their bytes differ."""
    prior, current = (read(root / (k + ".json")) for k in ("before", "frozen"))
    plan = read(root / "freeze.json")
    rows = read(root / "edits.json") if (root / "edits.json").exists() else {}
    bpe = hardware_037.tokenizer()
    for key, item in prior.items():
        if "session" not in item:
            continue
        folder = root / key
        for n, (a, b) in enumerate(
            zip(
                item["session"]["previews"],
                current[key]["session"]["previews"],
                strict=True,
            )
        ):
            modified = changed(a, b)
            if not b["reply"]["ok"]:
                continue
            assert a["reply"]["ok"]
            for side, program, trial in (("before", before, a), ("frozen", exe, b)):
                if not modified and side == "before":
                    continue
                label = f"{side}_{n}"
                if key + "/" + label in rows:
                    assert (
                        rows[key + "/" + label]["revision"]
                        == trial["reply"]["revision"]
                    )
                    continue
                event = dict(trial["step"])
                event.pop("from")
                result = trials.exchange(
                    program, folder, folder, event, bpe, api, label
                )
                assert result["revision"] == trial["reply"]["revision"]
                rows[key + "/" + label] = result
    assert plan["before"] == api.fingerprint(before) and plan[
        "frozen"
    ] == api.fingerprint(exe)
    save(root / "edits.json", rows)


def begin(root, api, before, exe):
    assert __debug__ and not root.exists()
    save(
        root / "freeze.json",
        dict(
            before=api.fingerprint(before),
            frozen=api.fingerprint(exe),
            steps=STEPS,
            inputs={k: sha256(enc(q)).hexdigest() for k, q in inputs().items()},
            probe_moves=True,
        ),
    )
    series(root, api, before, "before")


def bounds(root, api, exe=None):
    key = "dual_52_38"
    path = root / key
    q = inputs()[key]
    parent = read(path / "package/receipt.json")["revision"]
    assert parent == read(root / "before.json")[key]["direct"]["revision"]
    events = {}
    for cap in (2, 3, 4):
        file = path / f"cap_{cap}.json"
        if exe:
            save(file, inspect_sessions(q, exe, api, parent, [STEPS[0]], budget=cap))
        log = read(file)
        session(log, api, path, parent, [STEPS[0]], budget=cap)
        v = log["previews"][0]["reply"]
        events[cap] = v
    return events


def repeat_grid(root, api, exe=None):
    base = root / "local"
    frozen = read(root / "freeze.json")["frozen"]
    if exe:
        save(base / "freeze.json", dict(frozen=frozen))
    assert read(base / "freeze.json") == dict(frozen=frozen)
    parents = grid.inputs()[0]
    for key in sorted({r[0] for r in grid.NUDGES}):
        path = base / key
        if exe:
            save(path / "input.json", parents[key])
            answer, cost = api.measure(
                exe, parents[key], path / "package", hardware_037.tokenizer()
            )
            assert answer["written"]
            save(path / "build.json", dict(reply=answer, cost=cost, frozen=frozen))
        assert read(path / "input.json") == parents[key]
        record = read(path / "build.json")
        assert record["frozen"] == frozen
        assert record["reply"]["receipt_sha256"] == sha(path / "package/receipt.json")
        trials._same_files(REFERENCE / key / "package", path / "package")
    return grid.motions(base, api, exe)


def study(root, api, exe, before):
    begin(root, api, before, exe)
    series(root, api, exe, "frozen")
    record(root, api, exe, before)
    bounds(root, api, exe)
    repeat_grid(root, api, exe)
    result = summary(root, api)
    assert (
        api.fingerprint(exe) == result["frozen"]
        and api.fingerprint(before) == result["before"]
    )
    save(root / "summary.json", result)
    return result


def audit(root, api):
    result = summary(root, api)
    assert result == read(root / "summary.json")
    return result


def session(log, api, path, head, offsets=STEPS, *, budget=3000):
    for key in ("opened", "current"):
        branch_048.bound_files(log[key], path / "package")
        assert log[key]["revision"] == head
    assert [r["op"] for r in log["transport"]] == [
        "review_open",
        *(["review_move"] * len(offsets)),
        "review_read",
        "review_close",
    ]
    assert not any(r["error"] for r in log["transport"])
    assert log["cost"] == api.pipe_cost(log["transport"])
    for delta, row in zip(offsets, log["previews"], strict=True):
        assert row["step"] == step(head, delta, budget)
        v = row["reply"]
        assert v["head"] == head and not v["committed"]
        assert not (v["measured"] or v["production"] or v["qualified"])
        assert v["independent_review"] == "UNKNOWN"
        assert 0 <= v["expanded"] <= budget
        if v["ok"]:
            assert v["revision"] != head
            assert v["impact"]["from"] == head
        else:
            assert v["rejection"]
            for k in (
                "revision",
                "board",
                "receipt_sha256",
                "manifest_sha256",
                "design_sha256",
                "schematic_sha256",
            ):
                assert v[k] == log["opened"][k]


def inspect_child(folder, label, trial, saved, api, *, log=None, parent_root=None):
    if log is None:
        log = read(folder / label / "session.json")
    proof = trials.audit_edit(folder, label, log=log, parent_root=parent_root)
    assert proof["identity"] == read(folder / label / "independent.json")["identity"]
    assert saved["checks"] == trials._edit_checks(proof)
    assert saved["files"] == len(read(folder / label / "cold/receipt.json")["entries"])
    assert trial["step"] == log["step"]
    assert (
        saved["mcp"] == api.pipe_cost(log["transport"]) and saved["cold"] == log["cost"]
    )
    v = trial["reply"]
    assert saved["revision"] == v["revision"] and saved["restored"] == v["head"]
    assert saved["impact"] == v["impact"] == log["preview"]["impact"]
    for stage in ("preview", "committed", "cold"):
        row = log[stage]
        for k in (
            "revision",
            "board",
            "receipt_sha256",
            "manifest_sha256",
            "design_sha256",
            "schematic_sha256",
            "rail_screen",
        ):
            assert row[k] == v[k]
        if stage != "cold":
            for k in ("expanded", "delta", "surface_estimate"):
                assert row.get(k) == v.get(k)
        count = v["rail_screen"]["cases"]
        assert row["rail_cases"] == (
            dict(reused=count, solved=0)
            if stage == "committed"
            else dict(reused=0, solved=count)
        )
    return proof["fabrication"]["checks"]["M09"]


def replay_leads(parent, old, new, a, b):
    """Start with the OLD moved design. Only the fixed probe spur may change."""
    board = old["board"]
    assert {k: v for k, v in old.items() if k not in ("key", "routes")} == {
        k: v for k, v in new.items() if k not in ("key", "routes")
    }
    report = b["impact"]["surface_estimate"]
    trials_used = report["tried"]
    assert 0 < trials_used <= 32 and b["expanded"] == a["expanded"] + trials_used
    applied = report["repairs"]
    assert applied and b["surface_estimate"]["probe_repairs"] == len(applied)
    assert sum(r["tested"] for r in applied) <= trials_used
    routes = deepcopy(old["routes"])

    def find(runs, net):
        (r,) = [r for r in runs if r["net"] == net]
        return r

    touched = set()
    delta = deepcopy(a["delta"])
    for r in applied:
        net = r["net"]
        assert net in delta["touched"] and net not in touched
        touched.add(net)
        assert net in board["probes"] and net not in board["locked"]
        route = find(routes, net)
        trunk = find(parent["routes"], net)
        lines = route["lines"]
        index = r["index"]
        assert 0 <= index < len(lines)
        prior = r["old"]
        host = r["host"]
        assert lines[index] == prior and host in lines
        assert host in trunk["lines"] and prior in trunk["lines"]
        assert route["probe"] == trunk["probe"] and not route.get("width_um")
        probe, layer = route["probe"]
        assert prior[2] == host[2] == layer and r["probe"] == probe
        assert sum(probe in line[:2] and line[2] == layer for line in lines) == 1
        assert probe in prior[:2]
        (tip,) = [p for p in prior[:2] if p != probe]
        (axis,) = [k for k in (0, 1) if host[0][k] != host[1][k]]
        assert tip[axis] == probe[axis]
        segments = r["new"]
        assert 1 <= len(segments) <= 2
        point = segments[0][0]
        lo, hi = sorted([host[0][axis], host[1][axis]])
        assert all(
            lo < p[axis] < hi and p[1 - axis] == host[0][1 - axis] for p in (tip, point)
        )
        assert dist(point, tip) in (board["grid"], board["gap"])
        assert segments[0][1][axis] == point[axis]
        for p, q, side in segments:
            assert point == p and layer == side and p != q
            dx, dy = [abs(i - j) for i, j in zip(p, q, strict=True)]
            assert not dx * dy or dx == dy
            point = q
        assert point == probe
        lines[index] = segments[0]
        lines.extend(segments[1:])
        delta["segments_retained"] -= 1
        delta["segments_added"] += len(segments)
    assert routes == new["routes"] and delta == b["delta"]


def challenge(parent, old, new, a, b):
    replay_leads(parent, old, new, a, b)
    tests = 0
    for field in (
        "index",
        "old",
        "host",
        "probe",
        "new",
        "net",
        "tested",
        "via",
        "step",
        "count",
    ):
        saved = deepcopy(b)
        design = deepcopy(new)
        r = saved["impact"]["surface_estimate"]["repairs"][0]
        if field == "index":
            r[field] = -1
        if field in ("host", "old", "new"):
            r[field] = []
        if field == "probe":
            r[field][0] += 1
        if field == "net":
            r[field] = "?"
        if field == "tested":
            r[field] = 33
        if field == "via":
            design["routes"][0]["vias"].append({"at": [100, 100]})
        if field == "step":
            saved["expanded"] += 1
        if field == "count":
            saved["delta"]["segments_retained"] += 1
        try:
            replay_leads(parent, old, design, a, saved)
        except AssertionError:
            tests += 1
        else:
            raise AssertionError(field)
    return tests


def accumulate(rows):
    rows = list(rows)
    totals = Counter()
    for row in rows:
        totals.update(row)
    if rows and "calls" not in rows[0]:
        totals["calls"] = len(rows)
    return dict(totals)


def cli(rows):
    return accumulate(
        {
            k: t[k]
            for k in (
                "seconds",
                "input_bytes",
                "output_bytes",
                "input_tokens",
                "output_tokens",
            )
        }
        for t in rows
    )


def original(folder, q, a, b, plan, api):
    assert read(folder / "input.json") == q
    assert read(folder / "build.json") == dict(
        reply=a["direct"], cost=a["cost"], frozen=plan["before"]
    )

    def norm(t):
        v = deepcopy(t["direct"])
        del v["elapsed_us"]
        if v["written"]:
            v["next"] = v["next"][:-1]
        return v

    assert norm(a) == norm(b)
    if not a["direct"]["ok"]:
        assert not (folder / "package").exists() and not (folder / "repeat").exists()
        detail = read(folder / "blocked.json")["detail"]
        assert not detail["written"] and not detail["artifacts"]
        assert detail["failure"] == a["direct"]["failure"] == "access_or_geometry"
        review = detail["review"]
        assert review["access"]["missing"] == review["candidate"]["missing"] == ["REF"]
        assert review["access"]["status"] == "missing_access"
        assert not detail["open"] and detail["power"]["ok"]
        return 0
    trials._same_files(folder / "package", folder / "repeat")
    parent = read(folder / "package/receipt.json")
    for v in a, b:
        answer = v["direct"]
        assert parent["revision"] == answer["revision"]
        assert sha(folder / "package/receipt.json") == answer["receipt_sha256"]
        session(v["session"], api, folder, parent["revision"])
    assert parent["execution"]["brief"] == q["brief"]
    report = api.audit(folder / "package")
    assert report["revision"] == parent["revision"]
    assert report["checks"] == read(folder / "audit.json")["checks"]
    assert all(v["status"] == "PASS" for v in report["checks"].values())
    return len(parent["entries"]) + 1


def summary(root, api):
    assert __debug__
    plan = read(root / "freeze.json")
    jobs = inputs()
    assert plan["probe_moves"] and plan["steps"] == STEPS
    assert plan["inputs"] == {k: sha256(enc(q)).hexdigest() for k, q in jobs.items()}
    assert plan["before"]["executable"] != plan["frozen"]["executable"]
    assert plan["before"]["library_json"] == plan["frozen"]["library_json"]
    prior, current = (read(root / (k + ".json")) for k in ("before", "frozen"))
    assert prior.keys() == current.keys() == jobs.keys()
    record = read(root / "edits.json")
    metrics = Counter()
    failures = Counter()
    repairs = {}
    holds = {}
    passed = Counter()
    m09 = Counter()
    blocked = []
    collision = {}
    labels = []
    for key, q in jobs.items():
        path = root / key
        a, b = prior[key], current[key]
        n = original(path, q, a, b, plan, api)
        if not n:
            blocked.append(key)
            continue
        metrics["parents"] += 1
        metrics["parent_files"] += n
        for i, (first, last) in enumerate(
            zip(a["session"]["previews"], b["session"]["previews"], strict=True)
        ):
            initial, now = first["reply"], last["reply"]
            differs = changed(first, last)
            if not now["ok"]:
                failures[now["rejection"].split()[1].strip(",")] += 1
                continue
            metrics["accepted"] += 1
            stats = {}
            for label, trial in ((f"frozen_{i}", last), (f"before_{i}", first)):
                if not differs and trial is first:
                    continue
                name = key + "/" + label
                labels.append(name)
                item = record[name]
                stats[label] = inspect_child(path, label, trial, item, api)
                metrics["files"] += item["files"] + 1
                metrics["cases"] += trial["reply"]["rail_screen"]["cases"]
                assert set(item["checks"]) == {
                    "M09",
                    "M10",
                    "M11",
                    "l2",
                    "geometry",
                    "cam",
                }
                assert all(
                    x == "PASS"
                    for k, x in item["checks"].items()
                    if k not in ("M09", "M11")
                )
                if item["checks"]["M11"] != "PASS":
                    assert item["checks"]["M11"] == "FAIL" and not differs
                    access = read(path / label / "independent.json")["fabrication"][
                        "checks"
                    ]["M11"]
                    assert access["failures"] == ["GND"]
                    contact = access["contacts"]["GND"]
                    assert contact["nominal"]["minimum_um"] < 0
                    collision[name] = contact
            child = f"frozen_{i}"
            after = stats[child]
            orig = stats.get(f"before_{i}", after)
            for title, review in (("before", orig), ("frozen", after)):
                assert review["status"] in ("PASS", "UNKNOWN")
                m09[title + "/" + review["status"]] += 1
                if review["status"] == "PASS" and key + "/" + child not in collision:
                    passed[title] += 1
            tag = key + "/" + str(i)
            report = now["impact"].get("surface_estimate")
            if report:
                assert not report["unknown"]
                assert now["surface_estimate"] == dict(
                    pending_nets=len(report["pending"]),
                    probe_repairs=len(report["repairs"]),
                )
            if differs:
                assert orig["status"] == "UNKNOWN" and after["status"] == "PASS"
                assert report["repairs"] and not report["pending"]
                parent, old, new = [
                    read(path / t / "design.json")
                    for t in ("package", f"before_{i}/cold", child + "/cold")
                ]
                metrics["tamper_rejections"] += challenge(
                    parent, old, new, initial, now
                )
                repairs[tag] = dict(
                    gap_um=[s["gap_um"] for s in orig["geometry"]["open_slits"]],
                    paths=report["tried"],
                    stroke_delta=now["delta"]["segments_added"]
                    - initial["delta"]["segments_added"],
                )
            if report and report["pending"]:
                assert now["risk"] == "surface_review" and now["hint"]
                assert (
                    after["status"] == "UNKNOWN"
                    and "SAME_NET_VOID_REVIEW" in after["gaps"]
                )
                slits = after["geometry"]["open_slits"]
                assert set(report["pending"]) == {s["net"] for s in slits}
                holds[tag] = dict(
                    gap_um=[s["gap_um"] for s in slits], paths=report["tried"]
                )
            elif after["status"] != "PASS":
                metrics["unflagged"] += 1
    assert len(labels) == len(set(labels)) and set(labels) == set(record)
    assert repairs and holds
    assert metrics["accepted"] + sum(failures.values()) == metrics["parents"] * len(
        STEPS
    )
    controls = bounds(root, api)
    assert not controls[2]["ok"] and "budget" in controls[2]["rejection"]
    assert controls[3]["risk"] == "surface_review" and controls[3]["expanded"] == 3
    pending = controls[3]["impact"]["surface_estimate"]
    assert (
        pending["tried"] == 0
        and not pending["repairs"]
        and pending["pending"]["V33"]["slits"] > 0
    )
    assert controls[4]["surface_estimate"] == dict(probe_repairs=1, pending_nets=0)
    assert controls[4]["expanded"] == 4
    for n, side in ((3, prior), (4, current)):
        expected = side["dual_52_38"]["session"]["previews"][0]["reply"]
        for k in ("board", "design_sha256", "manifest_sha256", "delta", "expanded"):
            assert controls[n][k] == expected[k]
    metrics["transactions"] = len(labels)
    follow = repeat_grid(root, api)
    grid_prior = grid.motions(REFERENCE, api)
    assert not follow["review"] and grid_prior["review"] == ["shift_01"]
    cost = {}
    for tag, group in (("before", prior), ("frozen", current)):
        cost[tag] = dict(
            preview_session=api.pipe_cost(
                [
                    r
                    for item in group.values()
                    if "session" in item
                    for r in item["session"]["transport"]
                ]
            ),
            direct=cli(v["cost"] for v in group.values()),
        )
    cost["verification"] = dict(
        mcp=accumulate(v["mcp"] for v in record.values()),
        cold=cli(v["cold"] for v in record.values()),
        readback_s=sum(v["independent_s"] for v in record.values()),
    )
    return dict(
        frozen=plan["frozen"],
        before=plan["before"],
        checks=dict(metrics),
        passed=dict(passed),
        rejected=dict(failures),
        m09=dict(m09),
        contact_failures=collision,
        repairs=repairs,
        pending=holds,
        blocked=blocked,
        grid=follow,
        prior_grid=grid_prior,
        cost=cost,
        scope="Development only. Same-revision software checks on these edits. No hardware or production signoff.",
    )
