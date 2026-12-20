"""Paired supply endpoints on unchanged physical copper, outside the public set."""

from copy import deepcopy
from common_024 import enc, read, sha
import module_catalog as catalog
import module_ranges as ranges
import module_screen as screen
import module_trials as trials


def plan():
    def request(count, ma, supply=None, *, taps=0, size=(52, 38)):
        q = read("examples/composition/rail-screen.json")
        b = q["brief"]
        b["size_mm"] = list(size)
        b["electrical"]["rail_load_ma"]["V33"] = ma
        if taps:
            b["electrical"]["rail_screen"]["thermal_vias"] = taps
        rows = b["instances"]
        if supply is not None:
            # The inlet module fixes the voltage. Keep the same connector and
            # pad assignments for separate, explicitly stated supply points.
            rows[0] = dict(
                id="inlet_J1",
                mpn="TSW-102-07-G-D",
                bind={"1": "VIN", "2": "GND", "3": "-", "4": "GND"},
                roles={"1": f"source({supply}V)", "2": "ground"},
            )
        if count:
            next(r for r in rows if r.get("module") == "ldo")["bind"]["VIN"] = "PRE"
            for i in range(count):
                a, z = ("PRE", "VIN") if i % 2 else ("VIN", "PRE")
                rows.append(
                    catalog.resistor(f"limit{i}", a, z, "CRCW080533R0FKEA")["instance"]
                )
        return q

    def load(ma):
        return dict(op="constrain", electrical=dict(rail_load_ma={"V33": ma, "REF": 5}))

    def returns(n, spread=True):
        setting = deepcopy(cases["upper"]["brief"]["electrical"]["rail_screen"])
        setting.update(thermal_vias=n, spread=spread)
        return dict(op="constrain", electrical=dict(rail_screen=setting))

    def area(w, h):
        return dict(op="constrain", size_mm=[w, h])

    cases = dict(
        original=request(0, 110),
        heavy=request(0, 140),
        four=request(4, 110),
        bank=request(5, 110),
        loaded=request(5, 140),
        lower=request(5, 110, "4.75"),
        upper=request(5, 110, "5.25"),
        hot=request(7, 140, "5.25"),
        pair=request(7, 140, "5.25", taps=2),
        near=request(7, 140, "5.25", taps=2, size=(54, 40)),
        cooled=request(7, 140, "5.25", taps=2, size=(56, 42)),
        cold_supply=request(7, 140, "4.75", taps=2, size=(56, 42)),
        large=request(7, 140, "5.25", taps=2, size=(60, 44)),
    )
    edits = dict(
        bank=(
            "four",
            [dict(op="add", instance=cases["bank"]["brief"]["instances"][-1])],
        ),
        loaded=("bank", [load(140)]),
        large=("cooled", [area(60, 44)]),
    )
    holds = dict(near=("cooled", [area(54, 40)]))
    extra = deepcopy(cases["four"]["brief"]["instances"][3])
    extra["id"] = "extra"
    extra["bind"]["P"] = "PRE"
    misses = dict(
        tolerance=("four", [load(121)], "E_MODULE_POWER"),
        headroom=("lower", [load(140)], "E_MODULE_POWER"),
        backfeed=(
            "four",
            [dict(op="bind", id="limit0", port="1", net="REF")],
            "E_MODULE_POWER",
        ),
        lost_load=(
            "four",
            [dict(op="bind", id="header", port="P", net="PRE")],
            "E_MODULE_MODEL",
        ),
        stray=("four", [dict(op="add", instance=extra)], "E_MODULE_POWER"),
        no_spread=("upper", [returns(1, False)], "E_MODULE_MODEL"),
        excess=("upper", [returns(5)], "E_MODULE_MODEL"),
    )
    for k, (parent, changes) in (edits | holds).items():
        assert trials.patched(cases[parent], changes) == cases[k]
    return cases, edits, misses, holds


def branches():
    """Same supply bank, both loads sharing it, or two independent feeds."""
    q = plan()[0]["bank"]
    shared = dict(op="bind", id="reference", port="VIN", net="PRE")
    separate = dict(shared, net="AUX")
    add = catalog.resistor("other", "AUX", "VIN", "CRCW080533R0FKEA")
    edits = dict(
        shared_bank=("bank", [shared]),
        independent=("shared_bank", [separate, add]),
    )
    cases = {"bank": q}
    for k, (parent, changes) in edits.items():
        cases[k] = trials.patched(cases[parent], changes)
    return cases, edits, {}


