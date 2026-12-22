"""Render computed board geometry as a review model. No placement or routing.

Renders use real board coordinates, drills, sites and package envelopes. Body
details, materials, shrouds and pins above the seating plane are illustrative.
No wire, STEP fit, physical or assembly qualification. Units below are mm.
"""

import argparse
from collections import defaultdict
import json
from pathlib import Path

import numpy as np
import shapely as sh


# Linear reflectance and relative metal fraction. Avoid making traces
# look like exposed gold: the outer copper is covered by solder mask.
FINISH = {
    "mask": ("0E4941", 0.13),
    "track": ("2C6A57", 0.18),
    "core": ("99855A", 0),
    "via": ("366452", 0.32),
    "gold": ("E7B464", 0.64),
    "pin": ("D0A450", 0.62),
    "resin": ("272B2D", 0),
    "dark": ("151819", 0),
    "label": ("F4F4E4", 0),
    "mark": ("91948C", 0.03),
    "ceramic": ("B68C5D", 0.05),
    "led": ("D19837", 0.08),
    "metal": ("A8B1AD", 0.64),
    "tin": ("B6B8AD", 0.44),
    "socket": ("DBD5C3", 0.02),
    "terminal": ("27976C", 0.04),
    "slate": ("B2BDBF", 0.00),
}


def mm(pair):
    return np.asarray(pair, dtype=float) / 1000


def pose(p):
    c, s = [(1, 0), (0, 1), (-1, 0), (0, -1)][p["rot"] // 90]
    assert not p["bottom"], "top-only assembly view"
    return np.array([[c, s], [-s, c]]), mm(p["at"])


def contour(x, y, w, h, bevel=0):
    if not bevel:
        return np.array(
            [
                [x - w / 2, y - h / 2],
                [x + w / 2, y - h / 2],
                [x + w / 2, y + h / 2],
                [x - w / 2, y + h / 2],
            ]
        )
    bevel = min(bevel, w * 0.22, h * 0.22)
    return np.vstack(
        [
            corner + np.array([[i * bevel, 0], [0, j * bevel]])[::order]
            for corner, (i, j, order) in zip(
                contour(x, y, w, h),
                [(1, 1, -1), (-1, 1, 1), (-1, -1, -1), (1, -1, 1)],
                strict=True,
            )
        ]
    )


class Model:
    def __init__(self):
        self.vertices, self.triangles = defaultdict(list), defaultdict(list)

    def ring(self, mat, outline, low, high, caps=True):
        start = len(self.vertices[mat])
        n = len(outline)
        for z in (low, high):
            self.vertices[mat].extend((x, y, z) for x, y in outline)
        faces = self.triangles[mat]
        for i in range(n):
            j = (i + 1) % n
            a, b = start + i, start + j
            faces.extend(((a, b, b + n), (a, b + n, a + n)))
            if caps and 0 < i < n - 1:
                faces.extend(((start, b, a), (start + n, a + n, b + n)))

    def plane(self, mat, geom, z):
        tri = sh.constrained_delaunay_triangles(geom)
        if tri.is_empty:
            return
        xyz = np.asarray(sh.get_coordinates(tri)).reshape(-1, 4, 2)[:, :3, :]
        side1, side2 = xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0]
        rev = side1[:, 0] * side2[:, 1] < side1[:, 1] * side2[:, 0]
        xyz[rev] = xyz[rev, ::-1, :]
        at = len(self.vertices[mat])
        self.vertices[mat].extend((x, y, z) for x, y in xyz.reshape(-1, 2))
        self.triangles[mat].extend(np.arange(at, at + 3 * len(xyz)).reshape(-1, 3))

    def array(self, mat):
        return np.asarray(self.vertices[mat], np.float32), np.asarray(
            self.triangles[mat], np.uint32
        )


