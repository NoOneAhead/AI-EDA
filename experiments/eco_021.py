"""Isolated, revision-pinned family changes. A successful route does not approve a replacement."""

import tempfile

from boards_021 import OUTPUT, parts, query
from common_020 import call
from component21 import Path, digest, read, require, save, sha

BASE = Path("output/v0.17.0")
target = read("examples/family/replacement.json")["old"]


def candidate(f, m, revision):
    old = f.read_text(encoding="utf8")
    before = digest(f)
    scope = parts(old)
    refs = [k for k, v in scope.items() if v == target]
    require(refs, "missing C7")
    # Update both parent and escaped child source strings; the immutable parent is never written.
    code = old.replace('"' + target + '"', '"' + m + '"').replace(
        '\\"' + target + '\\"', '\\"' + m + '\\"'
    )
    require(
        target not in code
        and parts(code) == {k: m if v == target else v for k, v in scope.items()},
        "identity",
    )
    row = dict(
        source=f.as_posix(),
        base=before,
        from_mpn=target,
        replace=m,
        refs=refs,
        revision=revision,
        candidate=sha(code),
        approved=False,
        invalidate=[
            "ERC",
            "routes",
            "fit",
            "effective C",
            "startup",
            "loop response",
            "cost",
            "supplier",
            "CAM",
        ],
    )
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "branch.board"
        p.write_bytes(code.encode())
        x = call("eval", p, strict=False)
        row["layout"] = {
            k: x.get(k)
            for k in (
                "erc",
                "status",
                "constraints",
                "error",
                "parts",
                "vias",
                "length_um",
            )
        }
        if x.get("erc") == "pass":
            d = query("inspect", m, detail=True)
            design = dict(
                unit="um",
                board=p.as_posix(),
                seating={"default": 100},
                packages={
                    m: dict(
                        package=d["package"],
                        dimensions=d["dimensions"],
                        family="chip",
                        source=d["sources"][0]["url"],
                        revision=revision,
                    )
                },
            )
            r = call(
                "assembly", "-", data=dict(op="check", design=design), strict=False
            )
            row["envelope_check"] = {
                k: r.get(k) for k in ("status", "counts", "error", "first")
            }
            v = call(
                "manufacture",
                p,
                dict(op="manufacturing_check", profile="economy"),
                strict=False,
            )
            row["manufacture"] = {
                k: v.get(k) for k in ("status", "error", "dfm", "dfa", "dft")
            }
    require(digest(f) == before, "original changed")
    return row


def materialize(record, destination):
    row = read(record)
    p = Path(row["source"])
    require(
        p.is_relative_to(BASE) and ".." not in p.parts and digest(p) == row["base"],
        "stale ECO base",
    )
    t = query("inspect", row["replace"], detail=True)
    require(
        t["revision"] == row["revision"] and row["from_mpn"] == target,
        "stale component",
    )
    m = t["mpn"]
    source = (
        p.read_text(encoding="utf8")
        .replace('"' + target + '"', '"' + m + '"')
        .replace('\\"' + target + '\\"', '\\"' + m + '\\"')
    )
    require(sha(source) == row["candidate"], "candidate hash")
    with open(destination, "xb") as stream:
        stream.write(source.encode())


def controls():
    # Same process on the original and both edits. Save first DFM error, not just worst clearance.
    for f in sorted(BASE.glob("*/system.board")):
        r = call(
            "manufacture",
            f,
            dict(op="manufacturing_check", profile="economy", detail=True),
            strict=False,
        )
        save(
            OUTPUT / "controls/C" / (f.parent.name + ".json"),
            dict(
                source=f.as_posix(),
                sha256=digest(f),
                status=r["status"],
                dfm=r.get("dfm"),
                first=r.get("first"),
            ),
        )
    for f in sorted((OUTPUT / "C").glob("*/*.json")):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "review.board"
            materialize(f, p)
            if read(f)["manufacture"]["status"] == "blocked":
                z = call(
                    "manufacture",
                    p,
                    dict(op="manufacturing_check", profile="economy", detail=True),
                    strict=False,
                )
                require(z["status"] == "blocked", "unstable check")
                record = read(f)
                record["manufacture"]["first"] = z["first"]
                save(f, record)


def run():
    folder = OUTPUT / "C"
    spec = read("examples/family/replacement.json")
    a = query("inspect", target, detail=True)
    opts = query(
        "search",
        category="capacitor",
        where=[
            dict(key="cap_f", unit="F", min="9.99 uF", max="10.01 uF"),
            dict(key="rated_v", unit="V", min="10 V"),
        ],
        limit=30,
    )
    save(folder / "search.json", opts)
    rows = []
    for result in opts["results"]:
        m = result["mpn"]
        if m == target:
            continue
        t = query("inspect", m, detail=True)
        if t["dataset"] != "ECO":
            continue
        cmp = query("compare", target, other=m)
        delta = t["dimensions"][2][2] - round(spec["old_height_mm"] * 1000)
        rows.append(
            dict(
                mpn=m,
                comparison=cmp,
                nominal=t["parameters"],
                height_increase_um=delta,
                lifecycle=t["lifecycle"],
                status="mechanical_review" if delta > 0 else "incomplete",
                missing=[
                    "3.3 V guaranteed combined bias, tolerance, ageing and temperature bound",
                    "installed ESR and transient response",
                    "lot lifecycle, pricing and available stock",
                    "nozzle clearance",
                    "recertify affected product",
                ],
                approved=False,
            )
        )
        for f in sorted(BASE.glob("*/system.board")):
            r = candidate(f, m, t["revision"])
            save(folder / m / (f.parent.name + ".json"), r)
            print(
                m, f.parent.name, r["layout"]["erc"], r["layout"]["error"], flush=True
            )
    save(
        folder / "decisions.json",
        dict(
            old=target,
            lifecycle=a["lifecycle"],
            analysis=rows,
            approved=[],
            scope="Hypothetical same board profile. Neither symbol nor land comparison approves physical fit. Exclude kitted stock.",
        ),
    )
    require(len(rows) >= 2, "alternatives")


def industry():
    r = read("examples/family/industry.json")
    groups = read("examples/component21/industry.json")
    out = []
    for f in r["modules"]:
        items = []
        for m in groups[f["id"]]:
            t = query("inspect", m, detail=True)
            items.append(
                dict(
                    mpn=m,
                    observations=t["attributes"],
                    role_map=t["pin_signature"],
                    package=t["package"],
                    constraints=t["constraints"],
                    contract=t["contract"],
                    models=t["models"],
                    evidence=t["sources"][:2],
                    missing=query("missing", m),
                )
            )
        out.append(
            dict(
                id=f["id"],
                requirement=f["requirement"],
                candidates=items,
                open_checks=f["verification"],
                thermal=f["thermal"],
                status="blocked",
                approved=False,
            )
        )
    save(OUTPUT / "D/modules.json", out)


if __name__ == "__main__":
    import sys

    if len(sys.argv) == 3:
        materialize(*sys.argv[1:])
    else:
        industry()
        run()
        controls()
