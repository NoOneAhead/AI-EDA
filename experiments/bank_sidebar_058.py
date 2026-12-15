"""A side outlet on an existing window-protected arm, with a separate candidate record."""

from copy import deepcopy
from math import dist, ceil
from collections import Counter
import shapely as sh
from subprocess import CalledProcessError

from common_024 import save
from supply_trials_056 import need, load
from thermal_gate_055 import read
from bank_pressure.selection import identity
import fit_fab_057 as fab
import bank_spread_057 as spread
import wet_guard_058 as wet
import wet_class_058 as wet_class
import bank_heat_057 as base


def select(a, report, proof):
    pads, _, _, net, *_ = fab.marks(a)
    votes = Counter()
    need(set(proof["grids"]) == {"500", "250"}, "both grids")
    for pitch, review in proof["grids"].items():
        rows = review["rows"]
        need(base.summary(rows)["complete"], "incomplete heat audit")
        d = int(pitch) / 2
        for r in rows:
            (x, y), l0, _ = r["hotspot"]
            if l0 != 1:
                continue
            cell = sh.box(x - d, y - d, x + d, y + d)
            p = r["nearest"]["nearest_heat_site"]
            if wet.rectangle(pads[p]).intersection(cell).area > 0:
                votes[p] += 1
    arms = []
    for seg in report["segments"]:
        eligible = [
            p
            for p in seg["contacts"]
            if p in votes and net[p] == seg["net"] != a["board"]["ground"]
        ]
        if eligible:
            arm = min(eligible, key=lambda p: (-votes[p], p))
            arms.append((votes[arm], arm, seg))
    need(arms, "no supported thermal arm")
    return max(arms, key=lambda x: (x[0], x[2]["inner_um"], x[1]))


