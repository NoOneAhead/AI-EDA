"""Independent review of a released repair, bound to its revision and copper.

Historical export regression stays read-only. This checker never imports a
solver's qualification flag as a contract result.
"""

from collections import Counter
from pathlib import Path
from copy import deepcopy
import argparse
import json
from math import isfinite
from common_024 import read, save, sha
from cam_022 import verify
from finish_051 import check as drill_check
from verify_048 import drawing

FAIL, UNKNOWN, UNSUPPORTED, PASS = "FAIL", "UNKNOWN", "UNSUPPORTED", "PASS"
STATES = (FAIL, UNSUPPORTED, UNKNOWN, PASS)
GROUPS = {
    1: ["M01"],
    2: ["M02"],
    3: ["M03", "M04", "M05", "M06", "M07", "M08", "M14"],
    4: ["M09", "M10", "M11"],
    5: ["M12"],
    6: ["M13"],
}
START = {
    f"M{k:02}": FAIL if k in {7, 9, 10} else UNSUPPORTED if k in {1, 13} else UNKNOWN
    for k in range(1, 14)
}


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def combine(statuses):
    values = list(statuses)
    need(values and all(x in STATES for x in values), "invalid evidence state")
    return min(values, key=STATES.index)


def close(records):
    ids = {v for row in GROUPS.values() for v in row}
    need(set(records) == ids, "incomplete register")
    totals = {
        k: combine(records[i]["status"] for i in names) for k, names in GROUPS.items()
    }
    resolved = sorted(
        k for k in START if records[k]["status"] == PASS and START[k] != PASS
    )
    additions = sorted(ids - START.keys())
    active = [k for k in sorted(ids) if records[k]["status"] != PASS]
    changes = {
        k: [START[k], records[k]["status"]]
        for k in START
        if START[k] != records[k]["status"]
    }
    regressions = sorted(k for k, (a, b) in changes.items() if (a == PASS or b == FAIL))
    return dict(
        groups=totals,
        status=combine(totals.values()),
        start=START,
        closed=resolved,
        new=additions,
        remaining=active,
        counts=dict(Counter(records[k]["status"] for k in active)),
        changes=changes,
        regressions=regressions,
        records=records,
    )


def match_design(a, b):
    need(
        a["key"] == b["key"]
        and a["board"] == b["board"]
        and a["routes"] == b["routes"],
        "foreign revision or copper",
    )
    need(not a["open"] and not b["open"], "open routes")


def partition(d):
    pins = {}
    bom = {}
    for p in d["board"]["parts"]:
        ref = p["id"]
        need(ref not in bom and p["mpn"], "missing or duplicate BOM record")
        bom[ref] = p["mpn"]
        for pin, *_ in p["package"]["sites"]:
            name = ref + "." + pin
            need(name not in pins, "duplicate physical terminal")
            pins[name] = p["bind"].get(pin)
    s = d["schematic"]
    need(s["bom"] == bom, "component mismatch")
    logical = [(pin, net) for net, names in s["nets"].items() for pin in names]
    logical.extend((pin, None) for pin in s["nc"])
    need(
        len(logical) == len(pins) and dict(logical) == pins,
        "terminal partition mismatch",
    )
    need(
        Counter(r["net"] for r in d["routes"]) == Counter(s["nets"].keys()),
        "net census",
    )
    return dict(parts=len(bom), pins=len(pins), nc=len(s["nc"]), nets=len(s["nets"]))