def checks(root, cases):
    """Reject deliberately wrong branch currents, masked corners and fake vias."""
    import module_readback
    from module_feeds import verify_returns

    n = 0

    def deny(op):
        nonlocal n
        try:
            op()
        except (AssertionError, KeyError, ValueError):
            n += 1
            return
        raise AssertionError("altered rail evidence passed")

    for name in ("bank", "lower", "cooled", "pair"):
        q = cases[name]
        d, src, r, i = (
            read(root / name / "package" / (k + ".json"))
            for k in ("design", "source", "review", "receipt")
        )
        brief = q["brief"]
        model = d["source"]["transfer"]
        paths = [
            (("series_feeds", "PRE", "current_a"), 0.1),
            (("series_feeds", "PRE", "input_range_v", 0), 4.9),
            (("series_feeds", "PRE", "regulators", "ldo_U2", "lower_margin_mv"), 500.0),
            (
                ("series_feeds", "PRE", "resistors", "limit1", "pads"),
                ["limit1.1", "limit1.2"],
            ),
            (("series_feeds", "PRE", "resistors", "limit1", "max_loss_w"), 0.0),
            (("rail_screen", "bias_injections_a", "limit1.1"), 0.0),
            (("rail_screen", "bias_injections_a", "ldo_U2.1"), 0.0),
            (("rail_screen", "watts", "limit0.2"), 0.0),
            (("rail_screen", "feed_paths", "ldo_U2.1", "source_v"), 4.2),
            (
                ("rail_screen", "feed_paths", "ldo_U2.1", "branches", 0),
                ["limit0.2", "limit0.1"],
            ),
        ]
        for path, value in paths:
            broken = deepcopy(d)
            row = broken["source"]["transfer"]
            for k in path[:-1]:
                row = row[k]
            assert row[path[-1]] != value
            row[path[-1]] = value
            deny(lambda: module_readback.inspect(brief, broken, i))
        for target in ("input_margin_mv", "dropout_margin_mv", "copper_mv"):
            review = deepcopy(r)
            point = review["power"]["cases"][2]["series_feeds"]["ldo_U2.1"]
            point[target] = [0.0, 0.0] if target == "copper_mv" else 0.0
            deny(lambda: screen.verify_review(d, src, review, i))
        screen_user = brief["electrical"]["rail_screen"]
        if not screen_user.get("thermal_vias"):
            continue
        for path, value in [
            (("limit",), 3),
            (("search", "drill_trials"), 48001),
            (("before_sha256",), "f" * 64),
            (("actions", 0, "pin"), "limit2.1"),
            (("actions", 0, "via", "at_um"), [0, 0]),
            (("actions", 1, "via", "front_um", 1), 20),
            (("actions", 1, "via", "front", 0), [0, 0]),
            (("actions", 1, "added_strokes"), 0),
            (("actions", 1, "dissipated_w"), 0.0),
            (("actions", 1, "via", "path_squares"), 0.0),
        ]:
            broken = deepcopy(src)
            row = broken["cleanup"]["surface"]["return_vias"]
            for k in path[:-1]:
                row = row[k]
            row[path[-1]] = value
            deny(
                lambda: verify_returns(
                    brief, d, broken, screen_user, model["rail_screen"]["watts"]
                )
            )
    return n


def physics(root, api, exe=None):
    """Use the reviewed conductor system for LU and the CAM geometry for heat."""
    from module_bias import matrices

    frozen = read(root / "freeze.json")["frozen"]
    outcomes = {}
    for k in (
        "lower",
        "upper",
        "hot",
        "pair",
        "near",
        "cooled",
        "cold_supply",
        "large",
    ):
        summary = read(root / k / "package/review.json")["power"]["rail_screen"]
        peak = summary["hottest"]["index"]
        records = []
        for j in sorted({peak, 3}):
            if exe:
                assert api.fingerprint(exe) == frozen

            def missing(part):
                return (
                    exe
                    if exe and not (root / part / f"{k}-{j}.json").exists()
                    else None
                )

            electrical = matrices(
                root, k, j, api, missing("currents"), split_ground=True
            )
            assert electrical["max_kcl_a"] < 1e-7
            thermal = screen.reference_point(
                root, k, j, [8, 16, 32], api, missing("loss")
            )
            assert thermal["same_discretization"] == "matched"
            records.append(dict(electrical=electrical, thermal=thermal))
            if exe:
                print(
                    k, j, electrical["max_kcl_a"], thermal["integration_k"], flush=True
                )
        outcomes[k] = records
    if exe:
        assert api.fingerprint(exe) == frozen
    return outcomes


