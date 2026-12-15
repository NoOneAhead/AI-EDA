"""Replay regulator conditions and DC pressure on separately re-extracted copper."""

import argparse
import json
import os
from pathlib import Path
import subprocess
from hashlib import sha256

from bank_pressure.archive import names, guard, valid_digest, GRIDS, PARTS, SCHEMA
from bank_pressure.compare import verify_paths
from bank_pressure.extract import cases, request
from bank_pressure.selection import canon, identity
from bank_side_058 import fast_cut, bound
from joint_058 import profile, need, sha, read, pairs, graph_review, REVIEW
from mcu_leakage_056 import assess


def archive(n, source):
    file = n / "manifest.json"
    m = read(file)
    t = read(n / "trials.json")
    need(
        m["schema"] == SCHEMA
        and m["stage"] == "repair"
        and valid_digest(m["solver_sha256"])
        and m["case_count"] == len(t["alternatives"])
        and sorted(m["files"]) == names(t)
        and source == sha(n / "source.json") == t["source_sha256"],
        "network manifest",
    )
    for name, info in m["files"].items():
        p = guard(n / name)
        need(
            p.resolve().is_relative_to(n.resolve())
            and p.stat().st_size == info["bytes"]
            and sha(p) == info["sha256"],
            "detached file " + name,
        )
    return m["solver_sha256"], sha(file)


def source_request(s, pitch):
    return dict(
        op="rail_envelope",
        board=s["board"],
        routes=s["routes"],
        domains=s["supply_audit"]["domains"],
        copper_c=75.0,
        max_drop_fraction=0.015,
        pitch_um=pitch,
        plane_refinement=4,
        contact_refine_max=5,
        detail=True,
        matrices=True,
    )


def branch_rows(geom, meta, data, rows):
    need(
        geom["schema"] == "BranchCopper/1"
        and geom["qualified"] is False
        and geom["adopted"] is False
        and geom["source"] == meta["source"]
        and geom["trials"] == meta["trials"]
        and geom["archive"] == identity(data)
        and len(geom["rows"]) == len(rows),
        "branch provenance",
    )
    result = []
    for i, ((t, origin), item) in enumerate(zip(rows, geom["rows"], strict=True)):
        a = origin["access"]
        routes = item["routes"]
        tokens = {k: identity(v) for k, v in routes.items()}
        need(
            item["index"] == i
            and item["trial"] == origin["trial"] == identity(t)
            and item["board"] == a["key"]
            and set(routes) == {"arms", "guarded", "side"}
            and tokens == item["sha256"]
            and len({identity(a["routes"]), *tokens.values()}) == 4,
            "branch lineage",
        )
        # Bind new copper to the same parts and pads. No inherited cut certificates.
        child = dict(
            status=origin["status"],
            trial=origin["trial"],
            access=dict(a, routes=routes["side"]),
            review=dict(origin["review"], routes_sha256=tokens["side"]),
        )
        verify_paths(t, child)
        result.append(child)
    return result


def check_response(q, res, key):
    need(
        res["ok"] is True
        and res["measured"] is False
        and res["qualified"] is False
        and res["board"] == key
        and res["pitch_um"] == q["pitch_um"]
        and res["plane_refinement"] == q["plane_refinement"] == 4
        and res["copper_c"] == q["copper_c"] == 75
        and [d["name"] for d in q["domains"]] == [d["name"] for d in res["domains"]]
        and set(res["conductors"])
        == {q["board"]["ground"], *[d["net"] for d in q["domains"]]},
        "matrix scope",
    )
    if all(d["current_a"] == 0 for d in q["domains"]):
        need(all(d["max_abs_mv"] == 0 for d in res["domains"]), "nonzero observation")
    # Floating terminal responses are never inputs to the independent rail proof.
    return {
        net: identity({k: g[k] for k in ("nodes", "edges", "ports", "conductance_s")})
        for net, g in res["conductors"].items()
    }


def verify_old(folder, ref, q, key, actual):
    req, ans = folder / "request.json", folder / "answer.json"
    need(
        sha(req) == ref["request"]
        and sha(ans) == ref["answer"]
        and identity(read(req)) == identity(q),
        "detached request or answer",
    )
    prior = check_response(q, read(ans), key)
    need(actual == prior, "re-extracted matrix differs")
    return ref["answer"]


def query(exe, q, key):
    result = subprocess.run(
        [exe, "hdi", "-"],
        input=canon(q),
        capture_output=True,
        timeout=180,
        env=dict(os.environ, RAYON_NUM_THREADS="1"),
    )
    need(
        result.returncode == 0,
        "rail_envelope failed " + result.stderr.decode(errors="replace")[-256:],
    )
    raw = result.stdout
    ans = json.loads(raw, object_pairs_hook=pairs)
    need(
        ans.get("ok") is True,
        "rail_envelope rejected " + str(ans.get("error", ""))[:256],
    )
    return ans, check_response(q, ans, key), sha256(raw).hexdigest()


