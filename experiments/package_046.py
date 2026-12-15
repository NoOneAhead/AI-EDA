"""Separate package audit. Never trust guide lists, pass bits or self-signed digests."""

import json
from pathlib import Path
import argparse
from common_024 import run, save, EXE, sha
from delivery_042 import read, match, require
from schematic_045 import physical, check_pages, digest
from fpga_parts_043 import report as fpga
from sensor_parts_044 import verify as sensor


def revision(entries):
    hashes = [
        entries[key]
        for key in (
            "request.json",
            "design.json",
            "schematic.json",
            "cam/manifest.json",
        )
    ]
    return digest(json.dumps(hashes, separators=(",", ":")).encode())


def faults(folder, response, request, exe):
    # The attacker can regenerate every local digest. A claim is still
    # checked against the independent drawing reader and original input.
    from shutil import copytree
    from tempfile import TemporaryDirectory
    from delivery_042 import AuditError

    rejected = []
    for filename, reason in [
        ("design.json", "ACCESS"),
        ("review.json", "ACCESS"),
        ("source.json", "BIND"),
        ("request.json", "INPUT"),
        ("receipt.json", "CLAIM"),
        ("cam/L1.gbr", "CONTENTS"),
    ]:
        with TemporaryDirectory(dir=folder.parent) as temp:
            dst = Path(temp) / "modified"
            copytree(folder, dst)
            edited = dict(response)
            p = dst / filename
            if filename == "cam/L1.gbr":
                p.write_bytes(p.read_bytes().replace(b"X", b"Y", 1))
            else:
                d = read(p)
                if filename == "design.json":
                    d["routes"].pop()
                elif filename == "review.json":
                    d["candidate"]["contacts"].pop()
                elif filename == "request.json":
                    d["size_mm"][0] += 1
                elif filename == "source.json":
                    d.get("schematic", d)["nc"].append("ABSENT.0")
                else:
                    d["measured"] = True
                save(p, d)
            index = read(dst / "receipt.json")
            if filename != "receipt.json":
                index["entries"][filename] = sha(p)
            index["revision"] = edited["revision"] = revision(index["entries"])
            index["brief_digest"] = index["entries"]["request.json"]
            save(dst / "receipt.json", index)
            edited["receipt_sha256"] = sha(dst / "receipt.json")
            try:
                verify_bundle(dst, edited, request, exe)
            except AuditError as exc:
                assert exc.code == reason, (filename, exc.code)
                rejected.append(dict(file=filename, code=exc.code))
            else:
                raise AssertionError("mutation accepted: " + filename)
    return rejected


def verify_bundle(folder, response, request, exe):
    receipt = read(folder / "receipt.json")
    match(
        sha(folder / "receipt.json"), response["receipt_sha256"], "CHECKSUM", "receipt"
    )
    match(receipt["schema"], "ReviewPackage/1", "FORMAT", "receipt")
    for claim in (receipt, response):
        require(
            all(claim[i] is False for i in ("qualified", "production", "measured")),
            "CLAIM",
            "release",
        )
    listed = receipt["entries"]
    actual = {}
    for p in folder.rglob("*"):
        require(not p.is_symlink(), "LINK", str(p))
        if p.is_file() and p != folder / "receipt.json":
            actual[p.relative_to(folder).as_posix()] = sha(p)
    match(actual, listed, "CONTENTS", "entries")
    match(receipt["brief_digest"], listed["request.json"], "CHECKSUM", "brief")
    match(receipt["books"], request["books"], "INPUT", "books")
    match(revision(listed), receipt["revision"], "CHECKSUM", "revision")
    match(receipt["revision"], response["revision"], "CHECKSUM", "reply")
    match(read(folder / "request.json"), request["brief"], "INPUT", "brief")
    cam = folder / "cam"
    manifest = read(cam / "manifest.json")
    match(
        {
            p.name: sha(p)
            for p in cam.iterdir()
            if p.is_file() and p.name != "manifest.json"
        },
        manifest,
        "CONTENTS",
        "CAM",
    )
    project = read(folder / "design.json")
    review = read(folder / "review.json")
    source = read(folder / "source.json")
    candidate = review["candidate"]
    match(candidate["base_key"], source["key"], "KEY", "pre-DFT")
    match(project["base_key"], source["key"], "KEY", "source")
    for field in ("key", "board", "routes", "fixture", "contacts", "open"):
        match(project[field], candidate[field], "ACCESS", field)
    match(project["key"], receipt["board"], "KEY", "post-DFT")
    match(
        sha(cam / "manifest.json"),
        review["artifact"]["manifest_sha256"],
        "CHECKSUM",
        "artwork",
    )
    for k in ("bom", "nets", "nc"):
        match(project["schematic"][k], source.get("schematic", source)[k], "BIND", k)
    lib = Path("library/hdi")
    packages = read(lib / "index.json")["entries"] | read(lib / "parts23.json")
    pins, bom = physical(project, packages)
    pages = {p.name: p.read_bytes() for p in folder.glob("*.svg")}
    sheet = read(folder / "schematic.json")
    check_pages(pages, sheet, pins, bom, set(pins))
    match(len(pins), response["terminals"], "COUNTS", "pins")
    match(
        sha(folder / "schematic.json"),
        receipt["projection"]["mapping_sha256"],
        "CHECKSUM",
        "drawing",
    )
    match(len(pages), response["pages"], "COUNTS", "pages")
    cold = run(
        dict(op="check", board=project["board"], routes=project["routes"]), exe=exe
    )
    require(cold["ok"] and cold["geometry_drc"] and not cold["open"], "DRC", "post-DFT")
    compiled = run(request["brief"] | dict(stage="compile"), exe=exe)
    match(compiled["spec"], receipt["base_spec"], "BIND", "typed input")
    effective = run(receipt["execution"] | dict(stage="compile"), exe=exe)
    match(effective["spec"], receipt["design_spec"], "BIND", "selected input")
    expected = request["brief"] | dict(detail=True)
    if response.get("adc_mpn") and expected.get("portfolio") is None:
        expected["portfolio"] = dict(adc_choice="auto")
    if receipt["earlier_attempts"]:
        match(receipt["earlier_attempts"][0]["policy"], "guided", "RETRY", "first")
        require(
            "signal_policy" not in expected and receipt["earlier_attempts"][0]["open"],
            "RETRY",
            "failure record",
        )
        expected["signal_policy"] = "bridge"
    match(expected, receipt["execution"], "BIND", "changed limits")
    match(compiled["policy_sha256"], receipt["policy_digest"], "BIND", "policy")
    check = run(
        dict(
            op="fabrication_review",
            design=project,
            repair=False,
            files={p.name: p.read_bytes().decode() for p in cam.iterdir()},
        ),
        exe=exe,
    )
    require(
        check["ok"] and check["artifact"]["status"] == "exact", "REVIEW", "reimport"
    )
    return dict(
        pages=len(pages),
        terminals=len(pins),
        parts=len(bom),
        files=len(listed),
        revision=response["revision"],
        access=review["access"],
        receipt=sha(folder / "receipt.json"),
        measured=False,
        qualified=False,
    )


