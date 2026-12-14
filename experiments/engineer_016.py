"""Regenerate sealed deliverables in a NEW directory. Independent checks follow."""

from common_016 import OUT, freeze, product, measured, write
import json


def generate():
    freeze()
    results = {}
    for key in "ABCDE":
        path = OUT / key
        if path.exists():
            raise FileExistsError(path)
        q = dict(product=product(key), op="export", out=path)
        v, perf = measured(
            ["system", "-"], json.dumps(q, default=str).encode(), timeout=240
        )
        print(key, v or perf, flush=True)
        results[key] = dict(result=v, cost=perf)
        write(OUT / "engineering.json", results)
    return results


if __name__ == "__main__":
    generate()
