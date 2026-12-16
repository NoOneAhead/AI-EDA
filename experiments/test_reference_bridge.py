"""Isolated geometry fixture. No board search, CAM, thermal or field solver."""

import unittest
from copy import deepcopy
from reference_bridge import manufacturing, bus
from link_optimize_042 import inventory


def exercise(y=5000, via=False):
    b0 = dict(
        size=[10000, 10000],
        copper=[35] * 4,
        dielectric=[93, 230, 93],
        line=188,
        gap=150,
        ground="G",
        planes={"2": "G", "3": "G"},
        coupled=[dict(nets=["P", "N"])],
        probes=[],
        locked=[],
        rules={}, parts=[],
    )
    path = dict(net="G", terminals=["A", "B"], vias=1)
    b = dict(
        b0,
        rules=dict(
            width_um={"G": 188},
            power=dict(paths=[path], neck_max_um=0, spread_max_um=1600),
        ),
    )
    pos = [[1100, y], [6000, y]]
    r0 = [
        dict(
            net="G", lines=[], vias=[dict(first=1, last=4, land=740, at=k) for k in pos]
        ),
        dict(net="P", lines=[[[3000, 1000], [4000, 1000], 4]], vias=[]),
        dict(net="N", lines=[[[3000, 1500], [4000, 1500], 4]], vias=[]),
    ]
    if via:
        r0[2]["vias"].append(dict(first=1, last=4, land=740, at=[4000, 1500]))
    r = deepcopy(r0)
    r[0].update(lines=[[*pos, 4]], width_um={"0": 1600})
    old = bus.canonical(r0)
    balanced = dict(fill=[0.2, 0.2], board_pp=0, denser_pct=0, lighter_pct=0,
                    mean_pct=0, all_within_15=True)
    report = dict(
        changed=True,
        status="candidate_requires_cold_audit",
        net="G",
        width_um=1600,
        board="new",
        layer=4,
        before_sha256=old,
        after_sha256=bus.canonical(r),
        bridges=[dict(anchors=["G:via0", "G:via1"], points=pos, length_um=4900)],
        before=dict(fill=[0.2, 0.1], board_pp=10, denser_pct=50, lighter_pct=100,
                    mean_pct=200/3, all_within_15=False),
        after=balanced, added_area_mm2=10,
        search=[dict(after=deepcopy(balanced), bridges=1)],
        sensitivity=dict(fine=deepcopy(balanced)),
    )
    src = dict(
        board=b,
        electrical=dict(topology="bus_ldo_io"),
        result=dict(routes=r, key="new"),
        before_surface=dict(board=b0, key="old", routes=r0),
        outer_fill=dict(after_sha256=old),
        ground_bridge=report,
        usb_repair=dict(history=[dict(before_surface_key="old")]),
        link=dict(corners=[dict(dielectric_scale=1.04)]),
    )

    policy = dict(etch=1)
    key = bus.canonical([b0, policy, []])
    src["before_surface"]["key"] = src["usb_repair"]["history"][0]["before_surface_key"] = key
    def run(pins=None, scale=1.04, corrupt=False, **ledger):
        # Re-sign after-side modifications. They must still replay from the original graph.
        report["after_sha256"] = bus.canonical(r)
        report.update(ledger)
        src["result"]["link"] = dict(board_key="new",routes_sha256=report["after_sha256"])
        src["usb_repair"]["screens"] = [
            dict(orientation=label,selected=dict(key=label),audit=dict(link=dict(
                board_key=label,routes_sha256=report["after_sha256"],conditions=src["link"])))
            for label in ("primary","reverse")]
        if corrupt:
            src["usb_repair"]["screens"][-1]["audit"]["link"]["conditions"] = {}
        d = dict(board=b, routes=r, schematic=dict(nets={"G": ["A", "B"]}), link=src["link"])
        return manufacturing(src, d, dict(added=[], routes=r), policy, pins or [],
                             [dict(dielectric_scale=scale)])

    return run, r


class TestBridge(unittest.TestCase):
    def test_coverage(self):
        for fault in (dict(search=[]), dict(added_area_mm2=-1), dict(sensitivity={}),
                      dict(after=dict(fill=[0, 0]))):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                exercise()[0](**fault)
        exercise()[0](sensitivity=dict(status="unknown", reason="unavailable perturbation"))

    def test_probe_verification(self):
        from usb_mixed import stock_verification

        d = dict(key="final", link={}, routes=[])
        link = dict(board_key=d["key"], conditions=d["link"], ok=True, routes_sha256=bus.canonical(d["routes"]))
        src = dict(usb_repair=dict(screens=[dict(orientation="primary", audit=dict(link=link))]))
        verification = dict(ok=True, open=[], link=link)
        c = dict(key=d["key"], link=d["link"], fixture=dict(position_um=60), budget=120000,
                 search_reserve_um=80, verification=verification)
        policy = dict(registration=20)
        stock_verification(d, src, c, policy)
        for fault in (dict(budget=120001), dict(search_reserve_um=-1), dict(verification=None),
                      dict(verification=dict(verification, ok=False, open=["unrouted"])),
                      dict(verification=dict(verification, link=dict(link, routes_sha256="stale")))):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                stock_verification(d, src, c | fault, policy)

    def test_roundtrip(self):
        run, _ = exercise()
        self.assertEqual(run()["guard_um"], 776)

    def test_forged(self):
        for change in ("wrong_layer", "return_via", "leg", "index", "width", "rail"):
            run, r = exercise()
            if change == "wrong_layer":
                r[0]["lines"][0][2] = 1
            elif change == "return_via":
                r[0]["vias"][0]["at"] = [1101, 5000]
            elif change == "leg":
                r[0]["lines"].append([[4000, 5000], [4000, 5700], 4])
            elif change == "index":
                r[0]["width_um"] = {"1": 1600}
            elif change == "width":
                r[0]["width_um"] = {"0": 1000}
            else:
                r[1]["lines"][0][0][1] += 1
            with self.subTest(change=change), self.assertRaises(ValueError):
                run()

    def test_corridor(self):
        for via, radius in ((False,94), (True,370)):
            edge = 1500 + radius + 800 + 776
            with self.subTest(via=via):
                self.assertEqual(exercise(edge,via)[0]()["guard_margin_um"], 0)
                with self.assertRaisesRegex(ValueError, "corridor"):
                    exercise(edge-1,via)[0]()

    def test_binding(self):
        run, _ = exercise()
        with self.assertRaisesRegex(ValueError, "board key"):
            run(pins=[dict(id="renamed")])
        with self.assertRaisesRegex(ValueError, "corners"):
            run(scale=1.0)
        with self.assertRaisesRegex(ValueError, "corners"):
            run(corrupt=True)

    def test_mixed_width(self):
        b = dict(parts=[], copper=[35]*4, line=188, rules=dict(width_um={"G":200}),
                 coupled=[dict(nets=["P","N"])])
        r = dict(net="G", lines=[[[0,0],[1,0],4],[[1,0],[1,1],4]], width_um={"1":1600})
        self.assertEqual([row[3] for row in inventory(b,[r],{})], [100,800])


if __name__ == "__main__":
    unittest.main()
