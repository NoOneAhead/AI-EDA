"""Check bore and drill tolerances independently of the board generator."""
import copy
import math
import unittest

from process_window_052 import project_drill
from mcu_factory_053 import envelope, STANDARD


class DrillWindow(unittest.TestCase):
    def setUp(self):
        self.base = {"through_um":[390,350,650]}
        r=(740-390-75)/2-math.hypot(50,50)-50-15
        self.trace = {"from_um":[390,350,650], "through_um":[390,350,740],
            "edge_loss_um":15, "position_axis_um":50,"tool_plus_um":75,
            "finished_plus_um":76,"ring_um":50,"minimum_um":737,
            "margin_um":r,"before_margin_um":r-45}

    def test_immutable_stack(self):
        self.assertEqual(project_drill(self.base,{}), self.base["through_um"])
        self.assertEqual(project_drill(self.base,{"drill_design":self.trace}),[390,350,740])
        self.assertEqual(self.base["through_um"],[390,350,650])

    def test_drill_provenance(self):
        for k,v in self.trace.items():
            with self.subTest(edit=k):
                d=copy.deepcopy(self.trace)
                if isinstance(v,list):
                    d[k][2]+=1
                else:
                    d[k]+=1
                with self.assertRaises(ValueError):
                    project_drill(self.base,{"drill_design":d})

    def test_only_vias(self):
        for land in (650,710,740):
            rows=[dict(hole=dict(finished=350,tool=390,land=land,plate=20,at=[0,0],drill="through"),
                annulus_um=(land-390)/2,finish="tented_both_sides")]
            for edge in (0,15):
                a=envelope(rows,250,50,650,8,**dict(STANDARD,pad_loss_per_edge_um=edge))
                self.assertEqual(a["header_insertion"],"NO_PTH_COMPONENTS")
                self.assertEqual(a["ring_and_bore_model"]=="WITHIN",land>=710+2*edge)
                self.assertAlmostEqual(a["limits"]["tool_margin_um"],(land-465)/2-50*math.sqrt(2)-50-edge)


if __name__=="__main__":
    unittest.main()
