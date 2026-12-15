"""Cross-check matched HSE choices and rejected variants on delivered MCU artwork."""

import argparse
from copy import deepcopy
from itertools import product
import json
import math
import os
from pathlib import Path
import subprocess

import stack_parts_051 as previous
from delivery_042 import AuditError, digest, match, read, require, save, verified
from harness_parts_044 import near
from rmii_parts_049 import json_hash


CARDS = {
    "C0805C120J5GACTU": (
        12,
        0.05,
        "f39fb1ea12a5b4be73e505cc7096b71e7e6d1e70a2a4eb15b239ea8e6a42ded6",
    ),
    "C0805C130J5GACTU": (
        13,
        0.05,
        "19ebaa033cc34bd25bfb11aa3f7127160ea844f5dc348adbb17c260d790010c1",
    ),
    "C0805C150F5GACTU": (
        15,
        0.01,
        "762f7261eda7e51f066d4b93b285568a3c74f88d748ae0795a05316d09aa36f4",
    ),
    "C0805C150J5GACTU": (
        15,
        0.05,
        "0ec4b037c77efd52dc0f4f74451b395f245a0b28dd46339ec2170226efdb7aec",
    ),
    "C0805C160J5GACTU": (
        16,
        0.05,
        "62d103a5aad2c7f52f341a096091f6a3cc9f4eb73d42c90bbaac070e8fa2222c",
    ),
}
INITIAL = "C0805C160J5GACTU"
XTAL = "ABM7-8.000MHZ-D2Y-T"
PULLS = {
    "CRCW08052K20FKEA": (
        2200,
        "f47b4bc407221040b29e2528bc6b8d871e7d4470ca85108f259ea14c598e9985",
    ),
    "CRCW08051K80FKEA": (
        1800,
        "c0802eeb4a7bf6d88bdc258f24cb44e930259b0bf9b09d7ea0eba9ca49bc5efc",
    ),
}
EXTRA = {
    "C0805C160F5GACTU": (
        16,
        0.01,
        "f4d56e059270137956aadcb75d20813422500caf8f895ea168d7894705a8c02e",
    ),
    "C0805C180F5GACTU": (
        18,
        0.01,
        "350ee65f26969b648f501df3a7d56769ec5987d90624d9d16376e4fa65ca0572",
    ),
    "C0805C240F5GACTU": (
        24,
        0.01,
        "009ab73d8db9d2dd37377c27f12bdae00e550940b0a144a31c14c035c60fe266",
    ),
}


def evidence(lib):
    book = verified(lib / "hse/parts.json")
    parent = verified(lib / "mcu_carrier/parts.json")
    match(book["schema"], "HseParts/1", "SCHEMA", "library")
    match(
        set(book["parts"]),
        (set(CARDS) | set(EXTRA) | {XTAL}) - {INITIAL},
        "CAPS",
        "candidates",
    )
    match(set(book["interfaces"]["caps"]), set(CARDS), "CAPS", "choices")
    match(len(book["interfaces"]["caps"]), len(CARDS), "CAPS", "unique")
    match(
        set(book["interfaces"]["contract"]["extra_caps"]),
        set(EXTRA),
        "CAPS",
        "contract choices",
    )
    y = book["parts"][XTAL]
    match(
        y["source"], "https://abracon.com/parametric/crystals/" + XTAL, "SOURCE", XTAL
    )
    match(
        y["parameters"],
        dict(
            frequency_hz=8000000,
            load_pf=18,
            tolerance_ppm=20,
            stability_ppm=30,
            aging_first_year_ppm=5,
        ),
        "CRYSTAL",
        XTAL,
    )
    match(
        y["limits"],
        parent["parts"]["ABM7-8.000MHZ-18-D"]["limits"],
        "CRYSTAL",
        "series limits",
    )
    for sku, (c, tol, sha) in (CARDS | EXTRA).items():
        k = ({**book["parts"], **parent["parts"]})[sku]
        near(k["parameters"]["c_f"] * 1e12, c, sku)
        near(k["parameters"]["tolerance_pct"], tol * 100, sku)
        match(k["parameters"]["tcr_ppm_per_k"], 30, "TCC", sku)
        match(k["limits"]["ta_c"], [-55, 125], "TCC", sku)
        match(k["source_sha256"], sha, "SOURCE", sku)
        match(
            k["source"],
            "https://search.kemet.com/component-documentation/download/specsheet/"
            + sku,
            "SOURCE",
            sku,
        )
        match(
            [k["pads_um"], k["body_um"], k["height_um"]],
            [[[-900, 0, 1150, 1450], [900, 0, 1150, 1450]], [2200, 1450], 880],
            "LAND",
            sku,
        )
    return book["interfaces"]["source"]


