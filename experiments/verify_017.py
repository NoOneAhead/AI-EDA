"""Independent projection and CAM checks, using frozen goals and Shapely reader."""

import csv
import json
import re
from collections import defaultdict

from common_017 import EXE, OUT, digest, example, frozen, read, result, write
from verify_011 import verify


def topology(data):
    a = defaultdict(list)
    for row in data["modules"].values():
        for net, pins in row["ports"].items():
            for pin in pins:
                assert pin["nc"] == (net == "-")
                a[net].append((pin["part"], pin["name"], pin["pad"], pin["terminal"]))
    return {n: sorted(t) for n, t in a.items()}


def independent(src, cam, ir):
    # Literal board DSL parser. Resolve named labels directly from the referenced catalog.
    rows = src.splitlines()
    parts = dict(re.findall(r'^(\w+) = device\("([^"]+)"\)', src, re.M))
    wire, seen = defaultdict(list), set()
    names = {}
    for ref, k in parts.items():
        paths = [
            p / (k + ".json")
            for p in map(
                type(cam),
                [
                    "library",
                    "library/system/devices",
                    "library/options/devices",
                    "library/knowledge/devices",
                ],
            )
        ]
        d = read(next(p for p in paths if p.exists()))
        pins = d["pins"]
        for pin in pins:
            label, num = pin["name"], pin["number"]
            for ident in (str(num), label):
                names[(ref, ident)] = (ref, label, num)
    for row in rows:
        match = re.fullmatch(r"(net (\w+)|nc) = \[([^\]]+)\]", row)
        if not match:
            continue
        net = match[2] or "-"
        for t in match[3].split(","):
            key = names[tuple(t.split("."))]
            assert key not in seen, t
            seen.add(key)
            wire[net].append((*key, t))
    assert len(seen) == len(set(names.values()))
    physical = {item["id"]: item["net"] for item in read(cam / "pins.json")}
    for net, items in wire.items():
        for ref, _, pad, _ in items:
            ident = f"{ref}.{pad}"
            assert physical[ident] == ("~" + ident if net == "-" else net)
    if ir:
        assert topology(ir) == {k: sorted(v) for k, v in wire.items()}
    return len(seen) - len(wire.get("-", [])), len(wire.get("-", []))


def migrate():
    out = {}
    for k, (total, expected) in frozen()["archive"].items():
        d = OUT.parent / "v0.16.0" / k
        if not d.is_dir():
            d = type(OUT)("output/v0.16.0") / k
        r = read(d / "system.json")
        a = {(n, x) for n, v in r["net"]["nets"].items() for x in v}
        b = {
            (n, f"{id}.{pin}")
            for m in r["ir"]["modules"].values()
            for n, v in m["ports"].items()
            for id, pin in v.items()
        }
        m = result(dict(op="migrate", record=r))
        pins, nc = independent(r["net"]["source"], d / "cam", m)
        assert (pins, nc, len(a), len(a & b), len(b - a)) == (
            total,
            32,
            total,
            expected,
            0,
        )
        out[k] = dict(
            original=total,
            recovered=len(b),
            missing=sorted(a - b),
            restored=pins,
            nc=nc,
        )
    assert sum(r["restored"] for r in out.values()) == 969
    write(OUT / "migration.json", out)


