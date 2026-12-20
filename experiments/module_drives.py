"""Simultaneous external drives on catalog and hierarchical networks."""

from copy import deepcopy
from hashlib import sha256
from math import isclose, log10

import module_bias as bias
import module_ranges as ranges
import module_readback as rb
import module_screen as screen
from common_024 import enc, read


def sources():
    from module_trials import patched

    def mixing(name, num, a, b):
        return {"id": name, "mpn": "CRCW0805" + num + "FKEA", "bind": {"1": a, "2": b}}

    def header(name, a, b):
        return dict(
            id=name, module="header", requires="=1.0.0", bind=dict(P=a, Q=b, GND="GND")
        )

    def driver(bias, ratio=0):
        return dict(bias_v=bias, source_ohm=1000, ac_ratio=ratio)

    def band(lo, hi, hz=800):
        return dict(hz=hz, gain_db=[lo, hi])

    def update(**values):
        return dict(op="constrain", electrical=values)

    # The same passive hardware can measure in-phase or opposing drives.
    mix = read("examples/composition/ladder.json")
    io = dict(
        id="J1", mpn="TSW-102-07-G-D", bind=dict(P1="A", P2="B", P3="OUT", P4="GND")
    )
    mix["brief"].update(
        instances=[
            io,
            mixing("R1", "1K00", "A", "OUT"),
            mixing("R2", "1K00", "B", "OUT"),
            header("monitor", "OUT", "A"),
        ],
        electrical=dict(
            input="A",
            source_ohm=1000,
            bias_v=1,
            drives=dict(B=driver(0, 1)),
            output="OUT",
            load_ohm=1000,
            dc_v=[0.24, 0.26],
            ac=[band(-6.3, -5.8)],
            tolerance="interval",
        ),
    )
    two = read("examples/composition/ladder.json")
    two["brief"].update(
        instances=[
            header("inlet", "A", "B"),
            header("taps", "U", "V"),
            mixing("RA", "1K00", "A", "U"),
            mixing("RB", "4K70", "B", "V"),
            mixing("link", "2K20", "U", "V"),
            dict(id="hold", mpn="C0805C103F5GACTU", bind={"1": "V", "2": "GND"}),
        ],
        electrical=dict(
            input="A",
            source_ohm=1000,
            bias_v=1.8,
            drives=dict(B=driver(0.5, -0.2)),
            outputs={
                "U": dict(
                    load_ohm=3300,
                    dc_v=[0.74, 1.15],
                    ac=[band(-10, -4, 100), band(-13, -4, 8000)],
                ),
                "V": dict(
                    load_ohm=10000,
                    dc_v=[0.5, 1],
                    ac=[band(-19, -5, 100), band(-20, -8, 8000)],
                ),
            },
            tolerance="interval",
        ),
    )
    active = read("examples/composition/powered-filter.json")
    active["brief"]["instances"].extend(
        [header("tap", "ADJUST", "FILT"), mixing("trim", "10K0", "ADJUST", "FILT")]
    )
    active["brief"]["electrical"].update(
        drives=dict(ADJUST=driver(2.5)),
        dc_v=[1.65, 1.78],
        ac=[band(-6.5, -4.8, 100), band(-9, -4.8, 1000), band(-25, -11, 10000)],
        rail_screen={
            "ports": {
                "AIN": ["J1.1", "J1.4"],
                "AOUT": ["J1.2", "J1.4"],
                "V33": ["J1.3", "J1.4"],
                "ADJUST": ["tap_J.1", "tap_J.4"],
            },
            "h_w_m2k": [12],
            "pitch_um": [1000, 500],
            "basis": "Assumed uniform convection with two DC drives. No enclosure measurement.",
        },
    )
    cases = dict(mix=mix, taps=two, offset=active)
    edits = {
        "opposed": (
            "mix",
            [update(drives=dict(B=driver(0, -0.5)), ac=[band(-18.6, -17.5)])],
        ),
        "third": (
            "mix",
            [
                dict(op="add", instance=header("in2", "C", "OUT")),
                dict(op="add", instance=mixing("R3", "1K00", "C", "OUT")),
                update(
                    drives=dict(B=driver(0, 1), C=driver(2, -0.5)),
                    dc_v=[0.57, 0.63],
                    ac=[band(-11, -10)],
                ),
            ],
        ),
        "shift": (
            "offset",
            [update(drives=dict(ADJUST=driver(0.25)), dc_v=[0.59, 0.69])],
        ),
    }
    for key, (parent, steps) in edits.items():
        cases[key] = patched(cases[parent], steps)
    misses = {
        "dangling_ground": ("mix", [dict(op="remove", id="monitor")], "E_MODULE_NET"),
        "repeat": ("mix", [update(drives=dict(A=driver(0)))], "E_MODULE_MODEL"),
        "multiply_driven": (
            "mix",
            [update(drives=dict(OUT=driver(0)))],
            "E_MODULE_MODEL",
        ),
        "resistance": (
            "mix",
            [update(drives={"B": {"source_ohm": 0, "bias_v": 1}})],
            "E_MODULE_MODEL",
        ),
        "inaccessible": ("mix", [update(drives=dict(X=driver(0)))], "E_MODULE_MODEL"),
        "gain": ("mix", [update(drives=dict(B=driver(0, -0.5)))], "E_MODULE_LIMIT"),
        "offset_limit": (
            "offset",
            [update(drives=dict(ADJUST=driver(0.25)))],
            "E_MODULE_LIMIT",
        ),
        "missing_pad": (
            "offset",
            [
                update(
                    rail_screen=dict(
                        active["brief"]["electrical"]["rail_screen"],
                        ports={
                            k: v
                            for k, v in active["brief"]["electrical"]["rail_screen"][
                                "ports"
                            ].items()
                            if k != "ADJUST"
                        },
                    )
                )
            ],
            "E_MODULE_MODEL",
        ),
    }
    return cases, edits, misses


