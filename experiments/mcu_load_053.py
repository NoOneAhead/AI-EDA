"""F072 static load bounds and separate IN/EN port replay. Offline only."""

from argparse import ArgumentParser
from hashlib import sha256
from itertools import product
import json
from math import isfinite
from pathlib import Path

from mcu_supply_f0 import (
    LOW,
    HIGH,
    VLO,
    VHI,
    F0,
    upper_ohm,
    audit,
    legacy,
    require,
    verify_saved,
    one,
    same,
)

# TDK characteristic sheets, insulation resistance minima at the component test.
# Extrapolation to actual rail bias and temperature is deliberately not a bound.
IR_MOHM = {
    "C2012X7R1E475K125AB": 106.0,
    "C2012X7R2A104K125AA": 5000.0,
    "C2012X7R1E105K125AB": 500.0,
    "C1005X7R1H103K050BB": 10000.0,
}
RESISTANCE = {
    "CRCW08051K80FKEA": 1800,
    "CRCW08052K20FKEA": 2200,
    "CRCW0805330RFKEA": 330,
}
REG = "TPS7A2033PDBVR"
TI = "https://www.ti.com/lit/ds/symlink/tps7a20.pdf"
VISHAY = "https://www.vishay.com/docs/20035/dcrcwe3.pdf"
ST = "https://www.st.com/resource/en/datasheet/stm32f072c8.pdf"


