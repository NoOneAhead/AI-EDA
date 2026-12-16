"""In-memory adversarial checks using an already read design and its verified physical map."""
from copy import deepcopy
import json
import unittest

import port_fit


def controls(d, p, root="."):
    base = port_fit.review(d, p, root)
    ref, record = next(iter(base["jumpers"].items()))
    a = record["accessory"]
    n = len(base["jumpers"])
    result = {}

    def bad(name, code, change):
        x, y = deepcopy((d, p))
        change(x, y)
        try:
            port_fit.review(x, y, root)
        except ValueError as error:
            if not str(error).startswith(code):
                raise
            result[name] = str(error)[:96]
        else:
            raise AssertionError("undetected " + name)

    def header(x, y):
        key = ref+".1"
        rows = y["headers"][ref]
        rows[key] = y["pads"][key][1]  # toe substituted for mating post

    def reverse(x, y):
        # Reassign both nets *and* both physical bindings: an internally consistent
        # polarity swap must still fail the independent termination graph.
        part = next(r for r in x["board"]["parts"] if r["id"] == ref)
        bind = part["bind"]
        for pin, other in (("1", "2"),("2", "1")):
            row = x["schematic"]["nets"][bind[pin]]
            row[row.index(ref+"."+pin)] = ref+"."+other
            key = ref+"."+pin
            y["pads"][key] = (*y["pads"][key][:-1], bind[other])
        bind["1"], bind["2"] = bind["2"], bind["1"]

    bad("toe_as_post", "E_SHUNT_POST", header)
    bad("reversed_leg", "E_TERMINATION_PATH", reverse)
    for tag, part, count in (("extra_cap",a,n+1),("wrong_accessory",record["header"],n),
                             ("bool_count",a,True)):
        bad(tag, "E_SHUNT_DECLARATION", lambda x,y:
            x["schematic"].update(accessory=part,accessory_count=count))
    if p.get("mixed_leads"):
        owner, group = next(iter(p["mixed_leads"].items()))
        key = next(iter(group["holes_um"]))
        bad("omitted_mixed", "E_MIXED_GROUPS", lambda x,y: y["mixed_leads"].pop(owner))
        bad("wrong_tool", "E_PORT_CARD", lambda x,y:
            y["mixed_leads"][owner]["holes_um"][key].__setitem__(0, group["holes_um"][key][0]+1))
        bad("missing_mount", "E_PORT_ANCHOR", lambda x,y: y["mounts"].clear())
        bad("claimed_contact_fit", "E_PORT_SOURCE", lambda x,y:
            y["mixed_leads"][owner].update(fit_verified=True))
    q = dict(d["schematic"])
    for k in ("accessory", "accessory_count"):
        q.pop(k, None)
    gap = port_fit.review(dict(d,schematic=q),p,root)
    if gap["declared"] or "MISSING_SHUNT_DECLARATION" not in gap["gaps"]:
        raise AssertionError("missing declaration credited")
    result["no_declaration"] = "MISSING_SHUNT_DECLARATION"
    return result


class Insertion(unittest.TestCase):
    """Geometry coupons only. No product identifiers, deck or assembly verdict."""

    def setUp(self):
        def fixture(key, model):
            raw = json.dumps(model,sort_keys=True).encode()
            return dict(source="unit fixture", source_sha256=port_fit.rb.sha(raw),
                        locator="generated", board_um=[950,1050], **{key:model})

        self.sites = {"a":("PTH:840:800:20",800), "NPTH:1":("NPTH:1200",1200)}
        self.device = fixture("rigid_contacts", {
            k:dict(bore_um=[v-50,v+50],envelope_um=v-100,radial_um=10)
            for k,(_,v) in self.sites.items()})
        self.works = fixture("assembly_holes", {
            method:dict(finished_um=[v-40,v+40],assembly_radial_um=15)
            for method,v in self.sites.values()})

    def solve(self):
        return port_fit.insertion(self.sites,1000,self.device,self.works)

    def test_minimum(self):
        case = self.solve()
        self.assertEqual(case["status"],"PASS")
        self.assertEqual({k:v["residual_diameter_um"] for k,v in case["sites"].items()},
                         {"a":10,"NPTH:1":10})
        self.works["assembly_holes"]["NPTH:1200"]["assembly_radial_um"] += 5
        self.assertEqual(self.solve()["status"],"UNKNOWN")

    def test_missing(self):
        del self.device["rigid_contacts"]["NPTH:1"]
        self.assertEqual(self.solve()["requires"],["NPTH:1.contact"])
        self.device = None
        self.assertEqual(self.solve()["status"],"UNKNOWN")
        self.works = None
        self.assertEqual(self.solve()["requires"],["rigid_contacts","assembly_holes"])

    def test_no_mix(self):
        self.works["assembly_holes"]["NPTH:800"] = self.works["assembly_holes"].pop("PTH:840:800:20")
        self.assertEqual(self.solve()["requires"],["a.hole"])

    def test_rated_vs_uncertain(self):
        self.device["rigid_contacts"]["a"]["bore_um"] = [770,850]
        self.assertEqual(self.solve()["requires"],["a.bore.tolerance"])
        self.device["rigid_contacts"]["a"]["bore_um"] = [820,850]
        self.assertEqual(self.solve()["status"],"FAIL")
        self.assertEqual(self.solve()["failures"],["a.bore"])
        self.device["board_um"] = [1100,1200]
        self.assertIn("thickness", self.solve()["failures"])

    def test_reject_claims(self):
        for field, value, error in (("fit_verified",True,"SCHEMA"),
                                    ("source_sha256","","SOURCE"),
                                    ("board_um",[True,1200],"INTERVAL")):
            with self.assertRaisesRegex(ValueError,"E_FIT_"+error):
                port_fit.insertion(self.sites,1000,self.device | {field:value},self.works)
        self.device["rigid_contacts"]["a"]["radial_um"] = False
        with self.assertRaisesRegex(ValueError,"E_FIT_CONTACT"):
            self.solve()


if __name__ == "__main__":
    import unittest
    unittest.main()
