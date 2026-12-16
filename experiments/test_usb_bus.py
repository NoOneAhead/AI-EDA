"""Small USB interface tests. Actual copper and thermal checks stay in the package audit."""
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import unittest

import usb_erc as erc
from usb_erc import rv, usb


def example(split=False):
    # Symbol terminals only, renamed to exercise ordinal assignment rather than ref names.
    lines = {
        "J": ("USB4216-03-A", "GND VBUS - CC1 DM DP DM DP - CC2 VBUS GND GND GND GND GND"),
        "H": ("TSM-103-01-L-SV", "GND TXD RXD"),
        "B": ("FT232RNL-REEL", "TXD - - VDD RXD - GND - - - - - - PWREN "
                              "DP DM VDD GND - VBUS GND - - - GND GND - -"),
        "D": ("TPD2E2U06DCKR", "DP DM GND"), "S": ("TPD1E10B06DYAR", "VBUS GND"),
        "RA": ("CRCW08055K10FKEA", "CC1 GND"), "RB": ("CRCW08055K10FKEA", "CC2 GND"),
        "RP": ("CRCW080510K0FKEA", "VDD PWREN"),
        "CA": ("C2012X7R1E475K125AB", "VBUS GND"),
        "CB": ("C0805C104K5RACTU", "VBUS GND"),
        "CC": ("C0805C104K5RACTU", "VDD GND"), "CD": ("C0805C104K5RACTU", "VDD GND"),
    }
    if split:
        lines.update(D=("TPD1E10B06DYAR","DP GND"), Z=("TPD1E10B06DYAR","DM GND"))
    bom, nets, nc = {}, defaultdict(list), []
    for ref, (mpn, values) in lines.items():
        bom[ref] = mpn
        for i, n in enumerate(values.split(), 1):
            (nc if n == "-" else nets[n]).append(f"{ref}.{i}")
    return dict(bom=bom, nets=dict(nets), nc=nc)


class BusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sha = sha256(rv.BOOK.read_bytes()).hexdigest()
        cls.book = json.loads(rv.BOOK.read_bytes())
        cls.q = example(cls.book["interfaces"]["usb_uart_ldo_io"].get("data_protection") == "data_esd_single")
        cls.ids = usb.wiring(cls.q, cls.book)
        cls.profile = cls.book["interfaces"][cls.ids["interface"]]

    def test_pin_and_mode(self):
        for a, b in [("B.4","B.20"), ("B.1","B.5"), ("B.26","B.19"),
                     ("B.14","B.13"), ("B.25","B.8"), ("B.16","B.15")]:
            q = deepcopy(self.q)
            for pins in [q["nc"], *q["nets"].values()]:
                pins[:] = [{a:b, b:a}.get(t,t) for t in pins]
            with self.subTest(a=a), self.assertRaises(ValueError):
                usb.wiring(q, self.book)
        for wrong in (dict(reset_mode="tied"), dict(analog_ground_pins=[26]), dict(sense_pin=8)):
            with self.assertRaises(ValueError):
                usb.bus_io(self.profile | wrong, self.book["parts"][self.profile["mpn"]])

    def test_per_pin(self):
        pins = usb.connected(self.q, self.book)
        counts = Counter(("B."+str(i), f) for i, f in usb.bypass_pairs(self.profile))
        near = [["CC.1","B.17",8300], ["CD.1","B.4",8300]]
        board = dict(rules=dict(near=near))
        erc.paired_cap(board,pins,counts,"CC.1",1e-7)
        erc.paired_cap(board,pins,counts,"CD.1",1e-7)
        self.assertEqual(+counts,Counter({("B.20",4.7e-6):1, ("B.20",1e-7):1}))
        with self.assertRaises(ValueError):
            erc.paired_cap(board,pins,counts,"CC.1",1e-7)
        near[0][1] = "B.20"
        with self.assertRaises(ValueError):
            erc.paired_cap(board,pins,counts,"CC.1",1e-7)

    def test_split(self):
        old = deepcopy(self.book)
        old["interfaces"][self.ids["interface"]].pop("data_protection",None)
        dual = usb.wiring(example(), old)
        self.assertEqual(usb.tvs_pins(dual), (("D.1","D.2"),("D.3","S.2")))
        with self.assertRaises(ValueError):
            usb.wiring(example(True), old)
        if "data_protection" not in self.profile:
            return
        self.assertEqual(usb.tvs_pins(self.ids), (("D.1","Z.1"),("D.2","Z.2","S.2")))
        with self.assertRaises(ValueError):
            usb.wiring(example(), self.book)
        for pin, net, dest in (("Z.1","DM","DP"),("Z.1","DM","VBUS"),("D.2","GND","VDD"),
                              ("S.1","VBUS","DM"),("Z.2","GND","DP")):
            q = deepcopy(self.q)
            q["nets"][net].remove(pin)
            q["nets"][dest].append(pin)
            with self.subTest(pin=pin,dest=dest), self.assertRaises(ValueError):
                usb.wiring(q,self.book)
        for where, key, v in (("api","io_pin",2),("api","ground_pin",1),
                              ("api","guide_mbps",480),("api","full_speed_guide_pf",21),
                              ("api","guide_source",""),("api","guide_locator",""),
                              ("api","engineering_basis",""),("api","source",""),
                              ("parameters","capacitance_test_v",5),("parameters","capacitance_test_hz",12e6),
                              ("parameters","line_typ_pf",20),("parameters","line_typ_pf",25),
                              ("parameters","line_typ_pf",1.5),("limits","line_max_pf",12)):
            bad = deepcopy(self.book)
            api = bad["interfaces"]["data_esd_single"]
            (api if where=="api" else bad["parts"][api["mpn"]][where])[key]=v
            with self.subTest(key=key), self.assertRaises(ValueError):
                usb.wiring(self.q,bad)

    def test_limits(self):
        spec = json.loads(Path("examples/acceptance/usb.json").read_bytes())
        common = json.loads(rv.PUBLIC.read_bytes())["common"]
        cp = rv.profile(self.q, self.ids, self.book)
        e = rv.electrical(self.book, cp, spec, common)
        self.assertEqual(e["current"]["normal_typ_ma"], 7)
        self.assertIsNone(e["current"]["active_max_ma"])
        self.assertEqual(erc.ratings(self.q,self.book,self.ids,e,spec)["status"], "UNKNOWN")
        raw = dict(connector="USB4216-03-A", bridge=self.profile["mpn"], max_ma=spec["max_ma"],
                   topology="bus_ldo_io", conditions=self.profile["engineering"], book_sha256=self.sha,
                   current_limit="unknown", baud=spec["baud"], normal_typ_ma=7, nominal_screen=True,
                   unknown=["active maximum"])
        inputs = cp, spec, e, self.profile, self.sha
        if "data_protection" in self.profile:
            self.assertEqual(e["esd"]["line_typ_pf"],12)
            self.assertEqual(e["esd"]["test_v"],2.5)
            self.assertEqual(e["esd"]["test_hz"],1000000)
            self.assertEqual(e["esd"]["rate_mbps"],12)
            self.assertEqual(e["esd"]["full_speed_guide_pf_exclusive"],20)
            self.assertEqual(e["esd"]["status"],"UNKNOWN")
            self.assertFalse(e["esd"]["loaded_signal_verified"])
            with self.assertRaises(ValueError):
                rv.electrical(self.book,cp | {"ports":cp["ports"] | {"data_esd_dm":"TPD2E2U06DCKR"}},spec,common)
            self.assertIsNone(e["esd"]["line_max_pf"])
            with self.assertRaises(ValueError):
                erc.current_evidence(raw, *inputs)
            raw["data_protection"] = self.profile["data_protection"]
        erc.current_evidence(raw, *inputs)
        for change in (dict(current_limit="pass"), dict(normal_typ_ma=90), dict(active_max_ma=7),
                       dict(bridge_and_pullup_typ_ma=7), dict(book_sha256="x"), dict(qualified=True)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                erc.current_evidence(raw | change, *inputs)


if __name__ == "__main__":
    unittest.main()
