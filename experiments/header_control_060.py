"""Generate, retain, export and independently read the alternate control circuits.

The parent is the only authorized design. Ranking here chooses the next
engineering review. It cannot approve or change a manufactured assembly.
"""

from pathlib import Path
from common_024 import enc, read, save, sha, run
from clock_feedback_053 import packet
from fit_fab_057 import digest
from prune_plane_060 import need, prepare
import reverse_header_060 as reverse
import orientation_060 as geometry
import retention_controls_060 as retention
import reuse_cam_060 as fabrication
from strap_pressure_060 import conditioned


def block(x, expected, code):
    need(all(x.get(k) is v for k, v in expected.items()), code)


def replay(src, item, query):
    """Reconstruct the orientation search and cut set from the parent copper."""
    r = item["routing"]
    block(r, dict(adopted=False, qualified=False), "route status")
    keep, ledger = prepare(src, query)
    proof = r["changes"]
    need(r["source"] == src["key"] and r["key"] == ledger["board"], "route key")
    need(
        proof["retained"] == ledger["unchanged"]
        and proof["retired"] == ledger["removed_signals"]
        and proof["reroute"] == sorted(ledger["pending"]),
        "affected nets",
    )
    for cut, base in zip(proof["pruned"], ledger["pruned"], strict=True):
        need(
            cut["retired"] == base["retired"]
            and cut["net"] == base["net"]
            and cut["lines"] == base["line_indices"]
            and cut["vias"] == base["via_indices"]
            and abs(cut["removed_um"] - base["removed_layer_um"]) <= len(cut["lines"]),
            "cut mismatch",
        )
    toggles = [n for n in proof["reroute"] if len(item["schematic"]["nets"][n]) == 2]
    need(
        len(toggles) <= 4 and len(r["attempts"]) == 1 << len(toggles),
        "orientation budget",
    )
    choices = []
    seen = set()
    for m, v in enumerate(r["attempts"]):
        need(
            v["reverse"] == [k for i, k in enumerate(toggles) if (1 << i) & m],
            "orientation",
        )
        if v["connected"] is False:
            need("error" in v or "failure" in v, "lost search failure")
            continue
        need(
            v["connected"] is True and v["duplicate"] is (v["digest"] in seen),
            "duplicate",
        )
        for k in ("length_um", "openings", "vias", "expanded"):
            need(type(v[k]) is int and v[k] >= 0, "candidate statistics")
        if not v["duplicate"]:
            seen.add(v["digest"])
            choices.append(v)
    geometry.check(query["board"], keep, proof["reroute"], r)
    if r["connected"] is False:
        need(
            not choices and r["best"] is None and r["selected"] is None,
            "lost viable routing",
        )
        return None
    need(choices, "no retained result")
    winner = min(
        choices,
        key=lambda v: tuple(v[k] for k in ("openings", "vias", "length_um", "digest")),
    )
    best = r["best"]
    routes = best["access"]["routes"]
    need(
        winner == r["selected"]
        and winner["expanded"] == best["search"]["expanded"]
        and winner["digest"] == digest(routes)
        and winner["vias"] == sum(len(n["vias"]) for n in routes),
        "incorrect ranking or route",
    )
    return dict(
        order=proof["reroute"],
        reverse=winner["reverse"],
        keep=keep,
        **{k: query[k] for k in ("board", "schematic", "bypass", "fixture")},
    )


