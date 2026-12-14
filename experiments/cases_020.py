import statistics

from common_020 import EXE, LIB, OUT, digest, read, save, solve


def main():
    p = LIB / "oracles.json"
    assert (
        digest(p) == "3ad956e1e3e5de2f05b2b48875880076ba65c8abfc90a5094f5fcdd1d9d1dab0"
    )
    rows = read(p)["tests"]
    data = []
    failed = []
    errors = []
    for row in rows:
        r = solve(row["q"], strict=False)
        ok = True
        observed = {}
        for key, v in row["expect"].items():
            x = r
            for k in key.split("."):
                x = (
                    x.get(k)
                    if isinstance(x, dict)
                    else x[int(k)]
                    if isinstance(x, list) and int(k) < len(x)
                    else None
                )
            observed[key] = x
            if key == "error":
                ok &= v in str(x) or v == r.get("code")
            elif (
                isinstance(x, (int, float))
                and not isinstance(x, bool)
                and r.get("status")
                == ("fail" if key == "metrics.margin" and v < 0 else "computed")
            ):
                frac = abs(v - x) / (row["atol"] + row["rtol"] * abs(v))
                ok &= frac <= 1
                errors.append(frac)
            else:
                ok = False
        if not ok:
            if len(failed) < 4:
                print(row["id"], row["expect"], str(r)[:380])
            failed.append(row["id"])
        data.append(dict(id=row["id"], observed=observed, passed=ok))
    summary = dict(
        engine=digest(EXE),
        frozen=digest(p),
        total=len(rows),
        passed=len(rows) - len(failed),
        failed=failed,
        error_fraction=[
            statistics.median(errors),
            sorted(errors)[int(len(errors) * 0.95)],
            max(errors),
        ],
    )
    print(summary)
    save(OUT / "cases.json", dict(summary, rows=data))


if __name__ == "__main__":
    main()
