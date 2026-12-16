"""Independent checks of the F103 supply candidate and reciprocal copper evidence.

The port solve here uses source-to-sink primal currents and arbitrary partial
loads. The input matrices come from the engine, not an independent mesh.
"""

import argparse
from copy import deepcopy
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import subprocess
from threading import current_thread

for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[var] = "1"


def require(condition, why):
    if not condition:
        raise ValueError(why)


def same(a, b, what):
    require(math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-10), what)


def read(path):
    return json.loads(path.read_bytes())


def check(d):
    """Independent expected static corners. Retain the original 80 mA condition."""
    s = d["schematic"]
    p = d["supply_audit"]
    require(
        not p["qualified"] and p["preferred_ratings"] and p["holds"], "qualification"
    )
    require(p["part"] == "TPS7A2033PDBVR" == s["bom"]["U1"], "regulator")
    require(s["bom"]["U2"] == "STM32F103C8T6", "controller")
    parts = {i["id"]: i for i in d["board"]["parts"]}
    require(len(parts) == len(d["board"]["parts"]), "duplicate devices")
    require({k: v["mpn"] for k, v in parts.items()} == s["bom"], "physical BOM")
    net = {t: k for k, pins in s["nets"].items() for t in pins}
    require(len(net) == sum(map(len, s["nets"].values())), "duplicate terminals")
    require(
        net
        == {
            i + "." + k: n for i, part in parts.items() for k, n in part["bind"].items()
        },
        "schematic binding",
    )
    require(
        parts["U1"]["bind"] == {"1": "VIN", "2": "GND", "3": "VIN", "5": "VCC"}
        and "U1.4" in s["nc"],
        "DBV pin map",
    )
    pkg = parts["U1"]["package"]
    require(pkg["kind"] == "DBV0005A" and pkg["court"] >= 400, "DBV envelope")
    expected = [(-1300, 950), (-1300, 0), (-1300, -950), (1300, -950), (1300, 950)]
    for k, point in enumerate(expected, 1):
        pin = pkg["sites"][k - 1]
        land = pkg["lands"][pin[4]]
        require(
            pin[0] == str(k)
            and tuple(pin[3]) == point
            and land["size"] == land["paste"] == [1100, 600],
            "DBV land",
        )
    linked = {a: b for a, b, *_ in d["bypass"]}
    bulk = "C2012X7R1E475K125AB"
    for name, mpn, end in [
        ("C1", bulk, "U1.1"),
        ("C2", bulk, "U1.5"),
        ("C9", bulk, "U2.48"),
        ("C6", "C1005X7R1H103K050BB", "U2.9"),
        ("C8", "C2012X7R1E105K125AB", "U2.9"),
    ]:
        require(
            s["bom"][name] == mpn
            and linked[name + ".1"] == end
            and net[name + ".1"] == net[end]
            and net[name + ".2"] == "GND",
            "bypass " + name,
        )
    require(["C6.2", "U2.8", 3000] in d["board"]["rules"]["near"], "analog return")
    preload = p["preload"]["id"]
    require(
        s["bom"][preload] == "CRCW08052K20FKEA"
        and net[preload + ".1"] == "VCC"
        and net[preload + ".2"] == "GND",
        "preload",
    )
    dual = p.get("split")
    if dual:
        require(
            dual["reg"] == "U3"
            and dual["preload"] == "R8"
            and dual["port"] == ["J1.3", "J1.4"],
            "external controls",
        )
        require(
            s["bom"]["U3"] == s["bom"]["U1"] and parts["U3"]["package"] == pkg,
            "second regulator",
        )
        require(
            parts["U3"]["bind"] == {"1": "VIN", "2": "GND", "3": "VIN", "5": "VEXT"}
            and "U3.4" in s["nc"]
            and net["J1.3"] == "VEXT"
            and net["J1.4"] == "GND",
            "split pair",
        )
        require(set(s["nets"]["VEXT"]) == {"U3.5", "C14.1", "R8.1", "J1.3"}, "island")
        require(
            s["bom"]["R8"] == s["bom"][preload] and net["R8.2"] == "GND",
            "second preload",
        )
        for name, end in [("C13", "U3.1"), ("C14", "U3.5")]:
            require(
                s["bom"][name] == bulk
                and linked[name + ".1"] == end
                and net[name + ".1"] == net[end]
                and net[name + ".2"] == "GND",
                "external capacitor",
            )
    selected = s["bom"]["R4"]
    ohm = {"CRCW08052K20FKEA": 2200, "CRCW08051K80FKEA": 1800}[selected]
    if ohm == 1800:
        require(
            p["pull_override"]["ohm"] == ohm
            and set(p["pull_override"]["ids"]) == {"R4", "R5"},
            "pull evidence",
        )
    require(
        selected == s["bom"]["R5"] and s["bom"]["R6"] == "CRCW08051K80FKEA",
        "auxiliary resistor",
    )
    keys = p.get("contacts")
    require(
        s["bom"]["R1"]
        == s["bom"]["R3"]
        == ("CRCW08052K20FKEA" if keys else "CRCW080510K0FKEA"),
        "boot/reset",
    )
    require(s["bom"]["R2"] == "CRCW080510K0FKEA", "boot1")
    require(
        p["characterized_hclk_for_bus_mhz"] == []
        and p["checks"]["actual_active_upper_ma"] is None
        and p["checks"]["full_rating_accuracy"] is None,
        "unjustified guarantee",
    )
    upper, lower = 3.399, 3.201
    low = 0.99 * (1 - 55e-4)
    high = 1.01 * (1 + 55e-4)
    min_ma = lower * 1e3 / (2200 * high)
    add = upper * 1e3 / (2200 * low)
    pull_ma = upper * 1e3 / (ohm * low)
    pulls = 2 * pull_ma + upper * 1e3 / (1800 * low)
    switches = 2 * upper * 1e3 / (10000 * low)
    if keys:
        require(
            len(keys["legs"]) == 2
            and not keys["qualified"]
            and keys["resistive_screen"],
            "contact status",
        )
        for i, (ctrl, common, bias, end) in enumerate(
            (("NRST", "S1.2", "R3", "R3.1"), ("BOOT0", "S2.1", "R1", "R1.2"))
        ):
            sw, series = "S" + str(i + 1), "R" + str(i + 9)
            term = sw + "." + str(i + 1)
            require(
                s["bom"][series] == "CRCW0805330RFKEA" and s["bom"][sw] == "B3U-1000P",
                "series order",
            )
            require(
                set(s["nets"][ctrl + "_SW"]) == {term, series + ".1"}
                and net[series + ".2"] == ctrl,
                "series leg",
            )
            require(
                net[end] == ("VCC", "GND")[i] and net[common] == ("GND", "VCC")[i],
                "common rail",
            )
            require(
                net[bias + "." + str(2 - i)] == ctrl
                and net["U2." + str((7, 44)[i])] == ctrl,
                "pin relation",
            )
            require(
                keys["legs"][i]
                == dict(
                    net=ctrl,
                    switch=sw,
                    contact=term,
                    common=common,
                    leg=ctrl + "_SW",
                    series=series,
                    bias=bias,
                    rail_pin=end,
                ),
                "contact audit",
            )
        require(net["C10.1"] == "NRST" and net["C10.2"] == "GND", "reset capacitor")
        limit = upper + 0.05
        peak = limit * 1e3 / (330 * low)
        worst = 330 * high + 1.1
        via = 1 / (1 / (2200 * low) + 1 / 30000)
        reset_high = 0.05 + upper * worst / (worst + via) + 1e-6 * worst
        boot_low = (lower - 0.05) * (2200 * low) / (2200 * low + worst) - 1e-6 * worst
        if "boot_reference" in keys:
            reference = keys["boot_reference"]
            require(reference["model"] == "translated_ends", "boot reference model")
            same(reference["previous_high_v"], boot_low, "prior BOOT0 model")
            correction = -0.05 * worst / (2200 * low + worst)
            same(reference["correction_mv"], correction * 1000, "BOOT0 reference shift")
            same(reference["idle_min_v"], -0.05 - 1e-6 * 2200 * high, "BOOT0 floor")
            boot_low += correction
        minimum = 1e3 * ((lower - 0.05) / (2200 * high + worst) - 1e-6)
        require(
            peak < 50
            and minimum > 1
            and reset_high < 0.8
            and boot_low > 1.3 + 0.41 * (upper - 2),
            "DC envelope",
        )
        for k, value in [
            ("initial_ma", peak),
            ("series_peak_mw", peak * limit),
            ("nominal_cap_energy_uj", 0.05 * limit**2),
            ("min_closed_ma", minimum),
            ("reset_low_v", reset_high),
            ("boot_high_v", boot_low),
        ]:
            same(keys[k], value, k)
        bias = limit * 1e3 / (2200 * low)
        switches = 2 * bias + limit / 30 + 0.002
        same(keys["capacity_ma"], switches, "contact pressure")
        held = p["cases"][4]
        require(
            len(p["cases"]) == 5 and held["id"] == "held_pressure", "closure identity"
        )
        c = held["conditions"]
        same(held["local_ma"], 10 + pulls + add + switches, "closed input")
        same(
            c["loads"][0]["amps"], (held["local_ma"] + 2.00025) * 0.001, "input stress"
        )
        edges = {
            ("R3.1", "S1.2"): bias + 0.001,
            ("U2.48", "S1.2"): limit / 30,
            ("S2.1", "R1.2"): bias + 0.001,
        }
        for row in c["loads"][-3:]:
            require(row["source"] == ["U1.5", "U1.2"], "closure polarity")
            same(row["amps"] * 1000, edges.pop(tuple(row["sink"])), "closed pair")
        same(
            sum(c["watts"].values())
            - sum(p["cases"][1]["conditions"]["watts"].values()),
            (limit + 5.25 - 3.2505) * switches * 0.001,
            "switch heat",
        )
    maximum = 150 + 80 + pulls + add * (2 if dual else 1) + switches
    for k, value in [("min_ma", min_ma), ("max_ma", add), ("max_mw", upper * add)]:
        same(p["preload"][k], value, k)
    same(p["current"]["absolute_hull_plus_external_ma"], maximum, "current screen")
    same(p["current"]["remaining_to_rated_ma"], 300 - maximum, "current margin")
    same(p["checks"]["output_budget_before_copper_v"], 0.0495, "copper allowance")
    caps = p["capacitors"]
    require(
        caps["st_nominal"]
        and caps["effective_actual_uf"] is None
        and caps["esr_actual_mohm"] is None,
        "capacitor evidence",
    )
    same(caps["total_rail_uf"], 10.81, "VCC nominal total")
    same(
        caps["required_retention_fraction"], 0.47 / (4.7 * 0.9 * 0.85), "DC bias limit"
    )
    require(
        p["regulation"]["limits"]["tolerance_input_v"] == [3.6, 6]
        and p["regulation"]["limits"]["tolerance_load_ma"] == [1, 300],
        "LDO scope",
    )
    iq_ma = 2.00025
    points = []
    for item, (label, core, vin) in zip(
        [*p["cases"][:4], p["case_envelope"]],
        [
            ("declared_low", 10, 4.75),
            ("declared_high", 10, 5.25),
            ("flash_48_stress", 36.1, 5.25),
            ("flash_72_stress", 50, 5.25),
            ("absolute_stress_only", 150, 5.25),
        ],
        strict=True,
    ):
        require(item["id"] == label, "pressure identity")
        c = item["conditions"]
        total = core + 80 + pulls + add * (2 if dual else 1)
        local = total - (80 + add if dual else 0)
        same(item["load_ma"], total, label)
        loads = c["loads"]
        require(
            loads[0]["source"] == ["J1.1", "J1.2"]
            and loads[0]["sink"] == ["U1.1", "U1.2"],
            "input load",
        )
        same(loads[0]["amps"], (local + iq_ma) * 0.001, "input current")
        same(loads[0]["voltage_v"], vin, "input voltage")
        expected = {
            ("U2." + str(a), "U2." + str(b)): core / 5
            for a, b in [(1, 47), (9, 8), (24, 23), (36, 35), (48, 47)]
        }
        expected.update(
            {
                ("J1.3", "J1.4"): 80,
                ("R4.1", "U2.47"): pull_ma,
                ("R5.1", "U2.47"): pull_ma,
                ("R6.1", "U2.47"): pulls - 2 * pull_ma,
                (preload + ".1", preload + ".2"): add,
            }
        )
        if dual:
            require(
                loads[1]["source"] == ["J1.1", "J1.2"]
                and loads[1]["sink"] == ["U3.1", "U3.2"],
                "second input",
            )
            same(loads[1]["amps"], (80 + add + iq_ma) * 0.001, "external input")
            same(loads[1]["voltage_v"], vin, "input voltage")
            expected[("R8.1", "R8.2")] = add
        for row in loads[2 if dual else 1 :]:
            src = "U3" if dual and row["sink"][0] in ("R8.1", "J1.3") else "U1"
            require(row["source"] == [src + ".5", src + ".2"], "supply pair")
            same(row["amps"] * 1e3, expected.pop(tuple(row["sink"])), "load pair")
            same(row["voltage_v"], 3.2505, "regulated voltage")
        require(not expected, "absent load")
        power = (vin - 3.2505) * total * 0.001 + vin * iq_ma * 0.001 * (
            2 if dual else 1
        )
        same(item["regulator_w"], power, "regulator power")
        for pin in ("U1.1", "U1.2", "U1.5"):
            same(
                c["watts"][pin],
                ((vin - 3.2505) * local + vin * iq_ma) / 3000,
                "local heat",
            )
            if dual:
                same(
                    c["watts"][pin.replace("U1", "U3")],
                    ((vin - 3.2505) * (80 + add) + vin * iq_ma) / 3000,
                    "external heat",
                )
        same(
            sum(c["watts"].values()),
            power
            + (core * 3.3495 + (pulls + add * (2 if dual else 1)) * upper) * 0.001,
            "heat",
        )
        points.append({"id": label, "dc_output_ma": total, "ldo_w": power})
    for key, current in (("domains", 150), ("declared_domains", 10)):
        banks = {b["name"]: b for b in p[key]}
        gnd = {"U2.8", "U2.23", "U2.35", "U2.47"}

        def check_domain(name, ma, feed, returns, side="VCC"):
            bank = banks.pop(name)
            require(
                bank["source"]
                == {
                    "VCC": ["U1.5", "U1.2"],
                    "VEXT": ["U3.5", "U3.2"],
                    "VIN": ["J1.1", "J1.2"],
                }[side]
                and bank["net"] == side
                and set(bank["feed"]) == feed
                and set(bank["returns"]) == returns
                and len(bank["feed"]) == len(feed)
                and len(bank["returns"]) == len(returns),
                "port directions",
            )
            same(bank["current_a"] * 1e3, ma, name)

        check_domain("controller", current, {"U2.9", "U2.24", "U2.36", "U2.48"}, gnd)
        if dual:
            check_domain("external", 80, {"J1.3"}, {"J1.4"}, "VEXT")
            check_domain("external_bias", add, {"R8.1"}, {"R8.2"}, "VEXT")
            check_domain("input_external", 80 + add + iq_ma, {"U3.1"}, {"U3.2"}, "VIN")
            check_domain(
                "reference",
                0.0,
                {"J2.1", "J3.1", "J4.1", "J5.1"},
                {"J2.2", "J3.2", "J4.2", "J5.2"},
            )
        else:
            check_domain(
                "external",
                80,
                {"J1.3", "J2.1", "J3.1", "J4.1", "J5.1"},
                {"J1.4", "J2.2", "J3.2", "J4.2", "J5.2"},
            )
        check_domain("indicator_pulls", pulls, {"R4.1", "R5.1", "R6.1"}, gnd)
        check_domain(
            "buttons",
            switches,
            {"R3.1", "S2.1"} | ({"U2.9", "U2.24", "U2.36", "U2.48"} if keys else set()),
            {"S1.2", "R1.2"},
        )
        check_domain("preload", add, {preload + ".1"}, {preload + ".2"})
        check_domain(
            "input",
            maximum - 150 + current + iq_ma - (80 + add if dual else 0),
            {"U1.1"},
            {"U1.2"},
            "VIN",
        )
        require(
            not banks and len(p[key]) == (9 if dual else 6),
            "duplicate or additional domain",
        )
    return dict(preload_ma=[min_ma, add], input_rating_hull_ma=maximum, points=points)


