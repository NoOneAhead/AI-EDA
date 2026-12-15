"""Separate proposal after the neck edit: one more ground outlet outside the EP."""

from collections import Counter
from subprocess import CalledProcessError
from math import dist, floor
from copy import deepcopy
import shapely as sh

from supply_trials_056 import need, ROOT
import fit_fab_057 as fab
import bank_spread_057 as sp
import bank_heat_057 as base
from bank_pressure.selection import identity
from thermal_gate_055 import read
from common_024 import save


def candidates(a, report):
    b = a["board"]
    g = b["ground"]
    proc = read(ROOT / "library/hdi/parts23.json")[b["process"]]
    [edit] = [e for e in report["edits"] if e["net"] == g and e["direct"]]
    [gp] = [r for r in a["routes"] if r["net"] == g]
    start, end, layer = gp["lines"][edit["index"]]
    pad, mask, _, nets, eps, _ = fab.marks(a)
    active = edit["pin"]
    need(active in {p for _, p in eps} and layer == 1, "EP ground outlet")
    center = pad[active][4]
    other = tuple(start) if tuple(end) == center else tuple(end)
    need(center in (tuple(start), tuple(end)), "stale centreline")
    [template] = [v for v in gp["vias"] if tuple(v["at"]) == other]
    need(
        not template["nfp"]
        and template["drill"] == "through"
        and not template["vip"]
        and [template[k] for k in ("tool", "finished", "land")] == b["through_um"],
        "ordinary through vias only",
    )
    span = int(dist(center, other))
    need(
        0 < span < 10000 and (center[0] == other[0] or center[1] == other[1]),
        "axial exit",
    )
    dx, dy = [(u - v) // span for u, v in zip(center, other, strict=True)]

    def point(fwd, side):
        return center[0] + dx * fwd - dy * side, center[1] + dy * fwd + dx * side

    step = b["grid"]
    step_count = min(16, span // step)
    keep = sh.box(0, 0, *b["size"])
    ep = fab.fab.rb.geometry(pad[active])
    layers = b["planes"].values()
    site = template["land"] / 2
    top = list(sp.features(a, pad, mask, nets))
    holes = [(r["net"], v) for r in a["routes"] for v in r["vias"]]
    below = [
        (net, sh.LineString(s[4:]), s[2] / 2)
        for s, layer, net in fab.lines(a)
        if layer != 1
    ]
    below.extend(
        (r["net"], sh.Point(r["probe"][0]), 250)
        for r in a["routes"]
        if r.get("probe") and r["probe"][1] != 1
    )
    count = Counter()

    def accept(side, length):
        at = point(length, side)
        p = sh.Point(at)
        tip = point(abs(side), side)
        if side and not ep.contains(sh.Point(tip)):
            return "dogleg_not_under_EP"
        axis = sh.LineString([center, tip, at] if side else [center, at])
        if (
            not keep.contains(p)
            or keep.boundary.distance(p) < template["anti"] / 2 + 450
        ):
            return "edge"
        for n, v in holes:
            d = dist(v["at"], at)
            if d < (v["tool"] + template["tool"]) / 2 + proc["hole_gap"]:
                return "hole"
            for plane in layers:
                gap = (
                    v["land" if n == plane else "anti"]
                    + template["land" if g == plane else "anti"]
                ) / 2
                if (g != plane or n != plane) and d < gap + proc["min_line"]:
                    return "antipad"
        for net, feature, r in below:
            if net != g and p.distance(feature) < site + r + b["gap"]:
                return "inner_or_bottom"
        cap = edit["to_um"]
        for n, s, r, m in top:
            if m and p.distance(s) < site + proc["mask_bridge"]:
                return "mask_hole"
            if n == g and (m or ep.distance(s) <= r):
                continue
            gap = 75 if m else b["gap"]
            if p.distance(s) < r + site + gap:
                return "top_site"
            cap = min(cap, 2 * (axis.distance(s) - r - gap))
        width = 10 * floor((cap + 1e-8) / 10)
        if width < edit["from_um"]:
            return "neck"
        points = list(axis.coords)
        return dict(
            at=list(at),
            width=width,
            segments=[
                [list(map(int, x)), list(map(int, y)), 1]
                for x, y in zip(points, points[1:])
            ],
            squares=axis.length / width,
            radial=length,
            side=side,
        )

    choices = []
    for i in range(step_count + 1):
        for j in range(-step_count, step_count + 1):
            value = accept(step * j, span + step * i)
            if isinstance(value, str):
                count[value] += 1
            else:
                choices.append(value)
    for value in sorted(
        choices, key=lambda x: (x["squares"], x["radial"], abs(x["side"]), x["side"])
    )[:8]:
        candidate = deepcopy(a)
        [r] = [r for r in candidate["routes"] if r["net"] == g]
        r["vias"].append(dict(template, at=value["at"]))
        for seg in value["segments"]:
            r.setdefault("width_um", {})[str(len(r["lines"]))] = value["width"]
            r["lines"].append(seg)
        yield (
            candidate,
            dict(
                **value,
                prior_hole=list(other),
                start=list(center),
                rejected=dict(count),
                viable_count=len(choices),
                pin=active,
            ),
        )


def outlet(a, trial, edits, exe=None):
    sp.guard(a, trial)
    need(
        identity(a["routes"]) == edits["candidate"]
        and a["key"] == edits["board"]
        and identity(trial) == edits["trial"]
        and identity(a["board"]) == edits["board_digest"],
        "stale edit",
    )
    need(
        len({e["net"] for e in edits["edits"]}) == len(edits["edits"])
        and edits["qualified"] is False
        and edits["adopted"] is False,
        "ambiguous edit",
    )
    refusals = []
    for revised, work in candidates(a, edits):
        try:
            proof = fab.audit(revised, exe)
            paths = fab.path_check(revised, trial)
            need(paths["within"] and not proof["open_review"], "process or links")
        except (ValueError, AssertionError, RuntimeError, CalledProcessError) as e:
            refusals.append(dict(at=work["at"], reason=str(e)[:300]))
            continue
        return revised["routes"], dict(
            edits,
            neck_candidate=edits["candidate"],
            candidate=identity(revised["routes"]),
            preflight=proof,
            links=paths,
            outlet=work,
            skipped=refusals,
            mode="width_with_ground_hole",
        )
    raise ValueError("no mirrored outlet; keep baseline " + repr(refusals))


def generate(pkg, trials, reference, profile=None, exe=None):
    src, obj, book = base.inputs(pkg, trials)
    for j, d, routes, inputs, proof in sp.propose(src, obj, book, reference, profile):
        original = obj["layout"][j]["repair"]["access"]
        a = dict(original, routes=routes)
        result, report = outlet(a, obj["alternatives"][j], d, exe)
        yield src, obj, book, j, report, result, inputs, proof


def shifted(m, z, report, routes):
    meta, q = sp.shifted(m, z, report, routes)
    basis = (
        q["conditions"]["basis"]
        .split(" | request-sha256=")[0]
        .replace("Width proposal only", "Width plus one external GND via proposal")
    )
    return meta, sp.bind(dict(q, conditions=dict(q["conditions"], basis=basis)))


def emit(pkg, trials, reference, folder, profile=None, exe=None):
    folder.mkdir()
    for _, _, _, j, report, routes, inputs, _ in generate(
        pkg, trials, reference, profile, exe
    ):
        save(folder / f"layout-{j}.json", report)
        for i, (m, z) in enumerate(inputs):
            _, query = shifted(m, z, report, routes)
            save(folder / f"case-{j * 16 + i}" / "request.json", query)


def review(pkg, trials, reference, folder, profile=None):
    result = []
    for src, obj, book, j, report, routes, inputs, proof in generate(
        pkg, trials, reference, profile
    ):
        rows = []
        for i, (m, z) in enumerate(inputs):
            meta, q = shifted(m, z, report, routes)
            f = folder / f"case-{j * 16 + i}"
            if (f / "request.json").exists():
                need(identity(read(f / "request.json")) == identity(q), "request")
            row = base.validate(
                src, obj["alternatives"][j], book, meta, q, read(f / "answer.json")
            )
            row["delta_k"] = row["rise_k"] - proof[i]["rise_k"]
            rows.append(row)
        result.append(
            dict(
                report=report,
                baseline=base.summary(proof),
                revision=base.summary(rows),
                rows=rows,
            )
        )
    return result
