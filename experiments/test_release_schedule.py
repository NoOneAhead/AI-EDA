"""Exercise the real release dispatcher and subprocess lanes without a PCB solver."""

from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace as Stub
import unittest


def worker():
    """Only called in the scratch processes. No stubs escape into other tests."""
    scenario = os.environ["SCENARIO"]
    cpus = json.loads(os.environ["AVAILABLE"])

    def affinity(new=None):
        if new is not None:
            cpus[:] = new
        return cpus[:]

    def record(name):
        assert "AIEDA_RELEASE_CPUS" not in os.environ
        stamp = time.monotonic()
        with (Path("calls") / name).open("x") as out:
            json.dump([stamp, cpus, os.getpid()], out)
        if name == scenario:
            raise RuntimeError("injected " + name)

    def task(name):
        def perform():
            record(name)
        perform.__name__ = name
        return perform

    history = Stub(legacy=Stub(old=Stub(history=task("history"), ports=task("ports")),
                               field=task("legacy")),
                   configure=lambda p: setattr(history, "OUT", p / "results"),
                   **{n: task(n) for n in ("features", "delivery", "matrices", "precision")})
    sys.modules.update(
        verify_041=Stub(python=None), verify_047=Stub(), verify_048=Stub(drawing=None), verify_050=Stub(check=record),
        verify_080=Stub(decode=record), cam_022=Stub(verify=None), finish_051=Stub(check=None),
        release_055=Stub(cases=None, check=None, history=history),
        psutil=Stub(Process=lambda: Stub(cpu_affinity=affinity)),
    )
    import release_058 as release
    import peer_061 as peers

    def wait(name):
        until = time.monotonic() + 8
        while not (Path("calls") / name).exists():
            assert time.monotonic() < until, "timed out awaiting " + name
            time.sleep(0.01)

    def controller(*, split=False):
        record("primary")
        if scenario == "late":
            wait("legacy")
            time.sleep(0.2)
        (release.PROJECT / "cold").mkdir(parents=True)
        if scenario == "overlap":
            wait("cold1")
        record("cold2")
        if split:
            peers.measure_project(release.PROJECT, release.EXE)
        else:
            peers.generate(release.PROJECT, release.EXE, generation=release.GENERATION)

    def generate_peer(path, n, exe, *, generation):
        assert generation == release.GENERATION
        assert path == release.PROJECT / "peers" / str(n)
        assert (release.PROJECT / "cold").is_dir()
        record("cold" + str(n))

    def gate(version):
        schedule = release.read(history.OUT / "release_schedule.json")
        assert schedule["version"] == version and schedule["engine"] == release.sha(release.EXE)
        record("gate")

    peers.generate_peer = generate_peer
    peers.measure_project = lambda p, exe: record("compact" + ("2" if p == release.PROJECT else p.name))
    release.controller, release.gate = controller, gate
    release.main(64)


