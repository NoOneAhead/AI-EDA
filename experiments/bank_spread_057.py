"""Top-layer, existing-centreline thermal neck proposals; no solved or adopted board."""

from copy import deepcopy
from math import dist, floor
import shapely as sh
import fit_fab_057 as fab
import bank_heat_057 as base
from supply_trials_056 import need
from bank_pressure.selection import select, identity
from thermal_corner_053 import bind
from common_024 import save
from thermal_gate_055 import read


def guard(a, t):
    """Geometry domain of this screening algorithm, not a global board rule."""
    b = a["board"]
    fields = set(
        "budget copper dielectric gap grid ground line locked max_height min_finished_um npth pairs parts planes probes process rules size strategy through_um".split()
    )
    need(
        set(b) == fields
        and len(b["size"]) == 2
        and all(type(x) is int and x > 0 for x in b["size"]),
        "unsupported board outline",
    )
    need(
        len(b["copper"]) == 4
        and len(b["dielectric"]) == 3
        and all(type(x) is int and x > 0 for x in b["copper"] + b["dielectric"])
        and set(b["planes"]) == {"2", "3"}
        and len(set(b["planes"].values())) == 2
        and b["ground"] in b["planes"].values(),
        "unsupported plane stack",
    )
    need(
        b["process"] == "ML23"
        and not b["npth"]
        and type(b["grid"]) is int
        and b["grid"] > 0
        and len(b["through_um"]) == 3,
        "unsupported process",
    )
    need(
        not b["pairs"] and not b["rules"]["clearance"] and not b["rules"]["exclusion"],
        "unsupported coupled or special clearance",
    )
    need(
        a["ok"] is True
        and not a["open"]
        and not a["missing"]
        and all(a[k] is False for k in ["qualified", "measured", "cam"]),
        "invalid incumbent",
    )
    schematic = t["schematic"]
    need(
        len(a["routes"]) == len(schematic["nets"])
        and {r["net"] for r in a["routes"]} == set(schematic["nets"]),
        "ambiguous conductor",
    )
    parts = {p["id"]: p["mpn"] for p in b["parts"]}
    need(parts == schematic["bom"] and len(parts) == len(b["parts"]), "ambiguous BOM")
    roles = {f"{p['id']}.{k}": n for p in b["parts"] for k, n in p["bind"].items() if n}
    expected = {p: n for n, pins in schematic["nets"].items() for p in pins}
    need(
        roles == expected and len(roles) == sum(map(len, schematic["nets"].values())),
        "terminal assignment",
    )
    for r in a["routes"]:
        need(all(1 <= s[2] <= 4 for s in r["lines"]), "line layer")
        need(
            all(
                type(w) is int
                and w > 0
                and k.isdigit()
                and k == str(int(k))
                and int(k) < len(r["lines"])
                for k, w in r.get("width_um", {}).items()
            ),
            "width map",
        )
        for v in r["vias"]:
            need(
                not v["nfp"]
                and v["drill"] == "through"
                and not v["vip"]
                and not v["backdrill"]
                and (v["first"], v["last"]) == (1, 4)
                and [v[k] for k in ("tool", "finished", "land")] == b["through_um"],
                "unsupported hole",
            )
    need(
        t["status"] == "UNKNOWN" and t["eligible_for_board"] is False,
        "invalid trial status",
    )


def features(a, pads, mask, nets):
    for pin, mark in pads.items():
        yield nets[pin], fab.fab.rb.geometry(mark), 0, False
        yield nets[pin], fab.fab.rb.geometry(mask[pin]), 0, True
    for r in a["routes"]:
        for via in r["vias"]:
            yield r["net"], sh.Point(via["at"]), via["land"] / 2, False
        if r["probe"] and r["probe"][1] == 1:
            yield r["net"], sh.Point(r["probe"][0]), 250, False
    for brush, layer, net in fab.lines(a):
        if layer == 1:
            yield net, sh.LineString(brush[4:]), brush[2] / 2, False


def options(a, heat, hot):
    b = a["board"]
    pads, mask, _, nets, *_ = fab.marks(a)
    allowed = set(b["planes"].values()) & set(b["rules"]["width_um"]) - set(b["locked"])
    blocked = {n for p in b["pairs"] for n in p[:2]}
    allowed -= blocked
    runs = {r["net"]: r for r in a["routes"]}
    world = list(features(a, pads, mask, nets))
    plans = []
    for pin, w in heat.items():
        n = nets[pin]
        if n not in allowed or w <= 0:
            continue
        r = runs[n]
        center = pads[pin][4]
        anchor = fab.fab.rb.geometry(pads[pin])
        drills = {
            tuple(v["at"])
            for v in r["vias"]
            if v["first"] == 1 and v["last"] == len(b["copper"]) and not v.get("nfp")
        }
        adj = fab.graph(r)
        for i, (u, v, layer) in enumerate(r["lines"]):
            if (
                layer != 1
                or center not in (tuple(u), tuple(v))
                or (u[0] != v[0] and u[1] != v[1])
            ):
                continue
            tip = tuple(u if tuple(v) == center else v)
            direct = tip in drills
            if not direct and not drills.intersection(adj[tip]):
                continue
            width = r.get("width_um", {}).get(str(i), b["rules"]["width_um"][n])
            cap = b["rules"]["power"]["spread_max_um"]
            axis = sh.LineString([u, v])
            for k, s, radius, is_mask in world:
                gap = axis.distance(s) - radius
                if k == n:
                    if is_mask or gap <= width / 2:
                        continue
                    # A top connection already bonded through the same exposed
                    # ground pad cannot cross a protected supply cut.
                    if n == b["ground"] and anchor.distance(s) <= radius:
                        continue
                cap = min(cap, 2 * (gap - (75 if is_mask else b["gap"])))
            limit = 10 * floor((cap + 1e-8) / 10)
            if limit <= width:
                continue
            plans.append(
                dict(
                    pin=pin,
                    net=n,
                    index=i,
                    watts=w,
                    from_um=width,
                    to_um=limit,
                    length_um=dist(u, v),
                    distance_um=dist(hot, center),
                    direct=direct,
                    centreline_squares_saved=dist(u, v) * (1 / width - 1 / limit),
                )
            )
    return sorted(
        plans,
        key=lambda p: (
            p["distance_um"],
            -p["watts"],
            -p["centreline_squares_saved"],
            p["net"],
            p["index"],
        ),
    )


