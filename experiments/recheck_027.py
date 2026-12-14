"""Compare the official PE release to numerical work done with the faster engineering build."""

from cycles_027 import *
from common_024 import EXE


def test(item):
    path = O / item
    v = read(path / "result.json")
    q = read(path / "request.json")
    t = time.perf_counter()
    a = run(q, strict=False)
    z = dict(
        path=item, seconds=time.perf_counter() - t, request=sha(path / "request.json")
    )
    if "cycle" not in a:
        z.update(same=False, error=a.get("error"))
    else:
        x, y = v["cycle"], a["cycle"]
        same = (
            x["converged"] == y["converged"]
            and x["ledger"] == y["ledger"]
            and a.get("peaks_v") == v.get("peaks_v")
        )
        if "sampling" in a:
            same &= a["sampling"]["filters"] == v["sampling"]["filters"]
        z.update(
            same=same,
            periodic=y["converged"],
            ok=a["ok"],
            worst_a=max(j["peak_a"] for j in y["ledger"]["branches"].values()),
            iterations=y["iterations"],
        )
        if not same:
            a.pop("wave", None)
            a.get("sampling", {}).pop("traces", None)
            save(path / "shipping.json", a)
    print(item, z.get("same"), z["seconds"], flush=True)
    return z


def work():
    jobs = [
        "E/mid/56/2",
        "C/conditioned/7",
        "C/conditioned/0",
        "B/7/12",
        "B/27/12",
        "B/fixed",
        "E/mid/56/0",
        "E/mid/56/1",
    ]
    jobs += [f"C/conditioned/{i}" for i in range(1, 7)]
    jobs += [
        f"B/{i}/{j}"
        for i in [0, 1, 7, 27]
        for j in range(16)
        if not (j == 12 and i in [7, 27])
    ]
    with ThreadPoolExecutor(5) as pool:
        rows = list(pool.map(test, jobs))
    save(O / "recheck.json", dict(engine=sha(EXE), rows=rows))


if __name__ == "__main__":
    work()
