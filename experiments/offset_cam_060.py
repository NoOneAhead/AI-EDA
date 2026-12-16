"""Independent L1-only variant readback. No thermal, DC or production approval."""

import json
from math import dist
from common_024 import read, save, sha, run, enc
from pathlib import Path
from copy import deepcopy
import fit_fab_057 as fit
import strap_cam_060 as cam
import wet_guard_058 as wet
from link_guard_060 import path_upper, CLOCK_LIMIT_UM
from prune_plane_060 import verify as verify_islands

# Scope of this particular L1-only derivative. Applications may further
# restrict it; never authorize a signal or an undeclared power net.
RAILS = frozenset(("VIN", "VCC", "GND"))


def need(ok, msg):
    if not ok:
        raise ValueError("E_OFFSET " + msg)


def same(x, y):
    return json.dumps(x, sort_keys=True, allow_nan=False) == json.dumps(
        y, sort_keys=True, allow_nan=False
    )


def paths(ac, basis):
    pads, _, _, nets, _, _ = fit.marks(ac)
    traces = {r["net"]: r for r in ac["routes"]}
    links = {}
    near = {tuple(row) for row in ac["board"]["rules"]["near"]}
    for x, y, radius, ceiling in basis["bypass"]:
        need(
            nets[x]
            and nets[x] == nets[y]
            and (x, y, radius) in near
            and x not in links,
            "bypass binding",
        )
        p, q = pads[x][4], pads[y][4]
        graph = fit.graph(traces[nets[x]])
        cost, trace = fit.shortest(graph, p, q)
        need(
            cost and 0 < dist(p, q) <= radius and cost <= ceiling, "bypass length " + x
        )
        links[x] = dict(
            to=y,
            net=nets[x],
            center_um=dist(p, q),
            length_upper_um=cost,
            length_um=sum(dist(i, j) for i, j in zip(trace, trace[1:])),
            limit_um=ceiling,
            path=trace,
        )
    oscillators = [
        p
        for p in ac["board"]["parts"]
        if [site[1:3] for site in p["package"]["sites"]]
        == [["X1", "passive"], ["X2", "passive"]]
    ]
    (crystal,) = oscillators
    clock = {}
    for net in crystal["bind"].values():
        r = traces[net]
        need(
            not r["vias"] and all(lay == 1 for _, _, lay in r["lines"]),
            "clock on inner layer or via",
        )
        clock[net] = sum(path_upper(u, v) for u, v, _ in r["lines"])
        need(0 < clock[net] <= CLOCK_LIMIT_UM, "clock length")
    need(len(clock) == 2 and links, "links")
    return dict(bypass=links, clock_um=clock)


def stencil_gap(ac):
    _, mask, prints, _, _, _ = fit.marks(ac)
    labels = [(k, cam.rb.geometry(w)) for k, windows in prints.items() for w in windows]
    gap, x, y = min(
        (s.distance(z), n, m) for j, (n, s) in enumerate(labels) for m, z in labels[:j]
    )
    return dict(
        paste_min_um=gap,
        pair=[x, y],
        mask_overhang_um=min(
            (min(mask[k][i] - mark[i] for i in (2, 3)) / 2)
            for k, v in prints.items()
            for mark in v
        ),
    )


