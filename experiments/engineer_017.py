"""Compile distinct products from shared definitions. Never overwrite old evidence."""

from copy import deepcopy

from common_017 import EXE, OUT, digest, example, frozen, go, read, result, write


def tasks():
    models = result(example("products"))
    for k, p in models.items():
        yield k, "system", dict(op="export", product=p)
    for key in ("gateway", "independent"):
        yield key, "family", dict(example(key), assembly=True)
    yield "cluster", "family", example("cluster")
    d = example("assembly")
    for key, opt in d["models"].items():
        p = deepcopy(d["pcb"])
        p.update(id=key, channels=opt["channels"])
        if not opt["terminated"]:
            p["bus"].update(role="tap", external_terminations=2)
        yield "common-" + key, "family", dict(op="variant", pcb=d["pcb"], product=p)


def main():
    frozen()
    record = OUT / "products.json"
    data = {"engine": digest(EXE), "runs": {}}
    if record.is_file():
        data = read(record)
        assert data["engine"] == digest(EXE), "resume requires same engine"
    for k, cmd, q in tasks():
        dest = OUT / k
        q.update(out=str(dest))
        if k in data["runs"]:
            assert data["runs"][k]["request"] == q and all(
                digest(dest / n) == h for n, h in read(dest / "inventory.json").items()
            )
            continue
        assert not dest.exists(), f"incomplete output preserved at {dest}"
        v, m = go(q, cmd, 480)
        data["runs"][k] = dict(request=q, cost=m, summary=v)
        write(record, data)
        print(k, v and v["status"], m.get("ms"), m.get("error"), flush=True)
        assert v and v["status"] == "review_required", (k, m, v)


if __name__ == "__main__":
    main()
