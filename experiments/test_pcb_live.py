"""Read preview frames from a real MCP child without touching a user's spool."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import pcb_live

ROOT = pcb_live.ROOT


class Preview(unittest.TestCase):
    def test_project(self):
        exe = Path(
            os.environ.get("AIEDA_EXE", ROOT / "target/debug/aieda.exe")
        ).resolve()
        design = ROOT / "examples/composition/dense-filter.json"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_observer(exe, design, root)
            self.assertTrue((root / "live.html").exists())

    def test_partial_and_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "aieda-frame-001.json"
            frames = pcb_live.Frames(root)
            path.write_bytes(b"{")
            self.assertEqual(frames.after(0), b"[]")
            path.write_text(json.dumps({"time": 8, "board": {"note": "</script>"}}))
            self.assertEqual(len(json.loads(frames.after(0))), 1)
            self.assertEqual(frames.after(8), b"[]")
            pcb_live.export(root / "replay.html", root)
            self.assertIn(
                r"\u003c/script>", (root / "replay.html").read_text(encoding="utf8")
            )


def run_observer(exe, design, root):
    env = dict(os.environ, AIEDA_PREVIEW_DIR=str(root.resolve()))
    with subprocess.Popen(
        [exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env
    ) as proc:

        def call(i, **q):
            request = dict(
                jsonrpc="2.0",
                id=i,
                method="tools/call",
                params=dict(name="inspect", arguments=dict(topic="hdi", query=q)),
            )
            proc.stdin.write(json.dumps(request).encode() + b"\n")
            proc.stdin.flush()
            result = json.loads(proc.stdout.readline())
            assert result["id"] == i and "error" not in result
            return json.loads(result["result"]["content"][0]["text"])

        try:
            package = json.loads(design.read_bytes())
            base = call(1, op="review_open", package=package)["revision"]

            def move(i, size):
                return call(
                    i,
                    op="review_move",
                    preview=True,
                    step={
                        "from": base,
                        "changes": [dict(op="constrain", size_mm=size)],
                    },
                )

            assert move(2, [10, 10])["ok"] is False
            preview = move(3, [22, 18])
            update = call(4, **preview["next"])
            assert call(5, **update["next"])["revision"] == base
        finally:
            proc.stdin.close()
    events = sorted(
        (json.loads(f.read_bytes()) for f in root.glob("aieda-frame-*.json")),
        key=lambda f: f["time"],
    )
    assert any(e["phase"] == "placing" for e in events)
    revisions = [e for e in events if e.get("revision")]
    assert [e["phase"] for e in revisions] == [
        "opened",
        "rejected",
        "preview",
        "updated",
        "restored",
    ]
    a, b, c, d, e = revisions
    assert a["revision"] == b["revision"] == e["revision"] == base
    assert c["revision"] == d["revision"] == preview["revision"] != base
    for field in ("board", "routes"):
        assert a[field] == b[field] == e[field]
        assert c[field] == d[field] != a[field]
    pcb_live.export(root / "live.html", root)


if __name__ == "__main__":
    unittest.main()