def replay(root, idx, d, engine, lib):
    q = read(root / "summary.json")
    v = q["opened"]
    need(
        q["engine"] == engine
        and v["board"] == d["key"]
        and v["revision"] == idx["revision"]
        and v["manifest_sha256"] == idx["entries"]["cam/manifest.json"],
        "edit lineage",
    )
    base = read(root / "before.json")
    need(base == d, "edit source")
    new = read(root / "after.json")
    cold = root / "cold"
    switched = read(cold / "receipt.json")
    need(
        read(cold / "design.json") == new
        and new["schematic"] == base["schematic"]
        and new["contacts"] == base["contacts"],
        "cold replay mismatch",
    )
    need(
        switched["parent"] == v["revision"]
        and switched["revision"] == q["updated"]["revision"]
        and switched["board"] == new["key"] != base["key"],
        "revision mismatch",
    )
    from peer_origin_061 import inventory
    from package_046 import revision
    from hashlib import sha256
    from common_024 import enc

    need(inventory(cold) == switched["entries"], "cold export hash")
    changed = read(root / "replay.json")["moves"]
    need(changed == switched["moves"] and len(changed) == 1, "mutation chain")
    physical = revision(switched["entries"])
    fields = [
        "ReviewBranch/1",
        v["revision"],
        switched["moves"][0],
        switched["library_sha256"],
        physical,
    ]
    need(
        switched["schema"] == fields[0]
        and switched["physical_revision"] == physical
        and sha256(enc(fields)).hexdigest() == switched["revision"],
        "invalid physical or edit revision",
    )
    allowed = set()
    old = {p["id"]: p for p in base["board"]["parts"]}
    for step in changed[0]["shifts"]:
        ref = step["id"]
        allowed.update(old[ref]["bind"].values())
        old[ref]["at"] = [
            a + b for a, b in zip(old[ref]["at"], step["delta_um"], strict=True)
        ]
    need(old == {p["id"]: p for p in new["board"]["parts"]}, "unrequested movement")
    previous = {r["net"]: r for r in d["routes"]}
    delta = {r["net"] for r in new["routes"] if previous[r["net"]] != r}
    need(
        delta
        and delta <= allowed
        and len(previous) - len(delta) == q["unaffected"] > 0,
        "nonlocal rewrite",
    )
    need(
        sorted(delta) == q["changed"]
        and q["updated"]["delta"]["segments_retained"] > 0,
        "invalid reuse",
    )
    transport = q["mcp"]
    need(
        any(k["op"] == "review_undo" and not k["error"] for k in transport)
        and any(k["op"] == "review_move" and k["error"] for k in transport),
        "missing undo or rejection",
    )
    need(
        verify(cold / "cam", new["board"], new["routes"], lib) == q["cam"], "edited CAM"
    )
    return dict(
        parent=v["revision"],
        child=switched["revision"],
        changed=sorted(delta),
        unchanged=q["unaffected"],
        cold_digest=sha(cold / "design.json"),
        checked_undo_by="branch_048.verify compares restored design and receipt",
    )


def probe(f, expected):
    try:
        f()
    except ValueError as e:
        need(str(e) == expected, f"unexpected failure {e}")
        return str(e)
    raise ValueError("negative accepted")


