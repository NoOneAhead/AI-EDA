"""Rebuild terminal loads and point heat on the final two-layer ADC copper."""

import gzip
import json
from math import fsum, isclose
from pathlib import Path

import rails_033
from carrier_physical_061 import copper_input, package, rb
from common_024 import enc, run, sha
from thermal_corner_053 import bind


def canonical(x):
    # CaptureMatrix/1 is a Python archive, including the two checksums
    # inside each gzip. Its exponent spelling predates the Rust wire codec.
    return rb.sha(json.dumps(
        x, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode())


def request(d, case):
    return bind(
        dict(
            op="rail_audit",
            board=d["board"],
            routes=d["routes"],
            conditions=case["conditions"],
            detail=True,
            matrices=True,
        )
    )


def verify_inputs(cases, checks, d):
    rb.check(
        [r["conditions"] for r in cases]
        == [r["conditions"] for r in d["physical"]["cases"]],
        "E_CASE_BIND",
    )
    ids = [(r["active"], r["spread_over_connected_pads"]) for r in cases]
    rb.check(
        len(set(ids)) == len(ids) > 0
        and ids == [(r["channel"], r["spread"]) for r in checks],
        "E_COUNT",
    )
    for case, stress in zip(cases, checks, strict=True):
        c = case["conditions"]
        rb.check(
            set(c)
            == {
                "basis",
                "ambient_c",
                "h_w_m2k",
                "pitch_um",
                "loads",
                "max_drop_fraction",
                "max_rise_c",
                "watts",
            },
            "E_POINT",
        )
        rb.check(abs(fsum(c["watts"].values()) - stress["input_w"]) < 1e-12, "E_INPUT")


def validate(d, pins, case, v):
    """Check the signed input, current injection, heat RHS and archived peak."""
    c, b = case["conditions"], d["board"]
    rb.check(v["board"] == d["key"], "E_BOARD")
    rb.check(v["basis"] == request(d, case)["conditions"]["basis"], "E_BASIS")
    rb.check(
        v["converged"] is True and v["qualified"] is v["measured"] is False, "E_SCOPE"
    )
    h, (w, z) = c["pitch_um"], b["size"]
    rb.check(
        h == v["pitch_um"] and w % h == z % h == 0 and len(b["copper"]) == 2, "E_POINT"
    )
    nx, n = w // h, (w // h) * (z // h)
    heat = v["heat_system"]
    rb.check(
        all(len(a) == 2 * n for a in (heat["rhs"], heat["shunt"], v["rise_k"]))
        and all(
            isclose(x, c["h_w_m2k"] * (h * 1e-6) ** 2, rel_tol=1e-12)
            for x in heat["shunt"]
        ),
        "E_FILM",
    )
    # Several pins can occupy one cell. Sum their expected power before
    # subtracting the injection, leaving only the nonnegative Joule field.
    residual = heat["rhs"].copy()
    for pin, watts in c["watts"].items():
        face, (x, y), _, _, net = pins[pin]
        rb.check(
            0 <= x < w and 0 <= y < z and not net.startswith("!") and watts >= 0,
            "E_PAD",
        )
        residual[(face - 1) * n + y // h * nx + x // h] -= watts
    rb.check(
        min(residual) >= -1e-12 and abs(fsum(residual) - v["copper_w"]) < 1e-8,
        "E_DEPOSIT",
    )
    nets = rb.unique([(f["net"], f) for f in v["conductors"]])
    loads = {}
    for load in c["loads"]:
        for k, (a, t) in enumerate(zip(load["source"], load["sink"], strict=True)):
            net = pins[a][-1]
            rb.check(net == pins[t][-1] and net in nets, "E_PORT")
            f = nets[net]
            amps = loads.setdefault(net, [0.0] * len(f["injection_a"]))
            current = (-1 if k else 1) * load["amps"]
            amps[f["nodes"][a]] += current
            amps[f["nodes"][t]] -= current
    rb.check(
        set(nets) == set(loads)
        and all(
            abs(x - y) < 1e-12
            for k, row in loads.items()
            for x, y in zip(row, nets[k]["injection_a"], strict=True)
        ),
        "E_LOAD",
    )
    at, layer, t = v["hotspot"]
    i = (layer - 1) * n + at[1] // h * nx + at[0] // h
    rb.check(
        layer in (1, 2)
        and 0 <= at[0] < w
        and 0 <= at[1] < z
        and all(p % h == h // 2 for p in at)
        and max(v["rise_k"]) == v["rise_k"][i] == v["max_rise_k"]
        and abs(t - c["ambient_c"] - v["max_rise_k"]) < 1e-10,
        "E_PEAK",
    )
    old = case["result"]
    margins = [
        load["voltage_v"] * c["max_drop_fraction"] * 1e3
        - abs(t["feed_mv"] + t["return_mv"])
        for load, t in zip(c["loads"], v["terminals"], strict=True)
    ]
    rail_ok = v["max_rise_k"] <= c["max_rise_c"] and min(margins) >= 0
    rb.check(
        v["ok"] is rail_ok
        and v["status"]
        == case["status"]
        == ("screened" if rail_ok else "limit_exceeded")
        and all(
            abs(m - t["drop_margin_mv"]) < 1e-9
            for m, t in zip(margins, v["terminals"], strict=True)
        ),
        "E_RAIL_LIMIT",
    )
    rb.check(
        old["basis"] == c["basis"]
        and case["max_rise_k"] == v["max_rise_k"]
        and all(
            old[k] == v[k]
            for k in (
                "board",
                "terminals",
                "max_rise_k",
                "hotspot",
                "balance_w",
                "copper_w",
                "thermal_margin_k",
                "ok",
                "status",
            )
        ),
        "E_HISTORY",
    )


def _budget(d, s, electrical):
    dc = {k: s["dc"][k] for k in ("conditional_v", "limit_v")}
    stress = electrical["conditions"]
    rb.check(
        canonical(d.get("dc_budget")) == canonical(s.get("dc_budget")) == canonical(dc)
        and all(type(x) in (int, float) for x in dc.values())
        and dc["conditional_v"] >= 0
        and dc["limit_v"] > 0
        and isclose(dc["limit_v"], stress["bounds"]["dc_limit_v"], abs_tol=1e-12)
        and isclose(
            dc["conditional_v"] + stress["thermal"]["worst_pair_mv"] * 1e-3,
            stress["conditional_error_v"],
            abs_tol=1e-12,
        ),
        "E_DC_BUDGET",
    )
    return dc


def _power(row, i, v, dc):
    expected = dict(index=i, status=v["status"], rise_k=v["max_rise_k"])
    worst = max(abs(t["feed_mv"]) + abs(t["return_mv"]) for t in v["terminals"])
    value = dc["conditional_v"] + worst * 1e-3
    expected["dc"] = dict(
        ok=value <= dc["limit_v"],
        dc_with_pair_drop_v=value,
        limit_v=dc["limit_v"],
        worst_pair_mv=worst,
    )
    rb.check(canonical(row) == canonical(expected), "E_POWER_CASE", i)
    return expected["dc"]


def _matrix(path, exe, engine, request_id, identity, i, q):
    meta = dict(
        schema="CaptureMatrix/1", identity=identity, index=i, request=request_id
    )
    if exe is not None:
        v = run(q, exe=exe)
        raw = enc(dict(meta, engine=engine, answer_sha256=canonical(v), answer=v))
        path.write_bytes(gzip.compress(raw, compresslevel=5, mtime=0))
    rb.check(not path.is_symlink() and path.is_file(), "E_MATRIX_PATH")
    with gzip.open(path, "rb") as f:
        raw = f.read(32 * 1024**2 + 1)
    rb.check(len(raw) <= 32 * 1024**2, "E_MATRIX_SIZE")
    record = rb.read(raw)
    v = record.pop("answer")
    stamp = record.pop("engine")
    rb.check(
        record == dict(meta, answer_sha256=canonical(v))
        and isinstance(stamp, str)
        and len(stamp) == 64
        and all(x in "0123456789abcdef" for x in stamp)
        and engine in (None, stamp),
        "E_MATRIX_BIND",
    )
    return (
        v,
        stamp,
        dict(sha256=sha(path), bytes=path.stat().st_size, raw_bytes=len(raw)),
    )


def review(
    pkg, exe, *, electrical=None, mutate=True, folder=None, engine=None, root="."
):
    """Optional electrical must be from the current caller's live ERC audit."""
    rb.check(__debug__, "E_ASSERTIONS")
    pkg = Path(pkg)
    d, s, receipt, identity = package(pkg)
    power = rb.read((pkg / "review.json").read_bytes())["power"]
    root_kw = {} if Path(root).resolve() == Path.cwd() else dict(root=root)
    if electrical is None:
        from capture_erc_061 import audit

        electrical = audit(pkg, mutate=False, **root_kw)
    rb.check(
        electrical["package_sha256"] == identity["receipt_sha256"]
        and electrical["source_sha256"] == identity["source_sha256"]
        and electrical["routes_sha256"] == identity["routes_sha256"]
        and s["solution"]["board"] == d["board"]
        and s["solution"]["routes"] == d["routes"],
        "E_ERC_BIND",
    )
    cases = s["physical"]["cases"]
    pins = copper_input(d, rb.contents(pkg / "cam"), **root_kw)[2]
    checks = electrical["conditions"]["thermal"]["cases"]
    verify_inputs(cases, checks, d)
    dc = _budget(d, s, electrical)
    rb.check(len(cases) == len(power["cases"]) == 4, "E_COUNT")
    folder = Path(folder) if folder is not None else pkg.parent / "capture_heat"
    rb.check(
        not folder.is_symlink() and not folder.resolve().is_relative_to(pkg.resolve()),
        "E_MATRIX_FOLDER",
    )
    if exe is not None:
        rb.check(engine in (None, sha(exe)), "E_ENGINE")
        engine = sha(exe)
        folder.mkdir(parents=True, exist_ok=False)
    rows, controls = [], []
    passed = True
    for i, (case, stress) in enumerate(zip(cases, checks, strict=True)):
        c = case["conditions"]
        q = request(d, case)
        token = canonical(q)
        v, engine, archive = _matrix(
            folder / f"{i}.json.gz", exe, engine, token, identity, i, q
        )
        validate(d, pins, case, v)
        stats = rails_033.review(v, c, dot=rails_033.energy_dot)
        margin = _power(power["cases"][i], i, v, dc)
        passed &= v["ok"] and margin["ok"]
        rows.append(
            dict(
                active=case["active"],
                spread=stress["spread"],
                request=token,
                matrix=archive,
                dc=margin,
                rise_k=v["max_rise_k"],
                hotspot=v["hotspot"],
                copper_w=v["copper_w"],
                balance_w=v["balance_w"],
                status=v["status"],
                scipy=stats,
            )
        )
        if mutate and len(rows) == 1:
            controls = negative(d, pins, cases, checks, v)
            controls += dc_negative(power["cases"][i], v, dc)
    rb.check(
        {x.name for x in folder.iterdir()}
        == {f"{i}.json.gz" for i in range(len(rows))},
        "E_MATRIX_SET",
    )
    rb.check(
        power["ok"] is passed is d["physical"]["all_screens_met"]
        and receipt["power"]["ok"] is passed
        and receipt["power"]["cases"] == len(rows)
        and receipt["power"]["max_rise_k"] == max(r["rise_k"] for r in rows),
        "E_POWER_SUMMARY",
    )
    rb.check(exe is None or sha(exe) == engine, "E_ENGINE_CHANGED")
    rb.check(package(pkg)[3] == identity, "E_PACKAGE_CHANGED")
    return dict(
        engine=engine,
        identity=identity,
        cases=rows,
        rejected=controls,
        qualified=False,
        measured=False,
        scope="Final point-grid equations and declared loads only. Operating power, "
        "convection, mesh error and package thermal contact remain unverified.",
    )


def dc_negative(row, v, dc):
    failures = []
    for k, value in row["dc"].items():
        wrong = not value if k == "ok" else value + 0.001
        try:
            _power(dict(row, dc={**row["dc"], k: wrong}), 0, v, dc)
        except ValueError as exc:
            rb.check(str(exc).startswith("E_POWER_CASE "), "E_NEGATIVE", exc)
            failures.append("dc." + k)
        else:
            raise ValueError("accepted dc." + k)
    return failures


def negative(d, pins, cases, checks, v):
    """Mutations reuse one result. No extra engine calls."""
    case = cases[0]
    repeated = dict(
        case,
        active=cases[-1]["active"],
        spread_over_connected_pads=cases[-1]["spread_over_connected_pads"],
    )
    wrong = dict(v["heat_system"])
    rhs = wrong["rhs"] = wrong["rhs"].copy()
    i = rhs.index(max(rhs))
    rhs[i], rhs[(i + 1) % len(rhs)] = 0, rhs[i] + rhs[(i + 1) % len(rhs)]
    conductor, *others = v["conductors"]
    injection = conductor["injection_a"].copy()
    injection[0] += 0.001
    altered = dict(conductor, injection_a=injection)
    rejected = []
    for code, fn in [
        ("E_BOARD", lambda: validate(d, pins, case, dict(v, board="different"))),
        ("E_BASIS", lambda: validate(d, pins, case, dict(v, basis="unbound"))),
        (
            "E_INPUT",
            lambda: verify_inputs(cases, [dict(checks[0], input_w=0), *checks[1:]], d),
        ),
        ("E_COUNT", lambda: verify_inputs([repeated, *cases[1:]], checks, d)),
        ("E_CASE_BIND", lambda: verify_inputs(cases[:-1], checks, d)),
        ("E_DEPOSIT", lambda: validate(d, pins, case, dict(v, heat_system=wrong))),
        (
            "E_LOAD",
            lambda: validate(d, pins, case, dict(v, conductors=[altered, *others])),
        ),
        ("E_RAIL_LIMIT", lambda: validate(d, pins, case, dict(v, ok=not v["ok"]))),
        ("E_PEAK", lambda: validate(d, pins, case, dict(v, max_rise_k=0.0))),
        ("E_HISTORY", lambda: validate(d, pins, dict(case, max_rise_k=0.0), v)),
        ("E_JSON_DUPLICATE", lambda: rb.read(b'{"watts":{"a":1,"a":1}}')),
    ]:
        try:
            fn()
        except ValueError as exc:
            rb.check(str(exc).split()[0] == code, "E_NEGATIVE", exc)
            rejected.append(code)
        else:
            raise ValueError("accepted " + code)
    return rejected


def edit_power(branch, design, edited, board, engine, exe):
    """Check the four post-edit supply networks on the child copper."""
    folder = branch / "post_edit"
    if exe is not None:
        folder.mkdir(exist_ok=False)
    rows = board["power"]["cases"]
    inputs = design["physical"]["cases"]
    rb.check(
        len(rows) == len(inputs) == 4 and board["power"]["ok"] is True, "E_EDIT_CASES"
    )
    identity = dict(
        receipt=sha(branch / "cold/receipt.json"),
        board=edited["key"],
        copper=canonical(edited["routes"]),
    )
    results = []
    for i, (row, case) in enumerate(zip(rows, inputs, strict=True)):
        q = request(edited, case)
        answer, _, archive = _matrix(
            folder / f"{i}.json.gz", exe, engine, canonical(q), identity, i, q
        )
        rb.check(
            answer["board"] == edited["key"]
            and answer["ok"] is True
            and answer["converged"] is True
            and answer["status"] == "screened"
            and answer["basis"] == q["conditions"]["basis"]
            and 0 <= answer["max_rise_k"] <= case["conditions"]["max_rise_c"],
            "E_EDIT_RAIL",
        )
        stats = rails_033.review(answer, case["conditions"], dot=rails_033.energy_dot)
        dc = _power(row, i, answer, design["dc_budget"])
        rb.check(dc["ok"] is True, "E_EDIT_DC")
        results.append(
            dict(
                matrix=archive,
                request=canonical(q),
                scipy=stats,
                dc=dc,
                rise_k=row["rise_k"],
            )
        )
    return results
