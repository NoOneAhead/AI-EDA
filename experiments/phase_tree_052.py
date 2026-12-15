"""Cold power routing, independent contact injection and CAM reread (offline)."""

from argparse import ArgumentParser
from itertools import combinations
from math import isclose
from pathlib import Path

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import splu

from busbar_041 import perturb, pi
from cam_022 import verify
from common_024 import read, save, run, sha, EXE
from power_041 import review


def watts_and_transfer(v):
    """Ground the last node and factor the full undirected Laplacian independently."""
    summary = {}
    tests = v["contacts"]
    assert v["ok"] and not v["qualified"] and not v["measured"]
    for net, data in v["conductors"].items():
        ids, ports = data["indices"], data["ports"]
        n = data["nodes"]
        x, y, g = np.asarray(data["conductance_s"]).T
        assert np.all((g > 0) & np.isfinite(g))
        lap = coo_matrix(
            (np.r_[g, g, -g, -g], (np.r_[x, y, x, y], np.r_[x, y, y, x])), shape=(n, n)
        ).tocsc()
        rhs = np.zeros((n, len(ids)))
        for i, j in enumerate(ids):
            r = tests[j]
            assert r["net"] == net and r["a"] != r["b"]
            rhs[ports[r["a"]], i] = 1.0
            rhs[ports[r["b"]], i] = -1.0
        u = np.zeros_like(rhs)
        u[:-1] = splu(lap[:-1, :-1]).solve(rhs[:-1])
        cross = rhs.T @ u
        delta = np.max(abs(cross - data["transfer_ohm"]))
        residual = np.max(abs(lap @ u - rhs))
        assert residual < 1e-7 and delta < 1e-7
        assert np.linalg.eigvalsh(cross).min() >= -1e-9
        assert np.max(abs(cross - cross.T)) < 1e-9
        power = np.sum((u[x.astype(int)] - u[y.astype(int)]) ** 2 * g[:, None], axis=0)
        for i, j in enumerate(ids):
            r = tests[j]
            amps = r["current_a"]
            assert isclose(r["resistance_mohm"], 1e3 * cross[i, i], abs_tol=1e-6)
            assert isclose(r["drop_mv"], 1e3 * cross[i, i] * amps, abs_tol=1e-6)
            assert isclose(r["loss_w"], power[i] * amps**2, abs_tol=1e-8)
            assert isclose(
                r["loss_w"], r["trace_w"] + r["barrel_w"] + r["plane_w"], abs_tol=1e-10
            )
            assert r["residual_a"] < 1e-7 and r["balance_w"] < 1e-8
        summary[net] = dict(
            nodes=n,
            edges=len(g),
            probes=len(ids),
            residual_a=float(residual),
            maximum_error_ohm=float(delta),
        )
    assert sorted(j for d in v["conductors"].values() for j in d["indices"]) == list(
        range(len(tests))
    )
    return summary


def direct_tree_length(assembly, rows):
    """Independent uniform-trace formula. Remove folded stubs by taking graph path length."""
    from math import dist
    from shapely.geometry import LineString
    from shapely.ops import unary_union

    board = assembly["board"]
    pins = {p["id"]: p for p in assembly["pins"]}
    routes = {r["net"]: r for r in assembly["routes"]}
    summary = {}
    for path in board["rules"]["power"]["paths"]:
        net = path["net"]
        copper = routes[net]
        if (
            len(path["terminals"]) != 2
            or copper["vias"]
            or copper.get("width_um")
            or net in board["planes"].values()
        ):
            continue
        start, end = (pins[k] for k in path["terminals"])
        layer = start["l"]
        assert end["l"] == layer and all(z == layer for _, _, z in copper["lines"])
        a, b = tuple(start["at"]), tuple(end["at"])
        lines = [LineString([p, q]) for p, q, _ in copper["lines"]]
        union = unary_union(lines)
        graph = {}
        for segment in getattr(union, "geoms", [union]):
            coords = list(segment.coords)
            for p, q in zip(coords, coords[1:]):
                graph.setdefault(p, set()).add(q)
                graph.setdefault(q, set()).add(p)
        assert sum(map(len, graph.values())) == 2 * len(graph) - 2
        seen = {a: 0}
        stack = [a]
        while stack:
            x = stack.pop()
            for y in graph[x]:
                if y not in seen:
                    seen[y] = seen[x] + dist(x, y)
                    stack.append(y)
        assert len(seen) == len(graph)
        width = board["rules"]["width_um"][net]
        resistance = (
            17.24
            * seen[b]
            * (1.0 + 0.00393 * 55)
            / (width * board["copper"][layer - 1])
        )
        computed = next(r for r in rows if r["net"] == net)["resistance_mohm"]
        assert isclose(resistance, computed, abs_tol=1e-7)
        summary[net] = dict(
            path_um=seen[b],
            unique_um=union.length,
            raw_um=sum(line.length for line in lines),
            formula_mohm=resistance,
            extracted_mohm=computed,
        )
    assert summary
    return summary


