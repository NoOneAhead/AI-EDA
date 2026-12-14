"""Do not promote a small nominal thermal margin without mesh evidence."""

from common_024 import read, run, save, Path, ThreadPoolExecutor

O = Path("output/v0.27.0")
root = O / "E/stress/refined"


def check_one(item):
    path, h = item
    q = read(path / "heat-input.json")
    q["conditions"].update(thermal_um=h, limit=500000, flux_limit=500000)
    v = run(q, strict=False)
    z = dict(
        source=path.as_posix(),
        thermal_um=h,
        ok=v.get("ok", False),
        error=v.get("error"),
    )
    if z["ok"]:
        assert v["revision"] == read(path / "result.json")["revision"]
        t = v["results"][0]
        z.update(
            metrics=t["metrics"],
            hot=max(t["temperature_c"], key=t["temperature_c"].get),
            pass_temp=t["metrics"]["rise_k"] <= 55,
        )
    print(
        path,
        h,
        z.get("pass_temp"),
        z.get("metrics", {}).get("rise_k"),
        z["error"],
        flush=True,
    )
    return z


def main():
    v = read(root / "decision.json")
    row = max(v["rows"], key=lambda r: r.get("rise_k", 0))
    d = Path(row["path"])
    paths = [
        d / str(len(read(d / "history.json")) - 1),
        O / "E/mid/56/2",
        O / "F/feedback/2",
    ]
    with ThreadPoolExecutor(5) as pool:
        data = list(
            pool.map(
                check_one, [(p, h) for p in paths for h in (1450, 1200, 1050, 900, 750)]
            )
        )
    out = []
    for p in paths:
        a = [
            z["metrics"]["rise_k"]
            for z in data
            if z["source"] == p.as_posix() and z["ok"]
        ]
        out.append(
            dict(
                path=p.as_posix(),
                spread=max(a) - min(a),
                margin_k=55 - max(a),
                complete=len(a) == 5,
            )
        )
    save(
        O / "margin.json",
        dict(
            rows=data,
            summary=out,
            scope="Thermal pitch sensitivity at fixed deposited watts, same electrical discretization and load. Not independent validation.",
            qualified=False,
        ),
    )


if __name__ == "__main__":
    main()