class TransferFactors:
    """One short-lived pair of terminal audits. Only reduced CSC factors may cross."""

    def __init__(self):
        self.owner = None
        self.slots = {}

    def __enter__(self):
        require(self.owner is None, "nested factor scope")
        self.owner = current_thread()
        return self

    def __exit__(self, *_):
        self.slots.clear()
        self.owner = None

    @staticmethod
    def key(matrix, factorize):
        import numpy as np
        import scipy
        if (matrix.format != "csc" or not matrix.has_canonical_format
                or not 128 <= matrix.shape[0] <= 65536 or matrix.nnz > 1 << 20):
            return None
        try:
            from threadpoolctl import threadpool_info
            pools = threadpool_info()
        except (ImportError, OSError, RuntimeError):
            return None  # No way to confirm active native pool settings.
        if not pools or any(not p.get("num_threads") for p in pools):
            return None
        # Byte comparison covers node ordering, all values and all index widths.
        raw = tuple((x.dtype.str, x.tobytes()) for x in (matrix.indptr, matrix.indices, matrix.data))
        threads = tuple(os.environ.get(k) for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS",
                                                   "MKL_NUM_THREADS", "BLIS_NUM_THREADS"))
        return (factorize, scipy.__version__, np.__version__, np.geterr(), threads,
                pools, matrix.shape, raw)

    def solve(self, name, matrix, rhs):
        from scipy.sparse.linalg import splu

        require(self.owner is current_thread(), "inactive or foreign factor scope")
        key = self.key(matrix, splu)
        slot = self.slots.pop(name, None)
        if key is not None and slot is not None and key == slot[0]:
            return slot[1].solve(rhs)
        del slot
        # Evict before allocating a third large factor. Small auxiliary rails
        # neither evict a plane nor leave a resident factor.
        if matrix.shape[0] >= 128 and len(self.slots) >= 2:
            self.slots.pop(next(iter(self.slots)))
        lu = splu(matrix)
        result = lu.solve(rhs)
        if key is not None and lu.nnz <= 1 << 22:
            self.slots[name] = key, lu
        return result