def audit(root):
    x = root / "carrier48"
    p = x / "package"
    idx = read(p / "receipt.json")
    d = read(p / "design.json")
    v = read(root / "validation.json")
    engine = v["engine"]
    for path, digest in idx["entries"].items():
        need(sha(p / path) == digest, "package digest")
    for name in (
        "carrier48/independent.json",
        "carrier48/summary.json",
        "carrier48/package/receipt.json",
        "branch48/mcu/summary.json",
    ):
        need(
            sha(root / name) == v["files"]["results/" + name],
            "unlinked validation record",
        )
    q = read(p / "request.json")
    public = read("examples/acceptance/public.json")
    matrix = read(root / "briefs/matrix.json")
    need(
        sha("examples/acceptance/public.json") == matrix["public"], "public input drift"
    )
    (item,) = [i for i in public["projects"] if i["requirement"] == q["text"]]
    need(
        item["layers"] == q["layers"] and item["size_mm"] == q["size_mm"],
        "changed outline",
    )
    need(d["key"] == idx["board"], "stale identity")
    proof = read(x / "independent.json")
    need(proof["inputs"]["logic"] == sha(x / "carrier.json"), "wrong independent input")
    match_design(d, read(x / "carrier.json")["review"]["candidate"])
    match_design(d, read(p / "review.json")["candidate"])
    stats = partition(d)
    draw = drawing(p)
    need(
        stats["pins"] == draw["pins"] and stats["parts"] == draw["parts"],
        "drawing census",
    )
    lib = read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")
    cam = verify(p / "cam", d["board"], d["routes"], lib)
    need(cam == proof["cam"] and cam["status"] == "consistent", "CAM")
    holes = drill_check(p / "cam", d["board"], d["routes"], True)
    need(holes["key"] == d["key"] and holes["rejections"], "hole intent")
    edit = replay(root / "branch48/mcu", idx, d, engine, lib)
    screens = []
    for n, summary in enumerate(read(x / "summary.json")["extra"]):
        job = read(x / f"stress-{n}.source.json")
        need(
            job["board"] == d["board"] and job["routes"] == d["routes"],
            "stale stress copper",
        )
        row = read(x / f"stress-{n}.json")
        need(
            row["board"] == d["key"]
            and abs(row["max_rise_k"] - summary["rise_k"]) < 1e-7,
            "stress binding",
        )
        screens.append(summary)
    clk = proof["carrier"]["clock_tree"]
    rc = proof["carrier"]["i2c"]
    margin = clk["margin_to_400khz_at_positive_drift"]
    need(isfinite(margin) and isfinite(rc["rise_margin_ns"]), "timing margin")
    gates = {}

    def record(k, s, reason, **evidence):
        gates[k] = dict(status=s, reason=reason, evidence=evidence)

    record(
        "M01",
        UNSUPPORTED if q.get("recover") else UNKNOWN,
        "explicit recovery flag",
        request=q,
    )
    record(
        "M02",
        UNKNOWN,
        "matching pin partition and CAM do not cover absolute ratings or ERC",
        **stats,
    )
    record("M03", UNKNOWN, "no upper bound on simultaneous active current")
    record(
        "M04",
        UNKNOWN,
        "loaded regulation, ground current and biased capacitors unresolved",
    )
    record("M05", UNKNOWN, "stress points do not certify load coverage", scans=screens)
    record("M06", UNKNOWN, "crystal start and drive not bounded")
    record(
        "M07",
        FAIL if min(margin, rc["rise_margin_ns"]) < 0 else UNKNOWN,
        "ideal clock tolerance, RC is only one term",
        rate_margin_hz=margin,
        rc_margin_ns=rc["rise_margin_ns"],
    )
    record(
        "M08", UNKNOWN, "contact, indicator and simultaneous I/O evidence incomplete"
    )
    record(
        "M09",
        UNKNOWN,
        "hole finish reconciled, no complete supplier process proof",
        holes=holes["mechanical_and_laser"],
    )
    visible = set(idx["entries"]) >= {"assembly.svg", "assembly.json"}
    record(
        "M10",
        UNKNOWN if visible else FAIL,
        "visible polarity and connector legend",
        present=visible,
    )
    record(
        "M11",
        FAIL if idx["access"]["missing"] else UNKNOWN,
        "test access is a subset of assembly review",
        access=idx["access"],
    )
    record(
        "M12",
        PASS if edit["unchanged"] > 0 and edit["changed"] else FAIL,
        "local edit, cold regeneration, independent artwork, undo and rejection",
        **edit,
    )
    record(
        "M13",
        UNSUPPORTED if "budget" not in idx else UNKNOWN,
        "combined time, RSS and core cap evidence absent",
    )
    record(
        "M14",
        UNKNOWN,
        "verify analog bypass value and bulk capacitor supply contact against manufacturer",
        bypass=d["bypass"],
    )
    report = close(gates)
    attacks = {}
    for field, expected in [
        ("key", "foreign revision or copper"),
        ("routes", "foreign revision or copper"),
    ]:
        attacks[field] = probe(
            lambda: match_design(d, dict(d, **{field: None})), expected
        )
    bad = deepcopy(d)
    bad["schematic"]["nc"].pop()
    attacks["omitted_nc"] = probe(lambda: partition(bad), "terminal partition mismatch")
    bad = deepcopy(d)
    bad["board"]["parts"][0]["mpn"] = "mismatched"
    attacks["changed_bom"] = probe(lambda: partition(bad), "component mismatch")
    attacks["missing_gate"] = probe(
        lambda: close(dict(list(gates.items())[1:])), "incomplete register"
    )
    return dict(
        report,
        project=item["id"],
        revision=idx["revision"],
        board=d["key"],
        engine=engine,
        original=v["engineering"][str(item["id"])],
        evidence_sha256=sha(root / "validation.json"),
        negative=attacks,
        scope="Recovered candidate only, no transfer to any other design",
        physical_production=None,
        hardware_test=None,
        certification=None,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    opt = parser.parse_args()
    need(
        __debug__ and not opt.out.exists(),
        "fresh output and enabled assertions required",
    )
    ledger = audit(opt.results)
    save(opt.out, ledger)
    print(
        json.dumps(
            {k: ledger[k] for k in ("status", "revision", "counts", "closed", "new")}
        )
    )
