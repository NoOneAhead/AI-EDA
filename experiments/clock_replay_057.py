"""Offline replay of the public clock evidence through v0.56. No scoring or board generation."""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys

# Also allows a review copy with these five scripts isolated from the main tree.
HERE = Path(__file__).resolve().parent
ROOT = Path.cwd().resolve()
LEGACY = ROOT / "experiments"
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if HERE != LEGACY:
    sys.path.insert(1, str(LEGACY))

import clock_semantics_057 as semantics  # noqa:E402
import clock_topology_057 as topology  # noqa:E402
import xtal_envelope_057 as crystal  # noqa:E402
from clock_feedback_053 import read, sha, need  # noqa:E402
from clock_fitted_055 import audit as fitted_audit  # noqa:E402

LAST = 56
PUBLIC_PACKAGE = Path("output/v0.56.0/project56/cold/initial/package")
LEGACY_MODULES = (
    "cam_022",
    "clock_feedback_053",
    "copper_graph_042",
    "delivery_042",
    "ether_parts_040",
    "finish_051",
    "harness_parts_044",
    "library_022",
    "mcu_evidence_048",
    "probe_revision_043",
    "rmii_parts_049",
    "stack_parts_051",
)
MODULES = (
    "clock_semantics_057",
    "clock_topology_057",
    "xtal_envelope_057",
    "xtal_slot_057",
    "clock_fitted_055",
    "clock_service_056",
    "clock_applicability_060",
    "clock_spatial_060",
)


