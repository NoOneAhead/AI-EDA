"""Run synthetic mating checks or pass --source for live-source fault injection."""

from argparse import ArgumentParser
from copy import deepcopy
import json
from pathlib import Path
import unittest

from m20_pair_055 import stack, misplug, rigid_option, passive_bus, study


def challenges(d):
    power = d["headers"]["supply"]["id"]
    header = next(
        item["header"]
        for item in d["mux"]["selected"]
        if set(item["assignments"]) == {"SCL", "SDA"}
    )

    def a(x):
        return x["header_design"]["ratings"][power]

    def body(x):
        return next(p for p in x["board"]["parts"] if p["id"] == power)

    def first(x):
        return x["header_design"]["mating"][power][0]

    rejected = []
    for tag, f in {
        "tin_mate": lambda x: a(x)["parameters"].update(mate_candidate="M20-7870246"),
        "counterpart": lambda x: a(x)["parameters"].update(
            mate_candidate="M20-7870342"
        ),
        "terminal": lambda x: first(x).update(net="VEXT"),
        "stale_position": lambda x: body(x)["at"].__setitem__(0, body(x)["at"][0] + 1),
        "post_to_pad": lambda x: first(x).update(post_um=first(x)["pad_um"]),
        "rating": lambda x: a(x)["limits"].update(per_contact_a_max=5),
        "fake_simultaneous": lambda x: a(x)["limits"].update(
            simultaneous_current_verified=True
        ),
        "wrong_source": lambda x: x["header_design"]["sources"]["spec"].update(
            sha256="a" * 64
        ),
        "hidden_vcc": lambda x: x["schematic"]["nets"]["VCC"].append(header + ".1"),
        "stale_current": lambda x: x["physical"]["cases"][0]["conditions"]["loads"][
            0
        ].update(amps=0.03),
        "rekeyed": lambda x: a(x)["parameters"].update(keyed=True),
        "stale_timing": lambda x: x["timing"]["conditions"].update(
            design_key="unrelated"
        ),
    }.items():
        probe = deepcopy(d)
        f(probe)
        try:
            study(probe)
        except (ValueError, KeyError, TypeError):
            rejected.append(tag)
        else:
            raise AssertionError("undetected: " + tag)
    return rejected


class Mating(unittest.TestCase):
    def test_stack_is_json_native(self):
        import json

        proof = stack()
        self.assertEqual(proof, json.loads(json.dumps(proof, allow_nan=False)))

    def test_clearance(self):
        d = stack()
        self.assertEqual(d["flush_tip_beyond_point_min_um"], 5600 - 3760)
        self.assertEqual(
            d["simultaneous_axial_budget_um"],
            (3460 + 245 + 5600 + 7250 - 3760) - (4160 + 395 + 7750),
        )
        self.assertEqual(d["flush_tip_to_remote_pcb_min_um"], 1250)
        self.assertEqual(d["nominal_total_um"], 9930)
        self.assertEqual(d["fixed_spacing_no_interference_min_um"], 12305)
        self.assertEqual(d["fixed_spacing_reach_exclusive_max_um"], 12795)
        self.assertFalse(d["guaranteed"])
        self.assertEqual(stack(legacy=True)["simultaneous_axial_budget_um"], 640)

    def test_pin_registration(self):
        plug = dict(
            id="H",
            mpn="M20-8760242",
            at=[1000, 3000],
            rot=0,
            bind={"1": "VIN", "2": "GND", "3": "VEXT", "4": "GND"},
        )
        anchor = dict(id="A", mpn="M20-8760342", at=[10000, 3000], rot=270)
        heads = {"H": plug, "A": anchor}
        self.assertEqual(
            [z["vin_would_meet"] for z in misplug(plug, plug)], ["GND", "GND", "VEXT"]
        )
        candidate = rigid_option(plug, heads)[0]
        self.assertEqual(candidate["nearest_misalignment_um"], 18000)
        heads["other"] = dict(plug, id="other", at=[19000, 3000])
        self.assertEqual(rigid_option(plug, heads)[0]["nearest_misalignment_um"], 0)

    def test_passive_transfer(self):
        nets = {
            "clock": ["P.3", "M.7", "R1.2"],
            "data": ["P.4", "M.8", "R2.2"],
            "VCC": ["R1.1", "R2.1"],
        }
        ports = {pad: n for n, v in nets.items() for pad in v}
        assignments = {
            k: dict(net=n, role="open_drain", header_pin=i, pad=i + 4)
            for k, n, i in (("SCL", "clock", 3), ("SDA", "data", 4))
        }
        test = dict(
            key="x",
            schematic=dict(
                nets=nets, bom=dict(R1="CRCW08051K80FKEA", R2="CRCW08052K20FKEA")
            ),
            timing=dict(
                conditions=dict(design_key="x", bus_pf=120), bus=dict(nominal_hz=400000)
            ),
            mux=dict(
                controller="M", selected=[dict(header="P", assignments=assignments)]
            ),
        )
        report = passive_bus(test, ports)
        self.assertIsNone(report["peak_discharge_ma"])
        power = report["passive_post_pull_mean_power_mw"]
        for j in range(101):
            v = 3.399 * j / 100
            p = sum(
                1000 * v * (3.399 - v) / r["low_ohm"]
                for r in report["signals"].values()
            )
            self.assertLessEqual(p, power + 1e-12)
            if j == 50:
                self.assertAlmostEqual(p, power)
        nets["clock"].append("EXTRA.1")
        with self.assertRaisesRegex(ValueError, "OD"):
            passive_bus(test, ports)


if __name__ == "__main__":
    cli = ArgumentParser(add_help=False)
    cli.add_argument("--source", type=Path)
    args, other = cli.parse_known_args()
    if args.source:
        data = json.loads(args.source.read_bytes())
        assert study(data)["qualified"] is False
        print(json.dumps(dict(board=data["key"], rejected=challenges(data))))
    unittest.main(argv=["test_m20_pair_055", *other])
