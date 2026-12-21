"""Fixed-stock USB checks. No board solver, certification or physical tests."""

from math import dist, floor, isclose

from usb_repair_046 import path
from usb_review_046 import check, plane_projection

TOPOLOGY = "bus_ldo_io"


def anti(board, policy, *, foreign):
    tool, _, land = board["through_um"]
    extra = 2 * policy["etch"] if foreign else 0
    return max(land + 2 * (board["gap"] + extra), tool + 2 * policy["hole_gap"])


def transition_pitch(board, policy, original):
    # Conservative isolated web between signal antipads. No such inference for merged openings.
    minimum = max(
        original,
        anti(board, policy, foreign=True)
        + 4 * policy["etch"]
        + max(board["gap"], policy["min_line"]),
    )
    return minimum + minimum % 2


def binding(d, s, book, root, sha, policy, base):
    from carrier_window_061 import declaration
    from process_window_052 import project_drill

    e, b = s["electrical"], d["board"]
    bridges = [
        i
        for i in book["interfaces"].values()
        if i.get("topology") == TOPOLOGY and i["mpn"] in d["schematic"]["bom"].values()
    ]
    keys = ("laminate", "stock_provenance", "drill_design")
    if (
        not bridges
        and not any(k in s for k in (*keys, "stock"))
        and not e.get("topology")
    ):
        return None
    check(
        len(bridges) == 1
        and e["bridge"] == bridges[0]["mpn"]
        and e.get("topology") == TOPOLOGY
        and e.get("book_sha256") == sha
        and s["mode"] == "usb_uart"
        and "cooling" not in s
        and s.get("plane")
        and not book["parts"][e["bridge"]].get("ep"),
        "USB stock bridge",
    )
    profile = declaration(d, s, root)
    check(
        profile
        and s.get("stock") == {k: s[k] for k in keys}
        and b["process"] == "ML23"
        and b["through_um"] == project_drill(profile["stock"], s)
        and s["drill_design"]["edge_loss_um"] == 15
        and b["rules"]["edge_um"] == 400,
        "USB stock or drilled geometry",
    )
    pitch = transition_pitch(b, policy, base["launch"]["via_pitch_um"])
    search = s["usb_repair"]
    winner = search["history"][-1]
    check(
        winner["link_ok"] is True
        and winner["key"] == s["key"]
        and winner["via_pitch_um"]
        == search["selected"].get("via_pitch_um", pitch)
        == pitch
        and all(winner[k] == a for k, a in search["selected"].items())
        and search["selected"]["min_margin_ohm"] >= 1
        and search["selected"]["trace_reserve_um"] >= 6
        and not ({"thermal", "ep_corners"} & search["selected"].keys()),
        "USB stock selection",
    )
    return dict(**profile, via_pitch_um=pitch)


def planes(q, policy, projection, *, surface=False):
    b = q["board"]
    check(
        len(b["copper"]) == 4
        and b["planes"] == {"2": b["ground"], "3": b["ground"]}
        and b["coupled"][0]["reference"] == 2
        and b["coupled"][0]["transitions"] == (0 if surface else 2)
        and all(
            not any(k in land for k in ("chamfer_um", "vip_um", "pth_um"))
            for p in b["parts"]
            for land in p["package"]["lands"].values()
        ),
        "USB two ordinary adjacent ground planes",
    )
    tool, bore, land = b["through_um"]
    target = anti(b, policy, foreign=True)
    centers = set()
    for r in q["routes"]:
        for v in r["vias"]:
            at = tuple(v["at"])
            check(
                at not in centers
                and v["drill"] == "through"
                and (v["first"], v["last"]) == (1, 4)
                and [v["tool"], v["finished"], v["land"]] == b["through_um"]
                and v["plate"] * 2 == tool - bore
                and v["anti"] == anti(b, policy, foreign=r["net"] != b["ground"])
                and not any(
                    v.get(k) for k in ("nfp", "vip", "capped", "filled", "backdrill")
                ),
                "USB through hole or antipad",
            )
            centers.add(at)
    # All non-ground antipads and unplated mounts are identical on both planes.
    # Every data centre is inside the actual inset, not just the legacy 300 um projection.
    breakdown = {}
    for net in b["coupled"][0]["nets"]:
        (r,) = [r for r in q["routes"] if r["net"] == net]
        check(
            all(
                b["rules"]["edge_um"] + b["line"] / 2
                <= x
                <= size - b["rules"]["edge_um"] - b["line"] / 2
                for a, z, _ in r["lines"]
                for xy in (a, z)
                for x, size in zip(xy, b["size"], strict=True)
            ),
            "USB data outside ground outline",
        )
        full = projection[net]
        own = plane_projection(dict(b, mounts=[], npth=[]), [r], r)["antipad_um"]
        check(
            full["no_adjacent_ground_um"] == full["segments_at_edge_um"] == 0
            and full["antipad_um"] >= own - 1e-7
            and ((own == full["antipad_um"] == 0 and not r["vias"]
                  and all(k == 1 for _,_,k in r["lines"])) if surface else own > 0),
            "USB reference projection",
        )
        breakdown[net] = dict(
            self_antipad_um=own, additional_void_um=max(0.0, full["antipad_um"] - own)
        )
    return dict(
        through_count=len(centers),
        antipad_um=target,
        radial_gap_um=(target - land) / 2,
        gap_after_double_etch_um=(target - land) / 2 - 2 * policy["etch"],
        projection=breakdown,
        verified_interior=None,
        scope="Trace and stub centres over design apertures. Aperture unions, own launch voids included. Plane continuity, actual return and etch not certified.",
    )


