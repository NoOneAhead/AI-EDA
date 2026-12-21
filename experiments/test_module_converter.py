"""Independent mutations of physical converter evidence in stored project files."""

from copy import deepcopy
from pathlib import Path
import unittest

import composition
from common_024 import read, sha


def controls(root):
    brief, design = [read(root / (stem + ".json")) for stem in ("request", "design")]
    composition.crosscheck(brief, design)
    sensor = next(row for row in brief["instances"] if row.get("module") == "sar_pair")
    mismatches = []

    def attempt(label, mutate):
        q, d = deepcopy(brief), deepcopy(design)
        adc = next(item for item in d["board"]["parts"] if item["id"] == "AU2")
        mutate(q, d, adc)
        try:
            composition.crosscheck(q, d)
        except AssertionError:
            mismatches.append(label)
        else:
            raise AssertionError(f"counterfeit accepted: {label}")

    def wrong_order(q, d, _):
        row = next(x for x in q["instances"] if x["id"] == sensor["id"])
        row.setdefault("params", {})["adc_choice"] = "unrequested"
        d["source"]["analog"]["adc_choice"] = "unrequested"

    attempt("declaration", wrong_order)
    attempt("winner", lambda q, d, a: d["selection"].update(candidates=[]))
    attempt("unrequested_adc", lambda q, d, a: d.update(adc_mpn="wrong"))
    attempt("bypass", lambda q, d, a: d["schematic"]["bom"].update(ACD2="wrong"))
    attempt("adc_bom", lambda q, d, a: d["schematic"]["bom"].update(AU2="wrong"))
    attempt("adc_placed", lambda q, d, a: a.update(mpn="wrong"))
    attempt("outline", lambda q, d, a: a["package"].update(kind="foreign"))
    attempt("land", lambda q, d, a: a["package"]["lands"]["1"].update(size=[1, 2]))
    attempt("origin", lambda q, d, a: a["package"]["sites"][0][3].reverse())
    attempt("function", lambda q, d, a: a["package"]["sites"][1].__setitem__(1, "wrong"))
    attempt("short", lambda q, d, a: a["bind"].update({"1": "GND"}))
    attempt("nc", lambda q, d, a: d["schematic"]["nc"].append("AU2.1"))
    attempt("clock", lambda q, d, a: d["port"].update(hz=1234))
    attempt("sample", lambda q, d, a: d["analog"]["spi"].update(capture_edge="wrong"))
    attempt("hold", lambda q, d, a: d["spi_screen"].update(min_hold_before_pcb_ns=0))
    attempt("setup", lambda q, d, a: d["spi_screen"].update(min_setup_before_pcb_ns=0))
    attempt("low", lambda q, d, a: d["spi_screen"]["logic_margin_v"].update(out_low=99))
    attempt("gap", lambda q, d, a: d["spi_screen"].update(inter_frame_spare_ns=0))
    attempt("edge", lambda q, d, a: d["spi_screen"].update(receiver_test_edge_ns=100))
    if design["pin_map"]["mandatory_nc"]:
        attempt("omitted_nc", lambda q, d, a: d["schematic"]["nc"].remove(
            "AU2." + str(d["pin_map"]["mandatory_nc"][0])))
    return mismatches


