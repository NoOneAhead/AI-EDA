"""Offline data-only converter and RC comparison. No acceptance score or hardware action."""

import argparse
import os
import re
import shutil
import subprocess
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from adc_registry import audit_registry
from cold_052 import cold, request
from common_024 import EXE, enc, save, sha
from delivery_042 import match, read, require, verified
from filter_overlay import filter_overlay
from wire_guard_060 import Transfer, cost, offline, positive, same

LIB = Path("library")
PUBLIC = Path("examples/acceptance/public.json")
CARD = Path("examples/adc_data/adc_extended/parts.json")
INDEX = Path("analog/converters.json")


def seal(file, obj):
    save(file, obj)
    file.with_suffix(".sha256").write_bytes((sha(file) + "\n").encode())
    match(verified(file), obj, "TRIAL", file)


def prepare(out):
    """Use fresh copies. No hardlinks or changes to the installed library."""
    base = out / "base/library"
    registry = verified(LIB / INDEX)
    folders = {"analog", "hdi", "brief", "laminate", "process"}
    folders.update(x["book"] for x in registry["alternatives"])
    for folder in sorted(folders):
        require(re.fullmatch("[A-Za-z0-9_]{1,64}", folder), "BOOK", folder)
        shutil.copytree(LIB / folder, base / folder)
    book = verified(CARD)
    name = book["interfaces"]["adc"]["mpn"]
    match(list(book["parts"]), [name], "TRIAL", "single ADC")
    match(book["parts"][name]["parameters"]["grade"], "Y", "TRIAL", name)
    added = out / "added/library"
    shutil.copytree(base, added)
    shutil.copytree(CARD.parent, added / CARD.parent.name)
    registry["alternatives"].append(
        dict(
            mpn=name,
            book=CARD.parent.name,
            version=1,
            package=book["parts"][name]["package"],
            schema=book["schema"],
        )
    )
    seal(added / INDEX, registry)
    filtered = out / "filter/library"
    shutil.copytree(added, filtered)
    return name, filter_overlay(LIB, filtered)


def archive(folder, library, query, engine):
    """Apply identical checks to a reused cold start and newly generated ones."""
    from peer_origin_061 import inspect

    use = read(folder / "cost.json")
    match(use["engine"], engine, "TRIAL", "same executable")
    require(cost(folder, use, query)["within_budget"], "BUDGET", folder)
    package = folder / "package"
    # Includes exact inventory, physical revision, projections and CAM manifest.
    inspect(package, query, mutate=False)
    receipt = read(package / "receipt.json")
    match(receipt["engine"], "analog_capture", "TRIAL", "engine")
    src, design = (read(package / x) for x in ("source.json", "design.json"))
    match(src["stage"], "route", "TRIAL", "physical source")
    match(
        (src["key"], design["key"]),
        (receipt["source_key"], receipt["board"]),
        "BOARD",
        folder,
    )
    spec = receipt["design_spec"]
    registry = audit_registry(src, spec, library, bom=design["schematic"]["bom"])
    return spec, dict(
        run=folder.parent.name + "/run",
        library=folder.parent.name + "/library",
        receipt=sha(package / "receipt.json"),
        board=design["key"],
        revision=receipt["revision"],
        registry=registry,
        filter=src["filter"],
        cost=use,
    )


def preflight(exe, folder, spec, lib, engine):
    data = enc(dict(spec, stage="netlist", detail=True))
    log = folder / "preflight.json"
    target = folder / "netlist.json"
    if exe is not None:
        (folder / "input.json").write_bytes(data)
        start = perf_counter()
        p = subprocess.run(
            [exe, "hdi", "-"],
            input=data,
            capture_output=True,
            timeout=120,
            env=dict(os.environ, AIEDA_LIBRARY=str(lib.resolve())),
        )
        elapsed = perf_counter() - start
        target.write_bytes(p.stdout)
        if p.stderr:
            (folder / "stderr.log").write_bytes(p.stderr)
    match((folder / "input.json").read_bytes(), data, "PREFLIGHT", "original spec")
    raw = target.read_bytes()
    identity = dict(
        engine=engine,
        case=folder.name,
        parts_sha256=sha(lib / CARD.parent.name / CARD.name),
        index_sha256=sha(lib / INDEX),
        request_bytes=len(data),
        reply_bytes=len(raw),
        input_sha256=sha(folder / "input.json"),
        reply_sha256=sha(target),
    )
    fields = ("input_tokens", "output_tokens")
    if exe is not None:
        bpe = offline()
        counts = [
            len(bpe.encode_ordinary(x.decode())) if bpe else None for x in (data, raw)
        ]
        save(
            log,
            dict(
                identity,
                seconds=elapsed,
                code=p.returncode,
                **dict(zip(fields, counts)),
            ),
        )
    usage = read(log)
    require(positive(usage["seconds"]) and type(usage["code"]) is int, "COST", folder)
    Transfer(offline()).count((data, raw), [usage[k] for k in fields])
    require(
        set(usage) == {*identity, *fields, "seconds", "code"}
        and same({k: usage[k] for k in identity}, identity),
        "PREFLIGHT",
        folder,
    )
    return read(target), usage


