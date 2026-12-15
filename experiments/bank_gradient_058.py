"""Protected second heat-source optimization on individually signed copper revisions."""

from collections import Counter
from copy import deepcopy
from math import dist, pi
from itertools import combinations

import shapely as sh
import fit_fab_057 as fab
import bank_heat_057 as base
import bank_spread_057 as spread
import bank_outlet_057 as outlet
from common_024 import save, sha
from thermal_gate_055 import read
from supply_trials_056 import need
from bank_pressure.selection import identity
from thermal_corner_053 import bind

K_CU = 390.0


def path_model(a, pad, edit):
    """A local ranking surrogate, not a bound. Stop at first through-via wall."""
    b = a["board"]
    [r] = [r for r in a["routes"] if r["net"] == edit["net"]]
    source = pad[4]
    x, y, _ = r["lines"][edit["index"]]
    end = tuple(y if tuple(x) == source else x)
    need(source in (tuple(x), tuple(y)) and source != end, "stale edit")
    [plane] = [int(layer) for layer, n in b["planes"].items() if n == r["net"]]
    axial = (
        sum(b["dielectric"][: plane - 1])
        + sum(b["copper"][1 : plane - 1])
        + (b["copper"][0] + b["copper"][plane - 1]) / 2
    )
    topo = {
        tuple(v["at"]): v
        for v in r["vias"]
        if v["first"] == 1 and v["last"] == len(b["copper"]) and not v["nfp"]
    }
    pads, _, _, nets, *_ = fab.marks(a)
    metal = sh.union_all(
        [
            fab.fab.rb.geometry(mark)
            for name, mark in pads.items()
            if nets[name] == r["net"]
        ]
        + [sh.Point(at).buffer(v["land"] / 2, quad_segs=32) for at, v in topo.items()]
    )

    def first(u, v):
        axis = sh.LineString([u, v])
        taps = [p for p in topo if axis.covers(sh.Point(p)) and p != u]
        return min(taps, key=lambda p: dist(p, u), default=None)

    def exposed(u, v):
        return sh.LineString([u, v]).difference(metal).length

    def width(i):
        return r.get("width_um", {}).get(str(i), b["rules"]["width_um"][r["net"]])

    need(edit["from_um"] == width(edit["index"]), "stale width")
    via = first(source, end)
    next_arm = None
    rest = 0.0
    if via is not None:
        end = via
    else:
        turns = []
        for i, (u, v, layer) in enumerate(r["lines"]):
            if i == edit["index"] or layer != 1 or end not in (tuple(u), tuple(v)):
                continue
            second = tuple(v if tuple(u) == end else u)
            leg = first(end, second)
            if leg is not None and leg != source:
                turns.append((dist(end, leg), leg, i))
        need(turns, "missing thermal exit")
        _, via, i = min(turns)
        length = exposed(end, via)
        rest = length / width(i)
        next_arm = dict(length_um=length, width_um=width(i))
    copper_length = exposed(source, end)
    h = topo[via]
    area = pi * (h["tool"] ** 2 - h["finished"] ** 2) / 4
    need(area > 0 and copper_length > 0, "degenerate thermal neck")
    via_r = axial / (K_CU * area * 1e-6)
    sheet = 1 / (K_CU * b["copper"][0] * 1e-6)

    def path_r(w):
        return via_r + sheet * (rest + copper_length / w)

    return dict(
        **edit,
        via=list(via),
        first_leg_um=dist(source, end),
        exposed_um=copper_length,
        turn=next_arm,
        through_depth_um=axial,
        barrel_k_w=via_r,
        before_k_w=path_r(edit["from_um"]),
        after_k_w=path_r(edit["to_um"]),
        dr_dw_k_w_um=-sheet * copper_length / edit["from_um"] ** 2,
    )


def options(a, heat, hot_cells):
    """Only pad-overlap hot sources. No nearest distant pin or coordinate preferences."""
    pads = fab.marks(a)[0]
    votes = Counter()
    samples = {}
    for coord, pitch, layer in hot_cells:
        if layer != 1:
            continue
        cell = sh.box(
            coord[0] - pitch / 2,
            coord[1] - pitch / 2,
            coord[0] + pitch / 2,
            coord[1] + pitch / 2,
        )
        for pin, w in heat.items():
            if w > 0 and cell.intersection(fab.fab.rb.geometry(pads[pin])).area > 0:
                votes[pin] += 1
                samples[pin] = coord
    plans = []
    for pin in sorted(votes, key=lambda p: (-votes[p], -heat[p], p)):
        arms = []
        for e in spread.options(a, {pin: heat[pin]}, samples[pin]):
            if e["pin"] != pin:
                continue
            arms.append(path_model(a, pads[pin], e))
        if not arms:
            continue
        need(
            len({tuple(e["via"]) for e in arms}) == len(arms) <= 4,
            "overlapping branch exit",
        )
        # First legs start together and must diverge geometrically.
        [r] = [r for r in a["routes"] if r["net"] == arms[0]["net"]]
        axes = [sh.LineString(r["lines"][e["index"]][:2]) for e in arms]
        need(
            all(x.intersection(y).length == 0 for x, y in combinations(axes, 2)),
            "overlapping heat arm",
        )
        before = 1 / sum(1 / e["before_k_w"] for e in arms)
        for e in arms:
            e["parallel_gradient_k_w_um"] = (before / e["before_k_w"]) ** 2 * e[
                "dr_dw_k_w_um"
            ]
        for count in range(1, len(arms) + 1):
            for subset in combinations(arms, count):
                after = 1 / sum(
                    1 / e["after_k_w" if e in subset else "before_k_w"] for e in arms
                )
                plans.append(
                    dict(
                        pin=pin,
                        eff_before_k_w=before,
                        eff_after_k_w=after,
                        saved_k_w=before - after,
                        hot_support=votes[pin],
                        total_cases=len(hot_cells),
                        edits=list(subset),
                        screen_only=True,
                    )
                )
    return sorted(plans, key=lambda x: (-x["hot_support"], -x["saved_k_w"], x["pin"]))


