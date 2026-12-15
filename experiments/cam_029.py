"""Re-export a frozen placement failure. Verify connectivity, stack, side, holes and mating."""

import tempfile
import sys
from pathlib import Path

from acceptance_029 import BASE, OUT, OLD, PE, read, save, sha
from common_024 import run
from cam_028 import inspect


def recover(src, label):
    request = read(src)
    first = None
    if label == "bank4":
        first = run(request, strict=False, exe=OLD)
        assert first == read(src.with_name("erc.json")), first
    summary = run(request, exe=PE)
    assert summary["ok"] and not summary.get("qualified")
    rows, sites = [], []
    OUT.mkdir(exist_ok=True, parents=True)
    for n, decl in enumerate(request["boards"]):
        reverse = (
            [ref for ref in decl["bom"] if ref.startswith("CBUS")]
            if decl["id"] == "power"
            else [x["name"] for x in request["links"]]
        )
        q = dict(
            op="power_board",
            text=decl["text"],
            plating_um=decl["plating_um"],
            mounting=dict(tht_bottom=reverse),
            detail=True,
        )
        with tempfile.TemporaryDirectory(dir=OUT) as td:
            cam = Path(td) / "cam"
            answer = run(q, cam, exe=PE)
            assert answer["revision"] == summary["boards"][n]["revision"]
            data = read(cam / "physical.json")
            assert data == answer["ir"]
            review = inspect(cam, reverse)
            pins = {r[0]: r[1] for r in data["pads"] if r[1]}
            assert pins == {k: v for k, v in decl["expected"].items() if v}, (
                list(pins.items())[:2],
                len(pins),
                len(decl["expected"]),
            )
            sites.append({r[0]: r[1:3] for r in data["pads"]})
            hashes = {p.name: sha(p) for p in sorted(cam.iterdir()) if p.is_file()}
            required = [k for k in pins.values() if not k.startswith("~")]
            assert len(set(required)) == review["copper"]["nets"]
            rows.append(
                dict(
                    board=decl["id"],
                    revision=answer["revision"],
                    cam=hashes,
                    pins=len(pins),
                    required=len(required),
                    nc=len(pins) - len(required),
                    nets=len(set(required)),
                    review=review,
                )
            )
            print(decl["id"], review["placement"], len(pins), len(hashes), flush=True)
    links = [p for conn in request["links"] for p in conn["map"]]
    assert links and rows[0]["review"]["holes"] == rows[1]["review"]["holes"]
    for p in links:
        x = sites[0][p["left"]]
        assert x == sites[1][p["right"]] and x[0] == p["net"]
    save(
        OUT / f"{label}.json",
        dict(
            source=sha(src),
            previous=first,
            engine=sha(PE),
            boards=rows,
            mates=len(links),
            qualified=False,
            measured=False,
        ),
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires assertions")
    recover(BASE / "G/trials/bank4/system.json", "bank4")
    if len(sys.argv) == 2:
        recover(Path(sys.argv[1]), "remapped")
