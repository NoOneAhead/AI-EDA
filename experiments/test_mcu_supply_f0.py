"""Analytic tests for the independently re-evaluated copper transfer rows.

All fixtures are algebraic resistors, not PCB runs. No solver or SciPy required.
"""

from itertools import product
import unittest

from mcu_supply_f0 import (
    IQ,
    PAIRS,
    SLO,
    signed_voltage,
    corner,
    divider_limits,
    upper_ohm,
    contact_window,
    choice_trace,
    positive_transfer,
)


def fixture():
    # Four separate ideal sources sharing a reference. Series copper is
    # 1 ohm on VDDA and VDD, 0.5 ohm on IO2. Ground segments are 2 ohm.
    main = ["L.5", "L.2"]
    supply = ["X.1", "X.2"]
    upstream = ["L.1", "L.2"]
    contacts = [(f"M.{a}", f"M.{b}") for a, b in PAIRS.values()]
    banks = [
        dict(
            name="controller",
            source=main,
            feed=[p for p, _ in contacts],
            returns=[r for _, r in contacts],
            current_a=0.010,
            net="VCC",
        ),
        dict(
            name="input",
            source=supply,
            feed=upstream[:1],
            returns=upstream[1:],
            current_a=0.010 + IQ * 1e-3,
            net="VIN",
        ),
    ]
    pairs = [(x, contact[j]) for contact in contacts for j, x in enumerate(main)]
    pairs.extend(zip(supply, upstream))
    rows = {p: [0.0] * len(pairs) for pair in pairs for p in pair}
    for j, (p, r) in enumerate(contacts):
        rows[p][2 * j] = -0.5 if p == "M.36" else -1.0
        rows[r][2 * j + 1] = 2.0

    def case(name, ma):
        loads = [
            dict(source=main, sink=port, amps=m * 0.001)
            for port, m in zip(contacts, ma, strict=True)
        ]
        loads.append(dict(source=supply, sink=upstream, amps=0.010 + IQ * 1e-3))
        return dict(id=name, conditions=dict(loads=loads))

    p = dict(
        regulator_id="L",
        domains=banks,
        declared_domains=banks,
        cases=[case("analog_only", [10, 0, 0, 0]), case("digital_only", [0, 4, 2, 4])],
        case_envelope=case("balanced", [2, 2, 2, 4]),
    )
    return dict(mux=dict(controller="M"), supply_audit=p), pairs, rows


