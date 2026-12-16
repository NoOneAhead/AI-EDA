"""Two cold starts with the original text. No recovery flags, BOM or hand-picked policy."""

from pathlib import Path
import argparse
import ctypes as C
import hashlib
import sys
from copy import deepcopy
import json
import os
import subprocess
import time

from common_024 import EXE, enc, read, save, sha


def require(ok, why):
    if not ok:
        raise ValueError(why)


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def request(project, public):
    (row,) = [x for x in public["projects"] if x["id"] == project]
    common = deepcopy(public["common"])
    if "process" in row:
        rules = row["process"]
        sizes = {"minimum_trace_gap_mm": 2, "min_finished_via_mm": 1}
        require(type(rules) is dict and rules and rules.keys() <= sizes.keys(), "process keys")
        for name, value in rules.items():
            values = value if sizes[name] == 2 else [value]
            require(
                type(values) is list and len(values) == sizes[name]
                and all(type(x) in (int, float) and 0 < x <= sys.float_info.max for x in values),
                "process dimensions in mm",
            )
        common.update(deepcopy(rules))
    return dict(
        op="hardware_project",
        brief=dict(
            op="hardware_brief",
            text=row["requirement"],
            layers=row["layers"],
            size_mm=list(row["size_mm"]),
            stage="review",
        ),
        common=common,
        detail=True,
    )


def execution_matches(index, query):
    """Check the effective contract and the exact hardware_project payload, excluding detail."""
    expected = dict(op=query["op"], brief=query["brief"], common=query["common"], books=query.get("books", []))
    def canonical(x):
        return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    body = canonical(expected)
    return canonical(index.get("execution")) == body and index.get("execution_digest") == digest(body)


class Memory(C.Structure):
    _fields_ = [
        ("cb", C.c_uint32),
        ("faults", C.c_uint32),
        ("peak", C.c_size_t),
        ("rss", C.c_size_t),
        ("quotas_and_pages", C.c_size_t * 6),
    ]


def counters(process):
    # Popen retains a Windows process handle even after the exit event.
    # Read the kernel high-water counter, not the last sampled RSS.
    handle = C.c_void_p(int(process._handle))
    x = Memory()
    x.cb = C.sizeof(x)
    get = C.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    if not get(handle, C.byref(x), x.cb):
        raise C.WinError(C.get_last_error())
    times = [C.c_uint64() for _ in range(4)]
    if not C.WinDLL("kernel32", use_last_error=True).GetProcessTimes(
        handle, *(C.byref(t) for t in times)
    ):
        raise C.WinError(C.get_last_error())
    require(x.peak > 0, "missing peak RSS")
    return dict(peak_bytes=x.peak, cpu_s=sum(t.value for t in times[2:]) / 1e7)