def inspect(original, basis, review, baseline, item):
    actual = read(item / "cam_output.json")
    replay = read(item / "replay.json")
    ac = actual["candidate"]
    need(same(review, read(item / "cam_request.json")), "CAM request changed")
    need(
        ac["key"] == original["key"]
        and ac["board"] == original["board"]
        and same(ac["routes"], review["design"]["routes"])
        and same(ac["fixture"], original["fixture"])
        and same(ac["contacts"], original["contacts"]),
        "candidate changed",
    )
    files = cam.rb.contents(item / "cam")
    need(set(files) == set(baseline), "manifest changed")
    changed = sorted(n for n in files if files[n] != baseline[n])
    need(
        changed == ["L1.gbr", "manifest.json"], "unexpected CAM changes " + str(changed)
    )
    for r, status in [(actual, "review_export"), (replay, "exact")]:
        need(
            r["ok"] is True
            and all(r[k] is False for k in ("production", "qualified", "measured"))
            and r["board"] == ac["key"]
            and same(r["candidate"], ac)
            and same(r["assembly"], actual["assembly"])
            and not r["holds"]
            and r["power"]["status"] == "not_supplied",
            "review scope",
        )
        need(
            same(
                r["artifact"],
                dict(
                    status=status,
                    differences=[],
                    files=len(files),
                    first=None,
                    mismatch_count=0,
                    manifest_sha256=cam.rb.sha(files["manifest.json"]),
                ),
            ),
            "manifest mismatch",
        )
    g = cam.consume(files, ac, basis)
    mapping = cam.partition(basis["schematic"])[0]
    physical, fill = verify_islands(
        ac["board"], ac["routes"], ac["contacts"], mapping, []
    )
    need(
        physical["layers"] == g["copper"]["physical_islands"]
        and physical["connected_clusters"] == g["copper"]["nets_and_nc"]
        and all(
            abs(v - g["balance"]["fill"][k]) < 1e-12 for k, v in fill["fill"].items()
        ),
        "CAM vs design",
    )
    holes = {tuple(v["at"]): v for r in ac["routes"] for v in r["vias"]}
    limits = fit.limits(ac["board"], holes, g["analytic"])
    _, mask, paste, _, _, _ = fit.marks(ac)
    probes = fit.dft(ac, mask, paste, holes)
    holds = []
    for name, failed in [
        ("FAB_WINDOW", any(v < -1e-6 for v in limits.values())),
        ("SAME_NET_REVIEW", bool(g["open_slits"])),
        ("CAVITY", bool(fill["cavities"])),
        ("BALANCE", any(v["relative_pct"] > 15 for v in fill["pairs"])),
        ("PROBE", any(v["margin_um"] < 0 for v in probes.values())),
    ]:
        if failed:
            holds.append(name)
    old = paths(original, basis)
    new = paths(ac, basis)
    exposure = wet.exposed(original, ac["routes"])
    return dict(
        holds=holds,
        changed_cam=changed,
        assembly=actual["assembly"],
        route_sha256=fit.digest(ac["routes"]),
        manifest_sha256=cam.rb.sha(files["manifest.json"]),
        board=ac["key"],
        files=cam.rb.digests(files),
        nominal=g,
        limits_um=limits,
        physical=physical,
        probe=probes,
        stencil=stencil_gap(ac),
        bypass_changes={
            n: dict(before=x, after=new["bypass"][n])
            for n, x in old["bypass"].items()
            if new["bypass"][n] != x
        },
        links=new,
        mask_window_delta=exposure,
        zero_window_uplift=all(
            x["delta_mask_union_um2"] < 1e-5 for x in exposure.values()
        ),
        process_scope="CAM and access only; retained paste dimensions do not establish solder quality, assembly artwork, production or thermal signoff.",
        qualified=False,
        measured=False,
        production=False,
    )


def row(result):
    g = result["nominal"]
    m = g["analytic"]
    return dict(
        parts=g["inventory"],
        apertures=g["stencil"]["apertures"],
        vias=g["plated_barrels"],
        min_probe_um=min(v["margin_um"] for v in result["probe"].values()),
        max_balance_pct=max(v["relative_pct"] for v in g["balance"]["pairs"]),
        cavities=len(g["balance"]["cavities"]),
        slits=len(g["open_slits"]),
        min_stencil_um=result["stencil"]["paste_min_um"],
        min_copper_um=m["min_copper_clear_um"],
        mask_bridge_um=m["mask_bridge_um"],
        mask_foreign_um=m["mask_foreign_clear_um"],
        bypass_changes={
            k: [v["before"]["length_upper_um"], v["after"]["length_upper_um"]]
            for k, v in result["bypass_changes"].items()
        },
        holds=result["holds"],
        additional_exposure_pct={
            k: v["extra_percent_of_land"]
            for k, v in result["mask_window_delta"].items()
        },
        route=result["route_sha256"],
        manifest=result["manifest_sha256"],
    )


def unchanged(run):
    widths = run.get("width_um", {})
    need(
        all(
            str(int(k)) == k
            and 0 <= int(k) < len(run["lines"])
            and type(v) is int
            and v > 0
            for k, v in widths.items()
        ),
        "width index",
    )
    inner = [
        (line, widths.get(str(i)))
        for i, line in enumerate(run["lines"])
        if line[2] != 1
    ]
    return {k: v for k, v in run.items() if k not in ("lines", "width_um")}, inner


def proposal(old, basis, request, permitted=RAILS):
    need(
        request.get("op") == "rail_audit"
        and same(request["board"], old["board"])
        and same(old["board"], basis["board"]),
        "board or operation",
    )
    need(
        same(request.get("detail"), True)
        and type(request.get("conditions")) is dict
        and set(request) == {"op", "board", "routes", "conditions", "detail"},
        "analyze geometry only",
    )
    allowed = set(permitted)
    powers = {v["net"] for v in old["board"]["rules"]["power"]["paths"]}
    need(allowed <= RAILS and allowed <= powers, "power domains")
    need(
        len(request["routes"]) == len(old["routes"]) == len(basis["schematic"]["nets"]),
        "net count",
    )
    changes = []
    for before, now in zip(old["routes"], request["routes"], strict=True):
        if same(before, now):
            continue
        need(before["net"] in allowed, "unrelated net")
        need(same(unchanged(now), unchanged(before)), "net via probe or inner copper")
        changes.append(before["net"])
    need(bool(changes), "empty edit")
    design = dict(
        ok=True,
        board=request["board"],
        routes=request["routes"],
        schematic=basis["schematic"],
    )
    return dict(
        op="fabrication_review",
        design=design,
        fixture=old["fixture"],
        repair=False,
        detail=True,
    ), changes


