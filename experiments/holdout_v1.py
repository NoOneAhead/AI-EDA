"""Offline custody and scoring for the 0.29 acceptance batch. Never runs the solver."""

import argparse
import hashlib
import json
import math
import secrets
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
VAULT = ROOT / "build/holdout_v1"
SEALED = "b43bded082867343d6ba29a7c261c5e134d9df336bde53180cdb97f27d51ba51"
IDS = (7, 8, 10, 13, 14)
ZERO = ("nc_errors", "shorts", "wrong_connections", "erc_errors", "drc_errors",
        "unresolved_parts", "electrical_failed", "manual_routes", "manual_coordinates")
COUNTS = ("required_nets", "connected_nets", "electrical_required", "electrical_verified")
STATES = ("PASS", "FAIL", "UNKNOWN", "UNSUPPORTED")
AXES = ("software", "offline_engineering")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def number(s):
    n = float(s)
    require(math.isfinite(n), "non-finite JSON value")
    return n


def parse(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique,
                      parse_float=number, parse_constant=number)


def encode(value):
    return (json.dumps(value, sort_keys=True, allow_nan=False, indent=2) + "\n").encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_digest(path):
    with path.open("rb") as f:
        d = hashlib.sha256()
        for block in iter(lambda: f.read(1024 * 1024), b""):
            d.update(block)
        require(f.tell() > 0, "empty file")
        return d.hexdigest()


def normalized(path):
    return path.read_bytes().replace(b"\r\n", b"\n")


def publish(path, data):
    with path.open("xb") as f:
        f.write(data)


def manifest():
    folder = ROOT / "examples/acceptance"
    raw = normalized(folder / "sealed.json")
    require(digest(raw) == SEALED, "sealed manifest changed")
    seal = parse(raw)
    public = normalized(folder / "public.json")
    require(digest(public) == seal["public_sha256"], "public group changed")
    require(digest(normalized(ROOT / "docs/acceptance-v1.md")) ==
            seal["thresholds"]["contract_sha256"], "acceptance contract changed")
    group = parse(public)
    hidden = [p["id"] for p in seal["projects"]]
    visible = [p["id"] for p in group["projects"]]
    require(hidden == list(IDS) == group["withheld"] and
            sorted(hidden + visible) == list(range(1, 16)) and
            len(hidden) * 3 >= len(hidden + visible), "project coverage changed")
    require(all(p["complete"] is True for p in seal["projects"]) and
            len({p["sha256"] for p in seal["projects"]}) == len(IDS) and
            group["common"]["budget"] == seal["budget"] and
            seal["thresholds"]["minimum_pass_fraction"] == [9, 10],
            "invalid commitments")
    return seal


def inputs(seal, folder):
    original = {}
    for p in seal["projects"]:
        i = p["id"]
        raw = (folder / f"{i}.json").read_bytes()
        require(digest(raw) == p["sha256"], "protected input changed")
        doc = parse(raw)
        case, = doc["projects"]
        require(case["id"] == i and doc["common"]["budget"] == seal["budget"]
                and case["requirement"] and case["constraints"]
                and 1 <= case["edit"]["constraint"] <= len(case["constraints"]),
                "protected input incomplete")
        original[i] = raw
    return original


def fingerprint(solver, params):
    raw = params.read_bytes()
    settings = parse(raw)
    argv = settings["argv"]
    deps = settings["dependencies"]
    require(type(settings["seed"]) is int and 0 <= settings["seed"] < 2**64 and
            type(argv) is list and all(type(a) is str for a in argv) and
            argv.count("{input}") == argv.count("{output}") == 1 and
            type(deps) is list and all(type(d) is str and d for d in deps) and
            len(set(deps)) == len(deps), "invalid frozen parameters")
    return {"seal": SEALED, "solver": file_digest(solver), "params": digest(raw),
            "judge": digest(normalized(Path(__file__))),
            "dependencies": [file_digest(params.parent / dep) for dep in deps]}