def transfer(answer, banks, *, factors=None):
    """A sparse primal solve with the final node fixed, one RHS per physical pair."""
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.linalg import splu

    rows, pairs = {}, []
    for d in banks:
        for j, key in enumerate(("feed", "returns")):
            for pin in d[key]:
                pair = d["source"][j], pin
                if pair not in pairs:
                    pairs.append(pair)
    residual = 0.0
    for name, domain in answer["conductors"].items():
        ports, size = domain["ports"], domain["nodes"]
        a, b, value = np.asarray(domain["conductance_s"]).T
        require((value > 0).all() and np.isfinite(value).all(), "positive conductance")
        mat = coo_matrix(
            (
                np.r_[value, value, -value, -value],
                (np.r_[a, b, a, b].astype(int), np.r_[a, b, b, a].astype(int)),
            ),
            shape=(size, size),
        ).tocsc()
        columns = [i for i, pair in enumerate(pairs) if pair[0] in ports]
        drive = np.zeros((size, len(columns)))
        for j, k in enumerate(columns):
            start, end = pairs[k]
            sign = -1 if name == "GND" else 1
            drive[ports[start], j] += sign
            drive[ports[end], j] -= sign
        potential = np.zeros_like(drive)
        matrix = mat[:-1, :-1].tocsc()
        potential[:-1] = (splu(matrix).solve(drive[:-1]) if factors is None
                          else factors.solve(name, matrix, drive[:-1]))
        residual = max(residual, float(np.max(np.abs(mat @ potential - drive))))
        tr = drive.T @ potential
        require(np.max(np.abs(tr - tr.T)) < 1e-7, "reciprocity")
        for key, node in ports.items():
            rows[key] = np.zeros(len(pairs))
            rows[key][columns] = potential[node]
    require(residual < 1e-7, "sparse solve")
    return pairs, rows, residual