def origin(pkg, branch):
    receipts = read(pkg / "receipt.json")
    need(
        all(
            sha(pkg / f) == receipts["entries"][f]
            for f in ("source.json", "design.json")
        ),
        "parent digest",
    )
    base = read(pkg / "design.json")
    files = cam.rb.contents((branch if branch is not None else pkg) / "cam")
    if branch is None:
        need(
            all(
                cam.rb.sha(data) == receipts["entries"]["cam/" + name]
                for name, data in files.items()
            ),
            "origin CAM digest",
        )
        return base, base, files, receipts["projection"]["schematic_sha256"], None
    evidence = read(branch / "cam_detail.json")
    original = read(branch / "repair_res.json")["access"]
    basis = read(branch / "query.json")
    first = read(branch / "cam_output.json")
    need(
        all(
            sha(branch / k) == evidence["inputs"][k]
            for k in (
                "query.json",
                "repair_res.json",
                "cam_output.json",
                "cam_request.json",
                "replay.json",
            )
        ),
        "branch inputs",
    )
    need(
        evidence["manifest_sha256"] == cam.rb.sha(files["manifest.json"])
        and evidence["board"] == original["key"]
        and evidence["route_sha"] == fit.digest(original["routes"]),
        "branch geometry",
    )
    need(
        same(first["candidate"], original)
        and same(basis["bypass"], base["bypass"])
        and same(basis["fixture"], base["fixture"])
        and same(basis["fixture"], original["fixture"]),
        "branch lineage",
    )
    return (
        original,
        basis,
        files,
        first["assembly"]["schematic_sha256"],
        sha(branch / "cam_detail.json"),
    )


def details(answer, old, basis, schematic_sha):
    ac = answer["candidate"]
    expected = dict(
        binding="exact",
        body_offsets=[],
        parts=len(old["board"]["parts"]),
        nc=len(basis["schematic"]["nc"]),
        nets=len(basis["schematic"]["nets"]),
        terminals=sum(len(x["package"]["sites"]) for x in old["board"]["parts"]),
        schematic_sha256=schematic_sha,
    )
    need(same(answer["assembly"], expected), "assembly binding")
    need(
        same(
            answer["access"],
            {"added": 0, "before": [], "missing": [], "status": "geometry_pass"},
        ),
        "access status",
    )
    need(
        ac["key"] == ac["base_key"] == old["key"]
        and ac["status"] == "geometry_pass"
        and ac["ok"] is True
        and ac["measured"] is ac["qualified"] is False
        and all(ac[k] == [] for k in ("added", "before_missing", "missing", "open"))
        and ac["blocked"] == {}
        and ac["verification"] == {"link": None, "ok": True, "open": []}
        and all(
            type(ac[k]) is int and ac[k] == 0 for k in ("checks", "cold_rejections")
        ),
        "retained access",
    )
    need(
        ac["nets"]
        == sorted(old["board"]["probes"])
        == sorted(c["net"] for c in ac["contacts"]),
        "missing probe",
    )


