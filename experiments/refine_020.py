"""Supplemental mesh levels after the initial 1% screen. Keep the original comparison."""

from concurrent.futures import ThreadPoolExecutor

from cluster_020 import query, short
from common_020 import EXE, LIB, OLD, OUT, digest, read, save


def refinement(key):
    rows = []
    cluster = len(key) == 1
    if cluster:
        src = OLD / "cluster" / key / "system.board"
        q = read(OUT / "cluster" / key / "peak.json")["request"]
        pitches = [1500, 1250, 1000]
    else:
        d = OUT / "supplies" / key
        src = d / "source.board"
        q = read(d / "request.json")
        pitches = [400, 300, 250, 200]
        q["h_um"] = 500
    for pitch in pitches:
        r = query(
            dict(q, thermal_um=pitch, field=False, detail=False, deposits=False), src
        )
        row = dict(short(r), pitch_um=pitch)
        if rows:
            change = abs(row["metrics"]["rise_k"] / rows[-1]["metrics"]["rise_k"] - 1)
            row["step"] = change
            row["ok"] = (
                change < read(LIB / "oracles.json")["engineering"]["relative_mesh"]
            )
        rows.append(row)
        print(key, pitch, row["metrics"]["max_c"], row.get("step"), flush=True)
    return key, rows


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=3) as pool:
        save(
            OUT / "refinement.json",
            dict(
                engine=digest(EXE),
                boards=dict(pool.map(refinement, ["A", "E", "p00", "p06"])),
                scope="Additional thermal refinements, same raster and electrical target within each sweep. Relative to preceding rise.",
            ),
        )
