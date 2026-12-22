"""Thermal checks using delivered Gerber and drill commands or exported systems.

Uses the HDI thin-sheet assumptions. Only the electrical loss distribution
comes from the native solve. This is a numerical check, not a junction model.
"""

from math import fsum, pi
from copy import deepcopy
from hashlib import sha256
from time import perf_counter

import numpy as np

import carrier_physical_061 as geo
from common_024 import enc, read, save, sha
from rails_033 import direct, energy_dot


def paint(mask, xs, ys, command):
    """Apply one Gerber polarity operation to the intersecting sample points."""
    dark, kind, width, height, a, b = command
    x, y = a
    u, v = b or a

    def bounds(axis, a, b, size):
        return slice(
            axis.searchsorted(min(a, b) - size / 2),
            axis.searchsorted(max(a, b) + size / 2, side="right"),
        )

    i, j = bounds(xs, x, u, width), bounds(ys, y, v, height)
    view = mask[j, i]
    if kind == "rect":
        assert b is None
        view[:] = dark
        return
    assert kind == "round" and width == height
    dx, dy = xs[None, i] - x, ys[j, None] - y
    length2 = (u - x) ** 2 + (v - y) ** 2
    if length2:
        along = np.clip((dx * (u - x) + dy * (v - y)) / length2, 0, 1)
        dx, dy = dx - along * (u - x), dy - along * (v - y)
    view[dx**2 + dy**2 <= (width / 2) ** 2 + 1e-7] = dark


