"""Analytic two-LDO and shared-return tests. No project data or process launch."""

from copy import deepcopy
from itertools import product
import unittest

from mcu_load_053 import REG, envelope, extremes, wiring, mesh_identity


def network():
    # Every positive input has a dedicated 1 ohm path from the connector
    # and another 2 ohm dedicated EN leg from IN. Each ground return is
    # local to its LDO, with 0.5 ohm in the common input return of that LDO.
    regs = (("A", "VCC", "X", 0.010), ("B", "VEXT", "Y", 0.080))
    source = ["P.1", "P.2"]
    banks = []
    loads = []
    net = {"VIN": ["P.1"], "GND": ["P.2"]}
    edges = {"VIN": [], "GND": []}
    for i, (r, n, load, cur) in enumerate(regs):
        net["VIN"].extend((r + ".1", r + ".3"))
        net["GND"].extend((r + ".2", load + ".2"))
        edges["VIN"].extend([(0, i * 2 + 1, 1.0), (i * 2 + 1, i * 2 + 2, 0.5)])
        edges["GND"].extend([(0, i * 2 + 1, 2.0), (i * 2 + 1, i * 2 + 2, 1.0)])
        net[n] = [r + ".5", load + ".1"]
        edges[n] = [(0, 1, 1.0)]
        for rail, name, src, leg, ma in [
            (n, "load", [r + ".5", r + ".2"], load, cur),
            (
                "VIN",
                "input" if not i else "input_external",
                source,
                r,
                cur + 0.00200025,
            ),
        ]:
            plus, minus = leg + ".1", leg + ".2"
            banks.append(
                dict(
                    net=rail,
                    name=name,
                    source=src,
                    feed=[plus],
                    returns=[minus],
                    current_a=ma,
                )
            )
            loads.append(
                dict(
                    source=src,
                    sink=[plus, minus],
                    amps=ma,
                    voltage_v=4.75 if rail == "VIN" else 3.3,
                )
            )
    case = dict(
        ground_stress_ua=2000.25, id="test", conditions=dict(loads=loads), core_ma=10.0
    )
    power = dict(
        domains=banks,
        declared_domains=deepcopy(banks),
        regulator_id="A",
        split=dict(reg="B"),
        input_connector_v=[4.75, 5.25],
        part=REG,
        cases=[],
        case_envelope=case,
    )
    conductors = {
        n: dict(
            ports={x: i for i, x in enumerate(nodes)},
            nodes=len(nodes),
            conductance_s=edges[n],
        )
        for n, nodes in net.items()
    }
    return (
        dict(schematic=dict(nets=net, bom=dict(A=REG, B=REG)), supply_audit=power),
        dict(pitch_um=400, copper_c=75, conductors=conductors),
    )


