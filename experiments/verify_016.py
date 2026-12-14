"""Independent electrical math, nominal Gerber/NC connectivity and cross-view checks."""

import csv
import xml.etree.ElementTree as ET
from hashlib import sha256
from common_016 import OUT, read, write, freeze, product, system
from verify_011 import verify
from reference_016 import compare
from faults_016 import run


def artifacts(k, r):
    path = OUT / k
    cam = path / "cam"

    def load(file):
        return read(cam / file)

    def rows(file):
        with (cam / file).open(encoding="utf8", newline="") as f:
            return list(csv.DictReader(f))

    manifest = read(path / "inventory.json")
    assert set(manifest) == {
        p.relative_to(path).as_posix()
        for p in path.rglob("*")
        if p.is_file() and p.name != "inventory.json"
    }
    assert all(
        sha256((path / file).read_bytes()).hexdigest() == h
        for file, h in manifest.items()
    )
    schematic = ET.parse(path / "schematic.svg")
    text = " ".join(" ".join(schematic.getroot().itertext()).split()).split()
    ET.parse(path / "pcb.svg")
    bom = {id_: x["mpn"] for id_, x in r["net"]["bom"].items()}
    pcb = {row["id"]: row["part"] for row in load("ir.json")["parts"] if row["part"]}
    net_by_pin = {row["id"]: row["net"] for row in load("pins.json")}
    fw = read(path / "firmware.json")
    f = read(path / "fixture.json")
    geometry = read(path / "case/report.json")
    d = load("drc.json")
    t = read(path / "plan.json")
    scanner = read(path / "scanner.json")
    measured = verify(cam)
    n = product(k)["channels"]
    nets = set(r["net"]["nets"])
    actual = {
        f"{id_}.{v['pad']}": v["net"]
        for id_, z in r["net"]["bom"].items()
        for v in z["pins"].values()
        if v["net"] != "-"
    }
    probes = {x["net"]: x["pin"] for x in load("dft.json")["points"]}
    required = {"VIN", "VCC", "GND", "VREF", "NRST", "DIR", "TX", "RX"} | {
        f"{role}{i}" for i in range(n) for role in ["IN", "ADC"]
    }
    contract = all(
        net_by_pin[f"U1.{r['net']['bom']['U1']['pins'][pin]['pad']}"] == net
        for net, pin in fw["pins"].items()
    )
    case = path / "case"
    manifest3 = read(case / "manifest.json")
    aliases = read(path / "fixture/fixture/report.json")
    checks = dict(
        schematic=set(bom) <= set(text) and nets <= set(text),
        nets=all(net_by_pin[pad] == net for pad, net in actual.items())
        and set(load("routes.json")["routes"]) == nets,
        bom=bom
        == pcb
        == {row["ref"]: row["mpn"] for row in rows("engineering.csv") if row["mpn"]}
        == {row["ref"]: row["mpn"] for row in rows("assembly.csv")},
        board=d["routed_nets"] == d["nets"] == len(nets)
        and load("erc.json")["status"] == "pass"
        and (path / "system.board").read_bytes() == r["net"]["source"].encode()
        and r["verification"]["geometry"]["constraints"]["hard"] == "pass",
        cam=measured["cam_verified"]
        and measured["placements"] == len(bom)
        and measured["layers"] == 4
        and measured["drills"] == measured["barrels"] + 4,
        case=(case / "assembly.glb").read_bytes()[:4] == b"glTF"
        and geometry["counts"]["fail"] == 0
        and all(
            sha256((case / name).read_bytes()).hexdigest() == digest
            for name, digest in manifest3["sha256"].items()
        ),
        fixture=aliases["counts"]["fail"] == 0
        and f["status"] == "clear"
        and all(
            f["access"][net]["clear"] and f["access"][net]["pin"] == pin
            for net, pin in probes.items()
        ),
        plan=set(t["nets"]) == required
        and len(scanner["channels"]) == n
        and not scanner["diagnosis"]["findings"]
        and t["hardware_verified"] is False,
        contract=fw == r["fw"]
        and contract
        and all(
            net_by_pin[f"U1.{pad}"] == f"ADC{i}"
            for i, pad in enumerate([10, 11, 12, 13, 14, 15, 16, 17][:n])
        ),
        probes=set(probes) == required
        and all(net_by_pin[v] == k for k, v in probes.items()),
    )
    return checks, dict(
        cam=measured,
        assembly=geometry["counts"],
        status=geometry["status"],
        routes=d["routed_nets"],
        nets=d["nets"],
        files=len(manifest),
        unverified_steps=t["blocked"],
    )


def main():
    spec = freeze()
    results = read(OUT / "engineering.json")
    totals = {
        "cases": 0,
        "passed": 0,
        "routes": 0,
        "nets": 0,
        "unknown_dimensions": 0,
        "misses": 0,
        "extra": 0,
        "repair_rechecked": 0,
        "generated": 0,
        "allocated": 0,
    }
    report = dict(boards={}, counts=totals)
    for k in "ABCE":
        path = OUT / k
        if not (path / "system.json").is_file():
            report["boards"][k] = dict(blocked=True)
            totals["cases"] += 30
            continue
        r = read(path / "system.json")
        p = product(k)
        totals["generated"] += 1
        totals["allocated"] += int(len(r["fw"]["adc"]) == p["channels"])
        tests = compare(p, r)
        assert sorted(tests) == sorted(spec["expectations"]["analytic"])
        checks, evidence = artifacts(k, r)
        assert sorted(checks) == sorted(spec["expectations"]["artifacts"])
        for scope in ["routes", "nets"]:
            totals[scope] += evidence[scope]
        totals["unknown_dimensions"] += evidence["assembly"]["unknown"]
        replay = system(p, "verify", dir=path)
        assert replay["delivery"]["evidence"]["status"] == "consistent"
        ok = sum(x["passed"] for x in tests.values()) + sum(checks.values())
        print(
            k,
            ok,
            [name for name, v in checks.items() if not v],
            [name for name, v in tests.items() if not v["passed"]],
            flush=True,
        )
        totals["cases"] += len(tests) + len(checks)
        totals["passed"] += ok
        report["boards"][k] = dict(
            analytic=tests,
            artifacts=checks,
            evidence=evidence,
            verified=replay["delivery"]["evidence"],
        )
    d = results["D"]["result"]
    report["industrial_block"] = (
        d["status"] == "blocked" and d["source"] is None and not (OUT / "D").exists()
    )
    totals["cases"] += 1
    totals["passed"] += int(report["industrial_block"])
    faults = run()
    write(OUT / "faults.json", faults)
    for group, rows in faults.items():
        for key, v in rows.items():
            totals["cases"] += 1
            totals["passed"] += int(v["passed"])
            totals["misses"] += len(v.get("missed", []))
            totals["extra"] += len(v.get("extra", []))
            totals["repair_rechecked"] += int(v.get("rechecked", False))
    print(totals)
    write(OUT / "validation.json", report)
    if totals["passed"] != totals["cases"]:
        raise SystemExit("incomplete, inspect validation.json")


if __name__ == "__main__":
    main()
