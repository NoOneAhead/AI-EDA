"""Archive actual MCP frames for an independent edit, rejection and undo replay."""

import subprocess
from hashlib import sha256
import json
from math import isfinite

from common_024 import read, save, enc
import branch_048 as branch
import wire_guard_060 as extra


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


class Recorder:
    def __init__(self, proc):
        self.proc = proc
        self.stdin = self.stdout = self
        self.frames = []

    def write(self, payload):
        need(not self.frames or len(self.frames[-1]) == 2, "pending MCP reply")
        self.frames.append([payload.decode("utf8")])
        return self.proc.stdin.write(payload)

    def flush(self):
        self.proc.stdin.flush()

    def readline(self):
        result = self.proc.stdout.readline()
        need(len(self.frames[-1]) == 1, "MCP reply order")
        self.frames[-1].append(result.decode("utf8"))
        return result


def exercise(request, folder, exe):
    with subprocess.Popen(
        [exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as p:
        proxy = Recorder(p)
        try:
            branch.verify(branch.Client(proxy), request, exe, folder)
        finally:
            p.stdin.close()
    need(p.returncode == 0, "MCP process exit")
    save(folder / "transport.json", proxy.frames)


def positive(x):
    return type(x) in (float, int) and isfinite(x) and x > 0


def resource(use, limit):
    return extra.budget(use, limit)


def calls(q, record, step):
    """Independent reconstruction of the allowed public edit sequence."""
    base = record["opened"]["revision"]
    child = record["updated"]["revision"]

    def load(rev, filename):
        return dict(op="review_read", revision=rev, file=filename)

    opening = dict(op="review_open", package=q)
    yield opening, False
    for file in ("receipt.json", "design.json"):
        yield load(base, file), False
    yield opening, True
    yield load(base, "../design.json"), True
    yield dict(op="review_close", revision="stale"), True
    yield (
        {
            "op": "review_move",
            "step": {
                "from": base,
                "budget": 3000,
                "shifts": [dict(id="MISSING", delta_um=[100, 0])],
            },
        },
        False,
    )
    yield dict(op="review_read", revision=base), False
    for attempt in [*[a["step"] for a in record["failed"]], step]:
        yield dict(op="review_move", step=attempt, preview=True), False
    yield load(base, "design.json"), False
    yield dict(op="review_move", step=step), False
    yield dict(op="review_move", step=step), True
    yield dict(op="review_undo", revision=base), True
    yield dict(op="review_move", step=dict(step, **{"from": child, "routes": []})), True
    for file in (
        "design.json",
        "receipt.json",
        "cam/manifest.json",
        "cam/L1.gbr",
        "page-001.svg",
    ):
        yield load(child, file), False
    yield dict(op="review_undo", revision=child), False
    for file in ("design.json", "receipt.json"):
        yield load(base, file), False
    yield dict(op="review_undo", revision=base), True
    yield dict(op="review_close", revision=base), False
    yield dict(op="review_read", revision=base), True


def messages(q, record, moves):
    (selected,) = moves
    plan = list(calls(q, record, selected))
    rows = record["mcp"]
    need(len(rows) == len(plan), "truncated edit log")
    for row, (call, error) in zip(rows, plan, strict=True):
        need(
            row["op"] == call["op"]
            and row["error"] is error
            and positive(row["ms"])
            and all(
                type(row[k]) is int and row[k] > 0
                for k in ("query_bytes", "reply_bytes")
            ),
            "edit sequence or counters",
        )
    return plan


def strict_cost(cold, root, q, exe):
    results = []
    need(len(cold["runs"]) == 2 and cold["engine"] == exe, "cost program")
    for label, row in zip(("initial", "repeat"), cold["runs"], strict=True):
        path = root / label
        usage = read(path / "cost.json")
        extra.cost(path, usage, q)
        need(
            enc(usage) == enc(row["usage"])
            and row["written"] is True
            and usage["engine"] == exe
            and row["result"] == read(path / "stdout.json")["status"],
            "cost identity",
        )
        results.append(resource(usage, q["common"]["budget"]))
        need(
            usage["cpu_s"] <= usage["seconds"] * len(usage["affinity"]) + 0.1,
            "impossible CPU time",
        )
        need(
            usage["request_bytes"] == (path / "input.json").stat().st_size
            and usage["reply_bytes"] == (path / "stdout.json").stat().st_size,
            "resource byte counts",
        )
    need(
        cold["within_budget"] is all(results) and cold["repeated"] is True,
        "cost aggregate",
    )
    return all(results)


def unique(items):
    value = dict(items)
    need(len(value) == len(items), "duplicate MCP key")
    return value


def parse(raw):
    data = json.loads(raw, object_pairs_hook=unique)
    enc(data)  # reject infinite and NaN
    return data


def pair(number, frames, query, error, row, *, denial=None):
    body, reply = frames
    request = dict(
        jsonrpc="2.0",
        id=number,
        method="tools/call",
        params=dict(name="inspect", arguments=dict(topic="hdi", query=query)),
    )
    need(
        body.encode() == enc(request) + b"\n"
        and reply.count("\n") == 1
        and reply.endswith("\n"),
        "unexpected MCP frame",
    )
    need(
        row["query_bytes"] == len(body.encode())
        and row["reply_bytes"] == len(reply.encode()),
        "MCP transfer counts",
    )
    answer = parse(reply)
    need(
        answer["jsonrpc"] == "2.0"
        and type(answer["id"]) is int
        and answer["id"] == number,
        "MCP sequence",
    )
    need(
        "error" not in answer and "result" in answer,
        "RPC error cannot prove a rejected change",
    )
    result = answer["result"]
    (part,) = result["content"]
    need(
        result["isError"] is error and part["type"] == "text" and bool(part["text"]),
        "MCP tool result",
    )
    data = parse(part["text"])
    if error:
        op = query["op"]
        if denial is not None:
            expected = denial
        elif op == "review_open":
            expected = "E_HDI close the current review before opening another"
        elif "file" in query:
            expected = "E_PACKAGE unknown file"
        elif op == "review_read":
            expected = "E_PACKAGE no active review"
        elif "routes" in query.get("step", {}):
            expected = "E_HDI_INPUT unknown field `routes`"
        elif op == "review_undo" and data["code"] == "E_PACKAGE":
            expected = "E_PACKAGE no rollback"
        else:
            expected = "E_HDI stale review revision"
        need(
            data["status"] == "error"
            and data["error"].startswith(expected)
            and data["code"] == expected.split()[0],
            "wrong cause for declined operation",
        )
    return data


def mutation_order(before, base, moves, failed):
    parts = sorted(
        (p for p in before["board"]["parts"] if p["id"].startswith(("R", "C"))),
        key=lambda p: (len(p.get("bind", {})), p["id"]),
    )
    trials = [
        {"from": base, "shifts": [dict(id=p["id"], delta_um=d)], "budget": 3000}
        for p in parts[:24]
        for d in ([100, 0], [0, 100], [-100, 0], [0, -100])
    ]
    need(
        enc([v["step"] for v in failed] + moves) == enc(trials[: len(failed) + 1]),
        "edit search skipped trials",
    )


def audit(folder, package, q, *, frames=None, record=None, generation=None):
    """Cross-check wire bytes, original cold package, edited cold replay and undo."""
    if frames is None:
        frames = read(folder / "transport.json")
    if record is None:
        record = read(folder / "summary.json")
    moves = read(folder / "replay.json")["moves"]
    plan = messages(q, record, moves)
    need(len(frames) == len(plan), "incomplete MCP history")
    initial = read(package / "receipt.json")
    final = read(folder / "cold/receipt.json")
    base, child = initial["revision"], final["revision"]
    failed = record["failed"]
    mutation_order(read(folder / "before.json"), base, moves, failed)
    need(
        record["opened"]["revision"] == base
        and record["updated"]["revision"] == child
        and child != base
        and final["parent"] == base
        and json.dumps(final["moves"], sort_keys=True)
        == json.dumps(moves, sort_keys=True),
        "MCP revisions",
    )
    at = base
    rejected = 0
    restored = False
    reads = {}
    for i, ((call, error), wire, row) in enumerate(
        zip(plan, frames, record["mcp"], strict=True), 1
    ):
        item = pair(i, wire, call, error, row)
        if error:
            if call["op"] == "review_undo":
                need(
                    item["code"] == ("E_PACKAGE" if restored else "E_HDI"),
                    "wrong undo failure",
                )
            continue
        op = call["op"]
        if op == "review_close":
            need(
                item["ok"] is True
                and item["revision"] == at
                and item["status"] == "closed",
                "close",
            )
            continue
        if op == "review_open":
            need(
                enc(item) == enc(record["opened"]) and item["status"] == "opened",
                "opening",
            )
        if op == "review_move":
            need(call["step"]["from"] == at, "unbound edit")
            need(type(item["ok"]) is bool, "move status")
            if item["ok"] is False:
                need(
                    item["committed"] is False
                    and item["status"] == "rejected"
                    and item["head"] == at
                    and bool(item["rejection"]),
                    "rejected move",
                )
                if call.get("preview"):
                    need(
                        item["rejection"] == failed[rejected]["reason"],
                        "rejection detail",
                    )
                    rejected += 1
                else:
                    need(i == 7 and "unknown" in item["rejection"], "failed commit")
            else:
                preview = call.get("preview", False)
                name = "preview" if preview else "updated"
                need(
                    i != 7
                    and item["status"] == ("candidate" if preview else "updated")
                    and rejected == len(failed)
                    and enc(item) == enc(record[name])
                    and item["committed"] is (not preview)
                    and item["head"] == (base if preview else child)
                    and item["revision"] == child
                    and item["delta"] == record["updated"]["delta"],
                    "preview or commit",
                )
                if not preview:
                    at = child
        else:
            need(item["ok"] is True, "MCP operation failed")
        if op == "review_undo":
            need(at == child and item["status"] == "restored", "undo not restored")
            restored = True
            at = base
        target = child if item.get("committed") is False and item["ok"] is True else at
        receipt = initial if target == base else final
        need(
            item["revision"] == target
            and item["board"] == receipt["board"]
            and item["manifest_sha256"] == receipt["entries"]["cam/manifest.json"]
            and item["depth"] == int(target == child)
            and all(item[f] is False for f in ("measured", "qualified", "production")),
            "MCP branch head",
        )
        if op == "review_read" and "file" in call:
            file = call["file"]
            need(call["revision"] == at and item["status"] == "file", "file revision")
            content = item["content"]
            if file == "receipt.json":
                data = enc(content)
                need(data == enc(receipt), "receipt differs from cold replay")
            else:
                data = content.encode()
                need(
                    sha256(data).hexdigest()
                    == item["sha256"]
                    == receipt["entries"][file],
                    "read data mismatch",
                )
            key = (at, file)
            if restored or key in reads:
                need(reads[key] == data, "preview or rollback changed content")
            reads[key] = data
    need(restored and at == base, "rollback missing")
    extra.verify(folder, package, q, frames, record, generation=generation)
    return dict(
        frames=len(plan),
        rejected=rejected,
        denied=sum(int(e) for _, e in plan),
        sha256=sha256(enc(frames)).hexdigest(),
        restored=base,
        edited=child,
    )
