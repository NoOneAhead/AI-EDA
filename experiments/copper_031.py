"""Cross-check passive_design copper feedback with independent dense nodal AC/DC."""

import math
import os
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from common_024 import EXE, read, run, save, sha

OUT = Path(os.getenv("COPPER31_OUT", "build/s31/rc/results.json"))


def query(pool, targets, size=2, temp=25, zin=None):
    feedback = dict(temp_c=temp, plating_um=20)
    if zin is not None:
        feedback["zin_ohm"] = dict(min=zin[0], max=zin[1])
    return dict(
        op="passive_design",
        width="28mm",
        height="20mm",
        layers=2,
        source_ohm=50,
        source_peak_v=1,
        load_ohm=10000,
        max_parts=size,
        keep=8,
        budget=10000,
        feedback=feedback,
        detail=True,
        pool=[dict(package=k + "0805", value=v) for k, v in pool],
        targets=[dict(hz=f, min_gain=lo, max_gain=hi) for f, lo, hi in targets],
    )


def solve(branches, hz):
    # Conductances with both fixed nodes eliminated, partial-pivot dense Gaussian
    # elimination. Uses no EDA solver, MNA current unknowns or circuit dependencies.
    nodes = sorted({p for a, b, *_ in branches for p in (a, b)} - {"0", "DRIVE"})
    n = len(nodes)
    ix = {p: i for i, p in enumerate(nodes)}
    v = {"0": 0j, "DRIVE": 1 + 0j}
    A = [[0j] * (n + 1) for _ in range(n)]
    for a, b, kind, value in branches:
        y = 1 / value if kind == "R" else 2j * math.pi * hz * value
        for u, w in ((a, b), (b, a)):
            if u not in ix:
                continue
            row = A[ix[u]]
            row[ix[u]] += y
            if w in ix:
                row[ix[w]] -= y
            else:
                row[n] += v[w] * y
    for i in range(n):
        p = max(range(i, n), key=lambda k: abs(A[k][i]))
        A[i], A[p] = A[p], A[i]
        assert A[i][i] != 0
        for j in range(i + 1, n):
            scale = A[j][i] / A[i][i]
            for k in range(i + 1, n + 1):
                A[j][k] -= A[i][k] * scale
    for i in reversed(range(n)):
        tail = sum(A[i][j] * v[nodes[j]] for j in range(i + 1, n))
        v[nodes[i]] = (A[i][n] - tail) / A[i][i]
    return v


def branches(q, result):
    """Rebuild copper by equal geometric endpoints, separately checking EIR."""
    feedback = result["selected"]["feedback"]
    material = read("library/materials/standard.json")["materials"]["copper"]
    rho = material["rho"] * (1 + material["alpha"] * (q["feedback"]["temp_c"] - 20))
    assert math.isclose(rho, feedback["trace"]["rho_ohm_m"], rel_tol=1e-12)
    bind = feedback["bindings"]
    terminals = {}
    for pad in bind.values():
        key = pad["net"], pad["layer"], tuple(pad["entry_um"])
        assert key not in terminals
        terminals[key] = pad["node"]
    assert bind["TP_GND.1"]["node"] == "0"
    assert any(p["net"] == "GND" and p["node"] != "0" for p in bind.values())
    eir = {p[0]: p[1:5] for p in feedback["eir"]["parts"]}
    labels = dict(terminals)
    seen = set()
    copper = []
    for row in feedback["branches"]:
        assert "i_a" not in row and "loss_w" not in row
        net = row["net"]
        kind, a, b, r = eir[row["ref"]]
        assert kind == "R"
        if "at_um" in row:
            lo, hi = row["layers"]
            qa, qb = (net, lo, tuple(row["at_um"])), (net, hi, tuple(row["at_um"]))
            t = q["feedback"]["plating_um"]
            area = math.pi * t * (row["finished_hole_um"] + t)
            length = row["length_um"]
        else:
            qa = net, row["layer"], tuple(row["a_um"])
            qb = net, row["layer"], tuple(row["b_um"])
            area = row["width_um"] * row["copper_um"]
            length = math.dist(qa[-1], qb[-1])
        edge = frozenset((qa, qb))
        assert edge not in seen
        seen.add(edge)
        ohm = 1e6 * rho * length / area
        assert math.isclose(ohm, r, rel_tol=1e-12)
        assert labels.setdefault(qa, a) == a and labels.setdefault(qb, b) == b
        copper.append((qa, qb, "R", ohm))
    assert len(set(labels.values())) == len(labels)
    assert set(terminals).issubset(set().union(*seen))
    assert set(row["net"] for row in feedback["branches"]) == {k[0] for k in terminals}
    return [(labels[a], labels[b], k, r) for a, b, k, r in copper], eir