def freeze(vault, stamp):
    data = encode({"fingerprint": stamp, "nonce": secrets.token_hex(16)})
    publish(vault / "freeze.json", data)
    return digest(data)


def frozen(vault, stamp):
    raw = (vault / "freeze.json").read_bytes()
    require(parse(raw)["fingerprint"] == stamp, "frozen artifacts changed")
    return digest(raw)


def reveal(vault, stamp, original, confirm):
    token = frozen(vault, stamp)
    require(confirm == token, "explicit freeze digest required")
    opened = vault / "opened"
    opened.mkdir()
    publish(opened / "reveal.json", encode({"freeze_sha256": token}))
    for i, raw in original.items():
        publish(opened / f"{i}.json", raw)


def classify(report, p, token, budget, evidence):
    """Independent reviewer supplies decisions. Check coverage, counts and actual bytes."""
    if (type(report) is not dict or type(report.get("id")) is not int or
            report["id"] != p["id"] or report.get("input_sha256") != p["sha256"] or
            report.get("freeze_sha256") != token):
        return "UNKNOWN", "unbound_report"
    status = report.get("status")
    missing = status not in STATES
    for axis in AXES:
        if report.get(axis) == "FAIL":
            return "FAIL", axis
        if report.get(axis) != "PASS":
            missing = True
    for k, limit in budget.items():
        n = report.get(k)
        kinds = (int, float) if k in ("time_s", "rss_mib") else (int,)
        if type(n) not in kinds or n < 0 or (n == 0 and k != "manual_edits"):
            missing = True
        elif n > limit:
            return "FAIL", "budget_" + k
    for k in ZERO + COUNTS:
        n = report.get(k)
        if type(n) is not int or n < 0:
            missing = True
        elif k in ZERO and n:
            return "FAIL", k
    for required, actual in zip(COUNTS[::2], COUNTS[1::2]):
        a, b = report.get(required), report.get(actual)
        if type(a) is not int or type(b) is not int or a <= 0 or b < 0:
            missing = True
        elif b != a:
            if required == "required_nets" and b < a:
                return "FAIL", "open_nets"
            missing = True
    declared = report.get("evidence")
    if type(declared) is dict and any(type(v) is dict and v.get("status") == "FAIL"
                                      for v in declared.values()):
        return "FAIL", "failed_gate"
    if status in ("FAIL", "UNSUPPORTED"):
        return status, "reviewer"
    if status != "PASS" or missing:
        return "UNKNOWN", "missing_or_invalid_measurement"
    if not (type(report.get("reviewer")) is str and report["reviewer"].strip() and
            set(report) == {"id", "input_sha256", "freeze_sha256", "status",
                            "reviewer", "evidence", *AXES, *budget, *ZERO, *COUNTS}):
        return "UNKNOWN", "invalid_review"
    if type(declared) is not dict or set(declared) != set(evidence):
        return "UNKNOWN", "missing_gate"
    for gate, actual in evidence.items():
        if not actual or declared[gate] != {"status": "PASS", "sha256": actual}:
            return "UNKNOWN", gate
    if len(set(evidence.values())) != len(evidence):
        return "UNKNOWN", "reused_evidence"
    return "PASS", "verified_review_bundle"


