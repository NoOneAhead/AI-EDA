"""Offline evidence extractor. Only this research step needs an Atlas checkout.

The solver reads a layout declaration, never this cache. Keep normalized
measurements, source URLs and digests; do not redistribute third-party boards.
"""

import argparse
import gzip
import hashlib
import json
from collections import Counter
from itertools import combinations
import math
from pathlib import Path
import re
import sys


def read_atlas(cache, key):
    assert re.fullmatch("[a-f0-9]{24}", key)
    data = json.loads((cache / "files" / key[:2] / (key + ".json")).read_bytes())
    s = data["sha256"]
    assert (
        re.fullmatch("[a-f0-9]{64}", s) and data["id"] == key and data["tree_checked"]
    )
    raw = gzip.decompress((cache / "objects" / s[:2] / (s + ".gz")).read_bytes())
    assert data["bytes"] == len(raw) and hashlib.sha256(raw).hexdigest() == s
    assert (
        hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
        == data["git_blob"]
    )
    assert data["revision"] in data["url"] and data["url"].startswith(
        "https://github.com/"
    )
    return raw, {k: data[k] for k in ("url", "sha256", "git_blob", "revision")}


def passive_rows(centers):
    matches = set()
    for (ia, a), (ib, b) in combinations(enumerate(centers), 2):
        x, y, angle, face = a
        u, v, direction, layer = b
        if (
            face == layer
            and angle % 180 == direction % 180
            and math.hypot(x - u, y - v) <= 10.0
            and min(abs(x - u), abs(y - v)) <= 0.100001
        ):
            matches.update((ia, ib))
    return dict(aligned=len(matches), total=len(centers))


def rows(ports):
    """Look for parallel rows, within one true package type and direction."""
    result = []
    grouped = {}
    for p in ports:
        family = (p["package"], p.get("mpn"), p["turn"])
        grouped.setdefault(family, []).append(p)
    for vertical in (False, True):

        def key(point):
            return point["center"][int(not vertical)]

        for (pkg, _, _), group in sorted(grouped.items()):
            bands = []
            for p in sorted(group, key=key):
                if not bands or key(p) - key(bands[-1][0]) > 0.100001:
                    bands.append([])
                bands[-1].append(p)
            for subset in bands:
                if len(subset) >= 2:
                    subset.sort(key=lambda p: p["center"][int(vertical)])
                    result.append(
                        dict(
                            axis="Y" if vertical else "X",
                            package=pkg,
                            refs=[p["ref"] for p in subset],
                            spacing_mm=[
                                round(math.dist(a["center"], b["center"]), 3)
                                for a, b in zip(subset, subset[1:])
                            ],
                        )
                    )
    return result


def repeated_links(objects, ports, footprints):
    """Compare repeated first hops, without relying on channel names or board origin.

    A candidate uses the same connector package, direction and pin, and a
    unique corresponding load pin with the same part value, footprint and
    layer. Shared nets and common devices are excluded. Spans are projected,
    so no transfer of wire delay or electrical equivalence is implied.
    """
    by_ref = Counter(ref for ref, *_ in objects)
    plugs = {p["ref"]: p for p in ports if by_ref[p["ref"]] == 1}
    nets = {}
    for ref, value, sites, face in objects:
        for pad, net, at in sites:
            nets.setdefault(net, []).append((ref, pad, value, face, at))
    families = {}
    for net, pins in nets.items():
        if not 2 <= len(pins) <= 6:
            continue
        connectors = [p for p in pins if p[0] in plugs]
        if len(connectors) != 1:
            continue
        [(ref, key, _, _, (x, y))] = connectors
        port = plugs[ref]
        for owner, pad, value, face, (u, v) in pins:
            if (
                owner in plugs
                or not owner
                or by_ref[owner] != 1
                or value.strip() in ("", "~")
            ):
                continue
            signature = (
                port["package"],
                port.get("mpn", ""),
                port["turn"],
                key,
                value,
                footprints[owner],
                pad,
                face,
            )
            families.setdefault(signature, []).append((net, ref, owner, (u - x, v - y)))
    reports = []
    for signature, paths in sorted(families.items()):
        count = len(paths)
        if count < 2 or any(
            len({path[i] for path in paths}) != count for i in range(3)
        ):
            continue
        paths.sort(key=lambda p: p[1])
        offsets = [d for *_, d in paths]
        spans = [math.hypot(*d) for d in offsets]
        error = max(math.dist(a, b) for a, b in combinations(offsets, 2))
        reports.append(
            dict(
                port_pin=signature[3],
                device=signature[4],
                pad=signature[6],
                layer=signature[7],
                channels=[[spec[1], spec[2]] for spec in paths],
                spans_mm=[round(v, 3) for v in spans],
                span_range_mm=round(max(spans) - min(spans), 3),
                vector_range_mm=round(error, 3),
            )
        )
    return reports


def local_links(objects):
    """Compare low fanout port paths, using transformed pad-to-pad spans.

    Report only the bus leads of observed eight-pin line transceivers. A
    protection/series stage can separate nets. Never silently jump that stage.
    """
    result = []
    for name, device, sites, face in objects:
        if not re.match(r"(?:THVD14|MAX3485|SN65HVD23|TJA1042)", device, re.I):
            continue
        bus = [p for p in sites if p[0] in ("6", "7")]
        if len(bus) != 2 or len({s[1] for s in bus}) != 2:
            continue
        for pin, net, point in sorted(bus):
            targets = []
            for ref, _, pins, target_face in objects:
                if ref == name:
                    continue
                for number, n, end in pins:
                    if n == net:
                        targets.append(
                            dict(
                                pin=f"{ref}.{number}",
                                face=target_face,
                                span_mm=round(math.dist(point, end), 3),
                            )
                        )
            if targets and len(targets) <= 12:
                result.append(
                    dict(
                        pin=f"{name}.{pin}",
                        part=device,
                        face=face,
                        net=net,
                        targets=sorted(targets, key=lambda k: (k["span_mm"], k["pin"])),
                    )
                )
    return result


