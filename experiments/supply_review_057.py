"""Replay the entire supply search. Keep every alternative outside the primary contract."""

from pathlib import Path
from tempfile import TemporaryDirectory
from copy import deepcopy

from common_024 import run, save, sha
from thermal_gate_055 import read
from supply_trials_056 import need
from supply_copper_056 import witness, corruption, copper, digest
from supply_deck_056 import batch
from bank_pressure.selection import select
from bank_pressure.archive import check as check_bundle, pack
from bank_pressure.run import main as extract
import fit_fab_057

LIB = Path("library")


class Checks:
    """Bind cold native checks to the independent reconstruction, including initial DFT."""

    def __init__(self, root, engine, exe):
        self.engine, self.exe, self.root = engine, exe, root
        self.records = {}

    def __call__(self, request):
        key = digest(request)
        if key in self.records:
            return self.records[key]
        file = self.root / ("check-" + key + ".json")
        if self.exe is not None:
            save(file, run(request, exe=self.exe, strict=False))
        answer = read(file)
        need(answer["geometry_drc"] and not answer["qualified"], "native DRC")
        self.records[key] = answer
        return answer

    def inventory(self):
        names = {f"check-{k}.json" for k in self.records}
        need(names == {p.name for p in self.root.glob("check-*.json")}, "surplus check")
        return {k: digest(v) for k, v in self.records.items()}


def charges(deck, row, record):
    data = row["placement"]
    cost = data["search_cost"]
    expected = record["local_position"]
    pairs = poses = 0
    for r, a in zip(data["changes"], expected["changes"], strict=True):
        for k in ("rail", "rotations", "changes", "escape_screen"):
            need(r[k] == a[k], "escape placement or search witness " + k)
        # The native implementation eliminates symmetric poses and caches duplicate
        # pair probes. The exhaustive independent count is therefore an upper bound.
        need(0 < r["pair_trials"] <= a["pair_trials"], "pair probes")
        pairs += r["pair_trials"]
        poses += r["escape_screen"]["new_poses"]
    need(
        cost["ceiling"] == deck["budget"]
        and poses == record["escape_poses"]
        and poses <= cost["poses"]
        and 0 < cost["poses"] + cost["pairs"] <= deck["budget"]
        and (
            (cost["pairs"] == pairs and "reserve_unavailable" not in record)
            if cost["reserve_rejection"] is None
            else (cost["pairs"] >= pairs and "reserve_unavailable" in record)
        ),
        "pose accounting",
    )
    return dict(
        pairs=pairs, escape_poses=poses, reserve=expected["local_search_reserve_um"]
    )


def branch(t, row, src):
    x = select(t, row, "repair")
    if "blocked" in x:
        return dict(blocked=x["blocked"])
    repair = row["repair"]
    access = x["access"]
    need(not repair["qualified"] and not repair["adopted"], "promoted branch")
    need(
        not access["missing"]
        and access["fixture"] == src["fixture"]
        and set(src["board"]["probes"]) <= set(access["board"]["probes"])
        and x["review"]["netlist"] == row["erc"],
        "access or terminals",
    )
    graph = copper(access["board"], access["routes"])
    need(graph["status"] == "CONNECTED", "repaired copper")
    entry = repair["entry"]
    diagonal = repair["diagonal"]
    need(
        entry["expanded"] == sum(a["expanded"] for a in entry["log"])
        and (not diagonal["reason"] or not diagonal["changed"]),
        "search or rollback",
    )
    return dict(
        board=access["key"],
        before=x["original_route"],
        after=x["review"]["routes_sha256"],
        contact_bonds=x["review"]["ground_bonds"],
        aperture_rollback=diagonal["reason"],
        aperture_cost=diagonal["cost"],
        topology=[(q["pitch_um"], q["proved"]) for q in x["final"]["cuts"]],
        entry=entry["selected"],
        expanded=entry["expanded"],
        copper=graph,
    )


def negatives(t, row, src, deck, record):
    errors = []
    for name, edit in {
        "spent": lambda x: x["placement"]["search_cost"].update(poses=0),
        "screen": lambda x: x["placement"]["changes"][0].pop("escape_screen"),
        "rotation": lambda x: x["placement"]["changes"][0]["changes"][0].update(rot=-1),
        "pairs": lambda x: x["placement"]["changes"][0].update(pair_trials=-1),
    }.items():
        altered = deepcopy(row)
        edit(altered)
        try:
            charges(deck, altered, record)
        except (ValueError, KeyError):
            errors.append(name)
        else:
            raise ValueError("accepted " + name)
    if "final" in row.get("repair", {}):
        for name, edit in {
            "unearned": lambda x: x.update(adopted=True),
            "fixture": lambda x: x["access"].update(fixture=None),
            "route": lambda x: x["access"]["routes"].pop(),
            "cross": lambda x: x["final"].update(route_sha256=""),
            "omitted": lambda x: x["final"]["cuts"].pop(),
        }.items():
            altered = deepcopy(row)
            edit(altered["repair"])
            try:
                branch(t, altered, src)
            except (ValueError, KeyError):
                errors.append(name)
            else:
                raise ValueError("accepted " + name)
    return errors