def assemble(model, p):
    pkg = p["package"]
    kind = pkg["kind"]
    w, h = mm(pkg["body"])
    height = pkg["height"] / 1000
    turn, xy = pose(p)

    def block(material, x, y, dx, dy, low, high, corner=0):
        model.ring(material, contour(x, y, dx, dy, corner) @ turn + xy, low, high)

    def post(material, x, y, r, low, high):
        circle = sh.Point(x, y).buffer(r, quad_segs=6)
        model.ring(
            material, np.array(circle.exterior.coords)[-2::-1] @ turn + xy, low, high
        )

    u, v = mm(pkg.get("body_offset", [0, 0]))
    pads = [
        (mm(at), mm(pkg["lands"][key]["size"])) for _, _, _, at, key in pkg["sites"]
    ]
    if kind.startswith("TSW") or kind == "TSM-SV":
        deck = min(2.5, height)
        for (x, y), (a, b) in pads:
            center = 0 if kind == "TSM-SV" else y
            block("dark", x, center, 2.53, 2.53, 0, deck, 0.41)
            block("pin", x, center, 0.62, 0.62, deck, height, 0.08)
            if center != y:
                block("tin", x, 0.7 * y, 0.64, abs(y) * 1.9, 0, 0.25)
    elif kind == "Phoenix-PT":
        # The body, post centers and cable-facing edge follow the card.
        # Moldings, wire openings and slotted heads are visual cues only.
        block("terminal", 0, 0, w, h, 0.02, 1.27, 0.13)
        block("terminal", 0, 0.92, w, h - 1.84, 1.27, height - 0.06, 0.12)
        block("terminal", 0, (-h + 1.84) / 2, w, 1.84, 4.9, height - 1.55, 0.11)
        pitch = pads[1][0][0] - pads[0][0][0]
        for (x, y), _ in pads:
            for side in (-1, 1):
                block(
                    "terminal",
                    x + side * (pitch - 0.4) / 2,
                    (-h + 1.84) / 2,
                    0.4,
                    1.84,
                    1.27,
                    4.9,
                    0.06,
                )
            block("dark", x, -h / 2 + 1.78, pitch - 0.8, 0.16, 1.38, 4.78)
            block("metal", x, -h / 2 + 1.65, pitch - 1.21, 0.11, 1.84, 3.82)
            block("dark", x, -h / 2 + 1.56, pitch - 1.48, 0.15, 1.95, 3.59)
            post("dark", x, y, 1.48, height - 0.05, height - 0.03)
            post("metal", x, y, 1.21, height - 0.03, height - 0.015)
            slot = contour(0, 0, 2.30, 0.27) @ np.array([[0.8, 0.6], [-0.6, 0.8]]) + [
                x,
                y,
            ]
            model.ring("dark", slot @ turn + xy, height - 0.015, height)
    elif kind in ("JST-XH", "Phoenix-MCV"):
        color = "terminal" if kind == "Phoenix-MCV" else "socket"
        width = 0.77 if color == "terminal" else 0.58
        block(color, 0, 0, w, h, 0, 1.6, 0.23)
        for side in (-1, 1):
            block(color, side * (w - width) / 2, 0, width, h, 1.6, height, 0.12)
        block(color, 0, h / 2 - width / 2, w - 2 * width, width, 1.6, height)
        block(color, 0, -h / 2 + width / 2, w - 2 * width, width, 1.6, height - 1.15)
        for (x, y), _ in pads:
            lead = 0.8 if color == "terminal" else 0.64
            block("tin", x, y, lead, lead, 1.6, height - 0.9, 0.08)
            if color == "terminal":
                block(color, x, -h / 2 + width / 2, 2.25, width, height - 1.15, height)
                block(color, x, h / 2, width * 1.4, 0.14, 1.6, height - 0.3)
        if color == "socket":
            block(color, 0, h / 2 - width, min(4.0, w * 0.5), width, 2.1, 4.2, 0.1)
            for sign in (-1, 1):
                block(
                    color,
                    sign * (w - 1.2) / 3,
                    -h / 2 + width / 2,
                    w / 4,
                    width,
                    height - 1.15,
                    height,
                )
    elif kind == "B3U1000":
        block("metal", 0, 0, w - 0.75, h, 0.03, height * 0.56, 0.24)
        block("resin", 0, 0, 2.95, h - 0.24, height * 0.56, height * 0.71, 0.16)
        post("dark", 0, 0, 0.73, height * 0.71, height)
    elif kind == "ABM7":
        block("dark", 0, 0, w, h, 0, 0.46, 0.22)
        block("metal", 0, 0, w - 0.25, h - 0.22, 0.46, height, 0.57)
    elif len(pads) == 2:
        cap = "0805" in kind and not (
            "R" in kind or p["mpn"].startswith(("CRCW", "RC"))
        )
        block(
            "ceramic" if cap else "resin", 0, 0, w * 0.74, h * 0.89, 0.04, height, 0.04
        )
        for xdir in (-1, 1):
            block(
                "metal",
                xdir * w * 0.42,
                0,
                w * 0.16,
                h * 0.93,
                0.03,
                height + 0.01,
                0.04,
            )
        if kind == "APT2012":
            block("led", 0, 0, w * 0.65, h, 0.07, height + 0.05)
    else:
        # Infer the moulding from the envelope and the inside edges of
        # peripheral pads. Some cards give body only, others include leads.
        # The bent lead section is illustrative. Its toe stays on its pad.
        width, depth = w, h
        leads = []
        for (x, y), (a, b) in pads:
            horizontal = abs(x - u) / w >= abs(y - v) / h
            offset, run = (x - u, a) if horizontal else (y - v, b)
            edge = abs(offset) - 0.46 * run
            if edge <= 0:
                continue
            if horizontal:
                width = min(width, 2 * edge)
            else:
                depth = min(depth, 2 * edge)
            leads.append(((x, y), (a, b), horizontal))
        for (x, y), (a, b), horizontal in leads:
            offset, run, span, side = (
                (x - u, a, b, width) if horizontal else (y - v, b, a, depth)
            )
            outward = np.array([1, 0] if horizontal else [0, 1]) * np.sign(offset)
            axis = outward @ turn
            cross = np.array([-axis[1], axis[0]])
            center = np.array([x, y]) @ turn + xy
            # Shoulder exits resin, heel bends down to the exposed land.
            inner = side / 2 - abs(offset)
            level = height * 0.48
            block("metal", x, y, a * 0.78, b * 0.79, 0.02, 0.13, 0.035)
            path = [
                (inner - 0.08, level),
                (inner * 0.62, level),
                (-0.05 * run, 0.16),
                (0.30 * run, 0.16),
            ]
            for j, (t, z) in enumerate(path):
                at = center + axis * t
                start = len(model.vertices["tin"])
                for along, dz in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                    px, py = at + cross * (span * 0.32 * along)
                    model.vertices["tin"].append((px, py, z + 0.065 * dz))
                if j:
                    for k in range(4):
                        m = start + k
                        n = start + (k + 1) % 4
                        model.triangles["tin"].extend(
                            ((m - 4, n - 4, n), (m - 4, n, m))
                        )
            model.triangles["tin"].extend(
                ((start, start + 1, start + 2), (start, start + 2, start + 3))
            )
        block("resin", u, v, width, depth, 0.085, height, 0.14)
        if pads:
            post(
                "mark",
                u + np.sign(pads[0][0][0] - u) * width * 0.34,
                v + np.sign(pads[0][0][1] - v) * depth * 0.34,
                min(0.19, width * 0.05),
                height,
                height + 0.02,
            )


