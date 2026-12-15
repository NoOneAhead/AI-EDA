"""Conditional support functions for the independent sheet bracket. No promotion."""

from mcu_supply_f0 import PAIRS
from itertools import combinations
import numpy as np


def channels(d):
    m = d["mux"]["controller"]
    reg = d["supply_audit"]["regulator_id"]

    def p(i):
        return m + "." + str(i)

    for label, i in [("VDD_1", 24), ("VDD_2", 48)]:
        yield "VDDA_minus_" + label, {"VCC": (p(9), p(i))}
    yield "VDD_1_minus_VDD_2", {"VCC": (p(24), p(48))}
    for i, j in combinations([8, 23, 35, 47], 2):
        yield f"ground_{i}_{j}", {"GND": (p(i), p(j))}
    for key, (i, j) in PAIRS.items():
        yield "local_" + key, {"VCC": (p(i), reg + ".5"), "GND": (reg + ".2", p(j))}


def pair(ids, a, b):
    x = np.zeros(len(ids))
    x[ids.index(a)] += 1
    x[ids.index(b)] -= 1
    return x[1:]
