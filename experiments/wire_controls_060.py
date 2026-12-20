"""Deterministic, fully offline transaction and cost controls for transport_060."""

from copy import deepcopy
from pathlib import Path
import argparse
import json
import re
import transport_060 as t
import wire_guard_060 as guard
from common_024 import read, enc, save, sha


def replay(folder, pkg, q, use, *, compare=False):
    original = read(folder / "transport.json")
    record = read(folder / "summary.json")
    t.need(record["engine"] == use["engine"], "MCP executable differs from cold start")
    t.need(guard.same(use, read(pkg.parent / "cost.json")), "cold record differs")
    wire = t.audit(folder, pkg, q)
    t.need(
        t.resource(use, q["common"]["budget"]) == use["within_budget"],
        "resource summary",
    )
    transfer = guard.verify(folder, pkg, q, original, record)
    cost = guard.cost(pkg.parent, use, q)
    denied = {}
    former = []
    old = guard.offline()
    cache = {}

    class Counts:
        def encode_ordinary(self, s):
            from hashlib import sha256

            key = sha256(s.encode()).digest()
            if key not in cache:
                cache[key] = len(old.encode_ordinary(s))
            return range(cache[key])

    token = Counts() if old else None

    def reject(tag, fn):
        try:
            fn()
        except ValueError as e:
            denied[tag] = str(e)
            return
        raise ValueError("undetected " + tag)

    def probe(tag, frames, summary):
        if compare:
            try:
                t.audit(folder, pkg, q, frames=frames, record=summary)
            except ValueError:
                pass
            else:
                former.append(tag)
        reject(tag, lambda: guard.verify(folder, pkg, q, frames, summary, bpe=token))

    def patch(frames, report, i, fields):
        i %= len(frames)
        outer = t.parse(frames[i][1])
        p = outer["result"]["content"][0]
        v = t.parse(p["text"])
        v.update(fields)
        p["text"] = enc(v).decode()
        raw = enc(outer) + b"\n"
        frames[i][1] = raw.decode()
        row = report["mcp"][i]
        row["reply_bytes"] = len(raw)
        if token and "reply_tokens" in row:
            row["reply_tokens"] = len(token.encode_ordinary(raw.decode()))
        name = {
            0: "opened",
            len(frames) - 17: "preview",
            len(frames) - 15: "updated",
        }.get(i)
        if name:
            report[name] = deepcopy(v)

    def attack(tag, i, **fields):
        x = deepcopy(original)
        y = deepcopy(record)
        for n in [i] if type(i) is int else i:
            patch(x, y, n, fields)
        probe(tag, x, y)

    limit = read(folder / "replay.json")["moves"][0]["budget"]
    spent = record["preview"]["expanded"]
    both = (-17, -15)
    attack("undo_changed_head", -6, head=wire["edited"], committed=True)
    attack("undo_false_depth", -6, depth=False)
    attack("undo_wrong_engine", -6, engine="foreign")
    attack("undo_new_source", -6, source_key=record["updated"]["source_key"])
    attack("undo_fake_schematic", -6, schematic_sha256="0" * 64)
    attack("undo_false_scope", -6, scope="production")
    attack("closed_qualified", -2, qualified=True)
    attack("current_closed", 7, status="closed")
    attack("commit_in_denial", -13, committed=True)
    attack("fake_session_rev", 7, rev=True)
    attack("bad_timing", 7, elapsed_us=10**10)
    attack("commit_local", -15, local_us=10**12)
    attack("overspent_preview", -17, expanded=limit + 1)
    attack("overspent_failure", 6, expanded=limit + 1)
    attack("unknown_charge", 6, expanded=1)
    attack("unknown_blocked", 6, blocked="FAKE")
    attack("work_bool", both, expanded=True)
    attack("work_zero", both, expanded=0)
    attack("extra_charge", both, expanded=transfer["accepted_work_bounds"][1] + 1)
    attack("different_work", -15, expanded=spent + 1)
    if wire["rejected"]:
        attack("fake_failed_blocker", 8, blocked="NOT_A_NET")
        for tag, reason, work in [
            ("false_limit", "E_HDI local ECO budget exhausted", limit),
            ("invented_cause", "unknown", 0),
        ]:
            x = deepcopy(original)
            y = deepcopy(record)
            patch(x, y, 8, dict(rejection=reason, expanded=work))
            y["failed"][0]["reason"] = reason
            probe(tag, x, y)
        # Exchange every adjacent *different* cause and its blocker, re-tallying
        # both the wire and the accompanying search summary.
        previous = None
        for i in range(8, 8 + wire["rejected"]):
            r = t.parse(t.parse(original[i][1])["result"]["content"][0]["text"])
            candidate = {k: r[k] for k in ("rejection", "blocked", "expanded")}
            reason = r["rejection"]
            if reason.startswith("E_HDI pad/bridge ") and " clearance_um=" in reason:
                # Keep the recomputed transcript and failure summary in sync.
                # Each field of a modern geometry witness must stand on its own.
                for field, fake in (
                    ("short", reason.split(" at Pt(")[0]),
                    ("origin", re.sub(r"Pt\([^)]+\)", "Pt(-1, -1)", reason)),
                    ("layer", re.sub(r"layer \d+", "layer 0", reason)),
                    ("other", re.sub(r"(copper|mask) \S+", r"\1 UNKNOWN", reason)),
                    ("distance", re.sub(r"clearance_um=\S+", "clearance_um=999.9", reason)),
                    ("limit", re.sub(r"minimum=\d+", "minimum=0", reason)),
                ):
                    t.need(fake != reason, "witness mutation")
                    x, y = deepcopy(original), deepcopy(record)
                    patch(x, y, i, dict(rejection=fake))
                    y["failed"][i - 8]["reason"] = fake
                    probe(f"geometry_{field}_{i + 1}", x, y)
            if previous is not None and previous != candidate:
                for at, fields in [(i - 1, candidate), (i, previous)]:
                    x = deepcopy(original)
                    y = deepcopy(record)
                    patch(x, y, at, fields)
                    y["failed"][at - 8]["reason"] = fields["rejection"]
                    probe(f"crossed_rejection_{i + 1}_{at + 1}", x, y)
            previous = candidate
    for field in (
        "segments_added",
        "segments_retained",
        "segments_old",
        "vias_moved",
        "changed",
        "retained",
        "net_count",
    ):
        d = deepcopy(record["updated"]["delta"])
        d[field] += 1
        attack("delta_" + field, both, delta=d)
    for tag, k, v in [
        ("negative_tokens", "query_tokens", -1),
        ("giant_tokens", "reply_tokens", record["mcp"][0]["reply_bytes"] + 1),
        ("false_elapsed", "ms", 1e-6),
        ("fractional_tokens", "reply_tokens", 1.5),
    ]:
        y = deepcopy(record)
        y["mcp"][0][k] = v
        probe(tag, original, y)
    y = deepcopy(record)
    y["cold_s"] = -1
    probe("negative_cold", original, y)
    if token and "reply_tokens" in record["mcp"][0]:
        y = deepcopy(record)
        y["mcp"][0]["reply_tokens"] += 1
        probe("retallied_token", original, y)
    for tag, k, v in [
        ("missing_cpu", "cpu_s", 0),
        ("impossible_cpu", "cpu_s", use["seconds"] * len(use["affinity"]) + 1),
        ("token_exceeds_bytes", "input_tokens", use["request_bytes"] + 1),
        ("partial_bpe", "output_tokens", None if use["input_tokens"] else 1),
        ("wrong_reply_time", "seconds", 0.00001),
    ]:
        change = dict(use, **{k: v})
        if compare:
            try:
                t.resource(change, q["common"]["budget"])
            except ValueError:
                pass
            else:
                former.append(tag)
        reject(tag, lambda: guard.cost(pkg.parent, change, q))
    if token and use["input_tokens"]:
        reject(
            "inaccurate_BPE",
            lambda: guard.cost(
                pkg.parent, dict(use, input_tokens=use["input_tokens"] + 1), q
            ),
        )
    limit = q["common"]["budget"]

    def validate(**fields):
        return guard.budget(dict(use, **fields), limit)

    timeout = dict(
        expiry=True,
        seconds=limit["time_s"] + 0.2,
        reply_bytes=0,
        code=1,
        within_budget=False,
        output_tokens=None,
    )
    t.need(validate(**timeout) is False, "empty timeout cannot pass")
    reject("timeout_fast", lambda: validate(**dict(timeout, seconds=1)))
    reject(
        "timeout_billed",
        lambda: validate(**dict(timeout, output_tokens=1, reply_bytes=10)),
    )
    reject("timeout_approved", lambda: validate(**dict(timeout, within_budget=True)))
    t.need(
        validate(
            peak_bytes=limit["rss_mib"] * 1048576,
            seconds=limit["time_s"],
            within_budget=True,
        )
        is True,
        "inclusive budget",
    )
    t.need(
        validate(peak_bytes=limit["rss_mib"] * 1048576 + 1, within_budget=False)
        is False,
        "RSS overflow",
    )
    t.need(
        validate(seconds=limit["time_s"] + 0.001, within_budget=False) is False,
        "duration overflow",
    )
    t.need(validate(code=1, within_budget=False) is False, "exit failure")
    return dict(
        mcp=wire,
        semantics=transfer,
        cold=cost,
        cold_count=1,
        receipt=sha(pkg / "receipt.json"),
        engine=use["engine"],
        rejected=denied,
        former=former,
        original_count=len(former),
        negative_count=len(denied),
        boundary_checks=5,
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    p.add_argument("package", type=Path)
    p.add_argument("request", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--compare", action="store_true")
    a = p.parse_args()
    report = replay(
        a.folder,
        a.package,
        read(a.request),
        read(a.package.parent / "cost.json"),
        compare=a.compare,
    )
    save(a.out, report)
    print(
        json.dumps(
            {k: v for k, v in report.items() if k not in ("former", "rejected")},
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