def stamped(q, engine, trial):
    token = identity([engine, trial, q])
    return dict(
        q,
        domains=[
            dict(d, name=f"dc{i}_{token[:48]}") for i, d in enumerate(q["domains"])
        ],
    )


def solve(src, t, row, book, regs, pitch, exe, solver, folder=None, ref=None):
    if t is None:
        a = src
        q = source_request(src, pitch)
    else:
        a = row["access"]
        q = request(src, t, row, book, pitch)
        if folder is None:
            need(not {"final", "repair"}.intersection(row), "stale separator")
            q = stamped(q, solver, row["trial"])
    answer, graph, digest = query(exe, q, a["key"])
    old = verify_old(folder, ref, q, a["key"], graph) if folder else None
    rails = graph_review(
        src, t, a["key"], a["board"], a["routes"], q, answer, pitch, regs
    )
    result = dict(
        board=a["key"],
        route=identity(a["routes"]),
        pitch=pitch,
        request=identity(q),
        answer=digest,
        graphs=graph,
        archived_answer=old,
        rails=rails,
    )
    if t is not None:
        result["trial"] = identity(t)
        cut = fast_cut(src, t, answer)
        result["cut"] = cut
        if folder is None:
            result["pressure"] = bound(src, t, row, book, answer, cut)
    return result


def rebuild(project, exe, stamps, geom, data):
    exe = exe.resolve(strict=True)
    solver = sha(exe)
    n = project / "physical/supply/network"
    old, manifest = archive(n, stamps["source"])
    src, book, rows = cases(
        n / "source.json", n / "trials.json", n / "library", "repair"
    )
    assess(src)
    regs = profile()
    forks = branch_rows(geom, stamps, data, rows)
    records = []
    for pitch in GRIDS:
        folder = project / str(pitch)
        r = read(folder / "report.json")
        need(
            r["source_sha256"] == stamps["source"]
            and r["grid_um"] == pitch
            and r["refine"] == 4
            and r["engine"] == old
            and r["routes_sha256"] == stamps["baseline_routes"],
            "primary provenance",
        )
        ref = dict(request=r["request_sha256"], answer=r["matrix_sha256"])
        item = solve(src, None, None, book, regs, pitch, exe, solver, folder, ref)
        records.append(dict(shape="original", index=None, **item))
        network = n / "bank" / str(pitch)
        receipt = read(network / "receipt.json")
        need(
            receipt["exe"] == old
            and receipt["trials"] == stamps["trial_file"]
            and receipt["source"] == stamps["source"]
            and receipt["stage"] == "repair"
            and receipt["book"] == sha(n / PARTS)
            and receipt["pitch_um"] == pitch,
            "network provenance",
        )
        for i, ((t, row), fork, ref) in enumerate(
            zip(rows, forks, receipt["cases"], strict=True)
        ):
            need(
                ref["index"] == i
                and ref["key"] == row["access"]["key"]
                and ref["trial"] == identity(t)
                and ref["route"] == row["review"]["routes_sha256"]
                and ref["previous"] == row["original_route"],
                "repair provenance",
            )
            for shape, sample, origin in [
                ("repair", row, network / str(i)),
                ("side", fork, None),
            ]:
                try:
                    item = solve(
                        src, t, sample, book, regs, pitch, exe, solver, origin, ref
                    )
                except Exception as exc:
                    raise ValueError(f"{shape}/{i}/{pitch}: {exc}") from exc
                records.append(dict(shape=shape, index=i, **item))
    need(
        sha(exe) == solver
        and sha(n / "manifest.json") == manifest
        and sha(n / "trials.json") == stamps["trial_file"]
        and sha(n / "source.json") == stamps["source"],
        "input drift",
    )
    return dict(
        schema="JointSupplyReplay/1",
        source=stamps["source"],
        receipt=stamps["receipt"],
        trials=stamps["trial_file"],
        geometry=identity(geom),
        archives=stamps["archives"],
        manifest=manifest,
        archive_solver=old,
        solver=solver,
        book=REVIEW,
        records=records,
        scope="75 C DC. Per-rail voltage windows are conditional. Endpoints use pressure loads and zero auxiliary current. No thermal solve or operational qualification.",
        adopted=False,
        qualified=False,
        measured=False,
        production=False,
    )


