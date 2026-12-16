"""All Git, GitHub, packaging and regression calls are simulated in memory."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

from unittest.mock import patch
from zipfile import ZipFile

import deliver as ship

# The isolated candidate can also be run from the repository root before integration.
sys.path.append(str(Path("experiments").resolve()))

fingerprint = ship.runtime


class Backend:
    def __init__(self, root):
        self.root = root
        self.base = self.head = self.main = "a" * 40
        self.tag = self.remote_tag = self.release = self.message = None
        self.private = True
        self.hidden = self.untracked = ""
        self.drift = None
        self.unstaged = set()
        self.files = {"Cargo.toml", "docs/report.md"}
        self.url = next(iter(ship.URLS))
        self.tree = "b" * 40
        self.events = []
        self.interrupt = None
        self.remote_payload = None
        self.smoke = True
        self.digest = ship.sha(self.root / "build/aieda.exe")

    def event(self, name):
        self.events.append(name)
        if self.interrupt == name:
            self.interrupt = None
            raise OSError(name)

    def reports(self):
        log = self.root / "build/s64unit/proof.log"
        log.write_bytes(b"raw")
        for folder in ("build/s64unit/results", "output/v0.64.0"):
            base = self.root / folder
            base.mkdir(parents=True, exist_ok=True)
            (base / "current_public.json").write_text(json.dumps(dict(engine=self.digest)), "utf8")
            k = ship.sha(base / "current_public.json")
            checks = dict(test=dict(passed=1, ignored=0), release=dict(passed=1, ignored=0))
            dev = dict(schema="PCBDevelopmentAcceptance/1", projects={"1": {}}, passed={"L1": 1},
                       current_public_sha256=k)
            schedule = dict(version="0.64.0", engine=self.digest, seconds=8, history_cap=5, matrix_cap=3,
                            rows=[dict(task=t, begin=i, finish=i+1) for i,t in
                                  enumerate("history features delivery matrices precision ports field".split())])
            v = dict(engine=self.digest, development_acceptance=dev, files={"results/current_public.json": k,
                                            "proof.log":ship.sha(log), "ablation.log":ship.sha(log.parent / "ablation.log")},
                     checks=checks, cases={"failures": []})
            (base / "validation.json").write_text(json.dumps(v), "utf8")
            (base / "release_schedule.json").write_text(json.dumps(schedule), "utf8")

    def __call__(self, *args, data=None, env=None):
        if args == (str(self.root / "build/aieda.exe"), "-V"):
            return b"aieda 0.64.0"
        if args[0] == sys.executable:
            if args[2] == "experiments/release_058.py":
                assert args[3:] == ("--current", "all") and env == {"AIEDA_EXE": str(self.root / "build/aieda.exe")}
                self.reports()
                if self.drift:
                    self.drift()
                self.event("verify")
                return b"full validation completed"
            if args[2].endswith("acceptance_stages.py"):
                self.event("stages")
                return b""
            assert args[2] == "experiments/portable.py"
            z = self.root / "dist/AI-EDA-v0.64.0-windows-x64.zip"
            assert env == {"AIEDA_PACKAGE_EXE": str(self.root / "build/aieda.exe")}
            if not z.exists():
                with ZipFile(z, "x") as kit:
                    kit.writestr("dist/aieda.exe", b"pe")
            import zipfile
            if not zipfile.is_zipfile(z):
                raise ValueError("different archive")
            self.event("pack")
            return (f"isolated runtime 0.64.0 pass\n{z.name} {ship.sha(z)} {z.stat().st_size} PE {self.digest} 44".encode()
                    if self.smoke else b"old archive")
        if args[0] == "git":
            return self.git(*args[1:]).encode()
        assert args[0] == "gh"
        if args[1] == "release":
            assert args[3] == "v0.64.0" and "github.com/" + ship.REPO in args
            if args[2] == "create":
                assert self.release is None and "--verify-tag" in args and "--draft" in args
                self.release = dict(tag_name=args[3], name=args[args.index("--title") + 1],
                                    body=args[args.index("--notes") + 1], draft=True,
                                    prerelease=False, assets=[], id=55)
            else:
                assert args[2] == "upload" and self.release["draft"]
                assert not self.release["assets"] and "--clobber" not in args
                self.release["assets"] = [dict(name=Path(args[4]).name, size=Path(args[4]).stat().st_size, state="uploaded", id=99)]
            self.event(args[2])
            return b""
        assert args[1:4] == ("api", "--hostname", "github.com")
        base = "repos/" + ship.REPO
        if args[4] == base:
            return json.dumps(dict(full_name=ship.REPO, private=self.private,
                                   archived=False, default_branch="main", disabled=False, permissions={"push": True})).encode()
        if args[4] == base + "/releases?per_page=100":
            assert args[5:] == ("--paginate", "--slurp")
            return json.dumps([[self.release] if self.release else []]).encode()
        if args[4] == base + "/releases/assets/99":
            asset = self.release["assets"][0]
            asset["download_count"] = asset.get("download_count", 0) + 1
            self.event("download")
            return self.remote_payload or (self.root / "dist/AI-EDA-v0.64.0-windows-x64.zip").read_bytes()
        assert args[4:] == (base + "/releases/55", "--method", "PATCH", "-F", "draft=false")
        assert self.release["draft"] and self.events[-1] == "download"
        self.release["draft"] = False
        self.event("publish")
        return json.dumps(self.release).encode()

    def git(self, name, *a):
        if name == "rev-parse":
            return {"--absolute-git-dir": str(self.root / ".git"), "--show-toplevel": str(self.root),
                    "HEAD": self.head, "objects": "objects", self.ref: self.tag, self.ref + "^{}": self.head}[a[-1]]
        if name == "symbolic-ref":
            return ship.MAIN
        if name == "diff":
            if "--quiet" in a:
                ship.need(not self.unstaged, "unstaged")
                return ""
            assert "--cached" in a and self.base in a
            return "" if "--check" in a else "\0".join(self.files)
        if name == "ls-files":
            if "-v" in a:
                return self.hidden or "H Cargo.toml"
            if "-u" in a:
                return ""
            if "--cached" not in a:
                return self.untracked
            return "\0".join(("Cargo.toml", "Cargo.lock", "src/main.rs",
                              "experiments/portable.py", "experiments/release_058.py"))
        if name == "write-tree":
            return self.tree
        if name == "commit":
            assert self.head == self.base
            self.message, self.head = a[1], "c" * 40
            self.event("commit")
            return ""
        if name == "log":
            return "\n".join((self.base, self.tree, self.message or "foreign"))
        if name == "tag":
            if a[0] == "--list":
                return "v0.64.0" if self.tag else ""
            assert a == ("-a", "v0.64.0", "-m", self.message, self.head) and not self.tag
            self.tag = "d" * 40
            self.event("tag")
            return ""
        if name == "cat-file":
            return "tag"
        if name == "for-each-ref":
            return self.message
        if name == "remote":
            return self.url
        if name == "ls-remote":
            rows = f"{self.main}\t{ship.MAIN}"
            if self.remote_tag:
                rows += f"\n{self.remote_tag}\t{self.ref}\n{self.main}\t{self.ref}^{{}}"
            return rows
        if name == "-c":
            assert a == ("remote.origin.mirror=false", "push", "--atomic", "--no-follow-tags",
                         "--no-recurse-submodules", "origin",
                         f"{self.head}:{ship.MAIN}", f"{self.tag}:{self.ref}")
            self.main, self.remote_tag = self.head, self.tag
            self.event("push")
            return ""
        raise AssertionError((name, a))

    ref = "refs/tags/v0.64.0"


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(tmp.cleanup)
        self.r = Path(tmp.name).resolve()
        for folder in ("build", ".git", "docs", "src", "experiments", "dist"):
            (self.r / folder).mkdir()
        (self.r / "Cargo.toml").write_text('[package]\nversion="0.64.0"\n', "utf8")
        for name in ("src/main.rs", "Cargo.lock", "experiments/portable.py", "experiments/release_058.py",
                     "docs/report.md"):
            (self.r / name).write_text("reviewed", "utf8")
        (self.r / "build/notes.md").write_bytes("覆盖采集和接口板。\r\n无实物验证。".encode("utf8"))
        (self.r / "build/aieda.exe").write_bytes(b"pe")
        self.env = dict(AIEDA_RELEASE_RUN="unit", AIEDA_EXE="build/aieda.exe")
        self.backend = Backend(self.r)
        self.flow = ship.Delivery(self.r, self.backend, self.env)
        self.flow.start.parent.mkdir()
        for name in ("test", "release", "ablation"):
            (self.flow.start.parent / (name + ".log")).write_bytes(
                b"test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out\n")
        mock = patch.object(ship, "runtime", return_value=dict(environment="env", dependencies="deps", runner="py"))
        self.runtime = mock.start()
        self.addCleanup(mock.stop)
        self.tree = self.backend.tree

    def lock(self):
        self.flow.verify()
        return self.flow.package(self.tree, "build/notes.md")["sha256"]

    def test_status_and_no_historical_backfill(self):
        self.assertEqual(self.flow.status()["network"], "unchecked")
        self.assertEqual(self.backend.events, [])
        self.backend.reports()
        with self.assertRaises(ValueError):
            self.flow.verify()
        with self.assertRaises(FileNotFoundError):
            self.flow.package(self.tree)
        self.assertFalse(self.flow.gate.exists())

    def test_interrupted_verification_is_not_a_receipt(self):
        self.backend.interrupt = "verify"
        with self.assertRaises(OSError):
            self.flow.verify()
        self.assertTrue(self.flow.start.exists())
        self.assertFalse(self.flow.gate.exists())
        with self.assertRaises(ValueError):
            self.flow.verify()

    def test_rust_preflight(self):
        for name in ("test.log", "release.log", "ablation.log"):
            file = self.flow.start.parent / name
            old = file.read_bytes()
            file.unlink()
            with self.assertRaisesRegex(ValueError, "missing release input"):
                self.flow.verify()
            for broken in (old + b"FAILED", old * 2, old.replace(b"1 passed", b"2 passed")):
                file.write_bytes(broken)
                with self.assertRaises(ValueError):
                    self.flow.verify()
            file.write_bytes(old)
        self.assertFalse(self.flow.start.exists())
        self.assertFalse(self.backend.events)

    def test_log_replaced_during_verify(self):
        path = self.flow.start.parent / "test.log"
        self.backend.drift = lambda: path.write_bytes(b"same totals\n" + path.read_bytes())
        with self.assertRaisesRegex(ValueError, "inputs changed"):
            self.flow.verify()
        self.assertFalse(self.flow.gate.exists())

    def test_foreign_cargo_log_with_same_totals(self):
        p = self.flow.start.parent / "test.log"
        same = p.read_bytes()
        for banner in (b"   Compiling aieda v0.63.0 (old)", b" Finished `release` profile"):
            p.write_bytes(banner + b"\n" + same)
            with self.assertRaisesRegex(ValueError, "version or profile"):
                self.flow.verify()
        self.assertFalse(self.backend.events)

    def test_log_replaced_after_verification(self):
        expected = self.lock()
        for name in ("test.log", "release.log", "ablation.log"):
            file = self.flow.start.parent / name
            old = file.read_bytes()
            file.write_bytes(b"same totals\n" + old)
            with self.assertRaisesRegex(ValueError, "environment drift"):
                self.flow.publish(self.tree, expected)
            file.write_bytes(old)
        self.assertNotIn("commit", self.backend.events)

    def test_source_changed_during_verification(self):
        self.backend.drift = lambda: (self.r / "src/main.rs").write_bytes(b"drift")
        with self.assertRaisesRegex(ValueError, "inputs changed"):
            self.flow.verify()
        self.assertFalse(self.flow.gate.exists())

    def test_portable_recovery_and_no_overwrite(self):
        self.flow.verify()
        self.backend.smoke = False
        with self.assertRaisesRegex(ValueError, "smoke"):
            self.flow.package(self.tree)
        self.assertFalse(self.flow.memo.exists())
        self.assertFalse(self.flow.seal.exists())
        self.backend.smoke = True
        archive = self.flow.zip.read_bytes()
        self.flow.zip.write_bytes(b"foreign")
        with self.assertRaisesRegex(ValueError, "different archive"):
            self.flow.package(self.tree)
        self.assertEqual(self.flow.zip.read_bytes(), b"foreign")
        self.flow.zip.write_bytes(archive)
        copied = self.flow.package(self.tree)
        self.assertEqual(self.flow.package(self.tree), copied)
        self.assertEqual(self.backend.events.count("pack"), 2)
        self.assertFalse(self.flow.seal.exists())
        self.flow.zip.write_bytes(b"other")
        with self.assertRaises(ValueError):
            self.flow.package(self.tree)

    def test_idempotent_and_interruptions(self):
        expected = self.lock()
        for step in ("commit", "tag", "push", "create", "upload", "download", "publish"):
            with self.subTest(step=step):
                f = Backend(self.r)
                flow = ship.Delivery(self.r, f, self.env)
                f.interrupt = step
                with self.assertRaises(OSError):
                    flow.publish(self.tree, expected)
                result = flow.publish(self.tree, expected)
                self.assertEqual(result, flow.publish(self.tree, expected))
                self.assertEqual(result["commit"], f.main)
                for event in ("commit", "tag", "push", "create", "upload", "publish"):
                    self.assertEqual(f.events.count(event), 1)

    def test_conflicts(self):
        expected = self.lock()
        for field, value in (("private", False), ("url", "https://example.invalid/repo"),
                             ("unstaged", {"Cargo.toml"}), ("untracked", "other"),
                             ("hidden", "h src/main.rs"), ("files", {"Cargo.toml"}),
                             ("main", "e"*40), ("tag", "f"*40), ("head", "3"*40),
                             ("remote_tag", "f"*40), ("tree", "e"*40),
                             ("release", {"tag_name":"v0.64.0"})):
            with self.subTest(field=field):
                f = Backend(self.r)
                setattr(f, field, value)
                with self.assertRaises(ValueError):
                    ship.Delivery(self.r, f, self.env).publish(self.tree, expected)
                self.assertNotIn("commit", f.events)
        with self.assertRaisesRegex(ValueError, "reviewed release lock"):
            self.flow.publish(self.tree, "a"*64)

    def test_incomplete_receipt_rejected_before_network(self):
        expected = self.lock()
        for p in (self.flow.gate, self.flow.memo):
            original = p.read_bytes()
            data = json.loads(original)
            del data["stdout_sha256"]
            p.write_bytes(json.dumps(data).encode())
            with self.assertRaises(ValueError):
                self.flow.publish(self.tree, expected)
            p.write_bytes(original)
        self.assertNotIn("commit", self.backend.events)

    def test_file_and_environment_drift(self):
        expected = self.lock()
        for k in ("environment", "runner", "dependencies"):
            old = self.runtime.return_value[k]
            self.runtime.return_value[k] = "different"
            with self.assertRaisesRegex(ValueError, "environment drift"):
                self.flow.publish(self.tree, expected)
            self.runtime.return_value[k] = old
        for name in ("build/s64unit/results/current_public.json", "build/s64unit/proof.log",
                     "output/v0.64.0/validation.json", "build/aieda.exe", "src/main.rs",
                     "experiments/release_058.py", "experiments/portable.py", "docs/report.md"):
            with self.subTest(name=name):
                p = self.r / name
                old = p.read_bytes()
                p.write_bytes(b"tampered")
                with self.assertRaises(ValueError):
                    self.flow.publish(self.tree, expected)
                p.write_bytes(old)
        self.assertNotIn("commit", self.backend.events)

    def test_fingerprints_bind_dependency_and_environment(self):
        from types import SimpleNamespace
        record = "original"
        dep = SimpleNamespace(name="sample", version="1", read_text=lambda k:record)
        exe = self.r / "build/aieda.exe"
        env = dict(self.env, AIEDA_056=str(exe))
        with patch.object(ship.metadata, "distributions", return_value=[dep]):
            key = fingerprint(env)
            self.assertEqual(key["runner"], ship.sha(Path(ship.__file__)))
            self.assertEqual(key, fingerprint(dict(env, GH_TOKEN="ignored")))
            variant = fingerprint(dict(env, AIEDA_SPLIT_RELEASE="1"))
            self.assertNotEqual(variant["environment"], key["environment"])
            record = "different dependency"
            self.assertNotEqual(fingerprint(env)["dependencies"], key["dependencies"])
            record = "original"
            exe.write_bytes(b"other baseline")
            self.assertNotEqual(fingerprint(env)["dependencies"], key["dependencies"])

    def test_corrupt_download_never_published(self):
        expected = self.lock()
        self.backend.remote_payload = b"bad"
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            self.flow.publish(self.tree, expected)
        self.assertTrue(self.backend.release["draft"])
        self.backend.release["body"] = "foreign"
        with self.assertRaisesRegex(ValueError, "unrelated"):
            self.flow.publish(self.tree, expected)
        self.assertNotIn("publish", self.backend.events)

    def test_notes_locked_after_packaging(self):
        self.flow.verify()
        packed = self.flow.package(self.tree)
        path = self.r / "build/notes.md"
        raw = path.read_bytes()
        expected = self.flow.package(self.tree, "build/notes.md")["sha256"]
        self.assertEqual(self.backend.events.count("pack"), 1)
        path.write_text("changed", "utf8")
        with self.assertRaisesRegex(ValueError, "notes changed"):
            self.flow.publish(self.tree, expected)
        with self.assertRaisesRegex(ValueError, "different receipt"):
            self.flow.package(self.tree, "build/notes.md")
        self.assertNotIn("commit", self.backend.events)
        path.write_bytes(raw)
        self.flow.publish(self.tree, expected)
        body = self.backend.release["body"]
        self.assertTrue("无实物验证" in body and self.backend.digest in body and packed["zip"] in body)
        self.assertIn(expected, self.backend.message)

    def test_lock_rejects_unreviewed_paths_and_failed_gate(self):
        for item in ("../bad", ".env", "docs/run.pfx", "src/.env", "build/aieda.exe", "docs/../test"):
            with self.assertRaises(ValueError):
                ship.changes(self.r, [item], "0.64.0")
        self.flow.verify()
        for directory in ("build/s64unit/results", "output/v0.64.0"):
            p = self.r / directory / "validation.json"
            v = json.loads(p.read_bytes())
            v["checks"]["test"]["failed"] = 1
            p.write_text(json.dumps(v), "utf8")
        with self.assertRaisesRegex(ValueError, "test results"):
            self.flow.package(self.tree)
        self.assertEqual(self.backend.events, ["verify"])

    def test_release_dependencies_and_exclusive_primary_cpus(self):
        from copy import deepcopy
        self.flow.verify()
        folder = self.r / "examples/acceptance"
        folder.mkdir(parents=True)
        (folder / "public.json").write_bytes(b'{"common":{"budget":{"logical_cpus":2}}}')
        old = json.loads((self.r / "build/s64unit/results/release_schedule.json").read_bytes())
        ship.schedule(self.r, old)
        data = deepcopy(old)
        data["rows"][-1]["task"] = "legacy_field"
        data["rows"].append(dict(task="peers", begin=7, finish=8))
        for row in data["rows"]:
            row["cpus"] = [4, 5, 6]
        data["rows"].append(dict(task="primary", begin=0, finish=7.5, cpus=[0, 1]))
        ship.schedule(self.r, data)
        for i, updates in [(8, {"cpus":[0,4]}), (8, {"cpus":[0,0]}), (8, {"cpus":[0]}),
                           (7, {"cpus":[4,5]}), (4, {"cpus":[5,4,6]}), (2, {"cpus":[4,5,True]}),
                           (3, {"begin":0.1}), (6, {"task":"field"}), (7, {"begin":6.9}),
                           (8, {"begin":7.1}), (1, {"finish":float("inf")})]:
            bad = deepcopy(data)
            bad["rows"][i].update(updates)
            with self.subTest(i=i,updates=updates), self.assertRaises(ValueError):
                ship.schedule(self.r, bad)
        old["rows"][2]["cpus"] = [2, 3]
        with self.assertRaises(ValueError):
            ship.schedule(self.r, old)
        data["rows"].pop()
        with self.assertRaises(ValueError):
            ship.schedule(self.r, data)


if __name__ == "__main__":
    unittest.main()
