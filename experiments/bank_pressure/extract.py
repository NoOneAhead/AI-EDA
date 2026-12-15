"""Collect only public fit trials' final post-access copper matrices.
The single zero-current observation per conductor is NOT the PI analysis.
"""

from pathlib import Path
from hashlib import sha256
import json
import sys
import os
import subprocess

if __package__:
    from .bank import need
    from .selection import select, blocked, canon as dump
else:
    from bank import need
    from selection import select, blocked, canon as dump


def sha(p):
    return sha256(p.read_bytes()).hexdigest()


def write(file, data):
    file.write_text(
        json.dumps(data, sort_keys=True, allow_nan=False, indent=2, ensure_ascii=False)
        + "\n",
        encoding="utf8",
    )


def read(file):
    return json.loads(file.read_bytes())


def binding(src, t, row, book):
    need(row["status"] == "ROUTED_GEOMETRY_ONLY", "not routed")
    ac = row["access"]
    need(
        sha256(dump(ac["routes"])).hexdigest() == row["review"]["routes_sha256"],
        "post-access routes",
    )
    need(sha256(dump(t)).hexdigest() == row["trial"], "trial digest")
    need(ac["ok"] and not ac["open"] and row["review"]["key"] == ac["key"], "access")
    need(
        ac["fixture"] == src["fixture"]
        and not ac["missing"]
        and set(src["board"]["probes"]) <= set(ac["board"]["probes"]),
        "probe or fixture drift",
    )
    board = ac["board"]
    nets = t["schematic"]["nets"]
    pin_net = {p: n for n, pins in nets.items() for p in pins}
    parts = {p["id"]: p for p in board["parts"]}
    need(
        len(parts) == len(board["parts"])
        and sum(map(len, nets.values())) == len(pin_net),
        "duplicate",
    )
    need(
        pin_net
        == {f"{k}.{i}": n for k, v in parts.items() for i, n in v["bind"].items() if n},
        "identity",
    )
    ground = board["ground"]
    stages = t["power_banks"]
    audit = src["supply_audit"]
    domains = audit["domains"]
    old_inputs = [d for d in domains if d["net"] not in stages]
    [vin] = {d["net"] for d in old_inputs}
    [source] = {tuple(d["source"]) for d in old_inputs}
    need(pin_net[source[0]] == vin and pin_net[source[1]] == ground, "connector")
    old_loads = [d for d in domains if d["net"] in stages]
    need(
        len(stages) == len(old_inputs)
        and len({s["id"] for s in stages.values()}) == len(stages),
        "stage identity",
    )
    for rail, stage in stages.items():
        owner = stage["id"]
        part = parts[owner]
        need(
            part["mpn"] == stage["mpn"] and stage["transfer_count"] == 1,
            "physical source",
        )
        groups = stage["ports"]
        card = book["parts"][stage["mpn"]]["limits"]
        need(stage["source_v"] == card["output_v"], "rail voltage")
        expected = {
            k: [f"{owner}.{p}" for p in pins]
            for k, pins in card["terminal_groups"].items()
        }
        need(groups == expected, "package membership")
        for kind, n in [
            ("input", vin),
            ("enable", vin),
            ("output", rail),
            ("ground", ground),
        ]:
            need(all(pin_net[p] == n for p in groups[kind]), "wrong terminal net")
        need(set(groups["open"]) <= set(t["schematic"]["nc"]), "NC")
        need(
            {k for k in nets[rail] if t["roles"][k].startswith("source")}
            == set(groups["output"]),
            "driver set",
        )
        need(
            abs(
                sum(d["current_a"] * 1000 for d in old_loads if d["net"] == rail)
                - stage["pressure_only_ma"]
            )
            < 1e-9,
            "pressure budget",
        )
    need(
        all(
            all(pin_net[k] == d["net"] for k in d["feed"])
            and all(pin_net[k] == ground for k in d["returns"])
            and not any(k in d for k in ("per_feed_max_a", "per_return_max_a"))
            for d in old_loads
        ),
        "old consumers",
    )
    return vin, ground, source, old_loads