def side(board, routes, pair, pins, view, policy):
    """Rebuild inactive input stubs and common return positions from the actual routed trees."""
    net_vias, stubs = [], []
    for net, label in zip(pair["nets"], ("dp", "dm"), strict=True):
        rail = view["pair"][label]
        start, dest, tvs = [pins[rail[k]] for k in ("source", "destination", "tvs")]
        check(start[2] == dest[2] == tvs[2] == 1, "USB surface endpoints")
        r = routes[net]
        trunk = path(r, start, dest, tvs)
        core = {node for edge in trunk for node in edge}
        vias = {tuple(v["at"]): v for v in r["vias"]}
        net_vias.append([vias[a[:2]] for a, z in trunk if a[2] != z[2]])
        if rail["inactive"] is None:
            check(pair["transitions"] == pair["max_stub_um"] == 0 and not vias
                  and tvs in core and all(a[2] == z[2] == 1 for a,z in trunk), "on-path surface clamp")
            stubs.append({rail["tvs"]: (0, tvs[:2], tvs[:2])})
            continue
        free = pins[rail["inactive"]]
        check(free[2] == 1, "USB inactive endpoint")
        stub = 0
        fork = free
        for a, z in path(r, free, dest, tvs):
            if a in core:
                break
            check(a[2] == z[2], "extra USB tap via")
            stub += floor(dist(a, z) + 0.5)
            fork = z
        # A reversed orientation can put the idle receptacle contact on the
        # active path. Zero is valid precisely for an on-path copper vertex.
        check(fork in core and (stub == 0) == (free in core)
              and 0 <= stub <= pair["max_stub_um"], "USB tap length")
        stubs.append(
            {
                rail["inactive"]: (stub, free[:2], fork[:2]),
                rail["tvs"]: (0, tvs[:2], tvs[:2]),
            }
        )
    changes, necks = [], []
    for p, n in zip(*net_vias, strict=True):

        def separation(g):
            return max(dist(v["at"], g["at"]) for v in (p, n))

        nearest = min(routes[board["ground"]]["vias"], key=separation, default=None)
        check(nearest and separation(nearest) <= pair["stitch"], "USB missing return")
        nominal = dist(p["at"], n["at"]) - (p["anti"] + n["anti"]) / 2
        pressure = nominal - 4 * policy["etch"]
        margins = dict(
            ML23=pressure - policy["min_line"],
            factory_5mil=pressure - 127,
            conservative=pressure - max(150, board["gap"]),
        )
        check(min(margins.values()) >= 0, f"USB paired ground neck {margins}")
        necks.append(dict(nominal_um=nominal, pressure_um=pressure, margins_um=margins))
        changes.append(
            dict(
                p_um=p["at"],
                n_um=n["at"],
                return_um=nearest["at"],
                max_distance_um=separation(nearest),
                antipads_um=[p["anti"], n["anti"]],
                barrel_um=sum(board["dielectric"]) + sum(board["copper"]),
                span=[1, 4],
            )
        )
    check(len(changes) == pair["transitions"] and len(changes) in (0, 2), "USB launch count")
    view["paired_ground_neck"] = dict(
        transitions=necks,
        scope="Centre-to-centre paired neck only. Other apertures and overall plane integrity require CAM.",
    )
    return changes, stubs


