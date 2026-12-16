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


def _objects(b, r, layer):
    import readback_034 as rb
    from carrier_physical_061 import extensions, flash

    traces = {}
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
            traces[j] = len(items) - 1
    return items, traces


def _contacts(b, r, layer, moved):
    """Pairwise incidence with the actual land, barrel or segment, prior to union."""
    from readback_034 import core

    items, segments = _objects(b, r, layer)
    axes = [core(x) for x in items]
    contacts = set()
    for j in moved:
        center, radius = axes[segments[j]]
        for k, (other, width) in enumerate(axes):
            if k != segments[j] and center.distance(other) <= radius + width + 1e-8:
                contacts.add((j, k))
    return contacts


def gap_witness(b, r, i, expected, *, pocket=False):
    """Rebuild pre-edit copper and demand a matching visible slit."""
    import shapely as sh
    import readback_034 as rb
    from carrier_window_061 import slit_witness

    items, traces = _objects(b, r, r["lines"][i][2])
    mark = items[traces[i]]
    axis, radius = rb.core(mark)
    peers = []
    for other in items:
        shaft, rad = rb.core(other)
        gap = axis.distance(shaft) - rad - radius
        if 0 < gap < b["gap"] and ceil(gap - 1e-8) == expected:
            peers.append(other)
    copper = sh.union_all([rb.geometry(cmd) for cmd in items])
    if pocket:
        # Verify the maximum depth on the actual copper union. In particular
        # an interior sample on a lattice is insufficient at a diagonal tip.
        def covers(ring):
            gap = sh.Polygon(ring).difference(copper)
            if gap.is_empty or not gap.buffer(-63.5).is_empty or gap.distance(axis)>radius+1e-5:
                return False
            depth = max(sh.Point(p).distance(axis) for p in ring.coords) - radius
            return ceil(depth-1e-8) == expected
        need(any(covers(k) for p in sh.get_parts(copper) for k in p.interiors), "power branch void")
        return
    need(any(slit_witness(mark, other, copper) for other in peers), "no matching pre-edit return slit")