def score(vault, stamp, seal, reports):
    token = frozen(vault, stamp)
    opened = vault / "opened"
    require(parse((opened / "reveal.json").read_bytes()) == {"freeze_sha256": token},
            "invalid reveal record")
    cases = inputs(seal, opened)
    rows = []
    for p in seal["projects"]:
        i = p["id"]
        row = {"id": i, "input_sha256": p["sha256"], "status": "UNKNOWN",
               **dict.fromkeys(AXES, "UNKNOWN"),
               "reason": "missing_or_malformed_report", "production": "UNKNOWN",
               "power_on": "UNKNOWN", "certification": "UNKNOWN"}
        rows.append(row)
        folder = reports / str(i)
        try:
            data = (folder / "review.json").read_bytes()
            row["review_sha256"] = digest(data)
            report = parse(data)
        except (ValueError, OSError, RecursionError):
            continue
        n = len(parse(cases[i])["projects"][0]["constraints"])
        gates = seal["thresholds"]["gates"] + [f"constraint_{j+1}" for j in range(n)]
        evidence = {}
        for gate in gates:
            try:
                evidence[gate] = file_digest(folder / (gate + ".bin"))
            except (ValueError, OSError):
                evidence[gate] = None
        row["evidence"] = evidence
        row["status"], row["reason"] = classify(report, p, token, seal["budget"], evidence)
        if row["status"] == "PASS":
            row.update(dict.fromkeys(AXES, "PASS"))
        elif row["status"] in ("FAIL", "UNSUPPORTED"):
            for axis in AXES:
                if report.get(axis) in ("FAIL", "UNSUPPORTED"):
                    row[axis] = report[axis]
    passed = sum(r["status"] == "PASS" for r in rows)
    total = len(rows)
    require(total == len(IDS) and total > 0, "invalid denominator")
    return {"freeze_sha256": token, "projects": rows, "pass": passed,
            "total": total, "meets_threshold": 10 * passed >= 9 * total}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    subs = cli.add_subparsers(dest="action", required=True)
    subs.add_parser("check").add_argument("--private", action="store_true")
    subs.add_parser("self-test")
    for action in ("freeze", "reveal", "score", "verify-score"):
        sub = subs.add_parser(action)
        sub.add_argument("--solver", type=Path, required=True)
        sub.add_argument("--params", type=Path, required=True)
        if action == "reveal":
            sub.add_argument("--confirm", required=True)
        elif action.endswith("score"):
            sub.add_argument("--reports", type=Path, required=True)
    args = cli.parse_args()
    seal = manifest()
    if args.action == "self-test":
        self_test(seal)
        return 0
    if args.action == "check":
        if args.private:
            inputs(seal, VAULT / "private")
        print("10 public + 5 committed. Original inputs checked:", args.private)
        return 0
    original = inputs(seal, VAULT / "private")
    stamp = fingerprint(args.solver, args.params)
    if args.action == "freeze":
        print("freeze_sha256", freeze(VAULT, stamp))
    elif args.action == "reveal":
        reveal(VAULT, stamp, original, args.confirm)
        print("Released to build/holdout_v1/opened/")
    else:
        result = score(VAULT, stamp, seal, args.reports)
        path = VAULT / "first-score.json"
        if args.action == "score":
            publish(path, encode(result))
        else:
            require(path.read_bytes() == encode(result), "first score or evidence changed")
        print(encode(result).decode(), end="")
        return 0 if result["meets_threshold"] else 1
    return 0


