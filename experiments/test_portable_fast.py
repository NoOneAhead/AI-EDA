"""Read-only archive fixtures, isolated writes. Do not run the release engine."""
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
import portable as mod  # noqa: E402


class Replay(unittest.TestCase):
    def test_independent_groups(self):
        sync = Barrier(3)
        def primary(*args):
            sync.wait(timeout=5)
            return {"ok":True}
        def peers(*args):
            sync.wait(timeout=5)
            return 4
        def checks(folder, version, release, run, exe, env, peers, primary):
            sync.wait(timeout=5)
            self.assertEqual(peers.result(),4)
            self.assertTrue(primary.result()["ok"])
        with (patch.object(mod,"parallel_replay",return_value=True),
              patch.object(mod.subprocess,"check_output",return_value=b"aieda 0.63.0"),
              patch.object(mod,"_generate",primary),patch.object(mod,"smoke_peers",peers),
              patch.object(mod,"_checks",checks)):
            mod.smoke(HERE,"0.63.0")

    def test_affinity_aware(self):
        import psutil
        with patch.dict(os.environ, AIEDA_SPLIT_RELEASE="1"), patch.object(psutil, "Process") as proc:
            allowed = proc.return_value.cpu_affinity
            for n in [2,7,8,16]:
                allowed.return_value = list(range(n))
                self.assertEqual(mod.parallel_replay(), n >= 8)
            allowed.side_effect = psutil.AccessDenied()
            self.assertFalse(mod.parallel_replay())

    def test_timeout_closes_handle(self):
        import subprocess
        actual = subprocess.check_output
        code = "import time; file = open('owned', 'wb'); time.sleep(30)"
        with TemporaryDirectory() as tmp:
            temp=Path(tmp)
            def fault(*args, **kwargs):
                if args[0][1] == "-V":
                    return b"aieda 0.65.0"
                self.assertEqual(args[0][1], "hdi")
                return actual([sys.executable, "-B", "-c", code], cwd=temp, timeout=1)
            def check(folder, version, release, run, exe, env, peers, primary):
                primary.result()
            with (patch.object(mod,"parallel_replay",return_value=True),
                  patch.object(mod.subprocess,"check_output",side_effect=fault),
                  patch.object(mod,"smoke_peers"),patch.object(mod,"_checks",check),
                  self.assertRaises(subprocess.TimeoutExpired)):
                mod.smoke(ROOT, "0.65.0")
            (temp/"owned").rename(temp/"closed")

    def test_serial_fallback(self):
        with (patch.dict(os.environ,AIEDA_SPLIT_RELEASE="0"),
              patch.object(mod.subprocess,"check_output",return_value=b"aieda 0.63.0"),
              patch.object(mod,"_checks") as checks):
            mod.smoke(HERE,"0.63.0")
            self.assertEqual(checks.call_args.args[-2:],(None,None))

    def replay(self, tamper=False):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with ZipFile(ROOT/"dist/AI-EDA-v0.63.0-windows-x64.zip") as z:
                for n in ("dist/aieda.exe","examples/acceptance/public.json","examples/adc_data/request.json"):
                    z.extract(n,folder)
            project = ROOT/"output/v0.63.0/project63"
            def cmd(*args,timeout):
                n = args[-1].split("-")[-1]
                compact = project/"peers"/n/"compact"
                self.assertEqual(json.loads(args[1]),json.loads((compact/"input.json").read_bytes()))
                shutil.copytree(compact/"package",folder/args[-1])
                if tamper:
                    (folder/args[-1]/"design.json").write_text("{}",encoding="utf8")
                return (compact/"stdout.json").read_bytes()
            mod.smoke_peers(folder,cmd,project,63)
            self.assertEqual(len(list(folder.glob("ordinary-*"))),4)

    def test_archived_replies(self):
        self.replay()

    def test_tampered_design(self):
        with self.assertRaisesRegex(AssertionError, "^$"):
            self.replay(tamper=True)

    def test_primary_budget(self):
        source = ROOT/"examples/acceptance/hardware-project.json"
        req = json.loads(source.read_bytes())
        def run(*args, timeout):
            self.assertEqual(args[0],"hdi")
            self.assertEqual(args[2:],("--out","generated"))
            self.assertEqual(json.loads(args[1]),dict(req,detail=True))
            self.assertEqual(timeout,req["common"]["budget"]["time_s"])
            return b'{"ok":true}'
        self.assertTrue(mod._generate(ROOT,(0,64,0),run)["ok"])


if __name__=="__main__":
    unittest.main(verbosity=2)
