"""Independent reconstruction of the reviewed installed envelope, with legacy replay."""

from hashlib import sha256
import json
import math
from pathlib import Path
import re

LIB = Path(__file__).resolve().parents[1] / "library"
REGISTRY = LIB / "timing" / "fitted_clock.json"
APPROVED = "56284ac9b5f3b70792015046a88c56272048475069433f99b8d922b1708306db"
FIELDS = "pre multiplier ahb apb1 pclk_hz hclk_hz presc scll sclh scldel sdadel dnf analog_filter use_pll".split()


def need(cond, msg):
    if not cond:
        raise ValueError("fitted clock: " + msg)


def digest(file):
    return sha256(file.read_bytes()).hexdigest()


def canonical(v):
    return json.dumps(
        v, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def review(deck, binding):
    rows = []
    for item in deck["reviewed"]:
        p = item["source"]
        need(
            set(item) == {"source", "binding", "bounds"}
            and item["bounds"]
            and set(p) == {"kind", "scope", "sha256", "url", "locator"}
            and p["kind"] in ("manufacturer_guarantee", "validated_interval_model")
            and p["scope"] == "installed_pvt_self_clocked"
            and p["url"].startswith("https://")
            and p["locator"].strip()
            and re.fullmatch("[0-9a-fA-F]{64}", p["sha256"])
            and int(p["sha256"], 16) != 0,
            "inadmissible source",
        )
        for a, b, err in item["bounds"].values():
            need(
                all(type(x) in (float, int) and math.isfinite(x) for x in (a, b, err))
                and a <= b
                and err >= 0
                and math.isfinite(a - err)
                and math.isfinite(b + err),
                "interval",
            )
        if canonical(item["binding"]) == canonical(binding):
            # Rust's Evidence is a map of [f64;3]. Integer literals inside a
            # valid row are emitted as floats by serde, even for zero error.
            # Keep the canonical identity sealed and normalize bounds only.
            numeric = {
                name: list(map(float, triple))
                for name, triple in item["bounds"].items()
            }
            rows.append(item | {"bounds": numeric})
    need(len(rows) <= 1, "ambiguous sources")
    return rows[0] if rows else {}


def enclosure(a, b, error):
    """Smallest binary64 enclosure of the exact sum of the stored values."""
    from fractions import Fraction

    def bound(x, delta, direction):
        exact = Fraction(x) + Fraction(delta)
        value = float(exact)
        if (direction > 0 and value < exact) or (direction < 0 and value > exact):
            value = math.nextafter(value, direction)
        need(math.isfinite(value), "unbounded error expansion")
        return value

    return [bound(a, -error, -math.inf), bound(b, error, math.inf)]


def score(t, e, rated, fitted_domain=None):
    c = t["contract"]
    z = c["clock_tree"]["selected"]
    k, rc = c["limits"], c["electrical"]
    sink = rc["sink"]
    lo, hi = z["an4235_hz"]
    target = k["bus_hz"]
    band = {name: enclosure(a, b, err) for name, (a, b, err) in e.items()}

    def within(name, lower, upper=math.inf):
        return name in band and lower <= band[name][0] <= band[name][1] <= upper

    def positive(name):
        return band[name] if name in band and band[name][0] > 0 else None

    load = positive("load_pf")
    hz = positive("mounted_hz")
    gain = positive("startup_gain")
    gain = gain[0] if gain else None
    drive = (
        band["drive_uw"][1] <= rated["drive_max_uw"] if within("drive_uw", 0) else None
    )
    gaps = []
    bad = []
    if not load or not hz or not within("mounted_hz", *rated["hz"]):
        gaps.append("mounted_load_and_frequency")
    if gain is None or drive is None:
        gaps.append("startup_and_drive")
    if drive is False:
        bad.append("drive_uw")
    if gain is not None and gain <= rated["gain_above"]:
        bad.append("startup_gain")
    from clock_applicability_060 import applicability

    unresolved, drive_domain = applicability(e, band, fitted_domain)
    gaps.extend(unresolved)
    if drive is True and not drive_domain:
        drive = None
    m06 = dict(
        status="FAIL" if bad else "UNKNOWN" if gaps else "PASS",
        load_pf=load,
        mounted_hz=hz,
        minimum_large_signal_gain=gain,
        drive_limit_verified=drive,
    )
    n = len(bad)
    period = 1e9 / target
    earliest = sink["required_min_bus_fall_ns"]
    need(
        math.isclose(earliest, 20 * max(k["rail_v"]) / 5.5, abs_tol=1e-12)
        and k["output_fall_max_ns"] == sink["output_limit_ns"] == 250,
        "Fast-mode fall limits",
    )
    from clock_spatial_060 import extension, requalify, violations

    spatial = extension(band)
    replay = requalify(t, band) if spatial else None
    admissible_rise = (
        replay[0]
        if replay
        else (max(20, rc["limits"]["fast_cross_ns"]), min(300, rc["rise_ns"]))
    )
    if not (
        (not spatial or (replay is not None and replay[1]))
        and lo <= target <= hi
        and within("period_ns", period, period)
        and rc["status"] == "PASS_IN_MODEL"
        and min(sink["dc_margin_ua"], sink["low_margin_v"]) >= 0
        and z["nominal_hz"] == target
        and min(z["margins_ns"].values()) >= 0
    ):
        gaps.append("physical_400khz_service")
    if not within("absolute_tick_ns", *z["tick_ns"]):
        gaps.append("absolute_tick_error")
    if not within("peer_iol_ma_at_vol", k["peer_iol_ma"]):
        gaps.append("remote_endpoint")
    if not within("all_pin_leak_ua", -k["per_pin_ua"], k["per_pin_ua"]):
        gaps.append("external_endpoint_leakage")
    if not (
        within("rise_ns", *admissible_rise)
        and within("fall_ns", earliest, min(300, sink["assumed_bus_fall_ns"]))
        and within("output_fall_ns", earliest, k["output_fall_max_ns"])
        and within("filter_ns", *z["digital_filter_ns"])
    ):
        gaps.append("actual_fall_and_filter")
    protocol = {"high_ns": (600,), "low_ns": (1300,), "protocol_margin_ns": (0,)}
    if not all(within(k, *v) for k, v in protocol.items()):
        gaps.append("protocol_timing")
    required = {
        "rise_ns": (20, 300),
        "fall_ns": (earliest, 300),
        "output_fall_ns": (earliest, k["output_fall_max_ns"]),
        **protocol,
        "period_ns": (period, period),
    }
    bad.extend(
        name for name, v in required.items() if name in band and not within(name, *v)
    )
    if spatial:
        if replay is None:
            gaps.append("distributed_edge_context")
        bad.extend(violations(band, earliest, k["output_fall_max_ns"]))
    status = "FAIL" if len(bad) > n else "UNKNOWN" if bad or gaps else "PASS"
    return dict(
        m06=m06,
        m07=dict(
            status=status,
            guaranteed_hz=target if status == "PASS" else None,
            finite_edge_shortfall_hz=max(0.0, target - hi),
        ),
        missing=gaps,
        violations=bad,
    )


# Published .56 used an empty registry. Its immutable input and registry
# addresses can only authorize replay of the original unmodified source.
ARCHIVE_SOURCE = "715cbc92657884e66669008caeed156df605a8398d919622e9c64d5f1f7aed44"
ARCHIVE_REGISTRY = "56284ac9b5f3b70792015046a88c56272048475069433f99b8d922b1708306db"


def registry(d, published_056):
    if published_056:
        need(
            sha256(canonical(d)).hexdigest() == ARCHIVE_SOURCE, "wrong archival source"
        )
        proof = d["timing"]["contract"]["fitted_proof"]
        need(
            proof["source"] is None
            and proof["bounds"] == {}
            and proof["registry_sha256"] == ARCHIVE_REGISTRY,
            "published clock evidence",
        )
        identities = proof["binding"]["rated"]
        rated = {
            k: identities[k] for k in ("timing_sha256", "hse_sha256", "parent_sha256")
        }
        raw = (
            json.dumps(
                dict(schema="ClockSources/1", rated=rated, reviewed=[]), indent=2
            )
            + "\n"
        ).encode()
        expected = ARCHIVE_REGISTRY
    else:
        raw = REGISTRY.read_bytes()
        expected = APPROVED
    need(sha256(raw).hexdigest() == expected, "registry digest")
    return json.loads(raw), expected


def recompute(d, *, published_056=False):
    t = d["timing"]
    c = t["contract"]
    q = t["conditions"]
    z = c["clock_tree"]["selected"]
    k = c["limits"]
    parts = {p["id"]: p for p in d["board"]["parts"]}
    m = d["mux"]["mpn"]
    need(re.fullmatch("[A-Za-z0-9_-]+", m), "part name")
    device = LIB / "timing" / (m + ".json")
    hse = LIB / "hse" / "parts.json"
    carrier = LIB / "mcu_carrier" / "parts.json"
    from clock_feedback_053 import (
        catalogs,
        substitution,
        reconstruction,
        edges,
        counter_results,
        scan,
        forward,
    )

    cards = catalogs(LIB, None)
    need(substitution(d, cards)["fitted"], "controller model")
    reconstruction(d, cards)
    line = edges(d)
    (port,) = [i for i in d["mux"]["selected"] if i["unit"].startswith("I2C")]
    header = parts[port["header"]]
    for use in port["assignments"].values():
        number = str(use["header_pin"])
        need(
            header["bind"][number] == use["net"]
            and f"{header['id']}.{number}" in d["schematic"]["nets"][use["net"]],
            "header pin",
        )
    need(
        z["hclk_hz"] == z["pclk_hz"] == 32_000_000
        and z["pre"] == z["ahb"] == z["apb1"] == 1
        and z["multiplier"] == 4
        and z["analog_filter"] is False
        and z["use_pll"] is True,
        "unsupported timing domain",
    )
    ids = dict(
        hse_sha256=digest(hse),
        parent_sha256=digest(carrier),
        timing_sha256=digest(device),
    )
    deck, checked_digest = registry(d, published_056)
    need(
        set(deck) == {"schema", "rated", "reviewed"}
        and deck["schema"] == "ClockSources/1",
        "registry",
    )
    need(
        ids == deck["rated"]
        and ids["timing_sha256"] == q["i2c"]["binding"]["timing_sha256"],
        "rated sources",
    )
    xtal = c["crystal"]
    (y,) = [p for p in parts.values() if p["mpn"] == xtal]
    shunt = t["current"]["mpn"]
    need(
        all(parts[n]["mpn"] == shunt for n in q["refs"])
        and len(set(q["refs"])) == 2
        and parts[d["mux"]["controller"]]["mpn"] == m
        and d["schematic"]["bom"][y["id"]] == xtal,
        "fitted BOM",
    )
    routes = sha256(canonical(d["routes"])).hexdigest()
    need(
        t["parent"] == t["candidate_key"] == q["design_key"] == d["key"]
        and t["routes_sha256"] == routes
        and t["changed"] is False
        and not t["measured"]
        and not d["measured"],
        "fitted revision",
    )
    binding = dict(
        controller=m,
        crystal=xtal,
        shunt=shunt,
        conditions=q,
        rated=ids,
        board_sha256=sha256(canonical(d["board"])).hexdigest(),
        routes_sha256=routes,
        rail_v=k["rail_v"],
        counters={n: z[n] for n in FIELDS},
        bus_hz=k["bus_hz"],
        hse_hz=k["hse_hz"],
        vol_v=k["vol_v"],
        fitted=True,
    )
    book = json.loads(hse.read_bytes())
    # All interface limits must still match the reviewed values. The F0
    # controller overrides clock ratios and nominal pull-up, not Fast-mode.
    declared = book["interfaces"]["contract"]
    for field in (
        "rail_v",
        "per_pin_ua",
        "receiver_pf_max",
        "mc_iol_ma",
        "peer_iol_ma",
        "vol_v",
        "output_fall_max_ns",
        "hse_hz",
        "bus_hz",
    ):
        need(k[field] == declared[field], "interface limit " + field)
    sink = c["electrical"]["sink"]
    current = 1000 * line["dc_sink_required_ma"]
    low = line["max_assumed_release_v"]
    for name, expected in {
        "required_ua": current,
        "dc_margin_ua": 1000 * min(k["peer_iol_ma"], k["mc_iol_ma"]) - current,
        "at_vol_v": k["vol_v"],
        "low_at_far_end_v": low,
        "low_margin_v": 0.3 * min(k["rail_v"]) - low,
    }.items():
        need(
            math.isclose(sink[name], expected, rel_tol=1e-12, abs_tol=1e-12),
            "sink " + name,
        )
    card = book["parts"][xtal]
    p = card["parameters"]
    ppm = sum(p[k] for k in ("tolerance_ppm", "stability_ppm", "aging_first_year_ppm"))
    need(
        p["frequency_hz"] == k["hse_hz"]
        and ppm == t["bus"]["rated_load_positive_ppm"]
        and k["rail_v"] == book["interfaces"]["contract"]["rail_v"]
        and card["limits"]["drive_max_uw"] == t["drive"]["max_uw"]
        and t["startup_at_rated_load"]["threshold"]
        == book["interfaces"]["oscillator"]["required_gain_above"],
        "rated model",
    )
    rated = dict(
        hz=[p["frequency_hz"] * (1 + s * ppm * 1e-6) for s in (-1, 1)],
        drive_max_uw=float(card["limits"]["drive_max_uw"]),
        gain_above=float(book["interfaces"]["oscillator"]["required_gain_above"]),
    )
    # Reconstruct both numerical witnesses even when no source is admissible.
    # A stale derived margin must fail review independently of proof status.
    rows = [scan(z["multiplier"], cards[0], ppm, line, guard) for guard in (0.0, 0.30)]
    for result in rows:
        forward(result, line)
    counter_results(d, rows, line)
    row = review(deck, binding)
    bounds = row.get("bounds", {})
    from clock_applicability_060 import fitted_domain

    domain = None
    if bounds:
        imported = shunt in book["interfaces"]["imports"]["mcu_carrier"]
        need(imported != (shunt in book["parts"]), "ambiguous or absent shunt source")
        stock = json.loads(carrier.read_bytes()) if imported else book
        domain = fitted_domain(t, card, stock["parts"][shunt])
    return dict(
        schema="InstalledClock/1",
        registry_sha256=checked_digest,
        binding=binding,
        eligible=True,
        source=row.get("source"),
        bounds=bounds,
        rated_only=rated,
        hardware=dict(measured=False, status="UNKNOWN"),
        **score(t, bounds, rated, domain),
    )


def audit(d, required=False, *, published_056=False):
    s = d["signal_check"]
    t = d["timing"]
    c = t["contract"]
    if "fitted_proof" not in c:
        need(
            not required
            and "hardware" not in s
            and s["service"]["status"] == "UNKNOWN"
            and s["service"]["guaranteed_hz"] is None,
            "legacy promotion",
        )
        return None
    v = recompute(d, published_056=published_056)
    need(canonical(c["fitted_proof"]) == canonical(v), "evidence replay")
    need(
        v["hardware"] == s["hardware"]
        and s["hardware"]["measured"] is False
        and s["unverified"] == c["not_verified"] == v["missing"] + v["violations"]
        and t["unknown"] == v["missing"],
        "gap or hardware drift",
    )
    _service_projection(v, s)
    return v


def _service_projection(v, s):
    """Consistency check after independent recompute and exact report equality."""
    need(
        s["service"]["status"] == v["m07"]["status"]
        and s["service"]["guaranteed_hz"] == v["m07"]["guaranteed_hz"]
        and ("physical_service" in s["failures"]) == (v["m07"]["status"] == "FAIL"),
        "service promotion",
    )
    state = v["m07"]
    delivered = state["guaranteed_hz"]
    service = state["status"]
    target = v["binding"]["bus_hz"]
    need(
        s["service"]["target_hz"] == target
        and (v["source"] is not None) == bool(v["bounds"])
        and (
            (
                service == "PASS"
                and v["source"] is not None
                and v["m06"]["status"] == "PASS"
                and delivered == target
                and not v["missing"]
                and not v["violations"]
                and state["finite_edge_shortfall_hz"] == 0
            )
            or (service in ("FAIL", "UNKNOWN") and delivered is None)
        ),
        "installed service scope",
    )


def mutations(d):
    """Mutate only a copy. No test credential enters the reviewed registry."""
    from copy import deepcopy

    rejected = {}
    verified = audit(d, required=True)

    def reject(label, f):
        try:
            f()
        except (ValueError, KeyError) as exc:
            rejected["fitted_" + label] = str(exc)
        else:
            raise AssertionError("unrejected " + label)

    def wrong_status(w):
        return "FAIL" if w == "PASS" else "PASS"

    for name, mutate in {
        "relaxed_leakage": lambda t, s, b: t["contract"]["limits"].update(
            per_pin_ua=100
        ),
        "no_peer_drive": lambda t, s, b: t["contract"]["limits"].update(peer_iol_ma=0),
        "no_mcu_drive": lambda t, s, b: t["contract"]["limits"].update(mc_iol_ma=0),
        "unbounded_input": lambda t, s, b: t["contract"]["limits"].update(
            receiver_pf_max=100
        ),
        "masked_sink": lambda t, s, b: t["contract"]["electrical"]["sink"].update(
            dc_margin_ua=-1
        ),
        "masked_low": lambda t, s, b: t["contract"]["clock_tree"]["selected"].update(
            low_margin_ns=-1
        ),
        "masked_nominal": lambda t, s, b: t["contract"]["clock_tree"][
            "selected"
        ].update(nominal_hz=0),
        "masked_tick": lambda t, s, b: t["contract"]["clock_tree"]["selected"].update(
            tick_ns=[1, 2]
        ),
        "masked_fast": lambda t, s, b: t["contract"]["clock_tree"]["selected"].update(
            fast_hz=0
        ),
        "masked_margin": lambda t, s, b: t["contract"]["clock_tree"]["selected"][
            "margins_ns"
        ].update(unknown=-1),
        "masked_stress": lambda t, s, b: t["contract"]["clock_tree"][
            "absolute_tick_sensitivity"
        ].update(low_margin_ns=-1),
        "clock_model": lambda t, s, b: t["contract"]["clock_tree"]["selected"].update(
            use_pll=False
        ),
        "kernel": lambda t, s, b: t["conditions"]["i2c"]["binding"].update(
            kernel="HSI"
        ),
        "pad": lambda t, s, b: t["conditions"]["i2c"]["pins"].reverse(),
        "pull": lambda t, s, b: t["conditions"]["i2c"]["pullups"].reverse(),
        "drop": lambda t, s, b: t["contract"].pop("fitted_proof"),
        "missing": lambda t, s, b: s.update(unverified=["ignored"]),
        "assembly": lambda t, s, b: t["conditions"].update(
            bus_pf=t["conditions"]["bus_pf"] + 1
        ),
        "copper": lambda t, s, b: t.update(routes_sha256="0" * 64),
        "drive": lambda t, s, b: b["m06"].update(
            drive_limit_verified=not b["m06"]["drive_limit_verified"]
        ),
        "gain": lambda t, s, b: b["m06"].update(minimum_large_signal_gain=-1),
        "crystal": lambda t, s, b: b["m06"].update(
            status=wrong_status(b["m06"]["status"])
        ),
        "bus": lambda t, s, b: b["m07"].update(status=wrong_status(b["m07"]["status"])),
        "assumed": lambda t, s, b: t["conditions"]["test"].update(crystal_ma_rms=0.5),
        "service": lambda t, s, b: s["service"].update(
            status=wrong_status(s["service"]["status"])
        ),
        "measured": lambda t, s, b: s["hardware"].update(measured=True),
        "deck": lambda t, s, b: b.update(registry_sha256="0" * 64),
        "extra": lambda t, s, b: b["bounds"].update(extra=[1, 2, 0]),
        "source": lambda t, s, b: b.update(source={"kind": "hardware"}),
    }.items():
        bad = json.loads(canonical(d))
        t = bad["timing"]
        mutate(t, bad["signal_check"], t["contract"]["fitted_proof"])
        reject(name, lambda: audit(bad, required=True))
    # Structural tests use the active identity as a dependency, not a test design.
    row = {
        "binding": verified["binding"],
        "bounds": {"load_pf": [1, 2, 0]},
        "source": {
            "kind": "validated_interval_model",
            "url": "https://example.invalid/test",
            "locator": "synthetic validation",
            "scope": "installed_pvt_self_clocked",
            "sha256": "a" * 64,
        },
    }
    for label, patch in {
        "bench": {"kind": "measured"},
        "typical": {"kind": "typical"},
        "unnamed": {"locator": ""},
        "hash": {"sha256": "0" * 64},
        "alternative_mode": {"scope": "externally_clocked"},
    }.items():
        fake = dict(row, source=row["source"] | patch)
        reject(label, lambda: review({"reviewed": [fake]}, verified["binding"]))
    reject("overlap", lambda: review({"reviewed": [row, row]}, verified["binding"]))
    wrong = deepcopy(verified["binding"])
    wrong["conditions"]["ambient_c"][1] -= 1
    need(not review({"reviewed": [row]}, wrong), "uncovered temperature")
    return rejected


if __name__ == "__main__":
    import argparse
    from clock_feedback_053 import packet

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--mutate", action="store_true")
    a = parser.parse_args()
    d, ids = packet(a.package)
    answer = dict(inputs=ids, verified=audit(d, required=True))
    if a.mutate:
        answer["rejected"] = mutations(d)
    print(json.dumps(answer, allow_nan=False, indent=2))