def native(exe, q, negative=False):
    proc = subprocess.run(
        [str(exe), "hdi", "-"],
        input=json.dumps(q, ensure_ascii=False).encode(),
        capture_output=True,
        timeout=35,
    )
    payload = proc.stdout or proc.stderr
    require(
        proc.returncode in (0, 1) and b"panicked" not in proc.stderr,
        "PROCESS",
        payload[:160],
    )
    ans = json.loads(payload)
    if negative:
        require(ans.get("error") and not ans.get("ok"), "MISSED", str(ans)[:140])
        return ans["error"][:120]
    require(proc.returncode == 0 and ans.get("ok") is True, "NATIVE", str(ans)[:160])
    return ans


def numeric(x, y, why, abs_tol=2e-6):
    require(
        type(x) in (int, float) and math.isclose(x, y, rel_tol=0, abs_tol=abs_tol),
        "NUMBER",
        why,
    )


def exact_copper(case, ref):
    live = read(case / "design.json")
    receipt = previous.check_manifest(case)
    match(live["key"], previous.deck_key(live["board"]), "DECK", "input")
    match(receipt["board"], live["key"], "DECK", "receipt")
    match(live["schematic"], ref["schematic"], "SHEET", "immutable")
    match(live["routes"], ref["routes"], "ROUTES", "same artwork")
    match(
        {k: v for k, v in live["board"].items() if k not in ("copper", "dielectric")},
        {k: v for k, v in ref["board"].items() if k not in ("copper", "dielectric")},
        "BOARD",
        "fixed artwork",
    )
    a = previous.projections(live, case)
    return live, [a["OSCIN"], a["OSCOUT"]]


def drift(q):
    return 55e-6 if q["design"]["schematic"]["bom"]["Y1"] == XTAL else 105e-6


def pulls(q):
    live = q["design"]
    bom = live["schematic"]["bom"]
    mpn = bom["R4"]
    require(mpn in PULLS and bom["R5"] == mpn, "PULL", "pair")
    r, sha = PULLS[mpn]
    for ref, sig in [("R4", "SCL"), ("R5", "SDA")]:
        part = next(x for x in live["board"]["parts"] if x["id"] == ref)
        match(part["mpn"], mpn, "BOM", ref)
        match(part["bind"], {"1": "VCC", "2": "I2C1_" + sig}, "PIN", ref)
        match(
            part["package"]["source"]["ref"], f"catalog:{mpn} SHA256 {sha}", "HASH", ref
        )
        for land in part["package"]["lands"].values():
            match(
                [land["size"], land["mask"], land["paste"]],
                [[950, 1450], [1050, 1550], [950, 1450]],
                "LAND",
                ref,
            )
    return r


def pin_group(d):
    chip = next(p for p in d["board"]["parts"] if p["id"] == "U2")
    mapping = {
        ("42", "43"): ("I2C1", "PB6", "PB7"),
        ("45", "46"): ("I2C1_remap", "PB8", "PB9"),
        ("21", "22"): ("I2C2", "PB10", "PB11"),
    }
    nets = d["schematic"]["nets"]
    pins = []
    for i, suffix in enumerate(("SCL", "SDA")):
        name = "I2C1_" + suffix
        selected = [pin for pin, net in chip["bind"].items() if net == name]
        match(len(selected), 1, "I2C", "controller pin")
        n = selected[0]
        match(
            sorted(nets[name]),
            sorted([f"R{i + 4}.2", f"U2.{n}", f"J3.{i + 3}"]),
            "I2C",
            "pins",
        )
        pins.append(n)
    require(tuple(pins) in mapping, "I2C", "pin pair")
    bus, clk, data = mapping[tuple(pins)]
    site = {p[0]: p[1] for p in chip["package"]["sites"]}
    match([site[k] for k in pins], [clk, data], "I2C", "port names")
    return pins, bus


