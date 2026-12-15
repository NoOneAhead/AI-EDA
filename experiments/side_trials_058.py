"""Cold readback of signed same-layout side-via thermal experiments."""

from bank_pressure.selection import identity
from thermal_corner_053 import bind
from thermal_gate_055 import read
from supply_trials_056 import need
from common_024 import save
import bank_gradient_058 as grad
import bank_sidebar_058 as side
import wet_trials_058 as neck
import wet_guard_058 as wet


def change(q, routes, certificate):
    need(
        identity(q["routes"]) == certificate["held"]
        and identity(routes) == certificate["candidate"],
        "side branch identity",
    )
    need(
        certificate["qualified"] is False
        and certificate["adopted"] is False
        and certificate["thermal"] == "REPLAY_REQUIRED"
        and certificate["cut"] == "REPLAY_REQUIRED",
        "candidate promotion",
    )
    prior = q["conditions"]["basis"].split(" | request-sha256=")[0]
    need(
        bind(dict(q, conditions=dict(q["conditions"], basis=prior))) == q,
        "unsigned prior",
    )
    amended = prior + " Supported side outlet only, prior " + certificate["held"] + "."
    return bind(dict(q, routes=routes, conditions=dict(q["conditions"], basis=amended)))


def emit(trials, wet_dir, side_dir, audited):
    obj = read(trials)
    need(len(audited) == 4, "layout denominator")
    for j, (r, t, prior) in enumerate(
        zip(obj["layout"], obj["alternatives"], audited, strict=True)
    ):
        a = r["repair"]["access"]
        original = read(wet_dir / f"routes{j}.json")
        report = read(wet_dir / f"review{j}.json")
        routes = read(side_dir / f"routes{j}.json")
        cert = read(side_dir / f"review{j}.json")
        need(
            prior["layout"] == j
            and identity(t) == r["trial"]
            and report["initial"] == identity(a["routes"]),
            "same revision",
        )
        generated, claim = side.revise(dict(a, routes=original), t, report, prior)
        need(
            generated == routes
            and claim["path"] == cert["path"]
            and claim["votes"] == cert["votes"],
            "side reconstruction",
        )
        for pitch in grad.PITCH:
            previous = prior["grids"][str(pitch)]["rows"]
            need(len(previous) == 16, "corner denominator")
            for i, row in enumerate(previous):
                index = f"case-{16 * j + i}"
                q = read(wet_dir / str(pitch) / index / "request.json")
                need(
                    row["index"] == i
                    and row["request"] == identity(q)
                    and q["board"] == a["board"],
                    "parent proof",
                )
                save(
                    side_dir / str(pitch) / index / "request.json",
                    change(q, routes, cert),
                )


def review(
    pkg, trials, refs, after, arms, guarded, candidates, checks=None, *, observe=None
):
    result = []
    obj = read(trials)
    for src, t, book, report, primary, prepared in grad.cases(
        pkg, trials, refs, after, checks
    ):
        j = report["index"]
        a = obj["layout"][j]["repair"]["access"]
        prev, rec = wet.verify(a, t, prepared[500, 0][1]["routes"], checks)
        proof = dict(layout=j, receipt=rec, grids={})
        neck_inputs = {}
        arm_metrics = {}
        arm_rows = {}
        for pitch in grad.PITCH:
            rows = []
            raw = []
            for i in range(16):
                m, z = prepared[pitch, i]
                old = grad.exact(arms[pitch], j, i, m, z, src, t, book)
                raw.append(old)
                middle = neck.change(z, prev, rec)
                mid_meta = dict(m, route=rec["proposed"])
                row = grad.exact(guarded[pitch], j, i, mid_meta, middle, src, t, book)
                row["delta_k"] = row["rise_k"] - old["rise_k"]
                rows.append(row)
                neck_inputs[pitch, i] = mid_meta, middle
            arm_metrics[pitch] = grad.base.summary(raw)
            arm_rows[pitch] = raw
            proof["grids"][str(pitch)] = dict(
                summary=grad.base.summary(rows), rows=rows
            )
        routes, cert = side.revise(dict(a, routes=prev), t, rec, proof, checks)
        outcome = {}
        for pitch in grad.PITCH:
            rows = []
            for i in range(16):
                m, z = neck_inputs[pitch, i]
                q = change(z, routes, cert)
                row = grad.exact(
                    candidates[pitch],
                    j,
                    i,
                    dict(m, route=cert["candidate"]),
                    q,
                    src,
                    t,
                    book,
                )
                ref = proof["grids"][str(pitch)]["rows"][i]
                row.update(
                    delta_k=row["rise_k"] - ref["rise_k"],
                    delta_w=row["copper_w"] - ref["copper_w"],
                    delta_mv=row["worst_load"]["margin_mv"]
                    - ref["worst_load"]["margin_mv"],
                )
                rows.append(row)
            outcome[pitch] = dict(summary=grad.base.summary(rows), rows=rows)
        if observe is not None:
            observe(
                a,
                t,
                report,
                primary,
                prepared[500, 0][1]["routes"],
                arm_rows,
                prev,
                proof,
                routes,
                cert,
            )
        result.append(
            dict(
                layout=j,
                certificate=cert,
                grids=outcome,
                arms=report,
                arm_metrics=arm_metrics,
                guarded=proof,
            )
        )
    need(
        len(result) == 4
        and set(candidates) == set(grad.PITCH)
        and all(
            {p.name for p in d.glob("case-*")} == {f"case-{i}" for i in range(64)}
            for d in candidates.values()
        ),
        "result inventory",
    )
    return result