def summarize(raw):
    from atlas.sexpr import atom, child, field, forms, many, props

    def point(line, field):
        return tuple(map(float, child(line, field)[1:3]))

    ports, passives, edges, objects = [], [], [], []
    footprints = {}
    lengths = Counter()
    fonts = Counter()
    orientations = Counter()
    holes = silk = count = vias = 0
    for f in forms(raw, "kicad_pcb"):
        layer = field(f, "layer")
        if f[0] == "gr_text" and layer == "F.SilkS" and atom(f).strip():
            silk += 1
            at = child(f, "at")
            if at:
                turn = float(atom(at, 3, "0")) % 360
                orientations[str(round(turn, 3))] += 1
            text = child(f, "effects")
            font = child(text, "font") if text else None
            dims = child(font, "size") if font else None
            if dims and len(dims) == 3:
                fonts[str(round(float(dims[1]), 3))] += 1
        elif f[0] == "segment":
            a, b = point(f, "start"), point(f, "end")
            dx, dy = (abs(x - y) for x, y in zip(a, b))
            angle = (
                "orthogonal"
                if min(dx, dy) < 0.00001
                else ("diagonal_45" if abs(dx - dy) < 0.00001 else "other")
            )
            lengths[angle] += math.dist(a, b)
        elif f[0] == "via":
            vias += 1
        elif layer == "Edge.Cuts":
            edges.extend(point(f, k) for k in ("start", "mid", "end") if child(f, k))
        elif f[0] in ("footprint", "module"):
            if atom(f).split(":")[-1].startswith("MountingHole"):
                holes += 1
            count += layer == "F.Cu"
            ref = props(f).get("Reference") or next(
                (atom(v, 2) for v in many(f, "fp_text") if atom(v) == "reference"), ""
            )
            x, y = point(f, "at")
            angle = float(atom(child(f, "at"), 3, "0"))
            t = math.radians(angle)
            pad = [point(p, "at") for p in many(f, "pad") if atom(p) and child(p, "at")]
            if not pad:
                continue
            sites = []
            for pin in many(f, "pad"):
                link = child(pin, "net")
                if (
                    link
                    and len(link) > 1
                    and link[-1]
                    and atom(pin)
                    and child(pin, "at")
                ):
                    a, b = point(pin, "at")
                    sites.append(
                        (
                            atom(pin),
                            link[-1],
                            (
                                x + a * math.cos(t) + b * math.sin(t),
                                y + b * math.cos(t) - a * math.sin(t),
                            ),
                        )
                    )
            value = props(f).get("Value") or next(
                (atom(v, 2) for v in many(f, "fp_text") if atom(v) == "value"), ""
            )
            objects.append((ref, value, sites, layer))
            footprints[ref] = atom(f).split(":")[-1]
            if layer != "F.Cu":
                continue
            u, v = (sum(xx) / len(pad) for xx in zip(*pad))
            x += u * math.cos(t) + v * math.sin(t)
            y += v * math.cos(t) - u * math.sin(t)
            if re.fullmatch("[RC][0-9]+", ref) and len(pad) == 2:
                passives.append((x, y, angle, layer))
            kind = atom(f).split(":")[-1]
            if re.fullmatch("J[0-9]+", ref) or re.match(
                "JST_|PhoenixContact_|TerminalBlock_", kind
            ):
                ports.append(
                    dict(ref=ref, package=kind, center=[x, y], turn=angle % 360)
                )
    assert edges, "no edge bounding sample"
    x, y = zip(*edges)
    margin = [
        min(u - min(x), max(x) - u, v - min(y), max(y) - v)
        for u, v in (p["center"] for p in ports)
    ]
    return dict(
        extent_sample_mm=[round(max(z) - min(z), 3) for z in (x, y)],
        counted_mount_footprints=holes,
        front_footprints=count,
        front_gr_text=silk,
        front_text_degrees=dict(sorted(orientations.items())),
        front_text_first_size_mm=dict(sorted(fonts.items())),
        passive_centers=passive_rows(passives),
        front_connector_sample=len(ports),
        centers_within_6mm_of_box=sum(0 <= a <= 6 for a in margin),
        same_part_rows=rows(ports),
        local_links=local_links(objects),
        repeated_links=repeated_links(objects, ports, footprints),
        via_count=vias,
        straight_track_mm={k: round(v, 2) for k, v in sorted(lengths.items())},
    )


def extract(root, selection):
    sys.path.insert(0, str(root.resolve()))
    records = []
    for item in selection:
        pcb, board = read_atlas(root / ".local", item["pcb"])
        _, sheet = read_atlas(root / ".local", item["sheet"])
        assert (
            board["revision"] == sheet["revision"]
            and item["project"] + "/blob/" in board["url"]
        )
        assert item["project"] + "/blob/" in sheet["url"]
        assert (
            item["overlap"]["status"] == "consistent_on_overlap"
            and not item["overlap"]["disputed"]
        )
        records.append(
            dict(**item, pcb_source=board, sheet_source=sheet, geometry=summarize(pcb))
        )
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("atlas", type=Path)
    parser.add_argument("selection", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = extract(args.atlas, json.loads(args.selection.read_bytes()))
    args.output.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
