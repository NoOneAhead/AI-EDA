"""Pack or verify a self-contained, relative-path bank pressure evidence bundle."""

from argparse import ArgumentParser
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import json
import re
import sys

if __package__:
    from .bank import need
    from .compare import pair
    from .evaluate import batch as evaluate
    from .proof import batch as prove
    from .extract import cases, read, sha
    from .fanout import scan
    from .verify_cut import replay
    from .selection import select
else:
    from bank import need
    from compare import pair
    from evaluate import batch as evaluate
    from proof import batch as prove
    from extract import cases, read, sha
    from fanout import scan
    from verify_cut import replay
    from selection import select

SCHEMA = "AI-EDA.bank-pressure/1"
GRIDS = (500, 400)
PARTS = "library/mcu_fit56/parts.json"
MAX_FILE = 32 * 1024 * 1024
MAX_TOTAL = 240 * 1024 * 1024
MAX_CASES = 32


def names(data):
    cases = data["alternatives"]
    need(
        1 <= len(cases) <= MAX_CASES and len(cases) == len(data["layout"]), "case count"
    )
    files = {"source.json", "trials.json", PARTS}
    files.update(f"bank/{file}.json" for file in ("evidence", "fanout", "report"))
    for pitch in GRIDS:
        files.update(
            f"bank/{pitch}/{file}.json" for file in ("receipt", "summary", "primal")
        )
        for i, (t, row) in enumerate(zip(cases, data["layout"], strict=True)):
            if "blocked" not in select(t, row, "repair"):
                files.update(
                    f"bank/{pitch}/{i}/{file}.json"
                    for file in ("request", "answer", "pressure")
                )
    return sorted(files)


def filepaths(source, trials, lib, run, names):
    lookup = {
        "source.json": source,
        "trials.json": trials,
        PARTS: lib / "mcu_fit56/parts.json",
    }
    return {name: lookup.get(name, run / name.removeprefix("bank/")) for name in names}


def guard(file):
    need(
        file.is_file()
        and not file.is_symlink()
        and 0 < file.stat().st_size <= MAX_FILE,
        "expected regular evidence file",
    )
    return file


def checked_bytes(file):
    data = guard(file).read_bytes()
    need(
        data.lstrip().startswith((b"{", b"[")) and b"\x00" not in data, "non-JSON input"
    )
    # Production material is never collected recursively. Explicitly reject
    # local executable paths and credential-like keys accidentally embedded in JSON.
    need(
        not re.search(
            rb'(?i)(?:[A-Z]:\\\\|-----BEGIN [A-Z ]*PRIVATE KEY-----|"(?:password|authorization|access_token|client_secret|api_key)"\s*:)',
            data,
        ),
        "nonportable or sensitive field",
    )
    return data


def record(data):
    return dict(bytes=len(data), sha256=sha256(data).hexdigest())


def valid_digest(x):
    return isinstance(x, str) and re.fullmatch(r"[0-9a-f]{64}", x) is not None


def pack(source, trials, lib, run, dest, directory=False):
    source, trials, lib, run, dest = map(Path, (source, trials, lib, run, dest))
    need(not dest.exists(), "target exists")
    data = read(guard(trials))
    files = filepaths(source, trials, lib, run, names(data))
    need(
        sum(guard(p).stat().st_size for p in files.values()) <= MAX_TOTAL,
        "archive size limit",
    )
    root = read(guard(run / "evidence.json"))
    need(
        root["stage"] == "repair"
        and valid_digest(root["solver"])
        and root["trials"] == sha(trials)
        and root["source"] == sha(source) == data["source_sha256"]
        and data["reviewed_book"] == sha(files[PARTS]),
        "input provenance",
    )
    need(
        root["report"] == sha(files["bank/report.json"])
        and root["fanout_sha256"] == sha(files["bank/fanout.json"]),
        "result provenance",
    )
    manifest = dict(
        schema=SCHEMA,
        stage="repair",
        solver_sha256=root["solver"],
        case_count=len(data["layout"]),
        files={},
    )
    # Preflight all allow-listed inputs before creating the destination.
    for name, p in files.items():
        raw = checked_bytes(p)
        json.loads(raw)
        manifest["files"][name] = record(raw)
    mbytes = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()

    def entries():
        yield "manifest.json", mbytes
        for name, p in files.items():
            raw = checked_bytes(p)
            need(record(raw) == manifest["files"][name], "source changed during pack")
            yield name, raw

    if directory:
        dest.mkdir(parents=True, exist_ok=False)
        for name, raw in entries():
            p = dest / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(raw)
        digest = sha(dest / "manifest.json")
    else:
        with ZipFile(dest, "x", allowZip64=False) as z:
            for name, raw in entries():
                item = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                item.create_system = 3
                item.external_attr = 0o100644 << 16
                z.writestr(item, raw, compress_type=ZIP_DEFLATED, compresslevel=6)
        digest = sha(dest)
    return dict(
        schema=SCHEMA,
        carrier="directory" if directory else "zip",
        sha256=digest,
        manifest_sha256=sha256(mbytes).hexdigest(),
        files=len(files),
        solver_sha256=manifest["solver_sha256"],
        case_count=manifest["case_count"],
    )