def propose(a, trial, analysis, exe=None):
    spread.guard(a, trial)
    routes = deepcopy(a["routes"])
    index = {r["net"]: r for r in routes}
    need(
        len({(e["net"], e["index"]) for e in analysis["edits"]})
        == len(analysis["edits"])
        > 0,
        "duplicate target",
    )
    for e in analysis["edits"]:
        net = e["net"]
        key = str(e["index"])
        r = index[net]
        w = r.get("width_um", {}).get(key, a["board"]["rules"]["width_um"][net])
        need(
            net not in a["board"]["locked"]
            and w == e["from_um"]
            and w < e["to_um"] <= a["board"]["rules"]["power"]["spread_max_um"],
            "locked or stale width",
        )
        r.setdefault("width_um", {})[key] = e["to_um"]
    candidate = dict(a, routes=routes)
    spread.guard(candidate, trial)
    checks = fab.path_check(candidate, trial)
    proof = fab.audit(candidate, exe)
    need(checks["within"] and not proof["open_review"], "bypass or manufacture")
    return routes, dict(
        geometry=proof,
        links=checks,
        route_sha256=identity(routes),
        base_route_sha256=identity(a["routes"]),
        metric=analysis,
        qualified=False,
        adopted=False,
        cuts="REPLAY_REQUIRED",
        thermal="REPLAY_REQUIRED",
    )


def forecast(samples):
    """All declared endpoint comparisons are retained. Choose one geometry per layout."""
    need(set(samples) == {"outlet", "spread"}, "missing structure")
    evaluation = {}
    for name, r in samples.items():
        need(set(r) == {500, 250}, "paired grids")
        totals = {}
        for pitch, rows in r.items():
            info = base.summary(rows)
            need(info["complete"], "nonconverged endpoint")
            need(
                all(
                    item["drop_budget_mv"] >= 0
                    and item["worst_load"]["margin_mv"] >= 0
                    and all(
                        min(
                            i["input_margin_mv"],
                            i["enable_margin_mv"],
                            i["load_margin_ma"],
                        )
                        > 0
                        for i in item["conditional_headroom"].values()
                    )
                    for item in rows
                ),
                "outside conditional supply limits",
            )
            totals[pitch] = info
        evaluation[name] = dict(
            grids=totals,
            minimum_margin_k=min(
                item["thermal_margin_k"] for rows in r.values() for item in rows
            ),
        )
    selected = max(
        evaluation, key=lambda k: (evaluation[k]["minimum_margin_k"], k == "spread")
    )
    return selected, evaluation


def shifted(meta, q, record, routes):
    need(
        record["base_route_sha256"] == meta["route"] == identity(q["routes"])
        and record["route_sha256"] == identity(routes),
        "new branch identity",
    )
    old = q["conditions"]["basis"].split(" | request-sha256=")[0]
    text = old + " Additional local heat path proposal on " + meta["route"] + "."
    return dict(meta, route=record["route_sha256"]), bind(
        dict(q, routes=routes, conditions=dict(q["conditions"], basis=text))
    )


PITCH = (500, 250)


def exact(folder, j, i, m, z, src, t, book):
    path = folder / f"case-{16 * j + i}"
    req = path / "request.json"
    if req.exists():
        need(identity(read(req)) == identity(z), "input replay")
    digest = path / "request.sha256"
    if digest.exists():
        need(
            digest.read_text(encoding="ascii").strip() == identity(z),
            "stale compact request",
        )
    record = base.validate(src, t, book, m, z, read(path / "answer.json"))
    return dict(**record, request=identity(z), answer=sha(path / "answer.json"))