def check_and_route(request, folder):
    result = run(request)
    save(folder / "input.json", request)
    save(folder / "result.json", result)
    board = request["board"]
    work = result["diagnostic"]["work"]
    assert max(work.values()) <= board["budget"]
    assert sum(work.values()) == result["expanded"] <= board["budget"] * result["nets"]
    assert result["board"] == board
    summary = {
        k: result[k]
        for k in (
            "ok",
            "expanded",
            "open",
            "connected",
            "nets",
            "via",
            "length_um",
            "search_us",
        )
    }
    if result["ok"]:
        q = dict(op="check", board=board, routes=result["routes"])
        checked = run(q)
        assert checked["ok"] and checked["power_paths"]["ok"]
        save(folder / "check.json", checked)
        summary["audit"] = review(result)
    return result, summary


def matrix(src, out):
    results = {}
    for delay in (False, True):
        q = dict(src, stage="place", detail=True, delay_logic=delay)
        v = run(q)
        assert v["placed"]
        board = v["placement"]["board"]
        group = "delay" if delay else "base"
        save(out / group / "design.json", v)
        for span in (None, 1000, 5000, 10000, 15000, 20000, 25000, 30000, 40000, 50000):
            req = dict(op="solve", solver="power", board=board, detail=True)
            if span is not None:
                req["mixed_bin_um"] = span
            tag = group + "/" + str(span or "default")
            row = {}
            prior, row["prior"] = check_and_route(req, out / tag / "prior")
            after, row["tree"] = check_and_route(
                dict(req, power_tree=True), out / tag / "tree"
            )
            assert prior["board"] == after["board"]
            row["identical_routes"] = prior["routes"] == after["routes"]
            row["rounds"] = after["diagnostic"]["rounds"]
            results[tag] = row
            print(
                tag,
                prior["connected"],
                after["connected"],
                after["expanded"],
                flush=True,
            )
    return results


def cold_variant(out, group):
    folder = out / group / "tree"
    req = read(folder / "input.json")
    old = read(folder / "result.json")
    assert req["power_tree"] and old["ok"]
    fresh = run(req, folder / "CAM")
    assert (old["routes"], old["board"]) == (fresh["routes"], fresh["board"])
    assert old["expanded"] == fresh["expanded"]
    check = dict(op="check", board=fresh["board"], routes=fresh["routes"])
    assert run(check)["ok"]
    geo = verify(folder / "CAM", fresh["board"], fresh["routes"])
    assert geo["status"] == "consistent"
    return check, dict(
        readback=geo,
        request_sha256=sha(folder / "input.json"),
        manifest_sha256=sha(folder / "CAM/manifest.json"),
    )


def injection(board, amps):
    contacts = []
    planes = set(board["planes"].values())
    for rule in board["rules"]["power"]["paths"]:
        pins = rule["terminals"]
        for a, b in combinations(pins, 2):
            if rule["net"] not in planes or a == pins[0]:
                contacts.append(dict(a=a, b=b, current_a=amps))
    # Opposite polarity and different magnitude on the same two pads.
    first = contacts[0]
    contacts.append(dict(a=first["b"], b=first["a"], current_a=amps / 12.0))
    return contacts


def conductor(check, phase_a, out):
    req = dict(
        check,
        op="conductor_drop",
        pitch_um=1000,
        plane_refinement=4,
        copper_c=75.0,
        contacts=injection(check["board"], phase_a),
        detail=True,
        matrices=True,
    )
    save(out / "contacts75.json", req)
    v = run(req)
    assert v["probes"] == len(req["contacts"])
    for row, c in zip(v["contacts"], req["contacts"], strict=True):
        assert all(row[k] == c[k] for k in c)
    assert isclose(
        v["contacts"][0]["drop_mv"], 12 * v["contacts"][-1]["drop_mv"], abs_tol=1e-6
    )
    dc = watts_and_transfer(v)
    for net in v["conductors"].values():
        net.pop("conductance_s")
    save(out / "measurements75.json", v)
    cold = run(dict(req, copper_c=20.0, matrices=False))
    assert cold["routes_sha256"] == v["routes_sha256"]
    for h, c in zip(v["contacts"], cold["contacts"], strict=True):
        assert isclose(
            h["resistance_mohm"],
            (1 + 0.00393 * 55) * c["resistance_mohm"],
            abs_tol=1e-6,
        )
    save(out / "measurements20.json", cold)
    return req, dict(
        independent=dc,
        worst75=v["worst"],
        worst20=cold["worst"],
        scope="Injected one pair at a time, not simultaneous current, dynamic loss or temperature qualification.",
    )