def copy_inputs(artifact, expected, stage):
    # Construct the member allow-list before writing any path. Never extractall().
    def load(fetch, provided):
        need(len(provided) == len(set(provided)), "duplicate entry")
        manifest = json.loads(fetch("manifest.json"))
        need(
            manifest["schema"] == SCHEMA
            and manifest["stage"] == "repair"
            and valid_digest(manifest["solver_sha256"]),
            "manifest version",
        )
        trials = json.loads(fetch("trials.json"))
        allowed = names(trials)
        need(
            manifest["case_count"] == len(trials["layout"])
            and sorted(manifest["files"]) == allowed
            and set(provided) == set(allowed) | {"manifest.json"},
            "unexpected or missing member",
        )
        count = 0
        for name in allowed:
            raw = fetch(name)
            count += len(raw)
            need(
                count <= MAX_TOTAL and record(raw) == manifest["files"][name],
                "member hash " + name,
            )
            p = stage / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(raw)
        return manifest

    need(valid_digest(expected), "external SHA-256 required")
    if artifact.is_dir():
        path = guard(artifact / "manifest.json")
        need(sha(path) == expected, "external manifest hash")
        provided = []
        for p in artifact.rglob("*"):
            need(
                not p.is_symlink()
                and not (hasattr(p, "is_junction") and p.is_junction()),
                "indirection",
            )
            if p.is_file():
                provided.append(p.relative_to(artifact).as_posix())
        return load(lambda name: checked_bytes(artifact / name), provided)
    need(
        0 < artifact.stat().st_size <= MAX_TOTAL and sha(artifact) == expected,
        "external ZIP hash",
    )
    with ZipFile(artifact) as z:
        items = z.infolist()
        need(
            len(items) <= 13 + 6 * MAX_CASES
            and sum(item.file_size for item in items) <= MAX_TOTAL
            and all(
                0 < item.file_size <= MAX_FILE
                and not item.flag_bits & 1
                and not item.is_dir()
                for item in items
            ),
            "unsafe ZIP size or type",
        )
        return load(z.read, [item.filename for item in items])


