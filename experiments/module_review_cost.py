"""Cross-check the default MCP edit surface against full, independently read packages."""

from contextlib import contextmanager
from hashlib import sha256
import gzip
import json
import subprocess

from common_024 import read, save, enc, sha
from branch_048 import Client
from hardware_037 import tokenizer
import module_access as access
import module_patterns as patterns
import module_probe as probe
import module_ranges as ranges
import module_trials as trials

SCENES = ("opened", "preview", "committed", "restored")
canonical = trials.fab.geo.canonical


def content(report):
    return {k: v for k, v in report.items() if k not in ("elapsed_us", "us", "rev")}


def path_for(folder, label):
    return folder / (label + ".json.gz")


@contextmanager
def capture(exe, folder, label):
    rows = []
    with subprocess.Popen(
        [exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:
        try:
            yield Client(proc, wire=rows)
        finally:
            proc.stdin.close()
    assert proc.returncode == 0
    folder.mkdir(parents=True, exist_ok=True)
    dest = path_for(folder, label)
    assert not dest.exists()
    dest.write_bytes(
        gzip.compress(enc([[a.decode(), b.decode(), ms] for a, b, ms in rows]), mtime=0)
    )


class Record:
    """Replay actual wire bytes, checking the complete requests and recounting tokens."""

    def __init__(self, folder, label, bpe):
        self.tape = json.loads(gzip.decompress(path_for(folder, label).read_bytes()))
        self.rows = []
        self.inputs = []
        self.bpe = bpe

    def call(self, q, fail=False):
        i = len(self.rows)
        body, raw, ms = self.tape[i]
        expected = dict(
            jsonrpc="2.0",
            id=i + 1,
            method="tools/call",
            params=dict(name="inspect", arguments=dict(topic="hdi", query=q)),
        )
        assert body.encode() == enc(expected) + b"\n"
        result = json.loads(raw)
        assert result["id"] == i + 1 and result["jsonrpc"] == "2.0" and ms > 0
        assert ("error" in result or result["result"]["isError"]) == fail
        row = dict(
            op=q["op"],
            ms=ms,
            query_bytes=len(body.encode()),
            reply_bytes=len(raw.encode()),
        )
        if self.bpe:
            row.update(
                query_tokens=len(self.bpe.encode_ordinary(body)),
                reply_tokens=len(self.bpe.encode_ordinary(raw)),
            )
        self.inputs.append(sha256(body.encode()).hexdigest())
        self.rows.append(row)
        if not fail:
            return json.loads(result["result"]["content"][0]["text"])

    def done(self):
        assert len(self.rows) == len(self.tape)


def session(c, q, changes, *, extra=False, guards=False, diff=True, explicit=True, before_preview=None):
    log = {}

    def frame(name, query):
        r = log[name] = c.call(query)
        assert not r["production"] and not r["qualified"] and not r["measured"]
        assert r["independent_review"] == "UNKNOWN"
        if extra:
            more = r.get("more", r["next"])
            full = c.call(more)
            assert full["head"] == more["revision"] == r.get("head", r["revision"])
            assert (
                full["report_sha256"]
                == more["report_sha256"]
                == canonical(full["report"])
            )
            log[name + "_full"] = full["report"]
        return r

    a = frame("opened", dict(op="review_open", package=q))
    base = a["revision"]
    if before_preview:
        before_preview(c, a)
    step = dict(changes=changes, **{"from": base})
    b = frame("preview", dict(op="review_move", step=step, preview=True))
    rev = b["revision"]
    assert b["ok"] and not b["committed"] and b["head"] == base != rev
    original = dict(op="review_move", step=step, expected=rev)
    assert b["next"] in (original, dict(original, step="preview"))
    if guards:
        more = b["more"]
        c.call(a["next"], True)
        for field, value in [
            ("revision", rev),
            ("report_sha256", "0" * 64),
            ("report_sha256", None),
            ("net", "IN"),
            ("file", "receipt.json"),
            ("offset", 0),
            ("changes_from", base),
            ("diagnostic_sha256", "old"),
        ]:
            c.call(dict(more, **{field: value}), True)
        assert c.call(more)["report"] == log["preview_full"]
        assert c.call(dict(op="review_read", revision=base))["revision"] == base

    # The original command was emitted by a sorted serde_json map.
    # Build the control with the same recursive key order on the wire.
    control = b["next"]
    if explicit and control["step"] == "preview":
        control = json.loads(json.dumps(original, sort_keys=True))
    d = frame("committed", control)
    assert d["head"] == d["revision"] == rev and d["committed"] and d["preview_reused"]
    if guards:
        c.call(b["more"], True)
    if diff:
        log["diff"] = c.call(dict(op="review_read", revision=rev, changes_from=base))[
            "impact"
        ]
    f = frame("restored", d["next"])
    assert a["revision"] == f["revision"] and a["receipt_sha256"] == f["receipt_sha256"]
    if guards:
        c.call(b["more"], True)
    assert c.call(dict(op="review_close", revision=base))["status"] == "closed"
    if guards:
        c.call(f["next"], True)
        c.call(dict(op="review_open", package=q))
        c.call(f["next"], True)
        assert c.call(dict(op="review_close", revision=base))["status"] == "closed"
    return log


def refuse(c, q, changes, code):
    a = c.call(dict(op="review_open", package=q))
    head = a["revision"]
    rejected = c.call(
        dict(
            op="review_move", step=dict(changes=changes, **{"from": head}), preview=True
        )
    )
    assert (
        rejected["status"] == "rejected"
        and not rejected["ok"]
        and not rejected["committed"]
    )
    assert rejected["revision"] == rejected["head"] == head
    assert rejected["diagnostic"]["code"] == code
    assert rejected["risk"] and rejected["rejection"]
    detail = c.call(rejected.get("more", rejected["next"]))
    saved = detail["report"]
    assert detail["report_sha256"] == canonical(saved)
    assert (
        saved["diagnostic"] == rejected["diagnostic"]
        and saved["rejection"] == rejected["rejection"]
    )
    assert (
        c.call(dict(op="review_read", revision=head))["receipt_sha256"]
        == a["receipt_sha256"]
    )
    assert c.call(dict(op="review_close", revision=head))["status"] == "closed"
    return rejected


def prepare(root, api, exe, before):
    cases, edits, misses = access.inputs()
    assert not root.exists()
    plan = dict(
        review_cost=True,
        before=api.fingerprint(before),
        frozen=api.fingerprint(exe),
        inputs={k: patterns.digest(v) for k, v in cases.items()},
        edits=edits,
        misses=misses,
    )
    assert plan["before"]["library_json"] == plan["frozen"]["library_json"]
    save(root / "freeze.json", plan)
    for i, (k, (parent, changes)) in enumerate(edits.items()):
        order = [("before", before), ("brief", exe)]
        for label, program in order[:: 1 if i % 2 == 0 else -1]:
            with capture(program, root / "wire" / k, label) as c:
                session(c, cases[parent], changes)
    assert (
        api.fingerprint(exe) == plan["frozen"]
        and api.fingerprint(before) == plan["before"]
    )


def validate(root, api, exe, before):
    cases, edits, misses = access.inputs()
    assert api.fingerprint(exe) == read(root / "freeze.json")["frozen"]
    for k, (parent, changes) in edits.items():
        with capture(exe, root / "wire" / k, "expanded") as c:
            session(c, cases[parent], changes, extra=True, guards=k == "tap")
    for k, (parent, changes, code) in misses.items():
        with capture(exe, root / "rejected", k) as c:
            refuse(c, cases[parent], changes, code)
    ranges.execute(root / "projects", api, exe, cases, edits, misses, review_cost=True)
    assert api.fingerprint(exe) == read(root / "freeze.json")["frozen"]
    daily(root, api, dict(before=before, frozen=exe))
    report = summary(root, api)
    save(root / "summary.json", report)
    return report


def check_compact(actual, full, receipt, head):
    """Cross-bind the brief to the cold package and the unabridged edit report."""
    assert actual["delivery"] == "review_only" and actual["risk"] == full.get(
        "risk", "application_unverified"
    )
    assert actual.get("evidence_gaps", []) == receipt["evidence_gaps"]
    assert actual.get("holds", []) == receipt["holds"]
    assert (
        not {
            "board",
            "schematic_sha256",
            "source_key",
            "manifest_sha256",
            "design_sha256",
        }
        & actual.keys()
    )
    for field in (
        "ok",
        "status",
        "engine",
        "revision",
        "head",
        "receipt_sha256",
        "depth",
        "committed",
        "preview_reused",
        "layout_reused",
        "recompiled",
        "access",
        "rail_screen",
        "independent_review",
        "production",
        "measured",
        "qualified",
    ):
        assert actual.get(field) == full.get(field), field
    if "next" in full:
        if actual["next"].get("step") == "preview":
            assert actual["ok"] and not actual["committed"]
            assert full["next"]["step"]["from"] == actual["head"]
            assert full["next"]["expected"] == actual["revision"]
            assert actual["next"] == dict(full["next"], step="preview")
        else:
            assert actual["next"] == full["next"]
    more = actual.get("more", actual["next"])
    assert more == dict(op="review_read", revision=head, report_sha256=canonical(full))
    if "transfer" in full:
        t = full["transfer"]
        new = actual["transfer"]
        for k in ("status", "rating_conflicts", "output", "dc_v", "dc_p70"):
            assert t.get(k) == new.get(k)
        assert len(t.get("ac", [])) == new.get("ac_points", 0)
        if "outputs" in t:
            assert new["fixture_solves"] == t["fixture_solves"]
            assert new["outputs"] == {
                net: {"dc_v": row["dc_v"], "ac_points": len(row["ac"])}
                for net, row in t["outputs"].items()
            }
        if "corners" in t:
            assert new["corners"] == {
                k: v
                for k, v in t["corners"].items()
                if k in ("vertices", "dc_v", "interval")
            }
        for k, r in t.get("rails", {}).items():
            assert new["rails"][k] == {
                key: r[key]
                for key in (
                    "output_v",
                    "modeled_ma",
                    "limit_ma",
                    "loss_mw",
                    "headroom_mv",
                )
            }
    if "impact" in full:
        i = full["impact"]
        change = actual["impact"]
        assert change["routes_unchanged"] == i["routes_unchanged"]
        assert change["artifacts"] == {k: len(z) for k, z in i["artifacts"].items()}
        for field in ("bom", "nets"):
            assert change[field] == len(i[field])
        for field in ("board", "electrical", "access"):
            assert change.get(field, []) == sorted(i.get(field, {}))
        latest = i["screen"]["after"]
        if latest["max_rise_k"] is not None:
            assert change["screen"] == latest


def examine(root, api, k, q, changes, bpe):
    p = root / "projects" / k
    published = read(p / "edit/session.json")
    original = read(p.parent / published["parent"] / "package/receipt.json")
    final = read(p / "edit/cold/receipt.json")
    logs = {}
    traces = {}
    for label in ("before", "brief", "expanded"):
        tape = traces[label] = Record(root / "wire" / k, label, bpe)
        logs[label] = session(
            tape,
            q,
            changes,
            extra=label == "expanded",
            guards=label == "expanded" and k == "tap",
        )
        tape.done()
        assert logs[label]["diff"] == published["preview"]["impact"]
    assert traces["before"].inputs == traces["brief"].inputs
    for key in SCENES:
        full = content(published[key])
        assert full == content(logs["before"][key]) == logs["expanded"][key + "_full"]
        assert content(logs["brief"][key]) == content(logs["expanded"][key])
        ix = final if key in ("preview", "committed") else original
        head = final["revision"] if key == "committed" else original["revision"]
        check_compact(logs["brief"][key], full, ix, head)
    paired = {label: api.pipe_cost(t.rows) for label, t in traces.items()}
    for key, n in zip(SCENES, (0, 1, 2, 4), strict=True):
        paired[key] = [traces[label].rows[n] for label in ("before", "brief")]
    return paired


def daily(root, api, programs=None):
    """Same edits without explicitly asking for the complete file diff."""
    plan = read(root / "freeze.json")
    cases, edits, _ = access.inputs()
    bpe = tokenizer()
    if programs:
        for label in ("before", "frozen"):
            assert api.fingerprint(programs[label]) == plan[label]
    tally = {label: [] for label in ("before", "frozen")}
    for i, (k, (parent, changes)) in enumerate(edits.items()):
        reference = read(root / "projects" / k / "edit/session.json")
        folder = root / "daily" / k
        jobs = ("before", "frozen")[:: 1 if i % 2 else -1]
        if programs:
            for label in jobs:
                with capture(programs[label], folder, label) as c:
                    session(c, cases[parent], changes, diff=False)
        bodies = []
        for label in jobs:
            rows = Record(folder, label, bpe)
            log = session(rows, cases[parent], changes, diff=False)
            rows.done()
            bodies.append(rows.inputs)
            assert len(rows.rows) == 5
            for tag in SCENES:
                original = content(reference[tag])
                if label == "before":
                    assert original == content(log[tag])
                else:
                    assert log[tag].get("more", log[tag]["next"])[
                        "report_sha256"
                    ] == canonical(original)
                    assert log[tag]["receipt_sha256"] == original["receipt_sha256"]
            tally[label].extend(rows.rows)
        assert bodies[0] == bodies[1]
    if programs:
        for label in ("before", "frozen"):
            assert api.fingerprint(programs[label]) == plan[label]
    return {key: api.pipe_cost(rows) for key, rows in tally.items()}


def import_first(root, folder, cases):
    """Keep the rejected prototype and its original costs apart from the final run."""
    import shutil

    old = read(folder / "freeze.json")
    plan = read(root / "freeze.json")
    assert old["before"] == plan["before"]
    assert old["frozen"]["library_json"] == plan["frozen"]["library_json"]
    assert old["inputs"] == plan["inputs"]
    target = root / "pilot"
    shutil.copytree(folder / "wire", target / "wire")
    shutil.copytree(folder / "rejected", target / "rejected")
    for name in ("freeze.json", "detail-repeat.json.gz"):
        shutil.copyfile(folder / name, target / name)
    shutil.copyfile(folder / "projects/tap/edit/session.json", target / "failure.json")
    save(
        target / "receipts.json",
        {k: sha(folder / "projects" / k / "package/receipt.json") for k in cases},
    )
    plan["pilot"] = {
        k: sha(target / k) for k in ("freeze.json", "failure.json", "receipts.json")
    }
    save(root / "freeze.json", plan)


def history(root, api, plan, cases, edits, misses, bpe):
    if "pilot" not in plan:
        return None
    p = root / "pilot"
    for name, digest in plan["pilot"].items():
        assert sha(p / name) == digest
    manifest = read(p / "freeze.json")
    assert manifest["before"] == plan["before"]
    assert manifest["frozen"]["library_json"] == plan["frozen"]["library_json"]
    assert manifest["frozen"]["executable"] != plan["frozen"]["executable"]
    assert manifest["inputs"] == plan["inputs"]
    assert read(p / "receipts.json") == {
        k: sha(root / "projects" / k / "package/receipt.json") for k in cases
    }
    parent, steps = edits["tap"]
    trace = Record(p, "detail-repeat", bpe)
    reproduced = session(trace, dict(cases[parent], detail=True), steps)
    trace.done()
    failed = read(p / "failure.json")
    final = read(root / "projects/tap/edit/session.json")
    for stage in SCENES:
        original = content(failed[stage])
        assert original == content(reproduced[stage])
        assert original["receipt_sha256"] == final[stage]["receipt_sha256"]
        assert "design_sha256" in final[stage]
        if stage == "committed":
            assert (
                "design_sha256" not in original
                and original["delivery"] == "review_only"
            )
            assert original["more"]["report_sha256"] == canonical(content(final[stage]))
        else:
            assert original == content(final[stage])
    measured = {}
    for label in ("before", "brief", "expanded"):
        rows = []
        for k, (parent, changes) in edits.items():
            tape = Record(p / "wire" / k, label, bpe)
            log = session(
                tape,
                cases[parent],
                changes,
                extra=label == "expanded",
                guards=label == "expanded" and k == "tap",
            )
            tape.done()
            rows.extend(tape.rows)
            full = read(root / "projects" / k / "edit/session.json")
            for stage in SCENES:
                assert log[stage]["receipt_sha256"] == full[stage]["receipt_sha256"]
        measured[label] = api.pipe_cost(rows)
    for k, (parent, changes, code) in misses.items():
        pipe = Record(p / "rejected", k, bpe)
        refuse(pipe, cases[parent], changes, code)
        pipe.done()
    return dict(
        frozen=manifest["frozen"],
        measured=measured,
        stage="committed",
        missing="design_sha256",
        reproduced=True,
    )


def summary(root, api):
    assert __debug__
    cases, edits, misses = access.inputs()
    bpe = tokenizer()
    plan = read(root / "freeze.json")
    assert plan["review_cost"]
    assert plan["before"]["library_json"] == plan["frozen"]["library_json"]
    assert plan["inputs"] == {k: patterns.digest(v) for k, v in cases.items()}
    assert plan["edits"] == json.loads(enc(edits)) and plan["misses"] == json.loads(
        enc(misses)
    )
    tree = root / "projects"
    projects = read(tree / "summary.json")
    assert plan["frozen"] == projects["frozen"]
    assert (bpe.name if bpe else None) == read(tree / "freeze.json")["tokenizer"]
    checks = ranges.verify(tree, api, cases, edits, misses)
    assert all(
        len(v) == 6 and set(v.values()) == {"PASS"} for v in checks["checks"].values()
    )
    paired = {
        k: examine(root, api, k, cases[parent], changes, bpe)
        for k, (parent, changes) in edits.items()
    }
    refusals = []
    for k, (parent, changes, code) in misses.items():
        tape = Record(root / "rejected", k, bpe)
        row = refuse(tape, cases[parent], changes, code)
        tape.done()
        assert row["revision"] == projects["cases"][parent]["revision"]
        refusals.extend(tape.rows)
    reduced = {}
    for label in ("before", "brief", "expanded"):
        reduced[label] = probe.accumulate(v[label] for v in paired.values())
    assert reduced["before"]["calls"] == reduced["brief"]["calls"] == len(edits) * 6
    for field in ("query_tokens", "query_bytes"):
        assert reduced["before"].get(field) == reduced["brief"].get(field)
    for field in ("reply_bytes", "reply_tokens"):
        if field in reduced["before"]:
            assert reduced["before"][field] > reduced["brief"][field]
    reduced["by_op"] = {
        key: [api.pipe_cost([v[key][i] for v in paired.values()]) for i in (0, 1)]
        for key in SCENES
    }
    reduced["details"] = probe.accumulate(v["mcp"] for v in projects["edits"].values())
    reduced["refused"] = api.pipe_cost(refusals)
    return dict(
        before=plan["before"],
        frozen=plan["frozen"],
        tokenizer=bpe.name if bpe else None,
        cases=len(cases),
        edits=len(edits),
        refusals=len(misses),
        reports=4 * len(edits),
        checks=sum(len(v) for v in checks["checks"].values()),
        direct_cold_files=checks["cold_files"],
        edit_cold_files=sum(v["files"] + 1 for v in projects["edits"].values()),
        pilot=history(root, api, plan, cases, edits, misses, bpe),
        paired=reduced,
        daily=daily(root, api),
        smaller=[
            k
            for k, v in paired.items()
            if v["brief"]["reply_bytes"] < v["before"]["reply_bytes"]
        ],
        direct=probe.cli(v["cost"] for v in projects["cases"].values()),
        detail=probe.cli(v["detail"] for v in read(tree / "cold.json").values()),
        replay=probe.cli(v["cold"] for v in projects["edits"].values()),
        independent_s={
            k: sum(v["independent_s"] for v in projects[k].values())
            for k in ("cases", "edits")
        },
        tape_sha256={
            p.relative_to(root).as_posix(): sha(p)
            for p in sorted(root.glob("**/*.json.gz"))
        },
        scope="In-session review. No disk publication, electrical signoff, physical measurements or certification.",
    )


def study(root, api, exe, before):
    prepare(root, api, exe, before)
    return validate(root, api, exe, before)


def audit(root, api):
    data = summary(root, api)
    assert data == read(root / "summary.json")
    return data