def fixture(a, segment):
    p, q = segment["points"][1:3]
    center = [(u + v) // 2 for u, v in zip(p, q, strict=True)]
    need(
        center != p and center != q and (p[0] == q[0] or p[1] == q[1]),
        "unsplittable axis",
    )
    side = 0 if p[0] == q[0] else 1
    [r] = [r for r in a["routes"] if r["net"] == segment["net"]]
    need(
        r["net"] not in a["board"]["locked"]
        and r["net"] in a["board"]["planes"].values(),
        "locked or missing plane",
    )
    [index] = [i for i, leg in enumerate(r["lines"]) if leg == [p, q, 1]]
    u, _, _, v = segment["points"]
    need(
        dist(p, q) == segment["inner_um"]
        and dist(u, v) == segment["length_um"]
        and dist(u, p) == segment["before_um"]
        and dist(q, v) == segment["after_um"]
        and dist(u, p) + dist(p, q) + dist(q, v) == dist(u, v),
        "changed thermal axis",
    )
    pads = fab.marks(a)[0]
    for anchor, xy in zip(segment["contacts"], [u, v], strict=True):
        need(anchor is None or list(pads[anchor][4]) == xy, "changed thermal terminal")
    for x, y in [(u, p), (q, v)]:
        if x == y:
            continue
        intervals = [i for i, s in enumerate(r["lines"]) if s == [x, y, 1]]
        need(
            len(intervals) == 1 and r["width_um"][str(intervals[0])] == segment["w0"],
            "missing collar",
        )
    need(r["width_um"][str(index)] == segment["w"] and r["vias"], "stale neck")
    return center, side, index, r


def candidates(a, s):
    b = a["board"]
    center, side, index, r = fixture(a, s)
    axis = 1 - side
    step = b["grid"]
    maxlen = min(32, ceil(s["length_um"] / step)) * step
    existing = [
        (v["at"], True)
        for v in r["vias"]
        if v["at"][axis] == center[axis] and 0 < dist(v["at"], center) <= maxlen
    ]
    points = sorted(existing, key=lambda z: (dist(z[0], center), z[0]))
    for n in range(step, maxlen + 1, step):
        for sign in [-1, 1]:
            at = center.copy()
            at[side] += sign * n
            if all(v["at"] != at for v in r["vias"]):
                points.append((at, False))
    pads, mask, _, nets, *_ = fab.marks(a)
    choices = []
    failures = Counter()
    for end, reused in points:
        axis_line = sh.LineString([center, end])

        def obstruction():
            for p, mark in pads.items():
                if axis_line.distance(wet.rectangle(mark)) < s["w0"] / 2 + b["gap"]:
                    return "side_pad_or_slot"
                if (
                    sh.Point(end).distance(wet.rectangle(mask[p]))
                    < b["through_um"][2] / 2 + 100
                ):
                    return "via_window"
            if not reused:
                for run in a["routes"]:
                    for v in run["vias"]:
                        if dist(v["at"], end) < b["through_um"][2] + b["gap"]:
                            return "drill_separation"
            return None

        why = obstruction()
        if why:
            failures[why] += 1
            continue
        choices.append((end, reused))
    for end, reuse in choices[:12]:
        b2 = deepcopy(a)
        [sr] = [row for row in b2["routes"] if row["net"] == s["net"]]
        u, v, _ = sr["lines"][index]
        sr["lines"][index] = [u, center, 1]
        sr["width_um"][str(len(sr["lines"]))] = s["w"]
        sr["lines"].append([center, v, 1])
        sr["width_um"][str(len(sr["lines"]))] = s["w0"]
        sr["lines"].append([center, end, 1])
        if not reuse:
            sr["vias"].append(dict(sr["vias"][0], at=end))
        yield (
            b2,
            dict(
                center=center,
                end=end,
                reused=reuse,
                width=s["w0"],
                net=s["net"],
                old=index,
                distance_um=dist(center, end),
                filtered=dict(failures),
                same_axis_vias=len(existing),
            ),
        )


def revise(a, t, report, proof, exe=None):
    spread.guard(a, t)
    need(
        report["proposed"] == proof["receipt"]["proposed"] == identity(a["routes"]),
        "arm binding",
    )
    need(
        all(
            report[k] == proof["receipt"][k]
            for k in ("initial", "from_routes", "segments")
        ),
        "replayed neck mismatch",
    )
    need(report["adopted"] is False and report["qualified"] is False, "promoted base")
    votes, pin, seg = select(a, report, proof)
    skipped = []
    for revised, path in candidates(a, seg):
        try:
            spread.guard(revised, t)
            paths = fab.path_check(revised, t)
            need(paths["within"], "bypass")
            check = fab.audit(revised, exe)
            need(not check["open_review"], "window " + str(check["open_review"]))
            guard = wet_class.classify(a, t, revised["routes"], load())
            need(not guard["changes"], "opening change")
        except (ValueError, RuntimeError, AssertionError, CalledProcessError) as exc:
            skipped.append(dict(path=path, reason=str(exc)[:240]))
            continue
        return revised["routes"], dict(
            held=identity(a["routes"]),
            candidate=identity(revised["routes"]),
            witness=pin,
            votes=votes,
            path=path,
            skipped=skipped,
            links=paths,
            precheck=check,
            guard=guard,
            cut="REPLAY_REQUIRED",
            thermal="REPLAY_REQUIRED",
            qualified=False,
            adopted=False,
        )
    raise ValueError("no feasible outlet: " + str(skipped)[:500])


def review(trials, wet_dir, thermal, destination, exe=None):
    obj = read(trials)
    rows = []
    destination.mkdir()
    for j, (t, r, proof) in enumerate(
        zip(obj["alternatives"], obj["layout"], read(thermal), strict=True)
    ):
        a = r["repair"]["access"]
        current = dict(a, routes=read(wet_dir / f"routes{j}.json"))
        report = read(wet_dir / f"review{j}.json")
        need(
            proof["layout"] == j
            and identity(t) == r["trial"]
            and report["initial"] == identity(a["routes"]),
            "layout identity",
        )
        routes, summary = revise(current, t, report, proof, exe)
        save(destination / f"routes{j}.json", routes)
        save(destination / f"review{j}.json", summary)
        rows.append(summary)
    return rows
