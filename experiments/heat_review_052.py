"""Re-evaluate one delivered revision. Separately label non-nominal sensitivities."""

from pathlib import Path
import argparse
from time import perf_counter
from hashlib import sha256
from common_024 import read, save, sha, run, EXE, enc


def audit(package, exe, root, *, bind=None):
    if root.exists() or not __debug__:
        raise ValueError("fresh directory required")
    r = read(package / "receipt.json")
    d = read(package / "design.json")
    t = read(package / "source.json")
    digest = sha256(enc(d["routes"])).hexdigest()
    (chosen,) = [
        item
        for trial in r["earlier_attempts"]
        if trial.get("ok") and trial["stage"] == "copper" and trial["revision"] == d["key"]
        for item in trial["trials"]
        if item["ok"] and item["route_sha256"] == digest
    ]
    assert d["key"] == r["board"] == t["key"] and d["routes"] == t["routes"]
    assert sha(package / "design.json") == r["entries"]["design.json"]
    stress = max(
        t["physical"]["cases"], key=lambda x: sum(x["conditions"]["watts"].values())
    )
    assert [q["conditions"] for q in t["physical"]["cases"]] == [
        q["conditions"] for q in d["physical"]["cases"]
    ]
    assert chosen["stress"] == stress["id"]
    c = stress["conditions"]
    results = []
    root.mkdir(parents=True)
    for n, m in enumerate(
        [
            *chosen["assess"],
            dict(pitch_um=250, model="point"),
            dict(pitch_um=200, model="point"),
            dict(pitch_um=250, model="slices", h=7),
        ]
    ):
        conditions = dict(
            c,
            pitch_um=m["pitch_um"],
            heat_model=m["model"],
            plane_refinement=1,
            h_w_m2k=m.get("h", c["h_w_m2k"]),
        )
        q = dict(
            op="rail_audit", board=d["board"], routes=d["routes"], conditions=conditions
        )
        if bind is not None:
            q = bind(q)
        start = perf_counter()
        v = run(q, exe=exe, strict=False)
        dt = perf_counter() - start
        save(root / f"{n}.json", v)
        if "rise_k" in m:
            assert (
                v["converged"]
                and v["board"] == r["board"]
                and abs(v["max_rise_k"] - m["rise_k"]) < 1e-6
            )
        results.append(
            dict(
                name=n,
                pitch_um=m["pitch_um"],
                distribution=m["model"],
                ambient_c=conditions["ambient_c"],
                h=conditions["h_w_m2k"],
                original="rise_k" in m,
                rise_k=v.get("max_rise_k"),
                margin_k=v.get("thermal_margin_k"),
                key=v.get("board"),
                balance_w=v.get("balance_w"),
                converged=v.get("converged"),
                error=v.get("error"),
                runtime_s=dt,
                sha256=sha(root / f"{n}.json"),
            )
        )
        print(n, dt, v.get("status"), v.get("max_rise_k"), v.get("error"), flush=True)
    save(
        root / "summary.json",
        dict(
            rows=results,
            engine=sha(exe),
            revision=r["revision"],
            case=stress["id"],
            routes_sha256=digest,
            design=sha(package / "design.json"),
            basis=c,
            qualified=False,
            scope="Native repeat and grid sensitivity only. Source footprint, convection and operating current envelope unresolved.",
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--exe", type=Path, default=EXE)
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    audit(a.package, a.exe, a.out)