def validate_drives(folder, cases, edits):
    designs = {}
    rejected = 0
    transfers = {}
    for k, q in cases.items():
        pkg = folder / k / "package"
        design = designs[k] = read(pkg / "design.json")
        index = read(pkg / "receipt.json")
        t = transfers[k] = design["source"]["transfer"]
        rb.inspect(q["brief"], design, index)
        # The primary and each non-reference port must be checked, including
        # ports which absorb current or are at AC ground.
        for net, row in t["drives"]["ports"].items():
            for name in (
                "bias_v",
                "source_ohm",
                "ac_ratio",
                "terminal_v",
                "injected_a",
            ):
                d = deepcopy(design)
                d["source"]["transfer"]["drives"]["ports"][net][name] = (
                    row[name] + 0.001
                )
                try:
                    rb.inspect(q["brief"], d, index)
                except AssertionError:
                    rejected += 1
                else:
                    raise AssertionError((k, net, name))
        if "rail_screen" in t:
            d = deepcopy(design)
            inject = d["source"]["transfer"]["rail_screen"]["bias_injections_a"]
            (pin,) = q["brief"]["electrical"]["rail_screen"]["ports"]["ADJUST"][:1]
            assert inject[pin] != 0
            inject[pin] *= -1
            try:
                rb.inspect(q["brief"], d, index)
            except AssertionError:
                rejected += 1
            else:
                raise AssertionError((k, "changed sign"))
    # Analytic check on a star. Its 1k load is in parallel with N arms of
    # 1k source + 1k board each. Check both absolute readings and polarity.
    for name, v, gain in [
        ("mix", 0.25, 0.50),
        ("opposed", 0.25, 0.125),
        ("third", 0.60, 0.30),
    ]:
        t = transfers[name]
        assert isclose(t["dc_v"], v, abs_tol=1e-10)
        assert isclose(t["ac"][0]["gain_db"], 20 * log10(gain), abs_tol=1e-8)
        assert isclose(
            sum(p["injected_a"] for p in t["drives"]["ports"].values()),
            v / 1000,
            abs_tol=1e-12,
        )
    for key, (parent, _) in edits.items():
        a, b = designs[parent], designs[key]
        assert (
            a["source"]["transfer"]["eir_sha256"]
            != b["source"]["transfer"]["eir_sha256"]
        )
        same = key != "third"
        for field in ("board", "key", "routes", "schematic"):
            assert (a[field] == b[field]) == same, (key, field)
        impact = read(folder / key / "edit/session.json")["preview"]["impact"]
        assert impact["routes_unchanged"] == same
        assert any(f.startswith("cam/") for f in impact["artifacts"]["changed"]) != same
    assert (
        transfers["offset"]["drives"]["ports"]["ADJUST"]["injected_a"]
        > 0
        > transfers["shift"]["drives"]["ports"]["ADJUST"]["injected_a"]
    )
    return rejected


def physical(folder, cases, edits, api, exe=None):
    subset = {k: cases[k] for k in bias.matrix_names(cases)}
    assert screen.review_cases(folder, subset, edits, baseline={}) == dict.fromkeys(
        subset, "screened"
    )
    values = {}
    for key in subset:
        rows = read(folder / key / "package/review.json")["power"]["cases"]
        assert len(rows) == 2
        values[key] = [
            dict(
                current=bias.matrices(folder, key, i, api, exe),
                temperature=screen.reference_point(
                    folder, key, i, [8, 16, 32], api, exe
                ),
            )
            for i in range(len(rows))
        ]
    return values


def audit(folder, api):
    cases, edits, misses = sources()
    plan = read(folder / "freeze.json")
    checks = ranges.verify(folder, api, cases, edits, misses)
    assert all(
        set(row.values()) == {"PASS"} and len(row) == 6
        for row in checks["checks"].values()
    )
    assert (
        plan["before"] | {"executable": plan["frozen"]["executable"]} == plan["frozen"]
    )
    assert plan["before"]["executable"] != plan["frozen"]["executable"]
    for k, q in cases.items():
        row = read(folder / "baseline" / (k + ".json"))
        assert row["input_sha256"] == sha256(enc(q)).hexdigest() == plan["inputs"][k]
        assert row["frozen"] == plan["before"]
        assert (
            row["reply"]["code"] == "E_MODULE_MODEL"
            and "unknown field `drives`" in row["reply"]["error"]
        )
    return dict(
        checks,
        tampered=validate_drives(folder, cases, edits),
        fields=physical(folder, cases, edits, api),
        rejected=len(misses),
    )


def study(folder, api, exe, before):
    """Build into a fresh folder with the same device data for both engines."""
    import hardware_037 as hw
    import module_catalog as catalog
    from common_024 import save, sha

    cases, edits, misses = sources()
    frozen = api.fingerprint(before)
    assert frozen | {"executable": sha(exe)} == api.fingerprint(exe)
    assert frozen["executable"] != sha(exe)
    ranges.execute(
        folder, api, exe, cases, edits, misses, multi_drives=True, before=frozen
    )
    for key, q in cases.items():
        row = catalog.blocked(before, q, folder / "baseline" / key, api, hw.tokenizer())
        save(folder / "baseline" / (key + ".json"), dict(frozen=frozen, **row))
    assert api.fingerprint(before) == frozen
    physical(folder, cases, edits, api, exe)
    assert api.fingerprint(exe) == read(folder / "freeze.json")["frozen"]
    return audit(folder, api)