def geometry(path, feedback):
    """For these non-overlapping test nets, routed and extracted lengths must tie."""
    assert read(path / "cam-check.json")["status"] == "pass"
    assert sha(path / "routes.json") == feedback["trace"]["routes_sha256"]
    layers = read(path / "stackup.json")["layers"]
    board = read(path / "routes.json")["routes"]
    for net, route in board.items():
        lengths = {}
        for (x, y, u, v, layer), width in zip(
            route["segments"], route["widths_um"], strict=True
        ):
            key = layer, width, layers[layer - 1]["copper"]
            lengths[key] = lengths.get(key, 0) + math.hypot(x - u, y - v)
        for row in feedback["branches"]:
            if row["net"] == net and "layer" in row:
                key = row["layer"], row["width_um"], row["copper_um"]
                lengths[key] -= math.dist(row["a_um"], row["b_um"])
        assert all(abs(delta) < 1e-7 for delta in lengths.values())


def verify(q, result):
    fb = result["selected"]["feedback"]
    assert fb["ok"] and fb["status"] == "pass"
    copper, eir = branches(q, result)
    bind = fb["bindings"]
    parts = result["design"]["parts"]
    stock = {s["mpn"]: s for s in result["pool"]}
    assert len(eir) == len(copper) + len(parts) + 3
    assert fb["corners"] == 2 ** len(parts)
    assert fb["solves"] == len(q["targets"]) * (1 + fb["corners"])
    fixture = [("DRIVE", "IN", "R", q["source_ohm"]), ("OUT", "0", "R", q["load_ohm"])]
    ground_nodes = {
        node
        for row in fb["branches"]
        if row["net"] == "GND"
        for node in eir[row["ref"]][1:3]
    }
    max_gain_err = max_zin_err = loss = ground = stress = 0
    for target, row in zip(q["targets"], fb["points"], strict=True):
        hz = target["hz"]
        assert row["hz"] == hz
        gains, zs = [], []
        corners = [(0,) * len(parts), *product((-1, 1), repeat=len(parts))]
        for signs in corners:
            board = []
            ideal = []
            for p, sign in zip(parts, signs):
                sku = stock[p["mpn"]]
                ref = p["ref"]
                a, b = [bind[f"{ref}.{i}"] for i in (1, 2)]
                assert [a["net"], b["net"]] == p["pins"]
                kind = "R" if sku.get("rated_w") else "C"
                assert eir[ref] == [kind, a["node"], b["node"], sku["value"]]
                value = sku["value"] * (1 + sign * sku["tolerance_pct"] / 100)
                board.append((a["node"], b["node"], kind, value))
                u, w = ["0" if net == "GND" else net for net in p["pins"]]
                ideal.append((u, w, kind, value))
            v = solve(copper + fixture + board, hz)
            i_in = (1 - v["IN"]) / q["source_ohm"]
            gains.append(abs(v["OUT"]))
            peak = q["source_peak_v"]
            scale = peak**2 * (0.5 if hz else 1)
            loss = max(
                loss, sum(abs(v[a] - v[b]) ** 2 * scale / r for a, b, _, r in copper)
            )
            ground = max(ground, max(abs(v[g]) * peak for g in ground_nodes))
            for (a, b, k, val), p in zip(board, parts):
                rating = stock[p["mpn"]]
                drop = abs(v[a] - v[b])
                stress = max(stress, drop * peak / rating["rated_v"])
                if k == "R":
                    stress = max(stress, drop**2 * scale / val / rating["rated_w"])
            if row["zin_open"]:
                assert hz == 0 and abs(i_in) < 1e-10 and row["zin_ohm"] is None
            else:
                zs.append(abs(v["IN"] / i_in))
            if not any(signs):
                base = abs(solve(fixture + ideal, hz)["OUT"])
                assert math.isclose(row["ideal_gain"], base, abs_tol=1e-11)
                assert math.isclose(
                    row["delta_gain"], row["gain"] - base, abs_tol=1e-11
                )
        for actual, reference in zip(
            [row["gain"], *row["gain_range"]], [gains[0], min(gains), max(gains)]
        ):
            max_gain_err = max(max_gain_err, abs(actual - reference))
        if zs:
            for actual, reference in zip(
                [row["zin_ohm"], *row["zin_range"]], [zs[0], min(zs), max(zs)]
            ):
                max_zin_err = max(max_zin_err, abs(actual / reference - 1))
    assert max_gain_err < 2e-8 and max_zin_err < 1e-6, (max_gain_err, max_zin_err)
    assert math.isclose(fb["max_copper_loss_w"], loss, abs_tol=1e-15, rel_tol=1e-5)
    assert math.isclose(fb["max_ground_offset_v"], ground, abs_tol=1e-12, rel_tol=1e-6)
    assert math.isclose(fb["max_rating_fraction"], stress, abs_tol=1e-12, rel_tol=1e-6)
    return dict(
        max_gain_abs=max_gain_err,
        max_zin_relative=max_zin_err,
        points=fb["points"],
        max_ground_offset_v=fb["max_ground_offset_v"],
        max_copper_loss_w=fb["max_copper_loss_w"],
        residual=fb["residual_relative"],
        sections=fb["sections"],
        solves=fb["solves"],
        trace=fb["trace"],
    )


