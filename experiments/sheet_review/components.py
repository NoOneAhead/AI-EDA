"""Independent point and strip graph. Attach arbitrary port resistance matrices."""

from collections import defaultdict
from math import dist, pi
from itertools import pairwise
import numpy as np
import shapely as sh
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import splu
from .plane import need
from supply_layout_056 import pose


def model(src, net):
    b = src["board"]
    traces, points = defaultdict(list), defaultdict(set)
    [run] = [r for r in src["routes"] if r["net"] == net]
    terminals = {}
    arcs = []
    for p in b["parts"]:
        coords = pose(p, *p["at"], p["rot"])["pads"]
        for pin, n in p["bind"].items():
            if n == net:
                name = p["id"] + "." + pin
                x, y = coords[name][:2]
                terminals[name] = (1, x, y)
                points[1].add((x, y))
    for v in run["vias"]:
        need(v["drill"] == "through" and not v["vip"] and not v["nfp"], "barrel")
        x, y = v["at"]
        for layer in range(1, len(b["copper"]) + 1):
            points[layer].add((x, y))
            if layer == len(b["copper"]):
                break
            first, second = b["copper"][layer - 1 : layer + 1]
            depth = b["dielectric"][layer - 1] + first + int((second - first) / 2)
            area = pi * (v["tool"] ** 2 - v["finished"] ** 2) / 4
            arcs.append(((layer, x, y), (layer + 1, x, y), depth / area))
    default = b["rules"]["width_um"].get(net, b["line"])
    for j, (a, z, layer) in enumerate(run["lines"]):
        size = run.get("width_um", {}).get(str(j), default)
        traces[layer].append((sh.LineString([a, z]), size))
    for layer, paths in traces.items():
        merged = sh.node(sh.MultiLineString([g for g, w in paths]))
        for segment in merged.geoms:
            for a, z in pairwise(segment.coords):
                wire = sh.LineString([a, z])
                breaks = {p for p in points[layer] if wire.covers(sh.Point(p))}
                width = max(w for g, w in paths if g.covers(wire))
                for p, q in pairwise(sorted(breaks | {a, z})):
                    need(
                        all((v * 2).is_integer() for v in map(float, (*p, *q))),
                        "half grid",
                    )
                    arcs.append(
                        (
                            (layer, *p),
                            (layer, *q),
                            dist(p, q) / width / b["copper"][layer - 1],
                        )
                    )
    return terminals, arcs


def passive(z, n):
    z = np.asarray(z)
    need(z.shape == (n, n) and n >= 1 and np.isfinite(z).all(), "port impedance shape")
    need(np.max(np.abs(z - z.T)) <= 1e-11 * np.max(np.abs(z)), "reciprocity")
    need(np.linalg.eigvalsh(sym(z))[0] > 0, "passivity")
    return sym(z)


def terminal_matrix(src, net, celsius, layers):
    """Z relative to the lexicographically first pin. Strip lengths in microns."""
    ports, arcs = model(src, net)
    nodes = {
        p: i for i, p in enumerate(sorted({p for a, z, r in arcs for p in [a, z]}))
    }
    need(set(ports.values()) <= nodes.keys(), "trace-port alignment")
    n = len(nodes)
    mat = np.zeros((n, n))
    for a, z, r in arcs:
        i, j = nodes[a], nodes[z]
        mat[i, i] += 1 / r
        mat[j, j] += 1 / r
        mat[j, i] -= 1 / r
        mat[i, j] -= 1 / r
    for layer, sheet, impedance in layers:
        where = [nodes[(layer, x, y)] for x, y, d in sheet.contacts]
        impedance = passive(impedance, len(where) - 1)
        diff = np.eye(n)[where[1:]] - np.eye(n)[where[0]]
        mat += (
            src["board"]["copper"][layer - 1]
            * diff.T
            @ np.linalg.solve(impedance, diff)
        )
    ids = sorted(ports)
    idx = [nodes[ports[k]] for k in ids]
    test = (np.eye(n)[idx[1:]] - np.eye(n)[idx[0]]).T
    phi = np.zeros_like(test)
    phi[1:] = np.linalg.solve(mat[1:, 1:], test[1:])
    need(np.max(np.abs(mat @ phi - test)) < 1e-8, "unresolved strip graph")
    rho = 0.01724 * (1 + 0.00393 * (celsius - 20))
    return ids, test.T @ phi * rho


def actual(domain):
    ports = domain["ports"]
    labels = sorted(ports)
    first = ports[labels[0]]
    n = domain["nodes"]
    a, b, y = np.asarray(domain["conductance_s"]).T
    need(
        np.isfinite([a, b, y]).all()
        and np.all(y > 0)
        and np.all(a == np.floor(a))
        and np.all(b == np.floor(b))
        and np.all(a != b),
        "branch data",
    )
    g = coo_matrix(
        (
            np.r_[y, y, -y, -y],
            (np.r_[a, b, a, b].astype(int), np.r_[a, b, b, a].astype(int)),
        ),
        shape=(n, n),
    ).tocsc()
    idx = np.array([ports[k] for k in labels[1:]])
    drive = np.zeros((n, len(labels) - 1))
    drive[first, :] = -1
    drive[idx, np.arange(len(idx))] = 1
    phi = np.zeros_like(drive)
    phi[1:] = splu(g[1:, 1:].tocsc(), permc_spec="MMD_AT_PLUS_A").solve(drive[1:])
    need(np.max(np.abs(g @ phi - drive)) < 1e-8, "native residual")
    return labels, phi[idx] - phi[first]


def sym(v):
    return 0.5 * (v + v.T)


def spectrum(y):
    vals = np.linalg.eigvalsh(sym(y))
    return [float(vals.min()), float(vals.max())]
