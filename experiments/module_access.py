"""Probe requirements in composable projects, through the existing project and edit APIs."""

from copy import deepcopy
from hashlib import sha256
import math

from common_024 import enc, read, save, sha
import module_layers as layers
import module_probe as probe
import module_ranges as ranges
import module_routes as routes
import module_supply as supply
import module_trials as trials

SIGNALS = {
    "ladder": "IN MID OUT",
    "filtered": "AIN FILT AOUT",
    "gain": "FB BUFFER OUT",
    "three": "IN NODE LINK OUT",
    "direct": "TX RX",
    "micro": "A B DIR",
    "mixed": "PULSE SENSE",
}


def change(**fields):
    return [dict(op="constrain", access=fields)]


def inputs():
    bank = ranges.inputs()[0] | supply.inputs()[0]
    bank["mixed"] = routes.inputs()["tight_y_direct_io_36x28"]
    cases = {k: bank[k] for k in SIGNALS}
    cases["dual"] = read("examples/composition/passive.json")
    edits = {}

    def edit(k, parent, changes):
        assert k not in cases
        edits[k] = (parent, changes)
        cases[k] = trials.patched(cases[parent], changes)

    tap = read("examples/composition/signal-access.json")
    b = tap["brief"]
    # Add a parallel load, its connector and a new measurement specification together.
    edit(
        "tap",
        "ladder",
        [dict(op="add", instance=i) for i in b["instances"][-2:]]
        + [dict(op="constrain", electrical=b["electrical"], size_mm=b["size_mm"])],
    )
    cases["pole"] = trials.patched(
        cases["three"],
        [
            dict(
                op="add",
                instance=dict(
                    id="sense", module="probe", requires="=1.0.0", bind=dict(P="LINK")
                ),
            )
        ],
    )
    names = dict(
        SIGNALS,
        dual="AIN BIN AOUT BOUT",
        pole="NODE",
        buffer="FILT",
        tap="IN MID OUT SLOW",
    )
    for key, nameset in names.items():
        base = "filtered" if key == "buffer" else key
        both = key + "_both"
        edit(both, base, change(face="both", nets=nameset.split()))
        for face in ("top", "bottom"):
            sel = key + "_" + face
            edit(sel, both, change(face=face))
            if key in ("ladder", "filtered", "mixed"):
                spec = cases[sel]["brief"]
                width, height = [round(x * 1000) for x in spec["size_mm"]]
                w, h = min(30000, 2 * round(width / 6)), min(30000, height)
                layer = 1 if face == "top" else spec["layers"]
                edit(
                    sel + "_jaw",
                    sel,
                    change(no_access=[[layer, [w // 2, height // 2], [w, h]]]),
                )
    assert cases["tap_bottom"] == tap
    edit("retained", "pole_bottom", change(nets=[]))
    invalid = {
        "unknown": change(nets=["NONEXISTENT"]),
        "twice": change(nets=["MID", "MID"]),
        "face": change(face="inner"),
        "odd": change(no_access=[[1, [5000, 3000], [101, 100]]]),
        "oversized": change(no_access=[[1, [5000, 3000], [32000, 100]]]),
        "fixture": change(edge_um=0),
        "covered": change(
            no_access=[
                [1, [10000, 14000], [20000, 28000]],
                [1, [30000, 14000], [20000, 28000]],
            ]
        ),
    }
    misses = {
        k: ("ladder_top", steps, "E_MODULE_ACCESS") for k, steps in invalid.items()
    }
    misses["inner"] = (
        "mixed_bottom",
        change(no_access=[[2, [1000, 2000], [300, 200]]]),
        "E_MODULE_ACCESS",
    )
    return cases, edits, misses


def parents(cases):
    return {k: q for k, q in cases.items() if "access" not in q["brief"]}


def baseline(folder, api, base, exe=None):
    if exe:
        save(
            folder / "freeze.json",
            dict(
                frozen=api.fingerprint(exe),
                layer_sizes={k: sha256(enc(q)).hexdigest() for k, q in base.items()},
            ),
        )
    return layers.sweep(folder, api, {}, exe, jobs=base)


def pilot_jobs(cases):
    matrix = {
        k + "_" + face: cases[k + "_" + face]
        for k in SIGNALS
        for face in ("both", "top", "bottom")
    }
    retry = {
        k: q
        for k, q in matrix.items()
        if k.startswith("direct_")
        or k in ("filtered_top", "three_top", "three_bottom", "gain_bottom")
    }
    reserve = {k: q for k, q in retry.items() if k.startswith("direct_")}
    reserve.update(
        {
            k: q
            for k, q in cases.items()
            if k.startswith("filtered_") and k.endswith("_jaw")
        }
    )
    return {"signal": matrix, "pierce": retry, "relief": reserve}


def history(folder, cases, library):
    # The three early executable snapshots were exploratory runs. A new study
    # need not have these local binaries. Never mix them into the final grid.
    data = read(folder / "history.json")
    jobs = pilot_jobs(cases)
    assert set(data) == set(jobs)
    result = {}
    for version, reqs in jobs.items():
        series = data[version]
        assert series["frozen"]["library_json"] == library
        outcomes = series["rows"]
        assert set(reqs) == set(outcomes)
        failed = {}
        for k, q in reqs.items():
            row = outcomes[k]
            reply = row["reply"]
            assert row["input_sha256"] == sha256(enc(q)).hexdigest()
            assert reply["independent_review"] == "UNKNOWN"
            if reply["written"]:
                proof = row["independent"]
                assert (
                    proof["revision"] == reply["revision"]
                    and reply["receipt_sha256"] == row["receipt_sha256"]
                )
                assert len(proof["checks"]) == 6 and all(
                    v["status"] == "PASS" for v in proof["checks"].values()
                )
            else:
                assert (
                    reply["failure"] == "access_or_geometry" and not reply["artifacts"]
                )
                failed[k] = reply["access"]["reasons"]
        result[version] = dict(
            count=len(reqs), passed=len(reqs) - len(failed), failures=failed
        )
    assert set(result["signal"]["failures"]) == set(jobs["pierce"])
    assert set(result["pierce"]["failures"]) == {
        k for k in jobs["relief"] if k.startswith("direct_")
    }
    assert set(result["relief"]["failures"]) == {
        k for k in jobs["relief"] if k.endswith("_jaw")
    }
    return result


def on_trace(at, layer, lines):
    x, y = at
    for (a, b), (c, d), side in lines:
        if (
            side == layer
            and (x - a) * (x - c) <= 0
            and (y - b) * (y - d) <= 0
            and (x - a) * (d - b) == (y - b) * (c - a)
        ):
            return True
    return False


def copper(src, c):
    # Account for each extra plated hole independently of the solver's counters.
    old = {r["net"]: r for r in src["routes"]}
    new = {r["net"]: r for r in c["routes"]}
    face_count = len(src["board"]["copper"])
    assert old.keys() == new.keys()
    extra = {p["net"]: p for p in c["added"]}
    assert len(extra) == len(c["added"])
    across = {k for k, p in extra.items() if "entry" in p}
    via = c.get("via_search", dict(checks=0, trials=[]))
    assert via["checks"] == sum(r["checks"] for r in via["trials"]) <= c["checks"]
    assert {r["net"] for r in via["trials"] if r["attached"]} == across
    for k, o in old.items():
        n = new[k]
        idx = len(o["lines"])
        assert n["lines"][:idx] == o["lines"]
        if k not in across:
            assert n["vias"] == o["vias"]
            continue
        a = extra[k]
        e = a["entry"]
        assert n["vias"][:-1] == o["vias"]
        v = n["vias"][-1]
        assert (
            v["drill"] == "through"
            and [v["tool"], v["finished"], v["land"]] == src["board"]["through_um"]
        )
        assert (v["first"], v["last"]) == (1, face_count)
        assert {e["layer"], a["layer"]} == {1, face_count}
        assert e["via"] == v["at"] == a["from"]
        assert on_trace(e["at"], e["layer"], o["lines"])
        lines = []
        if e["at"] != e["via"]:
            lines.append([e["at"], e["via"], e["layer"]])
        lines.append([e["via"], a["at"], a["layer"]])
        assert n["lines"][idx:] == lines and n["probe"] == [a["at"], a["layer"]]
        assert sum(round(math.dist(x, y)) for x, y, _ in lines) == a["added_um"] <= 8000
    return sorted(across)


def study(root, api, exe, before):
    cases, edits, misses = inputs()
    old = root / "original"
    assert not (root / "projects").exists()
    assert all(
        v == "PASS"
        for v in baseline(
            old, api, parents(cases), before if not old.exists() else None
        ).values()
    )
    assert read(old / "freeze.json")["frozen"] == api.fingerprint(before)
    plan = dict(
        signal_access=True, frozen=api.fingerprint(exe), before=api.fingerprint(before)
    )
    if (root / "history.json").is_file():
        plan["pilot_sha256"] = sha(root / "history.json")
    save(root / "freeze.json", plan)
    ranges.execute(
        root / "projects", api, exe, cases, edits, misses, signal_access=True
    )
    blocked(root, api, cases, exe)
    price(root / "projects", api, cases, exe, before)
    report = summary(root, api)
    save(root / "summary.json", report)
    return report


def inspect(q, src, d, c, access):
    import carrier_window_061 as window

    b = q["brief"]
    field = b["access"]
    assert field == src["source"]["access"] == d["source"]["access"]
    fixture = dict(window.access_policy(d), drill_pressure=window.PRESSURE)
    assert fixture == src["fixture"] == d["fixture"] == c["fixture"]
    names = set(field.get("nets", [])) | set(d["source"]["composition"]["ir"]["test"])
    assert (
        sorted(names) == d.get("required_access", []) == src.get("required_access", [])
    )
    assert d["routes"] == c["routes"] and c["base_key"] == src["key"]
    assert d["board"] == c["board"] == dict(src["board"], probes=d["board"]["probes"])
    assert d["contacts"] == c["contacts"] and c["status"] == "geometry_pass"
    assert sorted(r["net"] for r in c["contacts"]) == sorted(
        c["nets"]
    ) and names <= set(c["nets"])
    side = field.get("face", "both")
    n = b["layers"]
    for p in c["contacts"]:
        assert p["layer"] in {"top": [1], "bottom": [n], "both": [1, n]}[side]
        for layer, xy, size in field.get("no_access", []):
            if layer == p["layer"]:
                dx, dy = [
                    max(0, abs(a - x) - w // 2)
                    for a, x, w in zip(p["at"], xy, size, strict=True)
                ]
                assert (
                    dx * dx + dy * dy
                    >= (fixture["keepout_radius_um"] + fixture["position_um"]) ** 2
                )
    extra = copper(src, c)
    info = dict(
        status=c["status"],
        face=side,
        targets=len(c["nets"]),
        contacts=len(c["contacts"]),
        exclusions=len(fixture["no_access"]),
    )
    if extra:
        info.update(added_vias=len(extra))
    retry = src.get("access_recovery")
    cost = dict(expanded=src["expanded"])
    if "candidates" in src:
        cost = routes.ledger(src)
    assert cost["expanded"] <= 350000
    spent = 0
    if retry:
        info.update(repositioned=True)
        assert d["base_key"] == src["key"] and retry["adopted"]
        assert (
            retry["prior_contact_budget"] == 120000
            and retry["next_checks"] == c["checks"]
        )
        assert retry["next_board"] == src["key"] != retry["prior_board"]
        assert retry["total_expanded"] == cost["expanded"]
        old = [
            row
            for row in src["candidates"]
            if row["positions_remaining"] >= retry["positions_remaining"]
        ]
        assert old[-1]["positions_remaining"] == retry["positions_remaining"]
        assert sum(row.get("expanded", 0) for row in old) == retry["prior_expanded"]
        assert retry["missing"] and retry["escape_um"]
        assert set(retry["escape_um"].values()) == {
            src["board"]["through_um"][-1] + 2 * src["board"]["gap"]
        }
        spent = retry["prior_checks"]
    assert 0 <= c["checks"] <= c["budget"] == 120000 - spent
    assert access == info
    return dict(info, via_nets=extra, checks=spent + c["checks"], earlier=spent, **cost)


def strip(cases):
    # Leave a real 4 mm span across the middle of the panel.
    parent = "ladder_top"
    q = cases[parent]
    width, height = [round(z * 1000) for z in q["brief"]["size_mm"]]
    w = (width - 4000) // 2
    changes = change(
        no_access=[[1, [x, height // 2], [w, height]] for x in (w // 2, width - w // 2)]
    )
    return parent, changes


def blocked(root, api, cases, exe=None):
    import hardware_037

    frozen = read(root / "freeze.json")["frozen"]
    name, changes = strip(cases)
    p = root / "projects" / name
    target = root / "strip"
    q = trials.patched(cases[name], changes)
    step = {"from": read(p / "package/receipt.json")["revision"], "changes": changes}
    if exe:
        assert frozen == api.fingerprint(exe)
        bpe = hardware_037.tokenizer()
        save(target / "input.json", q)
        r, cost = api.measure(exe, q, target / "package", bpe)
        full, detailed = api.measure(exe, dict(q, detail=True), None, bpe)
        replay, locate = api.measure(exe, q | r["next"]["retry_patch"], None, bpe)
        save(
            target / "build.json",
            dict(
                frozen=frozen,
                reply=r,
                cost=cost,
                detail=detailed,
                replay=replay,
                locate=locate,
            ),
        )
        save(target / "blocked.json", full)
    data = read(target / "build.json")
    r = data["reply"]
    assert not (target / "package").exists() and not r["written"] and not r["artifacts"]
    assert (
        r["failure"] == "access_or_geometry"
        and not r["open"]
        and r["independent_review"] == "UNKNOWN"
    )
    assert 0 < r["access"]["checks"] <= r["access"]["budget"] == 120000
    assert r["next"]["retry_patch"]["diagnostic"] == dict(
        view="ports", nets=sorted(r["access"]["reasons"])
    )
    full = read(target / "blocked.json")
    assert full["design"]["ok"] and not full["review"]["candidate"]["ok"]
    trials._reject_preview(
        p, step, target / "session.json", frozen, api, exe, target=target
    )
    session = read(target / "session.json")
    diag = session["audit"]["diagnostic"]
    assert data["replay"]["diagnostic"] == diag and not data["replay"]["written"]
    for net, pads in diag["pads_um_layer"].items():
        assert set(pads) == set(full["design"]["schematic"]["nets"][net])
    return dict(
        access=r["access"],
        pads=diag["pads_um_layer"],
        mcp=session["mcp"],
        extra=api.pipe_cost(session["extra"]),
        build=data["cost"],
        detail=data["detail"],
        lookup=data["locate"],
    )


def price(folder, api, cases, exe=None, before=None):
    targets = {k: k + "_bottom" for k in parents(cases)}
    ranges.compare_cost(folder, api, cases, targets, "access", exe, before)
    data = read(folder / "cost.json")
    assert read(folder.parent / "freeze.json")["before"] == data["before"]
    idx = {"before": (0, 5), "after": (1, 4), "bottom": (2, 3)}
    return {
        label: probe.cli(
            row["cost"] for i in phases for row in data["blocks"][i]["cases"].values()
        )
        for label, phases in idx.items()
    }


def branch_check(folder):
    # Closed form for the loaded divider with a second RC leg off its midpoint.
    from itertools import product

    result = read(folder / "tap/package/source.json")["source"]["transfer"]
    corners = result["corners"]
    assert corners["vertices"] == 64
    axes = {axis["id"]: axis for axis in corners["axes"]}
    assert set(axes) == {"C1", "branch_C1", "R1", "R2", "R3", "branch_R1"}

    def h(freq, signs):
        v = {
            name: a["nominal"] * (1 + sign * a["tolerance"])
            for (name, a), sign in zip(axes.items(), signs, strict=True)
        }
        z = 1 / (1 / v["R3"] + 1 / 100000)
        y = 1j * math.tau * freq
        path = v["R2"] + z
        branch = y * v["branch_C1"] / (1 + v["branch_R1"] * y * v["branch_C1"])
        return z / path / (1 + (50 + v["R1"]) * (1 / path + y * v["C1"] + branch))

    def levels(signs):
        return [h(0, signs).real] + [
            20 * math.log10(abs(h(row["hz"], signs))) for row in result["ac"]
        ]

    actual = levels((0,) * 6)
    expected = [result["dc_v"]] + [r["gain_db"] for r in result["ac"]]
    assert all(abs(a - b) < 1e-9 for a, b in zip(actual, expected, strict=True))
    runs = [levels(s) for s in product((-1, 1), repeat=6)]
    spans = [[min(v), max(v)] for v in zip(*runs, strict=True)]
    for x, y in zip(spans, [corners["dc_v"]] + corners["gain_db"], strict=True):
        assert all(abs(a - b) < 1e-9 for a, b in zip(x, y, strict=True))
    return dict(
        nominal=actual,
        vertices=len(runs),
        ranges=spans,
        rating_conflicts=result["rating_conflicts"],
    )


def challenge(q, src, d, c, access):
    def reject(fn):
        args = deepcopy((q, src, d, c, access))
        fn(*args)
        try:
            inspect(*args)
        except AssertionError:
            return
        raise AssertionError("altered access evidence accepted")

    choices = [
        lambda q, s, d, c, a: d["fixture"].update(face="elsewhere"),
        lambda q, s, d, c, a: s["source"]["access"].update(
            no_access=[[3, [0, 0], [1, 1]]]
        ),
        lambda q, s, d, c, a: d.update(required_access=["FORGED"]),
        lambda q, s, d, c, a: c.update(checks=c["budget"] + 1),
        lambda q, s, d, c, a: c["contacts"][0].update(layer=0),
        lambda q, s, d, c, a: a.update(contacts=a["contacts"] + 1),
    ]
    if "access_recovery" in src:
        for field in (
            "positions_remaining",
            "prior_expanded",
            "prior_checks",
            "total_expanded",
        ):
            choices.append(
                lambda q, s, d, c, a, k=field: s["access_recovery"].update({k: -1})
            )
    for i, row in enumerate(c["added"]):
        if "entry" not in row:
            continue
        choices.extend(
            [
                lambda q, s, d, c, a, m=i: c["added"][m]["entry"].update(via=[-1, -1]),
                lambda q, s, d, c, a, m=i: c["added"][m]["entry"].update(at=[-1, -1]),
                lambda q, s, d, c, a, m=i: c["added"][m].update(added_um=0),
            ]
        )
    for fn in choices:
        reject(fn)
    return len(choices)


def readings(folder, cases, edits, api):
    work = {}
    mutations = 0
    by_step = {name: [] for name in ("preview", "confirm", "restore")}
    for k, (parent, changes) in edits.items():
        base = folder / k
        log = read(base / "edit/session.json")
        for stage, i in zip(by_step, (1, 2, 4), strict=True):
            by_step[stage].append(log["transport"][i])
        if "access" not in cases[k]["brief"]:
            assert not log["preview"].get("layout_reused")
            continue
        src, d, review, index = [
            read(base / "package" / (file + ".json"))
            for file in ("source", "design", "review", "receipt")
        ]
        old = folder / parent / "package"
        prior = read(old / "source.json")
        expected = read(old / "receipt.json").get("test_access")
        for stage in ("opened", "restored"):
            assert log[stage].get("access") == expected
        report = index["test_access"]
        for stage in ("preview", "committed", "cold"):
            assert log[stage]["access"] == report
        assert read(base / "build.json")["reply"]["access"] == report
        args = cases[k], src, d, review["candidate"], report
        sample = inspect(*args)
        mutations += challenge(*args)
        preview = log["preview"]
        impact = preview["impact"]
        assert not impact["bom"] and not impact["nets"]
        hit = preview.get("layout_reused", False)
        assert hit == log["committed"].get("layout_reused", False)
        assert not log["cold"].get("layout_reused")
        if hit:
            assert all(
                prior[field] == src[field]
                for field in ("key", "board", "routes", "expanded")
            )
        edge_change = prior["board"]["rules"]["edge"] != src["board"]["rules"]["edge"]
        assert not hit or (not edge_change and "access_recovery" not in src)
        sample.update(
            layout_reused=hit,
            edge_change=edge_change,
            cam_changed=any(
                z.startswith("cam/") for z in impact["artifacts"]["changed"]
            ),
            routes_changed=not impact["routes_unchanged"],
        )
        work[k] = sample
    assert work["retained"]["targets"] == 2
    assert set(read(folder / "retained/package/design.json")["required_access"]) == {
        "LINK"
    }
    return dict(
        work=work,
        rejected_mutations=mutations,
        stages={k: api.pipe_cost(v) for k, v in by_step.items()},
        totals={
            key: sum(row.get(key, 0) for row in work.values())
            for key in (
                "layout_reused",
                "repositioned",
                "added_vias",
                "edge_change",
                "cam_changed",
                "routes_changed",
                "contacts",
                "checks",
                "earlier",
            )
        },
    )


def summary(root, api):
    cases, edits, misses = inputs()
    suite = root / "projects"
    plan = read(root / "freeze.json")
    record = read(suite / "summary.json")
    assert __debug__ and plan["signal_access"] and plan["frozen"] == record["frozen"]
    assert plan["before"] == read(root / "original/freeze.json")["frozen"]
    assert plan["before"]["library_json"] == plan["frozen"]["library_json"]
    archived = None
    if "pilot_sha256" in plan:
        assert sha(root / "history.json") == plan["pilot_sha256"]
        archived = history(root, cases, plan["frozen"]["library_json"])
    orig = baseline(root / "original", api, parents(cases))
    old = read(root / "original/sizes.json")
    for k, state in orig.items():
        assert state == "PASS"
        assert sha(suite / k / "package/receipt.json") == old[k]["receipt_sha256"]
    replay = ranges.verify(suite, api, cases, edits, misses)
    assert all(
        len(v) == 6 and set(v.values()) == {"PASS"} for v in replay["checks"].values()
    )
    return dict(
        frozen=plan["frozen"],
        before=plan["before"],
        unchanged=len(orig),
        history=archived,
        cases=len(cases),
        edits=len(edits),
        denied=len(misses),
        checks=sum(len(v) for v in replay["checks"].values()),
        direct_cold_files=replay["cold_files"],
        edit_cold_files=sum(v["files"] + 1 for v in record["edits"].values()),
        strip=blocked(root, api, cases),
        branch=branch_check(suite),
        comparison=price(suite, api, cases),
        mcp=probe.accumulate(v["mcp"] for v in record["edits"].values()),
        direct=probe.cli(v["cost"] for v in record["cases"].values()),
        detail=probe.cli(v["detail"] for v in read(suite / "cold.json").values()),
        cold=probe.cli(v["cold"] for v in record["edits"].values()),
        independent_s={
            k: sum(v["independent_s"] for v in record[k].values())
            for k in ("cases", "edits")
        },
        **readings(suite, cases, edits, api),
        scope="Development. Contact and CAM geometry only. Board function, probe force, actual assembly and rating conflicts require separate evidence.",
    )


def audit(root, api):
    report = summary(root, api)
    assert report == read(root / "summary.json")
    return report
