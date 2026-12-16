"""Bound independent post-timing calculations. Keep report order deterministic."""

from concurrent.futures import ThreadPoolExecutor


def ordered(tasks, *, parallel):
    if parallel:
        import psutil

        cpus = len(psutil.Process().cpu_affinity())
        workers = min(len(tasks), 4, cpus // 2)
        if workers >= 2 and psutil.virtual_memory().available >= 8 * 1024**3:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                jobs = [pool.submit(f) for f in tasks]
                try:
                    return [job.result() for job in jobs]
                except BaseException:
                    for job in jobs:
                        job.cancel()
                    raise
    return [f() for f in tasks]
