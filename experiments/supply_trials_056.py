"""Independent physical pin and rail audit of fit::explore output. No C++ or Rust IPC."""

import json
from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from itertools import product, combinations
from math import isclose, hypot
from pathlib import Path

LT = "LT3062IDCB-3.3#PBF"
TA = "TPSA226K010R0900"
OLD = "TPS7A2033PDBVR"
MLCC = "C2012X7R1E475K125AB"
REVIEW = "686f82d42681fe1cc8bdd1b12adf84c1c7285bfc75a32fedcbba9b62a56139f8"
ROOT = Path(__file__).resolve().parent.parent


def need(t, why):
    if not t:
        raise ValueError(why)


def sha(b):
    return sha256(b).hexdigest()


def index(rows, name):
    found = {r[name]: r for r in rows}
    need(len(found) == len(rows), "duplicate " + name)
    return found


def load(root=ROOT):
    directory = root / "library/mcu_fit56"
    raw = (directory / "parts.json").read_bytes()
    need(
        (directory / "parts.sha256").read_text().strip() == sha(raw) == REVIEW,
        "unreviewed source book",
    )
    return json.loads(raw)


def contact_geometry(p):
    pkg = p["package"]
    if p["mpn"] == LT:
        # Independent derivation from ADI p.19 bottom-row pad centres,
        # rotated CW to the top-view numbering on p.2.
        centres = (
            [[-1400, k] for k in (675, 225, -225, -675)]
            + [[1400, k] for k in (-675, -225, 225, 675)]
            + [[0, 0]]
        )
        sizes = [[700, 250]] * 8 + [[1650, 1350]]
        labels = [
            "REF_BYP",
            "ADJ",
            "OUT_A",
            "OUT_B",
            "IN_A",
            "IN_B",
            "SHDN",
            "GND",
            "EP",
        ]
        kinds = [
            "unused",
            "unused",
            "source",
            "source",
            "power",
            "power",
            "input",
            "ground",
            "ground",
        ]
        dims = [3100, 2100, 800]
    else:
        need(p["mpn"] == TA, "unexpected substitution")
        # AVX §6.9.1: separation 1200 and reflow pad length 1400.
        centres = [[-1300, 0], [1300, 0]]
        sizes = [[1400, 1800]] * 2
        labels = ["ANODE", "CATHODE"]
        kinds = ["passive"] * 2
        dims = [3400, 1800, 1800]
    need(pkg["body"] + [pkg["height"]] == dims, "body")
    need(len(pkg["sites"]) == len(centres) == len(pkg["lands"]), "sites")
    for i, (xy, wh, role, fn) in enumerate(zip(centres, sizes, kinds, labels), 1):
        k = str(i)
        psite = pkg["sites"][i - 1]
        land = pkg["lands"][k]
        need(psite == [k, fn, role, xy, k], "ordinal, polarity or role")
        need(
            land["rect"] is True
            and land["size"] == wh
            and land["mask"] == [x + 100 for x in wh],
            "copper or mask",
        )
        if i == 9:
            need(
                land["paste"] == [550, 550]
                and sorted(land["paste_offsets"])
                == [list(q) for q in product([-350, 350], repeat=2)],
                "EP stencil",
            )
            need(not land.get("vip_um"), "unverified EP drilling")
            need(
                all(
                    abs(x) + 275 <= s / 2
                    for q in land["paste_offsets"]
                    for x, s in zip(q, wh)
                ),
                "EP overhang",
            )
        else:
            need(land["paste"] == wh, "signal stencil")

    def g(i, j, mask):
        return hypot(
            *(
                max(
                    0,
                    abs(centres[i][k] - centres[j][k])
                    - (sizes[i][k] + sizes[j][k]) / 2
                    - mask,
                )
                for k in [0, 1]
            )
        )

    gaps = [
        min(g(i, j, m) for i, j in combinations(range(len(centres)), 2))
        for m in [0, 100]
    ]
    need(gaps[0] >= 150 and gaps[1] >= 80, "process")
    return gaps