def series(pkg, trials, refs, after):
    """Rebuild all three branches on both grids before any modification."""
    need(
        set(refs) == set(PITCH)
        and set(after) == {"spread", "outlet"}
        and all(set(v) == set(PITCH) for v in after.values()),
        "input grids",
    )
    src, obj, book = base.inputs(pkg, trials)
    streams = [
        spread.propose(src, obj, book, refs[pitch], dict(pitch=pitch))
        for pitch in PITCH
    ]
    for j, prior in enumerate(zip(*streams, strict=True)):
        origin = obj["layout"][j]["repair"]["access"]
        trial = obj["alternatives"][j]
        samples = {name: {} for name in after}
        before = {}
        evidence = {}
        requested = {}
        parents = {}
        sources = {}
        for pitch, (k, edit, wire, inputs, observed) in zip(PITCH, prior, strict=True):
            need(
                j == k
                and len(inputs) == len(observed) == 16
                and base.summary(observed)["complete"],
                "precheck",
            )
            before[pitch] = base.summary(observed)
            evidence[pitch] = dict(
                original=[
                    sha(refs[pitch] / f"case-{16 * j + i}" / "answer.json")
                    for i in range(16)
                ]
            )
            newer, extra = outlet.outlet(dict(origin, routes=wire), trial, edit)
            for name, revision, routes, api in (
                ("spread", edit, wire, spread),
                ("outlet", extra, newer, outlet),
            ):
                need(
                    parents.setdefault(name, identity(routes)) == identity(routes),
                    "cross-grid copper change",
                )
                rows = []
                for i, (m, z) in enumerate(inputs):
                    nm, nz = api.shifted(m, z, revision, routes)
                    checked = exact(after[name][pitch], j, i, nm, nz, src, trial, book)
                    rows.append(checked)
                    requested[name, pitch, i] = (nm, nz)
                samples[name][pitch] = rows
                sources[name] = routes
                evidence[pitch][name] = [row["answer"] for row in rows]
        chosen, table = forecast(samples)
        primary = samples[chosen]
        incumbent = dict(origin, routes=sources[chosen])
        heat = requested[chosen, PITCH[0], 0][1]["conditions"]["watts"]
        need(
            all(
                requested[chosen, p, i][1]["conditions"]["watts"] == heat
                for p in PITCH
                for i in range(16)
            ),
            "different source projection",
        )
        hot = [
            (r["hotspot"][0], pitch, r["hotspot"][1])
            for pitch, rows in primary.items()
            for r in rows
        ]
        shortlist = options(incumbent, heat, hot)
        need(shortlist, "no backed supported hot neck")
        provenance = dict(
            index=j,
            board=origin["key"],
            trial=identity(trial),
            selected=chosen,
            initial=before,
            incumbents=parents,
            evidence=evidence,
            screen=table,
            source_sha256=obj["source_sha256"],
            trials_sha256=sha(trials),
        )
        yield (
            src,
            trial,
            book,
            incumbent,
            provenance,
            primary,
            shortlist,
            {(p, i): requested[chosen, p, i] for p in PITCH for i in range(16)},
        )


def cases(pkg, trials, refs, after, exe=None, *, rank=0):
    for src, t, book, a, info, prior, choices, requests in series(
        pkg, trials, refs, after
    ):
        need(type(rank) is int and 0 <= rank < len(choices), "proposal rank")
        routes, report = propose(a, t, choices[rank], exe)
        need(
            report["base_route_sha256"] == info["incumbents"][info["selected"]],
            "parent mismatch",
        )
        prepared = {
            (p, i): shifted(*requests[p, i], report, routes)
            for p in PITCH
            for i in range(16)
        }
        yield (
            src,
            t,
            book,
            dict(report, **info, rank=rank, choices=choices),
            prior,
            prepared,
        )


def emit(pkg, trials, refs, after, folder, exe=None, *, rank=0):
    folder.mkdir()
    for _, _, _, report, _, prepared in cases(pkg, trials, refs, after, exe, rank=rank):
        j = report["index"]
        save(folder / f"layout-{j}.json", report)
        for (pitch, i), (_, query) in prepared.items():
            save(folder / str(pitch) / f"case-{16 * j + i}" / "request.json", query)


def review(pkg, trials, refs, after, folder, *, rank=0):
    rows = []
    for src, t, book, report, prior, prepared in cases(
        pkg, trials, refs, after, rank=rank
    ):
        j = report["index"]
        grids = {}
        for pitch in PITCH:
            endpoint = []
            for i in range(16):
                value = exact(
                    folder / str(pitch), j, i, *prepared[pitch, i], src, t, book
                )
                old = prior[pitch][i]
                value.update(
                    delta_k=value["rise_k"] - old["rise_k"],
                    delta_w=value["copper_w"] - old["copper_w"],
                    supply_margin_delta_mv=value["worst_load"]["margin_mv"]
                    - old["worst_load"]["margin_mv"],
                )
                endpoint.append(value)
            grids[pitch] = dict(summary=base.summary(endpoint), rows=endpoint)
        rows.append(dict(evidence=report, thermal=grids, qualified=False))
    need(
        len(rows) == 4
        and all(
            {p.name for p in (folder / str(pitch)).glob("case-*")}
            == {f"case-{i}" for i in range(64)}
            for pitch in PITCH
        ),
        "denominator",
    )
    return rows
