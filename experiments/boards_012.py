"""Real jobs. This driver submits requirements only. All design edits are Rust actions."""

import json, os, sys, tempfile, time, math
from pathlib import Path
from hashlib import sha256
from importlib.metadata import version
import boards_011 as b
from boards_011 import run, save, load, ROOT, DESIGNS, SUPPLY, B2
from verify_011 import verify, core, gerber
from cross_011 import compare
from reference_010 import sweep
from verify_080 import quantity
import shapely as geo

if not b.EXE.exists() and (ROOT / "dist/aieda.exe").exists():
    b.EXE = ROOT / "dist/aieda.exe"
if os.environ.get("AIEDA_EXE"):
    b.EXE = Path(os.environ["AIEDA_EXE"]).resolve()
OUT = ROOT / "output/v0.12.0"
EX = ROOT / "examples/jobs"
REPAIR = ROOT / "output/v0.11.0/repair"
LOCK = dict(budget=dict(beam=6, parameters=5000000, candidates=1))
BOX = dict(stress="reference_box", supply_v=[4.95, 5.05])


def job(root, **q):
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "request.json"
        save(p, q)
        return run("design_job", root, p)


def sealed(root):
    def obj(id):
        raw = (root / "objects" / id).read_bytes()
        assert sha256(raw).hexdigest() == id
        record = json.loads(raw)
        if "binding_ref" in record:
            record.update(obj(record["binding_ref"]))
        return record

    history = sorted((root / "revisions").glob("*.json"))
    last = sha256((root / "job.json").read_bytes()).hexdigest()
    for n, file in enumerate(history, 1):
        record = load(file)
        assert record["seal"] == sha256(record["head"].encode()).hexdigest()
        h = json.loads(record["head"])
        assert h["parent_revision"] == last and h["rev"] == n
        last = record["seal"]
    if h.get("best"):
        st = next(t for t in h["states"] if t["id"] == h["best"])
        return h, obj(st["spec"]), obj(st["evidence"])
    return h, {}, {}


def probes(nets):
    return dict(required_probes=nets)


def task(name):
    return dict(source=DESIGNS[name].read_text(encoding="utf-8"))


def analog(c=1):
    intent = load(ROOT / "examples/intent/sensor_gain.intent")
    intent.update(
        parts=dict(catalog="qualified", reference="REF3433IDBVR"), tolerance="corners"
    )
    intent["board"] = dict(
        size={1: ["46mm", "36mm"], 2: ["68mm", "50mm"], 4: ["84mm", "60mm"]}[c],
        layers=2 if c == 1 else 4,
    )
    nets = ["VIN", "GND", "VCC", "VREF", "IN", "OUT"] + [
        f"CH{j}_{k}" for j in range(2, c + 1) for k in ["IN", "OUT"]
    ]
    return dict(
        intent=intent,
        synthesis=LOCK,
        channels=c,
        goals=[
            dict(metric="current", max=0.01, unit="A"),
            dict(metric="drop", max=0.01, unit="V"),
        ],
        manufacturing=dict(
            profile="economy", finish="ENIG", quantity=100, supply=SUPPLY
        ),
        requirements=dict(**BOX, **probes(nets)),
        objectives=["cash", "vias", "length_um"],
    )


def mcu():
    m = load(ROOT / "examples/intent/stm32.intent")
    del m["board"]["locations"]
    holes = [
        dict(at=[x, y], id="H" + str(i + 1), type="NPTH", diameter=2600, guard=6000)
        for i, (x, y) in enumerate(
            [(4000, 4000), (54000, 4000), (4000, 44000), (54000, 44000)]
        )
    ]
    return dict(
        intent=m,
        synthesis=dict(budget=dict(candidates=1)),
        mechanical=dict(holes=holes),
        manufacturing=dict(finish="ENIG", quantity=10),
        requirements=probes(["GND", "VCC", "VIN", "NRST"]),
        protect=["OSCIN", "OSCOUT", "SPI1_SCK", "DEBUG_SWCLK"],
    )


