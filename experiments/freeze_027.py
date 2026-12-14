"""Immutable core and design generator before a requirements-only migration."""

from system_027 import *
from common_024 import EXE


def lock():
    files = [
        Path("Cargo.toml"),
        Path("Cargo.lock"),
        *Path("src").rglob("*.rs"),
        *(
            Path("experiments") / f"{k}_027.py"
            for k in [
                "freeze",
                "system",
                "boards",
                "cycles",
                "engineering",
                "fields",
                "reference",
                "half",
            ]
        ),
        *LIB.glob("*"),
        P / "requirements.json",
        P / "assembly.json",
        P / "faults.json",
        P / "budget.json",
        *Path("library/power/dynamic26").glob("*.json"),
    ]
    return dict(engine=sha(EXE), files={p.as_posix(): sha(p) for p in sorted(files)})


def action():
    target = O / "freeze-before.json"
    if target.exists():
        assert read(target) == lock()
    else:
        save(target, lock())
    req = read(P / "requirements.json")
    changes = read(P / "F.json")
    assert changes.keys() <= req.keys() and "peak_a" in changes
    r = dict(req, **changes)
    gate = read(O / "E/selected.json")["gate_ohm"]
    z = migrate(r, O / "F", gate)
    after = lock()
    assert read(target) == after
    save(O / "freeze-after.json", after)
    s = read(O / "F/system.json")
    before = read(P / "assembly.json")["boards"][0]
    a = s["boards"][0]
    save(
        O / "F/changes.json",
        dict(
            requirements=changes,
            added={k: v for k, v in a["bom"].items() if k not in before["bom"]},
            fixed=a["ports"] == before["ports"],
            history=z,
        ),
    )


if __name__ == "__main__":
    action()
