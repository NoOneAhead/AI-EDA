"""Independent ordered HSE load search, bound to a verified original MCU package."""

from argparse import ArgumentParser
from copy import deepcopy
from hashlib import sha256
from itertools import product
import json
import math
from pathlib import Path
import sys

sys.path.append("experiments")
from clock_copper_053 import artwork, project  # noqa: E402
from clock_feedback_053 import packet, one, need, wire, sha, read, FAMILY, catalogs  # noqa: E402
from clock_fitted_055 import canonical, audit  # noqa: E402
from clock_parts_052 import native  # noqa: E402
from stack_parts_051 import deck_key  # noqa: E402

EXT = "0c2b1f70d3617e629eaab602d23d9ed560b7bead57776b876c1510257e02c30a"
DEFAULT = dict(
    skew_pf=1.0, mutual_max_pf=3.0, assumed_gm_max_ms=10.0, assumed_rf_min_ohm=200000.0
)
KEYS = ["key", "board", "schematic", "routes"]


def confirm(actual, reference, label="report"):
    if isinstance(reference, dict):
        need(
            isinstance(actual, dict) and set(actual) == set(reference),
            label + " fields",
        )
        for k, v in reference.items():
            confirm(actual[k], v, label + "." + k)
    elif isinstance(reference, list):
        need(
            isinstance(actual, list) and len(actual) == len(reference),
            label + " length",
        )
        for i, (x, y) in enumerate(zip(actual, reference, strict=True)):
            confirm(x, y, label + f"[{i}]")
    elif type(reference) in {float, int}:
        need(
            type(actual) in {float, int}
            and math.isclose(actual, reference, rel_tol=3e-12, abs_tol=1e-21),
            f"{label}: {actual} != {reference}",
        )
    else:
        need(type(actual) is type(reference) and actual == reference, label)


def stationary(values):
    # N and D are quadratic in t. Find real stationary points of N/D
    # instead of testing an impedance threshold.
    def coefficients(v):
        x, y, z = v
        return x, 4 * y - 3 * x - z, 2 * (x - 2 * y + z)

    (p, q, r), (x, y, z) = [coefficients(v) for v in zip(*values, strict=True)]
    a, b, c = r * y - q * z, 2 * (r * x - p * z), q * x - p * y
    candidates = [0.0, 1.0]
    if a == 0:
        if b:
            candidates.append(-c / b)
    else:
        delta = b * b - 4 * a * c
        if delta >= 0:
            w = -0.5 * (b + math.copysign(math.sqrt(delta), b))
            if w:
                candidates.extend((w / a, c / w))
    return [t for t in candidates if 0 <= t <= 1]


def physical(cond, x, y, profile):
    h = cond["anchor"]["stray_pf"]
    skew = profile["skew_pf"]
    mutual = profile["mutual_max_pf"]
    rf = profile["assumed_rf_min_ohm"]
    need(
        0 <= mutual <= h
        and 0 <= skew <= min(min(v) for v in cond["plate_pf"])
        and 1 <= rf <= 1e10
        and cond["gm_ms"][0] <= profile["assumed_gm_max_ms"] <= 1000,
        "stress",
    )
    caps = [
        [a + b + 2 * h for a, b in zip(interval, delta, strict=True)]
        for interval, delta in zip([x, y], cond["plate_pf"], strict=True)
    ]
    limits = []
    gain = math.inf
    for a, b in product(*caps):
        offsets = {-skew, skew, max(-skew, min(skew, (b - a) * 0.5))}
        for u in offsets:
            left, right = a + u, b - u
            for split in [0, h]:
                limits.append(
                    split + 1 / (1 / (left - 2 * split) + 1 / (right - 2 * split))
                )
            for hz, gm, k in product(cond["hz"], set(cond["gm_ms"]), [0.0, 1 / rf]):

                def circuit(t):
                    # 1 A differential test. Solve KCL in complex SI units
                    # using the two-node indefinite admittance submatrix.
                    m = mutual * t
                    jw = 2j * math.pi * hz * 1e-12
                    bridge = k + jw * (m + cond["c0_max_pf"])
                    a11 = jw * (left - 2 * m) + bridge
                    a12 = -bridge
                    a21 = gm * 0.001 - bridge
                    a22 = jw * (right - 2 * m) + bridge
                    det = a11 * a22 - a12 * a21
                    dv = a22 + a12 + a11 + a21
                    return -(dv * det.conjugate()).real, abs(det) ** 2 * cond[
                        "loss_ohm"
                    ]

                roots = stationary([circuit(t) for t in (0, 0.5, 1)])
                for t in roots:
                    n, d = circuit(t)
                    gain = min(gain, n / d)
    span = [min(limits), max(limits)]
    err = max(abs(t - cond["target_pf"]) for t in span)
    return span, err, math.floor(max(gain, 0.0) * 1e6) * 1e-6


