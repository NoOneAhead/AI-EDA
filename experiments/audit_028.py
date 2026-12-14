"""Read-only audit for the full Windows archive. Python 3.11+, standard library."""

import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import subprocess
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
O = ROOT / "output/v0.28.0"
P = ROOT / "examples/repair28"


def read(name):
    return json.loads(Path(name).read_bytes())


def digest(p):
    with p.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def main():
    if not __debug__:
        raise RuntimeError("requires assertions")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--source",
        type=Path,
        help="locally rebuilt engine, verify numerical equivalence instead of executable digest",
    )
    cli.add_argument("--waves", type=Path)
    cli.add_argument(
        "--all",
        action="store_true",
        help="re-solve the decks and historical thermal contacts in replication/",
    )
    cli.add_argument("--jobs", type=int, default=3)
    args = cli.parse_args()

    def local(k):
        p = (ROOT / k).resolve(strict=True)
        assert p.is_relative_to(ROOT)
        return p

    def request(q):
        a = subprocess.run(
            [exe, "hdi", "-"],
            cwd=ROOT,
            input=json.dumps(q, separators=(",", ":")).encode(),
            capture_output=True,
            timeout=1200,
            env=dict(os.environ, AIEDA_LIBRARY=str(ROOT / "library")),
        )
        return json.loads(a.stdout)

    exe = (args.source or ROOT / "dist/aieda.exe").resolve()
    manifest = read(O / "inventory.json")
    assert args.source or digest(exe) == manifest["engine"]
    assert subprocess.check_output([exe, "-V"]).strip() == b"aieda 0.28.0"
    for k, h in manifest["files"].items():
        p = local(O / k)
        assert p.is_relative_to(O) and digest(p) == h, k
    assert read(O / "freeze-before.json") == read(O / "freeze-after.json")
    for k, h in read(O / "freeze-before.json")["files"].items():
        if (ROOT / k).is_file():
            assert digest(local(k)) == h, k
    for p in ("F", "F/revised", "F/follow", "G"):
        d = O / p
        assert request(read(d / "system.json")) == read(d / "erc.json")
        f = read(d / "faults.json")
        assert request(f["request"]) == f["result"]
        if (d / "requirements.json").is_file():
            q = read(d / "requirements.json")
            assert all(
                digest(local(path)) == expected
                for path, expected in q["evidence"]["index"].items()
            )
            assert request(q) == read(d / "verification.json")
    for k in ["original", "thick"]:
        q = dict(
            op="sample_audit",
            expected=648 if k == "original" else 1080,
            accuracy_a=0.1,
            points=read(O / f"A/{k}.json"),
            detail=True,
        )
        v = request(q)["summary"]
        before = read(O / "A/audit.json")[k]
        assert all(
            v[key] == before[key]
            for key in ("total", "valid", "combined", "simultaneous", "rejected")
        )
    q = read(P / "repair.json")
    steps = request(q)["branches"]
    assert steps
    for x in steps:
        after = request(
            dict(
                op="repair", state=q["state"], transaction=x["transaction"], detail=True
            )
        )
        assert after["state"] == x["state"]
        before = request(
            dict(
                op="repair",
                state=after["state"],
                transaction=after["rollback"],
                detail=True,
            )
        )
        assert before["state"] == q["state"]
    if args.waves:
        m = read(O / "traces.json")
        assert digest(args.waves) == m["sha256"]
        with ZipFile(args.waves) as z:
            assert len(z.namelist()) == len(m["files"]) + len(m["companion"])
            for k, h in {
                **{k: x["sha256"] for k, x in m["files"].items()},
                **m["companion"],
            }.items():
                assert (
                    hashlib.sha256(
                        z.read((O / k).relative_to(ROOT).as_posix())
                    ).hexdigest()
                    == h
                )
    print(
        "Verified",
        len(manifest["files"]),
        "files. Engineering outcome",
        read(O / "verification.json")["summary"]["status"],
        flush=True,
    )
    if args.all:

        def test(x):
            p = local(x["path"])
            if p.is_file():
                ref = read(p)
                a = request(ref["request"])["results"][0]
                assert all(
                    a[k] == ref["result"]["results"][0][k]
                    for k in ["metrics", "temperature_c", "observation"]
                ), p
            else:
                new = request(read(p / "request.json"))
                old = read(p / "result.json")
                assert all(
                    new[k] == old[k] for k in ["revision", "peaks_v", "gates_v", "ok"]
                ), p
                assert (
                    new["cycle"]["ledger"] == old["cycle"]["ledger"]
                    and new["sampling"]["filters"] == old["sampling"]["filters"]
                ), p
            print(p.relative_to(ROOT), flush=True)

        with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
            for f in sorted((O / "replication").glob("*.json")):
                list(pool.map(test, read(f)["rows"]))


if __name__ == "__main__":
    main()
