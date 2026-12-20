"""Verify short confirmations against the original, full edit and cold receipt."""

from common_024 import read, save, sha
import module_loads as loads
import module_review_cost as review

LABELS = ("before", "explicit", "follow")


def inputs(root):
    """Reuse the archived edits, declarations, and independently checked packages."""
    for suite, path, make in (
        ("access", "review-cost/projects", review.access.inputs),
        ("loads", "loads", loads.inputs),
    ):
        library = root.parent / path
        cases, moves, _ = make()
        for name, (parent, changes) in moves.items():
            folder = library / name / "edit"
            ref = read(folder / "session.json")
            old = library / parent / "package/receipt.json"
            new = folder / "cold/receipt.json"
            assert ref["parent"] == parent
            assert ref["step"] == {"from": read(old)["revision"], "changes": changes}
            assert ref["opened"]["receipt_sha256"] == sha(old)
            assert ref["preview"]["receipt_sha256"] == sha(new)
            yield suite, name, cases[parent], changes, ref, read(old), read(new)


def aligned(c, label, q, changes, ref, old, new, *, before_preview=None):
    log = review.session(c, q, changes, explicit=label == "explicit", diff=False, before_preview=before_preview)
    for tag in review.SCENES:
        ix = new if tag in ("preview", "committed") else old
        head = new if tag == "committed" else old
        review.check_compact(log[tag], review.content(ref[tag]), ix, head["revision"])
    assert log["preview"]["next"] == dict(
        op="review_move",
        expected=new["revision"],
        step=ref["step"] if label == "before" else "preview",
    )
    return log


def verify_guards(c):
    table, edits, denials = loads.inputs()
    parent, changes = edits["heavy"]
    assert parent == edits["split"][0] == denials["empty"][0]
    op = dict(op="review_open", package=table[parent])
    head = c.call(op)["revision"]
    close = dict(op="review_close", revision=head)
    step = {"from": head, "changes": changes}
    move = dict(op="review_move", step=step, preview=True)
    previous = c.call(move)
    accept = previous["next"]
    assert accept["step"] == "preview"
    digest = previous["more"]
    detail = c.call(digest)["report"]
    assert review.canonical(detail) == digest["report_sha256"]
    assert detail["next"] == dict(accept, step=step)
    rejected = []

    def reject(reason, attempted):
        c.call(attempted, True)
        rejected.append(reason)

    reject("no_revision", dict(op="review_move", step="preview"))
    reject("wrong_revision", dict(accept, expected=head))
    reject("preview_of_preview", dict(accept, preview=True))
    reject("object", dict(accept, step={"preview": True}))
    assert c.call(digest)["report"] == detail
    update = c.call(accept)
    assert update["revision"] == previous["revision"] and update["preview_reused"]
    reject("duplicate", accept)
    assert c.call(update["next"])["revision"] == head
    reject("after_undo", accept)
    assert c.call(move)["next"] == accept
    candidate = c.call(dict(move, step=dict(step, changes=edits["split"][1])))
    assert candidate["ok"] and candidate["revision"] != previous["revision"]
    reject("superseded", accept)
    _, bad, code = denials["empty"]
    denial = c.call(dict(move, step=dict(step, changes=bad)))
    assert denial["ok"] is False and denial["head"] == head
    assert denial["diagnostic"]["code"] == code
    reject("after_rejection", candidate["next"])
    assert c.call(move)["next"] == accept
    assert c.call(close)["status"] == "closed"
    reject("closed", accept)
    assert c.call(op)["revision"] == head
    reject("new_review", accept)
    assert c.call(close)["status"] == "closed"
    return rejected


def measure(root, api, programs=None):
    plan = read(root / "freeze.json")
    bpe = review.tokenizer()
    assert plan["tokenizer"] == (bpe.name if bpe else None)
    check = {}
    totals = {label: [] for label in LABELS}

    def stamp():
        if programs:
            for label, exe in programs.items():
                key = "before" if label == "before" else "frozen"
                assert api.fingerprint(exe) == plan[key]

    stamp()
    for i, (suite, name, *args) in enumerate(inputs(root)):
        rows = {}
        replies = {}
        folder = root / suite / name
        offset = i % len(LABELS)
        for label in LABELS[offset:] + LABELS[:offset]:
            if programs:
                with review.capture(programs[label], folder, label) as c:
                    aligned(c, label, *args)
            record = rows[label] = review.Record(folder, label, bpe)
            replies[label] = aligned(record, label, *args)
            record.done()
            assert len(record.rows) == 5
            totals[label].extend(record.rows)
        before = rows["before"].inputs
        assert before == rows["explicit"].inputs
        assert [
            j
            for j, (x, y) in enumerate(zip(before, rows["follow"].inputs, strict=True))
            if x != y
        ] == [2]
        for tag in review.SCENES:
            old, new, short = [review.content(replies[label][tag]) for label in LABELS]
            if tag == "preview":
                old = dict(old, next=dict(old["next"], step="preview"))
            assert old == new == short
        check.setdefault(suite, {})[name] = {
            k: api.pipe_cost(rows[k].rows) for k in LABELS
        }
    folder = root / "guards"
    if programs:
        with review.capture(programs["follow"], folder, "invalid") as c:
            verify_guards(c)
    tape = review.Record(folder, "invalid", bpe)
    failures = verify_guards(tape)
    tape.done()
    stamp()
    return dict(
        frozen=plan["frozen"],
        before=plan["before"],
        counts={k: len(v) for k, v in check.items()},
        sessions={k: api.pipe_cost(v) for k, v in totals.items()},
        preview={k: api.pipe_cost(v[1::5]) for k, v in totals.items()},
        confirm={k: api.pipe_cost(v[2::5]) for k, v in totals.items()},
        guards=dict(rejected=failures, cost=api.pipe_cost(tape.rows)),
        breakdown=check,
    )


def study(root, api, exe, before):
    assert not root.exists()
    bpe = review.tokenizer()
    plan = dict(
        short_confirm=True,
        tokenizer=bpe.name if bpe else None,
        before=api.fingerprint(before),
        frozen=api.fingerprint(exe),
    )
    assert plan["before"]["library_json"] == plan["frozen"]["library_json"]
    assert plan["before"]["executable"] != plan["frozen"]["executable"]
    save(root / "freeze.json", plan)
    report = measure(root, api, dict(before=before, explicit=exe, follow=exe))
    save(root / "summary.json", report)
    return audit(root, api)


def audit(root, api):
    result = measure(root, api)
    assert result == read(root / "summary.json")
    result.pop("breakdown")
    return result