def passive(d):
    """Bound resistor currents at the requested delivered rail.

    For open-drain terminals, assume nonnegative in-range signal levels and
    no source other than the named pull. Report each contribution exactly once.
    """
    net = d["schematic"]["nets"]
    bom = d["schematic"]["bom"]
    power = d["supply_audit"]
    upper = power["contacts"]["boot_divider"]["top"]
    spec = power["regulation"]["limits"]
    require(
        d["mux"]["mpn"] == F0
        and spec["rated_ma"] == 300
        and spec["tolerance_load_ma"] == [1, 300],
        "unsupported grade or load",
    )
    require(
        spec["c_out_effective_uf"] == [0.47, 200]
        and spec["c_out_esr_max_mohm"] == 100
        and spec["loaded_ground_max_ua"] is None
        and spec["tolerance_enable_v"] == 1
        and spec["tolerance_caps_uf"] == [1, 1]
        and spec["logic_high_min_v"] == 0.9
        and spec["input_v"] == [1.6, 6],
        "unexpected regulator specification",
    )
    taps = {x: n for n, pins in net.items() for x in pins}
    keys = power["contacts"]
    boot = one((x for x in keys["legs"] if x["net"] == "BOOT0"), "BOOT0")
    nrst = one((x for x in keys["legs"] if x["net"] == "NRST"), "NRST")
    feeds = {rail: [] for rail in ("VCC", "VEXT")}
    preloads = {}

    def bound(ref, connected):
        ohm = upper_ohm(bom[ref]) if ref == upper else RESISTANCE[bom[ref]]
        lo, hi = ohm * LOW, ohm * HIGH
        return dict(
            id=ref,
            mpn=bom[ref],
            net=connected,
            ohm=[lo, hi],
            ma=1e3 * VHI / lo,
            max_static_mw=1e3 * VHI**2 / lo,
        )

    for rail, items in feeds.items():
        for pad in net[rail]:
            ref, n = pad.split(".")
            if ref.startswith("R"):
                require(n == "1", "reversed passive polarity")
                target = taps[ref + ".2"]
                item = bound(ref, target)
                items.append(item)
                if target == "GND":
                    require(
                        rail not in preloads and bom[ref] == "CRCW08052K20FKEA",
                        "duplicate or wrong preload",
                    )
                    preloads[rail] = dict(
                        min_ma=VLO * 1000 / item["ohm"][1], max_ma=item["ma"]
                    )
            elif ref == boot["switch"]:
                require(
                    pad == boot["common"]
                    and taps[boot["contact"]] == boot["leg"]
                    and taps[boot["series"] + ".1"] == boot["leg"]
                    and taps[boot["series"] + ".2"] == "BOOT0",
                    "BOOT0 high switch path",
                )
                items.append(bound(boot["series"], "BOOT0"))
            else:
                require(ref.startswith(("C", "J", "U")), "unreviewed active rail load")
    main = {r["id"] for r in feeds["VCC"]}
    wanted = {z.split(".")[0] for z in power["supply_groups"]["sink_samples"]}
    require(
        main == wanted | {power["preload"]["id"], upper, nrst["bias"], boot["series"]}
        and {r["id"] for r in feeds["VEXT"]} == {power["split"]["preload"]},
        "external leakage or omitted load",
    )
    require(set(preloads) == set(feeds), "both minimum loads")
    cap = {}
    for rail in ("VIN", "VCC", "VEXT"):
        refs = sorted(t.split(".")[0] for t in net[rail] if t.startswith("C"))
        require(all(taps[r + ".2"] == "GND" for r in refs), "series capacitor")
        ratings = {r: IR_MOHM[bom[r]] for r in refs}
        bypass = power["capacitors"]["bypass"]
        uf = sum(i["nominal_uf"] for i in bypass if i["id"] in refs)
        require(len(refs) == sum(i["id"] in refs for i in bypass), "capacitor coverage")
        v = 5.25 if rail == "VIN" else VHI
        cap[rail] = dict(
            reference_ir_mohm=ratings,
            conditional_ua=sum(v / z for z in ratings.values()),
            nominal_uf=uf,
            upper_before_bias_uf=uf * 1.1 * 1.15,
            external_cap_upper_room_uf=200 - uf * 1.1 * 1.15 if rail != "VIN" else None,
        )
    data = {}
    for rail, items in feeds.items():
        envelope = sum(x["ma"] for x in items)
        external = power["current"]["external_ma"] if rail == "VEXT" else 0
        floor = preloads[rail]["min_ma"]
        require(floor >= spec["tolerance_load_ma"][0], "insufficient minimum load")
        data[rail] = dict(
            paths=items,
            max_resistor_ma=envelope,
            requested_external_ma=external,
            preload=preloads[rail],
            nominal_table_headroom_ma=300 - envelope - external,
            unknown_current_ma=None,
            absolute_hull_not_used=True,
        )
    if power.get("demand"):
        from mcu_demand_054 import verify

        demand = verify(d)
        for net, item in data.items():
            row = demand["rails"][net]
            if row["upper_ma"] is not None:
                item["unknown_current_ma"] = 0.0
                item["total_upper_ma"] = row["upper_ma"]
    pull = one((r for r in feeds["VCC"] if r["net"] == "I2C1_SCL"), "clock pull")
    twin = one((r for r in feeds["VCC"] if r["net"] == "I2C1_SDA"), "data pull")
    require(pull["mpn"] == twin["mpn"], "pull asymmetry")
    return dict(
        output=data,
        capacitors=cap,
        local_4u7_required_retention=0.47 / (4.7 * 0.90 * 0.85),
        i2c_per_pull_ma=pull["ma"],
        i2c_full_swing_charge_ma_per_line=120e-12 * 400e3 * VHI * 1000,
        scope="Resistor voltage magnitudes up to 3.399 V under nonnegative terminals, film 0..75 C, "
        "initial tolerance and TCR only. The switch path includes the full series-limited case even if the "
        "other control terminal conducts. This overbounds normal divider loading, not transients. "
        "No double-counting capacitor charge through a pull-up. VEXT external DC load is separate. "
        "Header references are unloaded. Pin drive, internal pulls, controller, reverse currents, "
        "external references and load dynamics have no implied guarantee. Insulation estimates extrapolate "
        "the TDK test minima as resistances and are not counted as guaranteed leakage.",
    )