def review(pkg, branch, request, out, engine, *, execute=None, permitted=RAILS):
    """Given one real rail_audit query, export with repair disabled or reread its
    original artifacts. Caller binds the query to the analyzed thermal case.
    Parent or branch must already have passed source and baseline review."""
    pkg = Path(pkg)
    branch = Path(branch) if branch is not None else None
    out = Path(out)
    old, basis, files, spec, branch_digest = origin(pkg, branch)
    request_cam, changes = proposal(old, basis, request, permitted)
    need(
        type(engine) is str
        and len(engine) == 64
        and all(k in "0123456789abcdef" for k in engine),
        "engine",
    )
    envelope = dict(
        engine=engine,
        receipt_sha256=sha(pkg / "receipt.json"),
        branch_sha256=branch_digest,
        base_board=old["key"],
        base_route_sha256=fit.digest(old["routes"]),
        base_manifest_sha256=cam.rb.sha(files["manifest.json"]),
        request_sha256=fit.digest(request),
        changed_nets=sorted(changes),
        permitted=sorted(permitted),
    )
    if execute is not None:
        need(
            engine == sha(execute) and (not out.exists() or not any(out.iterdir())),
            "executable or destination",
        )
        save(out / "cam_request.json", request_cam)
        answer = run(request_cam, out / "cam", strict=False, exe=execute)
        save(out / "cam_output.json", answer)
        need(answer.get("ok") is True, "export rejected")
        actual = {
            p.name: p.read_text(encoding="utf8")
            for p in (out / "cam").iterdir()
            if p.is_file()
        }
        replay = run(dict(request_cam, files=actual), strict=False, exe=execute)
        save(out / "replay.json", replay)
        need(engine == sha(execute), "changed executable")
        save(
            out / "lineage.json",
            dict(
                envelope,
                **{
                    k: sha(out / k)
                    for k in ("cam_request.json", "cam_output.json", "replay.json")
                },
            ),
        )
    for k in ("cam_request.json", "cam_output.json", "replay.json"):
        envelope[k] = sha(out / k)
    need(same(read(out / "lineage.json"), envelope), "stale envelope")
    for k in ("cam_output.json", "replay.json"):
        details(read(out / k), old, basis, spec)
    report = inspect(old, basis, request_cam, files, out)
    need(
        report["route_sha256"] == fit.digest(request["routes"])
        and fit.digest(request) == envelope["request_sha256"],
        "route drift",
    )
    return json.loads(enc(dict(lineage=envelope, **report)))


def controls(pkg, branch, request, out):
    """Test mutations independently of receipts and row hashes."""
    pkg = Path(pkg)
    branch = Path(branch) if branch is not None else None
    out = Path(out)
    old, basis, baseline, spec, _ = origin(pkg, branch)
    answer = read(out / "cam_output.json")
    ac = answer["candidate"]
    query, _ = proposal(old, basis, request)
    files = cam.rb.contents(out / "cam")
    need(same(query, read(out / "cam_request.json")), "control setup")
    rejected = {}

    def fails(name, run, code):
        try:
            run()
        except ValueError as err:
            need(
                code in str(err), "unexpected rejection " + name + " " + str(err)[:130]
            )
            rejected[name] = code
            return
        raise ValueError("E_OFFSET undetected " + name)

    def route(name, predicate, edit, code):
        sample = deepcopy(request)
        target = next(v for v in sample["routes"] if predicate(v))
        edit(target)
        fails(name, lambda: proposal(old, basis, sample), code)

    route(
        "unrelated",
        lambda r: r["net"] not in RAILS and r["lines"],
        lambda r: r["lines"].pop(),
        "unrelated net",
    )
    route(
        "retained_rail",
        lambda r: r["net"] not in RAILS and r["net"] in old["board"]["probes"],
        lambda r: r.update(probe=None),
        "unrelated net",
    )
    route(
        "shifted_via",
        lambda r: r["net"] in RAILS and r["vias"],
        lambda r: r["vias"][0]["at"].__setitem__(0, r["vias"][0]["at"][0] + 1),
        "via probe",
    )
    route(
        "missing_contact",
        lambda r: r["net"] in RAILS and r.get("probe"),
        lambda r: r.update(probe=None),
        "via probe",
    )
    route(
        "inner_layer",
        lambda r: r["net"] in RAILS and r["lines"],
        lambda r: r["lines"].append([[1, 1], [2, 2], 2]),
        "inner copper",
    )
    route(
        "stale_width",
        lambda r: r["net"] in RAILS and r.get("width_um"),
        lambda r: r["width_um"].update({str(len(r["lines"])): 800}),
        "width index",
    )
    fails(
        "no_change",
        lambda: proposal(old, basis, dict(request, routes=old["routes"])),
        "empty edit",
    )
    fails(
        "repair",
        lambda: proposal(old, basis, dict(request, repair=True)),
        "geometry only",
    )
    fails(
        "wrong_schematic",
        lambda: details(answer, old, basis, "0" * 64),
        "assembly binding",
    )
    fails(
        "ignore_missing",
        lambda: details(
            dict(answer, access=dict(answer["access"], missing=["x"])), old, basis, spec
        ),
        "access status",
    )
    fails(
        "short_limit",
        lambda: paths(ac, dict(basis, bypass=[[*v[:3], 1] for v in basis["bypass"]])),
        "bypass length",
    )
    # L1 from the previous board still has a legitimate component count and nets.
    # Retally the CAM manifest to ensure geometric matching rejects the swap.
    modified = dict(files, **{"L1.gbr": baseline["L1.gbr"]})
    modified["manifest.json"] = enc(cam.rb.digests(modified))
    fails("stale_top_copper", lambda: cam.consume(modified, ac, basis), "E_COPPER_ART")
    return rejected