def front_artwork(folder, design):
    """Use the actual positive outer copper and solder mask, including local
    width changes and probe pads. Holes get their finished diameter below.
    """
    import readback_034 as rb
    import port_silk
    from shapely.affinity import scale

    files = rb.contents(folder / "cam")

    def metal(name):
        ink = sh.union_all(
            [port_silk.geometry(mark) for mark in rb.signals(files, name)]
        )
        return scale(ink, xfact=0.001, yfact=0.001, origin=(0, 0))

    top = metal("L1.gbr")
    exposed = top & metal("Mask1.gbr")
    overlay = None
    if design["board"]["rules"].get("port_labels"):
        port_silk.review(files, design["board"])
        overlay = metal("Silk1.gbr")
    return top, exposed, overlay


def make_board(design, films, bare=False):
    track, gold, silk = films
    b = design["board"]
    width, height = mm(b["size"])
    thickness = (
        design.get("laminate", {}).get(
            "finished_board_um", sum(b["copper"] + b["dielectric"])
        )
        / 1000
    )
    m = Model()
    outline = sh.box(0, 0, width, height)
    via, holes = [], []
    for pos, dia in b["npth"]:
        holes.append(sh.Point(mm(pos)).buffer(dia / 2000))
    for p in b["parts"]:
        matrix, pos = pose(p)
        pkg = p["package"]
        for _, _, _, offset, key in pkg["sites"]:
            land = pkg["lands"][key]
            x, y = mm(offset) @ matrix + pos
            if land.get("pth_um"):
                holes.append(sh.Point(x, y).buffer(land["pth_um"][1] / 2000))
        if not bare:
            assemble(m, p)
    for r in design["routes"]:
        for v in r["vias"]:
            if v["first"] == 1:
                pt = sh.Point(mm(v["at"]))
                via.append(pt.buffer(v["land"] / 2000, quad_segs=6))
                holes.append(pt.buffer(v["finished"] / 2000, quad_segs=6))
    cut = sh.union_all(holes)
    m.ring("core", contour(width / 2, height / 2, width, height), -thickness, 0, False)
    m.plane("mask", outline - cut, 0)
    m.plane("track", track - cut, 0.004)
    m.plane("via", sh.union_all(via) - cut, 0.006)
    m.plane("gold", gold - cut, 0.015)
    for bore in holes:
        m.ring("pin", list(bore.exterior.coords)[:-1], -thickness, 0.005, False)
    if silk is not None:
        m.plane("label", silk, 0.025)
    return m, width, height, thickness