def component(design, ref):
    return one(v for v in design["board"]["parts"] if v["id"] == ref)


def assignment(design, refs):
    result = []
    for ref in refs:
        v = component(design, ref)
        need(design["schematic"]["bom"][ref] == v["mpn"], "BOM")
        result.append(dict(ref=ref, mpn=v["mpn"], bind=v["bind"]))
    return result


def change(design, refs, parts, raw):
    new = {k: deepcopy(design[k]) for k in KEYS}
    for ref, name in zip(refs, parts, strict=True):
        obj = component(new, ref)
        need(obj["package"]["source"]["ref"] == raw[obj["mpn"]]["source"], "card")
        if name != obj["mpn"]:
            need(
                ref not in new["board"]["rules"]["fixed"]
                and not set(obj["bind"].values()).intersection(new["board"]["locked"]),
                "frozen",
            )
        obj["mpn"] = name
        obj["package"]["source"]["ref"] = raw[name]["source"]
        new["schematic"]["bom"][ref] = name
    new["key"] = deck_key(new["board"])
    new["assignment"] = assignment(new, refs)
    return new


def inventory(lib, extfile, temp, pdf):
    need(
        sha(extfile) == EXT == extfile.with_suffix(".sha256").read_text().strip(),
        "extension",
    )
    ext = read(extfile)
    if pdf:
        need(sha(pdf) == one(ext["parts"].values())["source_sha256"], "vendor PDF")
    raw = {}
    timing = catalogs(lib, None)[0]
    need(
        sha(lib / "timing" / f"{FAMILY}.json") == ext["rated"]["timing_sha256"],
        "timing source",
    )
    for folder, field in [("mcu_carrier", "parent_sha256"), ("hse", "hse_sha256")]:
        path = lib / folder / "parts.json"
        need(sha(path) == ext["rated"][field], "rating")
        raw.update(read(path)["parts"])
    need(not set(ext["parts"]).intersection(raw), "ambiguous")
    raw.update(ext["parts"])
    meta = read(lib / "hse/parts.json")["interfaces"]
    names = list(meta["caps"]) + meta["contract"]["extra_caps"] + list(ext["parts"])
    cards = {}
    for name in names:
        r = raw[name]
        z = r["parameters"]
        c = z["c_f"] * 1e12
        if not 5 <= c <= 20:
            continue
        tol = z["tolerance_pct"] / 100
        v = (
            max(abs(x - z.get("tcr_ref_c", 25)) for x in temp)
            * z["tcr_ppm_per_k"]
            * 1e-6
        )
        need(
            z["dielectric"] == "C0G"
            and 0 <= tol < 1
            and 0 <= v < 1
            and r["limits"]["rated_v"] >= 3.6,
            "rating",
        )
        interval = [c * (1 + i * tol) * (1 + i * v) for i in [-1, 1]]
        cards[name] = dict(
            source=provenance(r),
            parameters=z,
            limits=r["limits"],
            pf=interval,
            tcr_reference_declared=z.get("tcr_ref_c") == 25
            and bool(z.get("tcr_condition")),
        )
    return (
        raw,
        dict(
            cards=cards,
            rated=ext["rated"],
            extension_sha256=EXT,
            controller=timing["sources"]["f0"],
        ),
        meta,
        timing,
    )