def interval(banks, pairs, rows, native):
    """Bound each independently variable load at both endpoints, including
    its input supply contribution. Copper is linear at the stated temperature.
    """
    totals = [d["current_a"] for d in banks]
    upstream = {b["name"]: j for j, b in enumerate(banks) if b["net"] == "VIN"}
    parents = {}
    iq = {i: totals[i] for i in upstream.values()}
    for j, b in enumerate(banks):
        if b["net"] != "VIN":
            i = upstream["input_external" if b["net"] == "VEXT" else "input"]
            parents[j] = i
            iq[i] -= totals[j]
    for t in iq.values():
        same(t, 0.00200025, "ground current sensitivity")
    output = []
    for i, d in enumerate(banks):
        fixed, partial, witness, minima, maxima = 0.0, 0.0, None, 0.0, 0.0
        a, g = d["source"]
        for p, r in itertools.product(d["feed"], d["returns"]):
            mv = (rows[a] - rows[p] + rows[r] - rows[g]) * 1000.0
            # Each paired assignment is one extremal column of the
            # nonnegative source/sink budget. Enumerate all pad combinations.
            gains = []
            for block in banks:
                x, y = block["source"]
                joint = [
                    float(mv[pairs.index((x, f))] + mv[pairs.index((y, z))])
                    for f, z in itertools.product(block["feed"], block["returns"])
                ]
                gains.append((min(joint), max(joint)))
            for side in range(2):
                fixed = max(
                    fixed, abs(sum(t * vals[side] for t, vals in zip(totals, gains)))
                )
                # Series regulator: each additional output ampere also
                # traverses the input pair. Vary the IQ scenario from zero.
                choose = min if side == 0 else max
                drop = sum(
                    amount * choose(0.0, gains[i][side]) for i, amount in iq.items()
                )
                for j, i_input in parents.items():
                    drop += totals[j] * choose(
                        0.0, gains[j][side] + gains[i_input][side]
                    )
                minima, maxima = min(minima, drop), max(maxima, drop)
                if abs(drop) > partial:
                    witness = [p, r]
                    partial = abs(drop)
        if native is not None:
            require(
                native[i]["name"] == d["name"]
                and abs(fixed - native[i]["max_abs_mv"]) < 1e-6,
                "Rust extrema",
            )
        output.append(
            dict(
                name=d["name"],
                fixed_ma_case_mv=fixed,
                variable_ma_case_mv=partial,
                interval_mv=[minima, maxima],
                critical=witness,
            )
        )
    worst = max(v["variable_ma_case_mv"] for v in output if v["name"] not in upstream)
    vin = max(v["variable_ma_case_mv"] for v in output if v["name"] in upstream)
    return dict(
        domains=output,
        max_vcc_mv=worst,
        max_vin_mv=vin,
        margin_mv=49.5 - worst,
        ldo_input_v=[4.75 - vin / 1000, 5.25 + vin / 1000],
        min_preload_ma=(3250.5 - worst) / (2200 * 1.01 * 1.0055),
        loaded_screen=worst <= 49.5 and vin <= 0.03 * 4750.0,
    )