def rgb(mat):
    color, _ = FINISH[mat]
    return [(int(color[k : k + 2], 16) / 255) ** 2.2 for k in (0, 2, 4)]


def frame(m, w, h, view):
    """Fit every assembled vertex in an orthographic view, including tall parts."""
    target = np.array([w / 2, h / 2, 0.0 if view == "top" else 2.0])
    up = np.array([0.0, 1.0, 0.0] if view == "top" else [0.0, 0.0, 1.0])
    direction = np.array(
        [0.0, 0.0, 1.0] if view == "top" else [0.22 * w, -0.67 * w, 0.75 * w - 2]
    )
    direction /= np.linalg.norm(direction)
    axis = np.cross(up, direction)
    axis /= np.linalg.norm(axis)
    vertical = np.cross(direction, axis)
    bounds = np.array([0.0, 0.0])
    depth = 0.0
    for material, vertices in m.vertices.items():
        if material == "slate" or not vertices:
            continue
        points = np.asarray(vertices) - target
        depth = max(depth, float(np.max(points @ direction)))
        limits = np.abs(points @ np.array([axis, vertical]).T).max(axis=0)
        bounds = np.maximum(bounds, limits)
    if min(bounds) <= 0:
        raise ValueError("No board geometry to frame")
    # Keep common views comparable. A portrait board or unusually tall
    # connector may need extra space on either axis.
    half_width, half_height = bounds * 1.12
    if view == "top":
        half_width = max(half_width, w * 0.575)
        half_height = max(half_height, h * 0.5 + w * 0.065)
    else:
        half_width = max(half_width, w * 0.692)
        half_height = max(half_height, half_width / 1.46)
    half_width = max(half_width, half_height * 0.66)
    # The entire sensor, including its lower corners, must clear the table.
    distance = max(depth + 4.0, (half_height * abs(vertical[2]) + 3.0) / direction[2])
    eye = target + direction * distance
    return (
        eye.tolist(),
        target.tolist(),
        up.tolist(),
        float(half_width),
        float(half_width / half_height),
    )


