"""Prepare and replay guarded wetting candidates with the same signed electrical loads."""

import bank_gradient_058 as grad
import wet_guard_058 as wet
from common_024 import save
from supply_trials_056 import need
from bank_pressure.selection import identity
from thermal_corner_053 import bind
from thermal_gate_055 import read


def change(q, routes, receipt):
    need(
        identity(q["routes"]) == receipt["from_routes"]
        and identity(routes) == receipt["proposed"],
        "wet route binding",
    )
    basis = (
        q["conditions"]["basis"].split(" | request-sha256=")[0]
        + " Preserve nominal SMD mask opening copper; prior "
        + receipt["from_routes"]
        + "."
    )
    return bind(dict(q, routes=routes, conditions=dict(q["conditions"], basis=basis)))


def emit(trials, original, wet_folder, audited):
    """Consume signed and already replayed inputs, never a mutable cached status."""
    t = read(trials)
    for j, (x, r) in enumerate(zip(t["alternatives"], t["layout"], strict=True)):
        a = r["repair"]["access"]
        m = read(wet_folder / f"review{j}.json")
        paths = read(wet_folder / f"routes{j}.json")
        baseline = read(original / f"layout-{j}.json")
        proof = audited[j]
        need(
            proof["route"] == m["from_routes"] == baseline["route_sha256"]
            and proof["board"] == a["key"]
            and identity(x) == r["trial"] == baseline["trial"]
            and identity(a["routes"]) == m["initial"],
            "thermal parent",
        )
        plan = read(original / "500" / f"case-{16 * j}" / "request.json")["routes"]
        need(wet.split(a, x, plan)[0] == paths, "guarded copper")
        for pitch in grad.PITCH:
            for i, prev in enumerate(proof["grids"][str(pitch)]["rows"]):
                key = f"case-{16 * j + i}"
                q = read(original / str(pitch) / key / "request.json")
                need(
                    q["board"] == a["board"]
                    and identity(q) == prev["request"]
                    and i == prev["index"],
                    "prior solve",
                )
                save(
                    wet_folder / str(pitch) / key / "request.json", change(q, paths, m)
                )


def review(pkg, trials, refs, after, arms, wet_paths):
    result = []
    for src, t, book, record, _, prepared in grad.cases(pkg, trials, refs, after):
        j = record["index"]
        a = read(trials)["layout"][j]["repair"]["access"]
        routes, receipt = wet.verify(a, t, prepared[500, 0][1]["routes"])
        mesh = {}
        for pitch in grad.PITCH:
            rows = []
            for i in range(16):
                meta, q = prepared[pitch, i]
                old = grad.exact(arms[pitch], j, i, meta, q, src, t, book)
                modified = change(q, routes, receipt)
                info = dict(meta, route=receipt["proposed"])
                answer = grad.exact(
                    wet_paths[pitch], j, i, info, modified, src, t, book
                )
                answer["delta_k"] = answer["rise_k"] - old["rise_k"]
                answer["delta_w"] = answer["copper_w"] - old["copper_w"]
                rows.append(answer)
            mesh[pitch] = dict(summary=grad.base.summary(rows), rows=rows)
        result.append(dict(layout=j, receipt=receipt, grids=mesh))
    need(
        all(
            {p.name for p in f.glob("case-*")} == {f"case-{i}" for i in range(64)}
            for f in wet_paths.values()
        ),
        "case inventory",
    )
    return result
