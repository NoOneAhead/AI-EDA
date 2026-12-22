"""Independent ML23 inspection. No route list, generated pin map or Rust verdict."""

import argparse
import csv
import hashlib
import io
import itertools
import json
import math
import re
import tempfile
import warnings
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path
import gerbonara as gb
from gerbonara.apertures import CircleAperture, RectangleAperture, ExcellonTool
from gerbonara.graphic_objects import Line, Flash, Region
import shapely as sh


def stack_info(copper):
    n = len(copper)
    check(n in (2, 4, 6, 8), "E_STACK")
    drill = f"PTH_L1-L{n}.drl"
    required = (
        {
            "BOM.csv",
            "placement.csv",
            "Outline.gbr",
            "process.json",
            "manifest.json",
            drill,
        }
        | {f"L{i}.gbr" for i in range(1, n + 1)}
        | {f"{k}{i}.gbr" for k in ("Mask", "Paste") for i in (1, n)}
    )
    return n, drill, required


POLICY = dict(
    tip_um=250, position_um=60, keepout_radius_um=750, min_pitch_um=1500, edge_um=1500
)
EPS = 1e-6


def check(condition, rule, detail=""):
    if not condition:
        raise ValueError(rule + " " + str(detail))


def unique(items):
    data = dict(items)
    check(len(items) == len(data), "E_JSON_DUPLICATE")
    return data


def read(raw):
    return json.loads(
        raw,
        object_pairs_hook=unique,
        parse_constant=lambda x: check(False, "E_VALUE", x),
    )


def sha(data):
    return hashlib.sha256(data).hexdigest()


def reference(path):
    path = Path(path)
    data = path.read_bytes()
    check(
        sha(data) == path.with_suffix(".sha256").read_text().strip(),
        "E_REFERENCE",
        path,
    )
    return read(data)


def contents(path):
    check(all(f.is_file() and not f.is_symlink() for f in path.iterdir()), "E_ARTIFACT")
    return {f.name: f.read_bytes() for f in path.iterdir()}


def digests(files):
    return {f: sha(data) for f, data in files.items() if f != "manifest.json"}


def csv_map(raw, keys):
    table = csv.reader(io.StringIO(raw.decode("utf-8")), strict=True)
    check(next(table, None) == keys, "E_CSV_HEADER", keys)
    rows = {}
    for row in table:
        check(len(row) == len(keys) and row[0] and row[0] not in rows, "E_CSV_ROW", row)
        rows[row[0]] = row[1:]
    return rows


def parameters(design):
    logic = design.get("schematic", design)
    board = design.get("board")
    if board is None:
        board = design["solution"]["board"]
    return board, logic


def inventory(files, b, q, *, mounts=False):
    n, _, required = stack_info(b["copper"])
    if mounts:
        required = required | {f"NPTH_L1-L{n}.drl"}
    labels = b.get("rules",{}).get("port_labels",{})
    if labels:
        required = required | {"Silk1.gbr"}
    check(set(files) == required, "E_FILES", set(files) ^ required)
    check(digests(files) == read(files["manifest.json"]), "E_HASH")
    bom = csv_map(files["BOM.csv"], ["ref", "part"])
    pos = csv_map(
        files["placement.csv"], ["ref", "x_um", "y_um", "face", "ccw_after_mirror"]
    )
    items = {p["id"]: p for p in b["parts"]}
    check(
        len(items) == len(b["parts"])
        and {k: v[0] for k, v in bom.items()}
        == q["bom"]
        == {k: v["mpn"] for k, v in items.items()}
        and pos.keys() == bom.keys(),
        "E_BOM",
    )
    order = {}
    for ref, (x, y, face, rot) in pos.items():
        p = items[ref]
        check(
            rot in ("0", "90", "180", "270")
            and all(re.fullmatch(r"-?[0-9]+", v) for v in (x, y))
            and [int(x), int(y)] == p["at"]
            and int(rot) == p.get("rot", 0)
            and face == ("B" if p.get("bottom") else "T"),
            "E_PNP",
            ref,
        )
        order[ref] = (int(x), int(y), 1 if face == "T" else n, int(rot))
    if labels:
        import port_silk
        # Pin tables are derived from the board bindings. A stale binding
        # must be diagnosed at its source before blaming the lettering.
        terminals = assign(q)
        for ref in labels:
            part = items[ref]
            for site in part["package"]["sites"]:
                pin = site[0]
                name = ref + "." + pin
                check(terminals.get(name) == (part["bind"].get(pin) or "!" + name),
                      "E_PIN_BIND", name)
        port_silk.review(files,b)
    return order


def npth_clearance(board, spec=None):
    """Radial copper gap, not a change to the mechanical or plated drill table."""
    rules = board.get("rules", {})
    key = "npth_clearance_um"
    gap = rules.get(key, 250)
    check(type(gap) is int and 250 <= gap <= 5000, "E_NPTH_RULE")
    if spec is not None:
        check((key in rules) == (key in spec) and type(spec.get(key, 250)) is int
              and spec.get(key, 250) == gap, "E_NPTH_BIND")
    return gap


def through_opening(board):
    """The design, never a drill table or a mask flash, selects the via finish."""
    rules = board.get("rules", {})
    if "through_opening_um" not in rules:
        return None
    opening, dims = rules["through_opening_um"], board.get("through_um")
    check(type(opening) is int and opening > 0 and opening % 2 == 0
          and isinstance(dims, list) and len(dims) == 3
          and all(type(v) is int for v in dims)
          and 0 < dims[1] < dims[0] <= opening <= dims[2], "E_THROUGH_OPENING")
    return opening


def via_label(at):
    return f"VIA:{at[0]},{at[1]}"


def through_openings(d, *, leads=None):
    """Both surface masks get the same round flashes, excluding all device holes."""
    b = d["board"]
    diameter = through_opening(b)
    if diameter is None:
        return {}
    windows = {}
    for route in d["routes"]:
        for v in route["vias"]:
            check(isinstance(v["at"], list) and len(v["at"]) == 2
                  and all(type(x) is int for x in v["at"]), "E_THROUGH_KIND", v["at"])
            at = tuple(v["at"])
            key = via_label(at)
            check(key not in windows and v["drill"] == "through"
                  and all(type(v[k]) is int for k in ("first","last","tool","finished","land","plate","anti"))
                  and [v["first"], v["last"]] == [1, len(b["copper"])]
                  and v["nfp"] == [] and v["backdrill"] is None
                  and all(v[k] is False for k in ("vip", "filled", "capped"))
                  and [v["tool"], v["finished"], v["land"]] == b["through_um"],
                  "E_THROUGH_KIND", at)
            windows[key] = ((True, "round", diameter, diameter, at, None), route["net"])
    # A declared finish is a rule for each routed via. A board with only
    # connector leads still has a complete, independently checked drill file.
    check(windows or leads, "E_MISSING_DRILL")
    return windows


