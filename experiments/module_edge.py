"""Reconstruct packing conflicts and connector clearances from independent physical data."""

from collections import Counter
from copy import deepcopy
from pathlib import Path

from common_024 import read, save, sha
import module_layers as layers
import module_routes as routes
import module_patterns as patterns
import module_ranges as ranges
import module_probe as probe
import module_trials as trials


def family(q):
    z = deepcopy(q)
    del z["brief"]["size_mm"]
    return z


def prepared(base):
    return base["reply"].get("written") and all(
        x["status"] == "PASS" for x in base["independent"]["checks"].values()
    )


def parent(q, jobs, prior, final):
    return next(
        k
        for k, v in jobs.items()
        if v != q
        and prepared(prior[k])
        and prepared(final[k])
        and family(v) == family(q)
    )


def differences(cases, edits, misses, k, p, deck, failure=False):
    d = deck[k]
    change = layers.constraints(size_mm=d["brief"]["size_mm"])
    assert trials.patched(deck[p], change) == d
    cases[p] = deck[p]
    if failure:
        misses[k] = (p, change, "E_AUTO")
    else:
        cases[k] = d
        edits[k] = (p, change)


def conflict(q, reply, board=None):
    w, h = [round(v * 1000) for v in q["brief"]["size_mm"]]
    p = reply["placement"]
    assert p["attempts"] == p["tried"] == 0 and "size_mm" in reply["hint"]
    if "pair" in p:
        c = p["pair"]
        assert c["face"] == "top" and c["edge_um"] == 300
        assert len(set(c["refs"])) == 2 and c["refs"][0] == reply["location"]
        assert c["available_um"] == max(w, h) - 600 < sum(c["short_um"])
        assert c["min_long_side_um"] == sum(c["short_um"]) + 600
        if board is not None:
            assert not board.get("overhang")
            by_id = {x["id"]: x for x in board["parts"]}
            for k, v in zip(c["refs"], c["short_um"], strict=True):
                z = by_id[k]
                assert not z["bottom"]
                pkg = z["package"]
                assert v == 2 * (
                    min(pkg["body"]) // 2 + pkg["court"] + pkg.get("tolerance", 0)
                )
        return c
    c = p["capacity"]
    assert (
        c["face"] == "top" and c["edge_um"] == 300 and reply["location"] == "board.top"
    )
    assert w > 600 and h > 600
    total = c["required_um2"]
    assert 0 < c["parts"] <= 128 and total > c["available_um2"] == (w - 600) * (h - 600)
    for dimension, cross in (
        ("min_width_at_current_height_um", h - 600),
        ("min_height_at_current_width_um", w - 600),
    ):
        value = c[dimension] - 600
        assert isinstance(value, int) and (value - 1) * cross < total <= value * cross
    if board is not None:
        assert not board.get("overhang") and not any(
            c["bottom"] for c in board["parts"]
        )
        assert len(board["parts"]) == c["parts"]
        areas = []
        for component in board["parts"]:
            pkg = component["package"]
            a, b = [
                2 * (v // 2 + pkg["court"] + pkg.get("tolerance", 0))
                for v in pkg["body"]
            ]
            areas.append(a * b)
        assert sum(areas) == total
    return c


def transfer():
    # The same IC and passives exercise different netlists without new devices.
    pool = routes.inputs()
    two = deepcopy(pool["tight_filtered_20x18"])
    b = two["brief"]
    stage = b["instances"][-1]
    stage["params"] = {"resistor": "CRCW08051K00FKEA"}
    b["instances"][2]["bind"]["OUT"] = "BUFFERED"
    b["instances"].append(
        dict(stage, id="isolate", bind={"IN": "BUFFERED", "OUT": "AOUT", "GND": "GND"})
    )
    b["electrical"]["ac"] = [
        {"hz": 100, "gain_db": [-0.3, 0]},
        {"hz": 1000, "gain_db": [-0.35, 0]},
        {"hz": 10000, "gain_db": [-5, -1.5]},
    ]
    middle = deepcopy(pool["tight_micro_20x24"])
    middle["brief"]["instances"] = [
        p for p in middle["brief"]["instances"] if p.get("module") != "termination"
    ]
    jobs = {}
    for k, q, sizes in [
        ("isolated", two, ([34, 30], [19, 20], [20, 19], [22, 18])),
        ("transit", middle, ([36, 32], [24, 23], [23, 24], [22, 25])),
    ]:
        for n in (2, 4):
            for w, h in sizes:
                jobs[f"{k}_{n}_{w}x{h}"] = layers.change(q, size_mm=[w, h], layers=n)
    examples = Path(__file__).resolve().parents[1] / "examples/composition"
    assert read(examples / "dense-filter.json") == jobs["isolated_2_19x20"]
    assert read(examples / "dense-node.json") == jobs["transit_4_23x24"]
    return jobs


def dimensions(pkg):
    return [2 * (v // 2 + pkg["court"] + pkg.get("tolerance", 0)) for v in pkg["body"]]


def rectangle(p):
    dx, dy = dimensions(p["package"])
    if p["rot"] % 180:
        dx, dy = dy, dx
    x, y = p["at"]
    return x - dx // 2, y - dy // 2, x + dx // 2, y + dy // 2


def placed(board):
    w, h = board["size"]
    assert not board.get("overhang")
    prior = []
    for part in board["parts"]:
        face = part["bottom"]
        left, t, r, b = rectangle(part)
        assert min(left, t, w - r, h - b) >= 300
        for side, (x, y, a, c) in prior:
            if face == side:
                assert left > a or t > c or x > r or y > b
        prior.append((face, (left, t, r, b)))
    return [
        p
        for p in board["parts"]
        if any("pth_um" in land for land in p["package"]["lands"].values())
    ]


def minimum_inset(p, side, angle, rule, board):
    # Rebuild all pin centres from the local mechanical drawing.
    dx, dy = dimensions(p["package"])
    assert not p["bottom"]
    outward = {"top": (0, -1), "bottom": (0, 1), "left": (-1, 0), "right": (1, 0)}[side]
    nx, ny = outward
    if angle % 180:
        dx, dy = dy, dx
    limit = 300 + (abs(nx) * dx + abs(ny) * dy) // 2
    pkg = p["package"]
    for site in pkg["sites"]:
        x, y = site[3]
        a, b = pkg["lands"][site[4]]["size"]
        for _ in range(angle // 90):
            x, y, a, b = -y, x, b, a
        limit = max(
            limit,
            x * nx
            + y * ny
            + (abs(nx) * a + abs(ny) * b) // 2
            + board["rules"]["edge_um"],
        )
    pitch = board["grid"]
    inset = ((limit + pitch - 1) // pitch) * pitch
    if rule == "mid":
        width, height = board["size"]
        wide = max(4200, min(5400, (width if nx else height) // 8))
        if inset < wide:
            inset = ((inset + wide + 2 * pitch - 1) // (2 * pitch)) * pitch
    return inset


def layout(live):
    rules = live["board"]["rules"]
    edge = rules["edge"]
    board = live["board"]
    w, h = board["size"]
    connectors = placed(board)
    assert set(edge) == {p["id"] for p in connectors}
    assert isinstance(live.get("candidates"), list) and len(live["candidates"]) >= 3
    rows = live["candidates"]
    remaining = 1200000
    for i, step in enumerate((300, 200)):
        a = rows[i]
        assert a["step_um"] == step and a["beam"] == 4 and a["spread"] == bool(i)
        assert a["blocked"] in {p["id"] for p in board["parts"]}
        assert (
            a["tried"] > 0
            and a["error"]
            == f"E_AUTO {a['blocked']} exhausted geometric candidates after {a['tried']} trials"
        )
        remaining -= a["tried"]
        assert a["positions_remaining"] == remaining > 0
    info = rows[2]["edge_search"]
    assert info["selected"] and 0 < info["standard"] < remaining
    options = info["alternatives"]
    assert info["choice"] == len(options) - 1
    assert 1 <= len(options) <= 7
    assert [m["rule"] for m in options] == (
        ["near", "spread", "mid"] + ["adjacent"] * 4
    )[: len(options)]
    for i, m in enumerate(options):
        assert m["beam"] == (2 if m["rule"] == "spread" else 4)
        assert 0 <= m.get("pocket_tried", 0) < m["tried"]
        assert ("blocked" in m) == (i != info["choice"])
    spent = info["standard"] + sum(v["tried"] for v in options)
    remaining -= spent
    for a in rows[2:]:
        assert a["edge_search"] == info and a["placement_tried"] == spent
        assert a["positions_remaining"] == remaining >= 0 and a["step_um"] == 300
        assert not a["perimeter"] and a["beam"] == 2
    use = options[-1]["rule"]
    allocation = {}
    if use == "adjacent":
        assert len(connectors) >= 3
        sets = [max(w, h) - 600, min(w, h) - 600]
        k = info["choice"] - 3
        for p in sorted(
            connectors, key=lambda c: (-dimensions(c["package"])[0], c["id"])
        ):
            width = dimensions(p["package"])[0]
            n = 0 if width <= sets[0] else 1
            assert width <= sets[n]
            sets[n] -= width + 1
            allocation[p["id"]] = (
                ["left", "right"][k // 2]
                if (n == 0) == (h > w)
                else ["top", "bottom"][k % 2]
            )
    else:
        assert not live["source"].get("access", {}).get("no_access")
        all_sides = (
            ["left", "right", "top", "bottom"]
            if w >= h
            else ["top", "bottom", "left", "right"]
        )
        for i, p in enumerate(connectors):
            allocation[p["id"]] = all_sides[i % 4]
    for p in connectors:
        side = allocation[p["id"]]
        angles = (90, 270) if side in ("left", "right") else (0, 180)
        assert edge[p["id"]] == [
            [side, minimum_inset(p, side, r, use, board), r] for r in angles
        ]
        x, y = p["at"]
        measured = {"left": x, "right": w - x, "top": y, "bottom": h - y}
        assert [side, measured[side], p["rot"]] in edge[p["id"]]
    return dict(
        rule=use,
        choice=info["choice"],
        contacts=allocation,
        positions=1200000 - remaining,
        pockets=sum(m.get("pocket_tried", 0) for m in options),
    )


def pilots(root, api, grid, extra, history, earlier):
    # Pilot runs are development history, not extra successes or a speed comparison.
    evidence = {}
    missed = {k: grid[k] for k, v in history.items() if not prepared(v)}
    more = {k: extra[k] for k, v in earlier.items() if not prepared(v)}
    remaining = {k: q for k, q in missed.items() if q["brief"]["size_mm"] == [20, 24]}
    base = root / "pilots"
    explicit = {}
    for k, v in read(base / "lazy-transfer" / "sizes.json").items():
        r = v["reply"]
        if r.get("access", {}).get("missing"):
            explicit[k] = layers.change(
                extra[k], access={"face": "both", "nets": list(r["access"]["reasons"])}
            )
    sets = {
        "pre offset inset middle coupled": missed,
        "banks pockets tail pack": remaining,
        "pack-transfer lazy-transfer coupled-transfer escape-transfer": more,
        "admit-access": explicit,
        "exchange": {k: q for k, q in more.items() if k.endswith("_24x23")},
        "slits": {
            k: more[k]
            for k in ["transit_2_24x23", "transit_4_23x24", "transit_4_24x23"]
        },
    }
    baseline = read(root / "freeze.json")["before"]
    for names, deck in sets.items():
        for name in names.split():
            folder = base / name
            frozen = read(folder / "freeze.json")["frozen"]
            assert frozen["library_json"] == baseline["library_json"]
            scores = layers.sweep(folder, api, {}, jobs=deck)
            raw = read(folder / "sizes.json")
            evidence[name] = dict(
                executable=frozen["executable"],
                result=dict(
                    Counter(
                        x if isinstance(x, str) else ",".join(sorted(x))
                        for x in scores.values()
                    )
                ),
                calls=probe.cli(v["cost"] for v in raw.values()),
            )
    failed = read(base / "escape-transfer" / "sizes.json")
    stalled = {}
    for k, v in failed.items():
        r = v["reply"]
        if "bypass" not in r:
            continue
        link = r["bypass"]
        assert not r.get("written") and not link["ok"]
        assert (
            link["trace_um"] > link["trace_limit_um"]
            and link["center_um"] <= link["radius_um"]
        )
        assert r["next"]["retry_patch"]["diagnostic"]["nets"] == [link["net"]]
        stalled[k] = link
    assert len(stalled) == 2
    return dict(runs=evidence, blocked_links=stalled)


def witnesses(root):
    # Freeze the whole old failure set. The only exclusions from the edit
    # targets are size conflicts declared before the final binary was built.
    cases, edits, misses = {}, {}, {}
    grid = routes.inputs()
    old = read(root / "sizes-before.json")
    prior = read(root / "pilots" / "coupled" / "sizes.json")
    assert set(prior) == {k for k, v in old.items() if not prepared(v)}
    for k, v in prior.items():
        p = parent(grid[k], grid, old, old)
        refusal = "pair" in v["reply"].get("placement", {}) or "capacity" in v[
            "reply"
        ].get("placement", {})
        differences(cases, edits, misses, k, p, grid, refusal)
    more = transfer()
    sources = {}
    for k, q in more.items():
        if k.endswith(("34x30", "36x32")):
            sources[k] = family(q)
            cases[k] = q
            continue
        (p,) = [name for name, base in sources.items() if base == family(q)]
        differences(cases, edits, misses, k, p, more)
    # Area passes here. Retain actual geometric exhaustion as a negative control.
    misses["tight_search"] = (
        "tight_sources_20x18",
        layers.constraints(size_mm=[12, 13]),
        "E_AUTO",
    )
    return cases, edits, misses


def schedule(root):
    cases, edits, misses = witnesses(root)
    return dict(
        inputs={k: patterns.digest(q) for k, q in cases.items()},
        edits={k: dict(parent=p, changes=r) for k, (p, r) in edits.items()},
        refused={
            k: dict(parent=p, changes=r, code=e) for k, (p, r, e) in misses.items()
        },
    )


def altered(design):
    yield "original", design
    rules = design["board"]["rules"]["edge"]
    d = deepcopy(design)
    del d["candidates"]
    yield "deleted", d
    d = deepcopy(design)
    d["board"]["rules"]["edge"][min(rules)][0][1] += 1
    yield "inset", d
    d = deepcopy(design)
    d["candidates"][1]["positions_remaining"] += 1
    yield "prior", d
    for key, delta in [("selected", False), ("choice", 999), ("standard", 0)]:
        d = deepcopy(design)
        for row in d["candidates"][2:]:
            row["edge_search"][key] = delta
        yield key, d
    d = deepcopy(design)
    for row in d["candidates"][2:]:
        row["edge_search"]["alternatives"][-1]["tried"] += 1
    yield "tried", d
    d = deepcopy(design)
    for row in d["candidates"][2:]:
        row["edge_search"]["alternatives"][-1]["beam"] += 1
    yield "beam", d


def guard(root, api, exe=None):
    import hardware_037
    import module_catalog

    plan = read(root / "freeze.json")
    if exe:
        assert api.fingerprint(exe) == plan["frozen"]
        bpe = hardware_037.tokenizer()
        records = {}
    else:
        records = read(root / "evidence-checks.json")
    pristine = 0
    rejected = 0
    expected = set()
    for k in plan["witnesses"]["inputs"]:
        base = read(root / "projects" / k / "package/design.json")
        if "candidates" not in base:
            continue
        for fault, design in altered(base):
            key = f"{k}_{fault}"
            expected.add(key)
            req = dict(
                op="fabrication_review",
                design=design,
                fixture=base["fixture"],
                repair=False,
            )
            if exe:
                if fault == "original":
                    reply, cost = api.measure(exe, req, None, bpe)
                    records[key] = dict(
                        input_sha256=patterns.digest(req), reply=reply, cost=cost
                    )
                else:
                    records[key] = module_catalog.blocked(
                        exe, req, root / "invalid" / key, api, bpe
                    )
            r = records[key]
            assert r["input_sha256"] == patterns.digest(req)
            result = r["reply"]
            if fault == "original":
                assert result["ok"] and not result["production"]
                layout(design)
                pristine += 1
                continue
            assert "edge" in result["error"] or "module binding" in result["error"]
            assert not result.get("written") and not (root / "invalid" / key).exists()
            try:
                layout(design)
            except AssertionError:
                rejected += 1
                continue
            raise AssertionError(key)
    assert records.keys() == expected and pristine > 0 and rejected == 8 * pristine
    if exe:
        assert api.fingerprint(exe) == plan["frozen"]
        save(root / "evidence-checks.json", records)
    return dict(
        original=pristine,
        rejected=rejected,
        cost=probe.cli(r["cost"] for r in records.values()),
    )


def surface(package, src):
    """Check the added straps against both route sets and the final artwork audit."""
    import general_fab_061

    patch = src["cleanup"].get("surface", {})
    bridge = patch.get("bridge", {})
    report = bridge.get("supplement")
    if not report:
        return None
    used = sum(a["stats"]["generated"] for a in report["search"])
    assert used <= report["generation_limit"] == 120000
    assert (
        len(report["bridges"])
        <= report["extra_bridges_limit"]
        == 32 - len(bridge["bridges"])
    )
    assert report["openings_rejected"] <= report["tried"] <= report["limit"] == 32
    if not report["changed"]:
        assert not report["candidate"]["all_within_15"]
        return dict(changed=False, tried=report["tried"])
    assert report["before"] == bridge["after"] and report["before"]["denser_pct"] > 15
    assert report["bridges"][-1]["after"] == report["candidate"]
    expected = report["candidate"]["fill"]
    assert max(expected) <= 1.15 * min(expected)
    final = read(package / "design.json")
    for artifact in (src, final):
        (g,) = [r for r in artifact["routes"] if r["net"] == "GND"]
        for move in report["bridges"]:
            points = move["points"]
            a, z = move["anchors"]
            for k, at in [(a, points[0]), (z, points[-1])]:
                net, index = k.split(":via")
                assert net == "GND" and g["vias"][int(index)]["at"] == at
            for x, y in zip(points, points[1:]):
                assert (x[0] == y[0]) != (x[1] == y[1])
                assert any(
                    seg == [x, y, 4] and g["width_um"].get(str(i)) == move["width_um"]
                    for i, seg in enumerate(g["lines"])
                )
    fab = general_fab_061.audit(package, require_pressure=True)
    assert fab["identity"]["revision"] == read(package / "receipt.json")["revision"]
    values = fab["checks"]["M09"]["paired_copper"]
    assert all(r["relative_to_max_pct"] <= 15 for r in values)
    return dict(
        changed=True,
        generated=used,
        tried=report["tried"],
        added=len(report["bridges"]),
        before=report["before"],
        candidate=report["candidate"],
        final=values,
    )


def edit_work(suite, new, record, cases, edits):
    work = {}
    invalid = 0
    supplements = {}
    for k in cases:
        package = suite / k / "package"
        assert sha(package / "receipt.json") == new[k]["receipt_sha256"]
        src = read(package / "source.json")
        design = read(package / "design.json")
        access = read(package / "review.json")["candidate"]
        assert access["status"] == "geometry_pass"
        assert access["checks"] <= access["budget"] <= 120000
        item = work[k] = dict(
            contacts=access["checks"],
            expanded=src["expanded"],
            added=len(access["added"]),
        )
        assert item["expanded"] <= 350000
        if "candidates" in design:
            assert src["candidates"] == design["candidates"]
            cert = layout(design)
            charges = routes.ledger(src)
            assert charges["positions"] == cert["positions"]
            invalid += routes.controls(src)
            item.update(layout=cert, charges=charges)
        if (
            src["source"]["layers"] == 4
            and (copper := surface(package, src)) is not None
        ):
            supplements[k] = copper
        if k in edits:
            p, _ = edits[k]
            actual = record["edits"][k]
            # A branch commits its ancestry as well as the physical revision.
            direct = read(package / "receipt.json")
            branch = read(suite / k / "edit/cold/receipt.json")
            assert branch["revision"] == actual["revision"]
            assert branch["physical_revision"] == new[k]["reply"]["revision"]
            assert branch["entries"] == direct["entries"]
            item["same_edit_files"] = len(direct["entries"])
            assert actual["restored"] == new[p]["reply"]["revision"]
            delta = actual["impact"]
            assert (
                not delta["bom"] and not delta["nets"] and not delta["routes_unchanged"]
            )
            assert delta["board"]["size_mm"] == dict(
                before=cases[p]["brief"]["size_mm"], after=cases[k]["brief"]["size_mm"]
            )
    return work, invalid, supplements


def check_conflicts(suite, raw, cases, misses):
    checked = {}
    for k, (p, change, code) in misses.items():
        r = read(suite / "refused" / (k + "-direct.json"))["reply"]
        q = trials.patched(cases[p], change)
        assert r["code"] == code == "E_AUTO"
        if k == "tight_search":
            assert (
                0 < r["placement"]["tried"] <= 1200000
                and r["placement"]["attempts"] == 3
            )
            checked[k] = dict(search=r["placement"], location=r["location"])
            continue
        assert r == raw[k]["reply"]
        larger = read(suite / p / "package/design.json")
        proof = conflict(q, r, larger["board"])
        for change_value in ("edge_um", "face", "minimum"):
            altered = deepcopy(r)
            holder = altered["placement"]
            c = holder.get("capacity") or holder["pair"]
            if change_value == "minimum":
                if "pair" in holder:
                    c["short_um"][0] += 1
                else:
                    c["required_um2"] += 1
            else:
                c[change_value] = None
            try:
                conflict(q, altered, larger["board"])
            except AssertionError:
                continue
            raise AssertionError("false conflict")
        checked[k] = dict(parent=p, proof=proof)
    return checked


def summary(root, api):
    plan = read(root / "freeze.json")
    assert __debug__ and plan["edge_space"] and plan["courtyard_limits"]
    assert plan["before"]["library_json"] == plan["frozen"]["library_json"]
    assert plan["before"]["executable"] != plan["frozen"]["executable"]
    assert plan["witnesses"] == schedule(root)
    actual = {}
    inventories = {}
    results = {}
    grids = {
        "existing": (root, routes.inputs()),
        "transfer": (root / "transfer", transfer()),
    }
    for scope, (folder, jobs) in grids.items():
        fp = read(folder / "freeze.json")
        assert all(fp[t] == plan[t] for t in ("before", "frozen"))
        a, b = [
            layers.sweep(folder, api, {}, jobs=jobs, prior=t) for t in (True, False)
        ]
        old, new = [read(folder / name) for name in ("sizes-before.json", "sizes.json")]
        inventories[scope] = routes.inventory(folder, api, jobs, old, new)
        for n in [2, 4]:
            keys = [k for k, q in jobs.items() if q["brief"]["layers"] == n]
            results[scope + "_" + str(n)] = routes.compare(keys, a, b, old, new)
        assert all(b[k] == "PASS" for k in jobs if a[k] == "PASS")
        assert actual.keys().isdisjoint(new)
        actual.update(new)
    history = pilots(
        root,
        api,
        grids["existing"][1],
        grids["transfer"][1],
        read(root / "sizes-before.json"),
        read(root / "transfer/sizes-before.json"),
    )
    suite = root / "projects"
    cases, edits, misses = witnesses(root)
    record = read(suite / "summary.json")
    assert record["frozen"] == plan["frozen"]
    replay = ranges.verify(suite, api, cases, edits, misses)
    assert all(set(c.values()) == {"PASS"} for c in replay["checks"].values())
    work, invalid, supplements = edit_work(suite, actual, record, cases, edits)
    conflicts = check_conflicts(suite, actual, cases, misses)
    return dict(
        before=plan["before"],
        frozen=plan["frozen"],
        layers=results,
        inventory=inventories,
        history=history,
        charges=work,
        conflicts=conflicts,
        supplements=supplements,
        guards=guard(root, api),
        refused_ledger_mutations=invalid,
        cases=len(cases),
        edits=len(edits),
        denied=len(misses),
        checks=sum(len(c) for c in replay["checks"].values()),
        direct_cold_files=replay["cold_files"],
        edit_cold_files=sum(x["files"] + 1 for x in record["edits"].values()),
        mcp=probe.accumulate(x["mcp"] for x in record["edits"].values()),
        cold=probe.cli(x["cold"] for x in record["edits"].values()),
        direct=probe.cli(x["cost"] for x in record["cases"].values()),
        scope="Development only. Every delivered revision in both grids has independent readback. Full cold replay and edit rollback are limited to the named projects.",
    )


def audit(root, api):
    result = summary(root, api)
    assert read(root / "summary.json") == result
    return result


def study(root, api, exe, before, archive):
    """Replay the same public development decks, keeping the failed prototypes fixed."""
    import shutil

    assert __debug__ and not root.exists()
    grids = [(root, routes.inputs()), (root / "transfer", transfer())]
    for folder, jobs in grids:
        save(
            folder / "freeze.json",
            dict(
                edge_space=True,
                courtyard_limits=True,
                before=api.fingerprint(before),
                layer_sizes={k: patterns.digest(q) for k, q in jobs.items()},
            ),
        )
        layers.sweep(folder, api, {}, before, jobs=jobs, prior=True)
    shutil.copytree(archive / "pilots", root / "pilots")
    plan = root / "freeze.json"
    save(plan, dict(read(plan), witnesses=schedule(root)))
    for folder, jobs in grids:
        routes.freeze(folder, api, exe)
        layers.sweep(folder, api, {}, exe, jobs=jobs)
        routes.inventory(
            folder,
            api,
            jobs,
            read(folder / "sizes-before.json"),
            read(folder / "sizes.json"),
            {"before": before, "frozen": exe},
        )
    ranges.execute(root / "projects", api, exe, *witnesses(root), courtyard_limits=True)
    guard(root, api, exe)
    result = summary(root, api)
    save(root / "summary.json", result)
    return result
