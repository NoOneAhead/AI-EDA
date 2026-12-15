"""Find the blocked crystal-center interval in an automatic partial placement.

Diagnostic only. No PCB modifications or coordinate handoff. Freeze only the
existing controller, bypass owners, bypass parts and connectors.
"""

import argparse
from collections import Counter
from math import sqrt
from pathlib import Path
import json
from clock_feedback_053 import read, sha, need, one


def rot(v, a):
    x, y = v
    return {0: (x, y), 90: (-y, x), 180: (-x, -y), 270: (y, -x)}[a % 360]


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def plus(a, b):
    return (a[0] + b[0], a[1] + b[1])


def site(p, k):
    return one(q for q in p["package"]["sites"] if q[0] == str(k))


def pin(p, k):
    return plus(p["at"], rot(site(p, k)[3], p["rot"]))


def axis(a, b):
    x, y = sub(a, b)
    need(bool(x) ^ bool(y), "axis alignment")
    return (x // abs(x) if x else 0, y // abs(y) if y else 0)


def dot(x, y):
    return sum(a * b for a, b in zip(x, y))


def fixed(top):
    b = top["board"]
    parts = {p["id"]: p for p in b["parts"]}
    u = one(
        p
        for p in parts.values()
        if {s[1] for s in p["package"]["sites"]} >= {"PF0", "PF1", "VDDIO2"}
    )

    def f(name):
        return one(p[0] for p in u["package"]["sites"] if p[1] == name)

    drive = [f(k) for k in ["PF0", "PF1"]]
    nets = [u["bind"][k] for k in drive]
    y = one(p for p in parts.values() if list(p["bind"].values()) == nets)
    leave = {p["id"] for p in parts.values() if p["id"].startswith("J")}
    leave.update(b["rules"]["fixed"])
    leave.add(u["id"])
    for i, j, _ in b["rules"]["near"]:
        a, z = i.split(".")[0], j.split(".")[0]
        if a.startswith("C") and z.startswith("U"):
            leave.update([a, z])
    a, bpin = [pin(u, p) for p in drive]
    mid = tuple((x + y) // 2 for x, y in zip(a, bpin))
    tang = axis(bpin, a)
    outward = tuple(
        (v // abs(v) if v else 0) * (1 - abs(t))
        for v, t in zip(sub(mid, u["at"]), tang)
    )
    length = []
    for offset, p in enumerate(drive):
        yk = y["id"] + "." + str(offset + 1)
        uk = u["id"] + "." + p
        maximum = one(m for j, k, m in b["rules"]["near"] if {j, k} == {yk, uk})
        length.append((pin(u, p), maximum))
    return mid, tang, outward, length, y, [parts[k] for k in sorted(leave)]


def check(top, spec):
    origin, t, n, reach, y, obstacles = fixed(top)
    # Bounds below use the package body and supplier maximum independently
    # from the solder geometry. Current native guard includes both tolerance and court.
    court = y["package"]["court"] + y["package"]["tolerance"]
    hn = spec["body_um"][1] // 2 + court
    ht = spec["body_um"][0] // 2 + court
    slack_n, slack_t = 750 - court, 900 - court
    blockers = {}
    for p in obstacles:
        pkg = p["package"]
        need(
            not p.get("bottom") and not any(pkg.get("body_offset", [0, 0])),
            "unsupported offset or bottom",
        )
        local = sub(p["at"], origin)
        dims = rot(pkg["body"], p["rot"])
        edge = pkg["court"] + pkg["tolerance"]
        blockers[p["id"]] = (
            dot(n, local),
            dot(t, local),
            hn + abs(dot(n, dims)) // 2 + edge,
            ht + abs(dot(t, dims)) // 2 + edge,
        )

    def bounds(tangent):
        return min(
            sqrt(d * d - (tangent + offset - dot(t, sub(endpoint, origin))) ** 2)
            for (endpoint, d), offset in zip(
                reach, (-spec["half_pitch_um"], spec["half_pitch_um"])
            )
        )

    centered = {
        k: c + dx
        for k, (c, z, dx, dy) in blockers.items()
        if abs(z) <= dy and c + dx >= 0 and c <= bounds(0)
    }

    def sample(rad):
        excluded = [
            k
            for k, (c, z, dx, dy) in blockers.items()
            if abs(rad - c) + slack_n <= dx and abs(z) + slack_t <= dy
        ]
        counts = Counter()
        centered = Counter()
        for rr in range(rad - slack_n, rad + slack_n + 1, 25):
            for zz in range(-slack_t, slack_t + 1, 25):
                if rr > bounds(zz):
                    counts["reach"] += 1
                    continue
                bad = [
                    k
                    for k, (c, z, dx, dy) in blockers.items()
                    if abs(rr - c) <= dx and abs(zz - z) <= dy
                ]
                tag = ",".join(bad) or "open"
                counts[tag] += 1
                if rr == rad and zz == 0:
                    centered[tag] += 1
        return dict(
            normal_um=rad,
            blocks_entire_window=excluded,
            samples=dict(counts),
            center_body_clear=bool(centered["open"]),
        )

    lo = max(centered.values(), default=0)
    return dict(
        part=spec["id"],
        full_window_centers_um=[2 * slack_n, 2 * slack_t],
        centered_axis_last_forbidden_um=lo,
        dominant=[p for p, x in centered.items() if lo == x],
        centered_axis_max_reach_um=bounds(0),
        conditional_gain_ratio=10
        / (4e3 * spec["esr"] * (2 * 3.141592653589793 * 8e6 * 25e-12) ** 2),
        profiles=[sample(s) for s in [5500, 7000]],
    )


def evaluate(path):
    q = read(path)
    y = fixed(q)[4]
    a = y["package"]
    return dict(
        input_sha256=sha(path),
        board=q.get("key"),
        models=[
            check(q, x)
            for x in [
                dict(
                    id=y["mpn"],
                    body_um=a["body"],
                    half_pitch_um=abs(site(y, "1")[3][0]),
                    esr=100,
                ),
                dict(
                    id="ABM3-8.000MHZ-D2Y-T",
                    body_um=[5200, 3400],
                    half_pitch_um=2050,
                    esr=140,
                ),
            ]
        ],
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("placements", nargs="+", type=Path)
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    result = dict(
        cases=[evaluate(path) for path in args.placements],
        scope="Fixed occupied body zones plus maximum pin proximity only. No assertion of pad, masks, assembly, rerouting or other rules. 25 um sensitivity lattice; a single entire-window blocker is also checked analytically.",
        alternative_source="https://abracon.com/Resonators/ABM3.pdf",
        alternative_sku="https://abracon.com/parametric/crystals/ABM3-8.000MHZ-D2Y-T",
        alternative_sha256="74a42fd33b5a0226229acd1657bdeb9c391711058c9dcdd391021d49506e9f23",
    )
    with args.out.open("x", encoding="utf8", newline="\n") as f:
        json.dump(result, f, indent=2)
    print(result["cases"][0]["models"])