def crystal(q, ans):
    gain = ans["startup_at_rated_load"]
    # Unit conversion through nS to mA/V, evaluated at matched CL, not
    # the candidate load inferred from the uncalibrated plate example.
    g = 4 * 100 * (math.tau * 8e6) ** 2 * (25e-12) ** 2 * 1000
    near(gain["gmcrit_ma_v"], g, "gm")
    near(gain["gain_ratio"], 25 / g, "gain")
    require(
        gain["gain_ok"] and gain["threshold"] == 5 and gain["mounted_startup"] is None,
        "GAIN",
        "match prerequisite",
    )
    drive = ans["drive"]
    near(drive["at_max_esr_rms_limit_ma"], 1.0, "drive threshold")
    current = q.get("test", {}).get("crystal_ma_rms")
    if current is None:
        require(
            all(drive[k] is None for k in ("corner_ok", "corner_uw", "headroom_uw")),
            "DRIVE",
            "unknown",
        )
    else:
        power = (current / 1000) ** 2 * 100 * 1e6
        near(drive["corner_uw"], power, "drive")
        near(drive["headroom_uw"], 100 - power, "drive headroom")
        match(drive["corner_ok"], current <= 1, "DRIVE", "test")
    bus = ans["bus"]
    rpull = pulls(q)
    if rpull == 1800:
        hclk, pclk, hi, lo, ccr = 8e6 / 2 * 15 / 2, 30e6, 1, 2, 25
    else:
        hclk, pclk, hi, lo, ccr = 8e6 * 5, 20e6, 9, 16, 2
    rate = pclk * (1 + drift(q)) / (ccr * (hi + lo))
    t_hi = 1e9 / rate * hi / (hi + lo)
    t_lo = 1e9 / rate * lo / (hi + lo)

    # Solve the RC charging equation by bisection at the logic thresholds.
    def crossing(level):
        left, r = 0.0, 1e6
        tau = rpull * 1.01 * 1.0055 * q["bus_pf"] * 1e-3
        for _ in range(90):
            mid = (left + r) / 2
            if 1 - math.exp(-mid / tau) > level:
                r = mid
            else:
                left = mid
        return (left + r) / 2

    tr = crossing(0.7) - crossing(0.3)
    tf = q.get("test", {}).get("fall_ns", 300.0)
    for k, expected in dict(
        pclk1_hz=pclk,
        pclk2_hz=hclk,
        hclk_hz=hclk,
        pull_ohm=rpull,
        nominal_hz=400e3,
        fast_hz=rate,
        frequency_headroom_hz=400e3 - rate,
        rise_ns=tr,
        fall_ns=tf,
        allowed_fall_ns=min(300, t_lo - 1300),
        low_margin_ns=t_lo - 1300 - tf,
        high_margin_ns=t_hi - 600 - tr,
    ).items():
        numeric(bus[k], expected, k, 1e-8)
    match(bus["rise_ok"], tr <= 300 and q["bus_pf"] <= 400, "RISE", "verdict")
    match(
        bus["edges_ok"],
        bus["rise_ok"] and t_hi - tr >= 600 and t_lo - tf >= 1300 and tf <= 300,
        "EDGE",
        "verdict",
    )
    require(
        bus["ideal_rate_ok"] is False and bus["measured_hz"] is None,
        "CLOCK",
        "rated positive corner",
    )


