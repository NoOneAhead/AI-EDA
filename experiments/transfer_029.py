"""Auxiliary geometry perturbations. No changes to the 35-case denominator."""

from copy import deepcopy
from acceptance_029 import (
    OUT,
    OLD,
    PE,
    requests,
    call,
    inspect,
    encode,
    hashlib,
    save,
    sha,
)


def transforms():
    # Only intrinsic ball geometry, orientation, refdes, fanout targets or board location change.
    inputs = {(k[0], k[1]): q for k, q, _ in requests() if k[2] == 20000}
    for index, (name, layers, angle, flip, dx, dy, pitch, drop) in enumerate(
        [
            ("16", 4, 90, False, 1300, -1400, 800, 0),
            ("20", 4, 180, True, -900, 0, 800, 0),
            ("16", 4, 270, True, 0, 700, 800, 13),
            ("12", 4, 0, False, 0, 0, 900, 0),
            ("16", 6, 90, False, -500, 900, 1000, 0),
            ("20", 6, 0, False, 300, 0, 800, 7),
            ("irregular", 4, 90, False, 400, 500, 800, 0),
            ("20", 8, 270, False, 600, 300, 800, 0),
        ]
    ):
        q = deepcopy(inputs[name, layers])
        board = q["board"]
        part = board["parts"][0]
        package = part["package"]
        part.update(id=f"ASIC{index}", mpn=f"ARRAY{index}", rot=angle, bottom=flip)
        part["at"] = [x + y for x, y in zip(part["at"], [dx, dy])]
        package["body"] = [x * pitch // 800 for x in package["body"]]
        for i, site in enumerate(package["sites"]):
            site[3] = [x * pitch // 800 for x in site[3]]
            if drop and i % drop == 1:
                site[1:3] = ["absent", "missing"]
                del part["bind"][site[0]]
            else:
                part["bind"][site[0]] = f"CH{len(package['sites']) - i:04d}"
        package["sites"].reverse()
        board["probes"] = sorted(part["bind"].values())
        yield q


def main():
    cases = []
    for q in transforms():
        row = dict(digest=hashlib.sha256(encode(q)).hexdigest())
        for name, exe in [("baseline", OLD), ("candidate", PE)]:
            v, t = call(dict(q, detail=True), exe)
            assert v.get("geometry_drc"), str(v)[:240]
            gaps = inspect(q["board"], v["routes"])
            assert gaps == sorted(v["open"]) and v["ok"] == (not gaps)
            assert v["nets"] - v["connected"] == len(gaps)
            row[name] = {
                k: v[k]
                for k in ("nets", "connected", "ok", "via", "expanded", "length_um")
            }
            row[name]["ms"] = t["ms"]
            row[name]["open"] = gaps
        print(
            len(cases),
            row["baseline"]["connected"],
            row["candidate"]["connected"],
            row["candidate"]["nets"],
            flush=True,
        )
        cases.append(row)
    save(OUT / "transfer.json", dict(base=sha(OLD), engine=sha(PE), cases=cases))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires assertions")
    main()