def wiring(d):
    p = d["supply_audit"]
    taps = d["schematic"]["nets"]
    parts = d["schematic"]["bom"]
    regs = {p["regulator_id"]: "VCC", p["split"]["reg"]: "VEXT"}
    require(
        p["input_connector_v"] == [4.75, 5.25] and len(regs) == 2 and p["part"] == REG,
        "rail family",
    )
    src = one((b["source"] for b in p["domains"] if b["name"] == "input"), "connector")
    require(src[0] in taps["VIN"] and src[1] in taps["GND"], "connector polarity")
    for r, rail in regs.items():
        require(
            parts[r] == REG
            and r + ".1" in taps["VIN"]
            and r + ".3" in taps["VIN"]
            and r + ".2" in taps["GND"]
            and r + ".5" in taps[rail],
            "IN/EN or regulator pin map",
        )
    for k in ("domains", "declared_domains"):
        for r, rail in regs.items():
            down = [b for b in p[k] if b["net"] == rail]
            require(
                down and all(b["source"] == [r + ".5", r + ".2"] for b in down),
                "LDO source",
            )
            up = one(
                (b for b in p[k] if b["net"] == "VIN" and b["feed"] == [r + ".1"]),
                "regulator input",
            )
            require(up["source"] == src and up["returns"] == [r + ".2"], "LDO ground")
            same(
                up["current_a"] - sum(x["current_a"] for x in down),
                0.00200025,
                "input pressure",
            )
    return regs, src


def extremes(banks, gain, up):
    """Sum independent support functions after tying input to each rail load."""
    lo = hi = 0.0
    for b in banks:
        if b["net"] == "VIN":
            continue
        cur = b["current_a"] * 1e3
        require(
            cur >= 0 and isfinite(cur) and b["feed"] and b["returns"],
            "positive load bank",
        )
        vals = [
            gain(b["source"], xy) + up[b["net"]]
            for xy in product(b["feed"], b["returns"])
        ]
        lo += cur * min(0.0, min(vals))
        hi += cur * max(0.0, max(vals))
    return lo, hi


def envelope(d, answer, *, factors=None):
    p = d["supply_audit"]
    regs, src = wiring(d)
    extra = [dict(source=src, feed=[r + ".3"], returns=[r + ".2"]) for r in regs]
    pairs, rows, res = legacy.transfer(answer, p["domains"] + extra, factors=factors)
    index = {pair: i for i, pair in enumerate(pairs)}
    result = {}
    for reg in regs:
        ground = rows[reg + ".2"] - rows[src[1]]
        sense = {
            "in": rows[src[0]] - rows[reg + ".1"] + ground,
            "en": rows[src[0]] - rows[reg + ".3"] + ground,
            "en_minus_in": rows[reg + ".1"] - rows[reg + ".3"],
        }
        result[reg] = {}
        for key, coef in sense.items():

            def gain(a, b, coef=coef):
                return sum(float(coef[index[pair]]) for pair in zip(a, b, strict=True))

            ig = {rail: gain(src, [r + ".1", r + ".2"]) for r, rail in regs.items()}
            ie = {rail: gain(src, [r + ".3", r + ".2"]) for r, rail in regs.items()}
            parasitic = {
                r: dict(ig=ig[rail] * 1e3, ien=ie[rail] * 1e3)
                for r, rail in regs.items()
            }
            # Pressure only. IG loaded has no guaranteed max. IEN table is at 6 V.
            paras = [
                g * ma for gs, ma in [(ig, 2.0), (ie, 0.00025)] for g in gs.values()
            ]
            dl = sum(min(0.0, t) for t in paras)
            dh = sum(max(0.0, t) for t in paras)
            v0, v1 = (0.0, 0.0) if key == "en_minus_in" else p["input_connector_v"]
            out = dict(additive_drop_uv_per_ma=parasitic)
            for name in ("domains", "declared_domains"):
                lo, hi = extremes(p[name], gain, ig)
                out[name] = dict(
                    load_only_drop_mv=[lo, hi],
                    pressure_v=[v0 - (hi + dh) / 1e3, v1 - (lo + dl) / 1e3],
                )
            fixed = []
            for case in p["cases"] + [p["case_envelope"]]:
                loads = case["conditions"]["loads"]
                same(case["ground_stress_ua"], 2000.25, "IQ condition")
                # First compute directly from the original lumped case by moving
                # IEN to the physical pad. Independently reconstruct input currents
                # from the original output loads plus the named pressure terms.
                old = sum(1e3 * x["amps"] * gain(x["source"], x["sink"]) for x in loads)
                moved = old + sum((ie[r] - ig[r]) * 0.00025 for r in ig)
                drop = sum(paras)
                for x in loads:
                    if x["source"] == src:
                        continue
                    rail = regs[x["source"][0].split(".")[0]]
                    drop += 1e3 * x["amps"] * (gain(x["source"], x["sink"]) + ig[rail])
                same(drop, moved, "current balance after EN split")
                v = one(
                    {x["voltage_v"] for x in loads if x["source"] == src},
                    "input voltage",
                )
                if key == "en_minus_in":
                    v = 0.0
                voltage = v - drop / 1000
                bound = (
                    "domains"
                    if case["id"] == p["case_envelope"]["id"]
                    else "declared_domains"
                )
                if case["core_ma"] > 10:
                    bound = "domains"
                low, high = out[bound]["pressure_v"]
                require(
                    low - 1e-10 <= voltage <= high + 1e-10,
                    "load outside relaxed envelope",
                )
                fixed.append(
                    dict(id=case["id"], v=voltage, change_uv=(old - drop) * 1e3)
                )
            out["cases"] = fixed
            result[reg][key] = out
        for a, b, c in zip(*(x["cases"] for x in result[reg].values()), strict=True):
            same(b["v"] - a["v"], c["v"], "reference cancellation")
        vin = result[reg]["in"]["domains"]["pressure_v"]
        ven = result[reg]["en"]["domains"]["pressure_v"]
        result[reg]["pressure_margins_v"] = dict(
            in_above_table=vin[0] - 3.6,
            in_below_upper=6 - vin[1],
            en_above_high=ven[0] - 0.9,
            en_below_upper=6 - ven[1],
            en_table_1v_in_envelope=ven[0] <= 1 <= ven[1],
            in_minus_high_output_minus_rated_dropout=vin[0] - 3.3 * 1.015 - 0.145,
        )
    additional = {}
    if "demand" in p:
        from bias_return_054 import review

        additional["bias_return"] = review(d, pairs, rows, regs, src, res)
    return dict(
        **additional,
        grid_um=answer["pitch_um"],
        copper_c=answer["copper_c"],
        residual_a=res,
        regulators=result,
    )