def render(model, path, view, resolution, samples, backend):
    import mitsuba as mi

    mi.set_variant(backend)
    transform = mi.ScalarTransform4f
    m, w, h, thick = model
    if "slate" not in m.vertices:
        m.ring(
            "slate",
            contour(w / 2, h / 2, max(w, h) * 8, max(w, h) * 8),
            -thick - 0.45,
            -thick - 0.18,
        )
    eye, target, up, size, aspect = frame(m, w, h, view)
    shape = [resolution, round(resolution / aspect)]
    opts = {
        "type": "scene",
        "integrator": {"type": "path", "max_depth": 6, "rr_depth": 4},
        "sensor": {
            "type": "orthographic",
            "to_world": transform.look_at(origin=eye, target=target, up=up)
            @ transform.scale([size, size, 1.0]),
            "sampler": {"type": "independent"},
            "film": {
                "type": "hdrfilm",
                "width": shape[0],
                "height": shape[1],
                "filter": {"type": "gaussian", "stddev": 0.53},
            },
        },
        "sky": {
            "type": "constant",
            "radiance": {"type": "rgb", "value": [0.34, 0.37, 0.41]},
        },
    }
    # Place softboxes above the entire camera plane, even on tall boards.
    span = max(w, h, eye[2] + size / aspect + 1)
    for j, (x, y, z, side, power) in enumerate(
        [(-0.23, 0.65, 1.85, 0.87, 3.5), (1.25, 0.36, 1.55, 0.57, 1.8)]
    ):
        opts[f"light{j}"] = {
            "type": "rectangle",
            "to_world": transform.look_at(
                origin=[w / 2 + (x - 0.5) * span, h / 2 + (y - 0.5) * span, span * z],
                target=[w / 2, h / 2, 0],
                up=[0, 1, 0],
            )
            @ transform.scale([span * side, span * side, 1.0]),
            "emitter": {
                "type": "area",
                "radiance": {"type": "rgb", "value": [power, power, power * 0.96]},
            },
        }
    for mat in m.vertices:
        vertices, faces = m.array(mat)
        params = mi.Properties()
        params["bsdf"] = mi.load_dict(
            {
                "type": "principled",
                "base_color": {"type": "rgb", "value": rgb(mat)},
                "metallic": FINISH[mat][1],
                "roughness": 0.49 if mat in ("mask", "track", "slate") else 0.37,
            }
        )
        mesh = mi.Mesh(mat, len(vertices), len(faces), params)
        t = mi.traverse(mesh)
        t["vertex_positions"] = vertices.ravel()
        t["faces"] = faces.ravel()
        t.update()
        opts[mat] = mesh
    scene = mi.load_dict(opts)
    pixels = mi.render(scene, spp=samples, seed=44)
    bitmap = mi.Bitmap(pixels).convert(
        mi.Bitmap.PixelFormat.RGB, mi.Struct.Type.UInt8, True
    )
    if path.suffix == ".jpg":
        bitmap.write(str(path), quality=94)
    else:
        bitmap.write(str(path))


