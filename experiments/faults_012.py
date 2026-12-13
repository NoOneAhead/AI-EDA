"""Blind injection. The independent witness is never sent to the planner."""

import json, sys, tempfile, re, math, os
from pathlib import Path
from copy import deepcopy
from collections import Counter
from hashlib import sha256
from boards_012 import (
    ROOT,
    OUT,
    DESIGNS,
    REPAIR,
    SUPPLY,
    B2,
    load,
    save,
    run,
    job,
    sealed,
    verify,
    task,
)

SOURCE = DESIGNS["B2opt"].read_text(encoding="utf-8")
BASE = load(B2 / "search.json")["candidates"][0]
LOCKED = (REPAIR / "source.board").read_text(encoding="utf-8")
DEFAULT = task("mcu")["source"]
DC = dict(op="dc", select=["v:OUT"])
AC = dict(op="ac", out="OUT", start=0.001, stop=20000, points=241)
SIM = [dict(id="dc", query=DC), dict(id="ac", query=AC)]
LIMITS = [
    dict(metric="dc.v:OUT", min=1.6, max=1.7, unit="V"),
    dict(metric="ac.peak", min=2.05, max=2.18, unit="V/V"),
    dict(metric="ac.high_3db_hz", min=140, max=175, unit="Hz"),
]
PI = [dict(id="pi", query=BASE["physical"]["thermal"]["request"])]


def changed(ref, mpn, src=SOURCE):
    s, c = re.subn(
        "(?m)^" + ref + r' = device\("[^"]+"\)', f'{ref} = device("{mpn}")', src
    )
    assert c == 1
    return s


def si(net):
    return dict(
        op="signal",
        net=net,
        driver_ohm=25,
        load_ohm=100000,
        load_f=5e-12,
        swing_v=3.3,
        rise_s=1e-9,
        gap_um=300,
        plating_um=20,
        terms_ohm=[0, 22, 33],
    )


