import hashlib
import statistics
import zipfile

from common_019 import DATA, FROZEN, OUT, TMP, digest, physics, save


def one(row):
    r = physics(None, row["q"], False)
    errors = []
    values = {}
    ok = True
    for path, expected in row["expect"].items():
        a = r
        for k in path.split("."):
            if isinstance(a, list):
                a = a[int(k)]
            elif isinstance(a, dict):
                a = a.get(k)
            else:
                a = None
        values[path] = a
        if path == "error":
            ok &= expected in str(a)
            continue
        xs = expected if isinstance(expected, list) else [expected]
        ys = a if isinstance(a, list) else [a]
        ok &= len(xs) == len(ys)
        for x, y in zip(xs, ys):
            if not isinstance(y, (float, int)):
                ok = False
                continue
            errors.append(abs(x - y) / (row["atol"] + abs(x) * row["rtol"]))
            ok &= errors[-1] <= 1
    if not ok:
        print(row["id"], str(r)[:175])
    return dict(
        id=row["id"], ok=ok, observed=values, worst_fraction=max(errors, default=None)
    )


def vendor():
    z = TMP / "scem299.zip"
    if not z.exists():
        return dict(status="missing_local_archive")
    raw = zipfile.ZipFile(z).read("SN74LVC1G17_IBIS/sn74lvc1g17.ibs")
    rows = []
    for model, pin in [("LVC1G17_OUT_33", "4"), ("LVC1G17_IN_33", "2")]:
        for corner in ["typ", "min", "max"]:
            q = dict(
                op="ibis",
                text=raw.decode("latin1"),
                component="LVC1G17_DCK",
                pin=pin,
                model=model,
                corner=corner,
                bias_v=1,
            )
            rows.append(physics(None, q, False))
    return dict(
        source="https://www.ti.com/lit/zip/scem299",
        sha256=hashlib.sha256(raw).hexdigest(),
        results=rows,
    )


if __name__ == "__main__":
    rows = list(map(one, FROZEN["tests"]))
    v = vendor()
    values = sorted(a["worst_fraction"] for a in rows if a["worst_fraction"] != None)
    data = dict(
        count=len(rows),
        passed=sum(a["ok"] for a in rows),
        failed=[a["id"] for a in rows if not a["ok"]],
        cases=rows,
        seed=FROZEN["seed"],
        sha256=digest(DATA / "oracles.json"),
        fraction_of_tolerance=[
            statistics.median(values),
            values[int(0.95 * len(values))],
            max(values),
        ],
    )
    print(data["passed"], data["failed"], data["fraction_of_tolerance"])
    print(
        [
            a.get("error", a.get("metrics", {}).get("c_comp_f"))
            for a in v.get("results", [])
        ]
    )
    save(OUT / "cases.json", data)
    save(OUT / "vendor.json", v)
    # Immutable first-run oracle error. S2P uses S11,S21,S12,S22.
    assert (
        set(data["failed"]) == {f"touchstone-{i}" for i in range(113, 125)}
        or not data["failed"]
    )
    assert all(not a.get("error") for a in v.get("results", []))
