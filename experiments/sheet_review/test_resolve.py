"""Independent anti-regression checks for numerical method selection."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import math
from common_024 import enc
from .resolve import request, snapshot, qualify
from .run import deviations


class Resolution(TestCase):
    def judge(
        self,
        coarse,
        fine,
        reference=(1.0, 1.1),
        *,
        reverse=False,
        repeated=False,
        other=False,
        signed=True,
    ):
        k = "margin/probe" if signed else "supply/probe"
        a, b = reference
        raw = {k: [a, (a + b) * 0.5, b]}
        spans = {k: [a, b]}
        dc = [
            dict(
                grid_um=h,
                refine=4,
                contact_refine_max=None,
                exe_sha256="e" * 64,
                matrix_sha256=str(h),
                nodes=n,
            )
            for h, n in ((500, 12), (400, 23))
        ]
        if repeated:
            dc[1]["grid_um"] = 500
        if reverse:
            dc[1]["nodes"] = 11
        if other:
            dc[1]["exe_sha256"] = "f" * 64
        reports = [{k: x} for x in (coarse, fine)]
        entries = [
            dict(pitch_um=d["grid_um"], observations=1, errors_uv=deviations(raw, r))
            for d, r in zip(dc, reports)
        ]
        with patch("mcu_matrix_055.observations", side_effect=lambda src, d, r: r):
            return qualify({}, dc, reports, spans, "a" * 64, entries)["eligible"]

    def test_upper_error_and_separation(self):
        self.assertTrue(self.judge(1.9, 1.2))
        self.assertFalse(self.judge(2.01, 1.2))
        self.assertFalse(self.judge(1.9, 1.85))
        self.assertFalse(self.judge(1.8, 1.9))
        self.assertFalse(self.judge(math.nextafter(2, math.inf), 1.1))

    def test_signed_endpoints(self):
        self.assertFalse(self.judge(0.75, 0.1, (-1e-30, 0)))
        self.assertFalse(self.judge(0.75, -1e-30, (0, 0)))
        self.assertTrue(self.judge(0.75, 0.0, (0, 0)))
        self.assertTrue(self.judge(-0.75, -0.1, (-1e-30, 0), signed=False))

    def test_disjoint_runs(self):
        for flag in ["other", "reverse", "repeated"]:
            with self.subTest(flag=flag):
                self.assertFalse(self.judge(1.7, 1.15, **{flag: True}))

    def test_request(self):
        src = dict(board={}, routes=[], supply_audit=dict(domains=[]))
        q = request(src, 400, "polar")
        self.assertNotIn("contact_refine_max", q)
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "request.json").write_bytes(enc(q))
            (p / "answer.json").write_bytes(enc(dict(ok=True, polar_sheet=True)))
            self.assertTrue(snapshot(p, q, None)["polar_sheet"])
            for bad in (
                request(src, 400, "stair"),
                request(src, 400, "circle"),
                dict(q, copper_c=25),
                dict(q, pitch_um=500),
                dict(q, detail=1),
            ):
                with self.assertRaises(ValueError):
                    snapshot(p, bad, None)
            (p / "answer.json").write_bytes(enc(dict(ok=True, circular_land=True)))
            with self.assertRaises(ValueError):
                snapshot(p, q, None)
