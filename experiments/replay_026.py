"""Read-only A–F replay with only the Python standard library and the Windows binary."""

import sys, os, json, subprocess, hashlib
from pathlib import Path


def replay():
    root = Path(__file__).resolve().parents[1]
    exe = Path(os.getenv("AIEDA_EXE", root / "dist/aieda.exe")).resolve()
    out = root / "output/v0.26.0"

    def get(name):
        return json.loads((out / name).read_bytes())

    def sha(p):
        return hashlib.sha256(p.read_bytes()).hexdigest()

    inv = get("inventory.json")
    assert sha(exe) == inv["engine"]
    for name, h in inv["files"].items():
        assert sha(out / name) == h, name
    assert get("freeze-before.json") == get("freeze-after.json")

    def call(q):
        r = subprocess.run(
            [exe, "hdi", "-"],
            input=json.dumps(q).encode(),
            cwd=root,
            capture_output=True,
            timeout=600,
            env=dict(os.environ, AIEDA_LIBRARY=str(root / "library")),
        )
        if r.returncode:
            raise RuntimeError((r.returncode, r.stdout[:150], r.stderr[:150]))
        return json.loads(r.stdout)

    for name in "ABCDEF" if "--all" in sys.argv else "AEF":
        q = json.loads((root / f"examples/field26/{name}.json").read_bytes())
        a = call(q)
        if name == "A":
            assert a == get("A/ports.json")
        if name == "B":
            assert (
                a["metrics"]
                == get("B/models.json")[q["mpn"]]["rows"][1]["dpt"]["metrics"]
            )
        if name == "C":
            assert a == get("C/screen.json")
        if name == "D":
            assert (
                a["sampling"]["filters"]
                == get("D/base/0/result.json")["sampling"]["filters"]
            )
        if name == "E":
            assert a == get("E/analog.json")
        if name == "F":
            assert a == get("F/check.json")["rows"][1]["field"]
        print(name, "matches recorded results", "engineering ok =", a["ok"])
    print("Verified", len(inv["files"]), "files. Offline calculation only.")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    replay()
