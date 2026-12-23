"""Descriptive layout measures for module packages, separate from L3 gates.

All spatial measures use the component side of a rectangular board and the
top view with Y up. No quality score rewards a denser but less usable design.
No claim of fixture access, wire bend radius, thermal or SI qualification.
"""

import argparse
from collections import Counter
import hashlib
import json
from math import dist, hypot
from pathlib import Path
import re

from layout_sources import passive_rows, rows, repeated_links


def load(path):
    return json.loads(Path(path).read_bytes())


def body(p):
    """Actual body orientation and nominal center (um), not the pad centroid."""
    package = p["package"]
    x, y = p["at"]
    dx, dy = package.get("body_offset", [0, 0])
    if p.get("bottom"):
        dx = -dx
    w, h = package["body"]
    assert p["rot"] in (0, 90, 180, 270)
    for _ in range(p["rot"] // 90):
        dx, dy = -dy, dx
        w, h = h, w
    x, y = x + dx, y + dy
    return x - w / 2, y - h / 2, x + w / 2, y + h / 2


def rectangle_gap(a, b):
    return hypot(max(a[0] - b[2], b[0] - a[2], 0), max(a[1] - b[3], b[1] - a[3], 0))


def mounting_clearance(board):
    """Component cases versus every other solder opening on the same face (plus PTH), including NC.

    Rectangles use a signed separation on intersection and Euclidean
    clearance when disjoint. Check after body tolerance and, for a side
    terminal, extend the reserved region through to its wire entry.
    """
    pads = []
    for part in board["parts"]:
        face = bool(part.get("bottom"))
        package = part["package"]
        for key, _, _, (u, v), code in package["sites"]:
            land = package["lands"][code]
            dx, dy = land["mask"]
            if dx == 0 or dy == 0:
                continue
            if face:
                u = -u
            for _ in range(part["rot"] // 90):
                u, v, dx, dy = -v, u, dy, dx
            a, b = part["at"]
            pads.append((part["id"], key, a + u, b + v, dx / 2, dy / 2, land["rect"], face, bool(land.get("pth_um"))))
    count = 0
    worst = None
    issues = []
    for part in board["parts"]:
        pface = bool(part.get("bottom"))
        package = part["package"]
        tol = package.get("tolerance", 0)
        x, y, u, v = body(part)
        limits = [x - tol, y - tol, u + tol, v + tol]
        if package["source"].get("mating", {}).get("entry") == "edge":
            edge = {0: 1, 90: 2, 180: 3, 270: 0}[part["rot"]]
            limits[edge] = [0, 0, *board["size"]][edge]
        left, low, right, high = limits
        for owner, key, a, b, r, s, rect, face, pth in pads:
            if owner == part["id"] or (face != pface and not pth):
                continue
            count += 1
            dx, dy = max(left - a, a - right), max(low - b, b - high)
            if rect:
                dx, dy = dx - r, dy - s
                gap = max(dx, dy) if max(dx, dy) <= 0 else hypot(max(0, dx), max(0, dy))
            else:
                gap = hypot(max(0, dx), max(0, dy)) - r
            if worst is None or gap < worst["gap_um"] or gap <= 0:
                row = dict(body=part["id"], pad=f"{owner}.{key}", gap_um=gap)
                if worst is None or gap < worst["gap_um"]:
                    worst = row
                if gap <= 0:
                    issues.append(row)
    return dict(
        pairs=count, worst=worst, conflicts=issues, status="FAIL" if issues else "PASS"
    )


def empty_rectangle(size, boxes):
    """Maximal axis-aligned unoccupied rectangle. No placement-grid rounding.

    Its left and right edges must hit an obstacle or the outline, otherwise
    the rectangle can grow. Sweep the merged Y intervals for each X span.
    """
    w, h = size
    obstacles = sorted(boxes, key=lambda b: b[1])
    left = {0, *(b[2] for b in obstacles if 0 < b[2] < w)}
    right = {w, *(b[0] for b in obstacles if 0 < b[0] < w)}
    best = (0, 0, 0, 0, 0)
    for x in sorted(left):
        for u in sorted(right, reverse=True):
            if (u - x) * h < best[0] or u <= x:
                break
            last = 0
            for a, b, c, d in obstacles:
                if c <= x or a >= u or d <= last or b >= h:
                    continue
                if b > last:
                    best = max(best, ((u - x) * (b - last), x, last, u, b))
                last = max(last, d)
                if last >= h:
                    break
            if last < h:
                best = max(best, ((u - x) * (h - last), x, last, u, h))
    area, x, y, u, v = best
    return dict(
        area_mm2=round(area / 1e6, 2),
        rect_mm=[i / 1000 for i in (x, y, u, v)],
        pct=round(100 * area / (w * h), 2),
    )


def copper(routes):
    lengths = {}
    layers = Counter()
    vias = segments = straight = diagonal = other = 0
    for r in routes:
        net = r["net"]
        assert net not in lengths
        lengths[net] = 0
        vias += len(r["vias"])
        for a, b, layer in r["lines"]:
            length = dist(a, b) / 1000
            lengths[net] += length
            layers[layer] += length
            segments += 1
            dx, dy = (abs(v - u) for v, u in zip(a, b))
            if not min(dx, dy):
                straight += 1
            elif dx == dy:
                diagonal += 1
            else:
                other += 1
    return dict(
        nets=len(lengths),
        segments=segments,
        axis=straight,
        diagonal=diagonal,
        other=other,
        vias=vias,
        track_mm=round(sum(lengths.values()), 2),
        layer_mm={str(k): round(v, 3) for k, v in sorted(layers.items())},
        net_mm={k: round(v, 3) for k, v in sorted(lengths.items())},
    )


def normalized_sites(parts):
    """Use projected numbered pads; unassigned pins cannot define a link."""
    for p in parts:
        pins = []
        bot = bool(p.get("bottom"))
        for key, _, _, (u, v), _ in p["package"]["sites"]:
            if key not in p["bind"]:
                continue
            if bot:
                u = -u
            for _ in range(p["rot"] // 90):
                u, v = -v, u
            x, y = p["at"]
            pins.append((key, p["bind"][key], ((x + u) / 1000, (y + v) / 1000)))
        yield p["id"], p["mpn"], pins, ("B.Cu" if bot else "F.Cu")


def repeated_near(board):
    """Compare explicitly paired local pads, including those on shared rails.

    Group the physical pad pairs by type, numbers and limit, independently of
    whether a bank rule matched them. Never infer pairings from a net name.
    """
    parts = {p["id"]: p for p in board["parts"]}
    pads = {}
    for ref, name, pins, face in normalized_sites(board["parts"]):
        for key, signal, at in pins:
            identity = (name, parts[ref]["package"]["kind"], face, key)
            pads[f"{ref}.{key}"] = (identity, signal, at, ref)
    groups = {}
    for a, b, limit in board["rules"].get("near", []):
        if a not in pads or b not in pads:
            continue
        first, last = sorted((a, b), key=lambda x: pads[x][0])
        i, signal, (x, y), owner = pads[first]
        j, other, (u, v), child = pads[last]
        if i == j or not signal or signal != other or owner == child:
            continue
        groups.setdefault((i, j, limit), []).append(
            (first, last, owner, child, (u - x, v - y))
        )
    reports = []
    for (_, _, limit), matches in sorted(groups.items()):
        if len(matches) < 2 or len({ref for r in matches for ref in r[2:4]}) != 2 * len(
            matches
        ):
            continue
        matches.sort()
        vec = [r[-1] for r in matches]
        reports.append(
            dict(
                limit_um=limit,
                pins=[r[:2] for r in matches],
                turns=[[parts[p]["rot"] for p in r[2:4]] for r in matches],
                spans_mm=[round(hypot(*v), 3) for v in vec],
                vector_range_mm=round(max(dist(a, b) for a in vec for b in vec), 3),
            )
        )
    return reports


def placement(board):
    assert all(p.get("package") for p in board["parts"])
    boxes = {p["id"]: body(p) for p in board["parts"]}
    front_boxes = {p["id"]: boxes[p["id"]] for p in board["parts"] if not p.get("bottom")}
    size = board["size"]
    w, h = size
    poly = board.get("outline") or []
    board_area = (
        abs(
            sum(
                poly[i][0] * poly[(i + 1) % len(poly)][1]
                - poly[(i + 1) % len(poly)][0] * poly[i][1]
                for i in range(len(poly))
            )
        )
        / 2
        if len(poly) >= 3
        else w * h
    )
    area = back_area = mx = my = 0
    bottom_count = 0
    centroids = []
    ports = []
    passive = []
    for p in board["parts"]:
        ref = p["id"]
        x0, y0, x1, y1 = box = boxes[ref]
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        a = (x1 - x0) * (y1 - y0)
        if p.get("bottom"):
            back_area += a
            bottom_count += 1
            pkg = p["package"]
            kind = pkg["kind"]
            if len(pkg["sites"]) == 2 and re.fullmatch("[CR]?[0-9]{4}", kind):
                passive.append((x / 1000, y / 1000, p["rot"], "back"))
            continue
        area += a
        mx += x * a
        my += y * a
        pkg = p["package"]
        kind = pkg["kind"]
        mating = pkg["source"].get("mating")
        if kind.startswith("TSW") or kind == "TSM-SV" or mating or pkg["source"].get("connector") is True:
            depth = min(x, y, w - x, h - y)
            clearance = min(x0, y0, w - x1, h - y1)
            gap = min(
                (rectangle_gap(box, other) for k, other in front_boxes.items() if k != ref),
                default=None,
            )
            ports.append(
                dict(
                    ref=ref,
                    package=kind,
                    mpn=p["mpn"],
                    center=[x / 1000, y / 1000],
                    turn=p["rot"],
                    depth_mm=depth / 1000,
                    body_inset_mm=clearance / 1000,
                    body_gap_mm=None if gap is None else round(gap / 1000, 3),
                    entry=mating["entry"] if mating else "header",
                    mate=mating.get("mate") if mating else None,
                )
            )
        else:
            centroids.append((x, y))
            if len(pkg["sites"]) == 2 and re.fullmatch("[CR]?[0-9]{4}", kind):
                passive.append((x / 1000, y / 1000, p["rot"], "front"))
    mates = Counter(p["mate"] for p in ports if p["mate"])
    pitch = [p["depth_mm"] for p in ports]
    all_rows = rows(ports)
    same = sorted({ref for r in all_rows for ref in r["refs"]})
    span = None
    if centroids:
        x, y = zip(*centroids)
        span = round((max(x) - min(x)) * (max(y) - min(y)) / (w * h) * 100, 2)
    return dict(
        parts=len(boxes),
        bottom_parts=bottom_count,
        mounting_holes=len(board.get("npth") or []),
        power_zones=len(board.get("zones") or []),
        mounting_clearance=mounting_clearance(board),
        board_mm=[w / 1000, h / 1000],
        area_mm2=round(board_area / 1e6, 2),
        front_body_pct=round(100 * area / board_area, 2),
        back_body_pct=round(100 * back_area / board_area, 2),
        body_centroid_mm=[round(mx / area / 1000, 3), round(my / area / 1000, 3)] if area else [0.0, 0.0],
        nonport_centers_bbox_pct=span,
        biggest_empty=empty_rectangle(size, front_boxes.values()),
        passives=passive_rows(passive),
        port_count=len(ports),
        centers_within_6mm=sum(0 <= v <= 6 for v in pitch),
        bodies_within_3mm=sum(0 <= p["body_inset_mm"] <= 3 for p in ports),
        deepest_center_mm=max(pitch, default=None),
        mean_depth_mm=round(sum(pitch) / len(pitch), 3) if pitch else None,
        port_rows=all_rows,
        repeated_links=repeated_links(
            list(normalized_sites(board["parts"])),
            ports,
            {p["id"]: p["package"]["kind"] for p in board["parts"]},
        ),
        repeated_near=repeated_near(board),
        ports_in_rows=len(same),
        same_mate_groups={
            m: sorted(p["ref"] for p in ports if p["mate"] == m)
            for m, count in mates.items()
            if count > 1
        },
        ports=ports,
        probe_nets=sorted(board["probes"]),
        port_labels=board["rules"].get("port_labels", {}),
    )


def panel_count(size, panel_mm, margin_um=7000, gap_um=2000):
    """Sensitivity only. One orientation per array, no mixed-size nesting.

    Seven mm from board to panel edge and two mm between boards follow
    Eurocircuits customer panel break-routing examples. No claim that any
    fabrication or assembly vendor has agreed these panel dimensions.
    """
    candidates = []
    for rot, (w, h) in enumerate((size, size[::-1])):
        cols, rows = [
            max(0, (1000 * a - 2 * margin_um + gap_um) // (b + gap_um))
            for a, b in zip(panel_mm, (w, h), strict=True)
        ]
        candidates.append((cols * rows, -rot, cols, rows))
    count, turn, cols, rows = max(candidates)
    return dict(
        panel_mm=panel_mm,
        angle=-90 * turn,
        columns=cols,
        rows=rows,
        units=count,
        panel_mm2_per_unit=round(panel_mm[0] * panel_mm[1] / count, 3)
        if count
        else None,
    )


def fabrication(board, folder):
    drill = Counter()
    for path in (folder / "cam").glob("*.drl"):
        tools = {}
        selected = None
        for row in path.read_text(encoding="ascii").splitlines():
            if row.startswith("T"):
                label, _, dia = row.partition("C")
                if dia:
                    tools[label] = round(float(dia) * 1000)
                else:
                    selected = tools[label]
            elif row.startswith("X"):
                assert selected and "Y" in row
                drill[selected] += 1
    count = 0
    through = 0
    for p in board["parts"]:
        lands = p["package"]["lands"]
        n = sum(bool(lands[k].get("pth_um")) for *_, k in p["package"]["sites"])
        through += int(n > 0)
        count += n
    w, h = board["size"]
    poly = board.get("outline") or []
    outline_len = (
        round(
            sum(dist(poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly)))
            / 1000,
            3,
        )
        if len(poly) >= 3
        else 2 * (w + h) / 1000
    )
    return dict(
        drill_hits=sum(drill.values()),
        tools_um=dict(sorted(drill.items())),
        through_parts=through,
        through_pins=count,
        aspect=round(w / h, 4),
        outline_length_mm=outline_len,
        panel_models=[panel_count([w, h], s) for s in ([326, 426], [250, 350])],
        quote=None,
        tool_clearance=None,
        fit=None,
    )


def checked(folder):
    receipt = load(folder / "receipt.json")
    if (
        not {"design.json", "source.json", "cam/L1.gbr", "cam/Mask1.gbr"}
        <= receipt["entries"].keys()
    ):
        raise ValueError("Missing front artwork or design in receipt")
    for name, expected in receipt["entries"].items():
        path = (folder / name).resolve()
        if (
            not path.is_relative_to(folder.resolve())
            or hashlib.sha256(path.read_bytes()).hexdigest() != expected
        ):
            raise ValueError(f"Stale or missing artifact {name}")
    return receipt


def projected_bodies(board, slope, mated):
    """Orthographic solid rectangular envelopes, projected to the board face.

    Slope is the horizontal direction toward the viewer per unit of height.
    A plug only extends the board-side envelope vertically. Neither actual
    plug width nor cable bend is inferred from the component model.
    """
    import shapely as sh

    sx, sy = slope
    shadows = []
    for part in board["parts"]:
        pkg = part["package"]
        h = pkg["height"]
        if mated:
            m = pkg["source"].get("mating") or {}
            h = max(h, m.get("mated_height_um") or h)
        x, y, u, v = body(part)
        far = sh.box(x - h * sx, y - h * sy, u - h * sx, v - h * sy)
        shadows.append(sh.union(sh.box(x, y, u, v), far).convex_hull)
    return sh.union_all(shadows)


def sightlines(board, folder, silk):
    """Fraction of verified ink covered by the nominal component envelopes."""
    import port_silk

    ink = {"tag": {}, "row": {}}
    files = {p.name: p.read_bytes() for p in (folder / "cam").iterdir()}
    assert silk == port_silk.review(files, board, artwork=ink)
    w = board["size"][0]
    # Same oblique axis used by board_mesh. Also test the four edges at 45°.
    axis = (0.22 * w / (0.75 * w - 2000), -0.67 * w / (0.75 * w - 2000))

    def evaluate(slope, mated):
        masks = projected_bodies(board, slope, mated)
        result = {}
        for key, groups in ink.items():
            hits = {}
            for ref, shape in groups.items():
                assert shape.area > 0
                pct = 100 * masks.intersection(shape).area / shape.area
                if pct > 1e-6:
                    hits[ref] = round(pct, 3)
            result[key] = dict(clear=len(groups) - len(hits), covered_pct=hits)
        return result

    return {
        "unmated_top": evaluate((0, 0), False),
        "unmated_angle": evaluate(axis, False),
        "plug_height_45": {
            k: evaluate(slope, True)
            for k, slope in dict(
                south=(0, -1), east=(1, 0), north=(0, 1), west=(-1, 0)
            ).items()
        },
        "cables": "UNKNOWN",
    }


def visible_gap(board, checked_layout):
    """Empty space after reserving the verified pin tables as reading areas."""
    tables = checked_layout.get("silk", {}).get("pinout") or []
    if isinstance(tables, dict):
        tables = [tables]
    guides = [t["rect_um"] for t in tables]
    bodies = [body(p) for p in board["parts"]]
    return dict(
        tables=len(guides),
        table_region_mm2=round(
            sum((u - x) * (v - y) for x, y, u, v in guides) / 1e6, 2
        ),
        biggest_empty=empty_rectangle(board["size"], bodies + guides),
    )


def aesthetics(board, place, routing, checked_layout=None):
    """Descriptive alignment & layout regularity metrics compatible with StylePrior/1."""
    ports = place["ports"]
    edge_ratio = (
        round(sum(0 <= p["body_inset_mm"] <= 3.5 for p in ports) / len(ports), 3)
        if ports
        else None
    )
    passives = place["passives"]
    collinear = (
        round(passives["aligned"] / passives["total"], 3)
        if passives["total"]
        else None
    )
    segs = routing["segments"]
    axis_ratio = round(routing["axis"] / segs, 3) if segs else None
    rots = Counter(p["rot"] % 180 for p in board["parts"])
    dominant_axis = (
        round(max(rots.values()) / len(board["parts"]), 3)
        if board["parts"]
        else None
    )
    silk = (checked_layout or {}).get("silk")
    silk_pad_overlaps = None
    silk_edge_overlaps = None
    silk_clearance_um = None
    if isinstance(silk, dict):
        if isinstance(silk.get("clearance_um"), (int, float)):
            silk_clearance_um = round(float(silk["clearance_um"]), 1)
            if silk_clearance_um > 0:
                silk_pad_overlaps = 0
                silk_edge_overlaps = 0
        if "pad_overlaps" in silk:
            silk_pad_overlaps = silk["pad_overlaps"]
        if "edge_overlaps" in silk:
            silk_edge_overlaps = silk["edge_overlaps"]
    return dict(
        aesthetic_only=True,
        front_body_pct=place["front_body_pct"],
        edge_connector_ratio=edge_ratio,
        collinear_passive_ratio=collinear,
        bus_routing_axis_ratio=axis_ratio,
        dominant_part_axis_ratio=dominant_axis,
        silk_clearance_um=silk_clearance_um,
        silk_pad_overlaps=silk_pad_overlaps,
        silk_edge_overlaps=silk_edge_overlaps,
        scope="Descriptive alignment & readability metrics for style comparison; never a DRC, electrical, or thermal pass.",
    )


def measure(folder, checked_layout=None):
    receipt = checked(folder)
    d = load(folder / "design.json")
    source = load(folder / "source.json")
    place = placement(d["board"])
    routing = copper(d["routes"])
    out = dict(
        revision=receipt["revision"],
        nominal_board_um=d["laminate"].get("nominal_board_um")
        or sum(d["board"]["copper"]) + sum(d["board"]["dielectric"]),
        copper_um=d["board"]["copper"],
        placement=place,
        routing=routing,
        thermal=None,
        fabrication=fabrication(d["board"], folder),
    )
    # Standalone measurement has no previous audit. Recover the tables from
    # the delivered legend and check them against the actual connector pins.
    if checked_layout is None:
        brief = receipt.get("execution", {}).get("brief", {})
        if (
            "instances" in brief
            or "layout" in brief
            or d.get("source", {}).get("layout")
        ):
            if not __debug__:
                raise RuntimeError("Physical readback requires Python assertions")
            from outline_readback import physical

            checked_layout = physical(folder, d, source, receipt).get("layout")
    if checked_layout is not None:
        out["reading_space"] = visible_gap(d["board"], checked_layout)
        if checked_layout.get("silk"):
            out["sightlines"] = sightlines(d["board"], folder, checked_layout["silk"])
    out["aesthetics"] = aesthetics(d["board"], place, routing, checked_layout)
    s = source.get("thermal_sensitivity")
    if s:
        out["thermal"] = dict(
            limit_k=s["limit_k"],
            nominal_k=round(s["nominal_k"], 3),
            rise_k_by_pitch_um={
                str(r["pitch_um"]): round(r["max_rise_k"], 3)
                if r.get("max_rise_k") is not None
                else None
                for r in s["rows"]
            },
            status=s["status"],
            mesh_qualified=s["mesh_qualified"],
        )
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    args = parser.parse_args()
    print(json.dumps(measure(args.package), ensure_ascii=False, indent=2))