class ReleaseSchedule(unittest.TestCase):
    def probe(self, scenario, failure=None):
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            (root / "calls").mkdir()
            public = Path("examples/acceptance/public.json")
            size = json.loads(public.read_bytes())["common"]["budget"]["logical_cpus"]
            (root / public).parent.mkdir(parents=True)
            (root / public).write_text(json.dumps({"common":{"budget":{"logical_cpus":size}}}), "utf8")
            count = 2 * size + (-1 if scenario == "limited" else 1)
            available = [2 * n + 1 for n in range(count)]
            paths = [str(Path(find_spec(m).origin).parent) for m in ("release_058", "peer_061", "common_024")]
            runner = root / "experiments/release_058.py"
            runner.parent.mkdir()
            runner.write_text(f"import runpy, sys\nsys.path[:0] = {paths!r}\n"
                              f"runpy.run_path({str(Path(__file__).resolve())!r})['worker']()\n", "utf8")
            env = dict(os.environ, SCENARIO=scenario, AVAILABLE=json.dumps(available),
                       AIEDA_EXE=str(runner), AIEDA_RELEASE_RUN="probe", PYTHONOPTIMIZE="0",
                       AIEDA_TOTAL_WORKERS="5", AIEDA_MATRIX_WORKERS="3",
                       AIEDA_SPLIT_RELEASE=str(int(scenario != "classic")))
            env.pop("AIEDA_RELEASE_CPUS", None)
            run = subprocess.run([sys.executable, "-B", runner, "all"], cwd=root, env=env,
                                 capture_output=True, timeout=30)
            logs = root / "build/s64probe"
            path = logs / "results/release_schedule.json"
            calls = {p.name: json.loads(p.read_bytes()) for p in (root / "calls").iterdir()}
            if failure:
                self.assertNotEqual(run.returncode, 0)
                detail = (logs / (failure + ".log")).read_bytes() if failure != "gate" else run.stderr
                self.assertIn(("injected " + scenario).encode(), detail)
                self.assertEqual(path.exists(), failure == "gate")
                self.assertEqual("gate" in calls, failure == "gate")
                if failure in ("primary", "history"):
                    self.assertNotIn("cold1", calls)
                if failure == "history":
                    self.assertFalse({"precision", "matrices", "ports"} & calls.keys())
                return
            self.assertEqual(run.returncode, 0, run.stderr)
            batch = json.loads(path.read_bytes())
            rows = {row["task"]: row for row in batch["rows"]}
            split = scenario in ("overlap", "late")
            jobs = "history features delivery matrices precision ports".split()
            self.assertEqual([row["task"] for row in batch["rows"]],
                             jobs + (["legacy_field", "peers", "primary"] if split else ["field"]))
            self.assertEqual((batch["history_cap"], batch["matrix_cap"]), (5, 3))
            for n in jobs[3:]:
                self.assertLessEqual(rows["history"]["finish"], rows[n]["begin"])
            self.assertLessEqual(rows["ports"]["finish"], rows["legacy_field" if split else "field"]["begin"])
            if split:
                self.assertLessEqual(max(rows[n]["finish"] for n in jobs + ["legacy_field"]), rows["peers"]["begin"])
                self.assertNotEqual(calls["cold1"][2], calls["cold2"][2])
                self.assertEqual(calls["cold1"][0] < calls["cold2"][0], scenario == "overlap")
            first, rest = (available[:size], available[size:]) if split else (available, available)
            for n, row in rows.items():
                self.assertEqual(row.get("cpus", available), first if n == "primary" else rest)
                self.assertEqual("cpus" in row, split)
            self.assertEqual(set(calls), set(jobs + ["primary", "legacy", "gate"]) |
                             {s + str(i) for s in ("cold", "compact") for i in range(1, 7)})
            for n in calls:
                primary = n in ("primary", "cold2", "compact2")
                self.assertEqual(calls[n][1], available if n == "gate" else first if primary else rest)
                self.assertLessEqual(calls[n][0], calls["gate"][0])
            events = [calls[stage + str(n)][0] for stage in ("cold", "compact") for n in (1, 6, 5, 3, 4)]
            self.assertEqual(events, sorted(events))

    def test_order_and_affinity(self):
        for scenario in ("classic", "limited", "overlap", "late"):
            with self.subTest(scenario=scenario):
                self.probe(scenario)

    def test_failures_propagate(self):
        for event, job in (("primary", "primary"), ("history", "history"), ("cold6", "peers"), ("gate", "gate")):
            with self.subTest(job=job):
                self.probe(event, job)


class NumericAuditSchedule(unittest.TestCase):
    def test_dependency_and_failure_order(self):
        from unittest.mock import patch
        import audit_batch

        def fail(label):
            raise ValueError(label)

        for cpus, ram, parallel in ((8, 8, True), (4, 8, True), (2, 8, True),
                                    (8, 7, True), (8, 8, False)):
            machine = Stub(Process=lambda: Stub(cpu_affinity=lambda: range(cpus)),
                           virtual_memory=lambda: Stub(available=ram * 1024**3))
            with self.subTest(cpus=cpus, ram=ram, parallel=parallel), patch.dict(
                sys.modules, psutil=machine
            ):
                order = []
                jobs = [lambda i=i: order.append(i) or i for i in range(5)]
                actual = audit_batch.ordered(
                    jobs, parallel=parallel, reverse_submit=True,
                    follow=(1, lambda i: order.append(i + 10) or i + 10),
                )
                self.assertEqual(actual, [0, 1, 2, 3, 4, 11])
                self.assertLess(order.index(1), order.index(11))
                if not parallel or ram < 8 or cpus < 4:
                    self.assertEqual(order, actual)
                with self.assertRaisesRegex(ValueError, "sibling"):
                    audit_batch.ordered([lambda: 1, lambda: fail("sibling")],
                                        parallel=parallel, follow=(0, lambda _: fail("bank")))
                called = []
                with self.assertRaisesRegex(ValueError, "parent"):
                    audit_batch.ordered([lambda: fail("parent"), lambda: 2],
                                        parallel=parallel, follow=(0, called.append))
                self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()
