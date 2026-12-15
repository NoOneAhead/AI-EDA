"""Replay topology proposals, rebuild placements and count physical open nets."""

from hashlib import sha256
from pathlib import Path
from math import dist
from tempfile import TemporaryDirectory
from copy import deepcopy
from common_024 import enc, run, save, sha
from thermal_gate_055 import read
from supply_trials_056 import need
from copper_graph_042 import copper_graph
import supply_layout_056 as layout
from supply_deck_056 import batch
from collections import Counter


def copper(deck, routes):
    parts = {}
    for p in deck["parts"]:
        pads = layout.pose(p, *p["at"], p["rot"])["pads"]
        pins = {}
        for k, _, _, _, tag in p["package"]["sites"]:
            x, y, size, _ = pads[p["id"] + "." + k]
            pins[k] = dict(
                net=p["bind"].get(k),
                at_um=[x, y],
                size_um=[2 * d for d in size],
                land=p["package"]["lands"][tag],
            )
        parts[p["id"]] = dict(placement={"face": "T"}, pins=pins)
    return copper_graph(deck, routes, parts, incomplete=True)


def digest(v):
    return sha256(enc(v)).hexdigest()


def witness(deck, proposal, row, record):
    need(
        row["trial"] == digest(proposal)
        and not row["qualified"]
        and not row["adopted"],
        "proposal binding",
    )
    schematic = proposal["schematic"]
    ids = [schematic[k] for k in ("bom", "nets", "nc")]
    erc = row["erc"]
    need(
        erc["schematic_sha256"] == digest(ids)
        and erc["binding"] == "exact"
        and erc["parts"] == len(ids[0])
        and erc["nets"] == len(ids[1])
        and erc["nc"] == len(ids[2])
        and erc["terminals"] == record["all_terminals"],
        "coverage",
    )
    position = row["placement"]
    cost = position["search_cost"]
    need(
        position["board"] == deck
        and not position["accepted"]
        and not position["uses_old_routes"]
        and cost["ceiling"] == deck["budget"]
        and 0 < cost["poses"] + cost["pairs"] <= cost["ceiling"],
        "placement or budget",
    )
    f = row["fanout"]
    pending = dict(deck, probes=[])
    graph = copper(pending, f["routes"])
    need(
        f["open"] == graph["open"]
        and len(ids[1]) - len(graph["open"]) == f["connected"]
        and sum(f["counts"].values()) == f["expanded"] <= 350000
        and all(0 <= n <= deck["budget"] for n in f["counts"].values()),
        "connectivity or budget",
    )
    contacts = {}
    for p in deck["parts"]:
        contacts.update(layout.pose(p, *p["at"], p["rot"])["pads"])
    from supply_paths_056 import paths

    explicit = paths(proposal, row, contacts)
    if row["status"] == "ROUTED_GEOMETRY_ONLY":
        need(
            explicit["all_mandatory"]
            and all(g["explicit"] for g in explicit["ground"]),
            "missing explicit local route",
        )
    links = Counter(
        (b["capacitor"], pin, b["near_um"], b["max_route_um"])
        for b in proposal["bypass_banks"]
        for pin in b["supply_contacts"]
    )
    need(
        links
        == Counter(
            (b["from"], b["to"], b["radius_um"], b["trace_limit_um"])
            for b in f["bypass"]
        ),
        "omitted bank path",
    )
    for b in f["bypass"]:
        direct = dist(contacts[b["from"]][:2], contacts[b["to"]][:2])
        need(
            abs(direct - b["center_um"]) < 1e-7
            and direct <= b["radius_um"]
            and b["ok"]
            == (b["trace_um"] is not None and b["trace_um"] <= b["trace_limit_um"]),
            "bypass trace",
        )
    passed = (
        not graph["open"]
        and not graph["floating"]
        and not f["missed"]
        and all(t["ok"] for t in f["bypass"] + f["clock"])
    )
    need(
        passed == f["ok"] and (row["status"] == "FANOUT_INCOMPLETE") == (not passed),
        "misreported convergence",
    )
    final = None
    if row["status"] == "ROUTED_GEOMETRY_ONLY":
        access = row["access"]
        need(
            access["ok"]
            and not access["missing"]
            and set(deck["probes"]) <= set(access["board"]["probes"])
            and row["review"]["routes_sha256"] == digest(access["routes"]),
            "access witness",
        )
        final = copper(access["board"], access["routes"])
        need(final["status"] == "CONNECTED", "post-probe copper")
    return dict(
        status=row["status"],
        board_sha256=digest(deck),
        netlist=erc,
        unverified=record["unresolved"],
        placements=cost,
        connected=f["connected"],
        connectivity=graph,
        explicit=explicit,
        budget=deck["budget"],
        expanded=f["expanded"],
        counts=f["counts"],
        missed=f["missed"],
        final=final,
        failed_bypass=[b for b in f["bypass"] if not b["ok"]],
        copper_sha256=digest(f["routes"]),
    )


def corruption(deck, proposal, row, record):
    errors = []
    for name, edit in {
        "board": lambda a: a["placement"]["board"]["parts"][0]["at"].__setitem__(0, -1),
        "source_bank": lambda a: a["fanout"]["bypass"].pop(),
        "claim": lambda a: a["fanout"].update(connected=a["fanout"]["connected"] + 1),
        "stale": lambda a: a.update(trial=""),
        "approval": lambda a: a.update(qualified=True),
        "netlist": lambda a: a["erc"].update(terminals=1),
    }.items():
        altered = deepcopy(row)
        edit(altered)
        try:
            witness(deck, proposal, altered, record)
        except ValueError:
            errors.append(name)
        else:
            raise ValueError("accepted " + name)
    return errors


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
    output = folder / "trials.json"
    if exe is not None:
        need(engine == sha(exe), "ECO engine")
        folder.mkdir()
        save(output, run(req, exe=exe))
    data = read(output)
    need(
        data["eligible_count"] == 0
        and data["routes_sha256"] == src["timing"]["routes_sha256"]
        and all(t["eligible_for_board"] is False for t in data["alternatives"]),
        "invalidated prior proofs",
    )
    rows = []
    with TemporaryDirectory() as name:
        stage = Path(name)
        index = batch(path, output, Path("library/hdi"), stage)
        for i, (row, t, r) in enumerate(
            zip(data["layout"], data["alternatives"], index["reports"], strict=True)
        ):
            d = read(stage / r["deck"])
            result = witness(d, t, row, r)
            q = dict(
                op="check", board=dict(d, probes=[]), routes=row["fanout"]["routes"]
            )
            reply = folder / f"check-{i}.json"
            if exe is not None:
                save(reply, run(q, exe=exe, strict=False))
            check = read(reply)
            need(
                check["geometry_drc"]
                and check["open"] == result["connectivity"]["open"]
                and check["ok"] == (not check["open"]),
                "independent DRC discrepancy",
            )
            rows.append(
                dict(
                    **result,
                    controls=corruption(d, t, row, r) if i == 0 else [],
                    check_request=digest(q),
                    check_result=sha(reply),
                    substitutions=t["substitutions"],
                )
            )
    return dict(
        schema="PowerFanout/1",
        revision=receipt["revision"],
        engine=engine,
        board=src["key"],
        source_sha256=sha(path),
        request_sha256=digest(req),
        response_sha256=sha(output),
        method_sha256=sha(__file__),
        trials=rows,
        adopted=False,
        scope="Independent candidate geometry and copper partitions. Regulator current sharing, dynamic conditions and thermal limits remain separate. Incomplete fanout stops before test access.",
    )
