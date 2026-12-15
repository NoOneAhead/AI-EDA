"""Bind 384 new responses to the preceding 384 without duplicating full boards."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from bank_pressure.selection import identity
from common_024 import save, sha, enc
from thermal_gate_055 import read
from supply_trials_056 import need
import bank_heat_057 as base
import branch_replay_057 as legacy
import side_trials_058 as stages

PITCHES = legacy.PITCHES
NEW = ("arms", "guarded", "side")
SCHEMA = "WindowThermal/1"
WITNESS = "Pressure only. No stage is adopted. Register assumptions, actual package sharing, auxiliary current, mesh error and hardware remain unverified. Cut data must be checked separately on the identical routes."


def basis(pkg, trials, previous):
    need(
        previous["schema"] == "BranchComparison/1"
        and previous["source"] == sha(pkg / "source.json")
        and previous["trials"] == identity(read(trials)),
        "old source or search",
    )
    token = previous["engine"]
    need(
        len(token) == 64 and all(k in "0123456789abcdef" for k in token), "engine token"
    )
    return dict(
        schema=SCHEMA,
        source=previous["source"],
        trials=previous["trials"],
        engine=token,
        parent=identity(previous),
    )


def inputs(pkg, trials, previous, engine, results):
    need(
        engine == previous["engine"] and len(results) == len(PITCHES) * len(NEW),
        "solver or stage count",
    )
    header = basis(pkg, trials, previous)
    table = {}
    for (pitch, label), root in zip(
        ((p, n) for p in PITCHES for n in NEW), results, strict=True
    ):
        need(
            {v.name for v in root.glob("case-*")} == {f"case-{i}" for i in range(64)},
            "case denominator",
        )
        rows = []
        for i in range(64):
            path = root / f"case-{i}"
            q = read(path / "request.json")
            answer = read(path / "answer.json")
            need(
                q["op"] == "rail_audit"
                and q["conditions"]["pitch_um"] == pitch
                and q["conditions"]["basis"] == answer["basis"],
                "transport",
            )
            rows.append(dict(request=identity(q), answer=answer))
        table.setdefault(str(pitch), {})[label] = rows
    return dict(header, responses=table)


def check_table(table, stages):
    need(set(table) == set(map(str, PITCHES)), "missing pitch")
    for records in table.values():
        need(set(records) == set(stages), "missing thermal stage")
        for rows in records.values():
            need(
                len(rows) == 64
                and all(set(row) == {"request", "answer"} for row in rows),
                "response count",
            )
            need(
                len({row["request"] for row in rows}) == 64
                and all(
                    len(row["request"]) == 64
                    and all(c in "0123456789abcdef" for c in row["request"])
                    for row in rows
                ),
                "repeated or invalid signatures",
            )


def unpack(root, table):
    paths = {}
    for tag, records in table.items():
        for label, items in records.items():
            folder = root / tag / label
            for i, entry in enumerate(items):
                path = folder / f"case-{i}"
                save(path / "answer.json", entry["answer"])
                (path / "request.sha256").write_text(entry["request"], encoding="ascii")
            paths.setdefault(label, {})[int(tag)] = folder
    return paths


def compact_result(r):
    index = r["layout"]
    a = r["arms"]
    w = r["guarded"]["receipt"]
    s = r["certificate"]
    need(
        a["index"] == index
        and a["route_sha256"] == w["from_routes"]
        and w["proposed"] == s["held"]
        and a["base_route_sha256"] == a["incumbents"][a["selected"]],
        "geometry chain",
    )
    for geom in (a["geometry"], w["precheck"], s["precheck"]):
        need(not geom["open_review"], "geometry issue")
    need(
        all(
            item["links"]["within"] and not item["qualified"] and not item["adopted"]
            for item in (a, w, s)
        ),
        "unsupported adoption",
    )
    metrics = {}
    for pitch in PITCHES:
        before = r["guarded"]["grids"][str(pitch)]
        recent = r["grids"][pitch]
        metrics[str(pitch)] = dict(
            arms=r["arm_metrics"][pitch],
            guarded=before["summary"],
            side=recent["summary"],
            collar_delta_k=[
                min(z["delta_k"] for z in before["rows"]),
                max(z["delta_k"] for z in before["rows"]),
            ],
            side_delta_k=[
                min(z["delta_k"] for z in recent["rows"]),
                max(z["delta_k"] for z in recent["rows"]),
            ],
        )
    return dict(
        index=index,
        board=a["board"],
        trial=a["trial"],
        prior=a["incumbents"],
        choice=a["selected"],
        routes=dict(arms=a["route_sha256"], guarded=w["proposed"], side=s["candidate"]),
        branches=a["choices"],
        segments=w["segments"],
        outlet=s["path"],
        window_before=w["widened_windows"],
        window_after=w["guarded_windows"],
        new_windows=s["guard"]["changes"],
        exposed=s["guard"]["exposed"],
        geometry_digests=[
            identity(v) for v in (a["geometry"], w["precheck"], s["precheck"])
        ],
        metrics=metrics,
        cut="REPLAY_REQUIRED",
        qualified=False,
    )


def reconstruct(
    pkg, trials, previous, data, checks=None, *, scratch=None, observe=None
):
    """No thermal solver. Optional checks is an independent geometry replay callback."""
    header = basis(pkg, trials, previous)
    need(
        {k: v for k, v in data.items() if k != "responses"} == header, "archive binding"
    )
    src, obj, book = base.inputs(pkg, trials)
    check_table(previous["responses"], legacy.STAGES)
    check_table(data["responses"], NEW)
    for pitch in PITCHES:
        refs = previous["responses"][str(pitch)]["reference"]
        for i, m, q in base.generate(src, obj, book, dict(pitch=pitch)):
            need(identity(q) == refs[i]["request"], "old request")
    with TemporaryDirectory(dir=scratch) as temp:
        root = Path(temp)
        prior = unpack(root, previous["responses"])
        added = unpack(root, data["responses"])
        ref = prior.pop("reference")
        result = stages.review(
            pkg,
            trials,
            ref,
            prior,
            added["arms"],
            added["guarded"],
            added["side"],
            checks,
            observe=observe,
        )
        rows = [compact_result(r) for r in result]
    need([r["index"] for r in rows] == list(range(4)), "layout coverage")
    return dict(
        header,
        archive=identity(data),
        rows=rows,
        prior_responses=384,
        current_responses=384,
        qualified=False,
        measured=False,
        adopted=False,
        mesh_qualified=False,
        native_geometry_replayed=checks is not None,
        scope=WITNESS,
    )


def cut_binding(report, cuts, solver):
    """Cross-link independent topology records only. Do not certify a supplied cut."""
    need(
        set(cuts) == set(NEW)
        and len(solver) == 64
        and all(c in "0123456789abcdef" for c in solver),
        "cut inventory",
    )
    output = []
    for stage, items in cuts.items():
        need(
            len(items) == 8
            and {(r["index"], r["cut"]["pitch_um"]) for r in items}
            == {(j, p) for j in range(4) for p in (500, 400)},
            "cut denominator",
        )
        for row in items:
            i = row["index"]
            target = report["rows"][i]
            data = row["cut"]
            need(
                row["shape"]
                == {"arms": "dual", "guarded": "wet", "side": "side"}[stage]
                and row["route"] == target["routes"][stage]
                and row["solver"] == solver,
                "stale cut geometry",
            )
            need(
                data["proved"] is True
                and len(data["contacts"]) == 2
                and len({c["source"] for c in data["contacts"]}) == 2
                and all(
                    c["proved"] is True and not c["reachable_after_cut"]
                    for c in data["contacts"]
                ),
                "contact separation",
            )
            output.append(
                dict(
                    index=i,
                    stage=stage,
                    route=row["route"],
                    pitch=data["pitch_um"],
                    record=identity(row),
                )
            )
    return dict(cases=output, alignment_only=True, qualified=False)


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    for k in ("package", "trials", "previous", "archive", "summary"):
        p.add_argument(k, type=Path)
    p.add_argument("--collect", nargs=6, type=Path)
    p.add_argument("--engine")
    p.add_argument("--sha256")
    p.add_argument("--scratch", type=Path)
    args = p.parse_args()
    old = read(args.previous)
    if args.collect:
        need(not args.archive.exists() and not args.summary.exists(), "new output path")
        data = inputs(args.package, args.trials, old, args.engine, args.collect)
    else:
        need(sha(args.archive) == args.sha256, "archive digest")
        data = read(args.archive)
    summary = reconstruct(args.package, args.trials, old, data, scratch=args.scratch)
    if args.collect:
        save(args.archive, data)
        save(args.summary, summary)
    else:
        need(json.loads(enc(summary)) == read(args.summary), "thermal replay drift")
    print(sha(args.archive), sha(args.summary))