def provenance(row):
    return dict(
        url=row["source"],
        locator=row.get("locator"),
        pdf_sha256=row.get("source_sha256"),
    )


def setup(package, extfile, pdf, stress):
    d, identity = packet(package)
    audit(d, required=True)
    # Independently reconstruct copper union and terminal order from Gerber
    # before using the higher precision section integral for ordered ranking.
    art = project(d, *artwork(package))
    t = d["timing"]
    cfg = t["conditions"]
    design = {k: d[k] for k in KEYS}
    need(deck_key(d["board"]) == d["key"], "initial board")
    lib = Path("library")
    raw, ev, meta, timing = inventory(lib, extfile, cfg["ambient_c"], pdf)
    expected = t["contract"]["crystal"]
    osc = one(
        v for v in d["board"]["parts"] if v["mpn"] in meta["contract"]["crystals"]
    )
    need(osc["mpn"] == expected, "installed crystal")
    crystal = raw[expected]
    ev["crystal"] = provenance(crystal)
    q = crystal["parameters"]
    lim = crystal["limits"]
    ppm = sum(q[k] for k in ["tolerance_ppm", "stability_ppm", "aging_first_year_ppm"])
    nets = [v["name"] for v in art]
    refs = [v["shunt"] for v in art]
    proj = t["copper"]["projections"]
    face = cfg["test"]["face_um"]
    need(
        face == d["laminate"]["face_um"]
        and cfg["er"] == [d["laminate"]["face_er"]] * 2,
        "laminate",
    )
    plate = [
        sorted(
            8.8541878128e-6
            * er
            * a[1]
            * (1 / face - 1 / cfg["anchor"]["dielectric_um"])
            for er in cfg["er"]
        )
        for a in proj
    ]
    resistance = sum(wire(d, n, cfg["ambient_c"][1]) for n in nets)
    b = d["board"]
    frozen = [
        i in b["rules"]["fixed"] or name in b["locked"] or b["ground"] in b["locked"]
        for i, name in zip(refs, nets, strict=True)
    ]
    args = {k: cfg[k] for k in ["anchor", "er", "ambient_c", "test", "bus_pf"]}
    conditions = dict(
        **args,
        dielectric_um=b["dielectric"][0],
        nets=nets,
        parts=assignment(d, refs),
        frozen=frozen,
        controller=FAMILY,
        crystal=expected,
        projections=proj,
        plate_pf=plate,
        wire_ohm=resistance,
        loss_ohm=lim["esr_max_ohm"] + resistance,
        target_pf=q["load_pf"],
        hz=[q["frequency_hz"] * (1 + s * ppm * 1e-6) for s in [-1, 1]],
        gm_ms=[timing["hse"]["gm_min_ma_v"], stress["assumed_gm_max_ms"]],
        c0_max_pf=lim["c0_max_pf"],
        threshold=meta["oscillator"]["required_gain_above"],
    )
    req = dict(
        op="clock_margin",
        design=design,
        contract=True,
        detail=True,
        shunt_pair=stress,
        **args,
    )
    return req, conditions, ev, raw, identity


