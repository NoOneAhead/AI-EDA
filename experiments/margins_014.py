"""Inspect worst clearances by interface and check CAM tampering, transactions and uncertainty."""

from pathlib import Path
import math
import shutil
from assembly_014 import OUT, EXE, api, design, save, temp, box
from bench_040 import Probe


def main():
    src = design("edge")
    obj = api("objects", design=src, view="full", limit=500)["items"]
    probe = Probe(EXE)

    def call(**query):
        d, b = probe.call("inspect", topic="assembly", query=query)
        assert b["ok"], d
        return d

    check = call(op="open", design=src)
    assert check["status"] == "unknown"
    results = {}
    for name, left, right in [
        ("package", "component pin", "component pin"),
        ("wall", "component pin", "wall"),
        ("lid", "component pin", "lid"),
        ("base", "pin", "base"),
        ("fastener", "component pin", "post washer shaft head"),
        ("fixture", "probe", "component pin head washer"),
        ("plug", "plug", "lid"),
    ]:
        worst = None
        lower = math.inf
        for u in obj:
            if u["meta"]["role"] not in left.split():
                continue
            for v in obj:
                if v["meta"]["role"] not in right.split():
                    continue
                if u["meta"].get("owner", u["id"]) == v["meta"].get("owner", v["id"]):
                    continue
                if left == right and u["id"] > v["id"]:
                    continue
                x, y = u["bounds"], v["bounds"]
                tol = u["tolerance"] + v["tolerance"]
                bound = math.hypot(
                    *(max(0, x[0][i] - y[1][i], y[0][i] - x[1][i]) for i in range(3))
                )
                if bound - tol > lower:
                    continue
                g = call(op="distance", a=u["id"], b=v["id"])
                assert g["numeric_gap_um"] < 1e-5 and not g["intersects"], g
                raw = g["distance_um"]
                if raw - tol < lower:
                    lower = raw - tol
                    worst = dict(
                        a=u["id"],
                        b=v["id"],
                        distance_um=raw,
                        tolerance_um=tol,
                        remaining_um=lower,
                        witness=g["closest_um"],
                    )
        assert worst is not None and lower >= 0, name
        results[name] = worst
        print(name, worst["a"], worst["b"], round(lower, 3))
    simple = dict(objects=dict(a=box(), b=box(at=[5, 0, 0])))
    base = call(op="open", design=simple)
    failure, stats = probe.call(
        "inspect",
        topic="assembly",
        query=dict(
            op="update",
            revision=base["revision"],
            changes={"b": {"at": [0, 0, 0]}},
            commit=True,
        ),
    )
    assert (
        not stats["ok"]
        and failure["status"] == "fail"
        and call(op="summary")["revision"] == base["revision"]
    )
    ok = call(
        op="update",
        revision=base["revision"],
        changes={"b": {"at": [9, 0, 0]}},
        commit=True,
    )
    assert ok["status"] == "pass" and call(op="summary")["revision"] == ok["revision"]
    probe.close()
    with temp() as t:
        path = Path(t) / "cam"
        shutil.copytree(src["board"], path)
        src["board"] = str(path)
        with (path / "ir.json").open("ab") as f:
            f.write(b" ")
        api("check", design=src, error="CAM digest")
    r = api("summary", design=dict(board="examples/filter.board"))
    assert r["pcb"]["placed"] == 6 and r["unknown_models"] > 0
    save(
        OUT / "margins.json",
        dict(
            interfaces=results,
            rollback=True,
            commit=True,
            tampering="blocked",
            raw_board=r["pcb"],
        ),
    )


if __name__ == "__main__":
    main()