def inspect(pkg, output, executable, *, execute=False, expected=None):
    p = Path(output)
    engine = sha(executable) if executable is not None else expected
    need(engine and (not execute or executable is not None), "missing engine")
    src, identity = packet(pkg)
    if execute:
        p.mkdir(parents=True)

    def bound(path, v):
        if execute:
            save(path, v)
        need(path.read_bytes() == enc(v) + b"\n", "changed " + path.name)

    job = dict(op="control_header", source=src, detail=True)
    if execute:
        save(p / "search.json", run(job, strict=False, exe=executable))
    report = read(p / "search.json")
    block(
        report,
        dict(adopted=False, measured=False, production=False, qualified=False),
        "premature adoption",
    )
    items = report["candidates"]
    need(report["source_key"] == src["key"] and items, "source identity")
    descriptions = reverse.check(src, items)
    tampering = reverse.controls(src, items)
    trials = [trial for v in items for trial in v["routing"].get("attempts", ())]
    connected = sum(v["routing"]["connected"] is True for v in items)
    need(
        report["search"]
        == dict(
            connected_candidates=connected,
            trials=len(trials),
            reported_expansions=sum(v.get("expanded", 0) for v in trials),
            unmetered=sum("expanded" not in v for v in trials)
            + sum("attempts" not in b["routing"] for b in items),
        )
        and report["ok"] is bool(connected),
        "search totals",
    )
    branches = []
    for i, (item, meta) in enumerate(zip(items, descriptions, strict=True)):
        folder = p / str(i)
        r = item["routing"]
        base = dict(**meta, connected=r["connected"], adopted=False, qualified=False)
        need(
            type(r["connected"]) is bool
            and r["attempts_sha256"]
            == digest({k: r.get(k) for k in ("attempts", "witnesses")}),
            "orientation ledger",
        )
        query = {k: v for k, v in item.items() if k != "routing"}
        query.update(**{k: src[k] for k in ("fixture", "bypass", "supply_audit")})
        if not r["connected"]:
            if "attempts" in r:
                need(replay(src, item, query) is None, "lost viable plan")
            else:
                need(
                    bool(r["error"]) and r["selected"] is None, "unrecorded search loss"
                )
            branches.append(dict(**base, failed=r))
            continue
        plan = replay(src, item, query)
        reply = r["best"]
        a = reply["access"]
        for k, v in (("query", query), ("repair_req", plan), ("repair_res", reply)):
            bound(folder / (k + ".json"), v)
        d = dict(
            ok=a["ok"],
            board=a["board"],
            routes=a["routes"],
            schematic=item["schematic"],
        )
        review = dict(
            op="fabrication_review",
            design=d,
            fixture=a["fixture"],
            repair=False,
            detail=True,
        )
        bound(folder / "cam_request.json", review)
        if execute:
            check = run(
                dict(op="check", board=a["board"], routes=a["routes"]), exe=executable
            )
            save(folder / "check.json", check)
            fresh = run(review, folder / "cam", strict=False, exe=executable)
            save(folder / "cam_output.json", fresh)
            need(fresh["ok"] and fresh["candidate"] == a, "fabrication changed copper")
            files = {
                f.name: f.read_text("utf8")
                for f in (folder / "cam").iterdir()
                if f.is_file()
            }
            save(
                folder / "replay.json",
                run(dict(review, files=files), strict=False, exe=executable),
            )
        checked = fabrication.inspect(
            src, folder / "query.json", folder, folder, mutate=True
        )
        bound(folder / "cam_detail.json", checked)
        retained, ledger = prepare(src, query)
        rejected = retention.rejected(src, query, retained, ledger)
        conditions, demand = conditioned(src, query, a)
        bound(folder / "pressure.json", dict(cases=conditions, assumptions=demand))
        branches.append(
            dict(
                **base,
                selected=r["selected"],
                searches=len(r["attempts"]),
                checks=sha(folder / "cam_detail.json"),
                cam=checked["manifest_sha256"],
                open_review=checked["open_review"],
                pressure=sha(folder / "pressure.json"),
                rejected=rejected,
                contact_evidence=checked["installation"],
                reset_initial_ma=demand["initial_reset_ma"],
                local_pressure_ma=demand["local_ma"],
            )
        )
    need(
        (executable is None or engine == sha(executable))
        and packet(pkg)[1] == identity,
        "design changed during review",
    )
    return dict(
        identity=identity,
        engine=engine,
        search=sha(p / "search.json"),
        controls=tampering,
        branches=branches,
        required=report["requires"],
        adopted=False,
        qualified=False,
        measured=False,
    )