def industrial(margin):
    a = analog()
    for key in ["goals", "channels"]:
        a.pop(key)
    row = load(B2 / "search.json")["candidates"][0]["trace"]["parts"]
    a["intent"]["parts"]["allow"] = sorted(set(v["mpn"] for v in row.values()))
    a["manufacturing"]["profile"] = "conservative"
    a.update(
        freeze=dict(parts=["J1", "J2"]),
        source=(REPAIR / "source.board").read_text(encoding="utf-8"),
        goals=[
            dict(
                metric="edge_um",
                min=margin,
                unit="um",
                condition="extra project margin",
            )
        ],
    )
    a["requirements"].update(probes(["VIN", "GND", "VCC", "VREF", "IN", "REF", "OUT"]))
    return a


def shortage(name):
    a = analog()
    policy = dict(allow_estimates=True)
    if name == "regulator":
        policy["max_days"] = 60
    snapshot = load(ROOT / "output/v0.10.0/faults" / name / "snapshot.json")
    a["manufacturing"].update(
        supply=dict(SUPPLY, snapshot=snapshot, policy=policy), quantity=50
    )
    a["requirements"] = dict(BOX, allow_rebind=True)
    return a


def cases():
    for p in ["economy", "fine"]:
        yield (
            "tiny-" + p,
            dict(
                task("mcu"),
                manufacturing=dict(profile=p),
                freeze=dict(parts=["J1", "J2", "J3"]),
            ),
        )
    for v in [25, 50, 100]:
        yield "edge-" + str(v), industrial(v)
    for name, nets in [
        ("mcu", ["VCC", "GND", "SDA", "SCL"]),
        ("stm32", ["VIN", "GND", "V33", "NRST", "SDA", "SCL"]),
        ("stm32-4", ["VIN", "GND", "V33", "NRST", "SDA", "SCL"]),
        ("f405", ["GND", "V33", "VEXT", "NRST", "SDA", "SCL"]),
    ]:
        protect = [
            "HSE_IN",
            "HSE_OUT",
            "DM",
            "DP",
            "OSC_IN",
            "OSC_OUT",
            "SCK",
            "SCK_SRC",
            "SWCLK",
            "UPDI",
        ]
        yield (
            "probe-" + name,
            dict(
                task(name),
                requirements=probes(nets),
                protect=protect,
                budget=dict(ms=180000),
                freeze=dict(parts=["J1", "J2", "J3"]) if name == "mcu" else {},
            ),
        )
    trade = industrial(0)
    trade.update(
        variants=[
            dict(rows=2, cols=2, method="route"),
            dict(rows=3, cols=3, rotation=90, method="route"),
            dict(rows=2, cols=3, method="vcut"),
        ],
        objectives=["total_usd", "production"],
    )
    yield "panel-search", trade
    for c in [1, 2, 4]:
        yield "adc-" + str(c), analog(c)
    yield "controller", mcu()
    for key in ["capacitor", "amplifier", "regulator", "resistor"]:
        yield "stock-" + key, shortage(key)


def stress_check(spec, intent):
    # Reconstruct axes using the independent validator and readback of actual component bindings.
    ref = load(
        ROOT / "library/options/electrical" / (intent["stress"]["reference"] + ".json")
    )
    axes = intent["stress"]["axes"]
    assert len(axes) == 5
    for part in axes:
        binding = spec["trace"]["parts"][part["id"]]
        assert binding["mpn"] == part["mpn"]

    def signs(mask):
        return [
            quantity(p["value"]) * (1 + (1 if mask & (1 << j) else -1) * p["tolerance"])
            for j, p in enumerate(axes)
        ]

    case = spec["intent"]
    context = (
        None,
        signs,
        None,
        quantity(case["output"]["load"]),
        quantity(case["rail"]),
    )
    result = []
    for mode, r in zip(
        ["nominal_reference", "actual"], intent["stress"]["sweeps"], strict=True
    ):
        z = sweep(case, context, ref, mode)
        z.pop("fail_map_b64_zlib")
        for k in ["samples", "failed", "rail_crossings"]:
            assert z[k] == r[k]
        for i, key in enumerate(["gain", "bias", "cutoff"]):
            assert math.isclose(
                z["worst"][key]["margin"],
                r["worst_margin"][i],
                rel_tol=1e-9,
                abs_tol=1e-10,
            ), (key, r, z)
        result.append(z)
    return result