def inject():
    rows = {}

    def case(
        key, roots, *, src=SOURCE, witness=None, domains=1, category="open", **options
    ):
        assert key not in rows
        data = dict(source=src, **options)
        rows[key] = (
            data,
            roots.split(),
            domains,
            "witness" if witness else category,
            witness,
        )

    def part(key, ref, bad, roots, **options):
        original = BASE["trace"]["parts"][ref]["mpn"]
        gate = dict(
            simulations=SIM,
            goals=LIMITS,
            substitutions=[
                dict(
                    part=ref,
                    allow=[original, "ERA6AEB103V"]
                    if ref.startswith("R")
                    else [original],
                )
            ],
        )
        gate.update(options)
        case(key, roots, src=changed(ref, bad), witness=dict(source=SOURCE), **gate)

    part("gain-resistor", "R3", "ERA6AEB104V", "ac.peak")
    part("feedback-amplitude", "R4", "ERA6AEB473V", "ac.peak")
    part("offset-positive", "R2", "ERA6AEB473V", "dc.v:OUT")
    part("offset-negative", "R1", "ERA6AEB473V", "dc.v:OUT")
    part("bandwidth", "C6", "C0805C102J5GACTU", "ac.high_3db_hz")
    part("missing-mpn", "R2", "UNKNOWN-MPN", "E_DEVICE E_CATALOG E_IO E_PART E_MPN")
    part(
        "socket-mismatch",
        "U2",
        "TSW-103-07-G-D",
        "E_PIN E_MODEL E_NET E_ROLE E_TERMINAL E_PAD E_DEVICE",
    )
    part(
        "wrong-pinout",
        "U1",
        "TLV9002IDR",
        "E_PIN E_MODEL E_NET E_ROLE E_TERMINAL E_PAD E_DEVICE",
    )
    part(
        "disallowed-binding",
        "C6",
        "C0805C103F5GACTU",
        "binding/C6",
        requirements=dict(bindings=dict(C6=BASE["trace"]["parts"]["C6"]["mpn"])),
    )
    case(
        "missing-pullup",
        "E_ERC_PULLUP E_ERC E_NET E_OPEN E_TERMINAL",
        src=DEFAULT.replace("use K = Pull(VCC, SCL)", ""),
    )
    case(
        "missing-bypass",
        "E_ERC_BYPASS E_BYPASS E_DECOUPLE",
        src=re.sub(r"(?m)^C1 = device.*\n", "", SOURCE)
        .replace("bypass C1.1 = U1.IN", "")
        .replace(",C1.1", "")
        .replace(",C1.2", ""),
        witness=dict(source=SOURCE),
    )
    case(
        "input-overvoltage",
        "E_ERC_VOLTAGE E_VOLTAGE E_SUPPLY",
        src=SOURCE.replace("source(5V)", "source(9V)"),
        category="incompatible",
    )
    case(
        "model-gap",
        "simulations/full E_MODEL E_MISSING",
        src=DEFAULT,
        simulations=[dict(id="full", query=DC)],
        category="insufficient",
    )
    case(
        "connector-overlap",
        "E_OVERLAP E_EDGE",
        src=DEFAULT.replace("27mm, 15mm", "3mm, 15mm"),
        category="incompatible",
    )
    case(
        "routing-wall",
        "E_PATH E_ROUTE E_BLOCK E_UNROUTED E_KEEP E_PLANE",
        src=SOURCE + "keepout route 0mm,0mm,46mm,36mm\n",
        category="incompatible",
    )
    case(
        "frozen-courtyard",
        "courtyard",
        src=DEFAULT,
        freeze=dict(parts=["M_U", "M_C", "K_R", "D_R"]),
        category="incompatible",
    )
    case(
        "hole-washer",
        "E_MECHANICAL E_HOLE E_MANUFACTURING E_DRC E_EDGE",
        src=LOCKED.replace('"at":[42000,4000]', '"at":[4000,4000]'),
        category="incompatible",
    )
    case(
        "reference-gap",
        "physical/ref E_MODEL",
        physical=[dict(id="ref", query=si("OUT"))],
        category="insufficient",
    )
    case(
        "rail-drop",
        "pi.max_drop_v",
        physical=PI,
        goals=[dict(metric="pi.max_drop_v", max=1e-10)],
        category="incompatible",
    )
    case(
        "thermal-budget",
        "pi.rise_k",
        physical=PI,
        goals=[dict(metric="pi.rise_k", max=1e-5)],
        category="incompatible",
    )
    case(
        "annular-ring",
        "via_spec",
        manufacturing=dict(profile="conservative"),
        witness=dict(source=LOCKED),
    )
    case(
        "mask-bridge",
        "mask",
        manufacturing=dict(mask_um=450),
        witness=dict(manufacturing={}),
    )
    case(
        "mask-expansion",
        "mask",
        manufacturing=dict(mask_um=0),
        witness=dict(manufacturing={}),
    )
    case(
        "stencil-scale",
        "stencil",
        manufacturing=dict(paste_ppm=10000),
        witness=dict(manufacturing={}),
    )
    case(
        "stencil-offset",
        "stencil",
        manufacturing=dict(paste={"R1.1": dict(offset=[500, 0])}),
        witness=dict(manufacturing={}),
    )
    case(
        "silk-pad",
        "legend_missing",
        src=LOCKED,
        manufacturing=dict(
            marks=[dict(at=load(REPAIR / "ir.json")["parts"][0]["at"], text="TEXT")]
        ),
        witness=dict(manufacturing={}),
    )
    for p in ["economy", "fine"]:
        case(
            "assembly-" + p,
            "courtyard",
            src=DEFAULT,
            manufacturing=dict(profile=p),
            witness=dict(source="@tiny-" + p),
        )
    case(
        "probe-ground",
        "required_probes",
        requirements=dict(required_probes=["GND"]),
        witness=dict(source=LOCKED),
    )
    case(
        "probe-no-stub",
        "required_probes",
        requirements=dict(required_probes=["OUT"]),
        protect=["OUT"],
        category="incompatible",
    )
    case(
        "height-overrun",
        "height",
        manufacturing=dict(height_max=1200),
        category="incompatible",
    )
    for k in ["machine", "registration", "topology", "height"]:
        case(
            "missing-" + k,
            k + " dfa/" + k + " dfm/" + k,
            requirements=dict(known=[k]),
            category="insufficient",
        )
    case(
        "unmodeled-goal",
        "fixture_force",
        goals=[dict(metric="fixture_force", max=1)],
        category="insufficient",
    )
    case(
        "no-field-budget",
        "budget_exhausted",
        budget=dict(physics=0),
        physical=PI,
        category="insufficient",
    )
    case(
        "no-search-budget",
        "budget_exhausted",
        budget=dict(actions=0),
        category="insufficient",
    )
    case(
        "no-model-budget",
        "budget_exhausted",
        budget=dict(simulations=0),
        simulations=SIM,
        category="insufficient",
    )
    case(
        "obsolete-lock",
        "E_MANUFACTURING E_DIGEST E_PROFILE",
        manufacturing=dict(profile_sha256="obsolete"),
        category="insufficient",
    )
    for k in ["amplifier", "regulator", "resistor"]:
        snap = load(ROOT / "output/v0.10.0/faults" / k / "snapshot.json")
        policy = dict(allow_estimates=True)
        if k == "regulator":
            policy["max_days"] = 60
        case(
            "shortage-" + k,
            "supply",
            manufacturing=dict(
                supply=dict(SUPPLY, snapshot=snap, policy=policy), quantity=50
            ),
        )
    cash = dict(quantity=50, supply=SUPPLY)
    case(
        "purchase-limit",
        "availability",
        manufacturing=cash,
        goals=[dict(metric="cash", max=0)],
        category="incompatible",
    )
    case(
        "vendor-filter",
        "supply",
        manufacturing=dict(
            cash,
            supply=dict(SUPPLY, policy=dict(allow_estimates=True, vendors=["JLCPCB"])),
        ),
    )
    case(
        "blocked",
        "supply",
        manufacturing=dict(
            cash,
            supply=dict(
                SUPPLY, policy=dict(allow_estimates=True, blocked=["TLV9002IDR"])
            ),
        ),
    )
    # Cross-domain faults include both independent defects and changes that trade one gate for another.
    part(
        "gain-and-mask",
        "R3",
        "ERA6AEB104V",
        "ac.peak mask",
        domains=2,
        manufacturing=dict(mask_um=400),
    )
    part(
        "offset-and-paste",
        "R1",
        "ERA6AEB473V",
        "dc.v:OUT stencil",
        domains=2,
        manufacturing=dict(paste_ppm=10000),
    )
    part(
        "pole-and-mask",
        "C6",
        "C0805C102J5GACTU",
        "ac.high_3db_hz mask",
        domains=2,
        manufacturing=dict(mask_um=400),
    )
    part(
        "vendor-and-power",
        "R4",
        "ERA6AEB473V",
        "supply ac.peak",
        domains=2,
        manufacturing=dict(
            cash,
            supply=dict(
                SUPPLY, policy=dict(allow_estimates=True, blocked=["ERA6AEB473V"])
            ),
        ),
    )
    case(
        "mask-and-probe",
        "mask required_probes",
        domains=2,
        manufacturing=dict(mask_um=350),
        requirements=dict(required_probes=["IN", "VREF"]),
        witness=dict(source=LOCKED, manufacturing={}),
    )
    case(
        "mask-and-frozen",
        "courtyard mask",
        domains=2,
        src=DEFAULT,
        freeze=dict(parts=["M_U", "M_C", "K_R", "D_R"]),
        manufacturing=dict(mask_um=600),
        category="incompatible",
    )
    case(
        "assembly-and-probe",
        "courtyard required_probes",
        domains=2,
        src=DEFAULT,
        requirements=dict(required_probes=["VCC", "GND"]),
        witness=dict(source="@probe-mcu"),
    )
    case(
        "edge-and-rail",
        "edge_um pi.max_drop_v",
        domains=2,
        src=LOCKED,
        goals=[dict(metric="edge_um", min=100), dict(metric="pi.max_drop_v", max=2e-6)],
        physical=PI,
    )
    case(
        "probe-and-branch",
        "required_probes",
        domains=2,
        requirements=dict(required_probes=["IN", "OUT"]),
        protect=["IN"],
        category="incompatible",
    )
    case(
        "probe-and-length",
        "required_probes length_um",
        domains=2,
        requirements=dict(required_probes=["OUT", "VREF", "VIN", "GND"]),
        goals=[dict(metric="length_um", max=165000)],
    )
    case(
        "probe-and-si",
        "required_probes physical/edge",
        domains=2,
        requirements=dict(required_probes=["OUT"]),
        physical=[dict(id="edge", query=si("IN"))],
        category="insufficient",
    )
    case(
        "added-stub",
        "required_probes",
        src=task("stm32-4")["source"],
        domains=2,
        requirements=dict(required_probes=["SDA"]),
        physical=[dict(id="si", query=si("SDA"))],
        goals=[dict(metric="si.branches", max=0)],
        category="incompatible",
    )
    case(
        "stock-and-package",
        "E_PIN E_NET E_PART E_DEVICE E_MODEL E_ROLE E_PAD E_TERMINAL",
        domains=2,
        src=changed("U2", "TSW-102-07-G-D"),
        manufacturing=cash,
        simulations=SIM,
        goals=LIMITS,
        requirements=dict(bindings=dict(U2="TLV9002IDR")),
        witness=dict(source=SOURCE),
    )
    case(
        "bypass-and-placement",
        "E_BYPASS E_DISTANCE E_DECOUPLE E_CHECK E_OVERLAP E_EDGE E_POSITION E_TARGET E_POSE",
        domains=2,
        src=SOURCE + "pose C1 = 42mm,4mm,0\n",
        witness=dict(source=SOURCE),
    )
    case(
        "price-and-gain",
        "availability ac.peak",
        domains=2,
        src=changed("R3", "ERA6AEB104V"),
        substitutions=[dict(part="R3", allow=["ERA6AEB473V"])],
        manufacturing=cash,
        simulations=SIM,
        goals=LIMITS + [dict(metric="cash", max=0.01)],
        category="incompatible",
    )
    case(
        "budget-and-tolerance",
        "availability ac.high_3db_hz E_TARGET",
        domains=2,
        src=changed("C6", "C0805C104J5RACTU"),
        manufacturing=cash,
        simulations=SIM,
        goals=LIMITS + [dict(metric="cash", max=0.1)],
        category="incompatible",
    )
    for name, (data, _, _, kind, w) in rows.items():
        if kind != "witness":
            continue
        if name in ["gain-and-mask", "offset-and-paste", "pole-and-mask"]:
            w.update(manufacturing={})
        if name == "vendor-and-power":
            # The injected SKU also supplies the input leg. A price correction alone cannot clear this block.
            rows[name] = (data, ["supply", "ac.peak"], 2, "open", None)
    return rows


