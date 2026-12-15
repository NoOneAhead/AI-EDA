"""Recompute secondary power-branch comparisons from a signed compact response set.

The primary project has its own independent native DRC, CAM, terminal and cold
checks. This secondary experiment never returns an acceptance state.
"""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from common_024 import enc, save, sha
from thermal_gate_055 import read, need
from bank_pressure.selection import identity
import bank_heat_057 as heat
import bank_spread_057 as spread
import bank_outlet_057 as outlet
from bank_shape_controls_057 import controls
from header_bank_057 import audit

PITCHES = (500, 250)
STAGES = ("reference", "spread", "outlet")


def inputs(pkg, trials, engine, results):
    need(len(results) == len(PITCHES) * len(STAGES), "missing or extra stage")
    need(len(engine) == 64 and all(k in "0123456789abcdef" for k in engine), "engine")
    branches = {}
    for (pitch, stage), folder in zip(
        ((p, k) for p in PITCHES for k in STAGES), results, strict=True
    ):
        reference = branches.setdefault(str(pitch), {})
        rows = []
        cases = {f"case-{k}" for k in range(64)}
        need({k.name for k in folder.glob("case-*")} == cases, "unexpected count")
        for i in range(64):
            path = folder / f"case-{i}"
            question = read(path / "request.json")
            answer = read(path / "answer.json")
            need(
                question["op"] == "rail_audit"
                and question["conditions"]["pitch_um"] == pitch
                and question["conditions"]["basis"] == answer["basis"],
                "request binding",
            )
            rows.append(dict(request=identity(question), answer=answer))
        reference[stage] = rows
    return dict(
        schema="BranchComparison/1",
        engine=engine,
        source=sha(pkg / "source.json"),
        trials=identity(read(trials)),
        responses=branches,
    )


def reconstruct(pkg, trials, data):
    src, obj, book = heat.inputs(pkg, trials)
    need(
        data["schema"] == "BranchComparison/1"
        and data["source"] == sha(pkg / "source.json")
        and data["trials"] == identity(obj),
        "stale branch table",
    )
    need(set(data["responses"]) == set(map(str, PITCHES)), "pitch coverage")
    rows = []
    guards = {}
    by_copper = {}
    for pitch in PITCHES:
        profile = {"pitch": pitch}
        records = data["responses"][str(pitch)]
        need(set(records) == set(STAGES), "stage coverage")
        with TemporaryDirectory() as path:
            ref = Path(path) / "reference"
            for stage in STAGES:
                folder = Path(path) / stage
                need(len(records[stage]) == 64, "endpoint coverage")
                for i, r in enumerate(records[stage]):
                    save(folder / f"case-{i}/answer.json", r["answer"])
                if stage == "reference":
                    originals = heat.review(
                        pkg, trials, ref, data["engine"], profile=profile, compact=True
                    )
                    summary = originals["layouts"]
                    for j, (_, _, q) in enumerate(
                        heat.generate(src, obj, book, heat.DEFAULT | profile)
                    ):
                        need(
                            identity(q) == records[stage][j]["request"],
                            "reference request",
                        )
                    guards[str(pitch)] = controls(pkg, trials, ref, profile)
                    need(len(guards[str(pitch)]["rejected"]) == 24, "shape checks")
                    for i, s in enumerate(summary):
                        rows.append(
                            dict(
                                pitch=pitch,
                                stage=stage,
                                index=i,
                                trial=s["trial"],
                                routes=s["routes_sha256"],
                                metrics=s["summary"],
                            )
                        )
                    continue
                if stage == "spread":
                    search = spread.propose(src, obj, book, ref, profile)
                    shifted = spread.shifted
                else:
                    search = (v[3:] for v in outlet.generate(pkg, trials, ref, profile))
                    shifted = outlet.shifted
                seen = set()
                for idx, d, routes, work, prior in search:
                    need(
                        idx not in seen
                        and d["trial"] == summary[idx]["trial"]
                        and not d["adopted"]
                        and d["prior"] == summary[idx]["routes_sha256"]
                        and d["candidate"] == identity(routes),
                        "mixed candidates",
                    )
                    seen.add(idx)
                    # Every changed geometry receives a fresh projection from the
                    # actual primitives, never an inherited pass from the baseline.
                    key = d["candidate"]
                    need(
                        not d["preflight"]["open_review"] and d["links"]["within"],
                        "projection",
                    )
                    if key in by_copper:
                        need(
                            by_copper[key]["trial"] == d["trial"],
                            "cross-trial identity",
                        )
                    else:
                        by_copper[key] = dict(
                            trial=d["trial"],
                            edits=d["edits"],
                            outlet=d.get("outlet"),
                            skipped=d.get("skipped", []),
                            preflight=d["preflight"],
                            links=d["links"],
                        )
                    res = []
                    need(len(work) == len(prior) == 16, "independent endpoints")
                    for j, (m, z) in enumerate(work):
                        meta, q = shifted(m, z, d, routes)
                        entry = records[stage][idx * 16 + j]
                        need(
                            identity(q) == entry["request"],
                            "stale width or via request",
                        )
                        v = heat.validate(
                            src,
                            obj["alternatives"][idx],
                            book,
                            meta,
                            q,
                            entry["answer"],
                        )
                        res.append(v)
                    rows.append(
                        dict(
                            pitch=pitch,
                            stage=stage,
                            index=idx,
                            trial=d["trial"],
                            routes=key,
                            metrics=heat.summary(res),
                        )
                    )
                need(seen == set(range(len(summary))), "partial search")
    return dict(
        engine=data["engine"],
        source=data["source"],
        trials=data["trials"],
        rows=rows,
        plans=by_copper,
        controls=guards,
        header=audit(pkg / "source.json", Path("examples/acceptance/public.json")),
        qualified=False,
        adopted=False,
        hardware=None,
        production=None,
        scope="Secondary conditional pressure only. Same EP heat assumption at both pitches. No reuse of old electrical cut proofs, CAM or PI approval.",
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    for name in ("package", "trials", "archive", "summary"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--engine")
    cli.add_argument("--collect", nargs=6, type=Path)
    cli.add_argument("--sha256")
    opts = cli.parse_args()
    if opts.collect:
        need(
            opts.engine and not opts.archive.exists() and not opts.summary.exists(),
            "new collection",
        )
        replies = inputs(opts.package, opts.trials, opts.engine, opts.collect)
        result = reconstruct(opts.package, opts.trials, replies)
        save(opts.archive, replies)
        save(opts.summary, result)
    else:
        need(sha(opts.archive) == opts.sha256, "response archive digest")
        result = reconstruct(opts.package, opts.trials, read(opts.archive))
        need(json.loads(enc(result)) == read(opts.summary), "secondary replay drift")
    print(sha(opts.archive), sha(opts.summary), len(result["rows"]))