def inspect(path, output, checks):
    src = read(path)
    data = read(output)
    need(
        data["eligible_count"] == 0
        and data["baseline"] == src["key"]
        and data["routes_sha256"] == src["timing"]["routes_sha256"]
        and all(t["eligible_for_board"] is False for t in data["alternatives"]),
        "invalidated prior proofs",
    )
    rows = []
    with TemporaryDirectory() as name:
        stage = Path(name)
        index = batch(path, output, LIB / "hdi", stage, escape=True)
        for i, (row, t, r) in enumerate(
            zip(data["layout"], data["alternatives"], index["reports"], strict=True)
        ):
            d = read(stage / r["deck"])
            cost = charges(d, row, r)
            result = witness(d, t, row, r)
            req = dict(
                op="check", board=dict(d, probes=[]), routes=row["fanout"]["routes"]
            )
            check = checks(req)
            need(
                check["open"] == result["connectivity"]["open"]
                and check["ok"] == (not check["open"]),
                "independent DRC discrepancy",
            )
            rows.append(
                dict(
                    **result,
                    controls=corruption(d, t, row, r) if i == 0 else [],
                    repair_controls=negatives(t, row, src, d, r),
                    check_request=digest(req),
                    check_result=digest(check),
                    substitutions=t["substitutions"],
                    search=cost,
                    trial=row["trial"],
                    repair=branch(t, row, src),
                )
            )
    return rows


def review(pkg, folder, engine, exe=None):
    path = pkg / "source.json"
    src = read(path)
    receipt = read(pkg / "receipt.json")
    need(
        sha(path) == receipt["entries"]["source.json"]
        and receipt["board"] == src["key"],
        "identity",
    )
    req = dict(
        op="mcu_supply_trials",
        source_json=path.read_bytes().decode(),
        place_and_route=True,
        detail=True,
    )
    archive = folder / "network"
    if exe is not None:
        need(engine == sha(exe), "ECO engine")
        folder.mkdir()
        with TemporaryDirectory() as tmp:
            trial = Path(tmp) / "trials.json"
            save(trial, run(req, exe=exe))
            out = Path(tmp) / "bank"
            extract(path, trial, LIB, exe, out, "repair", False)
            pack(path, trial, LIB, out, archive, directory=True)
    output = archive / "trials.json"
    checks = Checks(folder, engine, exe)
    rows = inspect(path, output, checks)
    fab = fit_fab_057.report(path, output, checks, mutate=True)
    manifest = sha(archive / "manifest.json")
    proof = check_bundle(archive, manifest, solver_sha256=engine)
    need(
        proof["source_sha256"] == sha(path)
        and proof["trials_sha256"] == sha(output)
        and proof["cases"] == len(rows)
        and sha(archive / "library/mcu_fit56/parts.json")
        == sha(LIB / "mcu_fit56/parts.json"),
        "current design or matrix provenance",
    )
    numerical = read(archive / "bank/report.json")
    for row, projection, case in zip(
        rows, fab["results"], numerical["results"], strict=True
    ):
        need(projection["trial"] == row["trial"], "fab ordering")
        r = row["repair"]
        if "blocked" in r:
            need("status" in case, "rejected trial scored")
        else:
            need(
                r["after"] == projection["repair"]["route_sha"] == case["route"]
                and r["before"] == projection["initial"]["route_sha"]
                and r["board"] == case["key"]
                and case["ordered_all_splits"] == all(y for _, y in r["topology"]),
                "stale repair evidence",
            )
    return dict(
        schema="PowerFanout/2",
        revision=receipt["revision"],
        engine=engine,
        board=src["key"],
        source_sha256=sha(path),
        request_sha256=digest(req),
        response_sha256=sha(output),
        method_sha256=sha(__file__),
        manifest_sha256=manifest,
        checks=checks.inventory(),
        fabrication=fab,
        numerical=proof,
        trials=rows,
        adopted=False,
        scope="Alternative geometry, projected manufacturing and DC pressure only. No change to the manufactured design or product acceptance.",
    )