def raster(files, layer, holes, size, pitch, subdivisions):
    # Native samples lie at integer micrometres, with nearest-integer
    # half-up rounding within each cell. Higher counts probe integration error.
    w, h = size
    assert pitch % 2 == w % pitch == h % pitch == 0 and subdivisions in (8, 16, 32)

    def axis(length):
        offsets = np.floor((np.arange(subdivisions) + 0.5) * pitch / subdivisions + 0.5)
        return (np.arange(0, length, pitch)[:, None] + offsets).ravel()

    xs, ys = axis(w), axis(h)
    image = np.zeros((len(ys), len(xs)), dtype=bool)
    for command in geo.rb.signals(files, f"L{layer}.gbr"):
        paint(image, xs, ys, command)
    for at, (via, _) in holes.items():
        paint(image, xs, ys, (False, *geo.flash(at, via["finished"])[1:]))
    return image.reshape(h // pitch, subdivisions, w // pitch, subdivisions)


def network(files, board, holes, pitch, subdivisions):
    """Form a graph with horizontal sheet links and parallel vertical paths."""
    w, h = board["size"]
    copper, dielectric = board["copper"], board["dielectric"]
    nx, ny = w // pitch, h // pitch
    nodes = np.arange(len(copper) * ny * nx).reshape(-1, ny, nx)
    edges = []

    def connect(a, b, conductance):
        edges.append(np.column_stack((a.ravel(), b.ravel(), conductance.ravel())))

    for layer, (foil, site) in enumerate(zip(copper, nodes, strict=True)):
        cells = raster(files, layer + 1, holes, board["size"], pitch, subdivisions)
        for axis, slices in enumerate(
            (cells.sum(axis=3).transpose(0, 2, 1), cells.sum(axis=1))
        ):
            # Series strips along transport, parallel metal and substrate across each strip.
            r = 1 / (slices * foil * 390e-6 + subdivisions * 0.3e-4)
            left, right = (half.sum(axis=2) for half in np.split(r, 2, axis=2))
            conductance = 1 / (
                np.take(right, range(site.shape[axis] - 1), axis=axis)
                + np.take(left, range(1, site.shape[axis]), axis=axis)
            )
            a, b = (site[:-1], site[1:]) if axis == 0 else (site[:, :-1], site[:, 1:])
            connect(a, b, conductance)
        if layer:
            gap = dielectric[layer - 1]
            vertical = np.full(site.shape, 0.3 * (pitch * 1e-6) ** 2 / (gap * 1e-6))
            span = gap + (foil + copper[layer - 1]) / 2
            for (x, y), (via, _) in holes.items():
                wall = pi * (via["tool"] ** 2 - via["finished"] ** 2) / 4
                vertical[y // pitch, x // pitch] += 390e-6 * wall / span
            connect(nodes[layer - 1], site, vertical)
    return nodes.shape, np.concatenate(edges)


def deposit(pins, holes, conditions, shape):
    """Rebuild all device injections from pad extents, independent of the solver RHS."""
    pitch = conditions["pitch_um"]
    watts = np.zeros(shape)
    for name, power in conditions["watts"].items():
        face, center, w, h, _ = pins[name]
        assert center not in holes and power >= 0 and face in (1, shape[0])

        def overlap(x, width, n):
            boundaries = np.clip(np.arange(n + 1) * pitch - x, -width / 2, width / 2)
            return np.diff(boundaries) / width

        x, y = center
        watts[face - 1] += power * np.outer(
            overlap(y, h, shape[1]), overlap(x, w, shape[2])
        )
    assert abs(watts.sum() - fsum(conditions["watts"].values())) < 1e-12
    return watts


def source_contributions(query, result):
    """Attribute one converged hotspot at fixed losses using the symmetric heat matrix."""
    from rails_033 import review

    start = perf_counter()
    board, c = query["board"], query["conditions"]
    assert result["converged"] and c["heat_model"] == result["heat_model"] == "slices"
    stats = review(result, c, dot=energy_dot)
    system, losses = result["heat_system"], result["joule_map"]
    shape = tuple(losses["shape"])
    pitch = c["pitch_um"]
    assert shape == (len(board["copper"]), board["size"][1] // pitch, board["size"][0] // pitch)
    hot = int(np.argmax(result["rise_k"]))
    layer, y, x = map(int, np.unravel_index(hot, shape))
    assert result["hotspot"][:2] == [[x * pitch + pitch // 2, y * pitch + pitch // 2], layer + 1]

    # The conductance graph and boundary shunts define a symmetric operator.
    # Solve for a unit load at the hottest cell. Its dot product with each
    # actual source vector gives that source's contribution at this cell.
    unit = np.zeros(len(system["rhs"]))
    unit[hot] = 1
    weight, check = direct(system["edges"], unit, system["shunt"], dot=energy_dot, ordering="MMD_AT_PLUS_A")
    assert weight.min() >= 0 and abs(energy_dot(weight, system["shunt"]) - 1) < 1e-8
    total = np.array(losses["watts"])
    assert abs(total.sum() - result["copper_w"]) < 1e-8 and total.min() >= 0
    copper_k = energy_dot(weight, total)
    holes = {tuple(v["at"]) for r in query["routes"] for v in r["vias"]}
    parts = {}
    for p in board["parts"]:
        ref = p["id"]
        watts = {k: v for k, v in c["watts"].items() if k.startswith(ref + ".")}
        if not watts:
            continue
        pkg = p["package"]
        face = shape[0] if p["bottom"] else 1
        pins = {}
        for pin, _, _, (dx, dy), key in pkg["sites"]:
            name = ref + "." + pin
            if name in watts:
                land = pkg["lands"][key]
                assert land["rect"] and not land.get("pth_um")
                pos = geo.rb.pose((*p["at"], face, p["rot"]), dx, dy, *land["size"])
                pins[name] = (face, *pos, p["bind"][pin])
        power = deposit(pins, holes, dict(c, watts=watts), shape).ravel()
        total += power
        parts[ref] = dict(mpn=p["mpn"], watts=fsum(watts.values()), rise_k=energy_dot(weight, power))
    assert np.max(np.abs(total - system["rhs"])) < 1e-10
    delta = copper_k + fsum(d["rise_k"] for d in parts.values()) - result["max_rise_k"]
    assert abs(delta) < 1e-5
    return dict(parts=parts, copper_k=copper_k, copper_w=result["copper_w"], delta_k=delta,
                residual=check["residual_inf"], thermal=stats["thermal"], max_delta_v=stats["max_delta_v"],
                seconds=perf_counter() - start)


def _loss_queries(folder):
    """Use the rejected, widened board, preserving every source, load and limit."""
    source = read(folder / "blocked.json")["design"]
    corner = source["thermal_search"]["case"]
    c = source["mixed_cases"]["cases"][corner]["conditions"]
    foil = read(folder / "foil.json")
    trial = foil["access"]["reply"]
    answers = [foil["widened_nominal"]["reply"], read(folder / "mesh.json")["400"]["reply"]]
    for a in answers:
        conditions = dict(c, pitch_um=a["pitch_um"], plane_refinement=a["plane_refinement"])
        q = dict(op="rail_audit", board=trial["board"], routes=trial["routes"], conditions=conditions,
                 detail=True, matrices=True, joule_map=True)
        yield q, a


def rejected_sources(root, api, exe=None):
    """Recompute the rejected copper's hotspot shares. Never issue a release verdict."""
    from math import isclose

    frozen = read(root / "freeze.json")
    if exe:
        assert api.fingerprint(exe) == frozen["frozen"]
        bpe = api.hardware_037.tokenizer()
    for name in frozen["inputs"]:
        folder = root / name
        path = folder / "sources.json"
        stored = read(path) if path.exists() else None
        assert stored is not None or exe
        rows = []
        for i, (q, grid) in enumerate(_loss_queries(folder)):
            c = q["conditions"]
            stamp = dict(
                frozen=frozen["frozen"], input_sha256=sha256(enc(q)).hexdigest(),
                hotspot=grid["hotspot"], peak_k=grid["max_rise_k"], pitch_um=c["pitch_um"],
            )
            if stored is not None:
                assert stored[i]["stamp"] == stamp
            if exe:
                answer, cost = api.measure(exe, q, None, bpe)
                assert answer["hotspot"] == grid["hotspot"] and answer["board"] == grid["board"]
                assert answer["max_rise_k"] == grid["max_rise_k"]
                ref = source_contributions(q, answer)
                if stored is not None:
                    assert stored[i]["contributions"] == dict(ref, seconds=stored[i]["contributions"]["seconds"])
                rows.append(dict(stamp=stamp, cost=cost, contributions=ref))
            else:
                ref = stored[i]["contributions"]
            assigned = {}
            for contact, power in c["watts"].items():
                owner = contact.split(".")[0]
                assigned[owner] = assigned.get(owner, 0.) + power
            parts = ref["parts"]
            assert assigned.keys() == parts.keys() and isclose(ref["copper_w"], grid["copper_w"])
            devices = {p["id"]: p["mpn"] for p in q["board"]["parts"]}
            for key, row in parts.items():
                assert row["mpn"] == devices[key] and isclose(assigned[key], row["watts"])
                assert row["rise_k"] >= 0
            total = fsum(d["rise_k"] for d in parts.values()) + ref["copper_k"]
            assert abs(total - grid["max_rise_k"] - ref["delta_k"]) < 1e-10
            assert abs(ref["delta_k"]) < 1e-5 and ref["residual"] < 1e-8
            assert ref["thermal"]["max_delta_k"] < 1e-5 and ref["max_delta_v"] < 1e-7
        if stored is None:
            assert len(rows) == 2
            save(path, rows)
        else:
            assert len(stored) == 2
    if exe:
        assert api.fingerprint(exe) == frozen["frozen"]


def bias_work(c, result):
    currents = c.get("bias_injections_a")
    if not currents:
        assert "bias_port_offset_v" not in result
        return 0.0
    offsets = result["bias_port_offset_v"]
    assert offsets.keys() == currents.keys() and result["bias_reference"]
    return fsum(offsets[pad] * i for pad, i in currents.items())


def solve(folder, query, result, subdivisions=8, *, parent=None):
    start = perf_counter()
    live, _, index, _ = geo.package(folder, parent=parent)
    files = geo.rb.contents(folder / "cam")
    # Compare the drill file, all positive and negative commands, and terminal ownership.
    _, geometry = geo.topology(live, files)
    holes, pins = geometry["holes"], geometry["pins"]
    board, c = query["board"], query["conditions"]
    assert (
        query["routes"] == live["routes"]
        and live["board"] | dict(copper=board["copper"], dielectric=board["dielectric"])
        == board
    )
    assert c["heat_model"] == result["heat_model"] == "slices" and result["converged"]
    pitch = c["pitch_um"]
    assert pitch == result["pitch_um"] and result["basis"] == c["basis"]
    shape, edges = network(files, board, holes, pitch, subdivisions)
    devices = deposit(pins, holes, c, shape)
    joule = result["joule_map"]
    assert list(shape) == joule["shape"]
    losses = np.asarray(joule["watts"]).reshape(shape)
    assert np.isfinite(losses).all() and losses.min() >= 0
    assert abs(losses.sum() - result["copper_w"]) < 1e-8
    # Check total I*V dissipation without the native temperature field.
    total = fsum(
        load["amps"] * (point["feed_mv"] + point["return_mv"]) / 1000
        for load, point in zip(c["loads"], result["terminals"], strict=True)
    )
    assert abs(total + bias_work(c, result) - losses.sum()) < 1e-8
    boundary = np.zeros(shape)
    boundary[[0, -1]] = c["h_w_m2k"] * (pitch * 1e-6) ** 2
    power = (devices + losses).ravel()
    rise, stats = direct(
        edges, power, boundary.ravel(), dot=energy_dot, ordering="MMD_AT_PLUS_A"
    )
    balance = float(power.sum() - energy_dot(boundary.ravel(), rise))
    assert rise.min() >= 0 and abs(balance) < 1e-7
    layer, y, x = map(int, np.unravel_index(rise.argmax(), shape))
    cell = [[x * pitch + pitch // 2, y * pitch + pitch // 2], layer + 1]
    peak = float(rise.max())
    return dict(
        revision=index["revision"],
        board=live["key"],
        trial_board=result["board"],
        subdivisions=subdivisions,
        pitch_um=pitch,
        peak_k=peak,
        hotspot=cell,
        delta_k=peak - result["max_rise_k"],
        same_cell=cell == result["hotspot"][:2],
        within_rise_limit=peak <= c["max_rise_c"],
        device_w=float(devices.sum()),
        copper_w=float(losses.sum()),
        balance_w=balance,
        seconds=perf_counter() - start,
        **stats,
    )


def request(live, idx, grid, scenario=None):
    board = deepcopy(live["board"])
    c = dict(
        live["mixed_cases"]["cases"][idx]["conditions"],
        pitch_um=grid["pitch_um"],
        plane_refinement=grid["plane_refinement"],
    )
    if scenario:
        for k in ("copper", "dielectric"):
            delta = scenario.get(k + "_delta_um", [0] * len(board[k]))
            board[k] = [x + y for x, y in zip(board[k], delta, strict=True)]
        c["h_w_m2k"] = scenario["h_w_m2k"]
    if "child_pitch_um" in grid:
        c.update(
            heat_model="refined",
            child_pitch_um=grid["child_pitch_um"],
            face_copper=True,
            wall_anchor=True,
        )
    return dict(op="rail_audit", board=board, routes=live["routes"], conditions=c)


def replay(exe, folder, history, choice, api, *, edited=False):
    """Recheck the recorded samples or solve afresh for a verified edit of the winner."""
    live = read(folder / "design.json")
    trial = history["trials"][choice]
    assert choice == trial["choice"]
    if edited:
        head = read(folder / "receipt.json")
        assert head["parent"] == trial["revision"] and history["selected"] == choice
        assert head["board"] == live["key"] != trial["key"]
        assert sha(folder / "design.json") == head["entries"]["design.json"]
    else:
        assert live["key"] == trial["key"]
    scenarios = history["request"]["stress_cases"]
    bpe = api.hardware_037.tokenizer()
    rows = []
    for t in trial["stresses"]:
        key = None
        for sample in t["samples"]:
            idx = sample["case"]
            q = request(live, idx, sample, scenarios[t["index"]])
            x, stats = api.measure(exe, q, None, bpe)
            assert x["converged"] and not x["qualified"] and not x["measured"]
            assert x["basis"] == q["conditions"]["basis"] and abs(x["balance_w"]) < 1e-7
            assert all(x[k] == sample[k] for k in ("pitch_um", "plane_refinement"))
            delta = x["max_rise_k"] - sample["max_rise_k"]
            margin = min(p["drop_margin_mv"] for p in x["terminals"])
            assert x["ok"] == (
                margin >= 0 and x["max_rise_k"] <= q["conditions"]["max_rise_c"]
            )
            if edited:
                key = key or x["board"]
                assert x["board"] == key != t["board"]
            else:
                assert x["board"] == t["board"] and x["ok"] == sample["ok"]
                assert x["hotspot"][:2] == sample["hotspot"][:2]
                assert (
                    abs(delta) < 1e-6
                    and abs(margin - sample["min_drop_margin_mv"]) < 1e-6
                )
                assert abs(x["copper_w"] - sample["copper_w"]) < 1e-8
            rows.append(
                dict(
                    index=t["index"],
                    case=idx,
                    pitch_um=x["pitch_um"],
                    input_sha256=sha256(enc(q)).hexdigest(),
                    cost=stats,
                    delta_k=delta,
                    max_rise_k=x["max_rise_k"],
                    min_drop_margin_mv=margin,
                    ok=x["ok"],
                )
            )
            if edited:
                rows[-1].update(
                    board=key,
                    hotspot=x["hotspot"],
                    copper_w=x["copper_w"],
                    balance_w=x["balance_w"],
                )
    assert rows
    return dict(
        executable=sha(exe),
        board=live["key"],
        choice=choice,
        rows=rows,
        scope="Fresh native stress solves for the edited design. Delta against parent."
        if edited
        else "Cold native solves of recorded stress samples only.",
    )


def crosscheck(exe, folder, scenario, api, bpe, *, counts=(8, 16, 32), pitch=None):
    """Keep a small reproducible witness. Never feed native temperatures into the reference."""
    live, source, index, _ = geo.package(folder)
    probe = source["thermal_sensitivity"]
    idx = probe["case"]
    base = live["mixed_cases"]["cases"][idx]["conditions"]
    if pitch is None:
        grid = min(probe["rows"], key=lambda r: r["pitch_um"])
    elif pitch == base["pitch_um"]:
        grid = dict(base, max_rise_k=probe["nominal_k"])
    else:
        grid = next(r for r in probe["rows"] if r["pitch_um"] == pitch)
    q = request(live, idx, grid, scenario)
    q["joule_map"] = True
    x, stats = api.measure(exe, q, None, bpe)
    assert x["converged"] and abs(x["balance_w"]) < 1e-7
    assert not x["measured"] and not x["mesh_qualified"] and not x["qualified"]
    assert (x["board"] == live["key"]) == (q["board"] == live["board"])
    if scenario is None:
        if "hotspot" in grid:
            assert x["hotspot"][:2] == grid["hotspot"][:2]
        assert abs(x["max_rise_k"] - grid["max_rise_k"]) < 1e-6
    comparisons = [solve(folder, q, x, n) for n in counts]
    same = comparisons[0]
    matched = (
        same["subdivisions"] == 8 and same["same_cell"] and abs(same["delta_k"]) < 1e-5
    )
    return dict(
        input_sha256=sha256(enc(q)).hexdigest(),
        executable=sha(exe),
        receipt_sha256=sha(folder / "receipt.json"),
        revision=index["revision"],
        scenario=scenario,
        case=idx,
        grid={k: grid[k] for k in ("pitch_um", "plane_refinement")},
        cost=stats,
        joule_sha256=sha256(enc(x["joule_map"])).hexdigest(),
        native={
            k: x[k]
            for k in ("board", "max_rise_k", "hotspot", "balance_w", "ok", "copper_w")
        },
        same_discretization="matched" if matched else "UNKNOWN",
        reference=comparisons,
        measured=False,
        qualified=False,
        scope="Same thin-sheet model with independent CAM assembly and sparse thermal solve. Electrical heat from the native solve is fixed during integration sensitivity checks.",
    )


def reference_study(exe, source, name, scenario, dest, api, *, decompose=False):
    bpe = api.hardware_037.tokenizer()
    folder = source / name / "package"
    live, source_doc, _, _ = geo.package(folder)
    probe = source_doc["thermal_sensitivity"]
    c = live["mixed_cases"]["cases"][probe["case"]]["conditions"]
    h = c["h_w_m2k"]
    if float(h).is_integer():
        h = int(h)
    foil = dict(
        scenario,
        h_w_m2k=h,
        dielectric_delta_um=[0, 0, 0],
        basis="Foil only, development stress.",
    )
    dielectric = dict(
        scenario,
        h_w_m2k=h,
        copper_delta_um=[0] * 4,
        basis="Dielectric only, development stress.",
    )
    air = dict(
        h_w_m2k=scenario["h_w_m2k"], basis="Convection only, development stress."
    )
    stack = dict(
        scenario, h_w_m2k=h, basis="Material changes only, development stress."
    )
    tests = {"nominal": None, "joint": scenario}
    if decompose:
        tests.update(air=air, stack=stack, foil=foil, dielectric=dielectric)
    fine = sorted(row["pitch_um"] for row in probe["rows"])
    for key, spec in tests.items():
        grids = fine + [c["pitch_um"]] if key in ("nominal", "joint") else fine[:1]
        for pitch in grids:
            counts = (
                (8, 16, 32)
                if key in ("nominal", "joint", "stack") and pitch in fine
                else (8,)
            )
            proof = crosscheck(exe, folder, spec, api, bpe, counts=counts, pitch=pitch)
            suffix = str(pitch) if pitch != fine[0] else ""
            save(dest / name / (key + suffix + ".json"), proof)
            print(
                name,
                key,
                pitch,
                proof["same_discretization"],
                [round(x["peak_k"], 5) for x in proof["reference"]],
                flush=True,
            )


def land_spacing(pins, watts, pitch):
    """Minimum mandatory pad or tile cut spacing on any active parent axis."""
    from collections import defaultdict

    cuts = defaultdict(set)
    for name, power in watts.items():
        if power <= 0:
            continue
        _, (x, y), w, h, _ = pins[name]
        box = [(x - w // 2, x + w // 2), (y - h // 2, y + h // 2)]
        ix, iy = [range(lo // pitch, (hi - 1) // pitch + 1) for lo, hi in box]
        for i in ix:
            for j in iy:
                for axis, (lo, hi) in enumerate(box):
                    start = (i, j)[axis] * pitch
                    stop = start + pitch
                    cuts[i, j, axis].update(
                        [start, stop, max(lo, start), min(hi, stop)]
                    )
    return min(b - a for v in cuts.values() for a, b in zip(sorted(v), sorted(v)[1:]))


def contact_grids(live, pins, case):
    size = live["board"]["size"]
    parent = case["pitch_um"]
    initial = (parent, parent * 4 // 5, parent * 72 // 100, parent * 3 // 5)
    gaps = {
        h: land_spacing(pins, case["watts"], h)
        for h in range(100, min(1500, 2 * parent) + 1, 2)
        if all(d % h == 0 for d in size)
        and size[0] * size[1] * len(live["board"]["copper"]) <= 300000 * h * h
    }
    grids = [(h, h // 2, gaps[h]) for h in initial if h in gaps]
    if not any(g >= 8 for _, _, g in grids):
        options = [h for h in gaps if gaps[h] >= 8 and h % 4 == 0]
        if options:
            h = min(options, key=lambda p: (abs(p - parent), p))
            grids.extend((h, h // n, gaps[h]) for n in (4, 6) if h % n == 0)
    return grids


def contact_probe(exe, folder, api):
    """Keep failed contacts and unsupported grids visible, including the original 500/250 case."""
    live, source, receipt, _ = geo.package(folder)
    idx = source["thermal_sensitivity"]["case"]
    rows = []
    _, _, pins, _ = geo.copper_input(live, geo.rb.contents(folder / "cam"))
    grids = contact_grids(live, pins, live["mixed_cases"]["cases"][idx]["conditions"])
    for pitch, child, gap in grids:
        grid = dict(pitch_um=pitch, plane_refinement=2, child_pitch_um=child)
        q = request(live, idx, grid)
        wire = []
        start = perf_counter()
        reply = api.run(q, exe=exe, strict=False, wire=wire)
        row = dict(
            pitch_um=pitch,
            child_pitch_um=child,
            min_mandatory_um=gap,
            input_sha256=sha256(enc(q)).hexdigest(),
            seconds=perf_counter() - start,
            **api.cost(wire, api.hardware_037.tokenizer()),
        )
        if "error" in reply:
            row.update(status="UNKNOWN", error=reply["error"])
        else:
            assert reply["board"] == live["key"] and reply["heat_model"] == "refined"
            assert reply["converged"] and abs(reply["balance_w"]) < 1e-7
            for field in (
                "status",
                "ok",
                "hotspot",
                "max_rise_k",
                "balance_w",
                "copper_w",
            ):
                row[field] = reply[field]
        rows.append(row)
    return dict(
        executable=sha(exe),
        board=live["key"],
        revision=receipt["revision"],
        case=idx,
        rows=rows,
        scope="Native alternative contact model, unchanged declared heat. No reference or mesh qualification.",
    )


def check_contact(q, key, answer, holes):
    """Independently reconstruct the mesh using both routed and fixed drills."""
    import refined_056

    partition = {}
    plated = [dict(v, at=pt) for pt, (v, _) in holes.items()]
    grid = refined_056.mesh(q, q["conditions"], plated=plated, partition=partition)
    proof = refined_056.check_grid(q, key, answer, grid)
    info = answer["refined"]
    actual = info.get("partition", dict(thermal_edges_um=[], separated_parents=0))
    assert all(actual[k] == v for k, v in partition.items())
    face = info["face_copper"]
    assert "wall_anchor" in face and 0 <= face["aperture_checks"] <= 32_000_000
    assert not answer["mesh_qualified"] and not answer["qualified"]
    return dict(proof, **partition, aperture_checks=face["aperture_checks"])


def replay_contacts(exe, folder, history, choice, api):
    live, _, index, _ = geo.package(folder)
    trial = history["trials"][choice]
    assert live["key"] == trial["key"] and choice == trial["choice"]
    _, geometry = geo.topology(live, geo.rb.contents(folder / "cam"))
    bpe = api.hardware_037.tokenizer()
    rows = []
    for k, t in enumerate([trial, *trial.get("stresses", [])]):
        scenario = history["request"]["stress_cases"][k - 1] if k else None
        for v in t.get("contacts", []):
            q = request(live, v["case"], v, scenario)
            x, stats = api.measure(exe, q, None, bpe)
            proof = check_contact(
                q, t["board"] if k else trial["key"], x, geometry["holes"]
            )
            assert x["ok"] == v["ok"] and x["hotspot"][:2] == v["hotspot"][:2]
            assert (
                proof["region_um"] == v["hotspot_region_um"]
                and proof["cells"] == v["cells"]
            )
            delta = proof["rise_k"] - v["max_rise_k"]
            assert (
                abs(delta) < 1e-6
                and abs(proof["rail_min_mv"] - v["min_drop_margin_mv"]) < 1e-6
            )
            assert abs(x["copper_w"] - v["copper_w"]) < 1e-8
            rows.append(
                dict(
                    scenario=k,
                    case=v["case"],
                    child_pitch_um=v["child_pitch_um"],
                    input_sha256=sha256(enc(q)).hexdigest(),
                    cost=stats,
                    delta_k=delta,
                    **proof,
                )
            )
    assert rows
    return dict(
        revision=index["revision"],
        board=live["key"],
        choice=choice,
        executable=sha(exe),
        rows=rows,
        scope="Fresh native fields. Independent mesh, hotspot location and energy checks. Scenario 0 is nominal.",
        mesh_qualified=False,
        measured=False,
    )
