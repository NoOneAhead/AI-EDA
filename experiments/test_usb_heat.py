"""Exercise one real held USB package. No CLI or solver invocation."""

from copy import deepcopy
from pathlib import Path
import unittest

from common_024 import read
from usb_erc import stock_thermal
from peer_controls_061 import reopen_plan


def exercise(pkg, root):
    index, src, d, rev = [read(pkg / f"{k}.json") for k in ("receipt", "source", "design", "review")]
    book = read(root / "library/usb_parts/parts.json")
    from usb_panel import augment
    augment(book, d, src, root)
    common = read(root / "examples/acceptance/public.json")["common"]
    tc = unittest.TestCase()
    proof = stock_thermal(index, src, d, rev, common, book)
    tc.assertEqual(proof["status"], "FAIL")
    tc.assertEqual(proof["failed"], ["budget_stress_k"])
    tc.assertTrue(proof["requires"])
    tc.assertEqual(proof["margins"]["budget_stress_k"],
                   common["max_temperature_rise_c"] - index["power"]["max_rise_k"])
    for tag, item, expected in reopen_plan(pkg, index):
        tc.assertTrue(expected["held"])
        if tag in ("solution", "result"):
            tc.assertEqual(item["fixture"], d["fixture"])
            tc.assertEqual(item["link"], d["link"])
    args = [index, src, d, rev]
    case = (1, "physical", "cases", 1)
    changes = [
        ("positive_review", (3, "power", "ok"), True),
        ("lost_hold", (0, "engineering_hold", "holds"), ["upstream"]),
        ("unreported_hold", (2, "physical", "all_screens_met"), True),
        ("no_stress", (1, "physical", "cases"), src["physical"]["cases"][:1]),
        ("stale_design", (2, "physical", "cases", 1, "conditions", "max_rise_c"), 100),
        ("stale_repeat", (3, "power", "cases", 1, "status"), "screened"),
        ("false_screen", (1, "usb_repair", "status"), "conditional_screen"),
        ("lost_limit", (1, "usb_repair", "thermal"), {"status":"not_needed"}),
        ("failure_not_declared", case + ("screened",), True),
        ("unconverged", case + ("audit", "converged"), False),
        ("not_run", case + ("audit", "iterations"), 0),
        ("wrong_status", case + ("audit", "status"), "screened"),
        ("integer_flag", case + ("audit", "ok"), 0),
        ("wrong_case_temperature", case + ("audit", "thermal_margin_k"), 0),
        ("not_thermal_only", case + ("audit", "terminals", 0, "drop_margin_mv"), -1),
        ("lost_ground", case + ("audit", "terminals", 0, "return_mv"), 0),
        ("lost_copper", case + ("audit", "copper_w"), 0),
        ("lost_injection", case + ("power_balance",), []),
        ("unbalanced", case + ("audit", "balance_w"), .001),
        ("relabelled_field", case + ("audit", "mesh_qualified"), True),
    ]
    for label, path, value in changes:
        edited = args.copy()
        row = edited[path[0]] = deepcopy(args[path[0]])
        for k in path[1:-1]:
            row = row[k]
        row[path[-1]] = value
        with tc.assertRaises(ValueError, msg=label):
            stock_thermal(*edited, common, book)
    # Tamper with both stored thresholds, the design and the signed margin.
    # Even internally consistent cases cannot change the external requirement.
    s, board = deepcopy(src), deepcopy(d)
    budget = s["physical"]["cases"][1]
    new_limit = common["max_temperature_rise_c"] / 2
    budget["conditions"]["max_rise_c"] = new_limit
    board["physical"]["cases"][1]["conditions"]["max_rise_c"] = new_limit
    budget["audit"]["thermal_margin_k"] = new_limit - budget["audit"]["max_rise_k"]
    with tc.assertRaises(ValueError):
        stock_thermal(index, s, board, rev, common, book)
    return [c[0] for c in changes] + ["rewritten_limit"]