def verify(stage, manifest, structural, solver):
    source, trials, lib, out = (
        stage / "source.json",
        stage / "trials.json",
        stage / "library",
        stage / "bank",
    )
    src, book, rows = cases(source, trials, lib, "repair")
    root = read(out / "evidence.json")
    need(
        root["stage"] == "repair"
        and root["solver"] == manifest["solver_sha256"]
        and (solver is None or solver == root["solver"]),
        "solver identity",
    )
    need(root["source"] == sha(source) and root["trials"] == sha(trials), "root inputs")
    need(
        root["fanout_sha256"] == sha(out / "fanout.json")
        and scan(read(trials)) == read(out / "fanout.json"),
        "fanout replay",
    )
    need(
        root["report"] == sha(out / "report.json")
        and set(root["summaries"]) == set(map(str, GRIDS)),
        "root outputs",
    )

    def compare(name):
        need(
            sha(stage / name) == manifest["files"][name]["sha256"],
            "replayed bytes differ " + name,
        )

    active = 0
    for pitch in GRIDS:
        run = out / str(pitch)
        receipt = read(run / "receipt.json")
        need(
            receipt["pitch_um"] == pitch
            and receipt["stage"] == "repair"
            and receipt["book"] == sha(stage / PARTS)
            and receipt["exe"] == root["solver"],
            "mesh provenance",
        )
        summary = read(run / "summary.json")
        need(root["summaries"][str(pitch)] == sha(run / "summary.json"), "mesh summary")
        for i, ((trial, row), entry, result) in enumerate(
            zip(rows, receipt["cases"], summary["cases"], strict=True)
        ):
            if "blocked" in row:
                continue
            need(
                entry["index"] == i
                and entry["trial"] == row["trial"]
                and entry["route"] == row["review"]["routes_sha256"]
                and entry["previous"] == row["original_route"],
                "design binding",
            )
            answer = read(run / str(i) / "answer.json")
            need(
                answer["ok"]
                and answer["pitch_um"] == pitch
                and answer["copper_c"] == 75
                and answer["plane_refinement"] in (4, 5),
                "matrix settings",
            )
            need(
                replay(src["supply_audit"], trial, row, answer, result["vdduv"])
                == result["contact_cut"],
                "contact proof",
            )
            active += 1
            del answer
    original = pair(source, trials, lib, out / "500", out / "400", out / "report.json")
    compare("bank/report.json")
    if not structural:
        for pitch in GRIDS:
            run = out / str(pitch)
            with redirect_stdout(StringIO()):
                evaluate(source, trials, lib, run)
            for i, (_, row) in enumerate(rows):
                if "blocked" not in row:
                    compare(f"bank/{pitch}/{i}/pressure.json")
            compare(f"bank/{pitch}/summary.json")
            with redirect_stdout(StringIO()):
                prove(source, trials, lib, run)
            compare(f"bank/{pitch}/primal.json")
        pair(source, trials, lib, out / "500", out / "400", out / "report.json")
        compare("bank/report.json")
    need(active % len(GRIDS) == 0, "incomplete mesh pair")
    return dict(
        schema=SCHEMA,
        archive_verified=True,
        stage="repair",
        solver_sha256=root["solver"],
        source_sha256=root["source"],
        trials_sha256=root["trials"],
        report_sha256=root["report"],
        cases=len(rows),
        analyzed=active // 2,
        rejected=[k["index"] for k in original if "status" in k],
        matrix_replays=0 if structural else active,
        two_grid_cut_count=sum(k.get("ordered_all_splits") is True for k in original),
        scope="archive_integrity_and_topology"
        if structural
        else "stored_matrix_numerical_replay_and_topology",
        excludes=[
            "native_extraction_reexecution",
            "product_acceptance",
            "operating_current_rating",
            "manufacturing",
            "physical_validation",
        ],
    )


def check(
    artifact, expected_sha256, structural=False, scratch=None, solver_sha256=None
):
    with TemporaryDirectory(dir=scratch) as tmp:
        stage = Path(tmp)
        manifest = copy_inputs(Path(artifact), expected_sha256, stage)
        return verify(stage, manifest, structural, solver_sha256)


def main():
    cli = ArgumentParser()
    cmd = cli.add_subparsers(dest="op", required=True)
    p = cmd.add_parser("pack")
    for k in ("source", "trials", "library", "run", "dest"):
        p.add_argument(k, type=Path)
    p.add_argument("--directory", action="store_true")
    c = cmd.add_parser("check")
    c.add_argument("archive", type=Path)
    c.add_argument("--sha256", required=True)
    c.add_argument("--solver-sha256")
    c.add_argument("--scratch", type=Path)
    c.add_argument("--structural", action="store_true")
    args = cli.parse_args()
    if args.op == "pack":
        return pack(
            args.source, args.trials, args.library, args.run, args.dest, args.directory
        )
    return check(
        args.archive, args.sha256, args.structural, args.scratch, args.solver_sha256
    )


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=False, sort_keys=True))
    except Exception as error:
        print(
            json.dumps(
                dict(
                    archive_verified=False,
                    error=type(error).__name__,
                    message=str(error)[:320],
                ),
                ensure_ascii=False,
            )
        )
        sys.exit(1)
