"""Mutations for the side outlet. Require an unchanged baseline or a specific diagnostic."""

from copy import deepcopy
from bank_pressure.selection import identity


def verify(exe, q, answer, direct):
    from native_heat_058 import invoke

    trials = []

    def test(name, x, *, status=None, reason=None, expected=None):
        record = dict(name=name, request=identity(x), ok=False)
        try:
            ans = invoke(exe, x)
            record.update(status=ans.get("status"), answer=identity(ans))
            if status is not None:
                record["ok"] = (
                    ans.get("status") == status
                    and ans.get("routes") == x["routes"]
                    and all(
                        ans.get(k) is False
                        for k in ("ok", "changed", "adopted", "qualified")
                    )
                    and ans["proposed"] == ans["initial"] == identity(x["routes"])
                    and ans["search"]["checked"] <= x["budget"]["checks"]
                )
                record["excluded"] = ans["search"]["excluded"]
                if expected is not None:
                    rejected = ans["search"]["rejected"]
                    record["rejected"] = rejected
                    record["ok"] &= (
                        record["excluded"].get(expected) == 1
                        and len(rejected) == 1
                        and "E_HDI spacing" in rejected[0]["reason"]
                    )
        except ValueError as exc:
            record["error"] = str(exc)[:280]
            record["ok"] = reason is not None and reason in str(exc)
        trials.append(record)

    for item in ("steps", "arms", "checks"):
        test(
            "budget_" + item,
            dict(q, budget=dict(q["budget"], **{item: 0})),
            status="budget_exhausted",
        )
    for field in ("layer", "pitch_um"):
        test(
            "bad_" + field,
            dict(q, hotspots=[dict(q["hotspots"][0], **{field: 0})]),
            reason="hotspot location",
        )
    test(
        "remote_heat",
        dict(q, hotspots=[dict(q["hotspots"][0], at=[0, 0])]),
        reason="overlap rectangular source",
    )
    test("no_heat", dict(q, hotspots=[]), reason="hotspot sample count")
    test("unknown_end", dict(q, fixed=["__unbound__"]), reason="fixed terminal")
    test("extra_key", dict(q, proposed=answer["routes"]), reason="unknown field")
    test(
        "over_cap",
        dict(q, budget=dict(q["budget"], checks=65)),
        reason="branch budget cap",
    )
    test(
        "duplicate_bypass",
        dict(q, bypass=q["bypass"] + [q["bypass"][0]]),
        reason="bypass declarations",
    )
    test(
        "short_path",
        dict(q, bypass=[[a, b, d, 1] for a, b, d, _ in q["bypass"]]),
        reason="top bypass path",
    )
    no = "no_feasible_branch"
    test("fixed", dict(q, fixed=q["fixed"] + [answer["actions"]["source"]]), status=no)
    test(
        "wrong_spine",
        dict(q, process=dict(q["process"], width_um=q["process"]["width_um"] + 2)),
        status=no,
    )
    test(
        "no_drill_window",
        dict(q, process=dict(q["process"], via_mask_um=3000)),
        status=no,
    )
    test(
        "via_below_shift",
        dict(
            q, process=dict(q["process"], via_mask_um=q["process"]["mask_shift_um"] - 1)
        ),
        reason="branch process",
    )
    locked = deepcopy(q)
    locked["board"]["locked"].append(answer["actions"]["net"])
    test("locked", locked, status=no)
    test(
        "joint_without_checks",
        dict(direct, budget=dict(direct["budget"], checks=0)),
        status="budget_exhausted",
    )
    test(
        "joint_after_first_conflict",
        dict(direct, budget=dict(direct["budget"], checks=1)),
        status="budget_exhausted",
        expected="verification",
    )
    # Place an exclusion entirely between old and proposed outside edges.
    # A valid original run must remain available after either kind of rejection.
    geom = answer["actions"]
    [arm] = [x for x in geom["spines"] if x["index"] == geom["index"]]
    axis = 0 if arm["points"][1][0] == arm["points"][2][0] else 1
    center = geom["center"].copy()
    center[axis] += (arm["old_um"] + arm["width_um"]) // 4
    side = 2 * max(1, (arm["width_um"] - arm["old_um"]) // 30)
    obstacle = deepcopy(direct)
    obstacle["board"]["rules"]["exclusion"].append([1, center, [side, side]])
    test(
        "blocked_collar",
        dict(obstacle, mode="collar"),
        status=no,
        expected="verification",
    )
    test("blocked_intermediate", obstacle, status=no, expected="collar_replay")
    return trials
