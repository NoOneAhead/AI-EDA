"""Replay two public thermal candidates and keep the unchanged inputs and failures."""

from argparse import ArgumentParser
from common_024 import EXE, Path, deepcopy, read, run, save, sha
from math import isclose


def fabrication(folder, original, candidate, title):
    """Reconstruct CAM and an independent contact graph without route seeds."""
    import readback_034 as reader

    design = dict(
        board=candidate["board"],
        schematic=original["schematic"],
        fixture=candidate["fixture"],
    )
    save(folder / "design.json", design)
    report = reader.audit(folder / "cam", folder / "design.json")
    assert not report["access"]["missing_dedicated"]
    native = {c["net"]: (tuple(c["at"]), c["layer"]) for c in candidate["contacts"]}
    assert native == {
        t["net"]: (tuple(t["point"]), t["face"]) for t in report["access"]["dedicated"]
    }
    files = reader.contents(folder / "cam")
    lib, parts = reader.resources()
    failed = {}

    def refuse(name, reason, bundle, request):
        # Mutations must be geometrically rejected even with a fresh manifest.
        try:
            reader.inspect(bundle, request, lib, parts)
        except ValueError as error:
            key = str(error).split()[0]
            assert key == reason, (name, reason, str(error))
            failed[name] = key
        else:
            raise AssertionError((title, name, "accepted"))

    for name, reason, bundle, request in reader.inject(files, design):
        if name in (
            "mask_removed",
            "trace_short",
            "probe_blocked",
            "probe_tip_oversize",
            "wrong_span_file",
        ):
            refuse(name, reason, bundle, request)
    for name, rule in (
        ("wrong_copper", "E_STACK"),
        ("swapped_dielectric", "E_STACK"),
        ("planes_changed", "E_PLANES"),
    ):
        spec = reader.read(files["process.json"])
        if name == "wrong_copper":
            spec["copper_um"][0] += 5
        elif name == "swapped_dielectric":
            spec["dielectric_um"][0] += 15
            if len(spec["dielectric_um"]) > 1:
                spec["dielectric_um"][1] -= 15
        else:
            if len(spec["planes"]) >= 2:
                a, z = list(spec["planes"])[:2]
                spec["planes"][a], spec["planes"][z] = (
                    spec["planes"][z],
                    spec["planes"][a],
                )
            else:
                spec["planes"] = {"1": design["board"]["ground"]}
        bundle = {**files, "process.json": reader.encode(spec)}
        assert bundle["process.json"] != files["process.json"]
        bundle["manifest.json"] = reader.encode(reader.digests(bundle))
        refuse(name, rule, bundle, design)
    assert {
        "mask_removed",
        "trace_short",
        "wrong_copper",
        "swapped_dielectric",
        "planes_changed",
        "probe_blocked",
        "probe_tip_oversize",
        "wrong_span_file",
    } == set(failed)
    report["rejected"] = failed
    save(folder / "independent.json", report)
    return dict(
        faults=failed, contacts=len(native), cam_digest=report["manifest_sha256"]
    )


def verify_candidate(out, request, result):
    if "board" not in result:
        return {"error": result.get("error", "missing geometry")}
    board = result["board"]
    routes = result["routes"]
    assert (
        not result["qualified"]
        and not result["mesh_qualified"]
        and not result["measured"]
        and not result["release"]
    )
    original = request["board"]
    same = deepcopy(board)
    assert sum(same["dielectric"]) == sum(original["dielectric"])
    same["dielectric"] = original["dielectric"]
    assert same == original
    terminals = {
        identifier
        for c in request["conditions"]
        for d in c["loads"]
        for identifier in d["source"] + d["sink"]
    }
    domains = set()
    for part in board["parts"]:
        for pin, net in part["bind"].items():
            if f"{part['id']}.{pin}" in terminals:
                domains.add(net)
    changes = {}
    assert len(request["routes"]) == len(routes)
    for r, t in zip(request["routes"], routes):
        assert r["net"] == t["net"]
        if r == t:
            continue
        assert r["net"] in domains and r["net"] not in original.get("locked", [])
        for k in ("lines", "vias"):
            assert t[k][: len(r[k])] == r[k]
        changes[r["net"]] = {k: len(t[k]) - len(r[k]) for k in ("lines", "vias")}
    assert (
        sum(row["vias"] for row in changes.values())
        == result["added_vias"]
        <= request["via_limit"]
    )
    assert sum(row["lines"] for row in changes.values()) == result["added_segments"]
    assert (
        sum(row["spent"] for row in result["search"]["pins"])
        == result["expanded"]
        <= request["budget"]
    )
    check = run(dict(op="check", board=board, routes=routes), strict=False)
    save(out / "check.json", check)
    assert check.get("ok") and check.get("open") == []
    access = run(
        dict(op="power_access", board=board, routes=routes, detail=True), strict=False
    )
    save(out / "contacts.json", access)
    selected = result["trials"][result["selected_index"]]
    assert selected["mode"] == result["selected"]
    for index, c in enumerate(request["conditions"]):
        q = dict(op="rail_audit", board=board, routes=routes, conditions=c)
        cold = run(q, strict=False)
        save(out / f"cold-{index}.json", cold)
        row = selected["cases"][index]
        for k in ["max_rise_k", "copper_w", "balance_w"]:
            assert isclose(cold[k], row[k], rel_tol=1e-8, abs_tol=1e-8), (
                k,
                cold[k],
                row[k],
            )
        assert cold["hotspot"][:2] == row["hotspot"][:2]
        assert cold["converged"] == row["valid"]
        assert row["ok"] == cold["ok"]
        assert abs(row["balance_w"]) < 1e-7
    return dict(
        changes=changes,
        connected=True,
        dft=access.get("ok"),
        missing=access.get("missing"),
        cam=access.get("cam"),
        selected=selected,
    )


