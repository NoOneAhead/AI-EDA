"""Targeted fault injection on the three public hardware-brief deliveries only."""

import argparse
import csv
import json
import re
import shutil
import tempfile
from pathlib import Path

from delivery_042 import audit, compact, digest, read, save


def expect(value, description):
    if not value:
        raise AssertionError(description)


def rewrite(path, obj):
    path.write_text(
        json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        + "\n",
        encoding="utf8",
    )


def reseal(case, doc):
    """Re-hash the whole export so validation must inspect data, not stale digests."""
    cam = case / "review"
    path = cam / "manifest.json"
    files = {p.name: digest(p) for p in cam.iterdir() if p != path}
    summary = read(case / "summary.json")
    if "source" in doc["artifact"]:
        manifest = read(path)
        manifest["sha256"] = files
        rewrite(path, manifest)
    else:
        rewrite(path, files)
        for target in (doc, summary):
            target["artifact"]["manifest_sha256"] = digest(path)
    rewrite(case / "summary.json", summary)
    rewrite(case / "review.json", doc)
    record = read(case / "record.json")
    record.update(
        result=digest(case / "review.json"), brief=digest(case / "summary.json")
    )
    rewrite(case / "record.json", record)


def edit_csv(path, op):
    with path.open(newline="", encoding="utf8") as f:
        rows = list(csv.reader(f))
    op(rows)
    with path.open("w", newline="", encoding="utf8") as f:
        csv.writer(f, lineterminator="\n").writerows(rows)


def erc_pin(d, c):
    path = c / "erc.json"
    data = read(path)
    data["pins"][0]["role"] = "output"
    rewrite(path, data)


def svg_pin(d, c):
    path = c / "schematic.svg"
    raw = path.read_text(encoding="utf-8")
    text, count = re.subn(r'(class="net"[^>]*>)[^<]+', r"\1WRONG", raw, count=1)
    expect(count == 1, "missing SVG net")
    path.write_text(text, encoding="utf8")


def route_cut(d, c):
    path = next(c.glob("*.drl"))
    raw = path.read_text()
    text, count = re.subn(r"^X[-0-9.]+Y[-0-9.]+\n", "", raw, count=1, flags=re.M)
    expect(count == 1, "missing drill")
    path.write_text(text, encoding="utf8")


def flash_cut(d, c):
    path = c / "L1.gbr"
    text, count = re.subn(
        r"^X[-0-9]+Y[-0-9]+D03\*\n", "", path.read_text(), count=1, flags=re.M
    )
    expect(count == 1, "missing flash")
    path.write_text(text, encoding="utf8")


