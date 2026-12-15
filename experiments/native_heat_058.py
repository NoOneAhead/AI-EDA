"""Native cold geometry comparison from the same compact thermal archive."""

from collections import Counter
from pathlib import Path
from subprocess import run
import json

from bank_pressure.selection import identity, canon
from common_024 import save, sha
from thermal_gate_055 import read
from supply_trials_056 import need
import bank_heat_057 as heat
import compact_heat_058 as compact


def sources(groups):
    rows = []
    for group in groups:
        need(set(group) == {250, 500}, "missing hotspot grid")
        for pitch, records in sorted(group.items()):
            need(heat.summary(records)["complete"], "incomplete heat service")
            for row in records:
                pin = row["nearest"]["nearest_heat_site"]
                need(row["nearest"]["watts"] > 0, "empty heat source")
                xy, l0, _ = row["hotspot"]
                rows.append(dict(pin=pin, at=xy, layer=l0, pitch_um=pitch))
    return rows


def request(a, t, routes, groups, mode):
    fixed = sorted(
        {
            p
            for reg in t["power_banks"].values()
            for role, pins in reg["ports"].items()
            if role != "open"
            for p in pins
        }
    )
    paths = [
        [e["capacitor"], n, e["near_um"], e["max_route_um"]]
        for e in t["bypass_banks"]
        for n in e["supply_contacts"]
    ]
    return dict(
        op="heat_branch",
        mode=mode,
        board=a["board"],
        routes=routes,
        bypass=paths,
        hotspots=sources(groups),
        fixed=fixed,
        budget=dict(arms=3, steps=32, checks=12),
        process=dict(width_um=400, mask_shift_um=15, via_mask_um=100),
    )


def invoke(exe, q):
    p = run([exe, "hdi", "-"], input=canon(q), capture_output=True, timeout=30)
    if p.returncode:
        message = p.stdout.decode("utf8", "replace")
        if "E_" not in message:
            raise RuntimeError(
                "native call failed: " + p.stderr.decode("utf8", "replace")[:180]
            )
        raise ValueError(message[:280])
    return json.loads(p.stdout)


def stage(exe, q, expected, key):
    report = dict(
        mode=q["mode"],
        request=identity(q),
        initial=identity(q["routes"]),
        expected=identity(expected),
        votes=dict(Counter(p["pin"] for p in q["hotspots"])),
        match=False,
    )
    try:
        ans = invoke(exe, q)
        report.update(
            answer=identity(ans),
            status=ans.get("status"),
            search=ans.get("search"),
            actual=identity(ans.get("routes")),
            actions=ans.get("actions"),
            slots=ans.get("slots"),
        )
        need(
            ans["board_key"] == key
            and ans["initial"] == report["initial"]
            and ans["proposed"] == report["actual"],
            "serialized route identity",
        )
        need(
            ans["sources"] == report["votes"]
            and all(ans[k] == q[k] for k in ("fixed", "budget", "process")),
            "policy or support",
        )
        need(
            ans["ok"] is True
            and ans["changed"] is True
            and ans["status"] == "candidate_requires_replay"
            and ans["qualified"] is False
            and ans["adopted"] is False,
            "retained or promoted",
        )
        need(
            ans["slots"]["admissible"] is True
            and ans["slots"]["qualified"] is False
            and ans["slots"]["issues"] == []
            and 0 < ans["search"]["checked"] <= q["budget"]["checks"],
            "slot screen or budget",
        )
        need(
            ans["routes"] == expected and report["actual"] == report["expected"],
            "independent geometry mismatch",
        )
        report["match"] = True
        return report, ans
    except (ValueError, KeyError, AssertionError, TypeError) as exc:
        report["reason"] = str(exc)[:280]
        return report, None


