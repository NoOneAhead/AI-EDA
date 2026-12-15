"""Compare freshly synthesized launches, including the eight 0.33 trials."""

from pathlib import Path
import hashlib
import os

from cam_022 import verify
from common_024 import EXE, deepcopy, enc, read, run, save, sha
from library_023 import entries
from link_032 import alternating

SOURCE = Path("examples/acceptance/usb.json")
OUT = Path(os.getenv("CORRIDOR_OUT", "build/s34/link/replay"))
OLD = os.getenv("CORRIDOR_BASE")
MID = os.getenv("CORRIDOR_MID")


def cases():
    shifts = (0, -2500, -2400, -2700, -2100)
    for flip in [False, True]:
        for delta in shifts:
            for turns in range(4):
                original = not flip and (turns == 0 or delta == -2400)
                yield original, delta, turns, flip


def build(delta, turns, flip):
    b = alternating(4000, True)
    b.update(through_um=[340, 300, 600], min_finished_um=250, dielectric=[75, 578, 75])
    c = b["coupled"][0]
    c.update(free=8000, transitions=2, via_pitch_um=1000)
    next(p for p in b["parts"] if p["id"] == "X1")["at"][1] += delta
    if flip:
        n = len(b["copper"])
        b["planes"] = {str(n + 1 - int(k)): v for k, v in b["planes"].items()}
        c["reference"] = n + 1 - c["reference"]
        for p in b["parts"]:
            p["bottom"] = not p.get("bottom", False)
            p["rot"] = (-p.get("rot", 0)) % 360
            p["at"][0] = b["size"][0] - p["at"][0]
        for a, _ in b["npth"]:
            a[0] = b["size"][0] - a[0]
    for _ in range(turns):
        for p in b["parts"]:
            x, y = p["at"]
            p.update(at=[b["size"][1] - y, x], rot=(p.get("rot", 0) + 90) % 360)
        for pt, _dia in b["npth"]:
            x, y = pt
            pt[:] = [b["size"][1] - y, x]
        b["size"] = b["size"][::-1]
    return dict(
        op="solve",
        solver="link",
        board=b,
        detail=True,
        link=dict(read(SOURCE)["link"], full_trunk=True),
    )


def measure(q, exe, folder):
    b = q["board"]
    spec = b["coupled"][0]
    r = run(q, strict=False, exe=exe)
    save(folder / "response.json", r)
    assert "error" not in r, r
    row = dict(
        ok=r["ok"],
        expanded=r["expanded"],
        errors=r["errors"],
        response_sha256=sha(folder / "response.json"),
    )
    assert r["expanded"] == sum(x["expanded"] for x in r["diagnostic"]["net"].values())
    assert all(x["expanded"] <= b["budget"] for x in r["diagnostic"]["net"].values())
    if r["ok"]:
        emitted = run(q, folder / "cam", exe=exe)
        assert emitted["routes"] == r["routes"] and emitted["ok"]
    assert r["ok"] == (folder / "cam").exists()
    check = run(
        dict(op="check", board=b, routes=r["routes"], link=q["link"], detail=True),
        exe=exe,
    )
    assert (
        check["open"] == r["open"] and check["ok"] == r["ok"] and check["geometry_drc"]
    )
    if not r["ok"]:
        assert r["open"] or not r["link"]["ok"]
        return row
    assert check["link"]["metrics"] == r["link"]["metrics"]
    pair = r["link"]["pairs"][0]
    g = r["coupled"][0]
    assert len(pair["transitions"]) == spec["transitions"] == 2
    assert (
        max(pair["stub_um"]) <= spec["max_stub_um"]
        and g["uncoupled_max_um"] <= spec["free"]
    )
    assert g["skew_um"] <= spec["skew"]
    expected_layer = 2 if spec["reference"] == 3 else 3
    for corner in pair["corners"]:
        v = corner["full_trunk"]
        assert v["ok"]
        plane = next(ref for ref in v["references"] if ref["kind"] == "local_ground")
        assert (
            plane["reference_layer"] == expected_layer
            and plane["verified_interior_um"] > 0
        )
    cam = verify(folder / "cam", b, r["routes"], entries())
    assert cam["status"] == "consistent"
    row.update(geometry=g, cam=cam, strict=r["link"]["metrics"]["full_trunk"])
    return row


def limits():
    rows = []
    source = build(-2700, 0, False)
    for key, bound in [
        ("board_limit", 0),
        ("board_limit", 1),
        ("board_limit", 20),
        ("max_stub_um", 100),
        ("free", 100),
        ("stitch", 50),
    ]:
        q = deepcopy(source)
        if key == "board_limit":
            q[key] = bound
        else:
            q["board"]["coupled"][0][key] = bound
        r = run(q, strict=False)
        assert "error" not in r and not r["ok"], (key, bound, r.get("error"))
        if key == "board_limit":
            assert r["expanded"] <= bound
        rows.append(
            dict(
                key=key,
                bound=bound,
                open=r["open"],
                errors=r["errors"],
                expanded=r["expanded"],
            )
        )
    return rows


def main():
    runs = {"current": EXE}
    if OLD:
        runs["baseline"] = Path(OLD).resolve()
    if MID:
        runs["direction"] = Path(MID).resolve()
    data = dict(
        engines={k: sha(v) for k, v in runs.items()},
        cases=[],
        qualified=False,
        measured=False,
    )
    for original, delta, turns, flip in sorted(cases(), key=lambda p: not p[0]):
        q = build(delta, turns, flip)
        folder = OUT / f"{'back' if flip else 'top'}-{turns}-{delta}"
        save(folder / "query.json", q)
        row = dict(
            original=original,
            shift_um=delta,
            rotation=turns * 90,
            flip=flip,
            input_sha256=hashlib.sha256(enc(q)).hexdigest(),
        )
        for k, exe in runs.items():
            if not original and k != "current":
                continue
            row[k] = measure(q, exe, folder / k)
        data["cases"].append(row)
        save(OUT / "evidence.json", data)
        print(
            folder.name,
            [(k, row[k]["ok"], row[k]["expanded"]) for k in runs if k in row],
            flush=True,
        )
    original = [r for r in data["cases"] if r["original"]]
    assert len(original) == 8
    data["original"] = {k: sum(r[k]["ok"] for r in original) for k in runs}
    data["other"] = sum(r["current"]["ok"] for r in data["cases"] if not r["original"])
    data["rejections"] = limits()
    save(OUT / "evidence.json", data)
    print("Original eight", data["original"], "other 32", data["other"], flush=True)
    assert data["original"]["current"] == len(original)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("checks require assertions")
    main()