def self_test(seal):
    """All files, inputs and reviews here are synthetic, with a separate vault."""
    seal = parse(encode(seal))
    def rejects(fn, *args):
        try:
            fn(*args)
        except (ValueError, OSError):
            return
        raise AssertionError("invalid operation accepted")

    for data in (b'{"id":1,"id":2}', b'NaN', b'Infinity', b'1e999'):
        rejects(parse, data)
    VAULT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=VAULT) as tmp:
        vault = Path(tmp)
        solver, params, dep = (vault / k for k in ("mock", "parameters", "model"))
        solver.write_bytes(b"mock only")
        dep.write_bytes(b"mock data")
        params.write_bytes(encode({"seed": 1, "argv": ["{input}", "{output}"],
                                   "dependencies": ["model"]}))
        stamp = fingerprint(solver, params)
        cases = {}
        for p in seal["projects"]:
            i = p["id"]
            cases[i] = encode({"common": {"budget": seal["budget"]}, "projects": [
                {"id": i, "requirement": "mock", "constraints": ["mock"],
                 "edit": {"constraint": 1}}]})
            p["sha256"] = digest(cases[i])
        rejects(reveal, vault, stamp, cases, "")
        token = freeze(vault, stamp)
        rejects(freeze, vault, stamp)
        rejects(reveal, vault, stamp, cases, "incorrect")
        for path in (dep, solver, params):
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            rejects(reveal, vault, fingerprint(solver, params), cases, token)
            path.write_bytes(original)
        rejects(score, vault, stamp, seal, vault)
        reveal(vault, stamp, cases, token)
        rejects(reveal, vault, stamp, cases, token)
        path = vault / "opened" / f"{IDS[0]}.json"
        path.write_bytes(b"tampered")
        rejects(score, vault, stamp, seal, vault)
        path.write_bytes(cases[IDS[0]])
        require(score(vault, stamp, seal, vault)["pass"] == 0, "absent rows passed")
        for p in seal["projects"]:
            i = p["id"]
            folder = vault / str(i)
            folder.mkdir()
            evidence = {}
            for name in seal["thresholds"]["gates"] + ["constraint_1"]:
                raw = encode([i, name])
                evidence[name] = {"status": "PASS", "sha256": digest(raw)}
                (folder / (name + ".bin")).write_bytes(raw)
            review = {"status": "PASS", "reviewer": "mock", "id": i,
                      **dict.fromkeys(AXES, "PASS"),
                      "input_sha256": p["sha256"], "freeze_sha256": token,
                      "evidence": evidence, **seal["budget"], **dict.fromkeys(ZERO, 0),
                      **dict.fromkeys(COUNTS, 1)}
            (folder / "review.json").write_bytes(encode(review))
        require(score(vault, stamp, seal, vault)["meets_threshold"], "fixture rejected")
        hashes = {k: v["sha256"] for k, v in evidence.items()}

        def expect(report, expected):
            actual, reason = classify(report, p, token, seal["budget"], hashes)
            require(actual == expected, "unexpected classification at " + reason)

        for key in review:
            expect({k: v for k, v in review.items() if k != key}, "UNKNOWN")
        for key in ZERO + tuple(seal["budget"]):
            expect({**review, key: review[key] + 1}, "FAIL")
        for key in (*ZERO, *COUNTS, *seal["budget"]):
            for wrong in (False, -1, None, "1"):
                expect({**review, key: wrong}, "UNKNOWN")
        for key in ("input_sha256", "freeze_sha256", "id"):
            expect({**review, key: "swapped"}, "UNKNOWN")
        for axis in AXES:
            expect({**review, axis: "FAIL"}, "FAIL")
            expect({**review, axis: "UNKNOWN"}, "UNKNOWN")
        for key in evidence:
            partial = {k: v for k, v in evidence.items() if k != key}
            expect({**review, "evidence": partial}, "UNKNOWN")
            for status in STATES:
                detail = {**evidence[key], "status": status}
                expect({**review, "evidence": {**evidence, key: detail}},
                       "UNKNOWN" if status == "UNSUPPORTED" else status)
        expect({**review, "connected_nets": 0}, "FAIL")
        expect({**review, "electrical_verified": 0}, "UNKNOWN")
        expect({**review, "required_nets": 0, "connected_nets": 0}, "UNKNOWN")
        (folder / "constraint_1.bin").write_bytes(b"changed")
        for status in STATES:
            (folder / "review.json").write_bytes(encode({**review, "status": status}))
            result = score(vault, stamp, seal, vault)
            require(result["total"] == 5 and result["pass"] == 4 and
                    not result["meets_threshold"] and result["projects"][-1]["status"] ==
                    ("UNKNOWN" if status == "PASS" else status), "denominator drift")
        publish(vault / "first-score.json", encode(result))
        rejects(publish, vault / "first-score.json", b"replacement")
    print("Synthetic custody, scoring and negative controls passed. No real results.")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError, TypeError, RecursionError) as exc:
        # Do not echo malformed private data, file names or invocation arguments.
        msg = str(exc) if type(exc) is ValueError else type(exc).__name__
        print("Holdout rejected: " + msg, file=sys.stderr)
        sys.exit(2)