def verify(q, a, areas, sources):
    live = q["design"]
    match(a["parent"], live["key"], "IDENTITY", "board")
    match(a["routes_sha256"], json_hash(live["routes"]), "ROUTES", "digest")
    match(a["evidence"], sources, "SOURCE", "models")
    require(
        not a["qualified"] and not a["measured"] and a["status"] == "conditional",
        "SCOPE",
        "artwork",
    )
    match(a["conditions"]["refs"], ["C11", "C12"], "TERMINALS", "shunts")
    match(a["copper"]["nets"], ["OSCIN", "OSCOUT"], "NETS", "top layer")
    selected_pins, controller = pin_group(live)
    match(a["conditions"]["i2c"]["pins"], selected_pins, "I2C", "remap")
    match(a["conditions"]["i2c"]["pullups"], ["R4", "R5"], "I2C", "pullup")
    for index, [total, ground, change] in enumerate(a["copper"]["projections"]):
        numeric(ground, areas[index], "CAM vs vertical integral", 4.0)
        require(
            abs(total - ground) < 1e-6 and 0 <= change < 1,
            "AREA",
            "plane and convergence",
        )
    crystal(q, a)
    items = a["trials"]
    cards = CARDS | EXTRA if q.get("contract") else CARDS
    match({i["mpn"] for i in items}, set(cards), "CAPS", "trial IDs")
    match(len(items), len(cards), "CAPS", "count")
    # Enumerate independent positive/negative tolerances at both pins and
    # both er endpoints. All terms must use the same artwork and anchor.
    anchor = q["anchor"]
    h = q.get("test", {}).get("face_um", live["board"]["dielectric"][0])

    def load(ca, cb, er):
        def shifted(c, area):
            plate = 8.8541878128e-12 * er * (area * 1e-12) * 1e12
            return c + plate / (h * 1e-6) - plate / (anchor["dielectric_um"] * 1e-6)

        return anchor["stray_pf"] + 1 / (
            1 / shifted(ca, areas[0]) + 1 / shifted(cb, areas[1])
        )

    t = q.get("test", {})

    def pull(x):
        u = t["shunt_pf"]
        cm = t["motional_ff"] / 1000
        return 1e6 * cm * (18 - x) / ((u + x) * (2 * (u + 18) + cm))

    previous_part = live["schematic"]["bom"]["C11"]
    ranking = []
    for item in items:
        sku = item["mpn"]
        c, tol, _ = cards[sku]
        cap = [
            c * (1 + i * tol) * (1 + j * 0.0015) for i, j in product([-1, 1], repeat=2)
        ]
        results = [load(x, y, e) for x, y, e in product(cap, cap, q["er"])]
        nominal = load(c, c, sum(q["er"]) / 2)
        lo, hi = min(results), max(results)
        err = max(abs(lo - 18), abs(hi - 18))
        ranking.append((err, abs(nominal - 18), previous_part != sku, sku))
        numeric(item["nominal_pf"], nominal, sku)
        numeric(item["max_abs_error_pf"], err, sku)
        numeric(item["corner_pf"][0], lo, sku)
        numeric(item["corner_pf"][1], hi, sku)
        match(item["bracket"], lo <= 18 <= hi, "BRACKET", sku)
        match(item["unchanged"], sku == previous_part, "DELTA", sku)
        require(item["mounted_hz"] is None, "FREQUENCY", "not observed")
        if "motional_ff" in t:
            for i, limit in enumerate([hi, lo]):
                shift = pull(limit)
                numeric(item["pull_ppm"][i], shift, "pull", 0.001)
                numeric(
                    item["hypothetical_hse_hz"][i],
                    8e6 * (1 + shift / 1e6) * (1 + [-1, 1][i] * drift(q)),
                    "pull hz",
                    0.01,
                )
        else:
            require(
                item["pull_ppm"] is None and item["hypothetical_hse_hz"] is None,
                "PULL",
                "missing Cm",
            )
    order = [r[-1] for r in sorted(ranking)]
    match([z["mpn"] for z in items], order, "ORDER", "minimax")
    winner = order[0]
    match(a["selected"]["mpn"], winner, "PICK", "selected")
    match(a["current"]["mpn"], previous_part, "PICK", "baseline")
    match(a["changed"], winner != previous_part, "DELTA", "selected")
    for k in ["selected", "current"]:
        row = next(i for i in items if i["mpn"] == a[k]["mpn"])
        match(a[k]["corner_pf"], row["corner_pf"], "SUMMARY", k)
        match(a[k]["load_pf"], row["nominal_pf"], "SUMMARY", k)
        match(a[k]["max_abs_error_pf"], row["max_abs_error_pf"], "SUMMARY", k)
    branch = a["candidate"]
    expected = deepcopy(live["board"])
    sheet = deepcopy(live["schematic"])
    for ref in ("C11", "C12"):
        p = next(i for i in expected["parts"] if i["id"] == ref)
        p["mpn"] = sheet["bom"][ref] = winner
        p["package"]["source"]["ref"] = (
            "https://search.kemet.com/component-documentation/download/specsheet/"
            + winner
        )
    match(branch["board"], expected, "BRANCH", "two parts only")
    match(branch["schematic"], sheet, "BRANCH", "BOM")
    match(branch["routes"], live["routes"], "BRANCH", "copper")
    match(branch["key"], previous.deck_key(expected), "BRANCH", "cold physical key")
    match(branch["key"], a["candidate_key"], "BRANCH", "summary")
    require(
        not branch["qualified"]
        and not branch["measured"]
        and not branch["production"]
        and not set(branch).intersection({"physical", "regulation", "cam", "review"}),
        "BRANCH",
        "no inherited qualification",
    )
    return dict(
        key=branch["key"],
        bus_instance=controller,
        order=order,
        selected=a["selected"],
        initial=a["current"],
        drive=a["drive"],
        bus=a["bus"],
        gain=a["startup_at_rated_load"]["gain_ratio"],
    )