def artwork_check(spec, board, leads=False, fixed=False):
    """Accept the exact procurement instruction, never impute measurements or supplier approval."""
    rules = board.get("rules", {})
    if "artwork_inspection" not in rules:
        check("artwork_inspection" not in spec and "artwork_source" not in rules, "E_CAM_ARTWORK")
        return
    # Reconstruct the inspection schedule from the actual drill ledger.
    # M09 will also require exact stock and service data from its own
    # pinned reference. No directory is inferred from a caller's input.
    source=rules.get("artwork_source")
    art=spec.get("artwork_inspection")
    check(isinstance(source,dict) and isinstance(art,dict) and isinstance(art.get("order"),dict),
          "E_CAM_ARTWORK")
    order=art["order"]
    row=order.get("laminate")
    check(isinstance(row,dict) and row.get("entry")==source.get("entry")
          and row.get("qualified") is False
          and row.get("copper_um")==board["copper"] and row.get("dielectric_um")==board["dielectric"]
          and isinstance(spec.get("drill_table"),list), "E_CAM_ARTWORK")
    from fine_stock import CLASS3_SERVICE
    holes=spec["drill_table"]
    vip=sum(x["hole"]["vip"] is True for x in holes)
    layers=len(board["copper"])
    # The table has only integer, boolean, string, array and null leaves.
    digest=sha(json.dumps(holes,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode())
    coverage=dict(drill_table_sha256=digest, bore_count=len(holes), before_cap=vip,
                  before_tent=len(holes)-vip,annulus_layer_sites=len(holes)*layers,mask_faces=[1,layers],
                  reject_missing_site=True, include_all_test_contacts=True,
                  common_mask_shift_um=spec["policy"]["registration"],copper_edge_um=spec["policy"]["etch"])
    expected = dict(
        order=dict(stock=source,laminate=row,service=CLASS3_SERVICE,coverage=coverage),
        limits=rules["artwork_inspection"], scope="customer_acceptance_drawing",
        finish="ENIG", color="green", diameter="plated_before_tent_or_fill",
        reduce_finished_vias=False,
        procurement=dict(performance_reference="IPC-6012F",class_requested=3,criteria=["3.4.2","3.6.2.9","3.7.1"],
                         compliance_claimed=False,performance_conformance_required=True,standard_service_substitution=False,
                         mask_class="IPC-SM-840 H",agreement_required_below_pitch_um=650,
                         fine_pitch_encroachment_um=0,acceptance_on_actual_edges=True,
                         require_signed_drawing_before_build=True,require_as_built_report=True,
                         allow_local_annular_loss=False,allow_mask_encroachment=False,
                         allow_exposed_foreign_copper=False,allow_missing_web=False,
                         inspect_mask_to_copper_both_faces=True,check_before_fill=True,
                         reject_if_uncertainty_crosses_limit=True),
        ring="Worst tool and plated edge to actual pad edge at every layer. Include hole growth, eccentricity, registration, etch and metrology in one radial loss.",
        mask="Inspect actual openings against exposed pads, test contacts and foreign copper on both faces. No encroachment, extra exposure or removed webs. Count registration, edge variation and metrology together.",
        inspect=["tool_and_datum_log","layer_overlay_each_hole","bore_and_wall_before_fill",
                 "cross_section","copper_aoi","mask_aoi_both_faces","electrical_test"],
        hold=["supplier_review", "fine_pitch_agreement", "combined_registration", "incoming_inspection"],
        standard_tolerances_sufficient=False, acceptance_required=True, supplier_approval=None,
        lot_measurement=None, production_release=False,
    )
    check(not leads and not through_opening(board) and "through_inspection" not in rules
          and rules.get("pth_file_diameter") == ("plated_before_fill" if fixed else "finished")
          and json.dumps(spec.get("artwork_inspection"), sort_keys=True) == json.dumps(expected, sort_keys=True),
          "E_CAM_ARTWORK")


def stack(files, board, lib, *, leads=None, fixed=None, minimums=(150, 150), process="ML23"):
    n, _, _ = stack_info(board["copper"])
    spec = read(files["process.json"])
    check(
        spec["process"] == board["process"] == process and spec["policy"] == lib[process],
        "E_POLICY",
    )
    check(
        spec["review_only"] is True
        and spec["policy"]["evidence"]["qualified"] is False,
        "E_REVIEW",
    )
    artwork_check(spec, board, leads, fixed)
    if "through_inspection" in board.get("rules", {}):
        expected = dict(limits=board["rules"]["through_inspection"], scope="routed_covered_through",
                        finish="ENIG", diameter="finished", diameter_reduction=False,
                        inspection=["xray_layer_targets", "tool_log", "finished_bore", "microsection",
                                    "copper_annulus_each_layer", "mask_aoi_both_faces"],
                        factory_acceptance=None, production_release=False)
        check(not leads and not fixed and not through_opening(board)
              and board["rules"].get("pth_file_diameter") == "finished"
              and json.dumps(spec.get("through_inspection"), sort_keys=True)
              == json.dumps(expected, sort_keys=True), "E_CAM_INSPECTION")
    else:
        check("through_inspection" not in spec, "E_CAM_INSPECTION")
    start = ("inner layers / lamination / mechanical / plating" if n > 2
             else "double-sided core / mechanical / plating / etch")
    if fixed:
        check(n > 2, "E_SCOPE_MIXED_FINISH")
        if not leads:
            # A filled thermal pad is still a component barrel on an SMT board.
            # Exclude any unowned or disguised component openings.
            owners = {at: pin for at,(pin,_) in fixed.items()}
            attributed = [r for r in spec["drill_table"]
                          if "component_terminal" in r or "assembly" in r]
            check(len(attributed) == len(owners)
                  and {tuple(r["hole"]["at"]): r.get("component_terminal") for r in attributed}
                  == owners and all(r.get("assembly") == "filled_capped" for r in attributed),
                  "E_SCOPE_MIXED_FINISH")
        start += " / fill and cap component VIP"
    # Separate mechanical NPTH require per-row finishes, even on SMT-only boards.
    npth_clearance(board, spec)
    opening = through_opening(board)
    dam = board.get("rules", {}).get("mask_dam_um", spec["policy"]["mask_bridge"])
    check(type(dam) is int and spec["policy"]["mask_bridge"] <= dam <= 5000, "E_MASK_RULE")
    by_row = bool(leads or fixed or board.get("mounts") or opening)
    mask = "mask per drill_table" if by_row else "tent"
    check(spec["sequence"] == f"{start} / {mask} / ENIG"
          and spec["mechanical"] == ("see mechanical_finish and drill_table"
                                     if by_row else "tented both sides"), "E_TENT")
    if by_row:
        check(spec.get("mechanical_finish") == dict(routed_through="open_both_sides" if opening else "tented_both_sides",
              component_lead="plated_open", component_vip="filled_capped",
              npth="unplated", qualified=False)
              and spec["mechanical_finish"]["qualified"] is False, "E_FINISH")
    check(
        spec["copper_um"] == board["copper"]
        and spec["dielectric_um"] == board["dielectric"]
        and len(board["copper"]) == n
        and len(board["dielectric"]) == n - 1
        and min(board["copper"] + board["dielectric"]) > 0,
        "E_STACK",
    )
    check(
        spec["planes"] == board["planes"]
        and not board.get("npth")
        and set(board["planes"]) <= {str(j) for j in range(2, n)},
        "E_PLANES",
    )
    check(set(spec["fixture"]) == set(board["probes"]), "E_PROBES")
    policy = spec["policy"]
    check(len(minimums) == 2 and all(type(x) is int and x > 0 for x in minimums),
          "E_MINIMUMS")
    for key, minimum in zip(("line", "gap"), minimums):
        check(
            board[key] >= max(minimum, policy["min_" + key] + 2 * policy["etch"]),
            "E_WIDTH",
            key,
        )
    return spec


def um(x):
    n = x * 1000
    check(abs(n - round(n)) < 1e-6, "E_RESOLUTION", x)
    return round(n)


def _file_role(files, name, text, parsed):
    """ML23 uses positive copper/paste and plots solder mask *openings*.
    Old exports have no TF attributes. Never let explicit CAM metadata
    contradict the layer or plated span established by the ML23 file set.
    """
    drill = name.endswith(".drl")
    if drill and name.startswith("NPTH_"):
        check(not re.search(r"(?i);\s*(?!#@!)[^\r\n]*\b(?:PTH|PLATED|OPTIONAL)\b",text)
              and all(s.strip().upper()=="NONPLATED"
                      for s in re.findall(r"(?im);\s*TYPE\s*=\s*([^\r\n]*)",text)),
              "E_NPTH_PLATING",name)
    elif drill:
        # Gerbonara captures TYPE before a tool definition, but can miss
        # plating comments at selection time or on a later overwritten tool.
        check(
            not re.search(r"(?i);[^\r\n]*\b(?:NPTH|NON[ _-]?PLATED|OPTIONAL)\b", text)
            and all(
                kind.strip().upper() == "PLATED"
                for kind in re.findall(r"(?im);\s*TYPE\s*=\s*([^\r\n]*)", text)
            ),
            "E_PTH_PLATING",
            name,
        )
    else:
        text = text.replace("\r", "").replace("\n", "")
    # Check *all* declarations, including G04 #@! and Excellon comments.
    # Gerbonara exposes only the last value of a repeated TF attribute.
    attrs = [
        (key, tuple(t.strip() for t in value.split(",")))
        for key, value in re.findall(
            r"(?i)TF(\.FileFunction|\.FilePolarity)\s*,([^*%\r\n;]*)", text
        )
    ]
    attrs.extend(getattr(parsed, "file_attrs", {}).items())
    if not attrs:
        return
    n = next((i for i in (8, 6, 4) if f"L{i}.gbr" in files or f"PTH_L1-L{i}.drl" in files), 2)
    roles = {
        f"NPTH_L1-L{n}.drl": ("NonPlated", "1", str(n), "NPTH"),
        f"PTH_L1-L{n}.drl": ("Plated", "1", str(n), "PTH"),
        "Outline.gbr": ("Profile", "NP"),
        "Silk1.gbr": ("Legend", "Top"),
    }
    for layer in range(1, n + 1):
        side = "Top" if layer == 1 else "Bot" if layer == n else "Inr"
        roles[f"L{layer}.gbr"] = ("Copper", f"L{layer}", side)
        if layer in (1, n):
            roles[f"Mask{layer}.gbr"] = ("Soldermask", side)
            roles[f"Paste{layer}.gbr"] = ("Paste", side)
    for key, value in attrs:
        if key.casefold() == ".filepolarity":
            polarity = "Negative" if name.startswith("Mask") else "Positive"
            check(value == (polarity,), "E_CAM_POLARITY", name)
        elif key.casefold() == ".filefunction":
            expected = roles.get(name)
            suffix = ("Drill",) if drill else ("Signal", "Plane", "Mixed")
            check(
                expected is not None
                and (
                    value == expected
                    or (
                        (drill or name.startswith("L"))
                        and value[:-1] == expected
                        and value[-1] in suffix
                    )
                ),
                "E_CAM_ROLE",
                name,
            )


# The object parser can silently flatten SR to one instance or discard an
# unsupported transform. Admit only the emitted plot vocabulary and the X2
# file metadata whose layer/polarity are independently checked in _file_role.
_TF = r"TF\.(?:FileFunction|FilePolarity),[^%*\r\n]+"
_SIZE = r"[0-9]+\.[0-9]+"
_FILM = re.compile(
    rf"(?:%(?:FSLAX46Y46|MOMM|LP[CD]|ADD[0-9]+(?:C,{_SIZE}|R,{_SIZE}X{_SIZE})|{_TF})\*%"
    rf"|(?:G04\s+#@!\s*{_TF}|G01|D[0-9]+|X-?[0-9]+Y-?[0-9]+D0[123]|M02)\*)\s*"
)
_DRILL = re.compile(
    rf"M48|METRIC|G90|%|M71|M30|T[0-9]+(?:C{_SIZE})?|X-?{_SIZE}Y-?{_SIZE}"
    rf"|;\s*#@!\s*{_TF}|;(?!\s*(?:#@!|TO\.)).*"
)


_REGION = re.compile(
    r"G36\*\s*(X-?[0-9]+Y-?[0-9]+)D02\*\s*"
    r"(?:X-?[0-9]+Y-?[0-9]+D01\*\s*){4}\1D01\*\s*G37\*\s*"
)


def _pentagon(vertices):
    """A single convex closed contour with an orthogonal envelope cut once."""
    check(len(vertices) == 6 and vertices[-1] == vertices[0]
          and len(set(vertices)) == 5 and sh.Polygon(vertices).is_valid, "E_CONTOUR")
    points = vertices[:-1]
    entries = [points, points[::-1]]
    return min(tuple(v[i:] + v[:i]) for v in entries for i in range(5))


def bevel(at, w, h, cut):
    dx, dy = cut
    check(type(dx) is int and type(dy) is int and 0 < abs(dx) == abs(dy) < min(w, h)
          and not w % 2 and not h % 2, "E_BEVEL")
    x, y = (a + (dim // 2 if c > 0 else -dim // 2)
            for a, dim, c in zip(at, (w, h), cut, strict=True))
    triangle = sh.Polygon([(x, y), (x-dx, y), (x, y-dy)])
    region = rect(at, w, h).difference(triangle)
    return (True, _pentagon(list(region.exterior.coords)), w, h, tuple(at), None)


def _plot_subset(text, name, regions=False):
    if name.endswith(".drl"):
        for line in text.splitlines():
            if line.strip():
                check(_DRILL.fullmatch(line.strip()), "E_DRILL_COMMAND", name)
        return
    check("%MOIN*%" not in text, "E_UNIT", name)
    text = text.strip()
    i = 0
    active = False
    while i < len(text):
        if regions and active and text.startswith("G36*", i):
            token = _REGION.match(text, i)
            check(token, "E_REGION_COMMAND", (name, i))
            i = token.end()
            continue
        token = _FILM.match(text, i)
        check(token, "E_FILM_COMMAND", (name, i))
        active |= token[0].strip() == "G01*"
        i = token.end()


def signals(files, name, *, regions=False):
    """Read the supported positive-image, metric Gerber and Excellon subset."""
    parser = gb.ExcellonFile if name.endswith(".drl") else gb.GerberFile
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        text = files[name].decode("ascii")
        _plot_subset(text, name, regions)
        parsed = parser.from_string(text, filename=name)
    _file_role(files, name, text, parsed)
    for obj in parsed.objects:
        if regions and isinstance(obj, Region):
            check(obj.unit == gb.MM and obj.polarity_dark and not any(obj.arc_centers), "E_REGION")
            points = _pentagon([(um(x), um(y)) for x, y in obj.outline])
            xs, ys = zip(*points)
            w, h = max(xs) - min(xs), max(ys) - min(ys)
            at = (min(xs)+w/2, min(ys)+h/2)
            yield True, points, w, h, at, None
            continue
        check(
            isinstance(obj, (Flash, Line))
            and obj.unit == gb.MM
            and obj.aperture.unit == gb.MM,
            "E_UNIT",
            name,
        )
        tool = obj.aperture
        if isinstance(tool, ExcellonTool):
            if name.startswith("NPTH_"):
                check(tool.plated is not True, "E_NPTH_PLATING", name)
            else:
                check(tool.plated is not False, "E_PTH_PLATING", name)
        check(not getattr(tool, "hole_dia", None), "E_APERTURE_HOLE")
        if isinstance(tool, RectangleAperture):
            check(isinstance(obj, Flash), "E_RECT", name)
            mode, w, h = "rect", um(tool.w), um(tool.h)
        else:
            check(
                isinstance(
                    tool, ExcellonTool if name.endswith(".drl") else CircleAperture
                ),
                "E_TOOL",
                name,
            )
            mode, w, h = "round", um(tool.diameter), um(tool.diameter)
        check(w > 0 and h > 0, "E_DIAMETER", name)
        if isinstance(obj, Flash):
            yield obj.polarity_dark, mode, w, h, (um(obj.x), um(obj.y)), None
        else:
            yield (
                obj.polarity_dark,
                mode,
                w,
                h,
                (um(obj.x1), um(obj.y1)),
                (um(obj.x2), um(obj.y2)),
            )


def disc(at, radius):
    return sh.Point(at).buffer(radius, quad_segs=96)


def rect(at, w, h):
    x, y = at
    return sh.box(x - w / 2, y - h / 2, x + w / 2, y + h / 2)


def geometry(command):
    _, mode, w, h, at, to = command
    if isinstance(mode, tuple):
        return sh.Polygon(mode)
    if to is not None:
        return sh.LineString([at, to]).buffer(w / 2, quad_segs=96)
    return rect(at, w, h) if mode == "rect" else disc(at, w / 2)


def outline(files, b):
    w, h = b["size"]
    pts = [(0, 0), (w, 0), (w, h), (0, h), (0, 0)]
    cmds = list(signals(files, "Outline.gbr"))
    check(
        len(cmds) == 4
        and all(
            c == (True, "round", 100, 100, a, z)
            for c, (a, z) in zip(cmds, itertools.pairwise(pts))
        ),
        "E_OUTLINE",
    )
    return sh.box(0, 0, w, h)


def drill_basis(b, spec, fixed):
    """Recover bore semantics separately from plating, fill, mask and final openness."""
    p = spec["policy"]
    basis = b.get("rules", {}).get("pth_file_diameter", "tool")
    check((basis == "tool" and "pth_file_diameter" not in spec)
          or (basis in ("finished", "finished_leads") and spec.get("pth_file_diameter") == basis
              and not p.get("buildup") and b.get("through_um") and not fixed)
          or (basis == "plated_before_fill" and spec.get("pth_file_diameter") == basis
              and fixed and not p.get("buildup") and b.get("through_um")
              and not b["rules"].get("through_opening_um")), "E_DRILL_BASIS")
    if basis == "plated_before_fill":
        prescribed = dict(units="um", file_basis="after_plating_before_fill",
                          fixed_vias=len(fixed), treatment="resin_fill_planarize_copper_cap",
                          routing_vias="tented_both_sides", final_open_vip=False, supplier_approval=None)
        check(json.dumps(spec.get("plated_bore_inspection"), sort_keys=True, allow_nan=False)
              == json.dumps(prescribed, sort_keys=True), "E_BORE_INSPECTION")
        check({tuple(x["hole"]["at"]) for x in spec["drill_table"] if x["hole"].get("vip")} == fixed.keys(),
              "E_BORE_COORDINATES")
    else:
        check("plated_bore_inspection" not in spec, "E_BORE_INSPECTION")
    return basis


def drill_value(hole, basis, lead):
    if basis == "plated_before_fill":
        return hole["finished"]
    if basis == "finished_leads":
        return hole["finished" if lead else "tool"]
    return hole[basis]


def holes(files, spec, b, *, leads=None, fixed=None, minimum_finished_um=250):
    check(type(minimum_finished_um) is int and minimum_finished_um > 0, "E_MINIMUMS")
    p = spec["policy"]
    basis = drill_basis(b, spec, fixed)
    depth = sum(spec["copper_um"] + spec["dielectric_um"])
    actual = {}
    n, drill, _ = stack_info(b["copper"])
    for dark, mode, w, h, pt, z in signals(files, drill):
        check(
            dark and mode == "round" and w == h and z is None and pt not in actual,
            "E_DRILL_DUP",
            pt,
        )
        actual[pt] = w
    by_at = {}
    opening = through_opening(b)
    for entry in spec["drill_table"]:
        v = entry["hole"]
        at = tuple(v["at"])
        check(type(v["tool"]) is int and type(v["finished"]) is int
              and at not in by_at and actual.get(at) == drill_value(v, basis, at in (leads or {})), "E_DRILL_BIND", at)
        check(
            entry["file"] == drill
            and entry["operation"] == "finished_core_mechanical"
            and v["drill"] == "through"
            and [v["first"], v["last"]] == [1, n]
            and not v["backdrill"]
            and not v["nfp"],
            "E_SPAN",
            at,
        )
        vip = bool(fixed and at in fixed)
        check(all(v[k] is vip for k in ("filled", "capped", "vip")), "E_VIA_KIND", at)
        if not opening or vip or (leads and at in leads):
            check("mask_opening_um" not in entry, "E_VIA_OPENING", at)
        tool, land, plate = v["tool"], v["land"], v["plate"]
        check(
            v["finished"] == tool - 2 * plate
            and 12 <= plate <= 80
            and tool >= p["min_tool"]
            and v["finished"] >= max(minimum_finished_um, b["min_finished_um"]),
            "E_PLATE",
            at,
        )
        if vip:
            name, expected = fixed[at]
            check(at not in (leads or {}) and v == expected and entry.get("component_terminal")==name
                  and entry.get("assembly")==entry.get("finish")=="filled_capped","E_VIP_FINISH",at)
        elif leads and at in leads:
            name, expected = leads[at]
            check(v == expected and entry.get("component_terminal") == name
                  and entry.get("assembly") == "lead"
                  and entry.get("finish") == "plated_open", "E_LEAD_FINISH", at)
        else:
            check([tool, v["finished"], land] == b["through_um"], "E_DIAMETER", at)
            if opening:
                check(type(entry.get("mask_opening_um")) is int
                      and entry["mask_opening_um"] == opening, "E_VIA_OPENING", at)
            if opening or leads or fixed or b.get("mounts"):
                finish = "open_both_sides" if opening else "tented_both_sides"
                check(entry.get("finish") == finish
                      and not {"component_terminal", "assembly"}.intersection(entry),
                      "E_VIA_FINISH", at)
        check(
            entry["depth_um"] == depth and depth * 1000 <= tool * p["aspect_milli"],
            "E_ASPECT",
            at,
        )
        check(
            entry["annulus_um"] * 2 == land - tool
            and entry["annulus_um"] >= p["ring"] + p["registration"],
            "E_RING",
            at,
        )
        check(
            v["anti"] >= max(tool + 2 * p["hole_gap"], land + 2 * b["gap"]),
            "E_ANTI",
            at,
        )
        by_at[at] = v
    check(actual.keys() == by_at.keys() and by_at, "E_MISSING_DRILL")
    check(not leads or leads.keys() <= by_at.keys(), "E_MISSING_LEAD")
    check(not fixed or fixed.keys() <= by_at.keys(), "E_MISSING_VIP")
    # Finished-hole artwork must not make the physical drill web look larger.
    cutters = {at: v["tool"] for at, v in by_at.items()}
    spacing = min(
        (
            math.dist(a, b) - (x + y) / 2
            for (a, x), (b, y) in itertools.combinations(cutters.items(), 2)
        ),
        default=None,
    )
    check(spacing is None or spacing >= p["hole_gap"], "E_HOLE_WEB", spacing)
    return by_at, dict(
        count=len(by_at),
        depth_um=depth,
        max_aspect=max(depth / d for d in cutters.values()),
        min_tool_gap_um=spacing,
        min_registration_ring_um=min(
            (v["land"] - v["tool"]) / 2 - p["registration"] for v in by_at.values()
        ),
        plating_verified=False,
    )


def pose(site, x=0, y=0, w=0, h=0):
    cx, cy, layer, rot = site
    if layer != 1:
        x = -x
    for _ in range(rot // 90):
        x, y, w, h = -y, x, h, w
    return (cx + x, cy + y), w, h


def assign(logic):
    net = {}
    for k, ids in logic["nets"].items():
        check(k and not k.startswith("!") and len(ids) >= 2, "E_NET", k)
        for p in ids:
            check(p not in net, "E_DOUBLE", p)
            net[p] = k
    for p in logic["nc"]:
        check(p not in net, "E_DOUBLE", p)
        net[p] = "!" + p
    return net


def model(logic, b, positions, books, legacy):
    nets = assign(logic)
    pads = {}
    bodies = {}
    rails = {b["ground"]}
    headers = defaultdict(list)
    unknown = []
    for ref, mpn in logic["bom"].items():
        part = books[mpn]
        site = positions[ref]
        layer = site[2]
        check(not part.get("npth_um"), "E_UNSUPPORTED", mpn)
        w, h = part["body_um"]
        edge = part["origin"] == "pcb_edge_center"
        if edge:
            xy, _, _ = pose(site)
            axis, expected = {
                0: (1, 0),
                90: (0, b["size"][0]),
                180: (1, b["size"][1]),
                270: (0, 0),
            }[site[3]]
            check(xy[axis] == expected, "E_EDGE", ref)
            check(
                part["parameters"]["pcb_thickness_um"]
                == sum(b["copper"] + b["dielectric"]),
                "E_THICKNESS",
                ref,
            )
        center, u, v = pose(site, 0, h / 2 if edge else 0, w, h)
        bodies[ref] = (layer, rect(center, u, v))
        if part["body_basis"] != "maximum" or part["height_basis"] != "maximum":
            unknown.append(ref)
        balls = part["package"] == "BGA"
        if balls:
            check(len(part["pins"]) == len(part["pads_um"]) == len(set(part["pins"]))
                  and all(isinstance(k, str) and k for k in part["pins"]), "E_BALL_NAMES", ref)
        for number, (x, y, w, h) in enumerate(part["pads_um"], 1):
            pin = part["pins"][number - 1] if balls else str(number)
            terminal = f"{ref}.{pin}"
            check(terminal in nets, "E_PIN_SET", terminal)
            at, width, height = pose(site, x, y, w, h)
            net = nets[terminal]
            role = part["roles"][number - 1]
            if role.startswith("source(") or role == "power_in":
                rails.add(net)
            if part["package"] == "TSM-SV":
                headers[net].append(terminal)
            mask = part.get("ep", {}).get(
                "mask_clearance_min_um", part.get("mask_clearance_um", 30)
            )
            stencil = [(at, width, height)]
            if mpn in legacy:
                pkg = legacy[mpn]
                s = next(a for a in pkg["sites"] if a[0] == pin)
                land = pkg["lands"][s[-1]]
                check(s[3] + land["size"] == [x, y, w, h], "E_LEGACY", terminal)
                mask = (land["mask"][0] - w) // 2
                stencil = [pose(site, x, y, *land["paste"])]
            if "ep" in part and part["ep"]["pin"] == number:
                ep = part["ep"]
                side = ep["paste_square_um"]
                pitch = ep["paste_pitch_um"]
                nx, ny = ep["paste_array"]
                check(
                    all(type(n) is int and 1 <= n <= 8 for n in (nx, ny))
                    and all(
                        type(n) is int and 2 <= n <= 30000 and n % 2 == 0
                        for n in (side, pitch)
                    )
                    and (nx * ny == 1 or pitch - side >= 80)
                    and side + (nx - 1) * pitch <= w
                    and side + (ny - 1) * pitch <= h,
                    "E_STENCIL_GRID",
                    terminal,
                )
                stencil = [
                    pose(site, x + a * pitch // 2, y + b * pitch // 2, side, side)
                    for a in range(1 - nx, nx, 2)
                    for b in range(1 - ny, ny, 2)
                ]
            pads[terminal] = (layer, at, width, height, mask, stencil, net)
    check(pads.keys() == nets.keys() and rails <= logic["nets"].keys(), "E_PIN_SET")
    return pads, bodies, rails, headers, unknown


def core(cmd):
    _, mode, w, h, at, end = cmd
    if isinstance(mode, tuple):
        return sh.Polygon(mode), 0
    if mode == "rect":
        return rect(at, w, h), 0
    return (sh.LineString([at, end]) if end else sh.Point(at)), w / 2


def dimensions(records):
    return Counter((c[4], c[2], c[3], c[1]) for c in records if c[0] and c[5] is None)


def fixture(spec):
    return {net: (tuple(pt), layer) for net, (pt, layer) in spec["fixture"].items()}


def copper(files, b, spec, pads, vias, edge):
    copper_layers = range(1, len(b["copper"]) + 1)
    plane = b["planes"]
    w, h = b["size"]
    all_holes = sh.union_all([disc(pt, v["tool"] / 2) for pt, v in vias.items()])
    objects = {}
    cut = {}
    index = {}
    ns = 0
    primitive_count = 0
    trace_length = 0
    for layer in copper_layers:
        cmds = list(signals(files, f"L{layer}.gbr"))
        primitive_count += len(cmds)
        expected = Counter(
            (pt, w, h, "rect") for face, pt, w, h, *_ in pads.values() if face == layer
        )
        expected.update((pt, v["land"], v["land"], "round") for pt, v in vias.items())
        expected.update(
            (pt, 500, 500, "round")
            for pt, face in fixture(spec).values()
            if layer == face
        )
        if str(layer) in plane:
            expected[((w / 2, h / 2), w - 600, h - 600, "rect")] += 1
            check(
                cmds[0] == (True, "rect", w - 600, h - 600, (w / 2, h / 2), None),
                "E_PLANE",
                layer,
            )
        check(dimensions(cmds) == expected, "E_COPPER_FLASH", layer)
        negative = {}
        positive = []
        for i, c in enumerate(cmds):
            dark, mode, width, _, at, to = c
            if not dark:
                check(
                    str(layer) in plane
                    and mode == "round"
                    and not to
                    and at in vias
                    and at not in negative
                    and width == vias[at]["anti"],
                    "E_ANTIPAD",
                    at,
                )
                negative[at] = width
            elif to:
                check(
                    str(layer) not in plane and width == b["line"] and at != to,
                    "E_TRACE",
                    layer,
                )
                trace_length += math.dist(at, to)
            if dark and not (i == 0 and str(layer) in plane):
                positive.append(c)
        objects[layer] = positive
        cut[layer] = negative
        cu = sh.GeometryCollection()
        for dark, items in itertools.groupby(cmds, key=lambda c: c[0]):
            group = sh.union_all([geometry(c) for c in items])
            cu = cu.union(group) if dark else cu.difference(group)
        # Remove drilled tool discs before testing connectivity. Annuli are bridged
        # between layers only by a validated plated through operation.
        cu = cu.difference(all_holes)
        check(
            cu.is_valid
            and not cu.is_empty
            and edge.covers(cu)
            and edge.boundary.distance(cu) >= 300 - EPS,
            "E_EDGE_COPPER",
            layer,
        )
        components = sh.get_parts(cu)
        index[layer] = (sh.STRtree(components), ns)
        ns += len(components)

    def hit(layer, pt):
        tree, base = index[layer]
        ids = tree.query(sh.Point(pt), predicate="intersects")
        check(len(ids) == 1, "E_MISSING_COPPER", [layer, pt])
        return base + int(ids[0])

    graph = defaultdict(set)
    lands = {}
    for at, v in vias.items():
        x, y = at
        radius = (v["land"] + v["tool"]) / 4
        for layer in copper_layers:
            ids = {
                hit(layer, (x + dx, y + dy))
                for dx, dy in [(radius, 0), (-radius, 0), (0, radius), (0, -radius)]
            }
            check(len(ids) == 1, "E_BROKEN_RING", at)
            lands[at, layer] = ids.pop()
        chain = [lands[at, lvl] for lvl in copper_layers]
        for a, z in itertools.pairwise(chain):
            graph[a].add(z)
            graph[z].add(a)
    roots = {}
    for k in range(ns):
        if k in roots:
            continue
        roots[k] = k
        todo = [k]
        while todo:
            for p in graph[todo.pop()]:
                if p not in roots:
                    roots[p] = k
                    todo.append(p)
    net_to_root = {}
    root_to_net = {}

    def bind(net, node):
        root = roots[node]
        check(net_to_root.setdefault(net, root) == root, "E_OPEN", net)
        check(
            root_to_net.setdefault(root, net) == net,
            "E_SHORT",
            [net, root_to_net[root]],
        )

    for layer, pt, *_, net in pads.values():
        bind(net, hit(layer, pt))
    for net, (pt, layer) in fixture(spec).items():
        check(net in net_to_root, "E_TEST_NET", net)
        bind(net, hit(layer, pt))
    check(len(root_to_net) == len(set(roots.values())), "E_ORPHAN")

    def label(layer, pt):
        node = lands.get((pt, layer))
        # A routed elbow can lie inside a removed tool disc. Its own land
        # completely encloses the bore. Use the already verified ring island
        # for primitive clearance only. Terminal connectivity above still
        # requires an actual copper hit after subtracting all drilled holes.
        if node is None:
            node = next(
                (
                    lands[at, layer]
                    for at, v in vias.items()
                    if math.dist(at, pt) <= v["tool"] / 2
                ),
                None,
            )
        if node is None:
            node = hit(layer, pt)
        return root_to_net[roots[node]]

    gap = math.inf
    for layer in copper_layers:
        plane_net = plane.get(str(layer))
        if plane_net:
            check(label(layer, (301, 301)) == plane_net, "E_PLANE_NET", layer)
            expect = {at for at in vias if label(layer, at) != plane_net}
            check(expect == cut[layer].keys(), "E_PLANE_CUT", layer)
            for at in expect:
                gap = min(gap, (cut[layer][at] - vias[at]["land"]) / 2)
        # Clearance is computed from Gerbonara primitives, using analytic
        # circle radii rather than distances between tessellated rings.
        feature = [(label(layer, c[4]), *core(c)) for c in objects[layer]]
        tree = sh.STRtree([f[1] for f in feature])
        limit = max((r for _, _, r in feature), default=0)
        for i, (n, a, r) in enumerate(feature):
            for j in tree.query(
                a, predicate="dwithin", distance=r + limit + max(1000, b["gap"])
            ):
                if j <= i or n == feature[j][0]:
                    continue
                _, z, t = feature[j]
                gap = min(gap, a.distance(z) - r - t)
    check(gap >= b["gap"] - EPS, "E_NET_CLEARANCE", gap)
    return (
        dict(
            objects=primitive_count,
            nominal_length_um=round(trace_length, 3),
            net_count=sum(not k.startswith("!") for k in net_to_root),
            nc_count=sum(k.startswith("!") for k in net_to_root),
            islands_after_drilling=ns,
            min_net_clearance_um=gap if math.isfinite(gap) else None,
        ),
        index,
        root_to_net,
        roots,
    )


def assembly(files, spec, pads, bodies, vias, index, labels, roots):
    policy = spec["policy"]
    webs = []
    tents = []
    area_ratios = []
    paste_gap = []
    count = 0
    registration = policy["registration"]
    for layer in (1, len(spec["copper_um"])):
        expected = Counter()
        stencil = Counter()
        for terminal, (lvl, at, w, h, m, windows, net) in pads.items():
            if layer != lvl:
                continue
            expected[(at, w + 2 * m, h + 2 * m, "rect")] += 1
            pad = rect(at, w, h)
            for center, x, y in windows:
                check(pad.covers(rect(center, x, y)), "E_PASTE_OUT", terminal)
                stencil[(center, x, y, "rect")] += 1
            for pt, v in vias.items():
                check(
                    pad.distance(sh.Point(pt)) > v["tool"] / 2 + registration,
                    "E_VIP",
                    terminal,
                )
        expected.update(
            (pt, 560, 560, "round")
            for pt, lvl in fixture(spec).values()
            if lvl == layer
        )
        for name, reference in [("Mask", expected), ("Paste", stencil)]:
            records = list(signals(files, f"{name}{layer}.gbr"))
            check(
                len(records) == sum(reference.values())
                and dimensions(records) == reference,
                "E_" + name.upper(),
                layer,
            )
            if name == "Paste":
                count += len(records)
                for c in records:
                    x, y = c[2:4]
                    area_ratios.append(x * y / (2 * (x + y) * 125))
            measured = [core(c) for c in records]
            for (a, r), (b, t) in itertools.combinations(measured, 2):
                (webs if name == "Mask" else paste_gap).append(a.distance(b) - r - t)
            if name == "Mask":
                tree, base = index[layer]
                for a, r in measured:
                    m = a if not r else a.buffer(r, quad_segs=96)
                    nearby = tree.query(m, predicate="dwithin", distance=registration)
                    check(
                        len({labels[roots[base + int(n)]] for n in nearby}) == 1,
                        "E_MASK_FOREIGN",
                        layer,
                    )
                    for at, v in vias.items():
                        tents.append(
                            a.distance(sh.Point(at)) - r - v["tool"] / 2 - registration
                        )
    check(min(webs) >= policy["mask_bridge"], "E_MASK_WEB")
    check(min(paste_gap) > 0, "E_PASTE_MERGED")
    check(min(tents) > 0, "E_TENT_CONTACT", min(tents))
    gaps = [
        a.distance(z)
        for (l1, a), (l2, z) in itertools.combinations(bodies.values(), 2)
        if l1 == l2
    ]
    if gaps:
        check(min(gaps) > 0, "E_BODY_COLLISION")
    return dict(
        mask_web_um=min(webs),
        mask_margin_um=min(webs) - policy["mask_bridge"],
        tent_registration_margin_um=min(tents),
        stencil_windows=count,
        paste_gap_um=min(paste_gap),
        stencil_scenario_um=125,
        min_window_area_ratio=min(area_ratios),
        min_body_clearance_um=min(gaps) if gaps else None,
    )


def test_access(spec, pads, bodies, vias, edge, b, rails, headers, jig):
    policy = spec["policy"]
    f = fixture(spec)
    cfg = {**POLICY, "face": "both", "no_access": [], **jig}
    err = cfg["position_um"]
    tip = cfg["tip_um"] / 2
    keepout = cfg["keepout_radius_um"]
    pitch = cfg["min_pitch_um"]
    check(
        all(isinstance(cfg[k], int) and cfg[k] >= v for k, v in POLICY.items())
        and pitch >= keepout * 2
        and keepout >= tip + err
        and cfg["edge_um"] >= keepout
        and cfg["face"] in ("both", "top", "bottom"),
        "E_PROBE_POLICY",
    )
    copper = 250 - policy["etch"] - tip - err
    opening = 280 - policy["registration"] - tip - err
    check(min(copper, opening) >= 0, "E_PROBE_TIP")
    parts = {p["id"]: p for p in b["parts"]}
    checks = []
    for net, (at, layer) in f.items():
        p = sh.Point(at)
        check(
            layer in (1, len(spec["copper_um"]))
            and cfg["face"] in ("both", "top" if layer == 1 else "bottom"),
            "E_PROBE_FACE",
            net,
        )
        check(
            edge.contains(p) and edge.boundary.distance(p) >= cfg["edge_um"],
            "E_PROBE_EDGE",
            net,
        )
        distances = []
        for face, center, wh, *_ in cfg["no_access"] + b.get("rules", {}).get(
            "no_body", []
        ):
            if face == layer:
                check(rect(center, *wh).distance(p) > keepout, "E_PROBE_BLOCKED", net)
        for ref, (face, shape) in bodies.items():
            if face != layer:
                continue
            pkg = parts[ref].get("package") or {"court": 400, "tolerance": 0}
            expanded = shape.buffer(pkg["court"] + pkg["tolerance"], join_style="mitre")
            distances.append(expanded.distance(p))
        for face, center, w, h, m, _, _ in pads.values():
            if face == layer:
                distances.append(rect(center, w + 2 * m, h + 2 * m).distance(p))
        check(min(distances, default=math.inf) >= keepout, "E_PROBE_BODY", net)
        gap = min(
            math.dist(at, pt) - v["tool"] / 2 - policy["registration"]
            for pt, v in vias.items()
        )
        check(gap >= keepout, "E_PROBE_DRILL", net)
        checks.append(
            dict(net=net, point=at, face=layer, clearance_um=min([gap, *distances]))
        )
    for (p, a), (q, z) in itertools.combinations(f.values(), 2):
        check(math.dist(p, q) >= (pitch if a == z else 900), "E_PROBE_PITCH")
    access = {
        n: dict(
            dedicated=f.get(n), header_contacts=headers[n], header_access_verified=False
        )
        for n in sorted(rails)
    }
    return dict(
        assumptions=cfg,
        rails=access,
        missing_dedicated=sorted(rails - f.keys()),
        dedicated=checks,
        copper_tip_margin_um=copper,
        mask_tip_margin_um=opening,
        fixture_validated=False,
    )


def inspect(files, design, lib, books):
    b, q = parameters(design)
    # Standalone inspection still uses the legacy rectangular-pad parser.
    check(len(b["copper"]) in (2, 4), "E_STACK")
    order = inventory(files, b, q)
    spec = stack(files, b, lib)
    edge = outline(files, b)
    vias, drilled = holes(files, spec, b)
    pads, bodies, rails, headers, unknown = model(q, b, order, books, lib)
    circuits, index, names, roots = copper(files, b, spec, pads, vias, edge)
    access = test_access(
        spec, pads, bodies, vias, edge, b, rails, headers, design.get("fixture", {})
    )
    dfm = assembly(files, spec, pads, bodies, vias, index, names, roots)
    offset = {}
    for ref, (x, y, _, _) in order.items():
        cen = bodies[ref][1].centroid
        if (x, y) != (cen.x, cen.y):
            offset[ref] = dict(
                file_origin_um=[x, y],
                body_center_um=[cen.x, cen.y],
                pick_point_confirmed=False,
            )
    dfm["off_center_origins"] = offset
    dfm["pin1_legend_verified"] = False
    if "accessory" in q:
        check(
            q["accessory_count"] > 0 and q["accessory"] not in q["bom"].values(),
            "E_ACCESSORY",
        )
        dfm["separate_accessory"] = dict(
            mpn=q["accessory"], units=q["accessory_count"], in_placement_csv=False
        )
    return dict(
        components=len(order),
        terminals=len(pads),
        circuits=circuits,
        drills=drilled,
        assembly=dfm,
        access=access,
        nominal_or_basic_envelopes=unknown,
        measured=False,
        qualified=False,
    )


def resources():
    lib = reference("library/hdi/parts23.json")
    books = {}
    for name in ("usb_parts", "can485", "analog"):
        for pn, d in reference(f"library/{name}/parts.json")["parts"].items():
            check(pn not in books or books[pn] == d, "E_RECORD_CONFLICT", pn)
            books[pn] = d
    return lib, books


def encode(data):
    return json.dumps(
        data, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def inject(files, req):
    """Recompute the manifest of every mutant, so a failed digest earns no credit."""

    def mutant(name, content):
        check(files[name] != content, "E_INJECTION", name)
        bundle = {**files, name: content}
        bundle["manifest.json"] = encode(digests(bundle))
        return bundle

    for name, rule, field, val in [
        ("review_promoted", "E_REVIEW", ("review_only",), False),
        ("tent_removed", "E_TENT", ("mechanical",), "untented"),
        ("finish_substituted", "E_TENT", ("sequence",), "HASL"),
        ("policy_weakened", "E_POLICY", ("policy", "min_gap"), 20),
        ("wrong_depth", "E_ASPECT", ("drill_table", 0, "depth_um"), 10),
        ("wrong_span_file", "E_SPAN", ("drill_table", 0, "file"), "PTH_L2-L4.drl"),
        ("laser_instead_of_pth", "E_SPAN", ("drill_table", 0, "operation"), "laser"),
        ("inflated_annulus", "E_RING", ("drill_table", 0, "annulus_um"), 250),
        ("false_plating", "E_PLATE", ("drill_table", 0, "hole", "plate"), 30),
    ]:
        spec = read(files["process.json"])
        obj = spec
        for key in field[:-1]:
            obj = obj[key]
        obj[field[-1]] = val
        yield name, rule, mutant("process.json", encode(spec)), req
    layers, drill, _ = stack_info(parameters(req)[0]["copper"])
    if layers == 2:
        for label, rule, key, changed in [
            (
                "four_layer_method",
                "E_TENT",
                "sequence",
                "inner layers / lamination / mechanical / plating / tent / ENIG",
            ),
            ("phantom_plane", "E_PLANES", "planes", {"2": "plane"}),
            ("phantom_dielectric", "E_STACK", "dielectric_um", [100, 1330, 100]),
        ]:
            tech = read(files["process.json"])
            tech[key] = changed
            yield label, rule, mutant("process.json", encode(tech)), req
        tech = read(files["process.json"])
        tech["drill_table"][0]["hole"]["last"] = 4
        yield "through_wrong_end", "E_SPAN", mutant("process.json", encode(tech)), req
        if b"D01*" in files["L2.gbr"]:
            yield (
                "bottom_open",
                "E_OPEN",
                mutant("L2.gbr", files["L2.gbr"].replace(b"D01*", b"D02*")),
                req,
            )
        tech = read(files["process.json"])
        if tech["fixture"]:
            selected, (pt, face) = max(
                tech["fixture"].items(), key=lambda item: item[1][1]
            )
            tech["fixture"][selected][1] = 3 - face
            yield (
                "probe_wrong_face",
                "E_COPPER_FLASH",
                mutant("process.json", encode(tech)),
                req,
            )
            mask = f"Mask{face}.gbr"
            yield (
                "probe_mask_aperture",
                "E_MASK",
                mutant(mask, files[mask].replace(b"C,0.560*", b"C,0.490*")),
                req,
            )
            paste = f"Paste{face}.gbr"
            # Select a fresh aperture so the injected window is a real flash,
            # even when the back of the board has no assembled components.
            ap = next(
                i for i in range(10, 1000) if f"%ADD{i}".encode() not in files[paste]
            )
            flash = f"%ADD{ap}C,0.500*%\nD{ap}*\nX{pt[0] * 1000}Y{pt[1] * 1000}D03*\nM02*".encode()
            yield (
                "probe_pasted",
                "E_PASTE",
                mutant(paste, files[paste].replace(b"M02*", flash)),
                req,
            )
    for name, rule, path, a, z in [
        ("bom_header", "E_CSV_HEADER", "BOM.csv", b"ref,part", b"ref,house_code"),
        ("placement_unit", "E_CSV_HEADER", "placement.csv", b"x_um", b"x_mm"),
        ("edge_aperture", "E_OUTLINE", "Outline.gbr", b"C,0.100", b"C,0.250"),
        ("mask_removed", "E_MASK", "Mask1.gbr", b"D03*", b"D02*"),
        ("paste_removed", "E_PASTE", "Paste1.gbr", b"D03*", b"D02*"),
        ("inch_artwork", "E_UNIT", "L1.gbr", b"%MOMM*%", b"%MOIN*%"),
        ("drill_diameter", "E_DRILL_BIND", drill, b"C0.340", b"C0.350"),
    ]:
        yield name, rule, mutant(path, files[path].replace(a, z, 1)), req
    b, q = parameters(req)
    rows = files["placement.csv"].decode().splitlines()
    entry = rows[1].split(",")
    entry[-1] = str((int(entry[-1]) + 90) % 360)
    rows[1] = ",".join(entry)
    yield (
        "part_rotated",
        "E_PNP",
        mutant("placement.csv", ("\n".join(rows) + "\n").encode()),
        req,
    )
    wrong = deepcopy(req)
    _, logic = parameters(wrong)
    first, second = list(logic["nets"].values())[:2]
    first[0], second[0] = second[0], first[0]
    yield "schematic_only_swap", "E_OPEN", files, wrong
    yield (
        "trace_loss",
        "E_OPEN",
        mutant("L1.gbr", files["L1.gbr"].replace(b"D01*", b"D02*")),
        req,
    )
    # Use a line aperture already present in the source artwork.
    film = files["L1.gbr"].decode()
    tool = next(
        row[4:].split("C,")[0]
        for row in film.splitlines()
        if row.startswith("%ADD") and f"C,{b['line'] / 1000:.3f}*" in row
    )
    targets = [
        a for a, *_ in [c[4:] for c in signals(files, "L1.gbr") if c[1] == "rect"]
    ]
    short = (
        "D"
        + tool
        + "*\n"
        + "".join(
            f"X{x * 1000}Y{y * 1000}D0{2 if i == 0 else 1}*\n"
            for i, (x, y) in enumerate(targets[:4])
        )
    )
    yield (
        "trace_short",
        "E_SHORT",
        mutant("L1.gbr", film.replace("M02*", short + "M02*").encode()),
        req,
    )
    if read(files["process.json"])["fixture"]:
        tech = read(files["process.json"])
        f = tech["fixture"]
        name = next(iter(f))
        f[name][0][0] += 100
        yield "probe_moved", "E_COPPER_FLASH", mutant("process.json", encode(tech)), req
        origin, face = read(files["process.json"])["fixture"][name]
        for code, expected, param, value in [
            (
                "probe_blocked",
                "E_PROBE_BLOCKED",
                "no_access",
                [[face, origin, [600, 600]]],
            ),
            ("probe_tip_oversize", "E_PROBE_TIP", "tip_um", 480),
        ]:
            d = deepcopy(req)
            d.setdefault("fixture", {})[param] = value
            yield code, expected, files, d


def fault_cases(files, req, lib, books):
    result = {}
    for name, rule, case, d in inject(files, req):
        try:
            inspect(case, d, lib, books)
        except ValueError as exc:
            code = str(exc).split()[0]
            check(code == rule, "E_UNEXPECTED_REJECTION", [name, rule, str(exc)])
            result[name] = code
        else:
            raise AssertionError("accepted invalid data: " + name)
    return result


def old_reader_comparison(files, req, raw, lib, folder):
    """Run only after second readback. This optional control needs original routes."""
    import cam_022

    response = read(raw)
    routes = response.get("solution", response.get("result", response))["routes"]
    accepted = []
    blocked = {}
    folder.mkdir(parents=True, exist_ok=True)
    for name, _, bundle, model in itertools.chain(
        [("base", None, files, req)], inject(files, req)
    ):
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            target = Path(tmp)
            # Only previously validated flat file names may be written here.
            check(
                set(bundle) == stack_info(parameters(model)[0]["copper"])[2], "E_FILES"
            )
            for key, body in bundle.items():
                (target / key).write_bytes(body)
            try:
                cam_022.verify(target, parameters(model)[0], routes, lib)
            except (ValueError, KeyError, IndexError) as exc:
                check(name != "base", "E_ORIGINAL_READER_BASELINE", exc)
                blocked[name] = str(exc)
            else:
                if name != "base":
                    accepted.append(name)
    return dict(accepted_mutations=accepted, rejected_mutations=blocked)


def audit(cam, design, faults=False, schematic=None, compare_old=None):
    lib, books = resources()
    files = contents(cam)
    raw = design.read_bytes()
    req = read(raw)
    original = None
    if schematic:
        original = schematic.read_bytes()
        frozen, logic = parameters(read(original))
        updated = req.get("board") or req["solution"]["board"]
        for k in [
            "size",
            "process",
            "line",
            "gap",
            "through_um",
            "copper",
            "dielectric",
            "planes",
            "ground",
            "min_finished_um",
        ]:
            check(frozen[k] == updated[k], "E_FROZEN", k)
        req = {"board": updated, "schematic": logic, "fixture": req.get("fixture", {})}
    report = inspect(files, req, lib, books)
    report.update(
        design_sha256=sha(raw),
        schematic_sha256=sha(original) if original else None,
        manifest_sha256=sha(files["manifest.json"]),
        reader=gb.__version__,
        geometry=sh.__version__,
        limits=[
            "ML23 two or four layer rectangular outline, through-plated drills, no backdrill or NPTH",
            "Plating and finish declared; Excellon lacks plated status. No stencil thickness, legend, fixture or mechanical signoff.",
            "Post-drill topology uses inscribed circular arcs at 96 segments per quadrant. Centerline radii used for clearances.",
        ],
    )
    if faults or compare_old is not None:
        report["negative"] = fault_cases(files, req, lib, books)
    if compare_old is not None:
        report["comparison"] = old_reader_comparison(files, req, raw, lib, compare_old)
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--cam", type=Path, required=True)
    cli.add_argument("--design", type=Path, required=True)
    cli.add_argument("--schematic", type=Path)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--faults", action="store_true")
    cli.add_argument("--compare-old", action="store_true")
    cli.add_argument("--require-access", action="store_true")
    args = cli.parse_args()
    if (
        args.cam.resolve() in args.out.resolve().parents
        or args.out.resolve() == args.design.resolve()
        or (args.schematic and args.out.resolve() == args.schematic.resolve())
    ):
        cli.error("Choose a separate report path")
    try:
        result = audit(
            args.cam,
            args.design,
            args.faults,
            args.schematic,
            args.out.parent if args.compare_old else None,
        )
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        Warning,
        ArithmeticError,
        csv.Error,
        OSError,
    ) as exc:
        result = dict(error=type(exc).__name__, detail=str(exc), qualified=False)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(
        json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2).encode()
        + b"\n"
    )
    if "error" in result:
        print(json.dumps(result))
        raise SystemExit(2)
    print(
        json.dumps(
            dict(
                nets=result["circuits"]["net_count"],
                points=len(result["access"]["dedicated"]),
                injections=len(result.get("negative", {})),
                missing_access=result["access"]["missing_dedicated"],
                qualified=False,
            )
        )
    )
    if args.require_access and result["access"]["missing_dedicated"]:
        raise SystemExit(1)