class RailLoad(unittest.TestCase):
    def test_explicit_contact_mesh_cap(self):
        d = dict(board=dict(size=[40000, 30000]))
        for pitch, fine, cap in ((400, 4, 5), (250, 2, 2)):
            q = dict(pitch_um=pitch, plane_refinement=fine, contact_refine_max=cap)
            ans = dict(pitch_um=pitch, plane_refinement=fine, contact_retries=[])
            rep = dict(grid_um=pitch, refine=fine)
            plan = (pitch, fine, cap)
            mesh_identity(d, q, ans, rep, plan)
            if fine == 4:
                mesh_identity(d, q, ans, rep, None)
            else:
                with self.assertRaisesRegex(ValueError, "plan"):
                    mesh_identity(d, q, ans, rep, None)
            with self.assertRaisesRegex(ValueError, "plan"):
                mesh_identity(d, dict(q, contact_refine_max=8), ans, rep, plan)
            with self.assertRaisesRegex(ValueError, "adaptation"):
                mesh_identity(d, q, dict(ans, contact_retries=[1]), rep, plan)
            with self.assertRaisesRegex(ValueError, "adaptation"):
                mesh_identity(d, q, ans, dict(rep, refine=8), plan)

    def test_disallowed_mesh_cannot_be_declared(self):
        for pitch, fine, cap in (
            (250, 4, 5),
            (400, 2, 1),
            (400, 4, 3),
            (100, 4, 4),
            (320, 4, 5),
        ):
            q = dict(pitch_um=pitch, plane_refinement=fine, contact_refine_max=cap)
            with self.assertRaisesRegex(ValueError, "unsupported"):
                mesh_identity(
                    dict(board=dict(size=[40000, 30000])), q, {}, {}, (pitch, fine, cap)
                )

    def test_two_supply_exact_ir(self):
        r = envelope(*network())
        self.assertLess(r["residual_a"], 1e-12)
        for reg, ma in (("A", 10.0), ("B", 80.0)):
            row = r["regulators"][reg]
            expected = 4.75 - (ma + 2.00025) * 0.0015
            self.assertAlmostEqual(row["in"]["cases"][0]["v"], expected)
            self.assertAlmostEqual(
                row["en"]["domains"]["pressure_v"][0], expected - 0.0000005
            )
            self.assertAlmostEqual(row["en_minus_in"]["cases"][0]["v"], -0.0000005)
            self.assertAlmostEqual(
                row["en"]["additive_drop_uv_per_ma"][reg]["ien"], 3500.0
            )
            self.assertAlmostEqual(
                row["in"]["additive_drop_uv_per_ma"][reg]["ig"], 1500.0
            )
            self.assertFalse(row["pressure_margins_v"]["en_table_1v_in_envelope"])

    def test_input_and_enable_are_distinct(self):
        d, answer = network()
        # Rewire LDO-A's EN directly to the connector through the same
        # resistance. EN now excludes IN current and retains the ground drop.
        answer["conductors"]["VIN"]["conductance_s"][1] = (0, 2, 0.5)
        actual = envelope(d, answer)["regulators"]["A"]
        self.assertAlmostEqual(
            actual["en"]["cases"][0]["v"], 4.75 - 0.01200025 * 0.5 - 0.00000025 * 2.0
        )
        self.assertAlmostEqual(
            actual["in"]["cases"][0]["v"], 4.75 - 0.01200025 * 0.5 - 0.012
        )
        self.assertAlmostEqual(
            actual["en_minus_in"]["cases"][0]["v"], 0.012 - 0.0000005
        )

    def test_detached_enable_rejected(self):
        d, _ = network()
        d["schematic"]["nets"]["VIN"].remove("B.3")
        with self.assertRaisesRegex(ValueError, "IN/EN"):
            wiring(d)

    def test_modified_input_rejected(self):
        d, a = network()
        d["supply_audit"]["case_envelope"]["conditions"]["loads"][1]["amps"] += 0.00001
        with self.assertRaisesRegex(ValueError, "current balance"):
            envelope(d, a)

    def test_ig_cannot_disappear(self):
        d, _ = network()
        d["supply_audit"]["declared_domains"][1]["current_a"] -= 0.002
        with self.assertRaisesRegex(ValueError, "pressure"):
            wiring(d)

    def test_negative_and_partial_transfer(self):
        # Mixed signs and cross-domain shared returns, brute-force all corners.
        transfer = {"F": 2.0, "H": -2.0, "L": 0.5, "G": -1.0, "T": 3.0}
        banks = [
            dict(
                net="VCC",
                source="A",
                feed=["F", "H"],
                returns=["L", "G"],
                current_a=0.002,
            ),
            dict(net="VEXT", source="B", feed=["T"], returns=["G"], current_a=0.003),
        ]
        up = {"VCC": 0.1, "VEXT": 0.2}

        def gain(_, sink):
            return sum(transfer[x] for x in sink)

        brute = [
            c * (transfer[x] + transfer[y] + 0.1)
            + d * (transfer["T"] + transfer["G"] + 0.2)
            for c, d, x, y in product([0, 2], [0, 3], ["F", "H"], ["L", "G"])
        ]
        self.assertEqual(extremes(banks, gain, up), (min(brute), max(brute)))
        banks[0]["current_a"] = -0.001
        with self.assertRaisesRegex(ValueError, "positive load"):
            extremes(banks, gain, up)


if __name__ == "__main__":
    unittest.main()