def read_geometry(cache, token, stamps, engine):
    # The trusted caller must supply a seal from its *prior successful* verification.
    # Never infer this seal from a user-editable pair of files in this directory.
    receipt = cache / "verification.json"
    path = cache / "geometry.json"
    need(valid_digest(token) and sha(receipt) == token, "unsealed geometry replay")
    checked = read(receipt)
    inputs = checked["inputs"]
    need(
        checked["schema"] == "SideVerification/1"
        and checked["replay_ok"] is True
        and all(
            checked[k] is False
            for k in ("qualified", "measured", "adopted", "mesh_qualified")
        )
        and inputs["native_engine"] == engine
        and all(inputs[k] == v for k, v in stamps.items() if k != "archives")
        and all(inputs["archives"][k] == v for k, v in stamps["archives"].items())
        and checked["outputs"]["geometry.json"] == sha(path)
        and checked["outputs"]["native.json"] == sha(cache / "native.json"),
        "geometry replay differs",
    )
    geom = read(path)
    native = read(cache / "native.json")
    need(
        native["schema"] == "BranchNative/1"
        and native["engine"] == engine
        and native["comparison_ok"] is True,
        "geometry engine",
    )
    for row, tested in zip(geom["rows"], native["rows"], strict=True):
        need(
            all(row[k] == tested[k] for k in ("index", "trial", "board"))
            and tested["staged"] is True
            and tested["side"]["initial"] == row["sha256"]["guarded"]
            and all(
                tested[k]["match"] is True
                and tested[k]["expected"] == tested[k]["actual"] == row["sha256"][name]
                for k, name in (
                    ("collar", "guarded"),
                    ("side", "side"),
                    ("both", "side"),
                )
            ),
            "geometry/native mismatch",
        )
    need(
        sha(receipt) == token
        and checked["outputs"]["geometry.json"] == sha(path)
        and checked["outputs"]["native.json"] == sha(cache / "native.json"),
        "geometry replay changed",
    )
    return geom


def inputs(pkg, trials, previous, additional):
    # Allow a sealed side replay to be consumed without loading any Gerber or heat tools.
    receipt = read(pkg / "receipt.json")
    source = read(pkg / "source.json")
    design = read(pkg / "design.json")
    t = read(trials)
    entries = receipt["entries"]
    for k, token in entries.items():
        path = (pkg / k).resolve(strict=True)
        need(
            path.is_relative_to(pkg.resolve()) and sha(path) == token,
            "package entry " + k,
        )
    need(
        receipt["schema"] == "ReviewPackage/1"
        and all(receipt[k] is False for k in ("qualified", "measured", "production"))
        and receipt["board"] == source["key"] == design["key"] == t["baseline"]
        and entries["source.json"] == t["source_sha256"]
        and source["board"] == design["board"]
        and source["routes"] == design["routes"]
        and identity(source["routes"])
        == t["routes_sha256"]
        == source["timing"]["routes_sha256"],
        "package identity",
    )
    data = read(additional)
    old = read(previous)
    need(
        old["schema"] == "BranchComparison/1"
        and data["parent"] == identity(old)
        and old["trials"] == data["trials"] == identity(t)
        and old["source"] == data["source"] == t["source_sha256"]
        and old["engine"] == data["engine"],
        "branch archive identity",
    )
    return dict(
        source=t["source_sha256"],
        receipt=sha(pkg / "receipt.json"),
        baseline_routes=t["routes_sha256"],
        design=entries["design.json"],
        trial_file=sha(trials),
        trials=identity(t),
        thermal_engine=old["engine"],
        archives=dict(previous=sha(previous), additional=sha(additional)),
    ), data


def verify(project, exe, previous, additional, *, scratch=None, cache=None, seal=None):
    """Rebuild from immutable inputs, optionally reuse a pinned SideVerification/1."""
    pkg = project / "cold/initial/package"
    trials = project / "physical/supply/network/trials.json"
    stamps, data = inputs(pkg, trials, previous, additional)
    need((cache is None) == (seal is None), "geometry cache needs a seal")
    if cache is None:
        import verify_side_058 as branch

        geom = branch.geometry(pkg, trials, previous, additional, scratch=scratch)
    else:
        geom = read_geometry(cache, seal, stamps, sha(exe))
    result = rebuild(project, exe, stamps, geom, data)
    need(
        stamps == inputs(pkg, trials, previous, additional)[0],
        "package or archive changed",
    )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for n in ("project", "exe", "previous", "additional", "out"):
        parser.add_argument(n, type=Path)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--seal")
    p = parser.parse_args()
    dest = p.out
    need(not dest.exists() and not dest.is_symlink(), "refuse to replace output")
    dest.parent.mkdir(parents=True, exist_ok=True)
    report = verify(
        p.project,
        p.exe,
        p.previous,
        p.additional,
        scratch=dest.parent,
        cache=p.cache,
        seal=p.seal,
    )
    with dest.open("xb") as f:
        f.write(canon(report) + b"\n")
    print(len(report["records"]), sha(dest))
