"""Cold, read-only cross-check of nominal manufacturing and power-probe coverage."""

import argparse
import json
from pathlib import Path
import sys

import mcu_fab_053 as family

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixture_window_052 as fixture
import process_window_052 as process
from fixture_window_052 import check, read, sha, rb


def linked(package):
    # Never trust a cached pass flag. Narrow down to an independent Gerber read
    # with the selected controller profile before invoking either window.
    fab = family.inspect(package)
    receipt = (package / "receipt.json").read_bytes()
    check(fab["package_sha256"] == sha(receipt), "E_RECEIPT")
    files = rb.contents(package / "cam")
    sides = (1, len(fab["fab"]["copper_um"]))
    decoded = {
        f"{kind}{i}": list(rb.signals(files, f"{kind}{i}.gbr"))
        for i in sides
        for kind in ("L", "Mask", "Paste")
    }
    packet = {
        k: read((package / (k + ".json")).read_bytes())
        for k in ("design", "assembly", "schematic", "source")
    }
    return dict(
        **packet,
        receipt=read(receipt),
        process=read(files["process.json"]),
        parsed=decoded,
        fab=fab,
    )


def audit(package, mutate=False):
    x = linked(package)
    fab = x["fab"]
    f = fab["fab"]
    contract = process.acceptance_window(x)
    windows = process.process(x, process.WINDOW)
    result = fixture.fixture(x, fixture.WINDOW)
    ok = (
        f["checked_nominal"]
        and not f["blockers"]
        and not f["missing_evidence"]
        and not windows["cavities"]
    )
    covered = result["contacts"] and len(result["pairs"]) + 1 == len(result["contacts"])
    supplemental = []
    return dict(
        board=x["design"]["key"],
        revision=x["receipt"]["revision"],
        receipt_sha256=fab["package_sha256"],
        method_sha256=sha(Path(__file__).read_bytes()),
        dependencies={
            m.__name__: sha(Path(m.__file__).read_bytes())
            for m in (family, family.fab, fixture, process, rb)
        },
        units="um",
        conditions=contract,
        process=dict(
            window_assumptions=fixture.window_for(x, process.WINDOW),
            checks=windows,
            nominal_design="PASS" if ok else "UNKNOWN",
            additional_tolerance_screen="UNKNOWN"
            if windows["missing"]
            else "within_stated_model",
            unresolved=windows["missing"],
            unverified=f["unverified"],
            mutations=process.mutation_suite(x) if mutate else {},
        ),
        probe=dict(
            tolerance_window=fixture.window_for(x, fixture.WINDOW),
            coverage=result,
            m11="PASS" if covered else "UNKNOWN",
            mutations=fixture.mutations(x, supplemental) if mutate else {},
            supplemental_negative_fixtures=supplemental,
        ),
        production="UNKNOWN",
        functional_test="UNKNOWN",
        certification="UNKNOWN",
        excluded=[
            "fixture force, board bow and contact resistance",
            "electrical operating margins",
            "non-power ICT",
        ],
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--mutate", action="store_true")
    args = p.parse_args()
    check(not args.out.resolve().is_relative_to(args.package.resolve()), "E_OUTPUT")
    report = audit(args.package, args.mutate)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf8", newline="\n") as fp:
        json.dump(report, fp, ensure_ascii=False, allow_nan=False, indent=2)
        fp.write("\n")
    print(
        report["revision"],
        report["process"]["nominal_design"],
        report["process"]["additional_tolerance_screen"],
        report["probe"]["m11"],
        len(report["process"]["mutations"]),
        len(report["probe"]["mutations"]),
    )