def cold(exe, query, root):
    import psutil
    from hardware_037 import tokenizer

    root.mkdir(parents=True, exist_ok=False)
    budget = query["common"]["budget"]
    data = enc(query)
    (root / "input.json").write_bytes(data)
    args = [exe, "hdi", "-", "--out", root / "package"]
    current = psutil.Process()
    saved = current.cpu_affinity()
    allowed = sorted(saved)[: budget["logical_cpus"]]
    require(allowed and os.name == "nt", "Windows x64 runner required")
    current.cpu_affinity(allowed)
    try:
        start = time.perf_counter()
        with subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        ) as p:
            try:
                actual = psutil.Process(p.pid).cpu_affinity()
                require(set(actual) == set(allowed), "affinity inheritance")
                stdout, stderr = p.communicate(data, timeout=budget["time_s"])
                expired = False
            except subprocess.TimeoutExpired:
                p.kill()
                stdout, stderr = p.communicate()
                expired = True
            except BaseException:
                p.kill()
                p.communicate()
                raise
            elapsed = time.perf_counter() - start
            metrics = counters(p)
            code = p.returncode
    finally:
        current.cpu_affinity(saved)
    (root / "stdout.json").write_bytes(stdout)
    if stderr:
        (root / "error.log").write_bytes(stderr)
    ok = (
        not expired
        and elapsed <= budget["time_s"]
        and metrics["peak_bytes"] <= budget["rss_mib"] * 1048576
    )
    bpe = tokenizer()
    usage = dict(
        **metrics,
        seconds=elapsed,
        affinity=actual,
        budget=budget,
        within_budget=ok,
        request_bytes=len(data),
        reply_bytes=len(stdout),
        code=code,
        input_sha256=digest(data),
        reply_sha256=digest(stdout),
        expiry=expired,
        engine=sha(exe),
        input_tokens=len(bpe.encode_ordinary(data.decode())) if bpe else None,
        output_tokens=len(bpe.encode_ordinary(stdout.decode()))
        if bpe and not expired
        else None,
    )
    save(root / "cost.json", usage)
    if expired:
        return dict(usage=usage, result="time_limit", written=False)
    reply = json.loads(stdout)
    receipt = root / "package/receipt.json"
    if not reply.get("written"):
        require(not receipt.exists(), "failed build produced receipt")
        return dict(
            usage=usage,
            result=reply.get("reason", reply.get("error", reply.get("status"))),
            written=False,
        )
    index = read(receipt)
    held = index.get("engineering_hold")
    if held is not None:
        review = read(root / "package/review.json")
        require(
            reply.get("ok") is False and held.get("status") == reply["status"] == "structure_only"
            and held == reply.get("engineering_hold") and review.get("ok") is False
            and held["holds"] == reply["holds"] == review["holds"]
            and set(held["holds"]) and set(held["holds"]) <= {"upstream","power_or_thermal"}
            and review["artifact"]["status"] == "blocked" and review["candidate"]["ok"] is True
            and review["access"]["missing"] == []
            and held["manifest"] == sha(root / "package/cam/manifest.json"),
            "engineering hold drift",
        )
    require(
        code == 0 and (held is not None or reply["ok"]) and index["revision"] == reply["revision"],
        "receipt mismatch",
    )
    require(read(root / "package/request.json") == query["brief"], "brief drift")
    require(execution_matches(index, query), "execution drift")
    for name, value in index["entries"].items():
        path = root / "package" / name
        require(
            path.resolve().is_relative_to(receipt.parent.resolve())
            and sha(path) == value,
            "file digest",
        )
    fixed = {
        k: h
        for k, h in index["entries"].items()
        if k not in {"source.json", "review.json"}
    }
    return dict(
        usage=usage,
        result=reply["status"],
        written=True,
        board=index["board"],
        receipt=sha(receipt),
        revision=index["revision"],
        stable=fixed,
    )


def run(project, exe, root):
    require(__debug__ and not root.exists(), "fresh directory and enabled checks")
    source = Path("examples/acceptance/public.json")
    job = request(project, read(source))
    root.mkdir(parents=True)
    runs = [cold(exe, job, root / k) for k in ("initial", "repeat")]
    a, b = runs
    success = all(r["written"] for r in runs)
    same = success and all(a[k] == b[k] for k in ("stable", "revision", "board"))
    within = all(r["usage"]["within_budget"] for r in runs)
    report = dict(
        project=project,
        public=sha(source),
        contract=sha("docs/acceptance-v1.md"),
        runs=runs,
        engine=sha(exe),
        repeated=same,
        within_budget=within,
        scope="Offline synthesis process, wall time includes launch and export. Verification recorded separately.",
        production=None,
        hardware=None,
        certification=None,
    )
    save(root / "cold.json", report)
    print(
        project,
        success,
        same,
        within,
        [round(r["usage"]["seconds"], 3) for r in runs],
        flush=True,
    )
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--exe", type=Path, default=EXE)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--project", type=int, required=True)
    a = p.parse_args()
    run(a.project, a.exe.resolve(), a.out)
