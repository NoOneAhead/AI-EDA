"""Release replay with current autonomous evidence kept separate from historic export scores."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import sys
import time

from common_024 import EXE, read, save, sha
from pipeline_047 import run as pipeline
from verify_041 import python
import release_051 as prev
import contract_052
import public_matrix_052


def configure(root):
    global ROOT, OUT, PROJECT, TRANSFER
    ROOT = root
    OUT = root / "results"
    PROJECT = OUT / "project52"
    TRANSFER = OUT / "transfer52"
    prev.configure(root)


def controller():
    python("project_052", "--exe", EXE, "--project", "2", "--out", PROJECT)


def tree():
    python("phase_tree_052", OUT / "tree52")


def transfer():
    n = int(os.environ.get("AIEDA_MATRIX_WORKERS", 3))
    assert 1 <= n <= 4
    start = time.perf_counter()
    base = OUT / "augment"

    def shard(j):
        folder = TRANSFER / f"part-{j}"
        python(
            "ddr_transfer_052",
            "--exe",
            EXE,
            "--baseline",
            base,
            "--out",
            folder,
            "--shards",
            str(n),
            "--shard",
            str(j),
        )
        return folder

    with ThreadPoolExecutor(max_workers=n) as pool:
        groups = list(pool.map(shard, range(n)))
    python(
        "ddr_transfer_052",
        "--exe",
        EXE,
        "--baseline",
        base,
        "--out",
        TRANSFER,
        "--merge",
        *groups,
    )
    study = read(TRANSFER / "summary.json")
    best = max(
        study["cases"],
        key=lambda x: (x["after"]["joint"], x["connected"], -x["expanded"]),
    )
    name = best["case"]
    solution = TRANSFER / study["shards"][name] / name / "solution.json"
    assert sha(solution) == best["solution_sha256"]
    python(
        "ddr_aperture_052",
        "--old",
        base / name / "solution.json",
        "--solution",
        solution,
        "--out",
        TRANSFER / "aperture.json",
    )
    save(
        TRANSFER / "winner.json",
        dict(
            name=name,
            summary_sha256=sha(TRANSFER / "summary.json"),
            seconds=time.perf_counter() - start,
            baseline=best["before"],
            after=best["after"],
            connected=best["connected"],
            open=best["open"],
            expanded=best["expanded"],
            qualified=False,
        ),
    )


def matrices():
    prev.prev.matrices()
    transfer()


def delivery():
    prev.delivery()
    python(
        "ddr_transfer_052",
        "--exe",
        EXE,
        "--baseline",
        OUT / "coupon50",
        "--out",
        OUT / "coupon52",
    )


def features():
    prev.features()
    tree()


def precision():
    prev.prev.precision()


def field():
    legacy.field()
    controller()


def gate(version="0.52.0", *, project=None, checker=contract_052.audit):
    project = PROJECT if project is None else project
    prev.gate(version)
    v = read(OUT / "validation.json")
    assert v["engine"] == sha(EXE)
    report = read(project / "contract.json")
    live, public = public_matrix_052._replay(
        OUT, project, v["engine"], checker, legacy=checker is contract_052.audit
    )
    assert all(
        live[k] == report[k]
        for k in (
            "engine",
            "board",
            "status",
            "revision",
            "files",
            "records",
            "changes",
        )
    )
    assert (
        report["engine"] == v["engine"]
        and report["revision"]
        == read(project / "cold/initial/package/receipt.json")["revision"]
    )
    assert len(report["rejections"]) >= 10
    assert all(
        report["records"][k]["status"] == "PASS"
        for k in ("M01", "M10", "M12", "M13", "M14")
    )
    v["autonomous_controller"] = {
        k: report[k]
        for k in [
            "revision",
            "board",
            "status",
            "groups",
            "counts",
            "remaining",
            "changes",
            "regressions",
        ]
    }
    assert public["original"] == v["engineering"]
    save(OUT / "current_public.json", public)
    v["files"]["results/current_public.json"] = sha(OUT / "current_public.json")
    v["current_public"] = {
        k: public[k] for k in ("passed", "total", "counts", "changed")
    }
    for k, count in (("coupon52", 16), ("transfer52", 73)):
        table = read(OUT / k / "summary.json")
        assert (
            table["exe"] == v["engine"]
            and len(table["cases"]) == count
            and table["complete_matrix"]
        )
        assert not table["counts"].get("worse") and not table["qualified"]
        v[k] = table["counts"]
    v["best_transfer"] = read(TRANSFER / "winner.json")
    assert read(TRANSFER / "aperture.json")["qualified"] is False
    phase = read(OUT / "tree52/summary.json")
    assert phase["identical"] == 19 and len(phase["cases"]) == 20
    v["power_tree"] = dict(cases=len(phase["cases"]), unchanged=phase["identical"])
    for folder in (TRANSFER, project, OUT / "coupon52", OUT / "tree52"):
        for f in sorted(folder.rglob("*")):
            if f.is_file():
                v["files"][f.relative_to(ROOT).as_posix()] = sha(f)
    # The 0.60 run was already under way when the development policy changed.
    if tuple(map(int, version.split("."))) >= (0, 61, 0):
        from acceptance_stages import assess

        v["development_acceptance"] = assess(project, v)
    save(OUT / "validation.json", v)


configure(Path("build/s52"))
legacy = prev.prev.previous.previous
if __name__ == "__main__":
    actions = {
        f.__name__: f
        for f in (
            legacy.old.history,
            features,
            delivery,
            matrices,
            precision,
            legacy.old.ports,
            field,
            tree,
            controller,
            transfer,
            gate,
        )
    }
    if not __debug__ or len(sys.argv) != 2 or sys.argv[1] not in (*actions, "all"):
        raise SystemExit(
            "python -B experiments/release_052.py all|" + "|".join(actions)
        )
    if sys.argv[1] == "all":
        from verify_050 import check
        from verify_080 import decode

        assert callable(check) and callable(decode)
        pipeline(ROOT, "0.52.0", "release_052.py", gate)
    else:
        actions[sys.argv[1]]()