def faults(work, probe, name, positive_case):
    bad = {}
    for case, reason in {
        "pin": "E_HDI ADC pin function or package conflict",
        "package": "E_HDI ADC package or MPN conflict",
        "missing": "E_ADC missing or invalid iq_test_ma",
        "negative_current": "E_ADC missing or invalid iq_test_ma",
        "negative_timing": "E_ADC missing or invalid access_max_ns",
        "negative_tue": "E_HDI ADC negative error bound",
        "signature": "E_HDI parts digest",
        "index": "E_HDI ADC index digest",
    }.items():
        lib = work / case / "library"
        shutil.copytree(work / "added/library", lib)
        file = lib / CARD.parent.name / CARD.name
        doc = verified(file)
        adc, part = doc["interfaces"]["adc"], doc["parts"][name]
        if case in ("signature", "index"):
            altered = file if case == "signature" else lib / INDEX
            altered.write_bytes(altered.read_bytes() + b" ")
        else:
            if case == "pin":
                adc["pin_map"].update(cs_n=6, sclk=3)
            elif case == "package":
                part["package"] = "DBV0006A"
            elif case == "missing":
                del adc["iq_test_ma"]
            elif case == "negative_current":
                adc["iq_test_ma"] = -1
            elif case == "negative_timing":
                adc["access_max_ns"] = -1
            elif case == "negative_tue":
                part["limits"]["tue_lsb"] = -1
            seal(file, doc)
        reply, usage = probe(case)
        if case == "index":
            require(
                usage["code"] == 1
                and reply["status"] == "error"
                and reply["code"] == "E_HDI"
                and reply["error"] == reason
                and "selection" not in reply,
                "CONTROL",
                case,
            )
        else:
            # Only the bad candidate may differ. Some failures occur after book load.
            expected = deepcopy(positive_case)
            selection = expected["selection"]
            selection["candidates"][-1] = dict(
                mpn=name, status="rejected", ok=False, error=reason
            )
            sources = selection["knowledge"]["sources"]
            if case in ("missing", "negative_current", "negative_tue"):
                sources[name]["parts_sha256"] = sha(file)
            else:
                del sources[name]
            require(usage["code"] == 0 and same(reply, expected), "CONTROL", case)
        bad[case] = reason
    return bad


def review_runs(exe, out, cases, engine, work):
    """Keep tests on optional data out of the public grade. Audit the copper actually emitted."""
    import capture_erc_061
    import general_fab_061
    import capture_heat

    revisions = {}
    for name, row in cases.items():
        root = work / name
        pkg = out / name / "run/package"
        source = read(pkg / "source.json")
        receipt = read(pkg / "receipt.json")
        bom = read(pkg / "design.json")["schematic"]["bom"]
        erc = capture_erc_061.audit(pkg, root=root)
        fab = general_fab_061.audit(pkg, mutate=True, root=root)
        heat = capture_heat.review(
            pkg,
            exe,
            electrical=erc,
            engine=engine,
            folder=out / name / "matrices",
            root=root,
        )
        match(heat["identity"], fab["identity"], "TRIAL", "same final board")
        match(erc["registry"], row["registry"], "TRIAL", "same registration")
        proofs = {}
        for label, item in (("erc", erc), ("manufacturing", fab), ("thermal", heat)):
            doc = out / name / (label + ".json")
            if exe is not None:
                save(doc, item)
            require(same(read(doc), item), "TRIAL", doc)
            proofs[label] = sha(doc)
        for other in cases:
            if name == other:
                continue
            from delivery_042 import AuditError

            try:
                audit_registry(
                    source, receipt["design_spec"], work / other / "library", bom=bom
                )
            except AuditError:
                pass
            else:
                raise ValueError("accepted mismatched component sources")
        identity = heat["identity"]
        revisions[name] = dict(
            bom=bom,
            routes=identity["routes_sha256"],
            manifest=identity["manifest_sha256"],
            files=proofs,
            candidates=erc["portfolio"],
            selected=source["adc_mpn"],
            rc=erc["rc"],
            m14=erc["m14"]["status"],
            erc=erc["status"],
            checks={k: x["status"] for k, x in fab["checks"].items()},
            operating={k: x["status"] for k, x in erc["operating"].items()},
            screen_ok=erc["conditions"]["screen_ok"],
            rise_k=max(c["rise_k"] for c in heat["cases"]),
            dc_v=max(c["dc"]["dc_with_pair_drop_v"] for c in heat["cases"]),
            worst_pair_mv=max(c["dc"]["worst_pair_mv"] for c in heat["cases"]),
        )
    a, b, c = [revisions[k] for k in ("base", "added", "filter")]
    for key in ("bom", "routes", "manifest", "selected"):
        match(a[key], b[key], "TRIAL", "unchanged winner " + key)
    extra = b["candidates"][-1]
    require(
        extra["key"] and extra["attempts"] > 0 and extra["status"] != "rejected",
        "TRIAL",
        "new candidate did not reach physical synthesis",
    )
    changed = sorted(k for k, v in b["bom"].items() if c["bom"].get(k) != v)
    require(
        changed and b["routes"] != c["routes"] and b["manifest"] != c["manifest"],
        "TRIAL",
        "filter did not change fitted board",
    )
    return dict(revisions=revisions, changed=changed, cross_library_rejections=6)


