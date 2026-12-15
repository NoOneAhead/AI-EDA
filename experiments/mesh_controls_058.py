"""Adversarial checks on same-copper thermal archives and endpoint labels."""

from copy import deepcopy
from bank_pressure.selection import identity
from supply_trials_056 import need
import bank_heat_057 as heat
import mesh_heat_058 as mesh


def verify(pkg, trials, summary, generated, archive):
    src, obj, book = heat.inputs(pkg, trials)
    rejected = []

    def must_reject(name, call, *args):
        try:
            call(*args)
        except (ValueError, KeyError):
            rejected.append(name)
        else:
            raise ValueError("admitted " + name)

    first = next(r for r in generated if r[0] == "full")
    _, i, _, _, m, q = first
    answer = archive["responses"]["full"][0]["answer"]
    for name, values in (
        ("engine", dict(archive, engine="")),
        ("parent", dict(archive, archive="")),
        (
            "transport",
            dict(
                archive,
                responses=dict(
                    archive["responses"], local=archive["responses"]["local"][:-1]
                ),
            ),
        ),
        (
            "reordered",
            dict(
                archive,
                responses=dict(
                    archive["responses"],
                    full=list(reversed(archive["responses"]["full"])),
                ),
            ),
        ),
    ):
        must_reject(name, mesh.review, pkg, trials, summary, generated, values)
    for name, update in (
        ("promotion", dict(qualified=True)),
        ("cross_model", dict(heat_model="land")),
        ("wrong_board", dict(board="")),
        ("hotspot", dict(hotspot=[[0, 0], 1, answer["hotspot"][2]])),
        ("balance", dict(balance_w=0.2)),
        ("condition", dict(basis="")),
        ("peak", dict(max_rise_k=answer["max_rise_k"] + 0.2)),
        ("false_ok", dict(ok=not answer["ok"])),
        ("false_converged", dict(converged=not answer["converged"])),
        ("unbound_mesh", dict(mesh_qualified=True)),
        ("nodes", dict(thermal=dict(answer["thermal"], nodes=3))),
    ):
        must_reject(
            name,
            mesh.point,
            src,
            obj["alternatives"][i],
            book,
            m,
            q,
            dict(answer, **update),
        )
    pair = archive["responses"]["local"][:2]
    row = [x for x in generated if x[0] == "local"][:2]
    need(row[0][3][2] == "refined" and row[1][3][2] == "flux", "test pilot")
    other = deepcopy(pair[0]["answer"])
    other["max_rise_k"] += 0.1
    need(identity(other) != identity(pair[0]["answer"]), "stale control")
    q0 = row[0][-1]
    _, i, _, _, m, q = row[1]
    args = (src, obj["alternatives"][i], book, m, q, pair[1]["answer"])
    must_reject("missing_pilot", mesh.point, *args)
    must_reject("wrong_pilot", mesh.point, *args, (q0, other))
    return rejected
