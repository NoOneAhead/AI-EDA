"""Exercise all ordered inputs through the local executable; no hardware access."""

import argparse
import json
from pathlib import Path
import subprocess
from itertools import product

import sensor_parts_044 as sp


def run(executable, raw, book, q):
    process = subprocess.run(
        [str(executable), "hdi", "-"],
        input=json.dumps(q, allow_nan=False).encode(),
        capture_output=True,
        timeout=30,
    )
    answer = json.loads(process.stdout, object_pairs_hook=sp.dt.unique)
    sp.require(
        "error" not in answer and process.returncode == 0, "REPLAY", answer.get("error")
    )
    f = raw["interfaces"]["frontend"]
    op, rows = sp.candidates(q, book, f)
    ok = sp.compare(q, answer, op, rows, book, f)
    row = dict(
        query=q, sha256=sp.dt.json_hash(answer), status=answer["status"], feasible=ok
    )
    if ok:
        out = dict(unknown=[])
        sp.bind(q, answer, book, rows, out)
        row.update(
            counts=out["counts"], worst_fraction=answer["input_error"]["worst_fraction"]
        )
    else:
        row.update(problems=answer["problems"])
    return row


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--exe", type=Path, required=True)
    p.add_argument("--book", type=Path, default=Path("library/sensor/parts.json"))
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    raw, book, hashes, _ = sp.load(a.book)
    base = dict(
        op="sensor_interface",
        size_um=[80000, 55000],
        layers=4,
        supply_v=5,
        input_tolerance=0.05,
        min_bits=16,
        rate_hz=20,
        logic_v=3.3,
        max_error_fraction=0.01,
        max_reference_pp_mv=1,
        ambient_c=[0, 45],
        stage="netlist",
        detail=True,
    )
    current = dict(kind=sp.INPUT_I, compliance_v=4)
    voltage = dict(kind=sp.INPUT_V, source_ohm=100, min_input_ohm=50000)
    rows = []
    for n in range(1, 5):
        for kinds in product((current, voltage), repeat=n):
            record = run(a.exe, raw, book, dict(base, inputs=list(kinds)))
            sp.require(record["feasible"], "UNEXPECTED_FAILURE", kinds)
            rows.append(record)
    bad = []
    for change in [
        dict(inputs=[dict(current, compliance_v=2)]),
        dict(inputs=[dict(voltage, min_input_ohm=200000)]),
        dict(inputs=[dict(voltage, source_ohm=5000)]),
        dict(inputs=[current, voltage], max_error_fraction=0.001),
    ]:
        record = run(a.exe, raw, book, base | change)
        sp.require(
            not record["feasible"] and record["status"] == "sensor_constraints",
            "UNEXPECTED_ACCEPT",
            change,
        )
        bad.append(record)
    a.out.parent.mkdir(exist_ok=True, parents=True)
    sp.dt.save(
        a.out,
        dict(
            schema="sensor-input-matrix/1",
            exe_sha256=sp.digest(a.exe),
            sources=hashes,
            ordered_inputs=rows,
            infeasible=bad,
            route_tested=False,
            qualified=False,
            measured=False,
        ),
    )
    print(json.dumps(dict(checked=len(rows), rejected=len(bad), stage="netlist")))


if __name__ == "__main__":
    main()
