"""Independent contact-by-contact separator and route checks. Rebuild connectivity by BFS."""

from collections import defaultdict

if __package__:
    from .bank import need
else:
    from bank import need


def ordering(audit):
    groups = audit["supply_groups"]["pairs"]
    refs = audit["source"]["controller"]["pin_feed_range_v"]
    result = []
    for group, (pin, _) in groups.items():
        rule = refs.get(group, [0])[0]
        if not isinstance(rule, str):
            continue
        lower = [
            p[0]
            for name, p in groups.items()
            if name == rule
            or (name.startswith(rule + "_") and name[len(rule) + 1 :].isdigit())
        ]
        need(
            lower and pin not in lower and len(lower) == len(set(lower)),
            "bad reference",
        )
        result.append((pin, lower))
    need(len(result) == 1, "require a single ordered rail")
    return result[0]


def verify(g, observed, sources, higher, lower):
    n = g["nodes"]
    ids = g["ports"]
    need(
        len(sources) > 1
        and len(set(sources + [higher] + lower)) == len(sources) + 1 + len(lower),
        "port bindings",
    )
    need(
        len(set(ids.values())) == len(ids) and all(0 <= v < n for v in ids.values()),
        "aliased ports",
    )
    stop = ids[higher]
    adj = defaultdict(list)
    touched = set()
    for a, b, y in g["conductance_s"]:
        need(y > 0 and a != b and 0 <= a < n and 0 <= b < n, "bad half edge")
        if a == stop or b == stop:
            touched.add(a + b - stop)
        else:
            adj[a].append(b)
            adj[b].append(a)
    comp = {}
    counts = defaultdict(int)
    for root in sorted(touched):
        if root in comp:
            continue
        comp[root] = root
        todo = [root]
        while todo:
            cur = todo.pop()
            counts[root] += 1
            for k in adj[cur]:
                if k not in comp:
                    todo.append(k)
                    comp[k] = root
    need(len(comp) == n - 1, "already disconnected")
    down = {comp[ids[p]] for p in lower}
    chosen = {port: comp[ids[port]] not in down for port in sources}
    contacts = observed["contacts"]
    need(
        len(contacts) == len(sources)
        and {x["source"] for x in contacts} == set(sources),
        "source contact coverage",
    )
    for row in contacts:
        source = row["source"]
        need(row["proved"] is chosen[source], "false contact claim")
        if not chosen[source]:
            continue
        expected = {
            "higher": higher,
            "lower": sorted(lower),
            "node": stop,
            "nodes": n,
            "upstream_nodes": counts[comp[ids[source]]],
            "downstream_nodes": sum(counts[x] for x in down),
            "downstream_components": len(down),
            "downstream_neighbors": sum(comp[x] in down for x in touched),
            "lower_bound_uv": 0.0,
        }
        need(all(row[k] == v for k, v in expected.items()), "modified cut proof")
    need(observed["proved"] is all(chosen.values()), "misstated intersection")
    return chosen


def replay(audit, t, row, answer, margin):
    higher, lower = ordering(audit)
    [net] = [key for key, pins in t["schematic"]["nets"].items() if higher in pins]
    contacts = t["power_banks"][net]["ports"]["output"]
    cuts = row["final"]["cuts"]
    need(
        {x["pitch_um"] for x in cuts} == {400, 500}
        and all(x["net"] == net for x in cuts),
        "different proof grids",
    )
    [c] = [x for x in cuts if x["pitch_um"] == answer["pitch_um"]]
    evidence = verify(answer["conductors"][net], c, contacts, higher, lower)
    need(
        all(evidence.values()) == all(x["cut"] for x in margin),
        "contact vs collective separator",
    )
    return evidence