class TestDivider(unittest.TestCase):
    def test_reduction_matches_nodal_corners(self):
        for nominal in (
            10000,
            39000,
            43000,
            47000,
            51000,
            56000,
            62000,
            68000,
            75000,
            82000,
            91000,
        ):
            with self.subTest(top_ohm=nominal):
                self.check_nominal(nominal)

    def test_open_contact_separate_from_logic_and_order_code(self):
        self.assertFalse(contact_window(10000)["voltage_screen"])
        self.assertGreater(contact_window(10000)["input_floor_margin_v"], 0)
        self.assertGreater(contact_window(68000)["minimum_margin_v"], 0)
        for bad in (
            "CRCW080568K0JKEA",
            "CRCW060368K0FKEA",
            "CRCW0805K680FKEA",
            "CRCW080599K0FKEA",
        ):
            with self.assertRaises(ValueError):
                upper_ohm(bad)

    def test_selection_replay_rejects_worse_choice_and_missing_candidate(self):
        nominal = [62000, 68000, 75000, 82000, 91000, 10000]
        choices = [f"CRCW0805{r // 1000}K0FKEA" for r in nominal]
        k = {
            "boot_divider": {"top": "R41"},
            "conditions": {
                "divider_option": {"top": choices[-1], "choices": choices[:-1]}
            },
        }
        rows = []
        for part, ohm in zip(choices, nominal, strict=True):
            window = contact_window(ohm)
            rows.append(
                dict(
                    mpn=part,
                    static_ok=window["voltage_screen"],
                    idle_v=divider_limits(False, ohm)[0],
                    contact_open_v=window["open_v"],
                    margin_v=window["minimum_margin_v"],
                )
            )
        moves = [dict(selected=choices[2], candidates=rows)]
        choice_trace(k, {"R41": choices[2]}, moves)
        with self.assertRaises(ValueError):
            choice_trace(k, {"R41": choices[1]}, moves)
        rows.pop()
        with self.assertRaises(ValueError):
            choice_trace(k, {"R41": choices[2]}, moves)

    def check_nominal(self, nominal):
        lo, hi = 0.99 * 0.9945, 1.01 * 1.0055
        self.assertEqual(upper_ohm(f"CRCW0805{nominal // 1000}K0FKEA"), nominal)
        for pressed in (False, True):
            values = []
            for a, b, r, t, s, g, leak in product(
                (nominal * lo, nominal * hi),
                (1800 * lo, 1800 * hi),
                (330 * lo, 330 * hi + 1.1),
                (3.151, 3.449),
                (3.151, 3.449),
                (-0.05, 0.05),
                (-1e-6, 1e-6),
            ):
                conductance = 1 / r if pressed else 0.0
                node = (t / a + s * conductance + g / b - leak) / (
                    1 / a + 1 / b + conductance
                )
                pull = (t - node) / a
                switch = (s - node) * conductance
                ground = (node - g) / b
                self.assertAlmostEqual(pull + switch - leak, ground)
                values.append(
                    (node, 1000 * pull, 1000 * switch, 1000 * ground, s - node)
                )
            if not pressed:
                window = contact_window(nominal)
                self.assertAlmostEqual(
                    window["open_v"][0], min(row[-1] for row in values)
                )
                self.assertAlmostEqual(
                    window["open_v"][1], max(row[-1] for row in values)
                )
            u, top, key, heat = divider_limits(pressed, nominal)
            for i, pair in enumerate((u, top, key)):
                self.assertAlmostEqual(pair[0], min(row[i] for row in values))
                self.assertAlmostEqual(pair[1], max(row[i] for row in values))
            for i, r, p in zip((1, 3, 2), (nominal, 1800, 330), heat, strict=True):
                self.assertAlmostEqual(
                    max(row[i] for row in values) ** 2 * r * hi * 1e-6, p
                )


class TestPositiveTransfer(unittest.TestCase):
    @staticmethod
    def circuit(analog=0.5, digital=1.0):
        design, pairs, rows = fixture()
        p = design["supply_audit"]
        p["supply_groups"] = {
            "pairs": {name: [f"M.{n}", f"M.{g}"] for name, (n, g) in PAIRS.items()}
        }
        sample = p["cases"][0]
        sample["id"] = "declared_high"
        for row in sample["conditions"]["loads"][:-1]:
            row["amps"] = 0.0025
        for name, resistance in [
            ("VDDA", analog),
            ("VDD_1", digital),
            ("VDD_2", digital),
        ]:
            pin = p["supply_groups"]["pairs"][name][0]
            rows[pin][pairs.index(("L.5", pin))] = -resistance
        samples = signed_voltage(design, pairs, rows)["cases"]
        return design, pairs, rows, samples, 500, 4

    def test_fixed_analog_and_nonzero_returns_with_opposite_crossings(self):
        inputs = self.circuit()
        report = positive_transfer(*inputs)
        self.assertTrue(report["negative_exists"])
        for k, sign in (("VDD_1", -1), ("VDD_2", 1)):
            part = report["ports"][k]
            self.assertAlmostEqual(part["critical_shift_ma"], 1.25)
            self.assertAlmostEqual(part["signed_zero_crossing_ma"], sign * 1.25)
            witness = part["witness"]
            self.assertAlmostEqual(witness["ma"][k], 0.625)
            self.assertAlmostEqual(witness["ma"]["VDDA"], 2.5)
            self.assertAlmostEqual(witness["ma"]["VDDIO2"], 2.5)
            self.assertAlmostEqual(sum(witness["ma"].values()), 10.0)
            self.assertAlmostEqual(witness["margins_uv"][k], -625.0)
        self.assertEqual(report["pitch_um"], 500)
        self.assertEqual(positive_transfer(*inputs), report)

    def test_endpoint_only_and_zero_slope_are_not_witnesses(self):
        for args in ((0.0, 1.0), (0.0, 0.0)):
            report = positive_transfer(*self.circuit(*args))
            self.assertFalse(report["negative_exists"])
            for row in report["ports"].values():
                self.assertIsNone(row["signed_zero_crossing_ma"])
                self.assertIsNone(row["critical_shift_ma"])
                self.assertIsNone(row["witness"])
        report = positive_transfer(*self.circuit(1.2, 1.0))
        self.assertEqual(report["ports"]["VDD_2"]["critical_shift_ma"], 0)
        self.assertEqual(report["ports"]["VDD_2"]["witness"]["shift_ma"], 0)

    def test_drift_and_zero_amount_are_rejected(self):
        inputs = self.circuit()
        inputs[3][0]["terminal_difference_mv"]["VDDA_minus_VDD_1"] += 1e-4
        with self.assertRaises(ValueError):
            positive_transfer(*inputs)
        inputs = self.circuit()
        loads = inputs[0]["supply_audit"]["cases"][0]["conditions"]["loads"]
        loads[1]["amps"] = 0.0
        loads[2]["amps"] = 0.005
        with self.assertRaises(ValueError):
            positive_transfer(*inputs)
        inputs = self.circuit()
        inputs[0]["supply_audit"]["cases"][0]["conditions"]["loads"][1]["sink"] = (
            "M.24",
            "M.47",
        )
        with self.assertRaises(ValueError):
            positive_transfer(*inputs)


