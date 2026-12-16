"""Negative controls on a complete transaction, including internally retallied edits."""

from copy import deepcopy
from common_024 import read, enc
from transport_060 import audit, resource, need, parse


def replay(folder, pkg, request, use):
    wire = read(folder / "transport.json")
    record = read(folder / "summary.json")
    good = audit(folder, pkg, request)
    rejected = []

    def fails(label, probe):
        try:
            probe()
        except ValueError:
            rejected.append(label)
            return
        raise ValueError("undetected: " + label)

    def verify(frames, summary=record):
        return audit(folder, pkg, request, frames=frames, record=summary)

    fails("only_summary", lambda: verify([]))
    fails("truncated", lambda: verify(wire[:-1]))
    fails("duplicate", lambda: verify(wire + [wire[-1]]))
    fails("order", lambda: verify([wire[1], wire[0]] + wire[2:]))
    fails("wrong_input", lambda: audit(folder, pkg, dict(request, op="review_package")))

    def mutation(label, i, change, outer=False):
        rows = deepcopy(wire)
        summary = deepcopy(record)
        frame = parse(rows[i][1])
        if outer:
            change(frame)
        else:
            part = frame["result"]["content"][0]
            result = parse(part["text"])
            change(result)
            part["text"] = enc(result).decode()
        value = enc(frame) + b"\n"
        rows[i][1] = value.decode()
        summary["mcp"][i]["reply_bytes"] = len(value)
        fails(label, lambda: verify(rows, summary))

    mutation("boolean_id", 0, lambda r: r.update(id=True), True)
    mutation("error_code", 3, lambda r: r.update(code="E_NETWORK"))
    mutation("invalid_part_accepted", 6, lambda r: r.update(ok=True))
    mutation("false_preview", 8 + good["rejected"], lambda r: r.update(committed=True))
    mutation(
        "stale_after_preview", 9 + good["rejected"], lambda r: r.update(content="{}")
    )
    mutation("no_real_undo", -6, lambda r: r.update(status="unverified"))
    mutation("stale_head", -6, lambda r: r.update(revision=good["edited"]))
    mutation("stale_manifest", -8, lambda r: r.update(sha256="0" * 64))
    mutation("undo_changed_design", -5, lambda r: r.update(content=r["content"] + " "))
    mutation("undo_changed_receipt", -4, lambda r: r["content"].update(qualified=True))
    mutation("wrong_close", -2, lambda r: r.update(status="opened"))
    if good["rejected"]:
        mutation("forged_reason", 8, lambda r: r.update(rejection="omitted"))
    for field, bad in (
        ("cpu_s", True),
        ("code", False),
        ("peak_bytes", True),
        ("expiry", 0),
        ("seconds", float("inf")),
        ("request_bytes", 0),
        ("reply_bytes", True),
        ("within_budget", 1),
        ("affinity", [-1]),
        ("affinity", [True]),
        ("affinity", [0, 0]),
        ("affinity", []),
        ("input_tokens", True),
        ("seconds", 0),
        ("output_tokens", -1),
        ("budget", dict(use["budget"], manual_edits=False)),
    ):
        changed = dict(use, **{field: bad})
        fails(
            field + "=" + str(bad),
            lambda: resource(changed, request["common"]["budget"]),
        )
    for field, bad in (
        ("seconds", use["budget"]["time_s"] + 1),
        ("peak_bytes", use["budget"]["rss_mib"] * 1048576 + 1),
        ("affinity", list(range(use["budget"]["logical_cpus"] + 1))),
    ):
        changed = dict(use, **{field: bad})
        fails(
            field + "_false_pass",
            lambda: resource(changed, request["common"]["budget"]),
        )
        need(
            not resource(
                dict(changed, within_budget=False), request["common"]["budget"]
            ),
            "missing budget violation",
        )
    need(verify(wire) == good, "corrupted controls")
    return dict(rejected=rejected, transaction=good)