def direct(root, data):
    # A separate set of process and circuit measurements on a witness, never a job search.
    src = root / "witness.board"
    value = data["source"]
    if value.startswith("@"):
        value = (root.parent / "cam" / value[1:] / "source.board").read_text(
            encoding="utf-8"
        )
    src.write_text(value, encoding="utf-8", newline="\n")
    res = run("manufacture", src, dict(data.get("manufacturing", {}), detail=True))
    assert (
        res["dfm"]["counts"].get("error", 0) == 0
        and res["dfa"]["counts"].get("error", 0) == 0
    )
    assert all(x["severity"] not in ["error", "unsupported"] for x in res["issues"])
    if data.get("manufacturing", {}).get("supply"):
        assert res["cost"]["supply"]["cost"]
    if data.get("requirements", {}).get("required_probes"):
        plan = run(
            "manufacture",
            src,
            dict(data.get("manufacturing", {}), op="dft", detail=True),
        )["plan"]
        assert set(data["requirements"]["required_probes"]) <= {
            p["net"] for p in plan["points"]
        }
    for ref, mpn in data.get("requirements", {}).get("bindings", {}).items():
        assert f'{ref} = device("{mpn}")' in value
    measures = {}
    for v in data.get("simulations", []):
        d = run("sim", src, v["query"])
        assert d["status"] == "pass"
        measures.update({v["id"] + "." + k: x for k, x in d["metrics"].items()})
    for g in data.get("goals", []):
        assert (
            g.get("min", -math.inf) <= measures[g["metric"]] <= g.get("max", math.inf)
        )
    return sha256(src.read_bytes()).hexdigest()