def audit(source, obj, book):
    s = source["schematic"]
    need(obj["baseline"] == source["key"] and obj["reviewed_book"] == REVIEW, "basis")
    b = source["board"]
    need(b["gap"] == 150 and not b["locked"] and not b["rules"]["fixed"], "frozen")
    oldparts = index(b["parts"], "id")
    regs = {k: oldparts[k]["bind"]["5"] for k, v in s["bom"].items() if v == OLD}
    cap = {
        lead.split(".")[0]: pad.split(".")[0]
        for pad, lead, *_ in source["bypass"]
        if lead.endswith(".5") and lead.split(".")[0] in regs
    }
    need(
        len(cap) == len(regs) > 0 and len(set(regs.values())) == len(regs),
        "bank assignment",
    )
    options = set(product([MLCC, TA], repeat=len(cap)))
    result = []
    for trial in obj["alternatives"]:
        t = trial["schematic"]
        powers = trial["power_banks"]
        need(
            trial["status"] == "UNKNOWN"
            and not trial["eligible_for_board"]
            and trial["violations"] == [],
            "unsafe promotion",
        )
        need(
            set(powers) == set(regs.values())
            and set(trial["invalidated"])
            == {
                "INPUT_PATH_AND_FILTER",
                "MULTIPIN_PACKAGE_SHARING",
                "EP_THERMAL_STENCIL",
                "FRESH_LAYOUT_AND_CAM",
                "FRESH_DC_THERMAL_AND_SEQUENCE",
                "FRESH_BOM_AND_ERC",
            },
            "invalidations",
        )
        need(
            not {
                "routes",
                "qualified",
                "production",
                "measured",
                "power",
                "supply_audit",
            }.intersection(trial),
            "old solves",
        )
        item = index(trial["parts"], "id")
        need(
            set(item) == set(s["bom"])
            and not any("at" in p or "rot" in p for p in item.values()),
            "placement carryover",
        )
        keys = tuple(t["bom"][cap[k]] for k in sorted(regs))
        need(keys in options, "duplicate topology")
        options.remove(keys)
        expected = {k: LT for k in regs} | {
            v: TA for v in cap.values() if t["bom"][v] == TA
        }
        need(
            expected == trial["substitutions"] and s["bom"] | expected == t["bom"],
            "BOM",
        )
        records = index(trial["conditions"], "rail")
        need(set(records) == set(powers), "screen rails")
        patch = {}
        issues = []
        for k, n in regs.items():
            p = item[k]
            need(
                p["bind"]
                == {
                    "3": n,
                    "4": n,
                    "5": "VIN",
                    "6": "VIN",
                    "7": "VIN",
                    "8": "GND",
                    "9": "GND",
                },
                "LDO terminals",
            )
            contacts = {
                role: [f"{k}.{i}" for i in ids]
                for role, ids in {
                    "input": [5, 6],
                    "output": [3, 4],
                    "enable": [7],
                    "ground": [8, 9],
                    "open": [1, 2],
                }.items()
            }
            bank = powers[n]
            need(
                bank["ports"] == contacts
                and bank["transfer_count"] == 1
                and bank["id"] == k
                and bank["cout"] == cap[k]
                and bank["operating_max_ma"] is None
                and bank["current_allocation"] == "unresolved",
                "rail bank",
            )
            for label in ["IN", "OUT", "EN", "NC"]:
                need(f"{k}.{label}" not in trial["terminal_map"], "legacy alias")
            for old, key in [(1, "input"), (2, "ground"), (3, "enable"), (5, "output")]:
                patch[f"{k}.{old}"] = contacts[key]
            need(item[cap[k]]["bind"] == {"1": n, "2": "GND"}, "capacitor reversed")
            row = records[n]
            demand = source["supply_audit"]["demand"]["rails"][n]
            need(
                row["output_part"] == item[cap[k]]["mpn"]
                and row["source_window_v"] == [3.234, 3.366]
                and all(isclose(x, 33) for x in row["before_copper_margin_mv"]),
                "rating",
            )
            current = 1000 * sum(
                r["current_a"]
                for r in source["supply_audit"]["domains"]
                if r["net"] == n
            )
            need(
                isclose(current, demand["pressure_ma"])
                and isclose(current, row["old_pressure_ma"])
                and isclose(
                    row["load_term_pressure_w"], current * (5.25 - 3.234) / 1000
                )
                and row["ground_term_w"] is None,
                "power",
            )
            need(
                row["connector_inside"]
                and row["preload_inside"]
                and row["pressure_inside"]
                and 1 < current < 200,
                "table",
            )
            need(
                bank["old_unresolved_contacts"] == demand["missing"]
                and bank["source_v"] == [3.234, 3.366],
                "missing evidence",
            )
            issues.extend(
                (n, q)
                for q in [
                    "ACTIVE_CURRENT",
                    "GROUND_SHDN_OPERATING",
                    "LIMIT_FOLDBACK",
                    "CONTINUOUS_JUNCTION",
                    "OUTPUT_C_ESR_OPERATING",
                    "OUTPUT_DC_LEAKAGE",
                ]
            )
            if cap[k] in expected:
                issues.append((n, "POLAR_SURGE_REVERSE"))
                e = row["output_points_only"]
                need(
                    isclose(e["minus55c_15min_uf_screen"], 17.82)
                    and e["minus55c_15min_mohm_screen"] == 2250
                    and e["plus85c_15min_ua"] == 22,
                    "point",
                )
                need(
                    all(
                        e[q] is None
                        for q in [
                            "operating_min_uf",
                            "operating_esr_max_mohm",
                            "operating_leakage_max_ua",
                        ]
                    ),
                    "point promoted",
                )
            else:
                need(row["output_points_only"] is None, "wrong output cap evidence")
        need(
            Counter(issues)
            == Counter((h["rail"], h["code"]) for h in trial["unverified"]),
            "hold coverage",
        )
        nets = {n: [] for n in s["nets"]}
        nc = []
        roles = {}
        aliases = {}
        gaps = {}
        for id, p in item.items():
            need(p["mpn"] == t["bom"][id], "part identity")
            if id not in expected:
                need(
                    p
                    == {
                        k: v for k, v in oldparts[id].items() if k not in ("at", "rot")
                    },
                    "unintended part change",
                )
                aliases.update(
                    {
                        k: v
                        for k, v in source["terminal_map"].items()
                        if k.split(".")[0] == id
                    }
                )
            else:
                gaps[id] = contact_geometry(p)
                card = book["parts"][p["mpn"]]
                need(
                    p["package"]["source"]["ref"] == card["source"], "source reference"
                )
                need(
                    p["package"]["court"] >= oldparts[id]["package"]["court"],
                    "courtyard",
                )
            for pin, fn, role, xy, land in p["package"]["sites"]:
                pad = id + "." + pin
                if pin in p["bind"]:
                    nets[p["bind"][pin]].append(pad)
                else:
                    nc.append(pad)
                if id not in expected:
                    roles[pad] = source["roles"][pad]
                else:
                    aliases[pad] = aliases[id + "." + fn] = pad
                    roles[pad] = (
                        card["roles"][int(pin) - 1] if pin in p["bind"] else "unused"
                    )
        need(
            trial["roles"] == roles and trial["terminal_map"] == aliases,
            "roles or aliases",
        )
        need(
            {n: sorted(v) for n, v in nets.items()} == t["nets"]
            and sorted(nc) == t["nc"],
            "netlist",
        )
        near = [
            [i, j, d]
            for p, q, d in b["rules"]["near"]
            for i in patch.get(p, [p])
            for j in patch.get(q, [q])
        ]
        need(near == trial["rules"]["near"], "near")
        expected_paths = [
            v | {"terminals": sorted(nets[v["net"]])}
            for v in b["rules"]["power"]["paths"]
        ]
        need(
            trial["rules"]
            == b["rules"]
            | {"near": near, "power": b["rules"]["power"] | {"paths": expected_paths}},
            "power paths",
        )
        need(
            [
                {
                    "capacitor": a,
                    "supply_contacts": patch.get(z, [z]),
                    "near_um": x,
                    "max_route_um": y,
                }
                for a, z, x, y in source["bypass"]
            ]
            == trial["bypass_banks"],
            "bypass",
        )
        result.append(
            {
                "substitutions": expected,
                "copper_web_um": gaps,
                "unresolved": len(issues),
                "near": len(near),
                "all_terminals": len(roles),
                "status": trial["status"],
            }
        )
    need(not options, "missing topology")
    return result


if __name__ == "__main__":
    args = ArgumentParser(description=__doc__)
    args.add_argument("source", type=Path)
    args.add_argument("trials", type=Path)
    argv = args.parse_args()
    doc = json.loads(argv.trials.read_bytes())
    need(doc["source_sha256"] == sha(argv.source.read_bytes()), "wrong source")
    print(
        json.dumps(
            audit(json.loads(argv.source.read_bytes()), doc, load()), sort_keys=True
        )
    )