def mutations(req, failed):
    q = dict(req, matrices=False, contacts=req["contacts"][:1])
    m = q["contacts"][0]
    checks = {}

    def reject(key, a):
        v = run(a, strict=False)
        assert v.get("error"), (key, str(v)[:200])
        checks[key] = v["error"]

    for n, i in [("zero", 0), ("reversed", -1), ("budget", 10.1), ("string", "nan")]:
        reject(n, dict(q, contacts=[dict(m, current_a=i)]))
    reject("unregistered port", dict(q, contacts=[dict(m, b="UNKNOWN.1")]))
    reject("same", dict(q, contacts=[dict(m, b=m["a"])]))
    reject("cross", dict(q, contacts=[dict(m, b="JPWR.2")]))
    reject("empty", dict(q, contacts=[]))
    reject("unmapped", dict(q, contacts=[dict(m, at=[1, 2])]))
    reject("grid", dict(q, plane_refinement=0))
    reject("copper", dict(q, copper_c=180.1))
    reject("matrices", dict(q, detail=False, matrices=True))
    reject("open", dict(q, routes=failed["routes"]))
    reject("incomplete", dict(q, routes=q["routes"][:-1]))
    micro = dict(q, detail=False)
    result = run(micro)
    assert (
        result["ok"]
        and result["probes"] == 1
        and "contacts" not in result
        and "conductors" not in result
    )
    checks["healthy_summary_bytes"] = len(str(result).encode())
    return checks


def refine(p, rows, reference):
    # Max feed and return allocations are independent here. Compare the sum
    # against the dual envelope solved on the identical two sheets.
    def joint(contacts):
        return sum(
            max(c["drop_mv"] for c in contacts if c["net"] == net)
            for net in p["board"]["planes"].values()
        )

    peak = joint(rows)
    assert isclose(peak, reference, abs_tol=1e-6)
    finer = run(dict(p, plane_refinement=5, matrices=False))
    assert finer["ok"]
    assert len(finer["contacts"]) == len(rows)
    difference = max(
        abs(a["drop_mv"] - b["drop_mv"])
        for a, b in zip(rows, finer["contacts"], strict=True)
    )
    return dict(
        joint4_mv=peak,
        joint5_mv=joint(finer["contacts"]),
        maximum_delta_mv=difference,
        refined_nodes={k: c["nodes"] for k, c in finer["conductors"].items()},
        mesh_qualified=False,
    )


def bridge(src, out):
    check, cam = cold_variant(out, "base/1000")
    _, other = cold_variant(out, "delay/1000")
    before = read(out / "base/1000/prior/result.json")
    assert not before["ok"] and before["open"] and before["board"] == check["board"]
    req = read(out / "base/1000/tree/input.json")
    for budget in (0, 1, 500):
        a = run(dict(req, board_limit=budget), strict=False)
        assert not a.get("ok") and a["expanded"] <= budget
    assert run(dict(req, power_tree="true"), strict=False).get("error")
    pi_rows = [pi(check, 1000, r) for r in (2, 4, 5)]
    assert sum("review" in x for x in pi_rows) >= 1
    p, d = conductor(check, src["phase_rms_a"], out)
    d["uniform_paths"] = direct_tree_length(
        read(out / "base/1000/tree/result.json"),
        read(out / "measurements75.json")["contacts"],
    )
    d["refinement"] = refine(
        p,
        read(out / "measurements75.json")["contacts"],
        pi_rows[1]["review"]["rows"][0]["peak_mv"],
    )
    negatives = mutations(p, before)
    return dict(
        primary=cam,
        delay=other,
        envelope=pi_rows,
        conductor=d,
        negative=negatives,
        width_mutations=perturb(check),
    )


def main(out, source):
    assert __debug__, "run without -O"
    out.mkdir(parents=True, exist_ok=False)
    src = read(source)
    rows = matrix(src, out)
    old = sum(x["prior"]["ok"] for x in rows.values())
    new = sum(x["tree"]["ok"] for x in rows.values())
    report = dict(
        exe_sha256=sha(EXE),
        source_sha256=sha(source),
        prior=old,
        tree=new,
        total=len(rows),
        identical=sum(x["identical_routes"] for x in rows.values()),
        cases=rows,
        qualified=False,
        measured=False,
        scope="Independent per-case budget, no work pooled. Exact board check before export.",
    )
    save(out / "summary.json", report)
    print(old, new, report["identical"], flush=True)
    assert old == 19 and new == 20 and len(rows) == 20 and report["identical"] == 19
    evidence = bridge(src, out)
    save(out / "review.json", evidence)
    print(evidence["conductor"]["worst75"], flush=True)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument(
        "--source", type=Path, default=Path("examples/acceptance/phase.json")
    )
    args = parser.parse_args()
    main(args.out, args.source)