def experiment(root, save_at, only=()):
    rows = inject()
    result = {}
    for key, (data, expected, domains, kind, witness) in rows.items():
        if only and key not in only:
            continue
        with tempfile.TemporaryDirectory(dir=root) as temp:
            here = Path(temp)
            case = here / "candidate"
            initial = sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
            check = direct(here, dict(data, **witness)) if witness else None
            job(case, op="create", input=data)
            baseline = case / "objects" / load(case / "job.json")["input"]
            before = baseline.read_bytes()
            assert sha256(before).hexdigest() == baseline.name
            r = job(case, op="run", first=True, steps=9)
            h, s, e = sealed(case)
            states = h["states"]
            first = states[0] if states else {}
            base = load(case / "objects" / first["evidence"]) if first else {}
            causes = [x["root"] for x in base.get("diagnostics", [])]
            if r["status"] == "budget_exhausted":
                causes.append("budget_exhausted")
            accepted = "candidate" in r
            wrong = False
            original = load(case / "objects" / load(case / "job.json")["input"])
            assert baseline.read_bytes() == before
            if accepted:
                assert job(case, op="verify")["match"]
                assert all(c["status"] == "pass" for c in e["constraints"] if c["hard"])
                dest = here / "cam"
                job(case, op="export", out=str(dest))
                verify(dest, sha256(s["source"].encode()).hexdigest())
                if witness:
                    direct(
                        here, dict(data, source=s["source"], manufacturing=s["process"])
                    )
                wrong = kind in ("incompatible", "insufficient") or len(states) < 2
            oldhard = first.get("quality", {})
            assert not oldhard.get("eligible"), (key, causes, r)
            resolved = bool(accepted and not wrong)
            new = sorted({x["root"] for x in e.get("diagnostics", [])} - set(causes))
            entry = dict(
                trials=[
                    dict(
                        kind=t["kind"],
                        metrics={
                            k: v
                            for k, v in t["metrics"].items()
                            if k
                            in [
                                "si.branches",
                                "si.delay_s",
                                "si.cost_v",
                                "pi.max_drop_v",
                                "length_um",
                                "accessible",
                                "cash",
                                "ac.peak",
                                "ac.high_3db_hz",
                                "dc.v:OUT",
                                "dfm",
                                "dfa",
                            ]
                        },
                        failures=[
                            c["id"]
                            for c in load(case / "objects" / t["evidence"])[
                                "constraints"
                            ]
                            if c["hard"] and c["status"] != "pass"
                        ],
                    )
                    for t in states
                ],
                category=kind,
                domains=domains,
                expected=expected,
                roots=causes,
                error=first.get("error"),
                initial=initial,
                witness=check,
                initial_hard=oldhard,
                matched=bool(set(expected) & set(causes)),
                actions=max(0, len(states) - 1),
                changed=[x["kind"] for x in states[1:]],
                failed=sum(x["quality"]["eligible"] == False for x in states[1:]),
                protected=baseline.read_bytes() == before,
                status=r["status"],
                quality=r.get("quality"),
                resolved=resolved,
                accepted=accepted,
                false_accept=wrong,
                new=new,
            )
            print(
                key,
                kind,
                int(resolved),
                entry["actions"],
                entry["matched"],
                causes[:4],
                str(first.get("error"))[:32],
                flush=True,
            )
            result[key] = entry
            save(save_at, dict(cases=result))
    known = [v for v in result.values() if v["category"] == "witness"]
    fixed = sum(v["resolved"] for v in known)
    guards = [
        v for v in result.values() if v["category"] in ("insufficient", "incompatible")
    ]
    complete = [v for v in result.values() if v["resolved"]]
    stats = dict(
        total=len(result),
        cross=sum(x["domains"] > 1 for x in result.values()),
        located=sum(x["matched"] for x in result.values()),
        confirmed_repairable=len(known),
        repaired=fixed,
        guards=len(guards),
        false_accept=sum(x["accepted"] for x in guards),
        misrepair=sum(x["false_accept"] for x in result.values()),
        accepted=len(complete),
        mean_attempts=sum(x["actions"] for x in complete) / max(1, len(complete)),
        failed_branches=sum(x["failed"] for x in result.values()),
        source_preserved=sum(x["protected"] for x in result.values()),
    )
    print(stats)
    save(
        save_at,
        dict(
            method="expected symptom family, independent original witness, cold verification and decoded manufacturing files",
            stats=stats,
            cases=result,
        ),
    )
    assert not stats["misrepair"]
    if not only:
        assert len(result) >= 50 and stats["cross"] >= 10


if __name__ == "__main__":
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else OUT
    experiment(root, root / "faults.json", sys.argv[2:])