def canonical(data):
    return json.dumps(
        data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf8")


def checksum(data):
    return sha256(canonical(data)).hexdigest()


def same(u, v, label):
    need(canonical(u) == canonical(v), label)


def methods():
    files = {Path(__file__).name: sha(Path(__file__))}
    for directory, modules in ((HERE, MODULES), (LEGACY, LEGACY_MODULES)):
        for name in modules:
            file = directory / (name + ".py")
            mod = sys.modules.get(name)
            need(
                mod and Path(mod.__file__).resolve() == file.resolve(),
                "unexpected module source " + name,
            )
            files[file.name] = sha(file)
    files[crystal.CARD_PATH.name] = sha(crystal.CARD_PATH)
    return files


def current_inputs(package, expected_receipt=None, *, published_056=False):
    from clock_feedback_053 import packet

    need(not package.is_symlink() and package.is_dir(), "current package")
    receipt_file = package / "receipt.json"
    need(receipt_file.is_file() and not receipt_file.is_symlink(), "receipt")
    digest = sha(receipt_file)
    if expected_receipt is not None:
        need(expected_receipt == digest, "wrong receipt anchor")
    receipt = read(receipt_file)
    names = set()
    for file in package.rglob("*"):
        need(
            not file.is_symlink() and file.resolve().is_relative_to(package.resolve()),
            "linked input",
        )
        if file.is_file():
            names.add(file.relative_to(package).as_posix())
    need(
        names == set(receipt["entries"]) | {"receipt.json"}
        and {"assembly.json", "review.json", "cam/BOM.csv", "cam/placement.csv"}
        <= names,
        "current manifest entries",
    )
    src, identity = packet(package)
    need(identity["receipt_sha256"] == digest, "unstable receipt")
    req = read(package / "request.json")
    semantics.parse(req)
    common, _ = semantics.target()
    same(
        receipt["execution"],
        dict(op="hardware_project", books=[], common=common, brief=req),
        "current public operation",
    )
    need(
        receipt["schema"] == "ReviewPackage/1"
        and receipt["engine"] == "mcu_carrier"
        and not receipt["books"],
        "public carrier",
    )
    same(receipt["design_spec"], src["source"], "current design")
    need(
        receipt["design_spec"]["text"] == req["text"] == receipt["base_spec"]["text"],
        "current request",
    )
    need(
        checksum(receipt["execution"]) == receipt["execution_digest"]
        and receipt["brief_digest"] == identity["request_sha256"]
        and receipt["policy_digest"] == sha(Path("library/brief/screen.json")),
        "policy or execution",
    )
    for k, w in (
        ("ambient_c", "ambient_c"),
        ("dc_path_drop_fraction_max", "max_drop_fraction"),
        ("max_temperature_rise_c", "max_rise_c"),
    ):
        need(
            common[k] == src["source"][w] == receipt["base_spec"][w],
            "current constraints",
        )
    review = read(package / "review.json")
    design = read(package / "design.json")
    need(
        all(
            v[k] is False
            for v in (receipt, src, design, review)
            for k in ("measured", "production", "qualified")
        ),
        "no production claims",
    )
    need(
        src["open"] == design["open"] == []
        and all(v["ok"] is True for v in (src, design, review, review["candidate"])),
        "current packet is incomplete",
    )
    t = src["timing"]
    proof = fitted_audit(src, required=True, published_056=published_056)
    need(
        proof["hardware"] == dict(status="UNKNOWN", measured=False),
        "clock hardware scope",
    )
    signal = src["signal_check"]
    need(
        t["parent"]
        == t["candidate_key"]
        == identity["board"]
        == src["base_key"]
        == design["base_key"]
        and t["changed"] is False
        and t["selected"] == t["current"],
        "current timing candidate",
    )
    # A package without an independent contract exposes component evidence only.
    need(
        proof["m07"]["status"] == signal["service"]["status"]
        and proof["m07"]["guaranteed_hz"] == signal["service"]["guaranteed_hz"],
        "current service",
    )
    extra = {}
    if proof["source"] is not None:
        extra["reviewed"] = dict(
            source=proof["source"],
            binding_sha256=checksum(proof["binding"]),
            bounds_sha256=checksum(proof["bounds"]),
            registry_sha256=proof["registry_sha256"],
        )
    return dict(
        **extra,
        identity=identity,
        controller=src["mux"]["mpn"],
        crystal=t["contract"]["crystal"],
        signal=signal,
        service=proof["m07"],
        oscillator=proof["m06"],
        conditional_load_pf=t["selected"]["corner_pf"],
        hardware=proof["hardware"],
        execution_sha256=receipt["execution_digest"],
        policy_sha256=receipt["policy_digest"],
        assembly_sha256=receipt["entries"]["assembly.json"],
        receipt_pinned=expected_receipt is not None,
    )


def reference(package=None, expected_receipt=None):
    # Archive contract and current engineering evidence are never interchangeable.
    historical = semantics.inputs(LAST)
    semantics.linkage(historical)
    need(historical["pkg"] == PUBLIC_PACKAGE.as_posix(), "archived project")
    doc = historical["doc"]
    frozen = dict(
        identity=historical["identity"],
        m06=doc["records"]["M06"],
        m07=doc["records"]["M07"],
        blocker_ids=historical["public"]["results"]["2"]["unresolved"],
        project_status=doc["status"],
        public_sha256=semantics.P0,
        contract_sha256=semantics.C0,
        public_package=historical["pkg"],
    )
    current = current_inputs(
        package if package is not None else PUBLIC_PACKAGE,
        expected_receipt,
        published_056=package is None,
    )
    if package is None:
        same(current["identity"], frozen["identity"], "archive identity")
    return dict(
        archive=frozen,
        subject=current,
        mode="published" if package is None else "explicit_package",
        matches_archive=current["identity"] == frozen["identity"],
        method_inputs=methods(),
    )


def crosscheck(b, anchor):
    h, t, x = b["history"], b["topology"], b["crystal"]
    r = h["current"]
    a = t["actual"]
    p = x["profile"]
    last = h["published"][-1]
    archive = anchor["archive"]
    subject = anchor["subject"]
    same(b["basis"], anchor, "basis")
    need(
        [v["manifest"] for v in h["published"]] == list(semantics.HISTORY.values()),
        "history count or order",
    )
    need(
        last["package"] == archive["public_package"]
        and last["project_status"] == archive["project_status"],
        "wrong version",
    )
    same(last["identity"], archive["identity"], "cross-archive")
    for item in (r, t, x):
        same(item["identity"], subject["identity"], "cross-package")
    need(
        h["public_sha256"] == t["prior"]["public_sha256"] == semantics.P0
        and h["contract_sha256"] == semantics.C0,
        "brief",
    )
    files = anchor["method_inputs"]
    for label, data in zip(MODULES[:3], (h, t, x), strict=True):
        need(data["method"] == files[label + ".py"], "different method")
    need(x["slot_method"] == files["xtal_slot_057.py"], "different geometry method")
    for k, v in t["files"].items():
        need(v == h["review_files"][k], "admission files")
    cards = crystal.checked_cards(x["source_cards"])
    need(x["cards_digest"] == crystal.CARD_SUM, "source cards")
    need(
        x["public_bytes_checked"] is False
        and t["public_bytes_checked"] is False
        and not t["prior"]["st_bytes_checked"]
        and not t["prior"]["pull_document"]["bytes_checked"],
        "offline provenance",
    )
    need(
        h["score_modified"] is False
        and x["gate_modified"] is False
        and t["installed_changes"] == 0
        and not t["qualified"]
        and not any(v["measured"] for v in [t, h, x]),
        "scope",
    )
    need(
        p["controller"] == subject["controller"] == a["mcu"]
        and p["crystal"] == subject["crystal"] == a["crystal"]["mpn"],
        "installed pair",
    )
    need(
        set(s["mpn"] for s in a["shunts"].values()) == {p["shunt"]}
        and len(a["shunts"]) == 2,
        "shunts",
    )
    for k in ("rail_v", "temperature_c"):
        same(p[k], t["conditions"][k], "conditions")
    need(
        r["frozen"] == h["original"] and t["frozen"] == a["stimulus"],
        "unmodified original",
    )
    for k in ("bus_hz", "rise_limit_ns", "total_pf"):
        need(r["frozen"][k] == t["frozen"][k], "work point")
    need(
        r["frozen"]["crystal_hz"]
        == t["frozen"]["hse_hz"]
        == a["crystal"]["frequency_hz"]
        == p["hse_hz"],
        "crystal frequency",
    )
    same(p["status"], subject["oscillator"], "subject oscillator")
    same(p["hardware"], subject["hardware"], "subject hardware")
    same(p["conditional_load_pf"], subject["conditional_load_pf"], "subject load")
    same(t["m07"], subject["service"], "subject service")
    same(t["m07"], r["installed"], "service")
    need(t["m06"] == p["status"]["status"], "M06 projection")
    signal = subject["signal"]
    same(
        signal["unverified"],
        t["remaining"] + t["violations"],
        "missing or negative evidence",
    )
    if anchor["mode"] == "explicit_package":
        same(
            h["review_files"]["library/timing/fitted_clock.json"],
            t["prior"]["registry_sha256"],
            "current registry drift",
        )
    if "reviewed" in subject:
        same(
            subject["reviewed"]["registry_sha256"],
            t["prior"]["registry_sha256"],
            "registry drift",
        )
    same(signal["failures"], t["failures"], "hard failures")
    same(t["remaining"], r["unverified"], "residual")
    same(t["violations"], r["violations"], "violation")
    for label in ("m06", "m07"):
        need(
            (label.upper() in archive["blocker_ids"])
            == (archive[label]["status"] != "PASS"),
            "dropped archived blocker",
        )
    need(archive["m07"]["status"] == last["m07"]["status"], "archived M07")
    if anchor["mode"] == "published":
        need(
            p["status"]["status"] == archive["m06"]["status"]
            and t["m07"]["status"] == archive["m07"]["status"],
            "archive projection",
        )
        e = archive["m06"]["evidence"]
        same(e["capacitance_pf"], p["conditional_load_pf"], "CL model")
        for left, right in (
            ("frequency", "mounted_hz"),
            ("drive", "drive_limit_verified"),
            ("min_gain", "minimum_large_signal_gain"),
        ):
            same(e[left], p["status"][right], "fitted oscillator")
        e = archive["m07"]["evidence"]
        same(e["missing"], t["remaining"], "archived missing evidence")
        same(e["service"], signal["service"], "archived service")
        semantics.close(e["frequency_margin_hz"], r["settled_margin_hz"])
        for key in (
            "settled_margin_hz",
            "finite_target_margin_hz",
            "ideal_fast_margin_hz",
        ):
            semantics.close(r[key], last["m07"][key])
    z = t["digital"]
    budget = r["period_budget"]
    need(
        r["counters_hz"]
        == z["target_hz"]
        == t["frozen"]["bus_hz"]
        == signal["service"]["nominal_counter_hz"],
        "counter",
    )
    need(
        sum(cards["crystals"][p["crystal"]]["ppm"])
        == z["positive_ppm"]
        == a["crystal"]["ppm_pressure"],
        "ppm substitution",
    )
    line = z["clock_bounds"]["fitted_rc_zero_fall"]
    for lhs, rhs in (
        (z["maximum_edge_sum_ns"], budget["allowed_extra_at_fastest_ns"]),
        (z["nominal_ns"], budget["target_ns"]),
        (-line["slack_ns"], budget["minimum_period_excess_ns"]),
        (line["rise_ns"], budget["minimum_model_extra_ns"]),
        (line["signed_upper_minus_target_hz"], r["finite_target_margin_hz"]),
        (signal["rate_margin_hz"], r["settled_margin_hz"]),
        (
            -z["clock_bounds"]["zero_edge_hypothetical"][
                "signed_upper_minus_target_hz"
            ],
            r["ideal_fast_margin_hz"],
        ),
    ):
        semantics.close(lhs, rhs)
    need(
        line["ruled_out_in_this_model"] == budget["target_excluded_in_model"]
        and t["external_pin_family"]["delivered_hz"] is None,
        "false service",
    )
    variants = [(row["controller"], row["crystal"]) for row in x["rows"]]
    need(
        len(set(variants))
        == len(variants)
        == len(cards["devices"]) * len(cards["crystals"])
        and set(variants)
        == {(m, c) for m in cards["devices"] for c in cards["crystals"]},
        "incomplete matrix",
    )
    for row in x["rows"]:
        need(
            row["installed"]
            is (
                row["controller"] == p["controller"] and row["crystal"] == p["crystal"]
            ),
            "alternative as installed",
        )
        for field in (
            "guaranteed_mounted_frequency_hz",
            "verified_startup_gain",
            "guaranteed_drive_uw",
        ):
            need(row[field] is None, "pressure as proof")
    need(
        all(s["fitted"] is False for s in [*t["buffer_pressures"], t["accelerator"]]),
        "active branch as installed",
    )
    need(
        x["packages"]["assembly"] == subject["identity"]["board"]
        and x["motion"]["candidate"] != p["crystal"],
        "unrelated envelope",
    )
    need(b["summary"] == summary(b), "projection")


def summary(b):
    h, t, x = b["history"], b["topology"], b["crystal"]
    anchor = b["basis"]
    subject = anchor["subject"]
    archive = anchor["archive"]
    return dict(
        revision=subject["identity"]["revision"],
        receipt_sha256=subject["identity"]["receipt_sha256"],
        board=subject["identity"]["board"],
        routes_sha256=subject["identity"]["routes_sha256"],
        mode=anchor["mode"],
        matches_archive=anchor["matches_archive"],
        receipt_pinned=subject["receipt_pinned"],
        read_only=True,
        measured=False,
        archive_project=archive["project_status"],
        archive_revision=archive["identity"]["revision"],
        project=archive["project_status"] if anchor["mode"] == "published" else None,
        M06=t["m06"],
        M07=t["m07"]["status"],
        remaining=t["remaining"] + t["violations"],
        **(
            dict(reviewed=subject["reviewed"], violations=t["violations"])
            if "reviewed" in subject
            else {}
        ),
        mounted_service_hz=t["m07"]["guaranteed_hz"],
        conditional_overspeed_margin_hz=h["current"]["settled_margin_hz"],
        finite_edge_shortfall_hz=t["m07"]["finite_edge_shortfall_hz"],
        max_extra_at_fast_counter_ns=t["digital"]["maximum_edge_sum_ns"],
        history=len(h["published"]),
        crystal_pairs=len(x["rows"]),
        module_controls=dict(
            history=len(h["rejected"]),
            topology=len(t["controls"]["rejected"]),
            crystal=len(x["adversarial"]),
        ),
    )


def compare(received, expected):
    crosscheck(received, expected["basis"])
    same(received, expected, "replayed output mismatch")


def injections(b):
    subject = b["basis"]["subject"]["identity"]
    prior = next(
        row["identity"]
        for row in reversed(b["history"]["published"])
        if row["identity"] != subject
    )
    trials = {
        "other_revision": lambda v: v["topology"].update(identity=prior),
        "replace_subject": lambda v: v["basis"]["subject"].update(identity=prior),
        "fictitious_mode": lambda v: v["basis"].update(mode="accepted"),
        "borrow_archive": lambda v: v["history"]["published"][-1].update(
            identity=b["history"]["published"][-2]["identity"]
        ),
        "inject_source_failure": lambda v: v["basis"]["subject"]["signal"].update(
            failures=["not evaluated"]
        ),
        "copied_unbound_assembly": lambda v: v["basis"]["subject"].update(
            assembly_sha256="f" * 64
        ),
        "prior_controller": lambda v: v["crystal"]["profile"].update(
            controller=v["history"]["published"][0]["controller"]
        ),
        "borrowed_method": lambda v: v["crystal"].update(
            method=v["topology"]["method"]
        ),
        "missing_public_version": lambda v: v["history"]["published"].pop(1),
        "hide_initial_failure": lambda v: v["history"]["published"][0]["m07"].update(
            status="PASS"
        ),
        "claim_pdf_check": lambda v: v["crystal"].update(public_bytes_checked=True),
        "wrong_pvt": lambda v: v["topology"]["conditions"].update(
            temperature_c=[25, 25]
        ),
        "sliced_load": lambda v: v["topology"]["frozen"].update(total_pf=100),
        "change_max_drive": lambda v: v["crystal"]["source_cards"]["crystals"][
            v["crystal"]["profile"]["crystal"]
        ].update(dl=10000),
        "startup_claim": lambda v: v["crystal"]["profile"]["status"].update(
            minimum_large_signal_gain=None
            if v["crystal"]["profile"]["status"]["minimum_large_signal_gain"]
            is not None
            else 10
        ),
        "hide_missing": lambda v: v["history"]["current"].update(
            unverified=[] if v["history"]["current"]["unverified"] else ["invented"]
        ),
        "switch_oscillator": lambda v: v["crystal"]["rows"][-1].update(installed=True),
        "pressure_claim": lambda v: v["crystal"]["rows"][0].update(
            guaranteed_drive_uw=0
        ),
        "omit_unhelpful_pair": lambda v: v["crystal"]["rows"].pop(),
        "borrow_external": lambda v: v["topology"]["external_pin_family"].update(
            delivered_hz=v["topology"]["digital"]["target_hz"]
        ),
        "replace_period": lambda v: v["history"]["current"]["period_budget"].update(
            allowed_extra_at_fastest_ns=20
        ),
        "promote_service": lambda v: v["topology"]["m07"].update(
            status="UNKNOWN" if v["topology"]["m07"]["status"] == "PASS" else "PASS"
        ),
        "claim_buffer": lambda v: v["topology"]["accelerator"].update(fitted=True),
        "remove_motion": lambda v: v["crystal"]["motion"].pop("witness_release_shunts"),
        "omit_control": lambda v: v["crystal"]["adversarial"].pop("changed_esr"),
    }
    log = {}
    for name, mutate in trials.items():
        changed = deepcopy(b)
        mutate(changed)
        # The attacker may regenerate the summary and recompute a checksum.
        changed["summary"] = summary(changed)
        try:
            compare(changed, b)
        except (KeyError, ValueError) as exc:
            log[name] = str(exc)
        else:
            raise AssertionError("accepted " + name)
    return log


def run(package=None, expected_receipt=None):
    package = Path(package) if package is not None else None
    path = package if package is not None else PUBLIC_PACKAGE
    basis = reference(package, expected_receipt)
    result = dict(
        schema="ClockArchive/2",
        basis=basis,
        history=semantics.run(path, mutate=True, published_056=package is None),
        topology=topology.check(path, mutate=True, published_056=package is None),
        crystal=crystal.run(path, mutate=True, published_056=package is None),
    )
    result["summary"] = summary(result)
    crosscheck(result, basis)
    rejections = injections(result)
    same(reference(package, expected_receipt), basis, "inputs changed while running")
    return dict(
        result=result, integrated_rejections=rejections, result_sha256=checksum(result)
    )


def verify(data, expected):
    need(checksum(data["result"]) == data["result_sha256"], "result digest")
    compare(data["result"], expected["result"])
    same(data, expected, "control evidence mismatch")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path)
    mode.add_argument("--verify", type=Path)
    parser.add_argument(
        "--package",
        type=Path,
        help="Review this current public package separately from the archive",
    )
    parser.add_argument(
        "--expect-receipt", help="SHA-256 from the caller's independent run"
    )
    args = parser.parse_args()
    if args.out:
        dst = args.out.resolve()
        need(
            not any(
                dst.is_relative_to((Path("output") / f"v0.{v}.0").resolve())
                for v in semantics.HISTORY
            ),
            "read-only archive",
        )
        need(
            args.package is None or not dst.is_relative_to(args.package.resolve()),
            "read-only current package",
        )
    evidence = run(args.package, args.expect_receipt)
    path = args.verify or args.out
    if args.out:
        with path.open("xb") as f:
            f.write(canonical(evidence) + b"\n")
    verify(read(path), evidence)
    print(
        json.dumps(
            dict(
                archive_reproduced=True,
                **evidence["result"]["summary"],
                joint_controls=len(evidence["integrated_rejections"]),
                result_sha256=evidence["result_sha256"],
            ),
            ensure_ascii=False,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
