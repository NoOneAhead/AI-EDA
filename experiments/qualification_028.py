"""Bind original inputs, computations and limits without a user-provided qualification flag."""

from complete_028 import *
from cycles_027 import scenario
from fault_028 import coupled
from boundaries_028 import tree


def report(p, sensor_current=0.0025):
    s = read(p / "system.json")
    r = s["requirements"]
    a = read(p / "report.json")
    f = read(p / "faults.json")["result"]
    v = read(p / "rating.json")["result"]
    board = read(p / "erc.json")
    long = read(O / "E/long.json")
    runlist = a["rows"]
    samples = read(p / "points.json")
    monitor = read(end(p / "cases/graph-24-1") / "request.json")["monitor"]
    rails = []
    requests = []
    for key, _ in records():
        base = p / "cases" / key
        q = read(end(base) / "request.json")
        requests.append(q)
        y = read(end(base) / "result.json")
        rail = tree(
            y["cycle"]["ledger"]["branches"]["drive_supply"], q["bus_v"], sensor_current
        )
        rails.append(dict(id=key, request=rail, result=run(rail)))
    save(p / "tree.json", rails)
    mechanics = read(p / "mechanical.json")
    g = read(p / "power/cam/physical.json")
    c = read(p / "control/cam/physical.json")
    bp, bc = s["boards"]
    chain = s["links"]
    totals = read(p / "samples.json")["summary"]
    e = dict(
        note="See evidence index. Runs model coverage and failure outcomes independently.",
        inputs=dict(
            id=r["id"],
            basis=r["basis"],
            ambient_c=min(
                read(end(p / "cases" / x["name"]) / "heat-input.json")["conditions"][
                    "ambient_c"
                ]
                for x in runlist
            ),
            convection_w_m2k=read(end(p / "cases/graph-24-1") / "heat-input.json")[
                "conditions"
            ]["h_w_m2k"],
            clock=1 / requests[0]["stop_s"],
            dead_ns=min(
                e[1] * 1e9
                for q in requests
                for leg in q["phases"]
                for e in leg["edges"]
            ),
            nominal=requests[0]["bus_v"],
            min=min(x["bus_v"] for x in requests),
            max=max(x["bus_v"] for x in requests),
            acquire_s=monitor["boundary"]["acquisition_us"] * 1e-6,
            peak_envelope=max(
                x["amps"]
                for x in read(end(p / "cases/graph-24-1") / "heat-input.json")[
                    "conditions"
                ]["flows"]
            ),
            emf=max(abs(leg["emf_v"]) for leg in requests[0]["phases"])
            / max(abs(leg["emf_v"]) for leg in scenario(0)["phases"]),
        ),
        sample=dict(
            **totals,
            matched_peak=max(abs(x["phase_error_a"]) for x in samples),
            worst_lsb=max(abs(x["settling_lsb"]) for x in samples),
            min_width_s=min(x["width_s"] for x in samples),
            bandwidth=min(z["bandwidth"] for z in runlist),
            cm_outside=sum(x["cm_misses"] for x in runlist),
            blind_s=max(z["max_blind_s"] for z in runlist),
            combined_rate=totals["combined"] / 1080,
            simultaneous_rate=totals["simultaneous"] / 360,
        ),
        grid=dict(
            rise=max(
                max(x["history"]["metrics"]["rise_k"] for x in runlist), max(a["mesh"])
            ),
            span=a["span"],
            density=max(x["history"]["metrics"]["peak_a_mm2"] for x in runlist),
            peak_v=max(x["peak"] for x in runlist),
            bad_closures=sum(not x["history"]["converged"] for x in runlist),
            heat=max(x["history"]["metrics"]["heat_w"] for x in runlist),
            drop=max(x["history"]["metrics"]["max_drop_v"] for x in runlist),
        ),
        operation=dict(
            rms=max(long["rated"]["rms_a"]),
            peak=max(long["rated"]["peak_a"]),
            pulse=max(long["pulse"]["continuous_dwell_s"]),
            dc=max(long["dc"]["continuous_dwell_s"]),
            periods=round(long["rated"]["seconds"] * 50),
            pulse_max=max(long["pulse"]["peak_a"]),
            energy=read(O / "E/regeneration.json")[0]["input_j"],
            surge=max(
                x["peak_v"]
                for x in read(O / "E/regeneration.json")
                if x["source"] == "E" and x["option"] == "single" and x["repeats"] == 5
            ),
            one=read(O / "E/regeneration.json")[0]["peak_v"],
        ),
        supply=dict(
            bad=sum(x["result"]["summary"]["status"] != "PASS" for x in rails),
            min_margin=min(x["result"]["summary"]["margin_a"] for x in rails),
            external=int("JP" in bp["bom"]),
        ),
        fault=dict(
            failed=f["summary"]["counts"].get("FAIL", 0),
            unknown=f["summary"]["counts"].get("UNKNOWN", 0),
            common=len(f["common"]),
            rating=v["summary"]["counts"].get("FAIL", 0),
            incomplete=v["summary"]["counts"].get("UNKNOWN", 0),
        ),
        layout=dict(
            width=max(g["size_um"][0], c["size_um"][0]) / 1000,
            height=max(g["size_um"][1], c["size_um"][1]) / 1000,
            layers=[g["layers"], c["layers"]],
            boards=len(board["boards"]),
            mated=mechanics["mated"],
            count=sum(z["parts"] for z in board["boards"]),
            nets=sum(z["nets"] for z in board["boards"]),
            missing=sum(z["required"] + z["nc"] - z["pads"] for z in board["boards"]),
            nc=sum(z["nc"] for z in board["boards"]),
            required=sum(z["required"] for z in board["boards"]),
            unresolved=len(mechanics["placeholder_values"]),
            clashes=len(mechanics["screw_clearance_violations"]),
            holes=len(mechanics["holes"]),
            drill_sides=len(set(g["copper_um"] + c["copper_um"])),
            cam_errors=sum(
                read(p / name / "readback.json")["copper"]["status"] != "consistent"
                for name in ["power", "control"]
            ),
        ),
    )
    e["inputs"]["clock"] = round(e["inputs"]["clock"], 6)
    e["inputs"]["dead_ns"] = round(e["inputs"]["dead_ns"], 6)
    worst = max(samples, key=lambda x: abs(x["settling_lsb"]))
    e["chain"] = {k: abs(v) for k, v in worst["budget_a"].items()}
    spec = dict(r)
    rules = []

    def bind(k, mod, cat, op, u, ptr, **kw):
        rules.append(binding(k, mod, cat, op, u, "facts", "/" + ptr, **kw))

    for key, path, unit in [
        ("nominal_v", "nominal", "V"),
        ("min_v", "min", "V"),
        ("max_v", "max", "V"),
        ("hz", "clock", "Hz"),
        ("ambient_c", "ambient_c", "C"),
        ("convection_w_m2k", "convection_w_m2k", "W/m2/K"),
        ("external_dead_ns", "dead_ns", "ns"),
        ("bus_envelope_a", "peak_envelope", "A"),
        ("external_emf_factor", "emf", "ratio"),
    ]:
        bind(key, "boundary", "domain", "equal", unit, "inputs/" + path)
    for key in ["id", "basis"]:
        bind(key, "record", "metadata", "equal", "text", "inputs/" + key, hard=False)
    for key, mod, cat, method, unit, path in [
        ("rise_k", "thermal", "temperature", "max", "K", "grid/rise"),
        ("density_a_mm2", "power", "density", "max", "A/mm2", "grid/density"),
        (
            "sensor_accuracy_a",
            "sampling",
            "accuracy",
            "max",
            "A",
            "sample/matched_peak",
        ),
        ("acquire_s", "sampling", "aperture", "max", "s", "inputs/acquire_s"),
        ("rms_a", "power", "rated", "max", "A", "operation/rms"),
        ("peak_a", "power", "current", "max", "A", "operation/peak"),
        ("peak_s", "power", "dwell", "min", "s", "operation/pulse"),
        ("max_width_mm", "mechanical", "frame", "max", "mm", "layout/width"),
        ("max_height_mm", "mechanical", "frame", "max", "mm", "layout/height"),
        ("board_count", "mechanical", "boards", "equal", "count", "layout/boards"),
    ]:
        bind(key, mod, cat, method, unit, path)
    bind("regeneration_j", "storage", "energy", "equal", "J", "energy_request")
    e["energy_request"] = read(O / "E/E-1-single.json")["request"]["pulses"][0]["j"]
    for j in range(2):
        bind(
            "layers",
            "manufacture",
            "stack",
            "equal",
            "count",
            f"layout/layers/{j}",
            label="layers/" + str(j),
        )
    load_models = {
        (len(q["phases"]), leg["load_h"], leg["load_ohm"])
        for q in requests
        for leg in q["phases"]
    }
    if len(load_models) == 1 and all(
        math.isfinite(leg["emf_v"]) for q in requests for leg in q["phases"]
    ):
        n, l, res = next(iter(load_models))
        if n == 3 and all(q["op"] in ("periodic", "three_phase") for q in requests):
            e["load"] = (
                f"three-phase floating RL, {l * 1e3:g} mH {res:g} ohm, constant finite-horizon back EMFs"
            )
    if {q["mpn"] for q in requests} == {"CSD18540Q5B"} and all(
        bp["bom"][leg + str(i)] == "CSD18540Q5B"
        for i in range(3)
        for leg in ("QH", "QL")
    ):
        e["switch"] = "silicon N-channel"
    if (
        all(
            v["first"] == 1 and v["last"] == geom["layers"]
            for geom in (g, c)
            for drills in geom["drills"].values()
            for v in drills
        )
        and len(set(g["copper_um"] + c["copper_um"])) == 2
    ):
        e["process"] = "through vias, two copper weights"
    bind("load", "boundary", "domain", "equal", "spec", "load")
    bind(
        "switch",
        "power",
        "device",
        "equal",
        "spec",
        "switch",
        source="CSD18540Q5B datasheet + assembly contract",
    )
    bind(
        "process",
        "manufacture",
        "stack",
        "equal",
        "spec",
        "process",
        condition="drill spans and copper thicknesses across pair, vendor capability checked separately",
    )
    for k, m in [
        ("encoder", "control"),
        ("communication", "control"),
        ("io", "control"),
        ("frozen", "mechanical"),
        ("qualification", "hardware"),
        ("cost", "commercial"),
        ("reliability", "hardware"),
    ]:
        bind(
            k,
            m,
            "review",
            "unsupported",
            "spec",
            "unavailable",
            hard=k not in ("cost", "reliability"),
        )
    for k, value, mod, cat, method, u, path in [
        ("vds_screen", 58, "power", "voltage", "max", "V", "grid/peak_v"),
        ("thermal_span", 0.5, "thermal", "convergence", "max", "K", "grid/span"),
        ("unclosed", 0, "thermal", "feedback", "max", "count", "grid/bad_closures"),
        ("settling", 0.5, "sampling", "settling", "max", "LSB", "sample/worst_lsb"),
        ("continuous", 0.25e-6, "sampling", "window", "min", "s", "sample/min_width_s"),
        ("min_bw", 100000, "sampling", "bandwidth", "min", "Hz", "sample/bandwidth"),
        (
            "joint",
            1,
            "sampling",
            "observability",
            "min",
            "fraction",
            "sample/combined_rate",
        ),
        (
            "triplet",
            1,
            "sampling",
            "simultaneous",
            "min",
            "fraction",
            "sample/simultaneous_rate",
        ),
        ("cm", 0, "sampling", "common", "max", "steps", "sample/cm_outside"),
        ("adc_concurrent", 3, "sampling", "ADC", "min", "S/H", "unchecked"),
        ("trips", 0, "protection", "response", "max", "count", "fault/failed"),
        ("undecided", 0, "protection", "uncertain", "max", "count", "fault/unknown"),
        (
            "single_fault",
            0,
            "protection",
            "dependencies",
            "max",
            "count",
            "fault/common",
        ),
        ("ratings", 0, "protection", "rating", "max", "count", "fault/rating"),
        ("soa_proof", 0, "protection", "rating", "max", "count", "fault/incomplete"),
        ("mount", 4, "mechanical", "mechanics", "min", "holes", "layout/holes"),
        ("mate", 20, "mechanical", "interface", "equal", "pairs", "layout/mated"),
        ("guard", 0, "mechanical", "clearance", "max", "hits", "layout/clashes"),
        ("fit", 0, "mechanical", "height", "equal", "conflicts", "unchecked"),
        ("placeholder", 0, "manufacture", "part", "max", "count", "layout/unresolved"),
        ("readback", 0, "manufacture", "CAM", "max", "count", "layout/cam_errors"),
        ("required", 0, "manufacture", "open", "max", "count", "layout/missing"),
        ("vendor", 1, "manufacture", "audit", "min", "approval", "unchecked"),
        ("physical", 1, "hardware", "lab", "min", "report", "unchecked"),
        ("internal", 0, "aux", "source", "max", "rails", "supply/external"),
        ("aux_demand", 0, "aux", "power_tree", "max", "violations", "supply/bad"),
        ("startup", 1, "aux", "startup", "min", "evidence", "unchecked"),
        (
            "bus_limit",
            3.3 * 28.7 / 38.7 * 11,
            "storage",
            "storage",
            "max",
            "V",
            "operation/one",
        ),
        (
            "repeated",
            3.3 * 28.7 / 38.7 * 11,
            "storage",
            "storage",
            "max",
            "V",
            "operation/surge",
        ),
    ]:
        spec[k] = value
        causes = (
            [dict(root=n, artifact="facts", pointer="/chain/" + n) for n in e["chain"]]
            if k == "settling"
            else []
        )
        bind(
            k,
            mod,
            cat,
            method,
            u,
            path,
            source="v0.28 study and inherited limits",
            hard=k != "repeated",
            causes=causes,
        )
    extra = []
    if (p / "hotspot/report.json").exists():
        h = p / "hotspot"
        assert read(h / "system.json") == s
        extra = [h / name for name in ("report.json", "points.json", "samples.json")]
        z = read(extra[0])
        rr = z["rows"]
        e["hotspot"] = dict(
            span=z["span"],
            rise=max([*z["mesh"], *(x["history"]["metrics"]["rise_k"] for x in rr)]),
            density=max(x["history"]["metrics"]["peak_a_mm2"] for x in rr),
            peak=max(x["peak"] for x in rr),
            joint=z["points"]["combined"] / 1080,
            triplet=z["points"]["simultaneous"] / 360,
            blind=max(x["max_blind_s"] for x in rr),
            unclosed=sum(not x["history"]["converged"] for x in rr),
        )
        for orig, key in [
            ("thermal_span", "span"),
            ("rise_k", "rise"),
            ("density_a_mm2", "density"),
            ("vds_screen", "peak"),
            ("joint", "joint"),
            ("triplet", "triplet"),
            ("unclosed", "unclosed"),
        ]:
            b = next(z for z in rules if z["key"] == orig)
            rules.append(
                dict(
                    b,
                    id="hotspot/" + orig,
                    condition="second local refinement at warmest terminal in preceding solution",
                    pointer="/hotspot/" + key,
                )
            )
    closure = read(O / "closure.json")
    extra.append(O / "closure.json")
    e["feedback"] = dict(
        peak=max(
            closure[x.relative_to(O).as_posix()]["worst_stress_v"]
            for x in (p, p / "hotspot")
            if (x / "report.json").exists()
        )
    )
    bind(
        "vds_screen",
        "power",
        "voltage",
        "max",
        "V",
        "feedback/peak",
        label="all_iterations/vds_screen",
        condition="all cold, hot and mesh iterations",
    )
    e["connected"] = board["ok"]
    spec["integration"] = True
    bind(
        "integration",
        "assembly",
        "system",
        "equal",
        "bool",
        "connected",
        requires=[x["id"] for x in rules if x["hard"]],
        source="integrated release evidence",
    )
    for b in rules:
        module = b["module"]
        if module in ("power", "thermal"):
            b.update(
                parts=[x for x in bp["bom"] if x.startswith(("QH", "QL", "QIN"))],
                ports=["BUS", "GND"],
                model="PSS Coss curves + table normalization and local terminal grid",
            )
        if module == "sampling":
            b.update(
                parts=["A0", "A1", "A2", "MC"],
                ports=["AMP0", "AMP1", "AMP2"],
                model="phase shunt, pole and exact two-capacitor S/H",
            )
        if module == "protection":
            b.update(
                parts=["K0", "K1", "K2", "KT", "POR", "KE", "KL"],
                ports=["TRIP", "INHIBIT"],
                model="dynamic fault and conditional SOA",
            )
        if module == "aux":
            b.update(parts=["PS5", "PS12", "REG", "UREG"], ports=["VDRV", "V33", "V5"])
        if module == "storage":
            b.update(parts=["CBUS", "QIN", "DIR"], ports=["VIN", "BUS"])
    sources = [
        p / k
        for k in [
            "system.json",
            "erc.json",
            "mechanical.json",
            "points.json",
            "samples.json",
            "report.json",
            "tree.json",
            "rating.json",
            "faults.json",
            "power/readback.json",
            "control/readback.json",
        ]
    ] + [O / "E/long.json", O / "E/regeneration.json", O / "E/E-1-single.json"]
    q = verify(
        spec,
        dict(facts=e, index={x.as_posix(): sha(x) for x in sources + extra}),
        rules,
    )
    save(p / "requirements.json", q)
    v = run(q)
    save(p / "verification.json", v)
    print(p, e["grid"], v["summary"])
    return q, v


def main():
    reports = []
    for d in [O / "F", O / "F/revised"]:
        coupled(d)
        q, v = report(d)
        reports.append(
            dict(path=d.as_posix(), result=v["summary"], facts=q["evidence"]["facts"])
        )
    save(O / "compare.json", reports)
    save(P / "qualify.json", q)
    save(P / "assembly.json", read(d / "system.json"))
    save(P / "regen.json", read(O / "E/F-1-single.json")["request"])
    save(P / "repair.json", read(O / "F/branches.json")["history"][0]["request"])
    save(P / "record.json", read(O / "E/records/pulse.json")["request"])
    save(O / "verification.json", v)


if __name__ == "__main__":
    main()
