"""Run from the repository root with PYTHONPATH including experiments. Windows only."""
from acceptance_029 import frozen, encode, sha
import ctypes as C
from contextlib import redirect_stdout
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


class Counters(C.Structure):
    _fields_ = [("size", C.c_uint32), ("faults", C.c_uint32)] + [
        (k, C.c_size_t) for k in ("peak_wset", "wset", "paged_peak", "paged",
                                 "nonpaged_peak", "nonpaged", "commit", "peak_commit")
    ]


def measure(path, data):
    with subprocess.Popen([path, "hdi", "-"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
        out = p.communicate(data, timeout=120)[0]
        result = json.loads(out)
        assert p.returncode == 0 and result["ok"] and result["geometry_drc"]
        info = Counters()
        info.size = C.sizeof(info)
        if not C.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo(
            C.c_void_p(int(p._handle)), C.byref(info), info.size
        ):
            raise C.WinError(C.get_last_error())
        assert min(info.peak_wset, info.peak_commit) > 0
        return (hashlib.sha256(encode(result["routes"])).hexdigest(),
                (info.peak_wset, info.peak_commit))


def compare(old, new):
    poses = [old, new]
    with TemporaryDirectory() as td:
        for idx, path in enumerate([old, new]):
            clone = Path(td) / (str(idx) + ".exe")
            shutil.copyfile(path, clone)
            assert sha(path) == sha(clone)
            poses.append(clone)
        with redirect_stdout(sys.stderr):
            decks, _ = frozen()
        rows = []
        for key, req, _ in decks:
            if tuple(key[:2]) != ("20", 12):
                continue
            data = encode(dict(req, detail=True))
            trials = []
            for k in range(4):
                row = [None] * 4
                for i in [(j+k)%4 for j in range(4)]:
                    digest, row[i] = measure(poses[i], data)
                    if k == 0 and i == 0:
                        routes = digest
                    assert digest == routes
                trials.append(row)
            rows.append(dict(key=key, input=hashlib.sha256(data).hexdigest(),
                             routes=routes, trials=trials))
        assert len(rows) == 2
        return dict(engines=[sha(p) for p in poses],
                    order=["old", "new", "old_copy", "new_copy"],
                    values=["peak_working_set_bytes", "peak_commit_bytes"], cases=rows)


if __name__ == "__main__":
    print(json.dumps(compare(Path(sys.argv[1]), Path(sys.argv[2]))))