def cases():
    R = ("R", "1k")
    C = ("C", "100n")
    yield "divider", query([R], [(0, 0.45, 0.5)], zin=(1800, 2000))
    yield "hot", query([R], [(0, 0.45, 0.5)], temp=100)
    yield (
        "lowpass",
        query([R, C], [(0, 0.89, 0.92), (2000, 0.5, 0.7), (15000, 0.075, 0.13)]),
    )
    yield "highpass", query([R, C], [(0, 0, 0.01), (12000, 0.90, 0.99)])
    yield "ladder", query([R, C], [(0, 0.80, 0.85), (2000, 0.1, 0.6)], 3)
    yield "open", query([C], [(0, 0, 0.001), (10000, 0.38, 0.64)])


def counterexamples():
    _, base = next(cases())
    # Independent ideal ceiling with Rseries -1%, Rshunt +1%, RL in parallel.
    ideal = 1 / (1 + (50 + 990) * (1 / 1010 + 1 / 10000))
    base["targets"][0]["max_gain"] = ideal + 1e-9
    before = run({k: v for k, v in base.items() if k != "feedback"})
    after = run(base)
    assert before["ok"] and not after["ok"] and after["feasible"] == 0
    assert after["electrical"]["accepted"] > 0
    failed = [t["feedback"] for t in after["trials"] if "feedback" in t]
    assert len(failed) == before["feasible"]
    assert all("gain" in r["failures"] for r in failed)
    ceilings = [r["points"][0]["gain_range"][1] for r in failed]
    assert min(ceilings) > ideal + 1e-9
    _, z = next(cases())
    z["feedback"]["zin_ohm"]["max"] = 1910
    rejected = run(z)
    assert not rejected["ok"] and rejected["feasible"] == 0
    rows = [r["feedback"] for r in rejected["trials"] if "feedback" in r]
    assert rows and all("zin_ohm" in r["failures"] for r in rows)
    assert all(
        r["points"][0]["zin_ohm"] < 1910 < r["points"][0]["zin_range"][1] for r in rows
    )
    for bad in ({}, {"temp_c": 25, "z_in": 3}, {"temp_c": 20, "plating_um": 0}):
        r = run(dict(z, feedback=bad), strict=False)
        assert r.get("error") or (not r["ok"] and not r["feasible"])
    return dict(
        analytic_ideal_max=ideal,
        bound=ideal + 1e-9,
        routed_max=ceilings,
        gain_rejected=len(failed),
        zin_rejected=len(rows),
        missing_or_invalid_rejected=3,
    )


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    results = {}
    for name, q in cases():
        with TemporaryDirectory(dir=OUT.parent) as temp:
            path = Path(temp) / "export"
            result = run(q, path)
            assert result["ok"], str(result)[:600]
            geometry(path, result["selected"]["feedback"])
            results[name] = verify(q, result)
    assert results["open"]["points"][0]["zin_open"]
    assert results["hot"]["max_copper_loss_w"] > results["divider"]["max_copper_loss_w"]
    failures = counterexamples()
    save(
        OUT, dict(executable_sha256=sha(EXE), results=results, counterexamples=failures)
    )
    print(
        f"{len(results)} routed designs, {sum(v['solves'] for v in results.values())} independent solves"
    )
    print("max gain abs", max(v["max_gain_abs"] for v in results.values()))
    print("max Zin relative", max(v["max_zin_relative"] for v in results.values()))
    print(failures)


if __name__ == "__main__":
    main()
