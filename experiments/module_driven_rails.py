"""Series-fed mixed-signal boards under changing amplifier drive."""

from copy import deepcopy
from pathlib import Path

import module_drives as drives
import module_feed_trials as feed
import module_ranges as ranges
import module_trials as trials
from common_024 import read


def plan():
    def load(ohm):
        return [dict(op="constrain", electrical=dict(load_ohm=ohm))]

    def resistor(n):
        arm = deepcopy(feed.plan()[0]["bank"]["brief"]["instances"][4])
        arm["id"] = f"limit{n}"
        if n % 2:
            pins = arm["bind"]
            pins["1"], pins["2"] = pins["2"], pins["1"]
        return dict(op="add", instance=arm)

    connect = [dict(op="bind", id="ldo", port="VIN", net="PRE"), resistor(0)]
    base = deepcopy(drives.sources()[0]["offset"])
    base["brief"]["electrical"]["rail_load_ma"]["V33"] = 10
    cases = dict(offset=trials.patched(base, connect))
    single = read(Path("examples/composition/powered-filter.json"))
    cases["single"] = trials.patched(single, connect)
    import module_bias

    multi = module_bias.inputs()
    for name in ("sink", "triple"):
        cases[name] = trials.patched(multi[0][name], connect)
    edits = {
        "source": multi[1]["source"],
        "lower": multi[1]["lower"],
        "loaded": ("offset", load(1000.0)),
        "pair": ("loaded", [resistor(1)]),
        "bias": ("pair", [dict(op="constrain", electrical=dict(bias_v=0.95))]),
        "single_load": ("single", load(100.0)),
    }
    for name, (source, changes) in edits.items():
        cases[name] = trials.patched(cases[source], changes)
    extra = dict(
        module="header",
        id="plug",
        requires="=1.0.0",
        bind=dict(P="PRE", Q="V33", GND="GND"),
    )
    misses = {
        "heavy": ("loaded", load(80.0), "E_MODULE_LIMIT"),
        "endpoint": ("loaded", load(86.6), "E_MODULE_LIMIT"),
        "tolerance": ("loaded", load(86.0), "E_MODULE_POWER"),
        "exposed": ("offset", [dict(op="add", instance=extra)], "E_MODULE_POWER"),
    }
    return cases, edits, misses


def physics(root, api, exe=None):
    import module_bias
    import module_screen

    frozen = read(root / "freeze.json")["frozen"]
    result = {}
    for k, case in plan()[0].items():
        if "rail_screen" not in case["brief"]["electrical"]:
            continue
        for i in (0, 1):

            def live(name):
                return (
                    exe
                    if exe and not (root / name / f"{k}-{i}.json").exists()
                    else None
                )

            if exe:
                assert api.fingerprint(exe) == frozen
            voltage = module_bias.matrices(root, k, i, api, live("currents"))
            ref = module_screen.reference_point(
                root, k, i, [8, 16, 32], api, live("loss")
            )
            assert voltage["max_kcl_a"] < 1e-7
            assert ref["same_discretization"] == "matched"
            result[f"{k}-{i}"] = dict(dc=voltage, thermal=ref)
            if exe:
                print(k, i, voltage["max_kcl_a"], ref["integration_k"], flush=True)
    if exe:
        assert api.fingerprint(exe) == frozen
    return result


