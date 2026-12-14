"""Independent datasets, same Rust query frontend. No synthetic rows in the shipping pack."""

import math
import os
import sqlite3
import statistics
import subprocess
import sys
import time

import psutil
from common_017 import Probe
from component21 import (
    DEST,
    EXE,
    INDICES,
    SCHEMA,
    SRC,
    Path,
    digest,
    dump,
    read,
    require,
    save,
    seal,
    sha,
)

K = Path("build/k21/scale")
OUT = Path("output/v0.21.0/performance")
clock = time.perf_counter


def sealrow(m, v, pkg, group):
    family = "CRCW" if group == "B" else "SYNTHETIC"
    uid = sha(group + m)
    meta = dict(
        format=21,
        mpn=m,
        uid=uid,
        maker="Vishay" if group == "B" else family,
        category="resistor",
        family=family,
        package=pkg,
        dataset=group,
        lifecycle="unknown",
        revision="bench",
        summary=dict(r_ohm=v),
        capabilities={},
        attributes=[
            dict(
                key="r_ohm",
                unit="Ohm",
                value=v,
                kind="nominal",
                guaranteed=False,
                condition="nominal",
            )
        ],
        models={"R": v},
    )
    body = dump(meta)
    return (
        m,
        uid,
        meta["maker"],
        family,
        "resistor",
        pkg,
        group,
        "unknown",
        sha(body),
        body,
    )


def row(i, group, e96):
    if group == "C":
        return sealrow(
            f"SYNTH_{i:07d}", float(1 + i % 100000), "R" + str(i % 11), group
        )
    pack, suf = [("0402", "ED"), ("2010", "EF"), ("2512", "EG")][i // 480]
    v = e96[i % 96] * 10 ** (i // 96 % 5 - 1)
    s = f"{v / 1000:g}" if v >= 1000 else f"{v:g}"
    marker = "K" if v >= 1000 else "R"
    a = s.replace(".", marker) if "." in s else s + marker
    return sealrow("CRCW" + pack + a.ljust(4, "0") + "FK" + suf, v, "R" + pack, group)


def insert(db, rows):
    db.executemany("insert into part values(?,?,?,?,?,?,?,?,?,?)", rows)
    db.executemany(
        "insert into attr values(?,'r_ohm','Ohm',?,'nominal','nominal',0)",
        [(r[0], json_value(r)) for r in rows],
    )
    db.executemany(
        "insert into terms values(?,?)", [(r[0], r[3] + " " + r[5]) for r in rows]
    )


def json_value(r):
    import json

    return json.loads(r[-1])["summary"]["r_ohm"]


def build(g, n, path):
    e96 = read(SRC / "series.json")["e96"]
    start = clock()
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    db.execute("pragma temp_store=FILE")
    db.execute("pragma cache_size=-8192")
    if g == "A":
        db.execute("attach database ? as old", (str(DEST),))
        db.execute(
            "insert into part select * from old.part order by (mpn='TLV75533PDBVR') desc,mpn limit ?",
            (n,),
        )
        for t in (
            "projection",
            "attr",
            "curve",
            "alias",
            "function",
            "capability",
            "dependency",
            "terms",
        ):
            db.execute(
                f"insert into {t} select * from old.{t} where mpn in (select mpn from main.part)"
            )
        db.execute("insert into document select * from old.document")
        m = "TLV75533PDBVR"
        cat = "CRCW0603100KFKEA"
    else:
        for i in range(0, n, 1000):
            insert(db, [row(j, g, e96) for j in range(i, min(n, i + 1000))])
        m = cat = row(n // 2, g, e96)[0]
    db.commit()
    imported = clock()
    db.executescript(INDICES)
    count = db.execute("select count(*) from part").fetchone()[0]
    require(count == n, count)
    t = clock()
    db.execute("begin")
    insert(db, [sealrow("STRESS_ADD", 3300, "R0805", "C")])
    db.commit()
    delta = clock() - t
    # Undo the transient benchmark insert before querying and measuring the sealed file.
    with db:
        for table in ["part", "attr", "terms"]:
            db.execute(f"delete from {table} where mpn='STRESS_ADD'")
    db.close()
    seal(path)
    return (
        m,
        cat,
        dict(
            import_s=imported - start,
            index_s=t - imported,
            total_sealed_s=clock() - start,
            increment_commit_ms=delta * 1000,
            bytes=path.stat().st_size,
            peak_build_bytes=psutil.Process().memory_info().peak_wset,
        ),
    )


def run(g, n):
    K.mkdir(parents=True, exist_ok=True)
    path = K / f"{g}{n}-{os.getpid()}.sqlite"
    m, cat, data = build(g, n, path)
    os.environ["AIEDA_COMPONENTS"] = str(path.resolve())
    qs = dict(
        exact=dict(op="inspect", mpn=m),
        load=dict(op="inspect", mpn=m, field="models"),
        multi=dict(
            op="search",
            category="resistor",
            where=[dict(key="r_ohm", unit="Ohm", min="1 kOhm", max="1.2 kOhm")],
            limit=3,
        ),
        substitution=dict(op="alternatives", mpn=cat, limit=2),
    )
    if g == "A":
        qs["compact"] = dict(op="search", mpn=m, limit=1)
        qs["single"] = (
            dict(op="inspect", mpn="LMR54410DBVR")
            if n >= 1068
            else dict(op="inspect", mpn="74437349100")
        )
        qs["curve"] = dict(op="curve", mpn=m, id="TLV755P-5-13-3", x="250 mA")
    data.update(
        group=g,
        count=n,
        scope="real pack projection"
        if g == "A"
        else "family grammar, no order assertion"
        if g == "B"
        else "synthetic thin rows, one attribute, FTS and resistor model",
        engine=digest(EXE),
        queries=qs,
    )
    start = clock()
    p = Probe(EXE)
    data["startup_ms"] = (clock() - start) * 1000
    data["mcp"] = {}
    try:
        for k, q in qs.items():
            stats = []
            for j in range(17):
                a, w = p.call("inspect", topic="component", query=q)
                require(w["ok"] and ("results" not in a or a["results"]), str(a)[:212])
                stats.append(w)
            ts = sorted(i["ms"] for i in stats)
            data["mcp"][k] = dict(
                p50_ms=statistics.median(ts),
                p95_ms=ts[math.ceil(0.95 * len(ts)) - 1],
                worst_ms=max(ts),
                server_us=statistics.median(i["server_us"] for i in stats),
                input_bytes=stats[0]["in_bytes"],
                response_bytes=max(i["out_bytes"] for i in stats),
                runs=stats,
            )
        data["peak_query_bytes"] = p.rss
    finally:
        p.close()
    save(OUT / f"{g}{n}.json", data)
    print(
        g,
        n,
        data["bytes"],
        {k: round(s["p50_ms"], 3) for k, s in data["mcp"].items()},
        flush=True,
    )


if __name__ == "__main__":
    if len(sys.argv) == 3:
        run(sys.argv[1], int(sys.argv[2]))
    else:
        with sqlite3.connect(DEST) as conn:
            real = conn.execute("select count(*) from part").fetchone()[0]
        conn.close()
        for g, ns in [
            ("C", [1000, 10000, 100000, 1000000]),
            ("B", [1000, 1440]),
            ("A", [1000, real]),
        ]:
            for n in ns:
                subprocess.run([sys.executable, __file__, g, str(n)], check=True)
