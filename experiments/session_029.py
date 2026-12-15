"""Replay a real transaction, compare cold solve and rollback, measure MCP I/O."""

import json
import statistics
import subprocess
import sys
import time

from acceptance_029 import inspect, sha, requests, encode, save, OLD, OUT, PE


def exercise(exe, board):
    with subprocess.Popen(
        [exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:
        samples = {}
        count = 0

        def send(name, q, error=False):
            nonlocal count
            count += 1
            msg = (
                encode(
                    dict(
                        jsonrpc="2.0",
                        id=count,
                        method="tools/call",
                        params=dict(
                            name="inspect", arguments=dict(topic="hdi", query=q)
                        ),
                    )
                )
                + b"\n"
            )
            start = time.perf_counter_ns()
            proc.stdin.write(msg)
            proc.stdin.flush()
            raw = proc.stdout.readline()
            elapsed = (time.perf_counter_ns() - start) / 1000
            reply = json.loads(raw)
            assert reply["id"] == count
            data = reply["result"]
            v = json.loads(data["content"][0]["text"])
            assert data["isError"] == error, str(v)[:240]
            samples.setdefault(name, []).append([v["us"], elapsed, len(msg), len(raw)])
            return v

        a = send("begin", dict(op="begin", board=board))
        assert a["committed"] and a["ok"]
        r = a["revision"]
        original = send("detail", dict(op="peek", detail=True))
        assert not inspect(board, original["routes"])
        for _ in range(51):
            assert send("peek", dict(op="peek"))["revision"] == r
        net = original["routes"][0]["net"]
        edits = [dict(op="repair", nets=[net])]
        send("stale", dict(op="patch", revision="stale", edits=edits), True)
        send(
            "invalid",
            dict(
                op="patch",
                revision=r,
                edits=[dict(op="move", id=board["parts"][0]["id"], at=[0, 0])],
            ),
            True,
        )
        lock = send(
            "lock",
            dict(op="patch", revision=r, edits=[dict(op="lock", nets=[net], parts=[])]),
        )
        assert lock["ok"] and lock["revision"] != r
        send("locked", dict(op="patch", revision=lock["revision"], edits=edits), True)
        assert send("undo", dict(op="undo", revision=lock["revision"]))["revision"] == r
        trial = send("preview", dict(op="patch", revision=r, edits=edits, preview=True))
        assert not trial["committed"] and send("peek", dict(op="peek"))["revision"] == r
        nxt = send("patch", dict(op="patch", revision=r, edits=edits, detail=True))
        assert nxt["ok"] and nxt["committed"] and nxt["revision"] == trial["revision"]
        assert nxt["retained"] > 0 and not inspect(board, nxt["routes"])
        cold = send("cold", dict(op="solve", board=nxt["board"], detail=True))
        assert cold["ok"] and cold["connected"] == nxt["connected"]
        assert not inspect(board, cold["routes"])
        undo = send("undo", dict(op="undo", revision=nxt["revision"], detail=True))
        assert undo["revision"] == r and original["routes"] == undo["routes"]
        proc.stdin.close()
        proc.wait(timeout=30)
        assert proc.returncode == 0
        stats = {}
        for name, rows in samples.items():
            stats[name] = {
                key: [statistics.median(v), sorted(v)[(95 * len(v) - 1) // 100], max(v)]
                for key, v in zip(
                    ("core_us", "roundtrip_us", "in_bytes", "out_bytes"), zip(*rows)
                )
            }
        return dict(
            engine=sha(exe),
            nets=a["nets"],
            revision=r,
            retained=nxt["retained"],
            requests=count,
            percentiles=["p50", "p95", "max"],
            stats=stats,
        )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires assertions")
    for name in sys.argv[1:]:
        assert name in ("base", "new")
        cases = []
        for k, q, _ in list(requests()):
            if k not in [("8", 4, 1200), ("16", 12, 20000)]:
                continue
            case = exercise(OLD if name == "base" else PE, q["board"])
            print(name, k, case["retained"], case["stats"]["peek"])
            cases.append(case)
        assert len(cases) == 2
        save(OUT / f"mcp-{name}.json", cases)