def crosscheck(root, cases):
    from math import isclose
    import module_readback

    stats = {}
    for key, q in cases.items():
        t = read(root / key / "package/design.json")["source"]["transfer"]
        rail = t["rails"]["V33"]
        bank = t["series_feeds"]["PRE"]
        draw = (rail["modeled_ma"] + 0.025) / 1000
        assert isclose(bank["current_a"], draw, abs_tol=1e-12)
        assert isclose(
            5.0 - bank["input_v"], draw * bank["equivalent_ohm"], abs_tol=1e-10
        )
        if "rail_screen" in q["brief"]["electrical"]:
            amps = t["rail_screen"]["bias_injections_a"]
            assert isclose(-amps["ldo_U2.1"], draw, abs_tol=1e-12)
            assert isclose(
                sum(amps[x["pads"][1]] for x in bank["resistors"].values()),
                draw,
                abs_tol=1e-12,
            )
        stats[key] = dict(
            amp_ma=rail["amp_draw_ma"],
            input_v=bank["input_v"],
            ma=draw * 1000,
            vertices=t.get("corners", {}).get("vertices"),
        )
    assert stats["sink"]["amp_ma"] == 0 < stats["source"]["amp_ma"]
    assert stats["offset"]["ma"] < stats["loaded"]["ma"] == stats["pair"]["ma"]
    assert (
        stats["loaded"]["input_v"]
        < stats["offset"]["input_v"]
        < stats["pair"]["input_v"]
    )
    assert stats["triple"]["vertices"] == stats["lower"]["vertices"] == 1024
    assert stats["triple"]["ma"] < stats["lower"]["ma"]
    assert stats["pair"]["vertices"] == 256
    failures = root / "refused"
    hit = read(failures / "endpoint-direct.json")["reply"]
    assert hit["corner"]["mask"] > 0 and hit["violation"]["actual"] < 4.0
    assert "corner" not in read(failures / "heavy-direct.json")["reply"]
    f = read(failures / "tolerance-direct.json")["reply"]["feed"]
    assert f["input_min_v"] < 4 < f["input_max_v"]
    # On the same board a changed output termination first violates
    # tolerance alone, then a combination with the divider tolerances.
    for name in ("endpoint", "tolerance"):
        load = read(failures / (name + ".json"))["step"]["changes"][0]["electrical"][
            "load_ohm"
        ]
        t = read(root / "loaded/package/design.json")["source"]["transfer"]
        current = 0.010145 + t["dc_v"] / load
        assert 5.0 - 33.0 * current > 4
        limit = 5.0 - 33.0 * 1.01 * current
        if name == "endpoint":
            assert limit > 4
        else:
            assert isclose(limit, f["input_min_v"], abs_tol=1e-10)
    faults = (
        ("rails", "V33", "amp_draw_ma"),
        ("series_feeds", "PRE", "current_a"),
        ("series_feeds", "PRE", "loss_w"),
        ("rail_screen", "watts", "buffer_U1.4"),
        ("rail_screen", "watts", "limit0.1"),
        ("rail_screen", "bias_injections_a", "ldo_U2.1"),
        ("rail_screen", "bias_injections_a", "limit1.1"),
        ("rail_screen", "bias_injections_a", "J1.4"),
        ("rail_screen", "bias_injections_a", "tap_J.4"),
        ("rail_screen", "bias_injections_a", "buffer_U1.4"),
    )
    base = root / "pair/package"
    original = read(base / "design.json")
    index = read(base / "receipt.json")
    for path in faults:
        broken = deepcopy(original)
        obj = broken["source"]["transfer"]
        for k in path[:-1]:
            obj = obj[k]
        assert obj[path[-1]] != 0.0
        obj[path[-1]] = 0.0
        try:
            module_readback.inspect(cases["pair"]["brief"], broken, index)
        except AssertionError:
            continue
        raise AssertionError(("undetected omission", path))
    return dict(rows=stats, mutations=len(faults))


def audit(root, api):
    import module_screen

    c, e, n = plan()
    proof = ranges.verify(root, api, c, e, n)
    assert len(proof["checks"]) == len(c) + len(e)
    assert all(
        len(v) == 6 and set(v.values()) == {"PASS"} for v in proof["checks"].values()
    )
    freeze = read(root / "freeze.json")
    before = read(root / "before.json")
    assert freeze["before"]["library_json"] == freeze["frozen"]["library_json"]
    assert freeze["before"]["executable"] != freeze["frozen"]["executable"]
    assert before.keys() == c.keys()
    for k, item in before.items():
        assert item["input_sha256"] == freeze["inputs"][k]
        assert (
            item["reply"]["error"]
            == "E_MODULE_POWER net=PRE series feed requires a private input and fixed DC loads"
        )
    screened = {k: q for k, q in c.items() if "rail_screen" in q["brief"]["electrical"]}
    states = module_screen.review_cases(root, screened, e, baseline={})
    assert len(states) == 8 and set(states.values()) == {"screened"}
    return dict(**proof, **crosscheck(root, c), physics=physics(root, api))


def study(root, api, exe, prior):
    import module_catalog
    import hardware_037
    from common_024 import save

    assert __debug__ and not root.exists()
    c, e, n = plan()
    baseline = api.fingerprint(prior)
    bpe = hardware_037.tokenizer()
    old = {
        k: module_catalog.blocked(prior, q, root / "baseline" / k, api, bpe)
        for k, q in c.items()
    }
    assert api.fingerprint(prior) == baseline
    ranges.execute(root, api, exe, c, e, n, driven_rails=True, before=baseline)
    save(root / "before.json", old)
    physics(root, api, exe)
    return audit(root, api)