def faults(d):
    mutations = [
        ("supply_audit.qualified", True),
        ("supply_audit.preferred_ratings", False),
        ("supply_audit.part", "TLV75533PDBVR"),
        ("supply_audit.holds", []),
        ("supply_audit.preload.max_ma", 0),
        ("supply_audit.preload.min_ma", 0),
        ("supply_audit.current.absolute_hull_plus_external_ma", 10),
        ("supply_audit.capacitors.effective_actual_uf", 4.7),
        ("supply_audit.checks.actual_active_upper_ma", 36.1),
        ("supply_audit.regulation.limits.tolerance_load_ma", [0, 500]),
        ("supply_audit.domains.0.current_a", 0.01),
        ("supply_audit.domains.1.current_a", 0.01),
        ("supply_audit.domains.1.feed.1", "J1.2"),
        ("supply_audit.domains.5.returns.0", "J1.1"),
        ("supply_audit.cases.2.conditions.loads.1.amps", 0),
        ("supply_audit.case_envelope.load_ma", 1),
        ("schematic.bom.C6", "C2012X7R2A104K125AA"),
        ("schematic.bom.C9", "C2012X5R1A106K085AB"),
        ("bypass.8.1", "U2.24"),
        ("board.rules.near", []),
    ]
    if d["supply_audit"].get("split"):
        mutations.extend(
            [
                ("supply_audit.split.reg", "U1"),
                ("supply_audit.split.port.0", "J2.1"),
                ("supply_audit.cases.1.conditions.loads.1.amps", 0),
                ("supply_audit.domains.8.current_a", 0),
                ("schematic.bom.R8", "CRCW08051K80FKEA"),
            ]
        )
    if d["supply_audit"].get("contacts"):
        mutations.extend(
            [
                ("supply_audit.contacts.legs.0.common", "S2.2"),
                ("supply_audit.contacts.legs.1.series", "R1"),
                ("supply_audit.contacts.initial_ma", 1),
                ("supply_audit.contacts.min_closed_ma", 5),
                ("supply_audit.contacts.reset_low_v", 1),
                ("supply_audit.contacts.boot_high_v", 1),
                ("supply_audit.contacts.qualified", True),
                ("supply_audit.cases.4.local_ma", 0),
                ("supply_audit.cases.4.conditions.loads.0.amps", 0),
            ]
        )
    for path, new in mutations:
        x = deepcopy(d)
        p = x
        tokens = path.split(".")
        for name in tokens[:-1]:
            p = p[int(name)] if isinstance(p, list) else p[name]
        key = int(tokens[-1]) if isinstance(p, list) else tokens[-1]
        require(p[key] != new, "no-op " + path)
        p[key] = new
        try:
            check(x)
        except (ValueError, KeyError, TypeError):
            continue
        raise ValueError("mutation accepted " + path)
    return [path for path, _ in mutations]