def run(exe, out, base=None):
    exe, out = Path(exe).resolve(), Path(out)
    require(
        not out.resolve().is_relative_to(LIB.resolve()), "TRIAL", "separate destination"
    )
    if base is not None:
        require(
            not out.resolve().is_relative_to(Path(base).resolve()),
            "TRIAL",
            "separate baseline",
        )
    out.mkdir(parents=True, exist_ok=False)
    if base is not None:
        shutil.copytree(base, out / "base/run", symlinks=True)
        save(out / "base/reuse.json", sha(Path(base) / "cost.json"))
    report = _trial(exe, out, out, sha(exe))
    save(out / "trial.json", report)
    return report


def verify(directory, engine_sha256=None):
    """Rebuild libraries in a disposable tree. Never follow paths from the report."""
    out = Path(directory).resolve()
    trial = read(out / "trial.json")
    engine = trial["engine"]
    require(re.fullmatch("[0-9a-f]{64}", engine), "TRIAL", "engine digest")
    if engine_sha256 is not None:
        match(engine, engine_sha256.lower(), "TRIAL", "expected engine")
    with TemporaryDirectory() as tmp:
        actual = _trial(None, out, Path(tmp), engine)
    require(same(actual, trial), "TRIAL", "archive mismatch")
    return actual


def _trial(exe, out, work, engine):
    query = request(1, read(PUBLIC))
    name, overlay = prepare(work)
    cases = {}
    preflights = {}

    def route(case, reuse=False):
        lib = work / case / "library"
        folder = out / case / "run"
        if exe is not None and not reuse:
            original = os.environ.get("AIEDA_LIBRARY")
            try:
                os.environ["AIEDA_LIBRARY"] = str(lib.resolve())
                cold(exe, query, folder)
            finally:
                if original is None:
                    os.environ.pop("AIEDA_LIBRARY", None)
                else:
                    os.environ["AIEDA_LIBRARY"] = original
        current, row = archive(folder, lib, query, engine)
        cases[case] = dict(row, reused=reuse)
        return current

    marker = out / "base/reuse.json"
    reused = marker.is_file()
    if reused:
        match(read(marker), sha(out / "base/run/cost.json"), "TRIAL", "reused cost")
    spec = route("base", reused)

    def probe(case):
        result = preflight(exe, out / case, spec, work / case / "library", engine)
        preflights[case] = sha(out / case / "preflight.json")
        return result

    expected = [*cases["base"]["registry"]["mpns"], name]
    for case in ("added", "filter"):
        reply, usage = probe(case)
        require(
            usage["code"] == 0 and reply["ok"] and reply["stage"] == "netlist",
            "PREFLIGHT",
            case,
        )
        net = audit_registry(reply, spec, work / case / "library")
        match(net["mpns"], expected, "PREFLIGHT", case)
        require(reply["selection"]["candidates"][-1]["ok"], "PREFLIGHT", name)
        if case == "added":
            negative = faults(work, probe, name, reply)
        match(route(case), spec, "TRIAL", "same design specification")
        for key in ("mpns", "index_sha256", "base_sha256", "version", "sources"):
            match(cases[case]["registry"][key], net[key], "TRIAL", (case, key))
    report = dict(
        engine=engine,
        input_sha256=cases["base"]["cost"]["input_sha256"],
        cases=cases,
        negative=negative,
        overlay=overlay,
        adc_sha256=sha(CARD),
        preflights=preflights,
        preflight_calls=len(preflights),
        cold_calls=2 + int(not reused),
        developer_only=True,
        scored=False,
        qualified=False,
        measured=False,
    )
    report["review"] = review_runs(exe, out, cases, engine, work)
    if exe is not None:
        match(sha(exe), engine, "TRIAL", "recalculation engine")
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--exe", type=Path, default=EXE)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path)
    mode.add_argument(
        "--verify", type=Path, help="offline verification of a trial directory"
    )
    p.add_argument("--engine-sha256", help="expected binary digest for --verify")
    p.add_argument(
        "--base",
        type=Path,
        help="optional existing cold/initial from the same executable",
    )
    args = p.parse_args()
    if (args.base and args.verify) or (args.engine_sha256 and args.out):
        p.error("use --base with --out and --engine-sha256 with --verify")
    result = (
        verify(args.verify, args.engine_sha256)
        if args.verify
        else run(args.exe, args.out, args.base)
    )
    print(
        "verified archive, development only" if args.verify else "development only",
        result["cold_calls"],
        "cold runs",
        len(result["negative"]),
        "rejections",
    )
