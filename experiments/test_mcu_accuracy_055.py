"""Synthetic controls for M04. No generated authority is written to disk."""

from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import mcu_accuracy_055 as grade
import mcu_matrix_055 as matrix
import mcu_demand_054 as demand
from test_mcu_demand_054 import control_book, HISTORIC


def control(d):
    p = d["supply_audit"]
    book = control_book(demand.reconstruct(d, {})[0], d)
    book[demand.MCU][d["mux"]["mpn"]]["max_ma"] = 30
    p["demand"], rated, operating = demand.reconstruct(d, book)
    p["supply_groups"]["actual_operating_upper_ma"] = operating
    p["checks"].update(
        actual_active_upper_ma=p["demand"]["output_upper_ma"], regulator_capacity=rated
    )
    report, _ = grade.reconstruct(d, {})
    data = {}
    for rail, x in report["rails"].items():
        wanted = x["required"]
        auth = dict(
            source="https://example.invalid/control",
            locator="test only",
            source_sha256="a" * 64,
        )
        data[rail] = dict(
            **auth,
            grade="joint_operating_accuracy",
            mpn=p["part"],
            rail=rail,
            joint=dict(
                input_v=[4, 5.7],
                enable_v=[4, 5.7],
                en_minus_in_v=[-0.1, 0.1],
                output_v=[3.26, 3.34],
                junction_c=[-40, 125],
                load_ma=[1, 250],
                cin_uf=[1, 20],
                cout_uf=[1, 150],
                esr_mohm=[0, 100],
            ),
            application=dict(
                **auth,
                grade="biased_aged_network_with_external_loads",
                temperature_c=[-20, 90],
                input_v=[4, 6],
                output_v=[3, 4],
                local_cin_uf=[2, 6],
                local_cout_uf=[2, 6],
                total_cout_uf=[2, 40],
                esr_mohm=[1, 70],
                capacitors=deepcopy(wanted["capacitors"]),
            ),
        )
    trusted = {p["part"]: data}
    p["accuracy"], p["checks"]["full_rating_accuracy"] = grade.reconstruct(d, trusted)
    return trusted


def active_control(d):
    p = d["supply_audit"]
    ids = [p["regulator_id"], p["split"]["reg"]]
    return dict(
        grade="certified_all_active_corners",
        artifact_sha256="b" * 64,
        locator="unit fixture",
        branch_upper_ma={
            rail: {name: branch["max_ma"] for name, branch in data["branches"].items()}
            for rail, data in p["demand"]["rails"].items()
        },
        passives_c=[0, 70],
        ambient_c=[0, 45],
        connector_v=[4.75, 5.25],
        controller_junction_c=[0, 73],
        regulators={
            ident: dict(
                input_v=[4.73, 5.26],
                enable_v=[4.73, 5.26],
                en_minus_in_v=[-0.01, 0.01],
                junction_c=[0, 80],
                load_ma=[1.3, 100],
            )
            for ident in ids
        },
        positive_terminals_v={
            rail: {pad: [3.26, 3.34] for pad in d["schematic"]["nets"][rail]}
            for rail in ("VCC", "VEXT")
        },
        package_partition={
            name: dict(heat_w=0.2, outward_w=dict(board=0.12, ambient=0.08))
            for name in ids + [d["mux"]["controller"]]
        },
        steady=dict(vdda_minus_digital_min_uv=0, max_bank_spread_mv=1),
        sequence=dict(
            max_digital_above_vdda_v=0,
            vddio2_without_vdd_us=0,
            vdd_fall_us_per_v=23,
            vdda_fall_us_per_v=25,
        ),
    )


def synthetic_mesh():
    # A manufactured analytical solution whose exact drop is 1 uV.
    # The sample values deliberately differ by a known approximation error.
    grids = [
        dict(
            grid_um=p,
            nodes=n,
            refine=4,
            contact_refine_max=5,
            exe_sha256="a" * 64,
            matrix_sha256=h * 64,
        )
        for p, n, h in ((500, 100, "b"), (400, 154, "c"))
    ]
    samples = [
        dict(drop=1.08, **{"margin/vdda": 0}),
        dict(drop=1.02, **{"margin/vdda": 0}),
    ]
    proof = dict(
        grade="independent_certified_dc_enclosure",
        artifact_sha256="d" * 64,
        locator="analytic unit test",
        target_abs_uv=0.1,
        independent_uv={"drop": [1.0, 1.0], "margin/vdda": [0, 0]},
    )
    return grids, samples, proof