def topology(folder):
    # Morphological opening, performed on decoded copper at nominal registered coordinates.
    attrs = load(folder / "job.gbrjob")["FilesAttributes"]
    result = {}
    for layer in attrs:
        if "Copper" not in layer["FileFunction"]:
            continue
        shapes = []
        for row in gerber(folder / layer["Path"], layer["FileFunction"]):
            s, r = core(row)
            shapes.append(s.buffer(r, quad_segs=16) if r else s)
        area = geo.union_all(shapes, grid_size=0.01)
        radius = 0.5 * load(folder / "profile.json")["limits"]["width"] - 0.5
        inner = area.buffer(-radius)
        splits = lambda v: sum(g.area >= 1 for g in geo.get_parts(v))
        result[layer["Path"]] = dict(
            area_mm2=area.area / 1e6,
            components=splits(area),
            eroded_components=splits(inner),
            radius_um=radius,
            opening_loss_mm2=area.difference(inner.buffer(radius)).area / 1e6,
        )
    return dict(
        summary=result,
        scope="Nominal union/erosion only. Boundary rounding, same-net connectivity and etch variation need review. Does not certify minimum neck or copper slivers.",
    )


def audit(root, name, r, inp):
    jobdir = root / "jobs" / name
    h, s, e = sealed(jobdir)
    first = h["states"][0]

    def get(obj):
        record = load(jobdir / "objects" / obj)
        if "binding_ref" in record:
            record.update(load(jobdir / "objects" / record["binding_ref"]))
        return record

    first_on_board = next(
        (v for v in h["states"] if v["metrics"].get("dfm") is not None), first
    )
    original = get(first_on_board["evidence"])
    tests = original.get("manufacturing", {}).get("plan", {})
    log = dict(
        summary=r,
        initial=first["metrics"],
        before=first_on_board["metrics"],
        after=e["metrics"],
        unknown=e.get("missing_inputs"),
        original_coverage=tests.get("summary"),
        actions=[
            dict(
                id=v["id"],
                parent=v["parent"],
                kind=v["kind"],
                error=v["error"],
                quality=v["quality"],
                improved=v.get("improved"),
                cost=v["cost"],
            )
            for v in h["states"]
        ],
        screening=original.get("screening", {}),
        initial_supply=original.get("manufacturing", {}).get("cost", {}).get("supply"),
    )
    if name == "panel-search":
        log["pareto"] = h["pareto"]
        log["comparison"] = [
            dict(
                id=t["id"],
                cost=t["metrics"].get("total_usd"),
                production=t["metrics"].get("production"),
                quality=t["quality"],
                reuse=t["reuse"],
            )
            for t in h["states"]
        ]
    if name.startswith("tiny-"):
        assert (
            first["metrics"]["dfa"] == 2
            and first["metrics"]["assembly_um"]
            == load(ROOT / "output/v0.11.0/history.json")[
                name.replace("tiny-", "mcu-")
            ]["dfa"]["margins"]["assembly_gap"]
        )
    if name.startswith("probe-"):
        total = {"mcu": 7, "stm32": 45, "stm32-4": 45, "f405": 124}[name[6:]]
        assert (
            tests["summary"]["required"] == total
            and tests["summary"]["accessible"] == 0
        )
    if not r.get("candidate"):
        log["unresolved"] = e.get("analysis", {}).get(
            "intent_error", e.get("error", e.get("diagnostics", [])[:1])
        )
        return log
    dest = root / "cam" / name
    log["cold"] = (
        job(jobdir, op="export", out=str(dest))
        if not dest.exists()
        else job(jobdir, op="verify")
    )
    log["native"] = run("manufacturing_verify", dest)
    log["cross"] = compare(dest)
    log["decoded"] = verify(dest, sha256(s["source"].encode()).hexdigest())
    plan = load(dest / "dft.json")
    assert set(inp.get("requirements", {}).get("required_probes", [])) <= {
        p["net"] for p in plan["points"]
    } - set(plan["missing"])
    assert not set(inp.get("protect", [])) & {
        p["net"] for p in plan["points"] if p["pin"].startswith("TPM")
    }
    if name.startswith("probe-"):
        assert plan["summary"]["required"] == total
    log["tested"] = [x["net"] for x in plan["points"]]
    log["deferred"] = plan["missing"]
    for p in inp.get("freeze", {}).get("parts", []):
        assert original["graph"]["bindings"][p] == e["graph"]["bindings"][p]
    if name.startswith("edge-"):
        assert load(dest / "pins.json") == load(REPAIR / "pins.json")
        for k in ["holes", "fiducials", "test"]:
            assert (
                load(dest / "ir.json")["mechanical"][k]
                == load(REPAIR / "ir.json")["mechanical"][k]
            )
        assert e["metrics"]["edge_um"] >= int(name.split("-")[1])
        assert first["metrics"]["edge_um"] == 0
        log["erosion"] = topology(dest)
        log["dimensions"] = e["dimensions"]
    if name == "controller":
        log["firmware"] = {k: s["trace"][k] for k in ("mux", "headers", "clock")}
        assert len(load(dest / "ir.json")["mechanical"]["holes"]) == 4
        assert any(
            v["id"] == "firmware" and v["status"] == "unknown" for v in e["constraints"]
        )
    if s.get("intent") and s["intent"]["function"] != "mcu":
        audit = e["analysis"]["intent"]
        log["channels"] = audit["replicas"]
        log["sweep"] = audit["supply_sweep"]
        log["corners"] = len(audit["corners"])
        assert log["corners"] == 32 and all(x["in_mask"] for x in audit["corners"])
        log["stress"] = stress_check(s, audit)
        if name.startswith("stock-"):
            before = get(first_on_board["spec"])["trace"]["parts"]
            log["changed_mpn"] = {
                k: [v["mpn"], s["trace"]["parts"][k]["mpn"]]
                for k, v in before.items()
                if v["mpn"] != s["trace"]["parts"][k]["mpn"]
            }
            assert (
                log["changed_mpn"]
                and not e["manufacturing"]["cost"]["supply"]["shortages"]
            )
    return log


def engineering(root, names=()):
    records = {}
    report = root / "engineering.json"
    if report.exists():
        records = load(report)["cases"]
    for name, inp in cases():
        if names and name not in names:
            continue
        d = root / "jobs" / name
        q = dict(
            op="create",
            input=inp,
            run=True,
            first=name != "panel-search",
            steps=36 if name.startswith("stock-") else 24,
        )
        if name in ["adc-1", "adc-2", "adc-4", "controller"] and root == OUT:
            save(EX / (name + ".json"), q)
        if d.exists():
            assert load(d / "objects" / load(d / "job.json")["input"]) == inp
            r = job(d, op="inspect")
        else:
            r = job(d, **q)
        print(
            name,
            r.get("status"),
            bool(r.get("candidate")),
            r.get("reason"),
            r.get("used"),
            flush=True,
        )
        records[name] = audit(root, name, r, inp)
        save(
            report,
            dict(
                engine="0.12.0",
                scope="model candidates only",
                gerbonara=version("gerbonara"),
                shapely=version("shapely"),
                cases=records,
            ),
        )
    return records


if __name__ == "__main__":
    engineering(Path(sys.argv[1]) if len(sys.argv) > 1 else OUT, sys.argv[2:])
