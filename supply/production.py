"""Manufacturing scenarios with explicitly supplied panel and fee schedules."""

from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path
import re
from io_supply import tables, load, sha, digest, check, board_bom


def money(v):
    return str(v.quantize(D("0.000001"), rounding=ROUND_HALF_UP))


def measure(project, parts):
    folder = Path(project["folder"])
    bom = board_bom(folder, parts, dnp=project.get("dnp", []))
    fitted = {r["ref"]: r["mpn"] for r in bom if not r["dnp"]}
    m = load(folder / "manifest.json")
    dr = folder / "PTH.drl"
    check(m["sha256"][dr.name] == sha(dr.read_bytes()), "drill evidence")
    drills = dr.read_text(encoding="utf8")
    source = (folder / "source.board").read_text(encoding="utf8")
    w, h = map(D, re.search(r"rect\(([\d.]+)mm,\s*([\d.]+)mm\)", source).groups())
    s = load(folder / "stackup.json")
    a = load(folder / "quality.json")
    check(w * h * 1000000 == a["board_area_um2"], "area mismatch")
    place = [r for r in tables(folder / "placement.csv") if r["Ref"] in fitted]
    check(all(x["Mount"] in ("SMT", "THT") for x in place), "mount type")

    def minimum(key):
        values = [
            int(D(x) * 1000)
            for x in re.findall(r"^.*?\b" + key + r"=([\d.]+)mm", source, re.M)
        ]
        return min(values)

    tools = [int(D(x) * 1000) for x in re.findall(r"^T\d+C([\d.]+)", drills, re.M)]
    return dict(
        width_mm=str(w),
        height_mm=str(h),
        area_mm2=str(w * h),
        layers=len(s["layers"]),
        thickness_um=s["height"],
        copper_um=[v["copper"] for v in s["layers"]],
        rule_width_um=minimum("width"),
        rule_gap_um=minimum("gap"),
        drill_min_um=min(tools, default=None),
        holes=len(re.findall(r"^X", drills, re.M)),
        vias=a["vias"],
        parts=len(fitted),
        smt_joints=sum(
            parts[fitted[row["Ref"]]]["pins"] for row in place if row["Mount"] == "SMT"
        ),
        tht_parts=sum(r["Mount"] == "THT" for r in place),
        kinds=len(set(fitted.values())),
        assembly_sides=len({r["Side"] for r in place}),
        stencils=len({r["Side"] for r in place if r["Mount"] == "SMT"}),
        footprints={
            k: sum(parts[v]["package"] == k for v in fitted.values())
            for k in sorted({parts[v]["package"] for v in fitted.values()})
        },
        routed_um=a["trace_length_um"],
        manifest=digest(m),
    )


def produce(project, parts, rules, currency):
    m = measure(project, parts)
    qty = project["quantity"]
    check(
        type(qty) == int
        and qty > 0
        and rules["currency"] == currency
        and rules["source"]
        and rules["vendor"],
        "production context",
    )

    def fee(k):
        a = D(rules[k])
        check(a.is_finite() and a >= 0, "invalid rate " + k)
        return a

    w, h = map(D, (m["width_mm"], m["height_mm"]))
    gap = fee("spacing_mm")
    x, y = fee("panel_w_mm"), fee("panel_h_mm")

    def fit(w, h):
        return int((x + gap) // (w + gap)) * int((y + gap) // (h + gap))

    per = max(fit(w, h), fit(h, w)) if rules["rotate"] else fit(w, h)
    check(per > 0, "board too large for panel")
    panels = (qty + per - 1) // per
    options = project.get("process", {})
    finish = options.get("finish", "HASL")
    features = options.get("special", [])
    check(len(set(features)) == len(features), "duplicate processes")
    board = (
        fee("panel_base")
        + m["layers"] * fee("panel_layer")
        + sum(max(t - 35, 0) for t in m["copper_um"]) * fee("panel_copper_um")
    )
    if m["thickness_um"] != 1600:
        board += fee("panel_thickness_extra")
    if min(m["rule_width_um"], m["rule_gap_um"]) < 150 or (
        m["drill_min_um"] is not None and m["drill_min_um"] < 250
    ):
        board += fee("panel_fine")
    board += fee("finish_" + finish) + sum(fee("special_" + s) for s in features)
    if options.get("controlled_impedance"):
        board += fee("panel_impedance")
    assembly = qty * (
        fee("joint") * m["smt_joints"]
        + fee("through") * m["tht_parts"]
        + fee("placement") * m["parts"]
    )
    setup = (
        fee("setup") * m["assembly_sides"]
        + fee("stencil") * m["stencils"]
        + fee("feeder") * m["kinds"]
        + fee("engineering")
    )
    special = sum(
        fee("package_" + k) * count * qty
        for k, count in m["footprints"].items()
        if "package_" + k in rules
    )
    values = dict(
        pcb=money(board * panels + qty * m["holes"] * fee("hole")),
        setup=money(setup),
        assembly=money(assembly + special),
    )
    basis = digest([m, qty, options, rules["vendor"], currency])
    estimate = dict(
        status="estimate",
        geometry=m,
        model="uniform-panel-1",
        assumptions=rules,
        process=options,
        quantity=qty,
        capacity=per,
        panels=panels,
        utilization=money(w * h * qty / (panels * x * y)),
        basis=basis,
        **values,
    )
    estimate["total"] = money(sum(map(D, values.values())))
    if "historical_quote" in project:
        quote = project["historical_quote"]
        check(
            quote["source"]
            and quote["date"]
            and quote["basis"] == basis
            and D(quote["total"]) > 0,
            "quote identity",
        )
        estimate.update(
            status="historical",
            historical_quote=quote,
            model_total=estimate["total"],
            total=money(D(quote["total"])),
        )
    return estimate