class Checks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        file = next(
            root / HISTORIC
            for root in Path(__file__).resolve().parents
            if (root / HISTORIC).is_file()
        )
        cls.historic = json.loads(file.read_bytes())

    def setUp(self):
        self.src = deepcopy(self.historic)
        self.book = control(self.src)

    def test_legacy_and_untrusted(self):
        self.assertFalse(grade.verify(self.historic))
        with self.assertRaises(ValueError):
            grade.verify(self.src)
        with patch.object(grade, "ratings", return_value=self.book):
            self.assertTrue(grade.verify(self.src))
            self.src["supply_audit"]["accuracy"]["rails"]["VEXT"]["required"][
                "load_ma"
            ][1] = 10
            with self.assertRaises(ValueError):
                grade.verify(self.src)

    def test_unresolved_rails(self):
        p = self.src["supply_audit"]
        row = self.book[p["part"]]["VEXT"]
        required = p["accuracy"]["rails"]["VEXT"]["required"]
        for key, edit in {
            "unknown": lambda r: r.clear(),
            "typical": lambda r: r.update(grade="typical"),
            "stress": lambda r: r.update(grade="absolute"),
            "en": lambda r: r["joint"].update(enable_v=[1, 1]),
            "c1": lambda r: r["joint"].update(cin_uf=[1, 1]),
            "c2": lambda r: r["joint"].update(cout_uf=[1, 1]),
            "en_tie": lambda r: r["joint"].update(en_minus_in_v=[0, 0]),
            "thermal": lambda r: r["joint"].update(junction_c=[-40, 124]),
            "loading": lambda r: r["joint"].update(load_ma=[1, 80]),
            "dummy": lambda r: r.update(source_sha256="0" * 64),
            "origin": lambda r: r.update(source=""),
            "actual_interval": lambda r: r["joint"].update(output_v=[3.2, 3.4]),
            "esr": lambda r: r["application"].update(esr_mohm=[0, 101]),
            "swapped": lambda r: r["application"].update(capacitors={}),
            "skip": lambda r: r["application"].update(temperature_c=[1, 74]),
        }.items():
            with self.subTest(key=key):
                bad = deepcopy(row)
                edit(bad)
                self.assertFalse(grade.assess_grade(required, bad))
        del self.book[p["part"]]["VEXT"]
        byrail, status = grade.reconstruct(self.src, self.book)
        self.assertTrue(byrail["rails"]["VCC"]["accepted"])
        self.assertFalse(byrail["rails"]["VEXT"]["accepted"])
        self.assertIsNone(status)

    def test_untrusted_catalog_drift(self):
        p = self.src["supply_audit"]
        grade.ratings(p)
        p["regulation"]["limits"]["dropout_max_v"] = 0
        with self.assertRaisesRegex(ValueError, "regulator catalog"):
            grade.ratings(p)

    def test_unknown_not_zero(self):
        p = self.src["supply_audit"]
        p["demand"]["input_upper_ma"] = None
        _, status = grade.reconstruct(self.src, self.book)
        self.assertIsNone(status)
        p["demand"]["input_upper_ma"] = 110
        p["demand"]["rails"]["VCC"]["upper_ma"] = None
        _, status = grade.reconstruct(self.src, self.book)
        self.assertIsNone(status)

    def test_active_proof(self):
        good = active_control(self.src)
        self.assertTrue(matrix.evaluate_operating(self.src, good))
        reg = self.src["supply_audit"]["split"]["reg"]
        for name, edit in {
            "branches": lambda q: q["branch_upper_ma"]["VIN"].clear(),
            "delivery": lambda q: q["positive_terminals_v"]["VEXT"].clear(),
            "sequence": lambda q: q["sequence"].update(vddio2_without_vdd_us=0.01),
            "fall": lambda q: q["sequence"].update(vdd_fall_us_per_v=19.99),
            "junction": lambda q: q["regulators"][reg].update(junction_c=[0, 126]),
            "energy": lambda q: q["package_partition"][reg].update(heat_w=0.1),
            "cut": lambda q: q["steady"].update(vdda_minus_digital_min_uv=-1e-11),
            "enable": lambda q: q["regulators"][reg].update(enable_v=[1, 1]),
            "idle": lambda q: q["regulators"][reg].update(load_ma=[2, 100]),
        }.items():
            with self.subTest(name=name):
                proof = deepcopy(good)
                edit(proof)
                with self.assertRaises(ValueError):
                    matrix.evaluate_operating(self.src, proof)

    def test_reference_and_signed_convergence(self):
        grids, samples, proof = synthetic_mesh()
        with patch.object(matrix, "observations", side_effect=lambda d, g, r: r):
            ok = matrix.evaluate_matrix({}, grids, samples, proof)
            self.assertAlmostEqual(ok[-1]["error_uv"][1], 0.02)
            for name, edit in {
                "same_wrong": lambda g, s, p: [z.update(drop=2.0) for z in s],
                "stagnation": lambda g, s, p: s[1].update(drop=s[0]["drop"]),
                "hidden_negative": lambda g, s, p: p["independent_uv"].update(
                    {"margin/vdda": [-1e-13, 0]}
                ),
                "missing_observable": lambda g, s, p: p["independent_uv"].pop("drop"),
                "coincident": lambda g, s, p: p.update(
                    artifact_sha256=g[1]["matrix_sha256"]
                ),
                "unknown_error": lambda g, s, p: p.update(target_abs_uv=None),
                "mixed": lambda g, s, p: g[1].update(refine=2),
                "renamed_pitch": lambda g, s, p: g[1].update(grid_um=500),
                "no_fine": lambda g, s, p: g[1].update(nodes=100),
            }.items():
                with self.subTest(name=name):
                    g, s, p = deepcopy((grids, samples, proof))
                    edit(g, s, p)
                    with self.assertRaises(ValueError):
                        matrix.evaluate_matrix({}, g, s, p)

    def test_wrong_variant_blocked(self):
        key = "b" * 64
        with patch.object(matrix, "authority", return_value={}):
            result = matrix.assess(self.src, key, [], [])
            self.assertFalse(result["regulator_output_accuracy_verified"])
            self.assertFalse(result["mesh_convergence_established"])
        fake = dict(
            binding=matrix.identities(self.src, key, []),
            operating=active_control(self.src),
        )
        with patch.object(matrix, "authority", return_value=fake):
            self.src["routes"].pop()
            with self.assertRaises(ValueError):
                matrix.assess(self.src, key, [], [])


if __name__ == "__main__":
    unittest.main()
