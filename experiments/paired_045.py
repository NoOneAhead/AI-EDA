"""Interleave two real executables on both frozen sets. No time-based gate."""
from pathlib import Path
from statistics import median
import argparse
import hashlib
import time
from acceptance_029 import frozen, call, encode, save, sha


def compare(before, current, count):
    decks, _ = frozen()
    rows = []
    pair = [before, current]
    for trial in range(count):
        for i, (key, query, _) in enumerate(decks):
            times = [None, None]
            digest = None
            for j in ((trial + i) % 2, (trial + i + 1) % 2):
                t0 = time.perf_counter_ns()
                v, t = call(dict(query, detail=True), pair[j])
                times[j] = dict(search_us=v["search_us"], peak=t["peak_bytes"],
                                cold_us=(time.perf_counter_ns() - t0) // 1000)
                assert v["geometry_drc"] and v["ok"] and v["nets"] == v["connected"]
                h = hashlib.sha256(encode(v["routes"])).hexdigest()
                assert digest is None or digest == h, key
                digest = h
            rows.append(dict(trial=trial, key=key, samples=times))
    totals = {}
    for budget in (1200, 20000):
        by_case = [r for r in rows if r["key"][2] == budget]
        assert len(by_case) == 35 * count
        stats = []
        for j in (0, 1):
            series = [[r["samples"][j] for r in by_case if r["trial"] == n]
                      for n in range(count)]
            values = {k: [sum(t[k] for t in s) for s in series]
                      for k in ("search_us", "cold_us")}
            stats.append(dict(medians={k: median(v) for k, v in values.items()},
                              trials=values, peak=max(t["peak"] for s in series for t in s)))
        totals[budget] = stats
        print(budget, stats, flush=True)
    return dict(engines=list(map(sha, pair)), totals=totals, rows=rows)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for k in ("before", "current", "out"):
        p.add_argument("--" + k, type=Path, required=True)
    a = p.parse_args()
    if not __debug__ or a.out.exists():
        raise SystemExit("requires assertions and a fresh output file")
    save(a.out, compare(a.before, a.current, 3))
