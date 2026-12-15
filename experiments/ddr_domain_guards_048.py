"""Exercise rejection before fallback to other solvers or non-routing operations."""

import argparse
from pathlib import Path

from common_024 import read, run, save, sha


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    original = read(args.request)
    assert (
        original["op"] == "solve"
        and original["solver"] == "bus"
        and original["bus_domains"]["references"]
    )
    q = original | {"board_limit": 0}
    tests = [
        ("adaptive", q | {"solver": "adaptive"}),
        ("mixed", q | {"solver": "mixed"}),
        ("check", q | {"op": "check", "routes": []}),
        ("repair", q | {"op": "repair"}),
        ("no_solver", {k: v for k, v in q.items() if k != "solver"}),
        ("no_op", {k: v for k, v in q.items() if k != "op"}),
    ]
    errors = {}
    exe = args.exe.resolve()
    for key, payload in tests:
        outcome = run(payload, exe=exe, strict=False)
        err = outcome.get("error")
        assert "bus_domains needs op=solve and solver=bus" in str(err), (key, err)
        errors[key] = err
    for key, options in [
        ("cluster", {"bus_access": "cluster"}),
        ("reserve", {"bus_access": "reserve"}),
        ("no_recover", {"bus_recover": False}),
        ("empty_reference", {"bus_domains": {"references": [""]}}),
        ("not_a_list", {"bus_domains": {"references": None}}),
        ("non_string", {"bus_domains": {"references": [1]}}),
        ("control_plane", {"bus_control_layer": int(next(iter(q["board"]["planes"])))}),
    ]:
        err = run(q | options, exe=exe, strict=False).get("error")
        assert err, key
        errors[key] = err
    valid = run(q, exe=exe, strict=False)
    assert (
        valid["expanded"] == 0
        and not valid["ok"]
        and valid["diagnostic"]["domains"]["reference_ok"] is False
    )
    save(args.out, dict(request_sha=sha(args.request), exe_sha=sha(exe), errors=errors))
    print(len(errors), "declarations rejected, zero-budget positive control evaluated")


if __name__ == "__main__":
    main()
