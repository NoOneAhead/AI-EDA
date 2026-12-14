"""Re-execute saved decks with the shipping PE. Ignore wall clock and saved waveform format."""

from complete_028 import *


def circuit(d):
    q = read(d / "request.json")
    t = time.perf_counter()
    v = run(q, strict=False)
    older = read(d / "result.json")
    for key in ["peaks_v", "revision", "ok", "gates_v", "outside_rating"]:
        assert v[key] == older[key], (d, key)
    for key in ["ledger", "iterations", "max_ratio", "converged", "end"]:
        assert v["cycle"][key] == older["cycle"][key], (d, key)
    assert v["sampling"]["filters"] == older["sampling"]["filters"], d
    print(d, flush=True)
    return dict(
        path=d.as_posix(),
        deck=sha(d / "request.json"),
        revision=v["revision"],
        max_v=max(v["peaks_v"]),
        iterations=v["cycle"]["iterations"],
        error=v["cycle"]["ledger"]["error_j"],
        seconds=time.perf_counter() - t,
    )


def contact(p):
    v = read(p)
    t = time.perf_counter()
    x = run(v["request"])
    y = v["result"]
    assert x["revision"] == y["revision"]
    z = x["results"][0]
    for k in ("metrics", "observation", "temperature_c"):
        assert z[k] == y["results"][0][k], (p, k)
    print(p, flush=True)
    return dict(
        path=p.as_posix(),
        digest=sha(p),
        rise=z["metrics"]["rise_k"],
        seconds=time.perf_counter() - t,
    )


def ranks():
    for name in ["B", "C", "F", "F/voltage", "G"]:
        p = O / name / "rank.json"
        v = read(p)
        result = run(v["request"])
        assert result["summary"]["selected"] == v["result"]["summary"]["selected"]
        save(p, dict(request=v["request"], result=result))


def run_set(k, jobs, fn=circuit):
    with ThreadPoolExecutor(int(os.getenv("REPLAY28_JOBS", 5))) as pool:
        rows = list(pool.map(fn, jobs))
    save(O / "replication" / (k + ".json"), dict(engine=sha(EXE), rows=rows))


def fields():
    run_set("contacts", sorted((D / "contact").glob("*.json")), contact)


def search():
    run_set(
        "design",
        [p.parent for p in sorted((O / "B").glob("*/result.json"))]
        + [end(p.parent) for p in sorted((O / "C").glob("*/*/history.json"))]
        + [end(O / "F/revised/cases" / n) for n, _ in records()],
    )


def extra():
    run_set(
        "transfer",
        [end(O / "F/revised/hotspot/cases" / n) for n, _ in records()]
        + [end(x.parent) for x in (O / "G/cases").glob("*/history.json")],
    )
    ranks()


if __name__ == "__main__":
    for k in sys.argv[1:]:
        globals()[k]()