def copper_change(before, after):
    """Render positive L1 artwork only. All panels share a board coordinate frame."""
    from carrier_physical_061 import package

    original, _, base, _ = package(before)
    edited, _, child, _ = package(after, parent=base)
    docs = (original, edited)
    if docs[0]["board"]["size"] != docs[1]["board"]["size"]:
        raise ValueError("Local copper comparison requires identical board dimensions")
    # L1 uses six decimal places in mm. Snap overlays at that resolution
    # so floating-point noise at a remote arc cannot enlarge the viewport.
    a, b = (
        sh.set_precision(front_artwork(p, d)[0], 1e-6)
        for p, d in zip((before, after), docs, strict=True)
    )
    removed, added = a - b, b - a
    delta = removed | added
    if delta.is_empty:
        raise ValueError("No difference in L1 artwork")
    x0, y0, x1, y1 = delta.bounds
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    scale = min(360 / max(1.0, x1 - x0), 202 / max(1.0, y1 - y0))
    box = sh.box(cx - 207 / scale, cy - 124 / scale, cx + 207 / scale, cy + 124 / scale)
    ruler = 0.25 if scale > 100 else max(1, int(86 / scale))

    def path(ink, color):
        commands = []
        for polygon in sh.get_parts(ink & box):
            if polygon.geom_type != "Polygon" or polygon.is_empty:
                continue
            for ring in (polygon.exterior, *polygon.interiors):
                points = " ".join(
                    f"{207 + (x - cx) * scale:.4f},{124 - (y - cy) * scale:.4f}"
                    for x, y in ring.coords
                )
                commands.append(f"M{points}Z")
        return f'<path d="{"".join(commands)}" fill="{color}" fill-rule="evenodd"/>'

    # package() reconstructs and verifies both revision hashes.
    cols = [
        ("修改前", base["revision"][:12], path(a, "#195b53")),
        ("修改后", child["revision"][:12], path(b, "#195b53")),
        (
            "局部变化",
            "L1",
            path(a & b, "#c1cec9") + path(removed, "#bc3d16") + path(added, "#007bad"),
        ),
    ]
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1360" height="360" viewBox="0 0 1360 360">',
        "<title>同一板框的顶层铜图差异，橙色移除，蓝色新增</title>",
        '<rect width="1360" height="360" fill="#f6f7f3"/>',
        '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" fill="#193631" font-size="19">',
    ]
    for i, (title, tag, shapes) in enumerate(cols):
        svg += [
            f'<g transform="translate({28 + 445 * i} 53)">',
            f'<text y="-16" font-weight="bold">{title}</text>',
            f'<text x="414" y="-16" text-anchor="end" font-family="monospace">{tag}</text>',
            '<rect width="414" height="248" fill="white"/>',
            shapes,
            '<rect width="414" height="248" fill="none" stroke="#bed1c9"/></g>',
        ]
    svg += [
        f'<path d="M28 330v8m0 -4h{scale * ruler:.4f}m0 -4v8" stroke="#193631" stroke-width="2"/>',
        f'<text x="{42 + scale * ruler:.4f}" y="341">{ruler} mm</text>',
        f'<text x="473" y="341">顶铜视图中心　{cx:.3f}, {cy:.3f} mm</text>',
        '<rect x="918" y="326" width="14" height="14" fill="#bc3d16"/>',
        f'<text x="940" y="340">移除 {removed.area:.4f} mm²</text>',
        '<rect x="1140" y="326" width="14" height="14" fill="#007bad"/>',
        f'<text x="1162" y="340">新增 {added.area:.4f} mm²</text>',
        "</g></svg>",
    ]
    return "\n".join(svg) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder", type=Path)
    ap.add_argument("name", type=Path)
    ap.add_argument("--width", type=int, default=1700)
    ap.add_argument("--spp", type=int, default=32)
    ap.add_argument("--view", choices=["top", "angle", "both"], default="both")
    ap.add_argument("--backend", default="scalar_rgb")
    ap.add_argument("--bare", action="store_true")
    ap.add_argument(
        "--compare-parent",
        type=Path,
        help="Write an L1 copper comparison SVG for an edit and its parent instead of a 3D render",
    )
    ap.add_argument("--format", choices=["png", "jpg"], default="png")
    args = ap.parse_args()
    import layout_quality

    if args.compare_parent:
        path = args.name.with_name(args.name.name + "-L1.svg")
        svg = copper_change(args.compare_parent, args.folder)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(svg, encoding="utf-8", newline="\n")
        print(path)
        return
    layout_quality.checked(args.folder)
    design = json.loads((args.folder / "design.json").read_bytes())
    model = make_board(design, front_artwork(args.folder, design), args.bare)
    args.name.parent.mkdir(parents=True, exist_ok=True)
    for view in ["top", "angle"] if args.view == "both" else [args.view]:
        path = args.name.with_name(args.name.name + "-" + view + "." + args.format)
        render(model, path, view, args.width, args.spp, args.backend)
        print(view, path)


if __name__ == "__main__":
    main()