def outcome(req, cond, ev, raw):
    d = req["design"]
    refs = [p["ref"] for p in cond["parts"]]
    old = [p["mpn"] for p in cond["parts"]]
    cards = ev["cards"]
    rows = []
    for x, y in product(cards, repeat=2):
        span, err, g = physical(cond, cards[x]["pf"], cards[y]["pf"], req["shunt_pair"])
        edits = [a != b for a, b in zip([x, y], old, strict=True)]
        targetable = all(
            cards[k]["tcr_reference_declared"] for k in [x, y]
        ) and not any(i and j for i, j in zip(edits, cond["frozen"], strict=True))
        rows.append(
            dict(
                parts=[x, y],
                load_pf=span,
                error_pf=err,
                gain_lower=g or None,
                above_conditional_threshold=g > cond["threshold"],
                changes=sum(edits),
                eligible=targetable,
            )
        )
    rows.sort(
        key=lambda row: (
            row["error_pf"],
            -(row["gain_lower"] or 0),
            row["changes"],
            row["parts"],
        )
    )
    current = one(r for r in rows if r["parts"] == old)

    def dominates(a, b):
        x, y = a["gain_lower"] or 0, b["gain_lower"] or 0
        e, f = a["error_pf"], b["error_pf"]
        return (x >= y and e < f) or (x > y and e <= f)

    eligible = [v for v in rows if v["eligible"]]
    front = [v for v in eligible if not any(dominates(t, v) for t in eligible)]
    usable = [v for v in front if v["above_conditional_threshold"]]
    win = next(
        (v for v in usable if current["eligible"] and dominates(v, current)), None
    )
    trade = next((v for v in usable if v["error_pf"] < current["error_pf"]), None)
    proposal = win or trade
    decision = "conditional_dominance" if win else "pareto_only" if trade else "retain"
    out = dict(
        schema="OrderedShuntSearch/1",
        op=req["op"],
        ok=True,
        status="conditional",
        parent=d["key"],
        routes_sha256=sha256(canonical(d["routes"])).hexdigest(),
        profile=req["shunt_pair"],
        current=current,
        compared=len(rows),
        eligible=len(eligible),
        pareto=front,
        proposal=proposal,
        decision=decision,
        applied=False,
        qualified=False,
        measured=False,
        production=False,
        unknown=[
            "fitted_parasitics",
            "oscillator_transfer",
            "startup",
            "electrical_drive",
            "frequency",
            "bus_service",
        ],
    )
    if req["detail"]:
        out.update(
            conditions=cond,
            evidence=ev,
            trials=rows,
            scope="Level 1 shunt search only. Full anchor allocation for load. Conditional small-signal lower ratio uses only the specified mutual, RF and gm assumptions at rated frequencies. Missing TCR reference uses historical 25 C for comparison only. No mounted oscillator, timing or certification result.",
        )
        if proposal:
            proposed = change(d, refs, proposal["parts"], raw)
            restored = change(proposed, refs, old, raw)
            need({k: restored[k] for k in KEYS} == {k: d[k] for k in KEYS}, "rollback")
            out["branch"] = dict(
                design=proposed,
                restore=dict(
                    key=restored["key"],
                    assignment=restored["assignment"],
                    board_sha256=sha256(canonical(restored["board"])).hexdigest(),
                    schematic_sha256=sha256(
                        canonical(restored["schematic"])
                    ).hexdigest(),
                ),
                verified=[
                    "board_compile",
                    "route_drc",
                    "schematic_terminals",
                    "pin_roles",
                    "rollback_recompile",
                ],
                requires_fresh=[
                    "installed_clock",
                    "electrical",
                    "power",
                    "thermal",
                    "CAM",
                    "assembly",
                    "delivery",
                ],
            )
    return out


