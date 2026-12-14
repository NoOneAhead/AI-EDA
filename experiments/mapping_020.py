"""Separate the effect of package spreading from copper feedback; map grid gradients."""

from cluster_020 import BASE, MODES
from common_020 import OLD, OUT, read, save, solve


def mapping(k):
    folder = OUT / "cluster" / k
    f = OLD / "cluster" / k / "system.board"
    t = read(folder / "tree.json")
    r = solve(dict(t, op="tree", detail=True))
    parts = {}
    for item in t["stages"] + t["loads"]:
        w = r["items"][item["id"]]["loss_w"]
        if "share" in item:
            site, frac = item["share"]
            parts[site] = parts.get(site, 0) + frac * w
            w *= 1 - frac
        site = item.get("site", item["id"])
        parts[site] = parts.get(site, 0) + w
    assert abs(sum(parts.values()) - r["metrics"]["input_w"]) < 1e-8
    a = solve(dict(BASE, watts=parts, one_way=True, deposits=False), f)
    p = read(folder / "peak.json")
    d = {tuple(key): v for key, v, _, _ in p["field"]}
    xs, ys = [sorted({z[i] for z in d}) for i in [0, 1]]
    peak = [0.0, None, None]
    for x, y, l in d:
        ix, iy = xs.index(x), ys.index(y)
        for u, v in [(xs[ix - 1], y), (x, ys[iy - 1])]:
            if u > x or v > y:
                continue
            grad = abs(d[x, y, l] - d[u, v, l]) * 1000 / (x - u + y - v)
            if grad > peak[0]:
                peak = [grad, [x, y, l], [u, v, l]]
    result = dict(gradient_k_mm=peak, nominal_pads=a, modes={})
    for mode in MODES:
        state = read(folder / (mode + ".json"))
        result["modes"][mode] = dict(
            rails={
                i: {k: v[k] for k in ["input_a", "terminal_v", "local_w"]}
                for i, v in state["tree"]["items"].items()
                if v["kind"] != "load"
            },
            worst=min(
                (v["terminal_v"], i)
                for i, v in state["tree"]["items"].items()
                if v["kind"] == "load"
            ),
            heat_w=state["metrics"]["heat_w"],
        )
    print(k, a["metrics"]["max_c"], peak)
    save(folder / "mapping.json", result)


if __name__ == "__main__":
    for board in "ABCDE":
        mapping(board)