def fault_checks(exe, q, a, areas, sources):
    findings = {}

    def wrong_package(z):
        p = next(x for x in z["design"]["board"]["parts"] if x["id"] == "C11")
        p["package"]["height"] += 50
        z["design"]["key"] = previous.deck_key(z["design"]["board"])

    def alter(z):
        r = next(x for x in z["design"]["routes"] if x["net"] == "OSCIN")
        r["lines"].clear()

    for name, fun in {
        "missing anchor": lambda z: z.pop("anchor"),
        "unphysical anchor": lambda z: z["anchor"].update(stray_pf=0),
        "reverse bounds": lambda z: z.update(er=[5, 4]),
        "out of temperature": lambda z: z.update(ambient_c=[0, 90]),
        "missing Cm": lambda z: z.update(test=dict(shunt_pf=7)),
        "invalid C0": lambda z: z.update(test=dict(shunt_pf=8, motional_ff=10)),
        "negative current": lambda z: z.update(test=dict(crystal_ma_rms=-1)),
        "bad bus": lambda z: z.update(bus_pf=-1),
        "unknown request": lambda z: z.update(attenuate=True),
        "stale identity": lambda z: z["design"].update(key="bad"),
        "stale BOM": lambda z: z["design"]["schematic"]["bom"].update(
            C11=INITIAL.replace("160", "120")
        ),
        "wrong envelope": wrong_package,
        "open OSCIN": alter,
    }.items():
        x = deepcopy(q)
        fun(x)
        findings[name] = native(exe, x, True)
    for name, fun in {
        "qualified": lambda z: z.update(qualified=True),
        "trial omission": lambda z: z["trials"].pop(),
        "changed reference": lambda z: z["copper"]["projections"][0].__setitem__(1, 1),
        "switched order": lambda z: z["trials"].reverse(),
        "invented load": lambda z: z["selected"].update(load_pf=-1),
        "inherited review": lambda z: z["candidate"].update(review={}),
        "negative clock hidden": lambda z: z["bus"].update(ideal_rate_ok=True),
        "invented current": lambda z: z["drive"].update(corner_ok=True),
        "changed trace": lambda z: z["candidate"]["routes"].pop(),
        "stale candidate": lambda z: z.update(candidate_key="old"),
    }.items():
        x = deepcopy(a)
        fun(x)
        try:
            verify(q, x, areas, sources)
        except AuditError as e:
            findings[name] = e.code
        else:
            raise AssertionError(name)
    return findings


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--base", type=Path, default=previous.OLD)
    cli.add_argument("--package", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--exe", type=Path, required=True)
    cli.add_argument("--mutate", action="store_true")
    opts = cli.parse_args()
    out = opts.out
    out.mkdir(parents=True, exist_ok=True)
    refs = evidence(Path(os.environ.get("AIEDA_LIBRARY", "library")))
    ref, _, _ = previous.parent(opts.base)
    data = dict(executable=digest(opts.exe), qualified=False, measured=False, cases={})
    for name, folder in (("base", opts.base), ("selected", opts.package)):
        live, areas = exact_copper(folder, ref)
        q = dict(
            op="clock_margin",
            design=live,
            detail=True,
            er=[4.1, 4.1],
            anchor=dict(dielectric_um=180, stray_pf=10),
            ambient_c=[0, 75],
            bus_pf=120,
        )
        a = native(opts.exe, q)
        save(out / f"{name}.source.json", q)
        save(out / f"{name}.json", a)
        row = data["cases"][name] = verify(q, a, areas, refs)
        tiny = native(opts.exe, dict(q, detail=False))
        match(tiny, {k: a[k] for k in tiny}, "COMPACT", "summaries")
        require(
            {
                "current",
                "selected",
                "drive",
                "bus",
                "startup_at_rated_load",
                "unknown",
                "qualified",
                "measured",
            }.issubset(tiny),
            "COMPACT",
            "evidence",
        )
        row["summary_bytes"] = len(json.dumps(tiny, separators=(",", ":")).encode())
        require(row["summary_bytes"] < 2048, "COMPACT", "JSON limit")
        repeat = native(opts.exe, dict(q, design=a["candidate"]))
        verify(dict(q, design=a["candidate"]), repeat, areas, refs)
        match(repeat["changed"], False, "REPLAY", "idempotent")
        if name == "selected":
            for label, bus, ma, fall in [
                ("stress", 180, 1.1, 300),
                ("short_edge", 120, 0.8, 250),
            ]:
                trial = dict(
                    q,
                    er=[3.8, 4.4],
                    bus_pf=bus,
                    test=dict(
                        motional_ff=10, shunt_pf=5, crystal_ma_rms=ma, fall_ns=fall
                    ),
                )
                ans = native(opts.exe, trial)
                data["cases"][label] = verify(trial, ans, areas, refs)
                save(out / f"{label}.source.json", trial)
                save(out / f"{label}.json", ans)
            if opts.mutate:
                data["rejected"] = fault_checks(opts.exe, q, a, areas, refs)
    save(out / "independent.json", data)
    print(
        "MATCH",
        len(data["cases"]),
        "cases,",
        len(data.get("rejected", {})),
        "rejected, no measured qualification",
    )


if __name__ == "__main__":
    main()