def _undo_strap(r, e, cap, b, etch):
    """Recover two parallel via legs and their additional full-width link."""
    from math import dist
    ids, old, edge = e["ids"], e["was"], e["edge"]
    start, shift = e["start"], e["advance_um"]
    a, z, layer = edge
    need(all(type(k) is int for k in [start, shift, layer, *ids]) and len(set(ids)) == len(ids) == 2
         and 0 <= min(ids) < max(ids) < start and layer in (1, len(b["copper"]))
         and (a[0] == z[0]) != (a[1] == z[1])
         and 0 < e["gap_um"] == dist(a,z) - cap < b["gap"]
         and all(str(i) not in r.get("width_um", {}) for i in [*ids,*range(start,len(r["lines"]))]),
         "power strap")
    tail, span = [], []
    axis = int(a[0] != z[0])
    for j, was, joint in zip(ids, old, (a,z), strict=True):
        x, y, l = was
        need(l==layer and x[1-axis]==y[1-axis]==joint[1-axis] and x!=y, "strap leg")
        span.append(abs(x[axis]-y[axis]))
        barrel = next((p for p in (x,y) if dist(joint,p)==shift and
                       any(v["at"]==p for v in r["vias"])), None)
        need(barrel is not None and min(x[axis],y[axis]) <= joint[axis] <= max(x[axis],y[axis])
             and r["lines"][j] == [joint if p == barrel else p for p in (x,y)] + [l],
             "strap via or leg")
        if shift:
            tail.append([barrel,joint,l])
        r["lines"][j] = was
    reach=cap//2-2*etch-1
    need(2<=min(span)<=cap+reach and shift==(0 if min(span)<=reach else min(min(span)//3,reach))
         and r["lines"][start:]==tail+[edge], "strap suffix")
    del r["lines"][start:]


def _undo_slide(r,e,b,cap,etch):
    i, ids, edge, gap, delta=(e[k] for k in ("index","ids","edge","radial_um","delta_um"))
    a,z,l=edge
    dx,dy=delta
    need(all(type(t) is int for t in (i,l,gap,dx,dy,*ids)) and ids[0]==i
         and 3<=len(ids)==len(set(ids)) and 0<=min(ids)<=max(ids)<len(r["lines"])
         and (dx==0)!=(dy==0) and 0<gap<=b["gap"] and abs(dx)+abs(dy)==gap+2*etch+1
         and l in (1,len(b["copper"])) and a!=z and (a[0]-z[0])*dx+(a[1]-z[1])*dy==0
         and all(r["width_um"][str(j)]<cap for j in ids), "power branch slide")
    ends=[[x+dx,y+dy] for x,y in (a,z)]
    need(r["lines"][i]==[*ends,l], "slide endpoint")
    final = _contacts(b, r, l, ids)
    touched=[i]
    for old,new in zip([a,z],ends):
        neighbors=0
        need(all(v["at"] not in (old,new) for v in r["vias"]), "moved vertical contact")
        for k,line in enumerate(r["lines"]):
            if k==i or line[2]!=l or new not in line[:2]:
                continue
            slot=line[:2].index(new)
            other=line[1-slot]
            u,v=other[0]-old[0],other[1]-old[1]
            need(k in ids and k not in touched and u*dy==v*dx and
                 u*(u-dx)+v*(v-dy)>0, "slide adjacency")
            line[slot]=old
            touched.append(k)
            neighbors+=1
        need(neighbors>0, "floating slide")
    need(ids==touched, "missing shifted stem")
    r["lines"][i]=edge
    need(_contacts(b, r, l, ids) <= final, "slide broke a local copper contact")
    gap_witness(b,r,i,gap)


def undo_joints(s, rows, root):
    """Bind the power branch changes before the balancing and DFT stages."""
    b, log = s["board"], s["joints"]
    edits = log["edits"]
    need(log["before_sha256"] == s["power_face"]["after_sha256"]
         and log["after_sha256"] == digest(list(rows.values()))
         and len(edits)+len(log["rejected"]) <= log["limit"] == 32
         and b["rules"]["power"] and not (b["pairs"] or b.get("coupled")),
         "power joint history")
    process = reference(Path(root)/"library/hdi/index.json")["entries"][b["process"]]
    need(not process["buildup"], "power joint process")
    etch = process["etch"]
    prev={}
    for e in reversed(edits):
        n = e["net"]
        r = rows[n]
        cap = b["rules"]["width_um"][n]
        need(n not in b["locked"] and n not in b["rules"]["clearance"] and not r["probe"]
             and all(type(e[k]) is int for k in ("before","after"))
             and 0<=e["after"]<e["before"]<=log["limit"]
             and e["after"]==prev.get(n,e["after"])
             and all(v["drill"]=="through" and not any(v[k] for k in ("vip","filled","capped","nfp","backdrill"))
                     for v in r["vias"]), "power joint scope")
        prev[n]=e["before"]
        if e["kind"]=="slide":
            _undo_slide(r,e,b,cap,etch)
        elif e["kind"]=="strap":
            _undo_strap(r,e,cap,b,etch)
        else:
            i,old,new,rad=(e[k] for k in ("index","from_um","to_um","radial_um"))
            need(e["kind"] in ("land","pocket") and all(type(x) is int for x in (i,old,new,rad))
                 and 0<=i<len(r["lines"]) and r["lines"][i]==e["edge"]
                 and e["edge"][2] in (1,len(b["copper"])) and r["width_um"][str(i)]==new
                 and 0<rad<=b["gap"] and b["line"]<=old<new<cap
                 and new==old+2*(rad+2*etch+1), "power branch width")
            r["width_um"][str(i)]=old
            gap_witness(b,r,i,rad,pocket=e["kind"]=="pocket")
    need(digest(list(rows.values()))==log["before_sha256"], "undeclared power joint edit")
    return log["after_sha256"]
