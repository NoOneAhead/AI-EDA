"""Resolve exactly one topology per row. Never fall back to the parent design."""

import json
from hashlib import sha256

if __package__:
    from .bank import need
else:
    from bank import need


def canon(x):
    return json.dumps(
        x, sort_keys=True, allow_nan=False, separators=(",", ":"), ensure_ascii=False
    ).encode()


def identity(x):
    return sha256(canon(x)).hexdigest()


def select(t, original, stage):
    need(stage in ("initial", "repair"), "unknown stage")
    need(identity(t) == original.get("trial"), "trial digest")
    if stage == "initial":
        return original
    repair = original.get("repair")
    if repair is None and original.get("status") in (
        "FANOUT_INCOMPLETE",
        "ACCESS_INCOMPLETE",
        "REJECTED",
    ):
        if __package__:
            from .fanout import diagnostic
        else:
            from fanout import diagnostic

        return dict(
            blocked=diagnostic(t, original),
            trial=original["trial"],
            native_status=original["status"],
        )
    need(isinstance(repair, dict), "missing repair")
    if "rejected" in repair:
        return dict(blocked=repair["rejected"], trial=original["trial"])
    access = repair.get("access")
    final = repair.get("final")
    review = repair.get("review")
    need(
        original.get("status") == "ROUTED_GEOMETRY_ONLY"
        and all(isinstance(x, dict) for x in (access, final, review)),
        "incomplete repair",
    )
    need(
        access.get("ok") is True
        and not access["open"]
        and access["key"] == review["key"],
        "repair access",
    )
    need(
        identity(access["routes"]) == review["routes_sha256"] == final["route_sha256"],
        "final route digest",
    )
    need(
        identity(original["access"]["routes"]) == original["review"]["routes_sha256"],
        "original route digest",
    )
    need(
        access["board"] == original["access"]["board"]
        and access["key"] == original["access"]["key"]
        and access["fixture"] == original["access"]["fixture"],
        "physical constraints",
    )
    cuts = final["cuts"]
    need(
        isinstance(cuts, list)
        and len(cuts) == 2
        and all(
            type(x.get("proved")) is bool
            and isinstance(x.get("contacts"), list)
            and x["contacts"]
            for x in cuts
        ),
        "repair cuts",
    )
    return dict(
        trial=original["trial"],
        status=original["status"],
        access=access,
        review=review,
        final=final,
        original_key=original["access"]["key"],
        original_route=original["review"]["routes_sha256"],
    )


def blocked(index, row):
    return dict(
        index=index,
        status=row.get("native_status", "REPAIR_REJECTED"),
        trial=row["trial"],
        reason=row["blocked"],
    )
