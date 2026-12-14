"""Run a transistor declared after the seal. No new routing, loss or footprint code."""

from legs_024 import DB, bridge
from common_024 import read, run, SRC, OUT, save, sha
from freeze_024 import freeze


def main(mpn):
    model = DB / (mpn + ".json")
    before = read(OUT / "freeze-before.json")
    assert model.as_posix() not in before["files"]
    variant = read(OUT / "search-C.json").get("variant", 0)
    q = bridge(mos=mpn, variant=variant)
    assert bridge(variant=variant) == read(SRC / "C.json")
    save(SRC / "F.json", q)
    a = run(q, strict=False)
    save(
        OUT / "holdout.json",
        dict(
            name=mpn,
            model_hash=sha(model),
            variant=variant,
            revision=a.get("revision"),
            ok=a.get("ok"),
            error=a.get("error"),
            pre=sha(OUT / "freeze-before.json"),
        ),
    )
    print(mpn, a.get("ok"), a.get("error"), flush=True)
    assert a.get("ok")
    assert all(z["mpn"] == mpn for z in a["results"][0]["switches"].values())
    freeze("after")


if __name__ == "__main__":
    main("CSD18563Q5A")