def selection(root, call):
    """Compare a bounded MCP read to the full independently downloaded revision."""
    index = read(root / "receipt.json")
    design = read(root / "design.json")
    q = call["params"]["arguments"]["query"]
    view = call["result"]
    assert q["op"] in ("review_read", "project_read")
    assert q["revision"] == view["revision"] == index["revision"]
    assert q["receipt_sha256"] == view["receipt_sha256"] == sha(root / "receipt.json")
    assert view["status"] == "selection" and view["independent_review"] == "UNKNOWN"
    assert view["written"] is view["production"] is view["qualified"] is view["measured"] is False
    assert view["board"] == index["board"] == design["key"]
    parts = {x["id"]: x for x in design["board"]["parts"]}
    nets = design["schematic"]["nets"]
    runs = {r["net"]: r for r in design["routes"]}
    for key in ("parts", "nets", "files"):
        assert set(view.get(key, {})) == set(q["select"].get(key, []))
    for ref, item in view.get("parts", {}).items():
        part = parts[ref]
        assert item["mpn"] == part["mpn"] == design["schematic"]["bom"][ref]
        assert item["package"] == part["package"]["kind"]
        assert item["at_um"] == part["at"] and item["rot"] == part["rot"] and item["bottom"] == part["bottom"]
        assert item["bind"] == dict(sorted(part["bind"].items())[:16])
        assert item["omitted"] == len(part["bind"]) - len(item["bind"])
        missing = [x[len(ref) + 1:] for x in design["schematic"]["nc"] if x.startswith(ref + ".")]
        assert item["nc"] == missing[:16] and item.get("nc_omitted", 0) == max(len(missing) - 16, 0)
    for name, item in view.get("nets", {}).items():
        terms = nets[name]
        assert item["terminals"] == terms[:16] and item["omitted"] == max(0, len(terms) - 16)
        if name in runs:
            assert item["segments"] == len(runs[name]["lines"])
            assert item["vias"] == len(runs[name]["vias"])
    for file, digest in view.get("files", {}).items():
        assert digest == index["entries"][file] == sha(root / file)
    summary = view["summary"]
    assert summary["size_um"] == design["board"]["size"] and summary["copper_um"] == design["board"]["copper"]
    assert summary["parts"] == len(parts) and summary["nets"] == len(nets)
    assert summary["terminals"] == sum(len(x) for x in nets.values()) + len(design["schematic"]["nc"])
    assert summary["pages"] == index["projection"]["pages"] and summary["open"] == len(design["open"])
    assert summary["sheet_held"] == index["projection"]["held"]
    assert summary["cam_files"] == len(list((root / "cam").iterdir()))
    return len(view.get("parts", {})), len(view.get("nets", {})), len(view.get("files", {}))


class ConverterTest(unittest.TestCase):
    def test_readback(self):
        root = Path("output/composition-modules/dual-mcp")
        self.assertEqual(len(controls(root / "fitCan/package")), 19)
        root = root.parent / "converter-choice"
        self.assertEqual(len(controls(root / "explicitTI/package")), 19)
        self.assertEqual(len(controls(root / "explicitAD/package")), 20)

    def test_selection_matches_download(self):
        root = Path("output/composition-modules/converter-choice")
        packages = read(root / "packages.json")
        available = {v["receipt_sha256"]: root / v["path"] for v in packages.values() if "path" in v}
        checked = 0
        for log in (root / "calls").glob("*.json"):
            for call in read(log):
                result = call.get("result")
                if isinstance(result, dict) and result.get("status") == "selection":
                    path = available.get(result["receipt_sha256"])
                    if path is None:
                        path = root.parent / "dual-mcp/fitCan/package"
                    selection(path, call)
                    checked += 1
        self.assertEqual(checked, 8)

    def test_preserved_failure_and_repair(self):
        root = Path("output/composition-modules/converter-choice")
        before = root / "missing-index/package"
        after = root / "explicitAD/package"
        a, b = [read(p / "receipt.json") for p in (before, after)]
        self.assertEqual(a["execution"], b["execution"])
        self.assertEqual(a["board"], b["board"])
        diffs = {f for f, h in a["entries"].items() if h != b["entries"][f]}
        self.assertEqual(diffs, {"design.json", "source.json"})
        for k in diffs:
            left, right = [read(p / k) for p in (before, after)]
            for record in [left, right]:
                for bag in [record["selection"], *(v["selection"] for v in record["port"]["search"])]:
                    for key in ("version", "index_sha256"):
                        bag["knowledge"].pop(key, None)
            self.assertEqual(left, right)


if __name__ == "__main__":
    unittest.main()