def runs():
    data = read(OUT / "products.json")
    assert data["engine"] == digest(EXE)
    rows, shared, parts, uses = {}, set(), {}, defaultdict(list)
    status = {}
    for k, run in data["runs"].items():
        path = OUT / k
        cam = path / "cam"
        inv = read(path / "inventory.json")
        assert set(inv) == {
            p.relative_to(path).as_posix()
            for p in path.rglob("*")
            if p.is_file() and p.name != "inventory.json"
        }
        assert all(digest(path / n) == h for n, h in inv.items())
        r = read(path / "system.json")
        measured = verify(cam)
        src = (path / "system.board").read_text()
        assert src == (cam / "source.board").read_text()
        common = k.startswith("common-")
        total, nc = independent(src, cam, None if common else r.get("ir"))
        checks = dict(
            inventory=True, independent_cam=measured["cam_verified"], netlist=True
        )
        g = (
            r["geometry"]
            if k in ("gateway", "independent", "cluster")
            else r.get("verification", {}).get("geometry", {})
        )
        proof = dict(
            cam=measured,
            connected=total,
            nc=nc,
            cost_ms=run["cost"]["ms"],
            peak_bytes=run["cost"]["peak_bytes"],
            files_bytes=sum((path / n).stat().st_size for n in inv),
            nets=g.get("nets"),
            vias=g.get("vias"),
        )
        if k == "cluster":
            assert (
                measured["layers"] == 6
                and measured["placements"] > 512
                and measured["unit_count"] == 1
            )
            pins = read(cam / "pins.json")
            domains = r["domains"]
            assert len(domains) == 4 and len(set(x["link"] for x in domains)) == 4
            for name in ("VIN", "GND"):
                assert {
                    p["id"].split("_")[0]
                    for p in pins
                    if p["net"] == name and not p["id"].startswith("TPM")
                } == {d["id"][:-1] for d in domains}
            assert sum(len(x["fw"]["adc"]) for x in domains) == 32
            assert all(x["fw"]["sampling"]["sps"] == 2000 for x in domains)
            assert all(
                abs(x["peak_fraction"] - t) < 1e-9
                for x, t in zip(r["bus"], (2.72, 1.36, 0.68))
            )
            assert g["nets"] == 286 and g["constraints"]["hard"] == "pass"
            assert 0 < r["pi"]["results"]["metrics"]["max_drop_v"] < 0.1
            proof.update(
                drop_v=r["pi"]["results"]["metrics"]["max_drop_v"], peak_w=r["shared_w"]
            )
            checks.update(
                shared=True,
                channels=True,
                bandwidth=True,
                physical=True,
                drills=measured["barrels"] > 0,
            )
            modules = r["lock"]
        else:
            modules = r["net"]["hierarchy"]["lock"]
            fw = read(path / "firmware.json")
            mech = read(path / "case/report.json")
            plan = read(path / "plan.json")
            assert fw == r["fw"] and plan["hardware_verified"] is False
            assert all(
                r["net"]["bom"]["U1"]["pins"][pin]["net"] == net
                for net, pin in fw["pins"].items()
            )
            assert not mech["counts"]["fail"] and mech["status"] in ("pass", "unknown")
            proof.update(
                unknown=mech["counts"]["unknown"],
                blocked=plan["blocked"],
                trial=run["summary"].get("selected"),
            )
            checks.update(fw=True, plan=True, case=True)
            if common:
                same = {
                    f.name: digest(f)
                    for f in cam.iterdir()
                    if f.name.endswith(("_Cu.gbr", ".drl"))
                    or f.name in ("Edge_Cuts.gbr", "pins.json")
                }
                shared.add(json.dumps(same, sort_keys=True))
                full = list(csv.DictReader((cam / "engineering.csv").open()))
                fitted = {
                    a["ref"] for a in csv.DictReader((cam / "assembly.csv").open())
                }
                omit = {x["ref"] for x in full if x["dnp"] == "true"}
                assert fitted == set(r["net"]["bom"]) and omit == set(r["dnp"]) == set(
                    mech["pcb"]["dnp"]
                )
                assert len(fitted) == measured["placements"]
                assert len(fw["inactive"]) + len(fw["adc"]) == 4
                assert len(read(path / "scanner.json")["channels"]) == len(fw["adc"])
                assert (
                    plan["active_test_nets"] == r["net"]["test"]
                    and set(plan["excluded_unpopulated"]) == omit
                )
                assert ("RT" in fitted) == (fw["communication"]["on_board_ohm"] == 120)
                proof.update(
                    dnp=len(omit),
                    active=len(fw["adc"]),
                    peak_w=r["analysis"]["power"]["modes"]["peak"]["input_w"],
                )
                checks.update(
                    dnp=True, adc=True, fitted=True, termination=True, inactive=True
                )
            elif k.endswith("ch"):
                old = {"4ch": "A", "2ch": "B", "8ch": "C", "3ch": "E"}.get(k)
                if old:
                    historic = read(type(OUT)("output/v0.16.0") / old / "system.json")
                    for name in ["nets", "source", "bom"]:
                        assert historic["net"][name] == r["net"][name], k
                    # Project the sealed v0.16 scan onto the additive hardware
                    # contract with the independent mux table. Compare every
                    # historical field, including the logical scan permutation.
                    if (path / "interfaces.json").is_file():
                        table = read("library/mux/STM32F103C8T6.json")
                        mux = {f["pins"][0]: int(f["unit"][3:]) for f in table["groups"]["adc"]}
                        for row in historic["analysis"]["adc"]["scan"]:
                            row["physical"] = mux[row["pin"]]
                    assert (
                        historic["analysis"] == r["analysis"] and historic["fw"] == fw
                    )
                    checks["archive"] = True
                assert len(fw["adc"]) == int(k[0]) and g["nets"] == len(
                    r["net"]["nets"]
                )
                assert (
                    r["analysis"]["pass"]
                    and r["verification"]["electrical"]["within_allocation"]
                )
                assert r["delivery"]["fixture"] == "clear" and measured[
                    "placements"
                ] == len(r["net"]["bom"])
                parts[k] = {v["mpn"] for v in r["net"]["bom"].values()}
                proof.update(
                    mm=r["architecture"]["selected"]["mm"],
                    peak_w=run["summary"]["peak_w"],
                    baud=run["summary"]["baud"],
                    fraction=run["summary"]["utilization"],
                    drop_v=r["delivery"]["drop_v"],
                    cost_micro_usd=r["verification"]["manufacturing"][
                        "cost_conversion_micro_usd"
                    ],
                    trial=r["net"]["trial"],
                    adc=fw["pins"],
                    modules=len(modules),
                    instances=len(r["net"]["hierarchy"]["instances"]),
                )
                checks.update(adc=True, nets=True, electrical=True, fixture=True)
            else:
                assert not any(n.startswith("ADC") for n in fw["pins"])
                assert set(["mcu", "reset", "swd", "rs485", "ldo"]) <= set(modules)
                if k == "independent":
                    frozen_p = example("sealed")
                    assert (
                        set(["spi", "i2c"]) <= set(modules)
                        and r["net"]["bom"]["U3"]["mpn"] == frozen_p["transceiver"]
                    )
                    assert run["request"]["design"]["size_mm"] == frozen_p["max_mm"]
                checks["reuse"] = True
        rows[k] = proof
        status[k] = checks
        for name in modules:
            uses[name].append(k)
        print(k, total, nc, measured["placements"], flush=True)
    assert len(shared) == 1 and len(rows) == 16
    a = set.intersection(*parts.values())
    u = set.union(*parts.values())
    write(
        OUT / "engineering.json",
        dict(
            results=rows,
            checks=status,
            shared=json.loads(next(iter(shared))),
            dependencies=uses,
            common_parts=sorted(a),
            union_parts=sorted(u),
            family_entries={k: sorted(v - a) for k, v in parts.items()},
        ),
    )


if __name__ == "__main__":
    migrate()
    runs()
