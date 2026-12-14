"""Apply local declarative import maps to unmodified files. Run after the core freeze."""

import sys

from component21 import SRC, Path, read, require, save
from doc21 import derive, document
from freeze_021 import BASE, core


def run(raw, cache):
    require(core()["sha256"] == read(BASE / "before.json")["sha256"], "core changed")
    records = []
    log = []
    for recipe in read(SRC / "intake.json"):
        f = raw / recipe["file"]
        pages = sorted(
            set(
                [
                    recipe["identity"]["page"],
                    *[v["page"] for v in recipe["fields"]],
                    *recipe.get("pins", {}).get("pages", []),
                    *([recipe["drawing"]["page"]] if "drawing" in recipe else []),
                ]
            )
        )
        d = document(f, cache, dict(pages=pages))
        require(d["sha256"] == recipe["sha256"], "foreign revision")
        try:
            t = derive(d, dict(recipe, dataset="holdout"))
            records.append(t)
            log.append(
                dict(
                    mpn=t["mpn"],
                    sha256=d["sha256"],
                    pages=pages,
                    fields=list(t["parameters"]),
                    pins=len(t["pins"]),
                    status="draft",
                )
            )
        except Exception as e:
            log.append(dict(mpn=recipe["mpn"], error=str(e)))
    save(BASE / "intake.json", log)
    for r in log:
        print(r["mpn"], r.get("error", "ok"))
    require(len(records) == len(log), "blocked intake")
    save(SRC / "parts_holdout.json", records)


if __name__ == "__main__":
    run(
        Path(sys.argv[1] if len(sys.argv) > 1 else "build/k21/raw"),
        Path("build/k21/cache"),
    )
