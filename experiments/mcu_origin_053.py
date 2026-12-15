"""Read-only source-to-CAM binding for generated MCU review packages."""

import argparse
from collections import Counter
from copy import deepcopy
import csv
import io
import json
from pathlib import Path

import mcu_window_053 as window
from stack_parts_051 import deck_key

PUBLIC = Path("examples/acceptance/public.json")
POLICY = Path("library/brief/screen.json")


def check(condition, code):
    if not condition:
        raise ValueError(code)


def digest(obj):
    return window.sha(
        json.dumps(
            obj,
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
    )


def packet(package):
    # Bind byte identities before interpreting source, candidate and final files.
    files = {}
    for path in package.rglob("*"):
        check(
            not path.is_symlink() and path.resolve().is_relative_to(package.resolve()),
            "E_SYMLINK",
        )
        if path.is_file():
            files[path.relative_to(package).as_posix()] = path.read_bytes()
    receipt = files.pop("receipt.json")
    r = window.read(receipt)
    entries = {k: window.sha(v) for k, v in files.items()}
    check(entries == r["entries"], "E_RECEIPT")
    check(r["schema"] == "ReviewPackage/1" and r["engine"] == "mcu_carrier", "E_SCHEMA")
    check(
        digest(
            [
                entries[k]
                for k in (
                    "request.json",
                    "design.json",
                    "schematic.json",
                    "cam/manifest.json",
                )
            ]
        )
        == r["revision"],
        "E_REVISION",
    )
    check(
        r["brief_digest"] == entries["request.json"]
        and digest(r["execution"]) == r["execution_digest"]
        and r["policy_digest"] == window.sha(POLICY.read_bytes()),
        "E_DIGEST",
    )
    manifest = window.read(files["cam/manifest.json"])
    check(
        manifest
        == {
            k[4:]: v
            for k, v in entries.items()
            if k.startswith("cam/") and k != "cam/manifest.json"
        },
        "E_MANIFEST",
    )
    p = {k[:-5]: window.read(v) for k, v in files.items() if k.endswith(".json")}
    p["receipt"] = r
    for key in ("BOM", "placement"):
        rows = list(
            csv.reader(
                io.StringIO(files["cam/" + key + ".csv"].decode("utf-8"), newline=""),
                strict=True,
            )
        )
        p[key] = rows
    return p, window.sha(receipt)


def selected_trial(r, d, s):
    """Bind the trial using both hashes. Repairs can change copper without changing the board key."""
    route = digest(d["routes"])
    key = d["key"]
    mpn = d["schematic"]["bom"][s["mux"]["controller"]]
    timing = s["timing"]
    check(
        timing["parent"] == timing["candidate_key"] == key
        and timing["routes_sha256"] == route
        and timing["changed"] is False
        and timing["selected"] == timing["current"],
        "E_TIMING_BIND",
    )
    if s.get("clock_change"):
        check(timing["selected"] == s["clock_change"]["new"], "E_CLOCK_BIND")
    samples = r["power"]["cases"]
    check(
        len(samples) == len(d["physical"]["cases"]) > 0
        and all(
            row["index"] == i and row["solved"]["board"] == key
            for i, row in enumerate(samples)
        ),
        "E_POWER_BIND",
    )
    trials = r["earlier_attempts"]
    plans = [
        row
        for row in trials
        if row.get("stage") == "copper"
        and row["ok"] is True
        and row["revision"] == key
        and row["stock"] == s["laminate"]
        and row["history"] == s["history"]
        and row.get("clock") == s.get("clock_change")
    ]
    check(len(plans) == 1, "E_PLAN_BIND")
    variants = plans[0]["trials"]
    selected = [
        j
        for j, row in enumerate(variants)
        if row["ok"] is True and row["key"] == key and row["route_sha256"] == route
    ]
    check(len(selected) == 1, "E_TRIAL_BIND")
    search = [row for row in trials if row.get("stage") == "controller_search"]
    if search:
        check(len(search) == 1 and search[0]["selected"] == mpn, "E_CONTROLLER_BIND")
        owners = [
            row
            for row in search[0]["options"]
            if row["controller"] == mpn and row["ok"] is True
        ]
        check(
            len(owners) == 1
            and owners[0]["key"] == key
            and owners[0]["parts"] == len(d["board"]["parts"])
            and owners[0]["routes_sha256"] == route
            and owners[0]["screen"] == r["signal_check"],
            "E_OPTION_BIND",
        )
    return dict(
        controller=mpn,
        controller_search_recorded=bool(search),
        power_cases=len(samples),
        copper_trial_count=len(variants),
        matched_index_zero_based=selected[0],
    )


def clean_projection(p):
    """A completed drawing may still be held. Require clean, full coverage here."""
    project = p["design"]
    sheet = p["schematic"]
    review = sheet["review"]
    projection = p["receipt"]["projection"]
    check(
        bool(sheet["pages"])
        and project["status"] == "review_only"
        and project["ok"] is True
        and project["open"] == [],
        "E_PROJECTION",
    )
    expected = dict(
        ok=True,
        status="schematic_review_only",
        held=False,
        route_state="no_cold_opens",
        open_count=0,
        open_sample=[],
        conflict_count=0,
        upstream_ok=True,
        upstream_status=project["status"],
        measured=False,
        qualified=False,
        electrical_pass=None,
        coverage=dict(complete=True, net=None, part=None, path=None),
        pages=len(sheet["pages"]),
    )
    details = dict(
        held=False,
        conflicts=[],
        cold_open=[],
        reported_open=[],
        route_state="no_cold_opens",
        measured=False,
        qualified=False,
    )
    for actual, wanted in (
        (projection, expected),
        (review, details),
        (
            review["upstream"],
            dict(
                ok=True,
                status=project["status"],
                solution_ok=True,
                solution_status=project["status"],
            ),
        ),
        (sheet, dict(coverage=expected["coverage"])),
    ):
        check(
            all(k in actual for k in wanted)
            and digest({k: actual[k] for k in wanted}) == digest(wanted),
            "E_PROJECTION",
        )


def provenance(p):
    r, d, s, q, u, a, m, t = (
        p[n]
        for n in (
            "receipt",
            "design",
            "source",
            "schematic",
            "review",
            "assembly",
            "cam/process",
            "request",
        )
    )
    board = d["board"]
    ex = r["execution"]
    public = window.read(PUBLIC.read_bytes())
    reqs = [row for row in public["projects"] if row["requirement"] == t["text"]]
    check(
        len(reqs) == 1
        and t
        == dict(
            op="hardware_brief",
            stage="review",
            text=reqs[0]["requirement"],
            size_mm=reqs[0]["size_mm"],
            layers=reqs[0]["layers"],
        )
        and ex
        == dict(
            op="hardware_project", books=r["books"], common=public["common"], brief=t
        ),
        "E_PUBLIC",
    )
    check(
        s["source"] == r["design_spec"]
        and s["source"]["text"] == r["base_spec"]["text"] == t["text"],
        "E_SPEC",
    )
    check(
        all(
            v.get(k) is False
            for v in (r, d, u, s)
            for k in ("measured", "qualified", "production")
        ),
        "E_EVIDENCE_LEVEL",
    )
    check(
        all(v["ok"] is True for v in (d, u, s, u["candidate"])) and d["open"] == [],
        "E_STATE",
    )
    # This screen deliberately covers the frozen pre-probed profile only.
    # Refuse pre-DFT drift; do not mix base operating results with new copper.
    check(
        s["key"] == s["base_key"] == d["base_key"] == r["source_key"] == d["key"]
        and all(
            s[k] == d[k]
            for k in (
                "board",
                "routes",
                "schematic",
                "fixture",
                "contacts",
                "regulation",
                "bypass",
            )
        ),
        "E_SOURCE_BIND",
    )
    check(
        all(
            u["candidate"][k] == d[k]
            for k in (
                "key",
                "base_key",
                "board",
                "routes",
                "open",
                "contacts",
                "fixture",
            )
        ),
        "E_CANDIDATE_BIND",
    )
    check(
        all(u[k] == r[k] for k in ("power", "access", "holds"))
        and r["signal_check"] == s["signal_check"]
        and d["physical"]["cases"]
        == [{"conditions": row["conditions"]} for row in s["physical"]["cases"]],
        "E_CONDITIONS",
    )
    clean_projection(p)
    projection = r["projection"]
    check(
        deck_key(board)
        == d["key"]
        == r["board"]
        == u["board"]
        == projection["board"]
        == m["key"]
        == a["board"]
        == q["board"],
        "E_KEY",
    )
    check(
        u["artifact"]["manifest_sha256"] == r["entries"]["cam/manifest.json"]
        and u["artifact"]["mismatch_count"] == 0
        and u["artifact"]["differences"] == []
        and u["artifact"]["files"] == 1 + len(p["cam/manifest"]),
        "E_ARTIFACT",
    )
    check(
        projection["mapping_sha256"] == r["entries"]["schematic.json"]
        and q["review"]["routes_sha256"] == digest(d["routes"]),
        "E_MAPPING",
    )
    logical = d["schematic"]
    bom = logical["bom"]
    nets = logical["nets"]
    nc = logical["nc"]
    logic_sha = digest([bom, nets, nc])
    check(
        projection["schematic_sha256"] == q["binding"]["schematic_sha256"] == logic_sha
        and q["binding"] == u["assembly"]
        and q["binding"]["binding"] == "exact",
        "E_SCHEMATIC",
    )
    instances = board["parts"]
    refs = sorted(bom)
    poses = {v["id"]: v for v in instances}
    check(
        len(poses) == len(instances) == len(bom) > 0
        and {v["id"]: v["mpn"] for v in instances} == bom == q["schematic"]["bom"],
        "E_BOM",
    )
    # The repair log can contain multiple substitutions for one reference,
    # followed by a later crystal/load-capacitor change. Never use the first
    # historical substitution as a current BOM.
    final = {}
    for change in s["changes"]:
        if "new" in change:
            ref = change["id"]
            check(ref not in final or final[ref] == change["old"], "E_CHANGE_CHAIN")
            final[ref] = change["new"]
    prior = bom
    clock = s.get("clock_change")
    if clock:
        check(
            clock["after"] == s["key"]
            and clock["to"] == bom
            and set(clock["from"]) == set(bom),
            "E_CLOCK",
        )
        prior = clock["from"]
    check(all(prior.get(k) == v for k, v in final.items()), "E_CHANGED_BOM")
    check(
        p["BOM"][0] == ["ref", "part"]
        and sorted(p["BOM"][1:]) == [[k, bom[k]] for k in refs],
        "E_CAM_BOM",
    )
    check(
        p["placement"][0] == ["ref", "x_um", "y_um", "face", "ccw_after_mirror"]
        and sorted(p["placement"][1:])
        == [
            [
                k,
                *map(str, poses[k]["at"]),
                "B" if poses[k]["bottom"] else "T",
                str(poses[k]["rot"]),
            ]
            for k in refs
        ],
        "E_CAM_PLACEMENT",
    )
    assembly = {v["id"]: v for v in a["parts"]}
    check(
        len(assembly) == len(a["parts"]) == len(refs)
        and set(assembly) == set(q["parts"]) == set(bom),
        "E_PARTS",
    )
    for k in refs:
        v, h, f = poses[k], assembly[k], q["parts"][k]
        check(
            v["mpn"] == h["mpn"] == f["mpn"]
            and v["rot"] == h["rotation"] == f["rotation"]
            and v["at"] == h["at"] == f["at_um"]
            and v["bottom"] == f["bottom"],
            "E_ASSEMBLY",
        )

    def partition(q):
        return sorted(
            [(t, n) for n, pins in q["nets"].items() for t in pins]
            + [(t, "") for t in q["nc"]]
        )

    pins = partition(logical)
    check(
        len({t for t, n in pins}) == len(pins)
        and pins
        == partition(q["schematic"])
        == sorted((v["id"], v["net"]) for v in q["terminals"]),
        "E_NETLIST",
    )
    legend = sorted((v["id"], v["net"], v["at"]) for h in a["parts"] for v in h["pins"])
    check(
        legend == sorted((v["id"], v["net"], v["at_um"]) for v in q["terminals"]),
        "E_LEGEND",
    )
    counts = dict(parts=len(bom), nets=len(nets), nc=len(nc), terminals=len(pins))
    check(
        all(q["binding"][k] == projection[k] == v for k, v in counts.items()), "E_COUNT"
    )
    return dict(
        selection=selected_trial(r, d, s),
        **counts,
        distinct_mpn=len(Counter(bom.values())),
        mpn_quantities=dict(sorted(Counter(bom.values()).items())),
        clock_changed=[k for k in refs if prior[k] != bom[k]],
        verified_substitution_refs=sorted(final),
        board=d["key"],
        revision=r["revision"],
        bom_sha256=digest(bom),
        schematic_sha256=logic_sha,
        routes_sha256=digest(d["routes"]),
        cam_sha256=r["entries"]["cam/manifest.json"],
        evidence_files=len(r["entries"]),
        execution_sha256=r["execution_digest"],
    )


def mutations(p):
    rejected = {}

    def case(name, fn, code):
        x = deepcopy(p)
        fn(x)
        try:
            provenance(x)
        except ValueError as exc:
            check(str(exc) == code, "E_MUTATION_DIAGNOSIS " + name + " " + str(exc))
            rejected[name] = code
            return
        raise AssertionError("accepted " + name)

    ref = p["BOM"][1][0]
    case(
        "wrong_public_input",
        lambda x: x["request"].update(text="other input"),
        "E_PUBLIC",
    )
    case(
        "wrong_design_spec",
        lambda x: x["source"]["source"].update(core_ma=-1),
        "E_SPEC",
    )
    case(
        "claim_hardware",
        lambda x: x["receipt"].update(measured=True),
        "E_EVIDENCE_LEVEL",
    )
    case(
        "source_material",
        lambda x: x["source"]["schematic"]["bom"].update({ref: "other"}),
        "E_SOURCE_BIND",
    )
    case("source_copper", lambda x: x["source"]["routes"].pop(), "E_SOURCE_BIND")
    case(
        "candidate_copper",
        lambda x: x["review"]["candidate"]["routes"].pop(),
        "E_CANDIDATE_BIND",
    )
    case(
        "candidate_contact",
        lambda x: x["review"]["candidate"]["contacts"].pop(),
        "E_CANDIDATE_BIND",
    )
    case("power_record", lambda x: x["review"]["power"]["cases"].pop(), "E_CONDITIONS")
    case(
        "load_record", lambda x: x["design"]["physical"]["cases"].pop(), "E_CONDITIONS"
    )
    case("stale_board", lambda x: x["cam/process"].update(key="other"), "E_KEY")
    case(
        "stale_manifest",
        lambda x: x["review"]["artifact"].update(manifest_sha256="other"),
        "E_ARTIFACT",
    )
    case(
        "stale_routes",
        lambda x: x["schematic"]["review"].update(routes_sha256="other"),
        "E_MAPPING",
    )
    case(
        "stale_logic",
        lambda x: x["receipt"]["projection"].update(schematic_sha256="other"),
        "E_SCHEMATIC",
    )
    case(
        "sheet_bom",
        lambda x: x["schematic"]["schematic"]["bom"].update({ref: "other"}),
        "E_BOM",
    )
    case("csv_bom", lambda x: x["BOM"][1].__setitem__(1, "other"), "E_CAM_BOM")
    case("duplicate_bom_line", lambda x: x["BOM"].append(x["BOM"][1]), "E_CAM_BOM")
    case(
        "rotated_part",
        lambda x: x["placement"][1].__setitem__(4, "13"),
        "E_CAM_PLACEMENT",
    )
    case(
        "wrong_side",
        lambda x: x["placement"][1].__setitem__(3, "invalid"),
        "E_CAM_PLACEMENT",
    )
    case("missing_part", lambda x: x["assembly"]["parts"].pop(), "E_PARTS")
    case(
        "wrong_part",
        lambda x: x["assembly"]["parts"][0].update(mpn="other"),
        "E_ASSEMBLY",
    )
    case(
        "sheet_pin",
        lambda x: x["schematic"]["terminals"][0].update(net="other"),
        "E_NETLIST",
    )
    case(
        "map_position",
        lambda x: x["assembly"]["parts"][0]["pins"][0].update(at=[-1, -1]),
        "E_LEGEND",
    )
    case("count", lambda x: x["receipt"]["projection"].update(nets=0), "E_COUNT")
    tests = {
        "projection": {
            "ok": False,
            "upstream_status": "failed",
            "held": True,
            "conflict_count": 1,
            "open_count": 7,
            "route_state": "invalid",
            "upstream_ok": False,
            "electrical_pass": True,
            "qualified": True,
            "measured": True,
            "open_sample": ["mismatch"],
            "coverage": {"complete": False},
            "pages": 1234,
            "status": "binding_conflict",
        },
        "mapping": {
            "conflicts": [{"issue": "board_key_changed"}],
            "held": True,
            "cold_open": ["unmatched"],
            "reported_open": ["unmatched"],
            "route_state": "invalid",
        },
    }
    for section, changes in tests.items():
        for key, value in changes.items():

            def change(x, name=section, field=key, replacement=value):
                record = (
                    x["receipt"]["projection"]
                    if name == "projection"
                    else x["schematic"]["review"]
                )
                record[field] = replacement

            case(section + "." + key, change, "E_PROJECTION")
    case(
        "projection.incomplete",
        lambda x: x["schematic"]["coverage"].update(complete=False),
        "E_PROJECTION",
    )
    case(
        "projection.solution_failed",
        lambda x: x["schematic"]["review"]["upstream"].update(solution_ok=False),
        "E_PROJECTION",
    )
    case(
        "projection.boolean_count",
        lambda x: x["receipt"]["projection"].update(open_count=False),
        "E_PROJECTION",
    )
    case(
        "projection.missing_scope",
        lambda x: x["receipt"]["projection"].pop("electrical_pass"),
        "E_PROJECTION",
    )

    if p["source"].get("clock_change"):
        case(
            "old_clock",
            lambda x: x["source"]["clock_change"].update(
                to=x["source"]["clock_change"]["from"]
            ),
            "E_CLOCK",
        )
    edits = [i for i, v in enumerate(p["source"]["changes"]) if "new" in v]
    if edits:
        case(
            "latest_change",
            lambda x: x["source"]["changes"][edits[-1]].update(new="other"),
            "E_CHANGED_BOM",
        )
    if len(edits) > 1:
        if len({p["source"]["changes"][i]["id"] for i in edits}) < len(edits):

            def break_chain(x):
                seen = set()
                for i in edits:
                    row = x["source"]["changes"][i]
                    if row["id"] in seen:
                        row["old"] = "other"
                        return
                    seen.add(row["id"])

            case("broken_change_chain", break_chain, "E_CHANGE_CHAIN")

    def picked(x, stage):
        return next(
            v
            for v in x["receipt"]["earlier_attempts"]
            if v.get("stage") == stage and v.get("ok", True)
        )

    def wrong_power(x):
        for name in ("review", "receipt"):
            x[name]["power"]["cases"][0]["solved"].update(board="other")

    def stale_route(x):
        for row in x["receipt"]["earlier_attempts"]:
            if row.get("stage") == "copper" and row.get("ok"):
                for trial in row["trials"]:
                    if trial.get("ok"):
                        trial.update(route_sha256="stale")

    case(
        "timing_after_route_change",
        lambda x: x["source"]["timing"].update(routes_sha256="other"),
        "E_TIMING_BIND",
    )
    case("power_both_copies_wrong", wrong_power, "E_POWER_BIND")
    case("stale_copper_trials", stale_route, "E_TRIAL_BIND")
    case(
        "missing_copper_log",
        lambda x: x["receipt"].update(earlier_attempts=[]),
        "E_PLAN_BIND",
    )
    if any(
        v.get("stage") == "controller_search" for v in p["receipt"]["earlier_attempts"]
    ):
        case(
            "wrong_controller",
            lambda x: picked(x, "controller_search").update(selected="other"),
            "E_CONTROLLER_BIND",
        )
        case(
            "omitted_search_option",
            lambda x: picked(x, "controller_search").update(options=[]),
            "E_OPTION_BIND",
        )
    return rejected


def same_report(stored, fresh, kind):
    # Mutations are not cached evidence for the current board. Compare every
    # other field including gaps and method identities to a cold independent read.
    original = deepcopy(stored)
    current = json.loads(json.dumps(fresh, allow_nan=False))
    if kind == "window":
        for v in (original, current):
            for key in ("process", "probe"):
                check(isinstance(v.get(key), dict), "E_STALE_WINDOW")
                v[key].pop("mutations", None)
            v["probe"].pop("supplemental_negative_fixtures", None)
    else:
        for v in (original, current):
            v.pop("counterexamples", None)
    check(digest(original) == digest(current), "E_STALE_" + kind.upper())


def audit(package, mutate=False, cam_report=None, window_report=None):
    p, sha = packet(package)
    report = provenance(p)
    report["receipt_sha256"] = sha
    report["method_sha256"] = window.sha(Path(__file__).read_bytes())
    report["public_sha256"] = window.sha(PUBLIC.read_bytes())
    report["policy_sha256"] = window.sha(POLICY.read_bytes())
    win = window.audit(package)
    check(
        win["receipt_sha256"] == sha
        and win["board"] == report["board"]
        and win["revision"] == report["revision"],
        "E_REVIEW",
    )
    report["cross_check"] = dict(
        window_method=win["method_sha256"],
        dependencies=win["dependencies"],
        nominal=win["process"]["nominal_design"],
        power_probe=win["probe"]["m11"],
        unresolved=win["process"]["unresolved"],
    )
    report["rejected"] = mutations(p) if mutate else {}
    linked = {}
    for kind, path in (("cam", cam_report), ("window", window_report)):
        if path:
            raw = path.read_bytes()
            stored = window.read(raw)
            fresh = win if kind == "window" else window.family.inspect(package)
            same_report(stored, fresh, kind)
            linked[kind] = window.sha(raw)
            if mutate:
                for name, key in (
                    (
                        "wrong_hash",
                        "receipt_sha256" if kind == "window" else "package_sha256",
                    ),
                    ("wrong_metrics", "process" if kind == "window" else "copper"),
                ):
                    bad = deepcopy(stored)
                    bad[key] = "changed"
                    try:
                        same_report(bad, fresh, kind)
                    except ValueError as exc:
                        check(
                            str(exc) == "E_STALE_" + kind.upper(),
                            "E_MUTATION_DIAGNOSIS",
                        )
                        report["rejected"][kind + "_" + name] = str(exc)
                    else:
                        raise AssertionError("accepted " + kind + " " + name)
    report["provided_reports_compared_without_mutation_logs"] = linked
    check(packet(package)[1] == sha, "E_REVISION_CHANGED")
    report.update(
        binding="PASS",
        production="UNKNOWN",
        measured=False,
        qualified=False,
        scope="Same-revision manufacturing evidence, not an electrical pass or a verification of functional behavior.",
    )
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cam-report", type=Path)
    parser.add_argument("--window-report", type=Path)
    parser.add_argument("--mutate", action="store_true")
    args = parser.parse_args()
    check(not args.out.resolve().is_relative_to(args.package.resolve()), "E_OUTPUT")
    result = audit(args.package, args.mutate, args.cam_report, args.window_report)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    print(
        result["revision"],
        result["binding"],
        result["parts"],
        result["terminals"],
        result["cross_check"]["nominal"],
        result["cross_check"]["power_probe"],
        len(result["rejected"]),
    )