def export_limit(root, api, exe=None):
    """Keep the refused full projection. The two exports change no loads."""
    from common_024 import run, save
    from hashlib import sha256
    from time import perf_counter
    import module_bias
    import hardware_037

    base = root / "lower/package"
    power = read(base / "review.json")["power"]
    j = power["rail_screen"]["hottest"]["index"]
    q, _ = module_bias.matrix_request(
        read(base / "design.json"), power["cases"][j]["conditions"]
    )
    plan = read(root / "freeze.json")["frozen"]
    path = root / "export-limit.json"
    if exe:
        assert api.fingerprint(exe) == plan and not path.exists()
        wire = []
        start = perf_counter()
        refused = run(q, None, False, exe, wire=wire)
        cost = dict(
            seconds=perf_counter() - start, **api.cost(wire, hardware_037.tokenizer())
        )
        save(
            path,
            dict(
                frozen=plan,
                input_sha256=sha256(enc(q)).hexdigest(),
                reply=refused,
                cost=cost,
            ),
        )
    record = read(path)
    assert (
        record["frozen"] == plan
        and record["input_sha256"] == sha256(enc(q)).hexdigest()
    )
    assert record["cost"]["input_bytes"] == len(enc(q))
    assert record["reply"]["error"] == "E_HDI matrix edge budget"
    assert not record["reply"].get("artifacts")
    return record["reply"]["error"]


def check_branches(root, api):
    folder = root / "branches"
    cases, edits, misses = branches()
    assert (
        read(folder / "freeze.json")["frozen"] == read(root / "freeze.json")["frozen"]
    )
    assert sha(folder / "bank/package/receipt.json") == sha(
        root / "bank/package/receipt.json"
    )
    report = ranges.verify(folder, api, cases, edits, misses)
    assert len(report["checks"]) == 5
    assert all(
        len(v) == 6 and set(v.values()) == {"PASS"} for v in report["checks"].values()
    )
    for k in cases:
        p = read(folder / k / "package/review.json")["power"]
        assert p["rail_screen"]["status"] == "screened" and len(p["cases"]) == 8
        for point in p["cases"]:
            assert len(point["series_feeds"]) == (1 if k == "bank" else 2)
            assert point["ok"]
    return report


def audit(root, api):
    import json

    cases, edits, misses, holds = plan()
    assert read(root / "freeze.json")["holds"] == json.loads(enc(holds))
    result = ranges.verify(root, api, cases, edits, misses)
    assert len(result["checks"]) == len(cases) + len(edits)
    assert all(
        len(v) == 6 and set(v.values()) == {"PASS"} for v in result["checks"].values()
    )
    screen.rejected(root, api, holds)
    states = screen.review_cases(root, cases, edits, baseline={})
    failed = {"original", "heavy", "pair", "near", "hot"}
    assert all(s == ("FAIL" if k in failed else "screened") for k, s in states.items())
    summary = {}
    for name in cases:
        pkg = root / name / "package"
        stats = read(pkg / "review.json")["power"]["rail_screen"]
        summary[name] = {
            k: stats[k] for k in ("max_rise_k", "minimum_headroom_mv", "status")
        }
    for lo, hi in [("lower", "upper"), ("cold_supply", "cooled")]:
        x, y = (read(root / k / "package/design.json") for k in (lo, hi))
        for key in ("board", "key", "routes", "schematic", "contacts"):
            assert x[key] == y[key], (lo, hi, key)
        for name in read(root / lo / "package/receipt.json")["entries"]:
            if name.startswith("cam/") and name != "cam/manifest.json":
                assert sha(root / lo / "package" / name) == sha(
                    root / hi / "package" / name
                ), name
    for k in ("tolerance", "headroom"):
        diagnostic = read(root / "refused" / (k + "-direct.json"))["reply"]["feed"]
        assert (
            diagnostic["net"] == "PRE"
            and diagnostic["input_min_v"] < diagnostic["required_min_v"]
        )
        assert (
            diagnostic["required_min_v"] == 4.0 and diagnostic["required_max_v"] == 5.5
        )
    amps = 0.121025
    assert 5.0 - amps * 33 / 4 > 4.0
    screen.close(
        read(root / "refused/tolerance-direct.json")["reply"]["feed"]["input_min_v"],
        5.0 - amps * 33 * 1.01 / 4,
    )
    return dict(
        result,
        screen=summary,
        changes=len(edits),
        denied=len(misses) + len(holds),
        controls=checks(root, cases),
        branches=check_branches(root, api),
        refused_export=export_limit(root, api),
        physics=physics(root, api),
    )


def study(root, api, exe):
    cases, edits, misses, holds = plan()
    ranges.execute(root, api, exe, cases, edits, misses, feed_paths=True, holds=holds)
    screen.rejected(root, api, holds, exe)
    physics(root, api, exe)
    return audit(root, api)
