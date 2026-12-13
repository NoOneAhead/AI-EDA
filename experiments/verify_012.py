"""Independent disk audit, interruption/restart, changed inputs and integrity tests."""

from pathlib import Path
import json, shutil, subprocess, tempfile, time, os, sys
from hashlib import sha256
from boards_012 import b, ROOT, OUT, save, load, job, sealed, cases, run, DESIGNS, task


def inspect_disk(root):
    summary = {}
    for sub in sorted((root / "jobs").iterdir()):
        h, s, e = sealed(sub)
        ids = set()
        seen = set()
        for f in (sub / "objects").iterdir():
            if f.name.endswith(".tmp"):
                continue
            raw = f.read_bytes()
            assert sha256(raw).hexdigest() == f.name
            json.loads(raw)
        for t in h["states"]:
            assert t["id"] not in ids and (not t["parent"] or t["parent"] in ids)
            ids.add(t["id"])
            for key in ["action", "spec", "evidence", "request"]:
                assert (sub / "objects" / t[key]).is_file()
            row = load(sub / "objects" / t["evidence"])
            hard = [c["status"] for c in row["constraints"] if c["hard"]]
            assert t["quality"] == row["quality"]
            assert t["quality"]["eligible"] == (
                len(hard) > 0 and all(v == "pass" for v in hard)
            )
            key = (t["epoch"], t["request"])
            assert key not in seen
            seen.add(key)
        assert h["best"] in ids
        out = root / "cam" / sub.name
        if e["quality"]["eligible"]:
            assert job(sub, op="verify")["match"]
            assert (out / "source.board").read_text(encoding="utf8") == s["source"]
            assert run("manufacturing_verify", out)["status"] == "exact_replay"
        else:
            assert not out.exists()
        summary[sub.name] = dict(
            states=len(ids),
            candidate=e["quality"]["eligible"],
            job=h["job"],
            revision=h["rev"],
        )
    return summary


def adversarial(temp):
    def command(folder, query, lib=ROOT / "library", ok=True):
        r = subprocess.run(
            [b.EXE, "design_job", folder, json.dumps(query)],
            env=dict(os.environ, AIEDA_LIBRARY=str(lib)),
            capture_output=True,
        )
        assert (r.returncode == 0) == ok, (query, r.stdout[:120])
        return json.loads(r.stdout)

    # Interrupt a real production search immediately after observing a published state.
    test = dict(cases())["probe-f405"]
    d = temp / "kill"
    job(d, op="create", input=test)
    p = subprocess.Popen(
        [b.EXE, "design_job", d, '{"op":"run","first":true}'],
        env=dict(os.environ, AIEDA_LIBRARY=str(ROOT / "library")),
        stdout=subprocess.PIPE,
    )
    try:
        end = time.monotonic() + 60
        while (
            not (d / "revisions/00000002.json").exists()
            and time.monotonic() < end
            and p.poll() is None
        ):
            time.sleep(0.002)
        assert p.poll() is None
    finally:
        if p.poll() is None:
            p.kill()
        p.wait()
    old = sealed(d)[0]
    assert len(old["states"]) == 1
    done = job(d, op="resume", first=True)
    cold = job(temp / "cold", op="create", input=test, run=True, first=True)
    assert done["candidate"] == cold["candidate"] and done["metrics"] == cold["metrics"]
    assert job(d, op="verify")["match"]
    d = temp / "snapshot"
    lib = temp / "library"
    shutil.copytree(ROOT / "library", lib)
    intent = dict(cases())["tiny-economy"]
    r = job(d, op="create", input=intent, run=True, first=True)
    assert command(d, {}, lib)["candidate"] == r["candidate"]
    path = lib / "job/heights.json"
    meta = path.stat()
    path.write_bytes(path.read_bytes().replace(b"1750", b"1751"))
    os.utime(path, ns=(meta.st_atime_ns, meta.st_mtime_ns))
    for op in ["inspect", "resume", "verify", "export"]:
        assert command(d, dict(op=op), lib)["status"] == "stale"
    # Tamper, recalculate the local object hash AND the most recent revision hash.
    # A cold run must still detect fabricated observations.
    h, s, e = sealed(d)
    e["graph"]["routes_sha256"] = "0" * 64
    raw = json.dumps(e, separators=(",", ":")).encode()
    blob = sha256(raw).hexdigest()
    (d / "objects" / blob).write_bytes(raw)
    file = sorted((d / "revisions").glob("*.json"))[-1]
    obj = load(file)
    obj["head"] = obj["head"].replace(r["evidence"], blob)
    obj["seal"] = sha256(obj["head"].encode()).hexdigest()
    save(file, obj)
    tampered = command(d, {"op": "verify"}, ok=False)
    assert "cold evidence mismatch" in tampered["error"], tampered
    return dict(
        interrupted_at=old["rev"],
        resumed=done["candidate"],
        matched_cold=True,
        same_size_same_timestamp_change="stale",
        resealed_route_digest=tampered["error"],
    )


def main(root):
    records = inspect_disk(root)
    with tempfile.TemporaryDirectory() as folder:
        challenges = adversarial(Path(folder))
    save(root / "integrity.json", dict(results=records, challenges=challenges))
    print(len(records), challenges)


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else OUT)