def request(src, t, row, book, pitch):
    vin, ground, source, _ = binding(src, t, row, book)
    stages = t["power_banks"]
    probes = []
    for net, stage in sorted(stages.items()):
        ports = stage["ports"]
        [driver, monitor] = ports["output"]
        [ret, gnd] = ports["ground"]
        probes.append((net, driver, ret, monitor, gnd))
    first = next(iter(stages.values()))["ports"]
    probes.append((vin, *source, first["input"][0], first["ground"][0]))
    domains = [
        dict(
            name="matrix_" + n,
            net=n,
            source=[u, g],
            feed=[v],
            returns=[z],
            nominal_v=1.0,
            current_a=0.0,
            basis="Zero-current matrix extraction only; never a rating or load case.",
        )
        for n, u, g, v, z in probes
    ]
    return dict(
        op="rail_envelope",
        board=row["access"]["board"],
        routes=row["access"]["routes"],
        domains=domains,
        copper_c=75.0,
        max_drop_fraction=0.015,
        pitch_um=pitch,
        plane_refinement=4,
        contact_refine_max=5,
        detail=True,
        matrices=True,
    )


def cases(source, trials, lib, stage="initial"):
    src = read(source)
    data = read(trials)
    library = lib / "mcu_fit56/parts.json"
    need(
        sha(source) == data["source_sha256"] and sha(library) == data["reviewed_book"],
        "source or book",
    )
    book = read(library)
    need(data["alternatives"], "empty alternatives")
    return (
        src,
        book,
        [
            (t, select(t, r, stage))
            for t, r in zip(data["alternatives"], data["layout"], strict=True)
        ],
    )


def main(source, trials, lib, exe, out, pitch, stage="initial"):
    out.mkdir(exist_ok=True, parents=True)
    src, book, rows = cases(source, trials, lib, stage)
    need(not (out / "receipt.json").exists(), "keep prior receipt")
    manifest = dict(
        source=sha(source),
        trials=sha(trials),
        book=read(trials)["reviewed_book"],
        exe=sha(exe),
        stage=stage,
        pitch_um=pitch,
        cases=[],
    )
    for i, (t, row) in enumerate(rows):
        if "blocked" in row:
            manifest["cases"].append(blocked(i, row))
            write(out / "receipt.json", manifest)
            continue
        q = request(src, t, row, book, pitch)
        target = out / str(i)
        target.mkdir(exist_ok=True)
        query = target / "request.json"
        reply = target / "answer.json"
        need(not reply.exists(), "keep prior evidence")
        query.write_bytes(dump(q))
        p = subprocess.run(
            [str(exe.resolve()), "hdi", "-"],
            input=query.read_bytes(),
            env={**os.environ, "AIEDA_LIBRARY": str(lib.resolve())},
            capture_output=True,
            timeout=180,
        )
        if p.returncode:
            (target / "failed.log").write_bytes(p.stderr + p.stdout)
            raise ValueError((p.stderr + p.stdout)[:400])
        reply.write_bytes(p.stdout)
        result = read(reply)
        need(
            result["board"] == row["access"]["key"]
            and result["ok"]
            and result["pitch_um"] == pitch,
            "geometry drift",
        )
        info = dict(
            index=i,
            trial=row["trial"],
            route=row["review"]["routes_sha256"],
            previous=row.get("original_route"),
            key=result["board"],
            request=sha(query),
            answer=sha(reply),
            nodes={n: y["nodes"] for n, y in result["conductors"].items()},
        )
        manifest["cases"].append(info)
        write(out / "receipt.json", manifest)
        print(i, info["key"][:8], info["nodes"], flush=True)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:6]), int(sys.argv[6]), *sys.argv[7:])
