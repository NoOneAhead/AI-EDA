"""Audit frozen legacy gate ablations, retaining each measured duration."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

from common_024 import sha, save
from thermal_gate_055 import read


def split(rows):
    copy = deepcopy(rows)
    times = []
    if not isinstance(copy, list) or not copy:
        raise ValueError("empty ablation")
    for deck in copy:
        trials = deck["trials"]
        if [t["gate"] for t in trials] != [12, None]:
            raise ValueError("cutoff order")
        if deck["nets"] * deck["budget"] != deck["cap"]:
            raise ValueError("changed limit")
        for trial in trials:
            us = trial.pop("search_us")
            if type(us) is not int or us <= 0:
                raise ValueError("invalid runtime")
            if not 0 <= trial["expanded"] <= deck["cap"]:
                raise ValueError("node budget")
            times.append(us)
    return copy, times


def compare(reference, release, debug):
    entries = {}
    problem = None
    behavior = None
    for key, folder in [
        ("previous", reference),
        ("release", release),
        ("debug", debug),
    ]:
        source = folder / "ablation-input.json"
        answer = folder / "ablation-result.json"
        ident = sha(source)
        rows, times = split(read(answer))
        if len(rows) != len(read(source)):
            raise ValueError("ablation size")
        if problem is None:
            problem, behavior = ident, rows
        if ident != problem or rows != behavior:
            raise ValueError("ablation input or deterministic result changed")
        entries[key] = dict(sha256=sha(answer), search_us=times)
    return dict(
        input_sha256=problem,
        cases=behavior,
        executions=entries,
        scope="Compare all fields except the measured search_us. Preserve open nets. Timings across build profiles do not measure a speedup.",
    )


if __name__ == "__main__":
    p = ArgumentParser()
    for flag in ("previous", "release", "debug", "out"):
        p.add_argument("--" + flag, required=True, type=Path)
    args = p.parse_args()
    if args.out.exists():
        raise SystemExit("requires fresh output")
    save(args.out, compare(args.previous, args.release, args.debug))
