"""Bound independent post-timing calculations. Keep report order deterministic."""

from concurrent.futures import ThreadPoolExecutor


def ordered(tasks, *, parallel, reverse_submit=False, follow=None):
    """Optional (index, callback) consumes a base result and reports last."""
    if parallel:
        import psutil

        cpus = len(psutil.Process().cpu_affinity())
        workers = min(len(tasks), 4, cpus // 2)
        if workers >= 2 and psutil.virtual_memory().available >= 8 * 1024**3:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                # Schedule long jobs early without changing result or failure order.
                queue = reversed(tasks) if reverse_submit else tasks
                jobs = [pool.submit(f) for f in queue]
                if reverse_submit:
                    jobs.reverse()
                try:
                    if follow is not None:
                        index, callback = follow
                        # Submit only after every independent job. The dependency
                        # is already queued, so this cannot starve its own parent.
                        parent = jobs[index]
                        jobs.append(pool.submit(lambda: callback(parent.result())))
                    return [job.result() for job in jobs]
                except BaseException:
                    for job in jobs:
                        job.cancel()
                    raise
    values = [f() for f in tasks]
    if follow is not None:
        index, callback = follow
        values.append(callback(values[index]))
    return values