def acceptance(exe, out):
    cases = {}
    for name, books in [
        ("sar-auto", ["analog", "thermal_parts"]),
        ("sensor-brief", ["analog", "precision", "ether", "ddr", "can485"]),
        ("fpga-wide", ["fpga", "bga"]),
    ]:
        case = out / name
        case.mkdir(parents=True)
        if name == "sar-auto":
            e = next(
                row
                for row in read(Path("examples/acceptance/public.json"))["projects"]
                if row["id"] == 1
            )
            brief = dict(
                op="hardware_brief",
                text=e["requirement"],
                size_mm=e["size_mm"],
                layers=e["layers"],
                stage="review",
            )
        else:
            brief = read(Path("examples/acceptance") / (name + ".json"))
            if name == "fpga-wide":
                del brief["signal_policy"]
        req = dict(op="review_package", brief=brief, books=books)
        save(case / "request.json", req)
        folder = case / "package"
        response = run(req, folder, exe=exe)
        save(case / "response.json", response)
        assert response["ok"] and response["written"]
        summary = verify_bundle(folder, response, req, exe)
        save(case / "spec.json", read(folder / "receipt.json")["design_spec"])
        if name == "sar-auto":
            from standalone_delivery_042 import audit as validate

            a = validate(
                folder / "source.json", "analog_capture", cam=folder / "cam", project=1
            )
            assert (
                a["cam"] == "PASS"
                and a["geometry"] == "PASS"
                and a["status"] == "UNKNOWN"
            ), a["issues"]
            audit = dict(
                acceptance=a["status"], qualified=False, cam=a["cam"], independent=a
            )
            selected = read(folder / "source.json")["selection"]["candidates"]
            assert (
                len(selected) >= 2
                and any(not v["ok"] for v in selected)
                and any(v["ok"] for v in selected)
            )
            summary["alternatives"] = [
                dict(mpn=r["mpn"], ok=r["ok"], peak_k=r["single_pin_rise_k"])
                for r in selected
            ]
        elif name == "fpga-wide":
            assert response["previous"] == 1 and response["signal_policy"] == "bridge"
            audit = fpga(
                Path("library/fpga/parts.json"),
                request=case / "spec.json",
                assembly_path=folder / "source.json",
                cam=folder / "cam",
                access=folder / "review.json",
            )
        else:
            audit = sensor(
                case / "spec.json",
                Path("library/sensor/parts.json"),
                folder / "source.json",
                folder / "cam",
            )
        save(case / "audit.json", audit)
        assert audit["acceptance"] == "UNKNOWN" and not audit["qualified"]
        summary["rejected"] = faults(folder, response, req, exe)
        replay = run(req, exe=exe)
        assert replay["revision"] == response["revision"] and not replay["written"]
        cases[name] = dict(summary, cam=audit["cam"], acceptance=audit["acceptance"])
        print(name, summary, flush=True)
    blocked = read(Path("examples/acceptance/usb-margin.json"))
    del blocked["link_optimize"]
    denied = run(dict(op="review_package", brief=blocked), out / "optimistic", exe=exe)
    assert (
        denied["status"] == "blocked"
        and "link_margin_or_missing_path" in denied["holds"]
    )
    assert not (out / "optimistic").exists()
    save(
        out / "summary.json",
        dict(
            engine=sha(exe),
            cases=cases,
            blocked=denied,
            measured=False,
            qualified=False,
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--exe", type=Path, default=EXE)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    acceptance(args.exe, args.out)
