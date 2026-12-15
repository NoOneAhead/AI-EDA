"""Offline replay of a frozen public thermal archive and native candidate geometry."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path

from common_024 import save, sha
from bank_pressure.selection import identity
from thermal_gate_055 import read
from supply_trials_056 import need
import compact_heat_058 as compact
import energy_heat_058 as energy
import mesh_controls_058 as faults
import mesh_heat_058 as mesh
import native_heat_058 as native

# Transport seals for immutable inputs only. No result or output geometry
# digest is used for generating proposals or assigning physical credit.
SEALS = {
    "previous": "bdeaf142bb9f248c62f60375166d78bb778ff8a81d2bd184fd7be53a564b8c31",
    "additional": "dcbf87ecebfdc10cee6fabd5454d91e1d39ec6eacce18fd47c8714438f023100",
    "responses": "a4f783c56daa22762912249789edb8e2e7cf7fd8d1517f5d0062144c2f7220b9",
}
ARCHIVE_ENGINE = "24fd179d0200104af26bd9245d13f2a3d1015043a930054678f16cb916f07841"


def package(pkg, trials):
    receipt = read(pkg / "receipt.json")
    need(
        receipt["schema"] == "ReviewPackage/1"
        and all(receipt[k] is False for k in ("measured", "production", "qualified")),
        "package scope",
    )
    entries = receipt["entries"]
    revision_keys = (
        "request.json",
        "design.json",
        "schematic.json",
        "cam/manifest.json",
    )
    need(
        set(revision_keys) <= entries.keys()
        and identity([entries[k] for k in revision_keys]) == receipt["revision"],
        "package revision",
    )
    for name, token in entries.items():
        path = (pkg / name).resolve(strict=True)
        need(
            path.is_relative_to(pkg.resolve()) and sha(path) == token,
            "package entry " + name,
        )
    need(
        read(pkg / "cam/manifest.json")
        == {
            k[4:]: v
            for k, v in entries.items()
            if k.startswith("cam/") and k != "cam/manifest.json"
        },
        "CAM inventory",
    )
    src = read(pkg / "source.json")
    design = read(pkg / "design.json")
    t = read(trials)
    need(
        sha(pkg / "design.json") == entries["design.json"]
        and sha(pkg / "source.json") == entries["source.json"] == t["source_sha256"],
        "source package hashes",
    )
    need(
        src["key"]
        == design["key"]
        == t["baseline"]
        == receipt["board"]
        == receipt["source_key"]
        and src["board"] == design["board"]
        and src["routes"] == design["routes"]
        and identity(src["routes"])
        == t["routes_sha256"]
        == src["timing"]["routes_sha256"],
        "package copper",
    )
    return dict(
        revision=receipt["revision"],
        board=src["key"],
        receipt=sha(pkg / "receipt.json"),
        entries=len(entries),
        source=entries["source.json"],
        design=entries["design.json"],
        baseline_routes=t["routes_sha256"],
        trials=identity(t),
        trial_file=sha(trials),
    )


def load(pkg, trials, previous, additional, responses=None):
    stamps = package(pkg, trials)
    files = dict(previous=previous, additional=additional)
    if responses is not None:
        files["responses"] = responses
    hashes = {k: sha(p) for k, p in files.items()}
    for k, path in files.items():
        need(hashes[k] == SEALS[k], "unsealed " + k)
    old = read(previous)
    data = read(additional)
    need(
        old["schema"] == "BranchComparison/1"
        and old["engine"] == data["engine"] == ARCHIVE_ENGINE
        and old["source"] == stamps["source"] == data["source"]
        and old["trials"] == stamps["trials"] == data["trials"]
        and identity(old) == data["parent"],
        "thermal parents",
    )
    fine = None
    if responses is not None:
        fine = read(responses)
        need(
            fine["schema"] == "BranchFine/1"
            and fine["archive"] == identity(data)
            and fine["engine"] == ARCHIVE_ENGINE,
            "fine parents",
        )
    need(hashes == {k: sha(p) for k, p in files.items()}, "archives changed")
    return dict(stamps, archives=hashes, thermal_engine=ARCHIVE_ENGINE), old, data, fine


def collector():
    records = []

    def observe(a, t, record, primary, arms, arm_rows, guarded, proof, side, cert):
        routes = dict(arms=arms, guarded=guarded, side=side)
        hashes = {k: identity(r) for k, r in routes.items()}
        need(
            hashes
            == dict(
                arms=record["route_sha256"],
                guarded=proof["receipt"]["proposed"],
                side=cert["candidate"],
            ),
            "inconsistent observer",
        )
        records.append(
            dict(
                index=record["index"],
                board=a["key"],
                trial=identity(t),
                routes=routes,
                sha256=hashes,
            )
        )

    return records, observe


def copper(summary, records):
    need(
        [r["index"] for r in records] == list(range(len(summary["rows"])))
        and all(
            r["sha256"] == s["routes"]
            and r["board"] == s["board"]
            and r["trial"] == s["trial"]
            for r, s in zip(records, summary["rows"], strict=True)
        ),
        "mixed geometry",
    )
    return dict(
        schema="BranchCopper/1",
        source=summary["source"],
        trials=summary["trials"],
        archive=summary["archive"],
        rows=records,
        qualified=False,
        adopted=False,
    )


def geometry(pkg, trials, previous, data, *, scratch=None):
    """Return the same four triples without invoking the native executable."""
    _, old, batch, _ = load(pkg, trials, previous, data)
    records, observe = collector()
    result = compact.reconstruct(
        pkg, trials, old, batch, scratch=scratch, observe=observe
    )
    return copper(result, records)


def verify(pkg, trials, exe, previous, additional, responses, out):
    stamps, prior, extra, finer = load(pkg, trials, previous, additional, responses)
    exe = exe.resolve(strict=True)
    out.mkdir(parents=True, exist_ok=True)
    outputs = ("thermal", "native", "geometry", "fine", "capacity", "verification")
    required = [
        exe,
        trials,
        previous,
        additional,
        responses,
        *[pkg / k for k in ("source.json", "design.json", "receipt.json")],
    ]
    for k in outputs:
        p = out / (k + ".json")
        need(
            not p.is_symlink()
            and not p.resolve().is_relative_to(pkg.resolve())
            and all(p.resolve() != f.resolve() for f in required),
            "output overlaps input",
        )
    records, observe = collector()
    summary, native_report = native.audit(
        pkg, trials, prior, extra, exe, scratch=out, controls=True, collector=observe
    )
    geoms = copper(summary, records)
    # Keep rejected paths even when geometry reproduction fails.
    for name, item in (
        ("thermal", summary),
        ("native", native_report),
        ("geometry", geoms),
    ):
        save(out / (name + ".json"), item)
    generated = list(
        mesh.jobs(pkg, trials, extra, summary, [r["routes"]["side"] for r in records])
    )
    fine = mesh.review(pkg, trials, summary, generated, finer)
    fine["negative_tests"] = faults.verify(pkg, trials, summary, generated, finer)
    save(out / "fine.json", fine)
    capacity = energy.review(pkg, trials)
    capacity["negative_tests"] = energy.controls()
    save(out / "capacity.json", capacity)
    checks = {
        "native": [ctrl["name"] for ctrl in native_report["controls"] if ctrl["ok"]],
        "fine": fine["negative_tests"],
        "capacity": capacity["negative_tests"],
    }
    counts = {k: len(set(v)) for k, v in checks.items()}
    states = Counter()
    for group in native_report["states"].values():
        states.update(group)
    thermal = dict(states)
    local = dict(Counter(r["status"] for r in fine["observations"]))
    n = native_report["counts"]
    need(
        n["prior_responses"] == n["current_responses"] == 384
        and sum(states.values()) == 768
        and fine["inventory"] == {"full": 64, "local": 28}
        and sum(local.values()) == 92,
        "thermal denominator",
    )
    need(
        package(pkg, trials)
        == {k: v for k, v in stamps.items() if k not in {"archives", "thermal_engine"}}
        and sha(exe) == native_report["engine"]
        and all(
            sha(p) == stamps["archives"][k]
            for k, p in (
                ("previous", previous),
                ("additional", additional),
                ("responses", responses),
            )
        ),
        "input drift",
    )
    success = (
        native_report["comparison_ok"]
        and n["comparison_calls"] == 12
        and counts == {"native": 21, "fine": 17, "capacity": 6}
    )
    files = {k + ".json": sha(out / (k + ".json")) for k in outputs[:-1]}
    result = dict(
        schema="SideVerification/1",
        replay_ok=success,
        scope="Archive replay and native geometry agreement only. Thermal exceedances and open limits retained.",
        inputs=dict(stamps, native_engine=native_report["engine"]),
        outputs=files,
        geometry=n,
        counts=dict(thermal=thermal, fine=local),
        negative_tests=counts,
        operating_boundary="UNKNOWN",
        mesh_qualified=False,
        qualified=False,
        measured=False,
        adopted=False,
    )
    save(out / "verification.json", result)
    need(
        read(out / "verification.json") == result
        and all(sha(out / k) == v for k, v in files.items()),
        "output drift",
    )
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("pkg", "trials", "exe", "previous", "additional", "responses", "out"):
        parser.add_argument(name, type=Path)
    result = verify(**vars(parser.parse_args()))
    print(
        json.dumps(
            {
                k: result[k]
                for k in (
                    "replay_ok",
                    "geometry",
                    "counts",
                    "negative_tests",
                    "qualified",
                )
            },
            allow_nan=False,
        )
    )
    if not result["replay_ok"]:
        raise SystemExit(1)
