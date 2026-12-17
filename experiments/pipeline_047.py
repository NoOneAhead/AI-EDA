"""Replay the release from a clean result root with bounded concurrency.

The historical scheduler has its own internal worker cap. All other jobs
below are sequential within a lane except for the explicit DDR shards.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import time
import sys
import subprocess

from common_024 import sha, EXE, save
import verify_047 as current


def run(root, version, actions, gate, *, groups=None):
    if not __debug__ or (root / "results").exists():
        raise SystemExit("requires enabled assertions and fresh results")
    workers = int(os.environ.get("AIEDA_TOTAL_WORKERS", 6))
    matrix = int(os.environ.get("AIEDA_MATRIX_WORKERS", 3))
    if not 3 <= workers <= 6 or not 1 <= matrix <= 4:
        raise ValueError("history workers 3..6 and matrix workers 1..4")
    os.environ["AIEDA_TOTAL_WORKERS"] = str(workers)
    os.environ["AIEDA_MATRIX_WORKERS"] = str(matrix)
    root.mkdir(exist_ok=True, parents=True)
    start = time.perf_counter()
    digest = sha(EXE)

    def launch(name):
        try:
            return execute(name)
        except BaseException as error:
            if batch is not None:
                batch.abort(name, error)
            raise

    def execute(name):
        begin = time.perf_counter() - start
        log = root / (name + ".log")
        print("start", name, round(begin, 3), flush=True)
        env = os.environ.copy()
        cpus = None
        if groups:
            cpus = groups[0 if name == "primary" else 1]
            env["AIEDA_RELEASE_CPUS"] = ",".join(map(str, cpus))
        with log.open("xb") as data:
            if batch is not None:
                batch.worker(name, data, env)
            else:
                subprocess.run([sys.executable, "-B", "experiments/" + actions, name],
                               stdout=data, stderr=subprocess.STDOUT, check=True, env=env)
        finish = time.perf_counter() - start
        print("end", name, round(finish, 3), flush=True)
        row = dict(task=name, begin=begin, finish=finish)
        if groups:
            row["cpus"] = cpus
        return row

    def lane(*jobs):
        return [launch(k) for k in jobs]

    from release_workers import supervise

    # On failure close this job before ThreadPoolExecutor waits for its workers.
    with ThreadPoolExecutor(max_workers=4) as pool, supervise(root, version, actions, digest, start) as batch:
        if groups:
            primary = pool.submit(launch, "primary")
        history = pool.submit(launch, "history")
        features = pool.submit(launch, "features")
        delivery = pool.submit(launch, "delivery")
        rows = [history.result()]
        # The archived placement and rescue results are complete and immutable.
        matrices = pool.submit(launch, "matrices")
        adc = pool.submit(launch, "precision")
        can = pool.submit(lane, "ports", "legacy_field" if groups else "field")
        rows.extend([features.result(), delivery.result(), matrices.result(), adc.result()])
        rows.extend(can.result())
        if groups:
            # Only the primary job may create the fresh project root.
            project = root / "results" / ("project" + version.split(".")[1])
            if primary.done() or not (project / "cold").is_dir():
                primary.result()
            rows.append(launch("peers"))
            rows.append(primary.result())
    assert digest == sha(EXE)
    save(root / "results" / "release_schedule.json",
         dict(engine=digest, history_cap=workers, matrix_cap=matrix,
              version=version, rows=rows, seconds=time.perf_counter()-start))
    gate(version)


if __name__ == "__main__":
    run(Path("build/s47"), "0.47.0", "verify_047.py", current.gate)