def edits(i):
    filename = "bom.csv" if i == 2 else "BOM.csv"

    def unrelated_input(d, c):
        p = c.parent / "record.json"
        req = read(p)
        req["request"]["text"] += " *"
        rewrite(p, req)

    yield "wrong_request", "REQUEST_DIGEST", unrelated_input

    def compile_stage(d, c):
        path = c.parent / "compile.json"
        z = read(path)
        z["spec"]["op"] = "changed"
        rewrite(path, z)

    yield "changed_compile", "COMPILE_MISMATCH", compile_stage
    yield "unsupported_measurement", "CLAIM", lambda d, c: d.update(measured=True)
    yield (
        "wrong_mpn",
        "BOM_PART",
        lambda d, c: edit_csv(
            c / filename, lambda rows: rows[1].__setitem__(-1, rows[2][-1])
        ),
    )
    yield (
        "duplicate_ref",
        "DUPLICATE",
        lambda d, c: edit_csv(c / filename, lambda rows: rows.append(rows[1])),
    )
    yield (
        "missing_pick",
        "REF_SET",
        lambda d, c: edit_csv(c / "placement.csv", lambda rows: rows.pop()),
    )
    yield "lost_drill", "READBACK", route_cut
    if i == 2:

        def stack(d, c):
            path = c / "stackup.json"
            data = read(path)
            data["layers"][1]["net"] = "WRONG"
            rewrite(path, data)

        def conflict(d, c):
            path = c / "drc.json"
            data = read(path)
            data["violations"].append({"issue": "conflict despite pass flag"})
            rewrite(path, data)

        def wrong_device(d, c):
            path = c / "erc.json"
            data = read(path)
            data["devices"][next(iter(data["devices"]))] = "UNRESOLVED"
            rewrite(path, data)

        yield "plane_role", "LAYER_USAGE", stack
        yield "hidden_drc", "DECLARED_CONFLICT", conflict
        yield "erc_bom", "ERC_BOM", wrong_device
        yield "erc_role", "ERC_PIN", erc_pin
        yield "svg_net", "SVG_NET", svg_pin
        yield (
            "wrong_qty",
            "BOM_PART",
            lambda d, c: edit_csv(
                c / filename, lambda rows: rows[1].__setitem__(3, "2")
            ),
        )
        yield (
            "wrong_face",
            "MOUNT",
            lambda d, c: edit_csv(
                c / "placement.csv", lambda rows: rows[1].__setitem__(4, "Bottom")
            ),
        )
        yield (
            "wrong_rotation",
            "READBACK",
            lambda d, c: edit_csv(
                c / "placement.csv",
                lambda rows: rows[1].__setitem__(3, str((int(rows[1][3]) + 90) % 360)),
            ),
        )

        def evidence(d, c):
            next(iter(d["design"]["design"]["trace"]["parts"].values()))["device"] = (
                "0" * 64
            )

        yield "evidence_digest", "DEVICE_DIGEST", evidence

        def header(d, c):
            next(iter(d["design"]["design"]["trace"]["headers"].values()))["pins"][
                0
            ] = "NO_NET"

        yield "pin_header", "HEADER", header

        def open_nc(d, c):
            src = d["design"]["design"]
            change = re.sub(r"(?m)^nc = \[[^,]+,", "nc = [", src["text"])
            src["text"] = change
            path = c / "source.board"
            path.write_bytes(change.encode())
            d["artifact"]["source"] = d["design"]["sha256"] = digest(path)

        # The legacy summary source digest is also recomputed by the caller.
        yield "orphan_nc", "PIN_SET", open_nc
        return
    yield (
        "wrong_rotation",
        "PLACEMENT",
        lambda d, c: edit_csv(
            c / "placement.csv",
            lambda r: r[1].__setitem__(4, str((int(r[1][4]) + 90) % 360)),
        ),
    )
    yield "lost_flash", "READBACK", flash_cut

    def change_process(f):
        def mutate(d, c):
            path = c / "process.json"
            data = read(path)
            f(data)
            rewrite(path, data)

        return mutate

    yield "drill_table", "DRILL_TABLE", change_process(lambda p: p["drill_table"].pop())
    yield "fixture", "FIXTURE", change_process(lambda p: p["fixture"].popitem())
    yield (
        "annulus",
        "DRILL_ANNULUS",
        change_process(lambda p: p["drill_table"][0].update(annulus_um=1)),
    )
    yield (
        "mislabeled_release",
        "CLAIM",
        change_process(lambda p: p.update(review_only=False)),
    )

    def schema(d):
        return d["design"].get("schematic", d["design"])

    def boards(d):
        return [
            d["design"].get("solution", d["design"])["board"],
            d["review"]["candidate"]["board"],
        ]

    def nc_short(d, c):
        sch = schema(d)
        next(iter(sch["nets"].values())).append(sch["nc"][0])

    yield "nc_short", "DUPLICATE", nc_short
    yield "nc_orphan", "SCHEMATIC_PIN", lambda d, c: schema(d)["nc"].pop()

    def net_swap(d, c):
        a, b = list(schema(d)["nets"].values())[:2]
        a[0], b[0] = b[0], a[0]

    yield "net_swap", "PIN_OWNER", net_swap

    def binding(d, c):
        for b in boards(d):
            p = b["parts"][0]
            pins = list(p["bind"])
            a = pins[0]
            other = next(k for k in pins if p["bind"][k] != p["bind"][a])
            p["bind"][a], p["bind"][other] = p["bind"][other], p["bind"][a]

    yield "duplicate_revision_error", "PIN_OWNER" if i == 5 else "MUX_BIND", binding

    def displaced(d, c):
        for b in boards(d):
            b["parts"][0]["package"]["sites"][0][3][0] += 2

    yield "wrong_pad_center", "PAD", displaced

    def stenciled(d, c):
        for b in boards(d):
            next(iter(b["parts"][0]["package"]["lands"].values()))["paste"][0] -= 20

    yield "wrong_stencil", "LAND", stenciled

    def pcb_edit(d, c):
        boards(d)[1]["parts"][0]["at"][0] += 1

    yield "candidate_drift", "PCB_REVISION", pcb_edit

    def bad_layer(d, c):
        for b in boards(d):
            b["copper"].pop()

    yield "copper_layer_missing", "BOARD_LAYERS", bad_layer

    def probe_drop(d, c):
        next(t for t in d["review"]["candidate"]["routes"] if t.get("probe"))[
            "probe"
        ] = None

    yield "probe_missing", "PROBE_NETS", probe_drop
    if i == 9:

        def bad_af(d, c):
            next(x for x in d["design"]["mux"].values() if x["af"] is not None)[
                "af"
            ] += 1

        yield "af_changed", "MUX_AF", bad_af
    if i == 5:

        def self_consistent_swap(d, c):
            a, b = "DP", "DM"
            s = schema(d)
            bridge = next(
                x
                for x in boards(d)[0]["parts"]
                if x.get("package", {}).get("kind", "").startswith("QFN")
            )
            lanes = {v: k for k, v in bridge["bind"].items() if v in (a, b)}
            for bd in boards(d):
                p = next(q for q in bd["parts"] if q["id"] == bridge["id"])
                p["bind"][lanes[a]], p["bind"][lanes[b]] = b, a
            x, y = [bridge["id"] + "." + lanes[n] for n in (a, b)]
            s["nets"][a][s["nets"][a].index(x)] = y
            s["nets"][b][s["nets"][b].index(y)] = x

        yield "data_pair_polarity", "WIRING", self_consistent_swap


