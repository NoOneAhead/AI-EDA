"""Emit unrouted public ECO decks and independent geometry diagnostics."""

import argparse
from pathlib import Path
from math import ceil, hypot
from itertools import combinations
import json
import re
import supply_trials_056 as v
import supply_layout_056 as layout


def enc(item):
    return (
        json.dumps(item, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        + "\n"
    ).encode()


def load_library(directory):
    records = {}
    for stem in ("index", "parts23"):
        raw = (directory / (stem + ".json")).read_bytes()
        v.need(
            v.sha(raw) == (directory / (stem + ".sha256")).read_text().strip(),
            "HDI library hash",
        )
        d = json.loads(raw)
        d = d["entries"] if stem == "index" else d
        v.need(not set(records).intersection(d), "library collision")
        records.update(d)
    return records


def make(src, trial, proposal):
    v.need(proposal["status"] == "LOCAL_GEOMETRY_ONLY", "local fit absent")
    old = v.index(src["board"]["parts"], "id")
    changes = v.index(
        [z for stage in proposal["changes"] for z in stage["changes"]], "id"
    )
    result = []
    for p in trial["parts"]:
        key = p["id"]
        z = changes.get(key, {"delta_um": [0, 0], "rot": old[key]["rot"]})
        result.append(
            p
            | {
                "at": [
                    x + y for x, y in zip(old[key]["at"], z["delta_um"], strict=True)
                ],
                "rot": z["rot"],
            }
        )
    return src["board"] | {"parts": result, "rules": trial["rules"]}


def straight(q, pad, net, all_pads, bind, deck):
    """Count individual orthogonal exit directions using actual grid and line.
    No candidate path is emitted. This does not establish joint routability."""
    at = q["pads"][pad]
    x, y = at[:2]
    a, b = at[2]
    step = deck["grid"]
    rad = deck["rules"]["width_um"].get(net, deck["line"]) / 2
    sep = deck["gap"] + rad
    bx, by, u, w = q["box"]
    X, Y = deck["size"]
    e = deck["rules"]["edge_um"] + rad
    nodes = [
        (i, j)
        for i in range(ceil((x - a) / step) * step, int(x + a) + 1, step)
        for j in range(ceil((y - b) / step) * step, int(y + b) + 1, step)
    ]
    obstacles = [
        t
        for k, t in all_pads.items()
        if bind.get(k) != net
        and abs(t[0] - bx) <= u + step + t[2][0] + sep
        and abs(t[1] - by) <= w + step + t[2][1] + sep
    ]
    good = 0
    for axis, direction in [(0, 1), (0, -1), (1, 1), (1, -1)]:
        side = (bx, by)[axis] * direction + (u, w)[axis]
        limit = (int(side // step) + 1) * step * direction
        for i, j in nodes:
            end = (limit, j) if axis == 0 else (i, limit)
            if min(end[0], end[1], X - end[0], Y - end[1]) < e:
                continue
            start = (i, j)
            if (limit - start[axis]) * direction <= 0:
                continue
            if all(
                hypot(
                    *(
                        max(
                            0,
                            min(start[k], end[k]) - t[k] - t[2][k],
                            t[k] - max(start[k], end[k]) - t[2][k],
                        )
                        for k in (0, 1)
                    )
                )
                >= sep
                for t in obstacles
            ):
                good += 1
                break
    return {"inside_pad_grid_nodes": len(nodes), "individual_straight_directions": good}


def check(deck, src, trial, lib):
    components = v.index(deck["parts"], "id")
    v.need(set(components) == set(trial["schematic"]["bom"]), "missing part")
    v.need(
        {q: d for q, d in deck.items() if q not in ("parts", "rules")}
        == {q: d for q, d in src["board"].items() if q not in ("parts", "rules")},
        "changed process, prober, stack or budget",
    )
    v.need(deck["rules"] == trial["rules"], "changed constraints")
    proc = lib[deck["process"]]
    v.need(
        proc["mask_bridge"] == 80
        and deck["gap"] == 150
        and deck["gap"] >= proc["min_gap"] + 2 * proc["etch"]
        and deck["line"] >= proc["min_line"] + 2 * proc["etch"],
        "invalid process",
    )
    v.need(
        not deck["locked"]
        and not deck.get("mounts")
        and not deck.get("coupled")
        and not deck.get("overhang")
        and not deck["npth"]
        and not deck["pairs"]
        and not deck["rules"].get("routing_keepout")
        and not deck["rules"].get("edge"),
        "unsupported constraints",
    )
    base = v.index(trial["parts"], "id")
    authorized = set(trial["substitutions"])
    for bank in trial["power_banks"].values():
        authorized.add(bank["cout"])
        d = src["supply_audit"]["split"]
        authorized.add(
            d["preload"]
            if bank["id"] == d["reg"]
            else src["supply_audit"]["preload"]["id"]
        )
    old = v.index(src["board"]["parts"], "id")
    objects = {}
    legacy = []
    for k, p in components.items():
        v.need(
            p == base[k] | {"at": p["at"], "rot": p["rot"]}, "package or binding drift"
        )
        v.need(
            k in authorized or (p["at"], p["rot"]) == (old[k]["at"], old[k]["rot"]),
            "unrelated displacement",
        )
        v.need(
            p["mpn"] not in lib and not p["package"].get("route_exclusion_um"),
            "library shadow or exclusion",
        )
        if not re.fullmatch(r"[A-Za-z0-9_+./-]{1,80}", p["mpn"]):
            legacy.append(p["mpn"])
        v.need(
            all(o["rect"] for o in p["package"]["lands"].values()),
            "unsupported round land",
        )
        v.need(
            deck["max_height"] is None or p["package"]["height"] <= deck["max_height"],
            "height",
        )
        z = layout.model(p, *p["at"], p["rot"])
        x, y, u, w = z["box"]
        W, H = deck["size"]
        v.need(min(x - u, y - w, W - x - u, H - y - w) >= 300, "body border")
        if k in deck["rules"]["window"]:
            lo, hi = deck["rules"]["window"][k]
            v.need(
                lo[0] <= x - u <= x + u <= hi[0] and lo[1] <= y - w <= y + w <= hi[1],
                "assembly window",
            )
        objects[k] = z
    for a, b in combinations(objects.values(), 2):
        v.need(layout.pair(a, b), f"pair {a['id']} {b['id']}")
    pads = {key: v0 for ob in objects.values() for key, v0 in ob["pads"].items()}
    inside = deck["rules"]["edge_um"]
    v.need(
        all(
            min(x - u, y - h, W - x - u, H - y - h) >= inside
            for x, y, (u, h), _ in pads.values()
        ),
        "copper edge",
    )
    near = deck["rules"]["near"]
    margins = [
        d - hypot(pads[a][0] - pads[b][0], pads[a][1] - pads[b][1]) for a, b, d in near
    ]
    v.need(min(margins) >= 0, "near")
    for a, b, lo, hi in deck["rules"]["distance"]:
        v.need(
            lo
            <= hypot(*(x - y for x, y in zip(components[a]["at"], components[b]["at"])))
            <= hi,
            "distance",
        )
    copper = float("inf")
    mask = float("inf")
    count = 0
    for a, b in combinations(pads.values(), 2):
        copper = min(copper, layout.gap(a, b, 2))
        mask = min(mask, layout.gap(a, b, 3))
        count += 1
    v.need(copper >= deck["gap"] and mask >= proc["mask_bridge"], "pad geometry")
    bind = {pin: n for n, pins in trial["schematic"]["nets"].items() for pin in pins}
    escapes = {
        pad: straight(objects[k], pad, bind[pad], pads, bind, deck)
        for k in sorted(trial["substitutions"])
        for pad in objects[k]["pads"]
        if pad in bind
    }
    unsupported = []
    sources = {}
    for k, p in components.items():
        for pin, _, role, *_ in p["package"]["sites"]:
            if role == "source":
                sources.setdefault(p["bind"][pin], []).append(k + "." + pin)
    for n, drivers in sources.items():
        if len(drivers) > 1:
            bank = trial["power_banks"][n]
            v.need(
                set(bank["ports"]["output"]) == set(drivers)
                and bank["transfer_count"] == 1,
                "parallel source conflict",
            )
            unsupported.append(
                {"rail": n, "physical_sources": drivers, "id": bank["id"]}
            )
    return {
        "pair_count": count,
        "min_pad_gap_um": copper,
        "min_web_um": mask,
        "minimum_near_margin_um": min(margins),
        "legacy_mpn_grammar": sorted(set(legacy)),
        "legacy_multisource_unsupported": unsupported,
        "endpoint_exit_screen": escapes,
        "nonstraight": [
            p for p, r in escapes.items() if not r["individual_straight_directions"]
        ],
        "no_grid_entry": [
            p for p, r in escapes.items() if not r["inside_pad_grid_nodes"]
        ],
    }


def batch(srcfile, trials, library, out, *, escape=False):
    raw = srcfile.read_bytes()
    src = json.loads(raw)
    t = json.loads(trials.read_bytes())
    v.need(v.sha(raw) == t["source_sha256"], "source hash")
    reports = v.audit(src, t, v.load())
    lib = load_library(library)
    out.mkdir(parents=True, exist_ok=True)
    for trial, r in zip(t["alternatives"], reports, strict=True):
        plan = layout.seek(src, trial, src["board"]["grid"])
        if plan["status"] != "LOCAL_GEOMETRY_ONLY":
            r["reserve_unavailable"] = plan
            plan = layout.seek(src, trial)
        r["local_position"] = plan
        if plan["status"] != "LOCAL_GEOMETRY_ONLY":
            continue
        deck = make(src, trial, plan)
        if escape:
            from supply_escape_057 import promote
            r["escape_poses"] = promote(deck, trial, plan)
        r["screen"] = check(deck, src, trial, lib)
        payload = enc(deck)
        key = v.sha(payload)
        file = "deck-" + key[:16] + ".json"
        (out / file).write_bytes(payload)
        r.update(
            deck=file,
            raw_sha256=key,
            trial_sha256=v.sha(enc(trial)),
            power_banks=trial["power_banks"],
            assessment="unrouted, no approval",
            gates=trial["unverified"],
            invalidations=trial["invalidated"],
        )
    obj = {
        "schema": "LocalDeckEvidence/1",
        "source_sha256": v.sha(raw),
        "trials_sha256": v.sha(trials.read_bytes()),
        "cards_sha256": t["reviewed_book"],
        "reports": reports,
        "production": False,
        "scope": "No prior route or hand anchor. Legacy compatibility diagnostics. Grid exits are checked independently on empty copper only.",
    }
    (out / "index.json").write_bytes(
        (json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    )
    return obj


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ["source", "trials", "hdi_library", "output"]:
        ap.add_argument(name, type=Path)
    x = ap.parse_args()
    info = batch(x.source, x.trials, x.hdi_library, x.output)
    for r in info["reports"]:
        print(
            r.get("deck"),
            r.get("screen", {}).get("nonstraight"),
            r["local_position"]["status"],
        )
