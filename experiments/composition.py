"""Replay structural hardware requests against one executable. No acceptance grading."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import json
import subprocess
import sys
from time import perf_counter
from importlib.util import find_spec

import branch_048
import cam_022
import compose_review_050
import hardware_037
from common_024 import enc, read, run, save, sha


# Windows validation can keep the independent parser in a local test target.
if find_spec("gerbonara") is None:
    local = Path(__file__).resolve().parents[1] / "build/gerberparser"
    if (local / "gerbonara").is_dir():
        sys.path.append(str(local))


def requests():
    base = read("examples/composition/request.json")
    yield "dual", base
    quad = deepcopy(base)
    host, bank = quad["brief"]["instances"]
    extra = deepcopy(bank)
    extra["id"] = "extra"
    extra["bind"].update(CS=["CS3", "CS4"], IN1="IN3", IN2="IN4")
    host["bind"]["CS"].extend(extra["bind"]["CS"])
    quad["brief"]["instances"].append(extra)
    yield "quad", quad
    tap = deepcopy(base)
    tap["brief"]["instances"].append(
        dict(
            id="tap", module="header", requires="=1.0.0", bind=dict(GND="GND", P="SCLK", Q="SDATA")
        )
    )
    yield "header", tap
    alt = deepcopy(base)
    inputs = alt["brief"]["instances"][1]
    inputs["bind"]["CS"].reverse()
    inputs["params"]["source_ohm"] = 12000
    yield "rebind", alt
    probe = deepcopy(base)
    probe["brief"]["instances"].append(
        dict(id="clk", module="probe", requires="=1.0.0", bind=dict(P="SCLK"))
    )
    yield "probe", probe


def crosscheck(brief, d):
    # Resolve the external terminals from the declaration and device records.
    # Never infer the intended channel mapping from the generated schedule.
    components = brief["instances"]
    (host,) = [x["bind"] for x in components if x["module"] == "spi_host"]
    banks = [x["bind"] for x in components if x["module"] == "sar_pair"]
    ports = [v for bank in banks for v in bank["CS"]]
    assert len(ports) == len(set(ports)) and set(ports) == set(host["CS"])
    nets, bom = (d["schematic"][k] for k in ("nets", "bom"))
    pad = {t: name for name, terms in nets.items() for t in terms}
    assert len(pad) == sum(map(len, nets.values()))
    (chip,) = [k for k, v in bom.items() if Path("library/mux", v + ".json").is_file()]
    doc = Path("library", bom[chip] + ".json")
    pins = read(doc)["pins"]
    numbers = {p["name"]: p["number"] for p in pins if p["role"] == "gpio"}
    banks_spi = read(doc.parent / "mux" / doc.name)["groups"]["spi"]
    (option,) = [x for x in banks_spi if all(x[k] == d["port"][k] for k in ("unit", "config"))]
    clk, _, data, select = option["pins"]
    roles = d["port"]["roles"]
    assert [roles[k]["pin"] for k in ("SCLK", "SDATA", "CS1")] == [clk, data, select]
    for k, net in [(k, host[k]) for k in ("SCLK", "SDATA")] + [
        (f"CS{i}", v) for i, v in enumerate(host["CS"], 1)
    ]:
        term = f"{chip}.{numbers[roles[k]['pin']]}"
        assert roles[k]["terminal"] == term and roles[k]["net"] == pad[term] == net
    registry = read("library/analog/converters.json")["alternatives"]
    books = {item["mpn"]: item["book"] for item in registry}
    selected = books.get(bom["AU1"], "analog")
    assert selected.isidentifier()
    adc = read(Path("library") / selected / "parts.json")["interfaces"]["adc"]
    assert bom["AU1"] == adc["mpn"] and adc["pin_map"] == d["pin_map"]
    for i, cs in enumerate(ports, 1):
        bank, j = divmod(i - 1, 2)
        x = banks[bank]
        assert all(x[k] == host[k] for k in ("SCLK", "SDATA", "VIN", "GND"))
        assert pad[f"AJ{i}.1"] == pad[f"AR{i}.1"] == x[f"IN{j + 1}"]
        follower = "AUB" + (str(bank + 1) if bank else "")
        assert pad[f"AR{i}.2"] == pad[f"{follower}.{(3, 5)[j]}"] == pad[f"AC{i}.1"]
        expected = dict(
            vdd="VREF",
            gnd="GND",
            cs_n=cs,
            sclk=host["SCLK"],
            sdata=host["SDATA"],
            vin=pad[f"{follower}.{(1, 7)[j]}"],
        )
        assert expected["vin"] == pad[f"{follower}.{(2, 6)[j]}"]
        for role, net in expected.items():
            assert pad[f"AU{i}.{adc['pin_map'][role]}"] == net
        assert pad[f"ARP{i}.1"] == "VREF" and pad[f"ARP{i}.2"] == cs
    for x in components:
        if x["module"] == "header":
            (part,) = read("library/modules/header/1.0.0.json")["parts"]
            ref = x["id"] + "_" + part["ref"]
            assert bom[ref] == part["mpn"]
            for i, name in enumerate(part["pins"], 1):
                assert pad[f"{ref}.{i}"] == x["bind"][name]
        if x["module"] == "probe":
            assert x["bind"]["P"] in {z["net"] for z in d["contacts"]}
    assert ports == d["analog"]["spi"]["schedule"]
    return ports


def inspect(folder, source, brief):
    from verify_048 import drawing

    live = read(folder / "design.json")
    ports = crosscheck(brief, live)
    lib = read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")
    links = compose_review_050.readback(
        source["request"], source["bypass"], live, lib, True, input_count=len(ports)
    )
    cam = cam_022.verify(folder / "cam", live["board"], live["routes"], lib)
    return dict(ports=ports, geometry=links, drawing=drawing(folder), artwork=cam)


def audit(folder, report=None):
    import general_fab_061
    import mixed_050

    t = perf_counter()
    src, review, index, live = [
        read(folder / (key + ".json")) for key in ("source", "review", "receipt", "design")
    ]
    brief = index["execution"]["brief"]
    assert brief == read(folder / "request.json")
    assert src["source"]["composition"]["instances"] == brief["instances"]
    assert src["source"]["common"] == index["execution"]["common"]
    assert index["board"] == review["board"] == live["key"]
    assert live["schematic"] == src["schematic"] and live["routes"] == review["candidate"]["routes"]
    assert all(sha(folder / k) == v for k, v in index["entries"].items())
    evidence = inspect(folder, src, brief)
    cases = mixed_050.check(src, review, len(evidence["ports"]))
    fab = general_fab_061.audit(folder, require_pressure=True)
    assert fab["identity"]["revision"] == index["revision"]
    status = {
        k: {f: v.get(f) for f in ("status", "failures", "gaps")}
        for k, v in dict(
            fab["checks"], l2=fab["l2"], geometry=fab["geometry_drc"], cam=fab["cam"]
        ).items()
    }
    if report:
        save(report, dict(fabrication=fab, solved=cases, readback=evidence))
    return dict(
        revision=index["revision"],
        board=index["board"],
        **evidence,
        checks=status,
        cases=len(cases),
        rejected=len(fab["rejected"]),
        seconds=perf_counter() - t,
        scope="Development readback only. Power cases checked for consistency, no independent thermal solution.",
        qualified=False,
        measured=False,
    )


def audit_edit(root):
    """Supplement the edit transcript with the independent physical and fabrication gates."""
    import contract_051
    import general_fab_061 as fab

    parent, source, index, _ = fab.geo.package(root / "package")
    folder = root / "edit/cold"
    engine = read(root.parent / "freeze.json")["frozen"]["executable"]
    lib = read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")
    lineage = contract_051.replay(root / "edit", index, parent, engine, lib)
    head, current, before_dft, review = [
        read(folder / (key + ".json")) for key in ("receipt", "design", "source", "review")
    ]
    assert head["execution"] == index["execution"]
    assert head["engine"] == index["engine"] == "mixed_capture"
    assert head["board"] == current["key"] == review["board"]
    for k in ("board", "key", "routes", "contacts", "fixture"):
        assert current[k] == before_dft[k] == review["candidate"][k]
    for k in ("source", "mixed_cases", "schematic", "bypass", "port", "fixture", "contacts"):
        assert parent[k] == current[k] == before_dft[k]
    for k in ("measured", "production", "qualified"):
        assert all(v[k] is False for v in (review, head, current))
    files = fab.rb.contents(folder / "cam")
    digest = fab.rb.sha(files["manifest.json"])
    assert digest == head["entries"]["cam/manifest.json"] == review["artifact"]["manifest_sha256"]
    evidence = inspect(folder, source, index["execution"]["brief"])
    identity = dict(
        board=current["key"],
        revision=lineage["child"],
        parent=lineage["parent"],
        routes_sha256=fab.geo.canonical(current["routes"]),
        manifest_sha256=digest,
        receipt_sha256=sha(folder / "receipt.json"),
        design_sha256=sha(folder / "design.json"),
    )
    checks = fab.inspect(current, files, before_dft, identity, folder, True, ".", True)
    assert checks["connected"] and all(
        checks[k]["status"] == "PASS" for k in ("cam", "geometry_drc", "l2")
    )
    return dict(lineage=lineage, readback=evidence, fabrication=checks)


def cost(wire, bpe):
    stats = {}
    for k, text in zip(("input", "output"), wire, strict=True):
        stats[k + "_bytes"] = len(text.encode())
        if bpe:
            stats[k + "_tokens"] = len(bpe.encode_ordinary(text))
    return stats


def negatives(exe, base, live):
    rejected = {}
    queries = {
        "bad_unit": lambda b: b["instances"][1]["params"].update(rate_hz=dict(value=3, unit="V")),
        "stale_module": lambda b: b["instances"][0].update(requires="=99.0.0"),
        "extra_wire": lambda b: b["instances"][0]["bind"].update(LED="VCC"),
        "missing_bus": lambda b: b["instances"][1]["bind"].pop("SCLK"),
        "select_short": lambda b: b["instances"][0]["bind"].update(CS=["CS1", "CS1"]),
        "swapped_domain": lambda b: b["instances"][1]["bind"].update(GND="VCC"),
        "coordinates": lambda b: b["instances"][0].update(at=[0, 0]),
        "mixed_intent": lambda b: b.update(text="MCU"),
        "supplies": lambda b: b["instances"][0]["params"].update(supply_v=6),
        "unsupported_stack": lambda b: b.update(layers=2),
        "rate": lambda b: b["instances"][1]["params"].update(rate_hz=1000000),
    }
    tamper = {
        "lock": lambda d: d["source"]["composition"]["ir"]["hierarchy"]["lock"].pop("spi_host"),
        "rewire": lambda d: d["source"]["composition"]["instances"][1]["bind"]["CS"].reverse(),
        "hole": lambda d: d["board"]["through_um"].__setitem__(2, 650),
        "geometry": lambda d: d["board"]["rules"].update(edge_um=300),
        "material": lambda d: d["stock_provenance"].update(sha256="stale"),
        "corner": lambda d: d["mixed_cases"]["cases"].pop(),
        "probe": lambda d: d["fixture"]["drill_pressure"].update(tool_plus_um=0),
        "schedule": lambda d: d["analog"]["spi"]["schedule"].reverse(),
    }
    for key, fn in {**queries, **tamper, "min_drill": None}.items():
        if key in tamper:
            q = dict(op="fabrication_review", design=deepcopy(live))
            fn(q["design"])
        else:
            q = deepcopy(base)
            if fn:
                fn(q["brief"])
            else:
                q["common"]["min_finished_via_mm"] = 0.4
        a = run(q, exe=exe, strict=False)
        assert not a.get("ok") and not a.get("written") and not a.get("artifacts"), (
            key,
            str(a)[:240],
        )
        rejected[key] = a.get("error") or a["failure"]
    return rejected


def edit(exe, q, root, bpe):
    start = perf_counter()
    with subprocess.Popen([exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            branch_048.verify(branch_048.Client(proc), q, exe, root / "edit")
        finally:
            proc.stdin.close()
    info = read(root / "edit/summary.json")
    receipt = read(root / "package/receipt.json")
    old = read(root / "edit/before.json")
    assert info["opened"]["revision"] == receipt["revision"]
    assert old == read(root / "package/design.json")
    cold = root / "edit/cold"
    head = read(cold / "receipt.json")
    assert head["parent"] == receipt["revision"]
    for key in ("schematic", "mixed_cases", "port", "source", "contacts", "fixture"):
        assert old[key] == read(cold / "design.json")[key]
    after = inspect(cold, read(root / "package/source.json"), q["brief"])
    verified = audit_edit(root)
    save(root / "edited-independent.json", verified)
    totals = Counter()
    for row in info["mcp"]:
        totals.update(
            {k: v for k, v in row.items() if k.endswith(("_bytes", "_tokens")) or k == "ms"}
        )
    updated = info["updated"]
    return dict(
        edited=head["revision"],
        undo=head["parent"],
        move=head["moves"],
        nets=info["changed"],
        delta=updated["delta"],
        replay_s=info["cold_s"],
        unchanged=info["unaffected"],
        local_us=updated["local_us"],
        replay_cli=cost(info["replay_cli"], bpe),
        mcp=dict(calls=len(info["mcp"]), **totals),
        seconds=perf_counter() - start,
        readback=after,
        independent_process_recheck={
            k: v["status"] for k, v in verified["fabrication"]["checks"].items()
        },
    )


def fingerprint(exe):
    # Include data-only dependencies as well as the executable.
    library = [(p.as_posix(), sha(p)) for p in sorted(Path("library").rglob("*.json"))]
    return dict(
        executable=sha(exe),
        library_json=sha256(enc(library)).hexdigest(),
        library_files=len(library),
    )


def measure(exe, q, path, bpe):
    wire = []
    reply, stats = hardware_037.call(exe, q, path, wire=wire)
    stats.update(cost(wire, bpe))
    return reply, stats


def compare_cold(folder):
    cold = read(folder / "cold/receipt.json")
    index = read(folder / "package/receipt.json")
    assert cold["entries"].keys() == index["entries"].keys()
    different = [
        k
        for k, digest in index["entries"].items()
        if not sha(folder / "package" / k) == digest == sha(folder / "cold" / k)
    ]
    same_receipt = sha(folder / "cold/receipt.json") == sha(folder / "package/receipt.json")
    report = dict(entries=len(cold["entries"]), different=different, same_receipt=same_receipt)
    assert not different and same_receipt, report
    return cold, report


def cold_run(exe, q, folder, bpe, revision):
    detailed, stats = measure(exe, dict(q, detail=True), folder / "cold", bpe)
    cold, report = compare_cold(folder)
    assert detailed["revision"] == cold["revision"] == revision
    assert cold == detailed["receipt"]
    assert stats["seconds"] < q["common"]["budget"]["time_s"]
    if "peak_rss_sampled" in stats:
        assert stats["peak_rss_sampled"] < q["common"]["budget"]["rss_mib"] * 2**20
    return dict(detail=stats, cold=report)


def experiment(exe, root, before, pool):
    root.mkdir(parents=True, exist_ok=False)
    frozen = fingerprint(exe)
    bpe = hardware_037.tokenizer()
    result = dict(
        frozen=frozen,
        tokenizer=bpe.name if bpe else None,
        runs={},
        baseline=sha(before) if before else None,
        public_grade=None,
    )
    save(root / "freeze.json", result)
    jobs = []
    for name, q in requests():
        assert fingerprint(exe) == frozen
        folder = root / name
        save(folder / "input.json", q)
        entry = result["runs"][name] = {}
        package = folder / "package"
        if before:
            wire = []
            t = perf_counter()
            prior = run(q, package, exe=before, strict=False, wire=wire)
            entry["before"] = dict(
                seconds=perf_counter() - t, reason=prior["error"], **cost(wire, bpe)
            )
            assert not package.exists()
        reply, entry["daily"] = measure(exe, q, package, bpe)
        save(folder / "answer.json", reply)
        print(name, reply.get("status"), reply.get("revision"), flush=True)
        entry["status"] = reply["status"]
        entry["risk"] = reply["risk"]
        daily = entry["daily"]
        limits = q["common"]["budget"]
        assert daily["seconds"] < limits["time_s"]
        if "peak_rss_sampled" in daily:
            assert daily["peak_rss_sampled"] < limits["rss_mib"] * 2**20
        assert reply["independent_review"] == "UNKNOWN"
        assert not any(reply[k] for k in ("measured", "qualified", "production"))
        if not reply["ok"]:
            detail, entry["detail"] = measure(exe, dict(q, detail=True), None, bpe)
            assert not detail["ok"] and not package.exists()
            save(folder / "attempts.json", detail)
            entry.update(open=reply.get("open"), failure=reply["failure"])
            save(root / "summary.json", result)
            continue
        assert reply["written"] and all((package / f).is_file() for f in reply["artifacts"])
        assert sha(package / "receipt.json") == reply["receipt_sha256"]
        proof = audit(package, folder / "independent.json")
        entry["audit"] = proof
        assert all(proof["checks"][k]["status"] == "PASS" for k in ("l2", "geometry", "cam"))
        live = read(package / "design.json")
        src = read(package / "source.json")
        rows = [r for a in src["variants"] for r in a["history"] if r["stage"] == "route"]
        entry["search"] = dict(
            routes=len(rows),
            expanded=sum(r.get("expanded", 0) for r in rows),
            cuts=sum(len(r.get("repair", {}).get("trials", [])) for r in rows),
        )
        base = read(root / "dual/package/design.json")["schematic"]
        current = live["schematic"]
        old, new = Counter(base["bom"].values()), Counter(current["bom"].values())
        nets = set(base["nets"]) | set(current["nets"])
        entry["change"] = dict(
            added=new - old,
            removed=old - new,
            nets=sorted(k for k in nets if base["nets"].get(k) != current["nets"].get(k)),
        )
        if name == "quad":
            assert len(proof["ports"]) == 4 and proof["cases"] == 8
            assert new[live["adc"]] == 2 * old[live["adc"]]
        if name == "rebind":
            assert entry["change"]["added"] and entry["change"]["removed"]
        if name == "dual":
            entry["rejected"] = negatives(exe, q, live)
        if name == "probe":
            assert current == base and live["required_access"] == ["SCLK"]
        assert reply["revision"] == proof["revision"]
        if name in ("dual", "quad"):
            jobs.append((name, "edit", pool.submit(edit, exe, q, folder, bpe)))
        jobs.append((name, "cold", pool.submit(cold_run, exe, q, folder, bpe, proof["revision"])))
        assert fingerprint(exe) == frozen
        save(root / "summary.json", result)
    for name, kind, job in jobs:
        report = job.result()
        assert fingerprint(exe) == frozen
        if kind == "edit":
            result["runs"][name]["edit"] = report
        else:
            result["runs"][name].update(report)
        save(root / "summary.json", result)
    assert fingerprint(exe) == frozen
    result["frozen_after"] = frozen
    save(root / "summary.json", result)
    if not all(v["status"] == "review_only" for v in result["runs"].values()):
        raise SystemExit("Incomplete designs retained in summary.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--audit-edit", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires enabled assertions")
    if args.audit_edit:
        print(json.dumps(audit_edit(args.audit_edit), ensure_ascii=False))
    elif args.audit:
        print(json.dumps(audit(args.audit), ensure_ascii=False))
    elif args.exe and args.out:
        # Only post-checks for disjoint output directories may overlap.
        with ThreadPoolExecutor(max_workers=3) as pool:
            experiment(args.exe.resolve(), args.out, args.before, pool)
    else:
        parser.error("supply --audit or --exe and --out")


if __name__ == "__main__":
    main()
