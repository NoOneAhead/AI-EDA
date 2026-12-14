"""Mode-resolved cluster experiments; retain original A-E and source files."""

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from common_016 import measured
from common_020 import EXE, OLD, OUT, TMP, digest, read, save, solve
from engineer_018 import THERMAL

MODES = ["standby", "scan", "transmit", "peak"]
BASE = dict(
    op="electrothermal",
    thermal_um=3000,
    raster_um=200,
    h_um=2400,
    port_diameter_um=160,
    seed_um=350,
    ambient_c=30,
    h_w_m2k=10,
    temp_c=40,
    plating_um=20,
    detail=True,
    deposits=True,
    spread="pads",
    basis="system/budget + board pins. Distributed package power by pad area. Bus upper bound, allocated reserve on MCU.",
)


def query(q, board):
    r, cost = measured(
        ["physics", str(board), "-"], json.dumps(q).encode(), timeout=1200
    )
    if r is None:
        raise RuntimeError(str(board), cost)
    r["cost"] = cost
    return r


def short(r):
    return {
        k: r[k] for k in ["metrics", "critical", "numeric", "status", "cost"] if k in r
    }


def cycle(states, probe, board):
    mission = [dict(state["snapshot"], seconds=2.0) for state in states]
    return query(
        dict(
            BASE, mission=mission, probe_index=probe, step_s=0.5, tol_k=0.02, cycles=2
        ),
        board,
    )


def heat_only(query, board):
    r = solve(dict(query, op="tree", detail=True))
    parts = {}
    for item in query["stages"] + query["loads"]:
        w = r["items"][item["id"]]["loss_w"]
        if "share" in item:
            k, f = item["share"]
            parts[k] = parts.get(k, 0) + f * w
            w *= 1 - f
        k = item.get("site", item["id"])
        parts[k] = parts.get(k, 0) + w
    return solve(dict(THERMAL, watts=parts), board)


def run(k):
    start = time.perf_counter()
    board = OLD / "cluster" / k / "system.board"
    folder = OUT / "cluster" / k
    meta = read(board.with_name("validation.json"))
    assert digest(board) == meta["board"]
    legacy = query(
        dict(
            THERMAL,
            watts={
                f"N{i}_{r}": w for i in range(4) for r, w in THERMAL["watts"].items()
            },
        ),
        board,
    )
    assert (
        abs(legacy["metrics"]["rise_k"] - meta["thermal"]["metrics"]["rise_k"]) < 1e-6
    )
    audit = dict(
        engine=digest(EXE),
        board=digest(board),
        legacy=legacy,
        states={},
        equipment_verified=False,
    )

    def trial(key, mode="peak", modes=None, remote=False, **kw):
        tree = solve(dict(op="profile", mode=mode, modes=modes or {}), board)
        assert len(tree["nodes"]) == 4
        if remote:
            for item in tree["loads"]:
                if item["id"].endswith("_bus"):
                    item["external_fraction"] = 0.25
        if key == "peak":
            audit["nominal"] = heat_only(tree, board)
            assert all(
                abs(x["input_w"] - 0.68529) < 1e-9 for x in tree["nodes"].values()
            )
            save(folder / "tree.json", tree)
        q = dict(BASE, tree=tree)
        q.update(kw)
        cache = TMP / "tasks" / k / (key + ".json")
        import hashlib

        stamp = hashlib.sha256(
            (digest(EXE) + digest(board) + json.dumps(q, sort_keys=True)).encode()
        ).hexdigest()
        if cache.exists() and read(cache)["stamp"] == stamp:
            r = read(cache)["r"]
        else:
            r = query(q, board)
            save(cache, dict(stamp=stamp, r=r))
        print(
            k,
            key,
            r["status"],
            round(r["metrics"]["max_c"], 5),
            round(r["cost"]["ms"]),
            flush=True,
        )
        audit["states"][key] = short(r)
        if key == "peak":
            save(folder / "peak.json", r)
        elif key in MODES or key.startswith("offset"):
            save(
                folder / (key + ".json"),
                {
                    name: r[name]
                    for name in [
                        "snapshot",
                        "tree",
                        "numeric",
                        "critical",
                        "metrics",
                        "history",
                        "cost",
                        "loss_w",
                        "status",
                        "trace",
                    ]
                },
            )
        return r

    peak = trial("peak", field=True)
    probe = peak["probe"]
    sync = [trial(m, m) for m in MODES[:-1]] + [peak]
    offset = [
        trial(f"offset{s}", modes={f"N{i}_U2": MODES[(i + s) % 4] for i in range(4)})
        for s in range(4)
    ]
    audit["sync"] = cycle(sync, probe, board)
    audit["stagger"] = cycle(offset, probe, board)
    assert (
        abs(
            audit["sync"]["metrics"]["input_j"] - audit["stagger"]["metrics"]["input_j"]
        )
        < 1e-5
    )
    trial("constant", one_way=True, fixed_rho=True)
    if k in "AE":
        trial("remote", remote=True)
        trial("medium", h_um=1600)
        trial("fine", h_um=1000)
        trial("smaller_cells", thermal_um=2000)
        trial("ambient_low", h_w_m2k=7)
        trial("ambient_high", h_w_m2k=14)
        trial("warm", initial_c=45)
    audit["seconds_including_reused_runs"] = time.perf_counter() - start
    save(folder / "comparison.json", audit)
    return k


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=int(os.getenv("AIEDA_THREADS", "3"))) as pool:
        done = list(pool.map(run, sys.argv[1:] or "AECBD"))
    print(done)