def negatives(answer, reference):
    edits = {
        "parent": lambda x: x.update(parent="unrelated"),
        "projection": lambda x: x["conditions"]["plate_pf"][0].__setitem__(0, 0),
        "reordered": lambda x: x["trials"].reverse(),
        "overclaim": lambda x: x.update(qualified=True),
        "wrong_rf": lambda x: x["profile"].update(assumed_rf_min_ohm=1),
        "gain": lambda x: x["current"].update(gain_lower=10),
        "fake_adoption": lambda x: x.update(applied=True),
        "weakened_threshold": lambda x: x["conditions"].update(threshold=0),
        "source_drift": lambda x: x["evidence"].update(extension_sha256="bad"),
    }
    if answer.get("branch"):
        edits.update(
            fabricated_parent=lambda x: x["branch"]["restore"].update(
                board_sha256="other"
            ),
            stale_design=lambda x: x["branch"]["design"].update(key=x["parent"]),
            changed_routes=lambda x: x["branch"]["design"]["routes"].pop(),
            pin_order=lambda x: x["branch"]["design"]["assignment"].reverse(),
            stale_bom=lambda x: x["branch"]["design"]["schematic"].update(bom={}),
        )
    failed = []
    for name, edit in edits.items():
        bad = deepcopy(answer)
        edit(bad)
        try:
            confirm(bad, reference)
        except ValueError:
            failed.append(name)
        else:
            raise AssertionError(name)
    return failed