def candidate(a, proposal, hot, heat, exe=None, mode="both"):
    """Nearest backed, straight outlet per candidate plane. Existing holes only."""
    need(mode in ("both", "ground", "positive"), "mode")
    guard(a, proposal)
    traces = options(a, heat, hot)
    stage = deepcopy(a)
    rows = {r["net"]: r for r in stage["routes"]}
    changed = set()
    choices = []
    for e in traces:
        n = e["net"]
        if mode != "both" and (mode == "ground") != (n == a["board"]["ground"]):
            continue
        if n in changed:
            continue
        rows[n].setdefault("width_um", {})[str(e["index"])] = e["to_um"]
        choices.append(e)
        changed.add(n)
    need(choices, "no edits")
    for old, new in zip(a["routes"], stage["routes"], strict=True):
        need(
            {k: v for k, v in old.items() if k != "width_um"}
            == {k: v for k, v in new.items() if k != "width_um"},
            "incidence",
        )
    paths = fab.path_check(stage, proposal)
    need(paths["within"], "bank bypass")
    preflight = fab.audit(stage, exe)
    need(
        not preflight["open_review"],
        "geometry blocked: " + repr(preflight["open_review"]),
    )
    # Never retain a previous access decision for the changed geometry.
    return stage["routes"], dict(
        edits=choices,
        preflight=preflight,
        links=paths,
        prior=identity(a["routes"]),
        candidate=identity(stage["routes"]),
        qualified=False,
        adopted=False,
        open=[
            "both source cuts",
            "matrix extraction",
            "thermal replay",
            "actual CAM",
            "operating demand",
            "soldering",
            "measured",
        ],
    )


def propose(src, obj, book, folder, profile=None, exe=None, mode="both"):
    profile = base.DEFAULT if profile is None else base.DEFAULT | profile
    for j, (t, row) in enumerate(zip(obj["alternatives"], obj["layout"], strict=True)):
        x = select(t, row, "repair")
        inputs = list(base.requests(src, t, row, book, profile))
        proof = [
            base.validate(
                src, t, book, m, z, read(folder / f"case-{j * 16 + i}" / "answer.json")
            )
            for i, (m, z) in enumerate(inputs)
        ]
        worst = base.summary(proof)
        need(worst["complete"], "not converged")
        witness = worst["rise_k"]["argmax"]
        before = proof[witness]
        routes, d = candidate(
            x["access"],
            t,
            before["hotspot"][0],
            inputs[witness][1]["conditions"]["watts"],
            exe,
            mode,
        )
        d.update(
            witness=witness,
            hotspot=before["hotspot"],
            board=x["access"]["key"],
            board_digest=identity(x["access"]["board"]),
            trial=row["trial"],
            mode=mode,
        )
        yield j, d, routes, inputs, proof


def shifted(meta, query, report, routes):
    need(
        identity(routes) == report["candidate"]
        and report["prior"] == meta["route"] == identity(query["routes"])
        and report["trial"] == meta["trial"]
        and report["board"] == meta["key"]
        and report["board_digest"] == identity(query["board"]),
        "proposal identity",
    )
    basis = (
        query["conditions"]["basis"].split(" | request-sha256=")[0]
        + " Width proposal only, old routes "
        + report["prior"]
        + "."
    )
    return dict(meta, route=report["candidate"]), bind(
        dict(query, routes=routes, conditions=dict(query["conditions"], basis=basis))
    )


def emit(pkg, trials, reference, folder, profile=None, exe=None, mode="both"):
    src, obj, book = base.inputs(pkg, trials)
    folder.mkdir()
    for j, d, routes, inputs, _ in propose(
        src, obj, book, reference, profile, exe, mode
    ):
        save(folder / f"layout-{j}.json", d)
        for i, (m, z) in enumerate(inputs):
            _, q = shifted(m, z, d, routes)
            save(folder / f"case-{j * 16 + i}" / "request.json", q)


def review(pkg, trials, reference, folder, profile=None, mode="both"):
    src, obj, book = base.inputs(pkg, trials)
    result = []
    for j, d, routes, inputs, proof in propose(
        src, obj, book, reference, profile, None, mode
    ):
        rows = []
        for i, (m, z) in enumerate(inputs):
            meta, q = shifted(m, z, d, routes)
            f = folder / f"case-{j * 16 + i}"
            if (f / "request.json").exists():
                need(identity(read(f / "request.json")) == identity(q), "request")
            data = base.validate(
                src, obj["alternatives"][j], book, meta, q, read(f / "answer.json")
            )
            data["delta_k"] = data["rise_k"] - proof[i]["rise_k"]
            rows.append(data)
        result.append(
            dict(
                report=d,
                baseline=base.summary(proof),
                revision=base.summary(rows),
                rows=rows,
            )
        )
    return result
