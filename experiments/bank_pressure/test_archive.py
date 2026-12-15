"""Archive format tests. No historical paths, solver executable or network required."""

from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
from zipfile import ZipFile
import json
import unittest

if __package__:
    from .archive import names, check, copy_inputs, record, SCHEMA, PARTS, pack
    from .selection import identity
else:
    from archive import names, check, copy_inputs, record, SCHEMA, PARTS, pack
    from selection import identity


class Format(unittest.TestCase):
    def setUp(self):
        self.scratch = TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        t = {"power_banks": {}}
        r = {"trial": identity(t), "repair": {"rejected": "probe geometry unavailable"}}
        data = {"alternatives": [t], "layout": [r]}
        self.parts = {k: b"{}" for k in names(data)}
        self.parts["trials.json"] = json.dumps(data).encode()
        self.source = self.root / "sample.zip"

    def create(self, more=None):
        manifest = dict(
            schema=SCHEMA,
            stage="repair",
            solver_sha256="a" * 64,
            case_count=1,
            files={key: record(raw) for key, raw in self.parts.items()},
        )
        with ZipFile(self.source, "w") as z:
            z.writestr("manifest.json", json.dumps(manifest))
            for key, data in self.parts.items():
                z.writestr(key, data)
            if more:
                z.writestr(*more)
        return sha256(self.source.read_bytes()).hexdigest()

    def test_anchor_mismatch(self):
        self.create()
        with self.assertRaisesRegex(ValueError, "external ZIP hash"):
            check(self.source, "f" * 64, scratch=self.root)

    def test_missing_hash(self):
        self.create()
        with self.assertRaisesRegex(ValueError, "required"):
            check(self.source, None, scratch=self.root)

    def test_unlisted_member(self):
        digest = self.create(("../unexpected", b"x"))
        with self.assertRaisesRegex(ValueError, "unexpected or missing"):
            check(self.source, digest, scratch=self.root)
        self.assertFalse((self.root / "unexpected").exists())

    def test_disallow_executable(self):
        self.parts["compiled.exe"] = b"fake"
        digest = self.create()
        with self.assertRaisesRegex(ValueError, "unexpected or missing"):
            check(self.source, digest, scratch=self.root)

    def test_incomplete(self):
        del self.parts[PARTS]
        digest = self.create()
        with self.assertRaisesRegex(ValueError, "unexpected or missing"):
            check(self.source, digest, scratch=self.root)

    def test_rejected_row_no_fake_matrix(self):
        digest = self.create()
        folder = self.root / "stage"
        manifest = copy_inputs(self.source, digest, folder)
        self.assertEqual(set(manifest["files"]), set(self.parts))
        self.assertFalse((folder / "bank/500/0/answer.json").exists())

    def test_folder_member_hash_enforced(self):
        digest = self.create()
        unpacked = self.root / "directory"
        folder = self.root / "scratch"
        copy_inputs(self.source, digest, unpacked)
        with ZipFile(self.source) as z:
            m = z.read("manifest.json")
        (unpacked / "manifest.json").write_bytes(m)
        (unpacked / "source.json").write_bytes(b'{"modified":true}')
        with self.assertRaisesRegex(ValueError, "member hash"):
            copy_inputs(unpacked, sha256(m).hexdigest(), folder)

    def test_no_overwrite(self):
        with self.assertRaisesRegex(ValueError, "target exists"):
            pack(self.root, self.root, self.root, self.root, self.root)


if __name__ == "__main__":
    unittest.main()
