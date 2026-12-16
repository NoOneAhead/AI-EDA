"""Exact small geometries for the four-layer audit. No board generation."""

from copy import deepcopy
import unittest

from pathlib import Path
from unittest.mock import patch
from interface_erc_062 import bus, dt, outer_fill, transfer


class TestRetainedCopper(unittest.TestCase):
    def test_declined_and_completed_search(self):
        from interface_erc_062 import spread_check

        routes = [dict(net="GND", lines=[])]
        stamp = bus.canonical(routes)
        board = dict(rules={}, ground="GND", copper=[35] * 4)
        base = dict(board=board, routes=routes, outer_fill=dict(after_sha256=stamp))

        def replay(**log):
            sol = dict(base, surface=dict(changed=False, status="baseline_retained", **log))
            return spread_check(sol, dict(solution=sol), dict(balance_ground=True))

        self.assertFalse(replay(reason="unsupported routing policy")["changed"])
        inventory = dict(fill=[0.2, 0.2])
        retained = dict(
            search=[dict(bridges=0)],
            bridges=[],
            net="GND",
            layer=4,
            before_sha256=stamp,
            after_sha256=stamp,
            before=inventory,
            after=inventory,
            added_area_mm2=0.0,
        )
        self.assertFalse(replay(**retained)["changed"])
        for change in (dict(bridges=[{}]), dict(after_sha256="wrong"), dict(search=[])):
            with self.assertRaisesRegex(ValueError, "changed copper"):
                replay(**(retained | change))
        with self.assertRaisesRegex(ValueError, "missing bridge decision"):
            replay()


class TestTransfer(unittest.TestCase):
    """Arithmetic fixture with a 1 mV feed loss. Never dispatch a solver."""

    def setUp(self):
        self.engine = dt.digest(Path(__file__))
        self.design = dict(key="unchanged", board={}, routes=[dict(net="A", lines=[])])
        self.electrical = dict(
            inputs=dict(
                input_v=[4.75, 5.25],
                rail_initial_v=[3.1845, 3.432],
                driver_ma=[60, 50],
                buck_capacity_ma=500,
            ),
            logic=dict(bias_ohm=[4627, 4774]),
        )
        self.common = dict(
            ambient_c=[0, 45], max_temperature_rise_c=30, dc_path_drop_fraction_max=0.03
        )
        self.spec = dict(
            buck_efficiency=0.8,
            termination_ohm=120,
            screening=dict(pitch_um=500, h_w_m2k=10),
        )

    def observation(self, packet, exe):
        c = packet["conditions"]
        terminals, volts = [], {}
        for load in c["loads"]:
            a, g = load["source"]
            z, h = load["sink"]
            volts[a], volts[g], volts[z], volts[h] = 0, 0, -0.001, 0
            v = load["voltage_v"]
            terminals.append(
                dict(
                    source=[a, g],
                    sink=[z, h],
                    feed_mv=1,
                    return_mv=0,
                    actual_v=v - 0.001,
                    drop_margin_mv=30 * v - 1,
                )
            )
        rise = sum(c["watts"].values()) * 40
        return dict(
            board=self.design["key"],
            converged=True,
            measured=False,
            qualified=False,
            pitch_um=500,
            port_volts=volts,
            terminals=terminals,
            max_rise_k=rise,
            thermal_margin_k=30 - rise,
            hotspot=[[0, 0], 1, 45 + rise],
            status="screened" if rise <= 30 else "limit_exceeded",
            ok=rise <= 30,
            iterations=1,
            balance_w=0,
            copper_w=sum(i["amps"] for i in c["loads"]) * 0.001,
        )

    def build(self, design, legacy=False):
        options = (
            {}
            if legacy
            else dict(provenance=dict(revision="test", engine_sha256=self.engine))
        )
        with patch("common_024.run", side_effect=self.observation):
            return bus.thermal(
                dict(solution=design),
                dict(electrical=self.electrical),
                self.spec,
                self.common,
                Path(__file__),
                [0.8, 0.65, 0.60],
                models=((500, "point", 1),),
                **options,
            )

    def replay(self, archive):
        nominal = archive["cases"][0]
        record = dict(
            key=self.design["key"],
            limits=self.electrical["logic"],
            stress=[dict(conditions=nominal["conditions"], audit=nominal["result"])],
        )
        receipt = dict(
            board=self.design["key"],
            design_spec=self.spec,
            revision="test",
            execution=dict(common=self.common),
        )
        with patch("common_024.read", return_value=archive):
            transfer(
                self.design,
                dict(conversion_review=record),
                dict(electrical=self.electrical),
                receipt,
                self.engine,
                None,
            )

    def test_same_board_different_copper(self):
        data = self.build(self.design)
        self.replay(data)
        other = deepcopy(self.design)
        other["routes"][0]["lines"].append([[0, 0], [1, 0], 1])
        data["cases"][-1] = self.build(other)["cases"][-1]
        with self.assertRaisesRegex(ValueError, "transfer copper or case digest"):
            self.replay(data)
        data["cases"][-1]["binding"]["routes_sha256"] = bus.canonical(
            self.design["routes"]
        )
        with self.assertRaisesRegex(ValueError, "transfer request copper"):
            self.replay(data)

    def test_foreign_response_or_old_unbound_case(self):
        data = self.build(self.design)
        data["cases"][-1]["feedback"][0]["response"]["iterations"] += 1
        with self.assertRaisesRegex(ValueError, "transfer copper or case digest"):
            self.replay(data)
        old = self.build(self.design, legacy=True)
        self.assertNotIn("binding", old["cases"][0])
        self.assertNotIn("response", old["cases"][0]["feedback"][0])
        with self.assertRaisesRegex(ValueError, "transfer copper or case digest"):
            self.replay(old)