def pair(exe, a, t, record, primary, arms, arm_rows, guarded, proof, side, cert):
    # The ground changes come from the selected signed revision. Derive all
    # collars afresh from the original positive terminals and thermal samples.
    original = {r["net"]: r for r in a["routes"]}
    before = [
        r if r["net"] == a["board"]["ground"] else original[r["net"]] for r in arms
    ]
    need(
        len(before) == len(original) and set(original) == {r["net"] for r in before},
        "nets",
    )
    need(
        identity(arms) == record["route_sha256"]
        and identity(side) == cert["candidate"]
        and identity(guarded) == cert["held"] == proof["receipt"]["proposed"]
        and identity(t) == record["trial"],
        "reconstructed routes",
    )
    first = request(a, t, before, [arm_rows, primary], "collar")
    collar, formed = stage(exe, first, guarded, a["key"])
    direct = dict(first, mode="both")
    combined, _ = stage(exe, direct, side, a["key"])
    # Even when collar generation fails, keep the second independent test.
    # Only exact sequential transfer can count as a reproduced pair.
    replay = {int(k): r["rows"] for k, r in proof["grids"].items()}
    later = request(
        a, t, formed["routes"] if formed is not None else guarded, [replay], "side"
    )
    outlet, emitted = stage(exe, later, side, a["key"])
    return (
        dict(
            index=record["index"],
            choice=record["selected"],
            board=a["key"],
            trial=record["trial"],
            collar=collar,
            side=outlet,
            both=combined,
            staged=formed is not None and emitted is not None,
            qualified=False,
            adopted=False,
        ),
        later,
        emitted,
        direct,
    )


def audit(
    pkg,
    trials,
    previous,
    data,
    exe,
    checks=None,
    *,
    scratch=None,
    controls=False,
    collector=None,
):
    exe = Path(exe).resolve(strict=True)
    token = sha(exe)
    records = []
    negatives = []

    def observe(*args):
        row, q, ans, direct = pair(exe, *args)
        records.append(row)
        if collector is not None:
            collector(*args)
        if controls and row["index"] == 0 and ans is not None:
            from native_controls_058 import verify

            negatives.extend(verify(exe, q, ans, direct))

    old = compact.reconstruct(
        pkg, trials, previous, data, checks, scratch=scratch, observe=observe
    )
    need(
        sha(exe) == token and [x["index"] for x in records] == list(range(4)),
        "denominator or engine changed",
    )
    need(
        all(
            m["side"]["expected"] == x["routes"]["side"]
            and m["collar"]["expected"] == x["routes"]["guarded"]
            for m, x in zip(records, old["rows"], strict=True)
        ),
        "stale output",
    )
    counts = {
        k: sum(row[k]["match"] for row in records) for k in ("collar", "side", "both")
    }
    counts.update(
        staged=sum(row["staged"] for row in records),
        layouts=len(records),
        comparison_calls=3 * len(records),
        prior_responses=old["prior_responses"],
        current_responses=old["current_responses"],
    )
    states = {
        f"{pitch}/{name}": dict(Counter(r["answer"]["status"] for r in rows))
        for batch in (previous, data)
        for pitch, group in batch["responses"].items()
        for name, rows in group.items()
    }
    need(
        sum(sum(v.values()) for v in states.values())
        == counts["prior_responses"] + counts["current_responses"],
        "thermal status inventory",
    )
    searches = [
        x[m]["search"]
        for x in records
        for m in ("collar", "side", "both")
        if x[m].get("search")
    ]
    counts.update(
        checked=sum(s["checked"] for s in searches),
        rejected=sum(len(s["rejected"]) for s in searches),
        examined=sum(s["examined"] for s in searches),
    )
    good = counts["staged"] == counts["layouts"] == counts["both"] and (
        not controls or (bool(negatives) and all(x["ok"] for x in negatives))
    )
    report = dict(
        schema="BranchNative/1",
        comparison_ok=good,
        engine=token,
        thermal_engine=previous["engine"],
        compact=identity(old),
        counts=counts,
        states=states,
        rows=records,
        controls=negatives,
        adopted=False,
        qualified=False,
        scope="Stored thermal cases, independent native geometry comparison only. No new thermal solve, physical verification or approval.",
    )
    return old, report


if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("package", "trials", "previous", "archive", "exe", "out"):
        cli.add_argument(key, type=Path)
    cli.add_argument("--scratch", type=Path)
    cli.add_argument("--controls", action="store_true")
    args = cli.parse_args()
    old, report = audit(
        args.package,
        args.trials,
        read(args.previous),
        read(args.archive),
        args.exe,
        scratch=args.scratch,
        controls=args.controls,
    )
    save(args.out, report)
    print(report["counts"], "comparison", report["comparison_ok"])
    if not report["comparison_ok"]:
        raise SystemExit(1)
