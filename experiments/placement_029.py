"""Replay the unchanged bank-4 failure and compare placement on fixed nets.

The graph runs are explicit alternatives, never substituted into the archive.
Only the selected mode changes. CLI errors and routing failures stay in the report.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
BANK = ROOT / "output/v0.28.0/G/trials/bank4/system.json"


def request(exe, op, data):
    proc = subprocess.run(
        [exe, op, "-"],
        cwd=ROOT,
        env=dict(os.environ, AIEDA_LIBRARY=str(ROOT / "library")),
        input=data,
        capture_output=True,
        timeout=300,
    )
    if proc.returncode not in (0, 1):
        raise RuntimeError((proc.returncode, proc.stderr))
    result = json.loads(proc.stdout)
    if proc.returncode and "error" not in result:
        raise RuntimeError(result)
    return result


def chains(n):
    """Independent series chains, all pads automatic, no regions or templates."""
    code = [
        "board chains = rect(40mm,30mm) | layers(2)",
        "rules grid=0.2mm gap=0.2mm width=0.2mm strategy=balanced angles=45",
    ]
    for j in range(4):
        for i in range(n):
            code.append(f'R{i}_{j} = part("R0805", "1k") | auto()')
    ends = []
    for i in range(n):
        for j in range(3):
            code.append(f"net V{i}_{j} = [R{i}_{j}.2,R{i}_{j+1}.1]")
        ends += [f"R{i}_0.1", f"R{i}_3.2"]
    code.append("nc = [" + ",".join(ends) + "]")
    return "\n".join(code)


def sample(exe, text):
    data = text.encode()
    placement = request(exe, "place", data)
    if placement["status"] != "placed":
        return dict(placed=False, error=placement)
    result = request(exe, "profile", data)
    row = dict(
        placed=True,
        routed=result["status"] == "pass",
        parts=len(placement["parts"]),
        pads=placement["pads"],
        nets=placement["nets"],
        poses_sha256=hashlib.sha256(
            json.dumps(placement["parts"], sort_keys=True).encode()
        ).hexdigest(),
    )
    if not row["routed"]:
        return dict(**row, error=result)
    v = result["result"]
    if v["constraints"]["hard"] != "pass" or v["nets"] != row["nets"]:
        raise AssertionError(v)
    return dict(
        **row,
        length_um=v["length_um"],
        vias=v["vias"],
        nodes=v["cost"]["nodes"],
        attempts=v["cost"]["attempts"],
        placement_ns=result["metrics"]["placement_ns"],
        routing_ns=result["metrics"]["routing_ns"],
    )


def replay(before, after):
    raw = BANK.read_bytes()
    q = json.loads(raw)
    old = request(before, "hdi", raw)
    if old != json.loads(BANK.with_name("erc.json").read_bytes()):
        raise AssertionError("wrong baseline or changed input")
    current = request(after, "hdi", raw)
    if not current.get("ok") or current.get("violations") != 0:
        raise AssertionError(current)
    rows = []
    jobs = [("G26/" + b["id"], b["text"]) for b in q["boards"]]
    for name in ("analog", "mcu"):
        jobs.append((name, (ROOT / "examples" / (name + ".board")).read_text("utf8")))
    for n in (2, 4, 6):
        jobs.append((f"chains{n}", chains(n)))
    for name, text in jobs:
        base = sample(before, text)
        new = sample(after, text)
        trial = sample(after, text.replace("rules ", "rules placement=graph ", 1))
        if base.get("placed") and base["poses_sha256"] != new.get("poses_sha256"):
            raise AssertionError((name, "default placement changed", new))
        rows.append(
            dict(
                name=name,
                sha256=hashlib.sha256(text.encode()).hexdigest(),
                before=base,
                current=new,
                graph=trial,
            )
        )
    return dict(
        all_routed=all(r[k].get("routed", False)
                       for r in rows for k in ("current", "graph")),
        input_sha256=hashlib.sha256(raw).hexdigest(),
        engines={k: hashlib.sha256(p.read_bytes()).hexdigest()
                 for k, p in (("before", before), ("after", after))},
        before=old,
        current=current,
        cases=rows,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, default=ROOT / "build/s29/base.exe")
    parser.add_argument("--after", type=Path, default=ROOT / "dist/aieda.exe")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = replay(args.before.resolve(), args.after.resolve())
    report = json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n"
    if args.out:
        args.out.write_text(report, encoding="utf8")
    else:
        print(report, end="")
    if not result["all_routed"]:
        raise SystemExit("unrouted board, see recorded error in report")
