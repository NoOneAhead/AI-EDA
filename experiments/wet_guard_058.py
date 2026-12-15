"""Window copper and neck isolation on an explicit stack. Never a wetting model."""

from copy import deepcopy
from math import sqrt, ceil
from collections import defaultdict
import shapely as sh
import fit_fab_057 as fab
import bank_spread_057 as spread
from bank_pressure.selection import identity
from supply_trials_056 import need
from thermal_gate_055 import read
from common_024 import save

OFFSET = 15
QUADS = 64


def rectangle(mark, offset=0):
    need(mark[1] == "rect" and mark[5] is None, "rectangular land and mask")
    x, y = mark[4]
    w = mark[2] / 2 + offset
    h = mark[3] / 2 + offset
    return sh.box(x - w, y - h, x + w, y + h)


def metal(a, pads, nets):
    items = defaultdict(list)
    for name, mark in pads.items():
        items[nets[name]].append(rectangle(mark))
    for line, layer, n in fab.lines(a):
        if layer == 1:
            items[n].append(
                sh.LineString(line[4:]).buffer(line[2] / 2, quad_segs=QUADS)
            )
    for r in a["routes"]:
        for v in r["vias"]:
            items[r["net"]].append(
                sh.Point(v["at"]).buffer(v["land"] / 2, quad_segs=QUADS)
            )
        if r["probe"] and r["probe"][1] == 1:
            items[r["net"]].append(sh.Point(r["probe"][0]).buffer(250, quad_segs=QUADS))
    return {n: sh.union_all(row) for n, row in items.items()}


def exposed(a, other):
    pads, mask, paste, nets, eps, _ = fab.marks(a)
    before = metal(a, pads, nets)
    after = metal(dict(a, routes=other), pads, nets)
    result = {}
    for p in pads:
        n = nets[p]
        land = rectangle(pads[p])
        aperture = rectangle(mask[p])
        exterior = rectangle(mask[p], OFFSET)
        old = before[n].intersection(exterior)
        revised = after[n].intersection(exterior)
        uplift = revised.difference(old)
        removed = old.difference(revised)
        if uplift.area + removed.area < 1e-5:
            continue
        active = aperture.intersection(uplift).area
        paste_area = sum(rectangle(k).area for k in paste[p])
        result[p] = dict(
            net=n,
            nominal_pad_um2=land.area,
            ep=p in {v for _, v in eps},
            extra_nominal_um2=active,
            extra_percent_of_land=100 * active / land.area,
            delta_mask_union_um2=uplift.area,
            lost_mask_union_um2=removed.area,
            original_open_area_um2=old.intersection(aperture).area,
            changed_open_area_um2=revised.intersection(aperture).area,
            paste_um2=paste_area,
        )
    return result


def win(a, pin, trial_width, old_width, axis):
    """How far along the line must the wider stroke start?
    The circular end only adds exposed material outside the old-width strip.
    Protect the whole rectangular aperture enlarged by the per-axis offset.
    """
    _, mask, _, _, _, _ = fab.marks(a)
    w = mask[pin][2 + axis]
    radius = trial_width / 2
    small = old_width / 2
    need(radius > small > 0, "outward step")
    return ceil(w / 2 + OFFSET + sqrt(radius * radius - small * small)) + 1


def split(a, trial, raw, with_exposed=False):
    spread.guard(a, trial)
    pads, mask, _, nets, eps, _ = fab.marks(a)
    ep = {v for _, v in eps}
    anchors = {v[4]: k for k, v in pads.items()}
    need(len(anchors) == len(pads), "ambiguous pin centers")
    revised = deepcopy(raw)
    transitions = []
    for r, s in zip(a["routes"], revised, strict=True):
        n = r["net"]
        need(
            n == s["net"] and r["lines"] == s["lines"][: len(r["lines"])],
            "centreline history",
        )
        for i, (u, v, layer) in enumerate(r["lines"]):
            w0 = r.get("width_um", {}).get(
                str(i), a["board"]["rules"]["width_um"].get(n, a["board"]["line"])
            )
            w = s.get("width_um", {}).get(str(i), w0)
            if w == w0:
                continue
            need(
                w > w0 and layer == 1 and (u[0] == v[0] or u[1] == v[1]),
                "unsupported thermal edit",
            )
            axis = 0 if u[0] != v[0] else 1
            p, q = anchors.get(tuple(u)), anchors.get(tuple(v))
            if not with_exposed and (p in ep or q in ep):
                continue
            need((p is None or nets[p] == n) and (q is None or nets[q] == n), "pin net")
            x = win(a, p, w, w0, axis) if p else 0
            y = win(a, q, w, w0, axis) if q else 0
            length = abs(u[axis] - v[axis])
            need(length > x + y, "no width room")

            def step(point, next_pt, delta):
                out = list(point)
                out[axis] += delta * (1 if next_pt[axis] > point[axis] else -1)
                return out

            left = step(u, v, x)
            right = step(v, u, y)
            segments = (
                ([(u, left, w0)] if x else [])
                + [(left, right, w)]
                + ([(right, v, w0)] if y else [])
            )
            for j, (start, end, width) in enumerate(segments):
                k = i if not j else len(s["lines"])
                if j:
                    s["lines"].append([start, end, layer])
                else:
                    s["lines"][k] = [start, end, layer]
                s["width_um"][str(k)] = width
            transitions.append(
                dict(
                    net=n,
                    index=i,
                    contacts=[p, q],
                    w0=w0,
                    w=w,
                    length_um=length,
                    inner_um=length - x - y,
                    before_um=x,
                    after_um=y,
                    points=[u, left, right, v],
                )
            )
    need(transitions, "no stage to isolate")
    return revised, transitions


def verify(a, trial, raw, exe=None):
    prior = identity(a)
    before = exposed(a, raw)
    routes, segments = split(a, trial, raw)
    new = dict(a, routes=routes)
    spread.guard(new, trial)
    after = exposed(a, routes)
    need(all(row["ep"] for row in after.values()), "extra non-EP exposed copper")
    proof = fab.audit(new, exe)
    bypass = fab.path_check(new, trial)
    need(bypass["within"] and not proof["open_review"], "process or links")
    need(prior == identity(a), "incumbent mutation")
    return routes, dict(
        initial=identity(a["routes"]),
        from_routes=identity(raw),
        proposed=identity(routes),
        segments=segments,
        widened_windows=before,
        guarded_windows=after,
        links=bypass,
        precheck=proof,
        source_offset_um=OFFSET,
        arc_quadrants=QUADS,
        qualified=False,
        adopted=False,
        scope="Same-net nominal copper inside mask envelopes. No surface chemistry, contact, reflow or reliability qualification.",
    )


def review(trials, original, folder, exe=None):
    obj = read(trials)
    folder.mkdir()
    reports = []
    for j, (t, row) in enumerate(zip(obj["alternatives"], obj["layout"], strict=True)):
        a = row["repair"]["access"]
        meta = read(original / f"layout-{j}.json")
        r = read(original / "500" / f"case-{16 * j}" / "request.json")
        need(
            meta["trial"] == row["trial"] == identity(t)
            and r["board"] == a["board"]
            and identity(r["routes"]) == meta["route_sha256"]
            and identity(a["routes"]) == row["repair"]["review"]["routes_sha256"],
            "mixed case",
        )
        routes, audit = verify(a, t, r["routes"], exe)
        save(folder / f"routes{j}.json", routes)
        save(folder / f"review{j}.json", audit)
        reports.append(audit)
    return reports