def run(a):
    geometry = None
    if a.board_profile:
        from clock_capsules_056 import solve

        geometry = solve(a.package)
        profile = read(a.board_profile)
        need(
            set(profile) == (set(DEFAULT) - {"mutual_max_pf"}) | {"extra_pf"},
            "board pressure keys",
        )
        extra = profile.pop("extra_pf")
        need(
            type(extra) in {int, float} and math.isfinite(extra) and extra >= 0,
            "external mutual pressure",
        )

        def compose(stage):
            from decimal import Decimal, ROUND_CEILING

            value = Decimal(str(extra)) + Decimal(str(geometry["ceilings_pf"][stage]))
            return float(value.quantize(Decimal("0.000001"), rounding=ROUND_CEILING))

        profile["mutual_max_pf"] = compose("after")
    else:
        profile = read(a.profile) if a.profile else DEFAULT.copy()
    need(
        set(profile) == set(DEFAULT)
        and all(type(n) in {int, float} and math.isfinite(n) for n in profile.values()),
        "profile",
    )
    req, cond, ev, raw, identity = setup(a.package, a.extension, a.vendor_pdf, profile)
    expected = outcome(req, cond, ev, raw)
    summary = {
        k: expected[k]
        for k in [
            "decision",
            "current",
            "proposal",
            "compared",
            "eligible",
            "pareto",
            "profile",
        ]
    }
    summary.update(
        identity=identity,
        checker=sha(Path(__file__)),
        native_checked=False,
        applied=False,
        measured=False,
    )
    if geometry is not None:
        need(geometry["identity"] == identity, "different geometry source")
        control = dict(req, shunt_pair=dict(profile, mutual_max_pf=compose("before")))
        previous = outcome(control, cond, ev, raw)
        fixed = [v["parts"] for v in [expected["current"], expected["proposal"]] if v]

        def compare(out):
            return [
                one(t for t in out["trials"] if t["parts"] == parts) for parts in fixed
            ]

        summary["copper"] = dict(
            geometry=geometry,
            profile_sha256=sha(a.board_profile),
            extra_pf=extra,
            before=compare(previous),
            after=compare(expected),
        )
    if a.request:
        with a.request.open("x", encoding="utf8") as f:
            json.dump(req, f, ensure_ascii=False, allow_nan=False)
    if a.exe:
        live = native(a.exe, req)
        confirm(live, expected)
        summary.update(
            native_checked=True,
            exe=sha(a.exe),
            report_sha256=sha256(canonical(live)).hexdigest(),
        )
        if geometry is not None:
            confirm(native(a.exe, control), previous)
        light = dict(req, detail=False)
        confirm(native(a.exe, light), outcome(light, cond, ev, raw))
        if live.get("branch"):
            trial = live["branch"]["design"]
            retry = dict(req, design=trial)
            upd = dict(cond, parts=trial["assignment"])
            confirm(native(a.exe, retry), outcome(retry, upd, ev, raw))
            summary["candidate_replayed"] = trial["key"]
            if trial["assignment"][0]["mpn"] != trial["assignment"][1]["mpn"]:
                legacy = {k: v for k, v in retry.items() if k != "shunt_pair"}
                summary["legacy_rejected_mixed"] = native(a.exe, legacy, True)
        frozen = deepcopy(req)
        fixed = frozen["design"]["board"]["rules"]["fixed"]
        fixed.append(cond["parts"][0]["ref"])
        frozen["design"]["board"]["rules"]["fixed"] = sorted(set(fixed))
        locked = frozen["design"]["board"]["locked"]
        locked.append(cond["nets"][1])
        frozen["design"]["board"]["locked"] = sorted(set(locked))
        frozen["design"]["key"] = deck_key(frozen["design"]["board"])
        locked_report = native(a.exe, frozen)
        confirm(
            locked_report, outcome(frozen, dict(cond, frozen=[True, True]), ev, raw)
        )
        need(
            not locked_report.get("branch") and locked_report["decision"] == "retain",
            "frozen edit",
        )
        summary["frozen_replay"] = locked_report["parent"]
        # Verify a possible strict improvement on a deliberately wider-tolerance
        # variant. Synthetic variants never enter the public-board score.
        refs = [v["ref"] for v in cond["parts"]]
        worse = next(
            (
                t
                for t in reversed(expected["trials"])
                if t["eligible"]
                and t["error_pf"] > expected["current"]["error_pf"]
                and (t["gain_lower"] or 0) < (expected["current"]["gain_lower"] or 0)
            ),
            None,
        )
        if worse:
            synthetic = change(req["design"], refs, worse["parts"], raw)
            work = dict(req, design=synthetic)
            computed = native(a.exe, work)
            confirm(
                computed,
                outcome(work, dict(cond, parts=synthetic["assignment"]), ev, raw),
            )
            summary["synthetic"] = dict(
                key=synthetic["key"], decision=computed["decision"]
            )
        fixtures = {
            "mutual": lambda q: q["shunt_pair"].update(
                mutual_max_pf=q["anchor"]["stray_pf"] + 1
            ),
            "gm": lambda q: q["shunt_pair"].update(assumed_gm_max_ms=0),
            "rf": lambda q: q["shunt_pair"].update(assumed_rf_min_ohm=-1),
            "cross_design": lambda q: q["design"].update(key="stale"),
            "swap": lambda q: q["design"].update(assignment=cond["parts"][::-1]),
            "wrong_contract": lambda q: q.update(contract=False),
            "edited_cap_source": lambda q: component(q["design"], refs[1])["package"][
                "source"
            ].update(ref="forged"),
            "altered_bom": lambda q: q["design"]["schematic"]["bom"].update(
                {refs[0]: "unrelated"}
            ),
            "fabricated": lambda q: q["shunt_pair"].update(measured=True),
        }
        bad = {}
        for name, fn in fixtures.items():
            example = deepcopy(req)
            fn(example)
            bad[name] = native(a.exe, example, True)
        summary["native_rejected"] = bad
    else:
        live = expected
    summary["rejected"] = negatives(live, expected)
    return summary


if __name__ == "__main__":
    cli = ArgumentParser()
    cli.add_argument("--package", type=Path, required=True)
    cli.add_argument(
        "--extension", type=Path, default=Path("library/timing/shunts.json")
    )
    source = cli.add_mutually_exclusive_group()
    source.add_argument("--profile", type=Path)
    source.add_argument("--board-profile", type=Path)
    cli.add_argument("--vendor-pdf", type=Path)
    cli.add_argument("--exe", type=Path)
    cli.add_argument("--request", type=Path)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    summary = run(args)
    with args.out.open("x", encoding="utf8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False, allow_nan=False)
    print(
        summary["identity"]["revision"][:8],
        summary["decision"],
        summary["current"],
        summary["proposal"],
        summary["native_checked"],
    )