def replay(out, source):
    d = run(source, strict=False)
    save(out / "source.json", source)
    save(out / "candidate.json", d)
    return verify_candidate(out, source, d), d


def mesh(out, p, cases):
    rows = []
    for pitch in (1000, 500, 250):
        for model in ("point", "slices"):
            for i, c in enumerate(cases):
                q = dict(
                    op="rail_audit",
                    conditions=dict(c, pitch_um=pitch, heat_model=model),
                    board=p["board"],
                    routes=p["routes"],
                )
                a = run(q, strict=False)
                save(out / f"{model}-{pitch}-{i}.json", a)
                row = {
                    k: a[k]
                    for k in (
                        "ok",
                        "error",
                        "status",
                        "converged",
                        "hotspot",
                        "max_rise_k",
                        "balance_w",
                        "thermal_margin_k",
                    )
                    if k in a
                }
                rows.append(dict(case=i, model=model, pitch=pitch, **row))
    return rows


def negatives(out, q):
    records = {}

    def attempt(name, r):
        p = run(r, strict=False)
        save(out / f"{name}.json", p)
        records[name] = p.get("error", p.get("status"))
        return p

    for k, v in [
        ("outer_um", 70),
        ("radius_um", 0),
        ("via_limit", 129),
        ("conditions", []),
    ]:
        assert "error" in attempt(k, dict(q, **{k: v}))
    d = deepcopy(q)
    d["conditions"][0]["watts"]["missing.terminal"] = 0.01
    assert "error" in attempt("bad-source", d)
    assert "error" in attempt("open", dict(q, routes=q["routes"][:-1]))
    for n in (0, 1):
        z = attempt(f"budget-{n}", dict(q, budget=n))
        assert z["expanded"] <= n
        if not n:
            assert z["selected"] == "original" and z["routes"] == q["routes"]
    d = deepcopy(q)
    d["board"]["locked"] = [r["net"] for r in q["routes"]]
    a = attempt("locked", d)
    assert not a["changed"] and not a["added_vias"]
    a = attempt(
        "one-iteration",
        dict(q, conditions=[dict(q["conditions"][0], max_iterations=1)]),
    )
    assert not a["ok"] and not a["changed"]
    return records


def main(out, include_mesh, cam):
    out.mkdir(parents=True, exist_ok=False)
    summary = dict(
        executable=sha(EXE),
        measured=False,
        qualified=False,
        release=False,
        mesh_qualified=False,
        cases={},
    )
    for key in ["analog", "can485"]:
        src = Path("examples/acceptance") / (key + ".json")
        dest = out / key
        source = read(src)
        source["detail"] = True
        base = run(source, strict=False)
        save(dest / "original.json", base)
        s = base["solution"]
        req = dict(
            op="heat_spread",
            board=s["board"],
            routes=s["routes"],
            budget=5000,
            via_limit=24,
            detail=True,
        )
        if key == "analog":
            req.update(
                conditions=[c["conditions"] for c in base["physical"]["cases"]],
                radius_um=900,
            )
            summary["negatives"] = negatives(dest / "negative", req)
        else:
            req.update(
                conditions=[base["recommended_conditions"]],
                radius_um=1800,
                outer_um=70,
                plane_case=dict(
                    request=base["field"]["request"], max_rise_c=30, max_pair_mv=99
                ),
            )
        case = dict(source_sha256=sha(src), original_status=base["status"])
        summary["cases"][key] = case
        case["original_layout"], selected = replay(dest / "growth", req)
        print(
            key,
            selected.get("selected"),
            selected.get("max_rise_k"),
            case["original_layout"].get("missing"),
            flush=True,
        )
        if key == "can485":
            case["outer80"], trial = replay(dest / "outer80", dict(req, outer_um=80))
            if include_mesh:
                cold = run(
                    dict(
                        op="rail_audit",
                        board=trial["board"],
                        routes=trial["routes"],
                        conditions=dict(req["conditions"][0], pitch_um=250),
                    ),
                    strict=False,
                )
                save(dest / "outer80/point-250.json", cold)
                case["outer80_refined_k"] = cold.get("max_rise_k")
            dft = run(
                dict(
                    op="power_access",
                    board=s["board"],
                    routes=s["routes"],
                    repair=True,
                    detail=True,
                ),
                strict=False,
            )
            save(dest / "dft.json", dft)
            if dft.get("ok"):
                case["with_testpoints"], selected = replay(
                    dest / "access", dict(req, board=dft["board"], routes=dft["routes"])
                )
        if cam:
            assert selected.get("ok"), "No positive thermal candidate"
            keep = req if key == "analog" else dft
            for title, design in [("before", keep), ("after", selected)]:
                folder = dest / ("audit-" + title)
                folder.mkdir()
                candidate = run(
                    dict(
                        op="power_access",
                        board=design["board"],
                        routes=design["routes"],
                        detail=True,
                    ),
                    folder / "cam",
                    strict=False,
                )
                assert candidate.get("ok"), candidate.get(
                    "error", candidate.get("missing")
                )
                case["fabrication_" + title] = fabrication(
                    folder, base, candidate, title
                )
        if include_mesh:
            case["meshes_before"] = mesh(dest / "meshes-before", req, req["conditions"])
            case["meshes_after"] = mesh(
                dest / "meshes-after", selected, req["conditions"]
            )
        save(out / "summary.json", summary)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--mesh", action="store_true")
    parser.add_argument("--cam", action="store_true")
    args = parser.parse_args()
    main(args.out, args.mesh, args.cam)
