"""Run scheduled Windows workers in private, independently nested jobs."""
from contextlib import contextmanager
import ctypes as C
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from threading import Lock
import time


class _Limits(C.Structure):
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION. No affinity, memory or CPU limits.
    _fields_ = [
        ("times", C.c_int64 * 2), ("flags", C.c_uint32), ("sets", C.c_size_t * 2),
        ("active", C.c_uint32), ("affinity", C.c_size_t), ("priority", C.c_uint32),
        ("scheduling", C.c_uint32), ("io", C.c_uint64 * 6), ("memory", C.c_size_t * 4)
    ]


def _ok(value):
    if not value:
        raise C.WinError(C.get_last_error())
    return value


def _member(api, process, job):
    flag = C.c_int()
    _ok(api.IsProcessInJob(process, job, C.byref(flag)))
    return bool(flag.value)


def _wait_line(file, process):
    start = time.monotonic()
    line = b""
    while not line.endswith(b"\n"):
        if process.poll() is not None or len(line) >= 100 or time.monotonic() - start > 20:
            raise RuntimeError("incomplete release handshake")
        line += file.readline(100)
        if not line.endswith(b"\n"):
            time.sleep(0.01)
    return line.strip()


def _join():
    # The true interpreter can already exist before the venv launcher joins.
    print("release-worker", os.getpid(), flush=True)
    name = sys.stdin.buffer.readline(100).decode("ascii").strip()
    if not name.startswith("Local\\EDA-") or len(name) != len("Local\\EDA-") + 48:
        raise SystemExit("missing job identity")
    api = C.WinDLL("kernel32", use_last_error=True)
    api.OpenJobObjectW.restype = C.c_void_p
    job = C.c_void_p(_ok(api.OpenJobObjectW(5, False, name)))  # ASSIGN_PROCESS | QUERY
    this = C.c_void_p(-1)  # GetCurrentProcess pseudo-handle
    try:
        if not _member(api, this, job):
            _ok(api.AssignProcessToJobObject(job, this))
        if not _member(api, this, job):
            raise SystemExit("unowned worker")
    finally:
        _ok(api.CloseHandle(job))
    print("assigned", os.getpid(), flush=True)
    if sys.stdin.buffer.read(1) != b"Y":
        raise SystemExit("missing release permission")


class Batch:
    def __init__(self, root, engine, start):
        self.root, self.engine, self.start = root, engine, start
        self.lock, self.failure = Lock(), None
        self.running = set()
        self.api = C.WinDLL("kernel32", use_last_error=True)
        self.api.CreateJobObjectW.restype = C.c_void_p
        self.api.OpenProcess.restype = C.c_void_p
        self.handles = []
        self.owners = {}

    def job(self):
        # A venv launcher may create a different enclosing job for each real
        # interpreter. Each interpreter must first join an empty child job.
        name = "Local\\EDA-" + secrets.token_hex(24)
        C.set_last_error(0)
        handle = C.c_void_p(_ok(self.api.CreateJobObjectW(None, name)))
        self.handles.append(handle)
        try:
            if C.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
                raise RuntimeError("not a private job")
            info = _Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            _ok(self.api.SetInformationJobObject(handle, 9, C.byref(info), C.sizeof(info)))
        except BaseException:
            _ok(self.api.CloseHandle(self.handles.pop()))
            raise
        return name, handle

    def close(self):
        while self.handles:
            _ok(self.api.CloseHandle(self.handles.pop()))

    def abort(self, name, error):
        with self.lock:
            if self.failure is None:
                self.failure = name, error
                self.close()
                report = dict(engine=self.engine, failed=name, error=type(error).__name__,
                              exit_code=getattr(error, "returncode", None),
                              owners=self.owners,
                              outstanding=sorted(self.running - {name}),
                              seconds=time.perf_counter()-self.start)
                with (self.root / "release_failure.json").open("x", encoding="utf8") as out:
                    json.dump(report, out)

    def worker(self, name, log, env):
        cmd = [sys.executable, "-B", str(Path(__file__).resolve()), name]
        with self.lock:
            if self.failure is not None:
                raise RuntimeError("cancelled release worker")
            label, job = self.job()
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
                                 env=env, close_fds=True)
        try:
            with p.stdin, open(log.name, "rb") as hello:
                line = _wait_line(hello, p)
                if not line.startswith(b"release-worker "):
                    raise RuntimeError("missing worker identity")
                pid = int(line.split()[1])
                with self.lock:
                    if self.failure is not None:
                        raise RuntimeError("cancelled release worker")
                    self.running.add(name)
                    p.stdin.write((label + "\n").encode("ascii"))
                    p.stdin.flush()
                if _wait_line(hello, p) != f"assigned {pid}".encode("ascii"):
                    raise RuntimeError("inconsistent release worker")
                with self.lock:
                    if self.failure is not None:
                        raise RuntimeError("cancelled release worker")
                    # PID is used solely for a read-only query, never for assignment or termination.
                    target = C.c_void_p(_ok(self.api.OpenProcess(0x1000, False, pid)))
                    try:
                        if not _member(self.api, target, job):
                            raise RuntimeError("foreign release worker")
                    finally:
                        _ok(self.api.CloseHandle(target))
                    self.owners[name] = dict(launcher=p.pid, worker=pid)
                    p.stdin.write(b"Y")
                    p.stdin.flush()
        except BaseException:
            # Closing stdin above denies permission. Let the interpreter
            # observe EOF first. Killing only its venv launcher can leave
            # a child still writing to the log after the scheduler returns.
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                # Only our Popen handle is trusted before job membership.
                p.kill()
                p.wait()
            raise
        code = p.wait()
        if code:
            raise subprocess.CalledProcessError(code, cmd)
        with self.lock:
            # Closing a job can produce a zero exit status even on forced termination.
            if self.failure is not None:
                raise RuntimeError("cancelled release worker")
            self.running.discard(name)


@contextmanager
def supervise(root, version, actions, engine, start):
    if os.name != "nt" or actions != "release_058.py" or tuple(map(int, version.split("."))) < (0, 68, 0):
        yield None
        return
    batch = Batch(root, engine, start)
    try:
        yield batch
    except BaseException as error:
        batch.abort("scheduler", error)
        name, first = batch.failure
        raise RuntimeError(f"release aborted at {name}") from first
    finally:
        batch.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("scheduled worker required")
    _join()
    import runpy
    runpy.run_path("experiments/release_058.py", run_name="__main__")
