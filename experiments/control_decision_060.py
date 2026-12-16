"""Compare retained-layout control candidates under their own load ledgers.

A recommendation only prioritizes the next engineering review. Both the
unchanged installed design and the less favorable trials remain auditable.
"""

from common_024 import read, save, sha, run
from candidate_guard_060 import screen
from thermal_corner_053 import bind
from fit_fab_057 import digest
from prune_plane_060 import need
import header_control_060


def choose(branches):
    seen = set()
    queue = []
    skipped = []
    for i, b in enumerate(branches):
        if not b["connected"]:
            skipped.append(dict(index=i, why=["routing"]))
            continue
        token = b["selected"]["digest"]
        need(token not in seen, "duplicate candidate copper")
        seen.add(token)
        reasons = list(b["open_review"])
        if not all(row["ok"] for row in b["pressure_checks"]):
            reasons.append("declared_pressure")
        if b["reset_initial_ma"] is None:
            reasons.append("missing_initial_reset_bound")
        if reasons:
            skipped.append(dict(index=i, why=reasons))
            continue
        # Worst steady pressure, then initial contact current, then work
        # and conductor length. No weights and no assumed installation.
        queue.append(
            (
                max(row["rise_k"] for row in b["pressure_checks"]),
                b["reset_initial_ma"],
                b["selected"]["vias"],
                b["selected"]["length_um"],
                token,
                i,
            )
        )
    queue.sort()
    return dict(
        preferred=queue[0][-1] if queue else None,
        order=[v[-1] for v in queue],
        held=skipped,
        scope="Further review only, no substitution or acceptance credit. Rank by peak static rise, reset current, via count and conductor length.",
    )


def screening(pkg, folder, exe, *, execute=False, expected=None):
    directory = folder / "branches"
    report = header_control_060.inspect(
        pkg, directory, exe, execute=execute, expected=expected
    )
    header = directory / "summary.json"
    if execute:
        save(header, report)
    need(read(header) == report, "inconsistent layout or CAM evidence")
    output = []
    for i, item in enumerate(report["branches"]):
        if not item["connected"]:
            output.append(item)
            continue
        trial = directory / str(i)
        access = read(trial / "repair_res.json")["access"]
        need(
            digest(access["routes"]) == item["selected"]["digest"],
            "pressure input on stale route",
        )
        jobs = read(trial / "pressure.json")["cases"]
        need(
            jobs and len(jobs) == len({j["id"] for j in jobs}), "invalid pressure cases"
        )
        rows = []
        for k, job in enumerate(jobs):
            name = job["id"]
            leaf = folder / "screens" / str(i) / str(k)
            q = bind(
                dict(
                    op="rail_audit",
                    board=access["board"],
                    routes=access["routes"],
                    conditions=job["conditions"],
                    detail=True,
                )
            )
            if execute:
                save(leaf / "request.json", q)
                save(leaf / "answer.json", run(q, strict=False, exe=exe))
            rows.append(dict(case=name, **screen(leaf, q, access["key"])))
        output.append(dict(**item, pressure_checks=rows))
    need(
        (sha(exe) if exe is not None else expected) == report["engine"],
        "pressure executable changed",
    )
    decision = choose(output)
    return dict(
        engine=report["engine"],
        parent=report["identity"],
        header=sha(header),
        decision=decision,
        branches=output,
        requires=report["required"],
        scope="Each pressure belongs to its own copper. Boundary sensitivity and feedback loads reported separately.",
    )


def controls(screen):
    from copy import deepcopy

    rows = screen["branches"]
    ref = screen["decision"]
    need(choose(rows) == ref, "decision replay")
    edits = []
    for i in ref["order"]:
        for cause in ("reset", "copper", "heat"):
            altered = deepcopy(rows)
            item = altered[i]
            if cause == "reset":
                item["reset_initial_ma"] = None
            elif cause == "copper":
                item["open_review"].append("replay disagreement")
            else:
                item["pressure_checks"][-1]["ok"] = False
            need(i not in choose(altered)["order"], "rejection ignored")
            edits.append(dict(index=i, failure=cause))
    need(choose(rows) == ref, "mutation escaped")
    return edits
