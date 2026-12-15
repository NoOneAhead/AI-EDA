"""Local edit proposals for open gaps in a pre-CAM IR. No original net or rule changes."""

import argparse
from copy import deepcopy
from pathlib import Path
import json
import math
from mcu_spread_053 import same_net_open, screen, read, check, sha, features


def movable(run, start, protected):
    if start in protected:
        return False
    return sum(tuple(pt) == start for a, z, _ in run["lines"] for pt in (a, z)) == 2


def valid(lines):
    return all(
        (x != a or y != b) and (x == a or y == b or abs(x - a) == abs(y - b))
        for (x, y), (a, b), _ in lines
    )


def suggest(z, r, step):
    b = z["board"]
    if b.get("locked") or b.get("pairs"):
        return
    k = r["net"]
    old = next(row for row in z["routes"] if row["net"] == k)
    anchors = {tuple(c[4]) for _, _, c, label in features(b, [], k)}
    if old.get("probe"):
        anchors.add(tuple(old["probe"][0]))
    vias = {tuple(v["at"]) for v in old["vias"]}
    for t, kind, g in zip(
        r["features"], r["feature_types"], r["geometry"], strict=True
    ):
        if kind == "trace":
            i = t.split(":seg")[1]
            w = g["size_um"][0]
            base = b["rules"]["width_um"].get(k, b["line"])
            # Use a declared rail's width budget. Never assign a width override
            # to an ordinary signal as that would fail the actual board rules.
            if k in b["rules"]["width_um"]:
                ceiling = b["rules"]["power"].get("spread_max_um", 0)
                max_width = max(base, ceiling if 2 <= ceiling <= 1600 else 0)
                for trial in (
                    w - 2 * math.ceil(b["gap"] - r["gap_um"]),
                    w + 2 * math.ceil(1 + r["gap_um"]),
                ):
                    if base <= trial <= max_width and trial != w:
                        q = deepcopy(z)
                        line = next(row for row in q["routes"] if row["net"] == k)
                        line.setdefault("width_um", {})[i] = trial
                        yield q, dict(id=t, from_um=w, to_um=trial)
            a, p = tuple(g["at_um"]), tuple(g["end_um"])
            if a[0] != p[0] and a[1] != p[1]:
                continue
            if not all(movable(old, pin, anchors | vias) for pin in (a, p)):
                continue
            axis = int(a[0] != p[0])
            offset = math.ceil((b["gap"] - r["gap_um"]) / step) * step
            for ds in (-offset, offset, -b["grid"], b["grid"]):
                moved = {}
                for pin in (a, p):
                    mates = []
                    for id0, (v, end, layer) in enumerate(old["lines"]):
                        if id0 == int(i) or layer != r["layer"]:
                            continue
                        if tuple(v) == pin:
                            mates.append(end)
                        if tuple(end) == pin:
                            mates.append(v)
                    if len(mates) != 1:
                        break
                    far = mates[0]
                    dif = pin[axis] - far[axis]
                    if dif == 0 or (dif + ds) * dif <= 0:
                        break
                    mv = list(pin)
                    mv[axis] += ds
                    mv[1 - axis] += ds * (pin[1 - axis] - far[1 - axis]) // dif
                    moved[pin] = mv
                if len(moved) != 2:
                    continue
                q = deepcopy(z)
                line = next(row for row in q["routes"] if row["net"] == k)
                for v, end, layer in line["lines"]:
                    if tuple(v) in moved:
                        v[:] = moved[tuple(v)]
                    if tuple(end) in moved:
                        end[:] = moved[tuple(end)]
                if valid(line["lines"]):
                    yield q, dict(id=t, axis=axis, shift_um=ds)
        elif kind == "via":
            n = int(t.split(":via")[1])
            u = tuple(g["at_um"])
            for axis, sign in [(1, 1), (1, -1), (0, 1), (0, -1)]:
                seen = {u}
                while True:
                    new = set(seen)
                    for a, c, _ in old["lines"]:
                        if (tuple(a) in seen) != (tuple(c) in seen) and a[
                            1 - axis
                        ] != c[1 - axis]:
                            new.update((tuple(a), tuple(c)))
                    if new == seen:
                        break
                    seen = new
                if len(seen) > 2 or not all(
                    movable(old, pt, anchors | (vias - {u})) for pt in seen
                ):
                    continue
                q = deepcopy(z)
                line = next(row for row in q["routes"] if row["net"] == k)
                for a, c, _ in line["lines"]:
                    for p in (a, c):
                        if tuple(p) in seen:
                            p[axis] += step * sign
                line["vias"][n]["at"][axis] += step * sign
                if not valid(line["lines"]):
                    continue
                yield q, dict(id=t, axis=axis, shift_um=step * sign)