def run(inputs, contract, out):
    results = []
    for i in (2, 5, 9):
        source = inputs / str(i)
        reference = audit(source / "review.json", source / "review", contract)
        expect(
            reference["binding"] == "PASS"
            and reference["identity"] == "PASS"
            and reference["cam"] == "PASS"
            and reference["status"] == "UNKNOWN",
            compact(reference),
        )
        evidence = []
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            draft = Path(tmp) / "review.json"
            source_doc = read(source / "review.json")
            rewrite(draft, source_doc)
            missing_request = audit(draft, source / "review", contract)
            expect(
                missing_request["status"] == "UNKNOWN"
                and missing_request["issues"][0]["code"] == "REQUEST_MISSING",
                compact(missing_request),
            )
            rewrite(draft, dict(source_doc, engine="no_adapter"))
            unsupported = audit(draft, source / "review", contract)
            expect(
                unsupported["status"] == "UNSUPPORTED"
                and unsupported["issues"][0]["code"] == "ADAPTER",
                compact(unsupported),
            )
        for name, code, op in edits(i):
            with tempfile.TemporaryDirectory(dir=out) as tmp:
                dest = Path(tmp)
                for p in ("record.json", "summary.json", "review.json", "compile.json"):
                    shutil.copyfile(source / p, dest / p)
                cam = dest / "review"
                shutil.copytree(source / "review", cam)
                d = read(dest / "review.json")
                op(d, cam)
                if name == "orphan_nc":
                    summary = read(dest / "summary.json")
                    summary["artifact"]["source"] = d["artifact"]["source"]
                    rewrite(dest / "summary.json", summary)
                reseal(dest, d)
                observed = audit(dest / "review.json", cam, contract)
                result = dict(
                    name=name,
                    expected=code,
                    issues=observed["issues"],
                    status=observed["status"],
                )
                expect(
                    result["status"] == "FAIL" and result["issues"][0]["code"] == code,
                    (i, result),
                )
                evidence.append(result)
        results.append(
            dict(
                public_id=i,
                original=compact(reference),
                rejected=evidence,
                missing_input=compact(missing_request),
                unsupported=compact(unsupported),
            )
        )
    save(out / "faults.json", results)
    return {x["public_id"]: len(x["rejected"]) for x in results}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--briefs", type=Path, required=True)
    cli.add_argument(
        "--public", type=Path, default=Path("examples/acceptance/public.json")
    )
    cli.add_argument("--out", type=Path, required=True)
    opts = cli.parse_args()
    opts.out.mkdir(exist_ok=False, parents=True)
    print(json.dumps(run(opts.briefs, opts.public, opts.out)))