class TestTransfer(unittest.TestCase):
    def test_signed_raw_feed_voltages_do_not_include_ground_offsets(self):
        result = signed_voltage(*fixture())
        self.assertEqual(result["cases_with_negative_VDDA_margin"], ["analog_only"])
        analog, digital, balanced = result["cases"]
        self.assertAlmostEqual(analog["VDDA_margin_mv"], -10.0)
        self.assertAlmostEqual(analog["largest_ground_difference_mv"], 20.0)
        self.assertAlmostEqual(analog["local_supply_v"]["VDDA"][0], SLO - 0.030)
        self.assertAlmostEqual(analog["VDD_over_VDDA_absolute_headroom_mv"], 390.0)
        self.assertAlmostEqual(digital["VDDA_margin_mv"], 2.0)
        self.assertAlmostEqual(digital["local_supply_v"]["VDDIO2"][0], SLO - 0.010)
        self.assertAlmostEqual(balanced["VDDA_margin_mv"], 0.0)
        for b in result["bounds"].values():
            self.assertAlmostEqual(b["minimum_VDDA_mv"], -10.0)
            self.assertTrue(b["absolute_pin_screen"])
            self.assertFalse(b["ordering_proven_in_model"])
            self.assertAlmostEqual(b["largest_same_bank_spread_mv"], 20.0)
            self.assertTrue(b["local_supplies"]["VDDIO2"]["meets_range_in_model"])
        self.assertIsNone(result["VDDIO2_sequence"])

    def test_input_and_output_are_correlated_not_independently_extremized(self):
        d, pairs, _ = fixture()
        # A test voltage receives -1 ohm from the first load pair and
        # +2 ohm from the input. Turning that load on also turns input on.
        coeff = [0.0] * len(pairs)
        coeff[0] = -1000.0
        coeff[-2] = 2000.0
        banks = d["supply_audit"]["domains"]
        lo, hi = corner(coeff, banks, pairs)["interval_mv"]
        self.assertEqual(lo, 0)
        self.assertAlmostEqual(hi, 20 + 2 * IQ)
        banks[1]["current_a"] += 0.0001
        with self.assertRaisesRegex(ValueError, "unassigned input"):
            corner(coeff, banks, pairs)

    def test_missing_io_or_nonfinite_witness_is_rejected(self):
        d, pairs, rows = fixture()
        rows["M.36"][0] = float("nan")
        with self.assertRaisesRegex(ValueError, "transfer dimensions"):
            signed_voltage(d, pairs, rows)
        del rows["M.36"]
        with self.assertRaises(KeyError):
            signed_voltage(d, pairs, rows)


if __name__ == "__main__":
    unittest.main()
