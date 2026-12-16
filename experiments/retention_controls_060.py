"""Audit exact retained route primitives and exercise fail-closed pruning."""

from collections import Counter
from copy import deepcopy
from math import dist
from prune_plane_060 import (
    need,
    prepare,
    prune_net,
    widths,
    verify,
    partition,
    fit,
)


def compare(src, query, retained, report):
    old = {v["net"]: v for v in src["routes"]}
    new = {v["net"]: v for v in retained}
    altered = {v["net"]: v for v in report["pruned"]}
    need(
        len(new) == len(retained)
        and set(new) == set(report["unchanged"]) | set(altered),
        "NET_RETAIN",
    )
    details = {}
    for key, now in new.items():
        oldrun = old[key]
        prev = widths(src["board"], oldrun)
        current = widths(query["board"], now)
        if key not in altered:
            need(now == oldrun, "UNSTABLE")

        def table(run, ws):
            return Counter(
                (tuple(p), tuple(z), layer, w)
                for (p, z, layer), w in zip(run["lines"], ws, strict=True)
            )

        before = table(oldrun, prev)
        after = table(now, current)
        drop = altered.get(key, dict(line_indices=[], via_indices=[]))
        deleted = Counter(
            (
                tuple(oldrun["lines"][i][0]),
                tuple(oldrun["lines"][i][1]),
                oldrun["lines"][i][2],
                prev[i],
            )
            for i in drop["line_indices"]
        )
        need(before == after + deleted, "STROKE_OR_WIDTH")
        need(
            [v for i, v in enumerate(oldrun["vias"]) if i not in drop["via_indices"]]
            == now["vias"],
            "BARRELS",
        )
        need(oldrun["probe"] == now["probe"], "PROBE")
        details[key] = dict(
            retained_lines=len(now["lines"]),
            retained_vias=len(now["vias"]),
            length_um=sum(dist(a, z) for a, z, _ in now["lines"]),
            exact=now == oldrun,
        )

    def cost(routes):
        return dict(
            nets=len(routes),
            lines=sum(len(x["lines"]) for x in routes),
            vias=sum(len(x["vias"]) for x in routes),
            length_um=sum(dist(a, z) for row in routes for a, z, _ in row["lines"]),
        )

    def ratio(original, partial):
        pre = cost(original)
        post = cost(partial)
        return dict(
            before=pre,
            after=post,
            retained={k: post[k] / v for k, v in pre.items() if v},
        )

    sources = set(src["board"]["probes"])
    return dict(
        individual=details,
        all_routes=ratio(src["routes"], retained),
        power=ratio(
            [v for k, v in old.items() if k in sources],
            [v for k, v in new.items() if k in sources],
        ),
    )


def rejected(src, query, retained, report):
    items = {}

    def reject(title, func, code):
        try:
            func()
        except ValueError as ex:
            need(str(ex).startswith(code), "CONTROL_" + title + " " + str(ex))
            items[title] = str(ex)
        else:
            raise AssertionError(title)

    links = partition(query["schematic"])[0]
    for section in report["pruned"]:
        name = section["net"]
        gone = set(section["retired"])
        row = next(x for x in src["routes"] if x["net"] == name)
        cut = section["line_indices"][0]
        via = row["vias"][section["via_indices"][0]]

        def clone_edit(edit):
            source = deepcopy(src)
            test = next(x for x in source["routes"] if x["net"] == name)
            edit(test)
            return prune_net(source, name, gone)

        for level in (1, 4):

            def put_probe(t):
                t["probe"] = [via["at"], level]

            reject(
                f"{name}/shared_probe_L{level}",
                lambda: clone_edit(put_probe),
                "E_PRUNE_SHARED_ANCHOR",
            )

        def touch_surface(t):
            a, z, layer = t["lines"][cut]
            mid = [(u + v) // 2 for u, v in zip(a, z, strict=True)]
            pad = next(k for k, v in links.items() if v == name)
            xy = list(fit.marks(src)[0][pad][4])
            for p, q in ((mid, [mid[0], xy[1]]), ([mid[0], xy[1]], xy)):
                if p != q:
                    t["lines"].append([p, q, layer])

        reject(
            name + "/touch_other_pad_mid_segment",
            lambda: clone_edit(touch_surface),
            "E_PRUNE_SHARED_ANCHOR",
        )

        def bridge(t):
            anchor = next(h for h in t["vias"] if h != via)
            x, y = via["at"]
            u, v = anchor["at"]
            for p, q in (([x, y], [x, v]), ([x, v], [u, v])):
                if p != q:
                    t["lines"].append([p, q, 4])
            t["probe"] = [anchor["at"], 1]

        reject(
            name + "/shared_bottom_bridge",
            lambda: clone_edit(bridge),
            "E_PRUNE_SHARED_ANCHOR",
        )

        def edit_run(change):
            r = deepcopy(retained)
            change(next(x for x in r if x["net"] == name))
            compare(src, query, r, report)

        reject(
            name + "/reintroduced_via",
            lambda: edit_run(lambda r: r["vias"].append(via)),
            "E_PRUNE_BARRELS",
        )
        reject(
            name + "/reintroduced_line",
            lambda: edit_run(lambda r: r["lines"].append(row["lines"][cut])),
            "E_PRUNE_STROKE_OR_WIDTH",
        )
        reject(
            name + "/stale_width_index",
            lambda: edit_run(lambda r: r.update(width_um=row["width_um"])),
            "E_PRUNE_WIDTH_INDEX",
        )
        reject(
            name + "/lost_probe",
            lambda: edit_run(lambda r: r.update(probe=None)),
            "E_PRUNE_PROBE",
        )

        def island():
            # The deleted top trace is now isolated from both the absent pad and via.
            arr = deepcopy(retained)
            next(x for x in arr if x["net"] == name)["lines"].append(row["lines"][cut])
            return verify(
                query["board"], arr, src["contacts"], links, report["pending"]
            )

        reject(name + "/floating_fragment", island, "E_STRAP_ROUTE_OWNER")
    dropped = deepcopy(query)
    dropped["board"]["rules"]["power"]["paths"][0]["terminals"].pop()
    reject(
        "incomplete_rail_targets",
        lambda: prepare(src, dropped),
        "E_PRUNE_NONLOCAL_EDIT",
    )
    altered = deepcopy(query)
    altered["board"]["gap"] -= 1
    reject("relaxed_rule", lambda: prepare(src, altered), "E_PRUNE_NONLOCAL_EDIT")
    altered = deepcopy(query)
    altered["fixture"]["position_um"] -= 1
    reject("relaxed_probe_position", lambda: prepare(src, altered), "E_PRUNE_PARENT")
    return items
