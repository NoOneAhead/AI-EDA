"""Recompute a fresh board pilot, diagnosis and rebuilt graph sequentially."""

import argparse
from pathlib import Path
from time import perf_counter
from common_024 import run, save, sha
from channel_gate_059 import review, need, inputs, unsigned, bind, flux
from thermal_gate_055 import read

NAMES = ("pilot", "diagnostic", "rebuilt")


def queries(pkg, count=1, pitch=500, h=7):
    src, _, peak = flux.source(pkg)
    old = flux.requests(src, peak, pitch, h)[0]
    first = bind(unsigned(old, face_copper=True, wall_anchor=True))
    return inputs(first, count)


def verify(pkg, folder, exe=None, count=1, pitch=500, h=7):
    expected = queries(pkg, count, pitch, h)
    manifest = read(folder / "manifest.json")
    need(
        manifest["board_receipt"] == sha(pkg / "receipt.json")
        and sha(pkg / "source.json") == manifest["source"],
        "board binding",
    )
    if exe is not None:
        need(sha(exe) == manifest["engine"], "engine drift")
    paths = [folder / name for name in NAMES]
    for name, q, p in zip(NAMES, expected, paths, strict=True):
        item = manifest["files"][name]
        need(
            sha(p / "req.json") == item["request"]
            and sha(p / "res.json") == item["response"]
            and flux.digest(q) == flux.digest(read(p / "req.json")),
            "artifact mismatch",
        )
    return dict(
        engine=manifest["engine"],
        manifest=sha(folder / "manifest.json"),
        **review(pkg, paths),
    )


def execute(pkg, folder, exe, count=1, pitch=500, h=7):
    expected = queries(pkg, count, pitch, h)
    token = sha(exe)
    result = dict(
        engine=token,
        board_receipt=sha(pkg / "receipt.json"),
        source=sha(pkg / "source.json"),
        files={},
    )
    folder.mkdir(parents=True, exist_ok=False)
    for name, q in zip(NAMES, expected, strict=True):
        p = folder / name
        save(p / "req.json", q)
        start = perf_counter()
        answer = run(q, strict=False, exe=exe)
        elapsed = perf_counter() - start
        save(p / "res.json", answer)
        print(
            name,
            answer.get("status"),
            answer.get("max_rise_k"),
            round(elapsed, 3),
            flush=True,
        )
        need(
            sha(exe) == token
            and answer.get("basis") == q["conditions"]["basis"]
            and answer.get("converged") is True,
            "solver or condition mismatch",
        )
        result["files"][name] = dict(
            request=sha(p / "req.json"), response=sha(p / "res.json")
        )
    save(folder / "manifest.json", result)
    report = verify(pkg, folder, exe, count, pitch, h)
    save(folder / "gate.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    parser.add_argument("pkg", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--pitch", type=int, default=500)
    parser.add_argument("--h", type=int, default=7)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    mode = verify if args.offline else execute
    report = mode(
        args.pkg, args.folder, args.exe.resolve(), args.count, args.pitch, args.h
    )
    if args.offline:
        need(
            flux.digest(read(args.folder / "gate.json")) == flux.digest(report),
            "saved review mismatch",
        )
    row = report["comparison"]
    print(
        report["board"],
        row["rebuild"],
        row["ids"],
        row.get("delta_k"),
        len(report["controls"]),
    )