def audit_side(item, evidence, ground):
    changes, stubs = evidence
    check(
        item["reference_net"] == ground
        and not item["intervening_planes"]
        and not item["stub_returns"],
        "USB stored returns",
    )
    for actual, ref in zip(item["transitions"], changes, strict=True):
        check(
            isclose(
                actual["max_distance_um"],
                ref["max_distance_um"],
                rel_tol=0,
                abs_tol=1e-8,
            )
            and dict(actual, max_distance_um=ref["max_distance_um"]) == ref,
            "USB transition witness",
        )
    for actual, ref, length in zip(item["stubs"], stubs, item["stub_um"], strict=True):
        table = {
            row["pin"]: (row["length_um"], tuple(row["at_um"]), tuple(row["tap_um"]))
            for row in actual
        }
        check(
            len(actual) == len(ref)
            and table == ref
            and all(row["layer"] == 1 for row in actual)
            and sum(x[0] for x in ref.values()) == length,
            "USB stub witness",
        )
    for corner in item["corners"]:
        full = corner["full_trunk"]
        refs = {row["signal_layer"]: row for row in full["references"]}
        check(
            corner["ok"]
            and not corner["failures"]
            and full["ok"]
            and not full["failures"]
            and len(full["references"]) == (2 if changes else 1)
            and refs
            == {
                i: dict(signal_layer=i, reference_layer=j, kind="plane")
                for i, j in ([(1, 2), (4, 3)] if changes else [(1, 2)])
            },
            "USB trunk reference witness",
        )


def mesh(link, selected, rows):
    """Recompute the archived two-grid delta gate without running a field solver."""
    a, b = rows
    state = selected["mesh"]
    count = 0
    delta = relative = residual = 0.0
    spare = float("inf")
    check(
        selected["source"] is True
        and selected["ok"] is True
        and all(r["ok"] and r["link"]["ok"] and not r["qualified"] for r in rows),
        "USB failed screen",
    )
    for x, y, q in zip(
        a["link"]["pairs"][0]["corners"],
        b["link"]["pairs"][0]["corners"],
        b["link"]["conditions"]["corners"],
        strict=True,
    ):
        coarse = x["full_trunk"]["sections"]
        fine = y["full_trunk"]["sections"]
        step = min(t["mesh_um"] for t in coarse) / 2
        check(
            1 <= step <= 50 and isclose(q["mesh_um"], step, abs_tol=1e-10),
            "USB finer mesh",
        )
        for u, v in zip(coarse, fine, strict=True):
            check(
                not u["section"].get("mesh_um")
                and v["section"].get("mesh_um") == q["mesh_um"]
                and 0 < v["mesh_um"] <= u["mesh_um"] / 2 + 1e-10
                and all(
                    u[k] == v[k]
                    for k in ("layer", "reference_layer", "pitch_um", "length_um")
                ),
                "USB comparison geometry",
            )
            z = v["diff_ohm"]
            err = abs(z - u["diff_ohm"])
            residual = max(residual, u["field_residual_inf"], v["field_residual_inf"])
            delta = max(delta, err)
            relative = max(relative, err / z)
            spare = min(spare, min(z - link["min_ohm"], link["max_ohm"] - z) - err)
            count += 1
    metrics = dict(
        margin_after_delta_ohm=spare,
        max_delta_ohm=delta,
        max_relative=relative,
        residual_inf=residual,
    )
    check(
        state["refined_link_ok"] is True
        and count == state["sections"] > 0
        and spare >= 1
        and relative <= state["relative_limit"] == 0.01
        and residual <= state["residual_limit"] == 1e-9
        and all(
            isclose(state[k], v, rel_tol=1e-10, abs_tol=1e-13)
            for k, v in metrics.items()
        ),
        "USB mesh gate",
    )
    return metrics
