"""Rebuild or audit the developmental controller study. Never writes the public register."""
import argparse
from hashlib import sha256
from pathlib import Path

from acceptance_stages import levels
from carrier_physical_061 import canonical, check, document, package
from common_024 import enc, save, sha
from cold_052 import cold, request, run
import ddr_readback as controller
import general_fab_061 as factory
import peer_061 as peer
from peer_origin_061 import inspect
from wire_guard_060 import Transfer, offline, project_cost


def price(folder, pkg, engine):
    costs = document(folder / "cost.json")
    query, expected = controller.probe_call(pkg)
    raw = enc(query)
    hashes = [r["engine"] for r in costs]
    check(hashes == [engine] or hashes == [hashes[0], engine, engine, hashes[0]], "E_COST_ORDER")
    for i, row in enumerate(costs):
        target = folder / f"reply-{i}.json"
        data = target.read_bytes()
        check(row["calls"] == 1 and row["seconds"] > 0
              and row["request_bytes"] == len(raw) and row["reply_bytes"] == len(data)
              and row["input_sha256"] == sha256(raw).hexdigest()
              and row["output_sha256"] == sha(target) == costs[0]["output_sha256"]
              and document(target) == expected, "E_PROBE_RECORD")
        Transfer(offline()).count((raw, data), (row["input_tokens"], row["output_tokens"]))


def check_prior(folder):
    """Historical diagnostics are never a source of passing grades."""
    for name in ("test1", "revised"):
        base = folder / name
        use = document(base / "cost.json")
        report = document(base / "fab-controls.json")
        project_cost(base, use, document(base / "input.json"), use["engine"])
        check(package(base / "package")[3] == report["identity"], "E_OLD_PACKAGE")
        a = report["checks"]
        check(a["M10"]["status"] == ("FAIL" if name == "test1" else "PASS")
              and (name != "revised" or len(a["M11"]["stress_negative"]) == 12), "E_OLD_ACCESS")
    for name, n in {"access2": 14, "access3": 14, "walk": 17,
                    "ord2": 18, "allowance801": 18, "allowance1701": 18}.items():
        r = document(folder / f"{name}.json")
        check(len(r["contacts"]) == n and n + len(r["missing"]) == len(r["nets"]) == 18
              and r["checks"] <= r["budget"], "E_ACCESS_HISTORY")


def verify_triplet(dest, original, query, engine, exe):
    study = dest != original
    root = dest if study else dest / "cold"
    if study and exe:
        runs = []
        for k in ("initial", "repeat", "compact"):
            job = dict(query)
            if k == "compact":
                job.pop("detail")
            runs.append(cold(exe, job, root / k))
        save(dest / "trials.json", runs)
    if study:
        runs = document(dest / "trials.json")
    else:
        job = dict(query)
        job.pop("detail")
        if exe:
            cold(exe, job, dest / "compact")
            peer.capture_project(exe, dest / "compact", job)
        runs = document(root / "cold.json")["runs"] + [None]
    first = root / "initial/package"
    baseline = document(first / "receipt.json")
    for row, k in zip(runs, ("initial", "repeat", "compact"), strict=True):
        parent = (dest if k == "compact" else root) / k
        job = dict(query)
        if k == "compact":
            job.pop("detail")
        use = document(parent / "cost.json")
        project_cost(parent, use, job, engine)
        pkg = parent / "package"
        receipt = document(pkg / "receipt.json")
        check(use["within_budget"] and receipt == baseline, "E_COLD_EQUIVALENCE")
        result = inspect(pkg, job, mutate=study and k == "initial")
        if row is not None:
            fixed = {k: v for k, v in receipt["entries"].items() if k not in ("source.json", "review.json")}
            check(row == dict(usage=use, result=document(parent / "stdout.json")["status"],
                              written=True, board=receipt["board"], revision=receipt["revision"],
                              receipt=sha(pkg / "receipt.json"), stable=fixed), "E_COLD_RECORD")
        if study and k == "initial":
            retain(dest, "origin", result, exe)
        if not study and k == "compact":
            peer.project_messages(document(parent / "mcp.json"), job,
                                  document(parent / "stdout.json"), receipt, pkg, engine)
    return first


def retain(folder, key, result, exe):
    path = folder / (key + ".json")
    if exe:
        save(path, result)
    check(canonical(document(path)) == canonical(result), "E_REPORT_DRIFT", key)


def negative_stitches(baseline, pkg):
    w = factory.window
    base = document(baseline / "design.json")["board"]
    current = document(pkg / "design.json")["board"]
    old = document(baseline / "request.json")
    req = document(pkg / "request.json")
    bad = {}
    factory.mutation("outside_public", "E_COMMON", lambda: w.public_common(pkg), bad)
    for label, q in [
        ("unrelated", dict(req, size_mm=[90, 60])),
        ("loosen", dict(req, coupled=[dict(req["coupled"][0], stitch=10**6)])),
        ("duplicate", dict(req, coupled=req["coupled"]*2)),
        ("wrong_projection", dict(req, coupled=[dict(req["coupled"][0], stitch=1)])),
    ]:
        factory.mutation(label, "E_PAIR_WINDOW", lambda: w.check_stitches(old, q, base, current), bad)
    return bad


def study(out, exe=None, compare=None):
    original = out / "original"
    if exe:
        out.mkdir(parents=True, exist_ok=False)
        engine = sha(exe)
        run(11, exe, original / "cold")
    else:
        engine = document(original / "cold/cold.json")["engine"]
    query = request(11, document(peer.PUBLIC))
    base = verify_triplet(original, original, query, engine, exe)
    if exe:
        controller.exercise(exe, base, out / "ab", compare=compare)
    price(out / "ab", base, engine)
    if (out / "prior").exists():
        check_prior(out / "prior")
    proof = peer.assess(original, 11, engine, exe=exe, generation=72)
    print(engine, proof["revision"], levels(proof["records"], proof["connected"], proof["structural"]),
          flush=True)
    memo = {}
    retain(original, "signal", controller.evidence(base, memo=memo), exe)
    for name, file in [("single", "span"), ("triple", "span3")]:
        dest = out / name
        job = dict(document(Path("output/bus-study") / file / "input.json"), detail=True)
        pkg = verify_triplet(dest, original, job, engine, exe)
        bad = negative_stitches(base, pkg)
        result = factory.audit(pkg, mutate=True, require_pressure=True, stitch_base=base)
        retain(dest, "fab", result, exe)
        signal = controller.evidence(pkg, memo=memo)
        retain(dest, "signal", signal, exe)
        check(result["identity"] == signal["identity"], "E_MIXED_COPPER")
        print(name, result["identity"]["revision"], {k: v["status"] for k, v in result["checks"].items()},
              signal["sensitivity"]["max_delta_ps"], len(bad), flush=True)
    check(not exe or sha(exe) == engine, "E_ENGINE_DRIFT")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--capture", type=Path, help="Generate in a fresh directory using this executable")
    parser.add_argument("--compare", type=Path, help="Older pressure-aware power_access binary for ABBA")
    options = parser.parse_args()
    if options.compare and not options.capture:
        parser.error("--compare requires --capture")
    study(options.folder, options.capture, options.compare)