def audit(d, answer):
    power = d["supply_audit"]
    require(
        answer["board"] == d["key"] and answer["copper_c"] == 75, "board or temperature"
    )
    pairs, rows, error = transfer(answer, power["domains"])
    result = {
        "load_and_materials": check(d),
        "faults": faults(d),
        "residual_a": error,
        "board": answer["board"],
        "grid_um": answer["pitch_um"],
        "refine": answer["plane_refinement"],
        "measured": False,
        "qualified": False,
    }
    for name in ("domains", "declared_domains"):
        result[name] = interval(
            power[name], pairs, rows, answer["domains"] if name == "domains" else None
        )
    result["scope"] = (
        "Same extracted matrix. Independent primal solve. Positive current banks, partial "
        "loads including off and arbitrary per-pin splits, with EN and ground sensitivity "
        "0..2.00025mA lumped at IN. Excludes idle and dynamic guarantees, VBAT leakage, "
        "package ties, mesh error, output coupling, external capacitance and transients."
    )
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pitch", type=int, default=500)
    args = parser.parse_args()
    d = read(args.source)
    check(d)
    q = dict(
        op="rail_envelope",
        board=d["board"],
        routes=d["routes"],
        domains=d["supply_audit"]["domains"],
        copper_c=75.0,
        max_drop_fraction=0.015,
        pitch_um=args.pitch,
        plane_refinement=4,
        contact_refine_max=5,
        detail=True,
        matrices=True,
    )
    p = subprocess.run(
        [str(args.exe.resolve()), "hdi", "-"],
        input=json.dumps(q).encode(),
        stdout=subprocess.PIPE,
        check=True,
        timeout=240,
    )
    result = audit(d, json.loads(p.stdout))
    result["source_sha256"] = hashlib.sha256(args.source.read_bytes()).hexdigest()
    with args.out.open("x", encoding="utf8") as f:
        json.dump(result, f, indent=2, allow_nan=False)
    print(
        json.dumps({k: result[k]["margin_mv"] for k in ("domains", "declared_domains")})
    )


if __name__ == "__main__":
    main()