def mesh_identity(d, q, ans, report, plan):
    """Cross-check a requested mesh with the physical board and the actual solve.

    By default retain the original 4/5 profile. A different profile must be
    declared before analysis. No accepting a lowered contact cap from input.
    """
    pitch = q["pitch_um"]
    fine = q["plane_refinement"]
    cap = q["contact_refine_max"]
    require(all(type(t) is int for t in (pitch, fine, cap)), "grid types")
    require(
        (pitch, fine, cap) == (plan if plan is not None else (pitch, 4, 5)),
        "mesh differs from plan",
    )
    width, height = d["board"]["size"]
    require(
        100 <= pitch <= 1500
        and width % pitch == height % pitch == 0
        and fine in (2, 4, 5, 8)
        and cap in (2, 4, 5, 8)
        and fine <= cap
        and pitch % fine == 0
        and pitch // fine >= 40,
        "unsupported mesh",
    )
    require(
        ans["pitch_um"] == pitch == report["grid_um"]
        and ans["plane_refinement"] == fine == report["refine"]
        and ans["contact_retries"] == [],
        "unexpected mesh adaptation",
    )


def replay(d, digest, path, plan=None):
    file = path / "answer.json"
    data = file.read_bytes()
    request = verify_saved(d, data, file)
    report = json.loads((path / "report.json").read_bytes())
    q = json.loads((path / "request.json").read_bytes())
    route_hash = sha256(
        json.dumps(
            d["routes"], sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()
    require(
        report["source_sha256"] == digest
        and report["routes_sha256"] == route_hash
        and report["board"] == d["key"],
        "saved source",
    )
    engine = report.get("engine", report.get("exe_sha256"))
    require(
        isinstance(engine, str)
        and len(engine) == 64
        and bytes.fromhex(engine)
        and report.get("exe_sha256", engine) == engine,
        "engine identity",
    )
    ans = json.loads(data)
    mesh_identity(d, q, ans, report, plan)
    require(
        ans["board"] == d["key"]
        and q["max_drop_fraction"] == 0.015
        and ans["copper_c"] == 75
        and ans["ok"],
        "saved geometry",
    )
    return dict(
        request_sha256=request,
        matrix_sha256=report["matrix_sha256"],
        exe_sha256=engine,
        refine=q["plane_refinement"],
        contact_refine_max=q["contact_refine_max"],
        nodes=sum(row["nodes"] for row in ans["conductors"].values()),
        nominal_subpitch_um=q["pitch_um"] // q["plane_refinement"],
        routes_sha256=route_hash,
        **envelope(d, ans),
    )


def assess(source, saved, meshes=None):
    raw = source.read_bytes()
    digest = sha256(raw).hexdigest()
    d = json.loads(raw)
    audit_result = audit(d, None)
    issues = audit_result["unknown"]
    demand = d["supply_audit"].get("demand")
    counts = passive(d)
    wiring(d)
    if meshes is None:
        meshes = [None] * len(saved)
    require(len(meshes) == len(saved), "mesh count")
    solved = [
        replay(d, digest, path, mesh) for path, mesh in zip(saved, meshes, strict=True)
    ]
    require(
        len({(a["grid_um"], a["refine"]) for a in solved}) == len(solved)
        and len({a["exe_sha256"] for a in solved}) == 1,
        "duplicate pitch or different engine",
    )
    if (
        demand
        and solved
        and all(row.get("bias_return") and row["residual_a"] <= 1e-7 for row in solved)
    ):
        # The source-only pass lacks a copper solution. Only discharge
        # that diagnostic after validated, bound matrix replays.
        issues.remove("terminal_potentials_not_solved")
    if "accuracy" in d["supply_audit"]:
        from mcu_matrix_055 import assess as assess_accuracy

        evidence = assess_accuracy(
            d, digest, solved,
            [json.loads((folder / "report.json").read_bytes()) for folder in saved],
        )
        cleared = evidence["accuracy_evidence"]["cleared"]
        issues = [item for item in issues if item not in cleared]
    else:
        # Retain the archived result format. Legacy inputs have no authority.
        evidence = dict(
            mesh_convergence_established=False,
            regulator_output_accuracy_verified=False,
        )
    return dict(
        board=d["key"],
        source_sha256=digest,
        qualified=False,
        production=False,
        measured=False,
        unknown=issues,
        static=counts,
        dc=solved,
        operating_load_max_ma=(
            audit_result["load_and_materials"]["active_upper_ma"] if demand else None
        ),
        **({"load_unknown": demand["output_missing"]} if demand else {}),
        mixed_refinement=len({a["refine"] for a in solved}) > 1,
        **evidence,
        evidence=dict(
            ti=TI + "#page=5",
            st=ST + "#page=56",
            resistors=VISHAY,
            tdk={
                mpn: "https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no="
                + mpn
                for mpn in IR_MOHM
            },
        ),
        scope="Grid comparisons are sensitivity only. Same exported copper graphs, independent port solve. All output currents reappear at the "
        "associated LDO IN. Extra IG 0..2 mA from IN and IEN 0..250 nA from EN are sensitivity only, "
        "not operating limits. One may perturb IG and IEN using the signed drop derivatives. "
        "No assertion on package ground sharing, non-DC behavior, capacitor leakage, effective bias or ESR. "
        "ST DS9826 T29-30 characterize HSE bypass, T33 crystal values are typical. Neither is a "
        "guaranteed simultaneous active load. TI SBVS338H EN=1 V and CIN=COUT=1 uF conditions do not match the build.",
    )


def main():
    ap = ArgumentParser()
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--saved", type=Path, nargs="+", required=True)
    ap.add_argument(
        "--meshes",
        nargs="+",
        type=lambda value: tuple(map(int, value.split("/"))),
        help="Explicit pitch/refine/contact_cap for each saved graph in order. Default profile is refine=4 cap=5.",
    )
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    result = assess(args.source, args.saved, args.meshes)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2, allow_nan=False)
    print(
        json.dumps(
            dict(
                qualified=False,
                grids=[i["grid_um"] for i in result["dc"]],
                board=result["board"],
            )
        )
    )


if __name__ == "__main__":
    main()