class TestPadSlot(unittest.TestCase):
    def setUp(self):
        supply = {"id": "REG", "mpn": bus.BUCK, "bind": {"2": "P", "6": "S", "7": "W"}}
        self.schematic = dict(
            bom={"REG": bus.BUCK, "R": "TEST"},
            nets={"P": ["REG.2"], "S": ["REG.6"], "W": ["REG.7"], "N": ["R.1"]},
        )
        pad = dict(
            id="R",
            mpn="TEST",
            bind={"1": "N"},
            rot=0,
            package={
                "sites": [["1", "P", "passive", [0, 0], "land"]],
                "lands": {"land": {"rect": True, "size": [300, 300]}},
            },
        )
        self.board = dict(
            process="ML23",
            parts=[supply, pad],
            copper=[35] * 4,
            locked=[],
            ground="G",
            planes={"2": "G", "3": "S"},
            gap=150,
            line=150,
            size=[1000, 1000],
            rules={},
            probes=[],
            pairs=[],
        )
        self.start = dict(net="N", lines=[[[100, 800], [900, 800], 1]], vias=[])
        self.main = [[350, 687], [650, 687], 1]
        self.anchor = [[350, 687], [350, 800], 1]

    def replay(self, net="N", after=True):
        # Rehash every edited route. Stale digests must not be the only reason
        # an invalid action is caught.
        initial = [dict(self.start, net=net)]
        routes = deepcopy(initial)
        action = dict(
            net=net,
            bounds=[[350, 650], [650, 725]],
            before=1,
            after=0,
            added=[self.main, self.anchor],
        )
        routes[0]["lines"].extend(action["added"])
        history = dict(
            actions=[action],
            protected=["G", "P", "S", "W"],
            layers=[1, 4],
            checks=1,
            held=[],
            before_sha256=bus.canonical(initial),
            after_sha256=bus.canonical(routes),
        )
        base = dict(
            board=self.board, before_fill=initial, routes=routes, local_sense={}
        )
        sol = dict(before_surface=base, local_sense={}) if after else base
        sol["outer_fill"] = history
        return outer_fill(
            dict(solution=sol, local_sense={}, schematic=self.schematic),
            dict(balance_ground=True),
            {"R.1": (500, 500)},
        )

    def test_extend_before_optional_bridges(self):
        for changed in (True, False):
            self.assertEqual(self.replay(after=changed)["additions"], 1)

    def test_feedback_quiet(self):
        for name in ("G", "P", "S", "W"):
            with self.assertRaisesRegex(ValueError, "protected or inner"):
                self.replay(net=name)

    def test_unbound_regulator(self):
        self.schematic["nets"]["S"] = ["REG.2"]
        with self.assertRaisesRegex(ValueError, "regulator terminals"):
            self.replay()

    def test_missing_land_group(self):
        self.board["parts"][1]["package"]["sites"][0][4] = "missing"
        with self.assertRaisesRegex(ValueError, "fill land mapping"):
            self.replay()

    def test_changed_original_metal(self):
        self.start["width_um"] = {"0": 200}
        with self.assertRaisesRegex(ValueError, "plain traces"):
            self.replay()

    def test_wrong_interval(self):
        self.start["lines"][0][1][0] = 600
        with self.assertRaisesRegex(ValueError, "unwitnessed"):
            self.replay()

    def test_no_anchor(self):
        self.anchor[1][1] = 799
        with self.assertRaisesRegex(ValueError, "floating fill"):
            self.replay()

    def test_inner_or_wrong_face(self):
        for layer in (2, 4):
            self.anchor[2] = self.main[2] = self.start["lines"][0][2] = layer
            with self.assertRaises((ValueError, dt.AuditError)):
                self.replay()


if __name__ == "__main__":
    unittest.main()
