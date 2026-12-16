"""Independent CAM and retention check for a family of seeded reroutes."""

from collections import Counter
from copy import deepcopy
import strap_audit_060 as ports
import strap_cam_060 as cam
import strap_adapter_060 as peer
from prune_plane_060 import need, prepare, verify, partition, fit
from clock_feedback_053 import sha, read
import m20_pair_055 as pair
from retention_controls_060 import compare


def structural(query, request, reply, check, keep, ledger):
    ac = reply["access"]
    b = ac["board"]
    need(
        all(
            query[k] == request[k] for k in ("schematic", "board", "fixture", "bypass")
        ),
        "REQUEST",
    )
    need(keep == request["keep"] and all(r in ac["routes"] for r in keep), "RETAINED")
    pending = ledger["pending"]
    need(
        Counter(request["order"]) == Counter(pending)
        and Counter(r["net"] for r in ac["routes"])
        == Counter(query["schematic"]["nets"].keys()),
        "SIGNAL_SET",
    )
    need(
        reply["ok"]
        and not reply["qualified"]
        and not reply["adopted"]
        and ac["ok"]
        and not any(ac[k] for k in ("cam", "measured", "qualified", "missing", "open")),
        "CANDIDATE",
    )
    need(
        b == query["board"]
        and ac["key"] == ledger["board"]
        and ac["contacts"] == ledger["contacts"]
        and ac["fixture"] == query["fixture"],
        "ACCESS",
    )
    search = reply["search"]
    need(
        search["ok"]
        and not search["open"]
        and not search["missed"]
        and set(search["counts"]) == set(pending)
        and sum(search["counts"].values()) == search["expanded"]
        and all(
            type(v) is int and 0 <= v <= b["budget"] for v in search["counts"].values()
        ),
        "SEARCH",
    )
    ports.check_binding(ac, check)
    need(reply["power"] == check["power_paths"], "POWER")
    terms = Counter((k[0], k[1], k[2], k[3]) for k in query["bypass"])
    links = reply["links"]["bypass"]
    need(
        terms
        == Counter((k["from"], k["to"], k["radius_um"], k["limit_um"]) for k in links)
        and all(
            k["upper_um"] <= k["limit_um"] and k["center_um"] <= k["radius_um"]
            for k in links
        ),
        "BYPASS",
    )
    from link_guard_060 import verify

    verify(query, reply)
    return ac


def connector(src, query):
    q = query["schematic"]
    r = ports.classify(q)
    r["contacts"] = list(r["contacts"])
    pinmap, rows = partition(q)
    h = r["header"]
    b = query["board"]
    ps = ports.iface.by_id(b["parts"])
    part = ps[h]
    trace = deepcopy(src["header_design"])
    for i, item in enumerate(trace["mating"][h]):
        item.update(net=rows[h][i], role=part["package"]["sites"][i][2])
    mech = pair.geometry(part, ps, trace, pinmap, b["size"])
    need(mech["nominal_clear"], "NOMINAL_FIT")
    geometry = ports.feature_mapping(query, r)
    return dict(topology=r, mating=geometry, mechanical=mech)


def inspect(src, queryfile, folder, camroot, mutate=False):
    paths = [
        queryfile,
        *[folder / (x + ".json") for x in ("repair_req", "repair_res", "check")],
        *[camroot / (x + ".json") for x in ("cam_request", "cam_output", "replay")],
    ]
    initial = [sha(k) for k in paths]
    query, request, reply, check = map(read, paths[:4])
    keep, ledger = prepare(src, query)
    ac = structural(query, request, reply, check, keep, ledger)
    status = compare(src, query, keep, ledger)
    v = connector(src, query)
    v.update(board=ac["key"], route_sha=fit.digest(ac["routes"]))
    adapter = peer.check(v)
    q = query["schematic"]
    mapping = partition(q)[0]
    files = cam.rb.contents(camroot / "cam")
    cam.bind(camroot, query, reply, files)
    actual = cam.consume(files, ac, query)
    geometry, fill = verify(ac["board"], ac["routes"], ac["contacts"], mapping, [])
    need(
        geometry["layers"] == actual["copper"]["physical_islands"]
        and geometry["connected_clusters"] == actual["copper"]["nets_and_nc"]
        and all(
            abs(value - actual["balance"]["fill"][k]) < 1e-12
            for k, value in fill["fill"].items()
        ),
        "CAM_DISCREPANCY",
    )
    holes = {tuple(v["at"]): v for r in ac["routes"] for v in r["vias"]}
    limits = fit.limits(ac["board"], holes, actual["analytic"])
    _, mask, stencil, *_ = fit.marks(ac)
    probe = fit.dft(ac, mask, stencil, holes)
    rejected = cam.controls(files, ac, query) if mutate else {}
    need(
        initial == [sha(k) for k in paths]
        and files == cam.rb.contents(camroot / "cam"),
        "CHANGED",
    )
    holds = []
    if any(x < -1e-6 for x in limits.values()):
        holds.append("FAB_WINDOW")
    if actual["open_slits"]:
        holds.append("SAME_NET_REVIEW")
    if fill["cavities"]:
        holds.append("CAVITY")
    if any(x["relative_pct"] > 15 for x in fill["pairs"]):
        holds.append("BALANCE")
    if any(x["margin_um"] < 0 for x in probe.values()):
        holds.append("PROBE")
    return dict(
        inputs={k.name: h for k, h in zip(paths, initial, strict=True)},
        manifest_sha256=cam.rb.sha(files["manifest.json"]),
        cam_files=cam.rb.digests(files),
        **v,
        adapter=adapter,
        reverse=request["reverse"],
        order=request["order"],
        search=reply["search"],
        pending_before=ledger["pending"],
        pruned=ledger["pruned"],
        retained_routes=ledger["routes_sha256"],
        retention=status,
        connectivity=geometry,
        nominal=actual,
        limits_um=limits,
        probe=probe,
        open_review=holds,
        rejected=rejected,
        installation="UNKNOWN",
        thermal="NOT_REEVALUATED",
        production=False,
        qualified=False,
        measured=False,
    )
