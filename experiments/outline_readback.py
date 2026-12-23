"""Check fixed, bounded and free outline provenance independently of the solver.

The selected board must match the actual marked inventory. Re-check ordering
from recorded trial summaries. No claim about the geometry of discarded
boards is possible without running their fixed-size declarations separately.
"""

from decimal import Decimal
from hashlib import sha256
import json
from math import dist

from carrier_physical_061 import check


def pair(mm):
    check(
        isinstance(mm, list)
        and len(mm) == 2
        and all(type(x) in (int, float) for x in mm),
        "E_SIZE_PAIR",
    )
    values = [Decimal(str(x)) * 1000 for x in mm]
    check(all(x == int(x) and x > 0 for x in values), "E_SIZE_UNITS")
    return list(map(int, values))


def limits(brief, size):
    check(len(size) == 2 and all(type(x) is int and x > 0 for x in size), "E_OUTLINE")
    if "size_mm" in brief:
        check("sizing" not in brief and size == pair(brief["size_mm"]), "E_OUTLINE")
        return None
    policy = brief.get("sizing", {})
    check(
        isinstance(policy, dict)
        and set(policy) <= {"min_mm", "max_mm", "trials", "compact"}
        and type(policy.get("compact", False)) is bool,
        "E_SIZE_OPTIONS",
    )
    count = policy.get("trials", 5)
    a, b = pair(policy.get("min_mm", [12, 12])), pair(policy.get("max_mm", [200, 200]))
    check(
        type(count) is int
        and 1 <= count <= 8
        and all(12000 <= lo <= v <= hi <= 200000 for lo, v, hi in zip(a, size, b)),
        "E_OUTLINE",
    )
    return a, b, count, ("bounded" if {"min_mm", "max_mm"} & policy.keys() else "free")


def verify(folder, brief, live, receipt):
    size = live["board"]["size"]
    bound = limits(brief, size)
    path = folder / "sizing.json"
    index = receipt["entries"]
    check(
        (bound is not None)
        == path.is_file()
        == ("sizing.json" in index)
        == ("sizing_index" in receipt)
        == ("sizing_origin" in receipt),
        "E_SIZE_HISTORY",
    )
    if not bound:
        return None
    raw = path.read_bytes()
    check(sha256(raw).hexdigest() == index["sizing.json"], "E_SIZE_HASH")
    h = json.loads(raw)
    a, b, cap, mode = bound
    rows = h["trials"]
    admin = h["selected"]
    check(
        h["schema"] == "OutlineSearch/1"
        and (h["min_um"], h["max_um"], h["requested_trials"], h["policy"]) == bound
        and bool(h.get("compact", False)) == bool(brief.get("sizing", {}).get("compact", False))
        and 1 <= len(rows) <= cap
        and len(rows) == len(h["candidates_um"])
        and len({tuple(v) for v in h["candidates_um"]}) == len(rows)
        and type(admin) is int
        and 0 <= admin < len(rows)
        and receipt["sizing_index"] == admin,
        "E_SIZE_TRIALS",
    )
    eligible = []
    for i, row in enumerate(rows):
        xy = row["size_um"]
        limits(brief, xy)
        check(
            xy == h["candidates_um"][i] and type(row["eligible"]) is bool,
            "E_SIZE_SAMPLE",
        )
        area = xy[0] * xy[1]
        check(row.get("area_um2", area) == area, "E_SIZE_AREA")
        if not row["eligible"]:
            continue
        check(
            not row.get("open")
            and not row.get("holds")
            and type(row["vias"]) is int
            and row["vias"] >= 0
            and type(row["track_um"]) is int
            and row["track_um"] >= 0,
            "E_SIZE_FEASIBILITY",
        )
        check(
            row.get("mesh") != "FAIL"
            and (("limit_k" in row) == ("mesh" in row) == ("peak_rise_k" in row)),
            "E_SIZE_THERMAL",
        )
        band = 3
        if "limit_k" in row and row.get("peak_rise_k") is not None:
            limit, t = row["limit_k"], row["peak_rise_k"]
            check(t <= limit and row.get("mesh") != "FAIL", "E_SIZE_THERMAL")
            if row.get("mesh") == "screened":
                band = 0 if t <= limit * 0.90 else 1 if t <= limit * 0.95 else 2
        check(area == row["area_um2"] and band == row["thermal_band"], "E_SIZE_RANK")
        eligible.append((band, area, row["vias"], row["track_um"], i))
    check(eligible, "E_SIZE_NO_WINNER")
    best_band, least_area, *_ = min(eligible)
    shortlist = [
        (holes, total, area, i)
        for group, area, holes, total, i in eligible
        if group == best_band and area <= least_area * 11 // 10
    ]
    check(min(shortlist)[-1] == admin, "E_SIZE_SELECTION")
    selected = rows[admin]
    check(
        selected["size_um"] == size and receipt["sizing_origin"] == selected["key"],
        "E_SIZE_WINNER",
    )
    if "parent" not in receipt or (
        receipt.get("moves") and "changes" in receipt["moves"][-1]
    ):
        runs = live["routes"]
        length = sum(int(dist(u, v) + 0.5) for r in runs for u, v, _ in r["lines"])
        check(
            selected["key"] == live["key"] == receipt["board"]
            and selected["track_um"] == length
            and selected["vias"] == sum(len(r["vias"]) for r in runs),
            "E_SIZE_COPPER",
        )
        if "instances" in brief:
            check(
                h["basis"]["parts"] == len(live["board"]["parts"])
                and h["basis"]["contacts"]
                == sum(len(p["package"]["sites"]) for p in live["board"]["parts"]),
                "E_SIZE_PARTS",
            )
        evidence = json.loads((folder / "source.json").read_bytes()).get(
            "thermal_sensitivity", {}
        )
        check(("limit_k" in evidence) == ("limit_k" in selected), "E_SIZE_TEMPERATURE")
        if "limit_k" in selected:
            peaks = [r["max_rise_k"] for r in evidence["rows"] if "max_rise_k" in r]
            peaks.extend([evidence["nominal_k"], receipt["power"]["max_rise_k"]])
            check(
                selected["mesh"] == evidence["status"]
                and selected["limit_k"] == evidence["limit_k"]
                and abs(selected["peak_rise_k"] - max(peaks)) < 1e-8,
                "E_SIZE_TEMPERATURE",
            )
    return dict(
        policy=mode,
        min_um=a,
        max_um=b,
        selected=admin,
        trials=len(rows),
        eligible=len(eligible),
        size_um=size,
        origin=receipt["sizing_origin"],
    )


def physical(folder, live, source, receipt):
    """Bind any port and outline declaration to the current physical revision."""
    brief = receipt["execution"]["brief"]
    check(
        brief.get("layout")
        == live["source"].get("layout")
        == source["source"].get("layout"),
        "E_LAYOUT_PROVENANCE",
    )
    evidence = {}
    ledger = verify(folder, brief, live, receipt)
    if ledger:
        evidence["sizing"] = ledger
    if "layout" in brief or (live.get("port") or {}).get("swd"):
        from connector_readback import verify as connectors

        evidence["layout"] = connectors(folder, brief, live, receipt)
    return evidence
