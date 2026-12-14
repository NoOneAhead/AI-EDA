"""Increase the disclosed thermal-node budget, then resolve the actual rectifier terminals."""

from common_024 import read, save, run, Path, ThreadPoolExecutor

p = Path("output/v0.27.0/E/stress/thick")


def one(key, d=None, name="contact"):
    h, k, contact = key
    d = d or Path(read(p / "meshes.json")[0]["source"])
    q = read(d / "heat-input.json")
    a = q["conditions"]
    a.update(thermal_nodes=500000, thermal_um=h, limit=500000, flux_limit=500000)
    if k:
        a.update(
            integrate="polygon",
            spread="area",
            copper_faces=True,
            refine=dict(
                pin="DREV.1",
                anchored=True,
                radius_um=3800,
                factor=k,
                contact_um=contact,
            ),
        )
    v = run(q, strict=False)
    r = dict(
        h_um=h,
        factor=k,
        contact_um=contact,
        error=v.get("error"),
        ok=v.get("ok", False),
    )
    if r["ok"]:
        assert v["revision"] == read(d / "result.json")["revision"]
        z = v["results"][0]
        r.update(
            rise_k=z["metrics"]["rise_k"],
            hot=max(z["temperature_c"], key=z["temperature_c"].get),
        )
    save(p / f"{name}/{h}-{k}-{contact}.json", dict(request=q, result=v))
    print(r, flush=True)
    return r


def main():
    tests = [
        (h, k, c) for h in [1200, 1050, 900] for k, c in [(4, 120), (6, 100), (8, 80)]
    ] + [(450, 0, 0), (400, 0, 0)]
    with ThreadPoolExecutor(5) as pool:
        rows = list(pool.map(one, tests))
    save(p / "contact.json", rows)


if __name__ == "__main__":
    main()


def compare():
    O = Path("output/v0.27.0")
    cases = [
        ("refined", p.parent / "refined/charge-25.2-1.47/60.4/2"),
        ("original", O / "E/mid/56/2"),
        ("migration", O / "F/feedback/2"),
    ]

    def solve(item):
        (name, folder), options = item
        return dict(
            name=name,
            source=folder.as_posix(),
            **one(options, folder, "additional/" + name),
        )

    with ThreadPoolExecutor(5) as pool:
        rows = list(
            pool.map(
                solve,
                [
                    (s, x)
                    for s in cases
                    for x in [(1200, 4, 120), (1050, 6, 100), (900, 8, 80)]
                ],
            )
        )
    save(p / "additional.json", rows)
