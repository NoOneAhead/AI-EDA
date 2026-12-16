"""Reverse only reported pre-DFT return edits before checking preceding stages."""
from pathlib import Path
from math import ceil

from peer_origin_061 import digest, need
from readback_034 import reference


def _bar(lines, widths, a, b, layer, reach):
    # Common perpendicular offset to the previously existing opposite bar.
    bars = {(tuple(x), tuple(y)) for i,(p,q,z) in enumerate(lines)
            if z == layer and str(i) not in widths for x,y in ((p,q),(q,p))}
    for u,p in bars:
        if u != tuple(a):
            continue
        dx, dy = p[0] - a[0], p[1] - a[1]
        if (dx == 0) == (dy == 0) or abs(dx) + abs(dy) >= reach:
            continue
        q = b[0] + dx, b[1] + dy
        if (dx == 0) != (a[0] == b[0]) and (tuple(b), q) in bars and (p, q) in bars:
            return True
    return False


def undo_power_face(s, rows, root=Path(".")):
    b, log = s["board"], s["power_face"]
    edits = log["edits"]
    need(log["before_sha256"] == s["surface"]["after_sha256"]
         and log["after_sha256"] == digest(list(rows.values()))
         and type(log["tried"]) is int
         and log["tried"] == len(edits) + len(log.get("rejected", [])) <= 32, "return history")
    if edits:
        n = b["ground"]
        r = rows[n]
        count = len(b["copper"])
        cap = b["rules"]["width_um"][n]
        lib = Path(root) / "library/hdi"
        need(b["process"] in ("ML", "ML23"), "unknown return process")
        policy = (reference(lib / "index.json")["entries"]["ML"] if b["process"] == "ML"
                  else reference(lib / "parts23.json")["ML23"])
        etch = policy["etch"]
        need(not policy["buildup"] and not b.get("coupled") and not b["pairs"]
             and n not in b["locked"] and n in b["planes"].values() and b["rules"]["power"]
             and all(v["drill"] == "through" and v["first"] == 1 and v["last"] == count
                     and not any(v[k] for k in ("vip","filled","capped","nfp","backdrill"))
                     for v in r["vias"]), "protected return")
        lines, widths = r["lines"], r.get("width_um", {})
        held = log["held"]
        for e in reversed(edits):
            i, old, w, gap = (e[k] for k in ("index","from_um","width_um","gap_ceil_um"))
            need(e["net"] == n and all(type(k) is int for k in (i,w,gap,held,e["after"],e["before"]))
                 and 0 <= i < len(lines) and lines[i] == e["edge"] and 0 < gap <= b["gap"]
                 and 32 >= e["before"] > held == e["after"] >= 0, "return edit")
            held = e["before"]
            a, z, layer = lines[i]
            need(a != z and layer in (1,count), "outer return edge")
            if old is not None:
                need(type(old) is int and b["line"] <= old < w <= cap and widths[str(i)] == w
                     and w == old + 2 * (gap + 2 * etch + 1), "return local width")
                widths[str(i)] = old
                gap_witness(b, r, i, gap)
            else:
                need(i == len(lines)-1 and str(i) not in widths and w == cap
                     and (a[0] == z[0] or a[1] == z[1])
                     and abs(a[0]-z[0]) + abs(a[1]-z[1]) == cap + gap
                     and all(any(v["at"] == p for v in r["vias"]) for p in (a,z))
                     and _bar(lines[:-1], widths, a, z, layer, cap - 2*etch), "unanchored return bar")
                lines.pop()
    need(digest(list(rows.values())) == log["before_sha256"], "undeclared return edit")
    return log["after_sha256"]


def gap_witness(b, r, i, expected):
    """Rebuild pre-edit copper and demand a matching visible slit."""
    import shapely as sh
    import readback_034 as rb
    from carrier_physical_061 import extensions, flash
    from carrier_window_061 import slit_witness
    a, z, layer = r["lines"][i]
    cap = b["rules"]["width_um"][r["net"]]
    n = len(b["copper"])
    items = []
    for p in b["parts"]:
        site = (*p["at"], n if p["bottom"] else 1, p["rot"])
        for pin, _, _, xy, key in p["package"]["sites"]:
            if p["bind"].get(pin) != r["net"]:
                continue
            pad = p["package"]["lands"][key]
            need(not pad.get("chamfer_um") and not pad.get("vip_um"), "special return land")
            thru = pad.get("pth_um")
            if thru or site[2] == layer:
                pt, w, h = rb.pose(site, *xy, *pad["size"])
                items.append(flash(pt, w, None if thru else h))
                items.extend(extensions(site, xy, pad))
    items.extend(flash(tuple(v["at"]), v["land"]) for v in r["vias"])
    for j,(x,y,k) in enumerate(r["lines"]):
        if k == layer:
            w = r["width_um"].get(str(j), cap)
            items.append((True, "round", w, w, tuple(x), tuple(y)))
            if j == i:
                mark = items[-1]
    axis, radius = rb.core(mark)
    peers = []
    for other in items:
        shaft, rad = rb.core(other)
        gap = axis.distance(shaft) - rad - radius
        if 0 < gap < b["gap"] and ceil(gap - 1e-8) == expected:
            peers.append(other)
    copper = sh.union_all([rb.geometry(cmd) for cmd in items])
    need(any(slit_witness(mark, other, copper) for other in peers), "no matching pre-edit return slit")
