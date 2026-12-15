"""Off-line controls for ThermalGate/1. No executable or generated PCB."""

from copy import deepcopy
from math import isclose
import unittest
from thermal_gate_055 import (
    selection,
    rail_margin,
    sample,
    comparison_k_w,
    operating,
    decision,
    GRIDS,
    SENSITIVITY,
)


def slab():
    return dict(size=[4000, 4000], dielectric=[1000], copper=[35, 35])


def case(pitch, model, h, refine=1):
    """Manufactured isothermal state: prescribed identical uniform face flux."""
    b = slab()
    area = 1e-12 * b["size"][0] * b["size"][1]
    power = 0.0001
    rise = power / (2 * area * h)
    load = dict(
        source=["J1.1", "J1.2"], sink=["R1.1", "R1.2"], amps=power / 5, voltage_v=5
    )
    c = dict(
        pitch_um=pitch,
        heat_model=model,
        h_w_m2k=h,
        plane_refinement=refine,
        basis="Uniform two-face flux analytic control",
        ambient_c=45,
        max_rise_c=30,
        max_drop_fraction=0.03,
        loads=[load],
        watts={"top": power / 2, "bottom": power / 2},
    )
    a = dict(
        status="screened",
        ok=True,
        measured=False,
        qualified=False,
        converged=True,
        heat_model=model,
        basis=c["basis"],
        board="coupon",
        mesh_qualified=False,
        pitch_um=pitch,
        plane_refinement=refine,
        iterations=2,
        level=3,
        hotspot=[[pitch // 2, pitch // 2], 1, 45 + rise],
        max_rise_k=rise,
        thermal_margin_k=30 - rise,
        balance_w=0,
        copper_w=0,
        terminals=[
            dict(
                source=load["source"],
                sink=load["sink"],
                feed_mv=0,
                return_mv=0,
                actual_v=5,
                drop_margin_mv=150,
            )
        ],
    )
    return b, "coupon", c, a


def controls():
    grid = [sample(*case(p, m, 7 if i == 6 else 10)) for i, (p, m) in enumerate(GRIDS)]
    extra = [sample(*case(p, "slices", h, r)) for p, h, r in SENSITIVITY]
    demand = dict(
        rails={
            k: dict(missing=[], upper_ma=ma)
            for k, ma in (("VIN", 0.02), ("VCC", 0.01), ("VEXT", 0.01))
        },
        rated_for_operation=True,
        input_upper_ma=0.02,
        output_upper_ma=0.02,
    )
    work = operating(slab(), demand, [5, 5], grid + extra)
    return [deepcopy(grid[0])], grid, extra, deepcopy(extra), work


class ThermalGate(unittest.TestCase):
    def test_exact_isothermal_faces(self):
        data = controls()
        result = decision(*data)
        self.assertEqual(result["status"], "PASS")
        self.assertTrue(0 < result["operating"]["upper_k"] < 30)
        for row in data[1]:
            self.assertAlmostEqual(row["mean_floor_k"], row["rise_k"], 12)

    def test_extra_failures_cannot_pass(self):
        for i, n in enumerate((1, 7, 4, 4)):
            for j in range(n):
                with self.subTest(group=i, row=j):
                    rows = controls()
                    rows[i][j].update(rise_k=30.000001, margin_k=-0.000001)
                    result = decision(*rows)
                    hard = i == 0 or (i == 1 and j < 4)
                    self.assertEqual(result["status"], "FAIL" if hard else "UNKNOWN")
                    self.assertTrue(result["exceeded"])

    def test_missing_or_changed_grid(self):
        for i in range(4):
            with self.subTest(group=i):
                rows = controls()
                rows[i].pop()
                with self.assertRaises(ValueError):
                    decision(*rows)
        for i, k, v in (
            (1, "pitch_um", 300),
            (1, "model", "point"),
            (2, "refine", 4),
            (2, "h_w_m2k", 10),
            (3, "model", "point"),
        ):
            with self.subTest(group=i, key=k):
                rows = controls()
                rows[i][0][k] = v
                with self.assertRaises(ValueError):
                    decision(*rows)

    def test_no_ledger_demand_or_unbounded_heat(self):
        rows = controls()
        self.assertEqual(
            decision(*rows[:4], operating(slab(), None, [5, 5], rows[1]))["status"],
            "UNKNOWN",
        )
        for replacement in (
            dict(upper_k=None),
            dict(upper_k=31),
            dict(missing=["VIN/U7"]),
            dict(upper_k=-1),
        ):
            self.assertEqual(
                decision(*rows[:4], dict(rows[4], **replacement))["status"], "UNKNOWN"
            )
        rows[1][3].update(rise_k=1.0, margin_k=29.0)
        self.assertIn("slices spread not decreasing", decision(*rows)["issues"])

    def test_thermal_rail_margin(self):
        supply = dict(output_spec_v=[3.2, 3.4], source_v=[3.25, 3.35])
        reg = dict(source=["A.5", "A.2"], sink=["B.1", "B.2"], voltage_v=3.25)
        loads = [dict(source=["J.1", "J.2"]), reg]
        c = dict(loads=loads)
        a = dict(terminals=[{}, dict(reg, actual_v=3.21)])
        self.assertAlmostEqual(rail_margin(supply, c, a, 0.01), 0.01, 12)
        for v in (0.02, -0.01, True, 1e6):
            with self.assertRaises(ValueError):
                rail_margin(supply, c, a, v)
        a["terminals"][1]["actual_v"] = 3.199999999
        with self.assertRaises(ValueError):
            rail_margin(supply, c, a, 0.0)

    def test_retained_baseline_must_be_witnessed(self):
        order = dict(
            before_sha256="a",
            thermal_ok=True,
            selected=1,
            attempts=[dict(route_sha256="b"), dict(route_sha256="c")],
        )
        rejection = dict(
            before_sha256="c", accepted=False, rejected="no improved feed tree"
        )
        t = dict(
            key="board",
            route_sha256="c",
            ok=True,
            ordered_ports=order,
            reinforcement=rejection,
        )
        self.assertEqual(selection(t, "board", "c", ledger=True), "retained_baseline")
        for field, v in (("before_sha256", "a"), ("accepted", 0), ("rejected", "")):
            with self.assertRaises(ValueError):
                selection(
                    dict(t, reinforcement=dict(rejection, **{field: v})),
                    "board",
                    "c",
                    ledger=True,
                )
        for idx in (-1, 0, 2):
            with self.assertRaises(ValueError):
                selection(
                    dict(t, ordered_ports=dict(order, selected=idx)),
                    "board",
                    "c",
                    ledger=True,
                )
        t.pop("reinforcement")
        with self.assertRaises(ValueError):
            selection(t, "board", "c", ledger=True)

    def test_no_claim_or_cross_board(self):
        board, key, c, a = case(200, "slices", 7)
        under = a["max_rise_k"] * 0.5
        for field, v in (
            ("board", "another"),
            ("basis", "other case"),
            ("iterations", 1),
            ("iterations", 16),
            ("balance_w", 1e-7),
            ("balance_w", float("nan")),
            ("mesh_qualified", True),
            ("qualified", True),
            ("production", True),
            ("converged", False),
            ("measured", True),
            ("hotspot", [[0, 0], 1, a["hotspot"][2]]),
            ("hotspot", [[100, 100], 3, a["hotspot"][2]]),
            ("thermal_margin_k", 31),
            ("copper_w", -1),
        ):
            with self.subTest(field=field, v=v):
                with self.assertRaises(ValueError):
                    sample(board, key, c, dict(a, **{field: v}))
        # Coherently lowering a positive peak, hotspot and margin still
        # violates the sum of heat rejected by both faces.
        forged = dict(
            a,
            max_rise_k=under,
            thermal_margin_k=30 - under,
            hotspot=[[100, 100], 1, 45 + under],
        )
        with self.assertRaisesRegex(ValueError, "area mean"):
            sample(board, key, c, forged)

    def test_independent_small_network_inverse(self):
        # 2 x 2 x 2 unit-injection responses by dense Gauss-Jordan
        # elimination. No use of the cosine-series proof in this reference.
        b = dict(slab(), size=[1000, 1000])
        for h in (1, 7, 10, 100):
            for cu in (0, 35):
                rows = [[0.0] * 16 for _ in range(8)]
                for i, row in enumerate(rows):
                    row[8 + i] = 1.0
                    row[i] = h * (500e-6) ** 2
                    for bit, g in (
                        (1, 0.3 * 100e-6 + 390e-6 * cu),
                        (2, 0.3 * 100e-6 + 390e-6 * cu),
                        (4, 0.3 * (500e-6) ** 2 / 0.001),
                    ):
                        row[i] += g
                        row[i ^ bit] -= g
                for i in range(8):
                    pivot = rows[i][i]
                    rows[i] = [z / pivot for z in rows[i]]
                    for j in range(8):
                        if i != j:
                            rows[j] = [
                                x - rows[j][i] * y
                                for x, y in zip(rows[j], rows[i], strict=True)
                            ]
                bound = comparison_k_w(b, 500, h)
                for row in rows:
                    self.assertTrue(all(0 < u <= bound for u in row[8:]))
                    self.assertTrue(
                        isclose(sum(row[8:]), 1 / (h * (500e-6) ** 2), rel_tol=1e-9)
                    )


if __name__ == "__main__":
    unittest.main()