def violations(s, board):
    d = 50 * math.sqrt(2)
    threshold = dict(
        trace=board["line"],
        edge=board["rules"]["edge_um"],
        pad_expansion=50,
        minimum_other_net=board["gap"],
        plane_clearance=board["gap"],
        mask_bridge=100,
        mask_foreign=75,
        via_to_opening=d + 15 * math.sqrt(2) + 37.5,
        tool_to_foreign=d + 37.5 + board["gap"],
        hole_gap=180 + 75 + 2 * d,
    )
    fails = [k for k, v in threshold.items() if s[k][0] < v - 1e-6]
    if s["small_cavities"]:
        fails.append("small_cavities")
    return fails


def solve(x, y, z, step, budget):
    check(1 <= step <= 100 and 1 <= budget <= 128, "E_BUDGET")
    first = screen(x, y, z)
    edits = []
    history = []
    cur = z
    while len(history) < budget:
        before = same_net_open(cur["board"], cur["routes"])
        for r in before:
            for q, change in suggest(cur, r, step):
                if len(history) >= budget:
                    break
                record = dict(candidate=change, primary_features=r["features"])
                history.append(record)
                after = same_net_open(q["board"], q["routes"])
                if len(after) >= len(before):
                    record.update(rejected=["open_count"])
                    continue
                test = screen(x, y, q)
                fail = violations(test, q["board"])
                if fail:
                    record.update(rejected=fail)
                    continue
                cur = q
                record.update(remaining=len(after))
                edits.append(change)
                break
            else:
                continue
            break
        else:
            break
    final = screen(x, y, cur)
    check(cur["board"] == z["board"], "E_CHANGING_RULE")
    diff = []
    for orig, modified in zip(z["routes"], cur["routes"], strict=True):
        check(
            orig["net"] == modified["net"]
            and len(orig["lines"]) == len(modified["lines"])
            and len(orig["vias"]) == len(modified["vias"]),
            "E_TOPOLOGY",
        )
        a, b = orig.get("width_um", {}), modified.get("width_um", {})
        for k in sorted(set(a) | set(b)):
            if a.get(k) != b.get(k):
                diff.append(
                    dict(
                        net=orig["net"],
                        field="width_um",
                        index=int(k),
                        before=a.get(k),
                        after=b.get(k),
                    )
                )
        for field in ["lines", "vias"]:
            for i, (a, b) in enumerate(zip(orig[field], modified[field], strict=True)):
                if a != b:
                    diff.append(
                        dict(net=orig["net"], field=field, index=i, before=a, after=b)
                    )
    return dict(
        before=first,
        after=final,
        proposals=edits,
        diffs=diff,
        attempts=history,
        budget=budget,
        resolution_um=step,
        unresolved=[
            *violations(final, z["board"]),
            *(["open_same_net"] if final["open_same_net"] else []),
        ],
        release="UNKNOWN",
        manufacture="UNKNOWN",
        thermal="UNKNOWN",
        electrical="UNKNOWN",
        scope="Pre-CAM geometric candidates only. Preserve board and routing rules. Require independent Rust reinsertion, connectivity, constraint, physical, probe and CAM checks before adoption.",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for key in ("capture", "access", "candidate", "out"):
        p.add_argument("--" + key, type=Path, required=True)
    p.add_argument("--step", type=int, default=5)
    p.add_argument("--budget", type=int, default=32)
    a = p.parse_args()
    inputs = [a.capture, a.access, a.candidate]
    result = solve(*[read(path.read_bytes()) for path in inputs], a.step, a.budget)
    result["evidence_sha256"] = {
        s.name: sha(s.read_bytes())
        for s in [
            *inputs,
            Path(__file__),
            Path(__file__).with_name("mcu_spread_053.py"),
        ]
    }
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open("x", encoding="utf8", newline="\n") as fp:
        json.dump(result, fp, indent=2, allow_nan=False)
        fp.write("\n")
    print(
        len(result["before"]["open_same_net"]),
        len(result["after"]["open_same_net"]),
        len(result["attempts"]),
        result["unresolved"],
    )
