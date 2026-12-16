"""Independent candidate pressure queries. All use the rebuilt branch terminals."""

from common_024 import read, run, save, sha, enc
from fit_fab_057 import digest
from thermal_gate_055 import need
import supply_review_052 as primal


def requests(folder, scheme):
    for i, b in enumerate(scheme["branches"]):
        if not b["connected"]:
            continue
        root = folder / "branches" / str(i)
        answer = read(root / "repair_res.json")["access"]
        stresses = read(root / "pressure.json")
        common = dict(board=answer["board"], routes=answer["routes"], detail=True)
        need(
            stresses["assumptions"]["routes"]
            == digest(answer["routes"])
            == b["selected"]["digest"]
            and b["pressure"] == sha(root / "pressure.json")
            and digest(answer["board"]) == b["board_sha256"],
            "different pressure subject",
        )
        domains = stresses["assumptions"]["stress_domains"]
        for pitch in (500, 400):
            yield (
                f"{i}-{pitch}",
                answer["key"],
                dict(
                    op="rail_envelope",
                    **common,
                    domains=domains,
                    copper_c=75.0,
                    max_drop_fraction=0.015,
                    pitch_um=pitch,
                    plane_refinement=4,
                    polar_sheet=True,
                    matrices=True,
                ),
            )
        worst = max(
            (c["conditions"] for c in stresses["cases"]),
            key=lambda z: sum(z["watts"].values()),
        )
        for mode in ("slices", "wall", "rebuild"):
            for h in (6, 7):
                c = dict(
                    worst,
                    heat_model="slices" if mode == "slices" else "refined",
                    pitch_um=200,
                    h_w_m2k=h,
                    plane_refinement=1,
                )
                q = dict(op="rail_audit", **common, conditions=c)
                if mode != "slices":
                    c.update(face_copper=True, wall_anchor=True)
                    if mode == "rebuild":
                        c.update(channel_parents=1, rebuild_channels=True)
                    c["basis"] += " | request-sha256=" + digest(q)
                yield f"{i}-{mode}-{h}", answer["key"], q


def solve(folder, scheme, exe):
    need(sha(exe) == scheme["engine"], "wrong candidate generation")
    for label, _, q in requests(folder, scheme):
        p = folder / "sensitivity" / label
        need(not p.exists(), "new directory required")
        save(p / "request.json", q)
        v = run(q, strict=False, exe=exe)
        save(p / "answer.json", v)
        print(
            label,
            v.get("status"),
            v.get("min_margin_mv", v.get("thermal_margin_k")),
            flush=True,
        )


def verify_heat(q, v, key, prior):
    from bank_heat_057 import check_iterations
    from thermal_gate_055 import sample, number
    from feedback_power_060 import ports, near

    c = q["conditions"]
    need(
        v["board"] == key
        and v["basis"] == c["basis"]
        and v["qualified"] is False
        and v["measured"] is False
        and v["converged"] is True,
        "thermal subject",
    )
    cell = None
    rebuild = c.get("rebuild_channels", False)
    if c["heat_model"] == "refined":
        cell = v["refined"]["hotspot_region_um"]
        need(
            ("face_copper" in v["refined"]) is c.get("face_copper", False)
            and v["thermal"]["nodes"] == v["refined"]["cells"]
            and v["refined"]["coarse_pitch_um"] == c["pitch_um"]
            and abs(number(v["refined"]["heat_mapping_error_w"])) < 1.0e-7,
            "missing fine thermal cells",
        )
    if rebuild:
        data = v["channel_refinement"]
        need(
            data["baseline"]["max_rise_k"] == prior["max_rise_k"]
            and data["baseline"]["hotspot"] == prior["hotspot"],
            "wrong base sample",
        )
        if data["applied"] is False:

            def common(a):
                return {
                    k: x
                    for k, x in a.items()
                    if k not in ("basis", "status", "ok", "channel_refinement")
                }

            need(
                v["ok"] is False
                and v["status"] == "refinement_unavailable"
                and enc(common(v)) == enc(common(prior)),
                "unverified or inconsistent fallback",
            )
            return dict(status="refinement_unavailable", margin_k=None, ok=False)
    row = sample(q["board"], key, c, v, subcell=cell)
    check_iterations(q["board"], c, v)
    ports(q, v, [x["amps"] for x in c["loads"]])
    state = v["iteration_log"][-1]
    need(
        number(v["thermal"]["residual_inf"]) <= 1.0e-9
        and state["change_k"] < 0.01
        and state["change_a"] is not None
        and state["change_a"] < 1.0e-6,
        "unsolved pressure",
    )
    near(state["rise_k"], v["max_rise_k"], "logged peak")
    near(state["heat_error_w"], v["balance_w"], "logged balance")
    near(c["ambient_c"] + v["max_rise_k"], v["hotspot"][2], "hotspot temperature")
    return dict(status=v["status"], ok=v["ok"], **row)


def validate(folder, scheme, *, locations=None):
    return validate_requests(folder, requests(folder, scheme), locations=locations)


def validate_requests(folder, queries, *, locations=None):
    rows = []
    prior = {}
    for label, key, q in queries:
        path = (
            folder / "sensitivity" if locations is None else locations[q["op"]]
        ) / label
        check = path / "request.json"
        answer = path / "answer.json"
        v = read(answer)
        need(
            enc(read(check)) == enc(q)
            and v["board"] == key
            and v["qualified"] is False
            and v["measured"] is False,
            "candidate sweep identity",
        )
        if q["op"] == "rail_envelope":
            need(
                v["pitch_um"] == q["pitch_um"]
                and v["plane_refinement"] == 4
                and v["polar_sheet"] is True
                and v["copper_c"] == 75
                and len(v["domains"]) == len(q["domains"]),
                "candidate supply method",
            )
            from spread_graph_060 import inspect

            metal = inspect(q, v)
            pairs, values, e = primal.transfer(v, q["domains"])
            bounds = primal.interval(q["domains"], pairs, values, v["domains"])
            margin = min(
                d["nominal_v"] * 15 - r["max_abs_mv"]
                for d, r in zip(q["domains"], v["domains"], strict=True)
            )
            need(
                e < 1.0e-8
                and abs(margin - v["min_margin_mv"]) < 1.0e-6
                and v["ok"] is (margin >= 0),
                "terminal extrema",
            )
            result = dict(
                ok=v["ok"],
                margin_mv=margin,
                residual_a=e,
                metal=metal,
                columns=len(pairs),
                variable_margin_mv=bounds["margin_mv"],
                min_preload_ma=bounds["min_preload_ma"],
            )
        else:
            result = verify_heat(
                q, v, key, prior.get(label.replace("-rebuild-", "-wall-"))
            )
            if "-wall-" in label:
                prior[label] = v
        rows.append(
            dict(test=label, key=key, request=sha(check), answer=sha(answer), **result)
        )
    return dict(
        rows=rows,
        qualified=False,
        adopted=False,
        scope="Local control variants only. Fixed P1 sheet at 75 C and conditional thermal stress. Sparse solve checks the supplied graph. Refinement unavailability blocks the sensitivity study.",
    )
