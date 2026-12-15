"""Offline screening of a header ECO. No net edits, geometry approval or hardware activity."""

import argparse
from pathlib import Path
import json
import math
from hashlib import sha256

CARD = Path(__file__).with_name("harting_3b_057.json")
REVIEW = "f8203912c2a1217fdeecfa5f832c825c966f6492af441fd235c02accac714011"


def require(test, why):
    if not test:
        raise ValueError(why)


def canonical(obj):
    return json.dumps(
        obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )


def distinct(items):
    data = dict(items)
    require(len(items) == len(data), "duplicate key")
    return data


def read(file):
    data = json.loads(Path(file).read_bytes(), object_pairs_hook=distinct)
    canonical(data)
    return data


def card(path=CARD):
    raw = Path(path).read_bytes().replace(b"\r\n", b"\n")
    require(sha256(raw).hexdigest() == REVIEW, "changed source card requires review")
    return json.loads(raw)


def raw_sources(c, folder):
    # Original manufacturer snapshots optional. A changed page requires re-review.
    root = Path(folder)
    for name, details in c["sources"].items():
        require(
            sha256((root / name).read_bytes()).hexdigest() == details["sha256"],
            f"changed evidence {name}",
        )
    for key in "male", "female":
        x = (root / f"{key}.html").read_text(encoding="utf8")
        meta = json.JSONDecoder().raw_decode(
            x[x.index('{"isDeratingAvailable":true,') :]
        )[0]
        require(
            meta["code"] == c[key] and meta["ratedCurrent"] == c["rated_at_20c_a"],
            "part rating",
        )
        pairs = {
            (k["name"], w["rawValue"])
            for group in meta["classifications"]
            for k in group["features"]
            for w in k["featureValues"]
        }
        checks = {
            ("Identification", "Type 3B"),
            ("Element", key.capitalize() + " connector"),
            ("Series", "DIN 41612"),
            ("Description of the contact", "Straight"),
            ("Contact spacing (mating side)", "2.54 mm"),
            ("Contact spacing (termination side)", "2.54 mm"),
            ("Hot plugging", "No"),
            ("Contact resistance", "≤ 20 mΩ"),
            ("Number of contacts", "20"),
            ("Contact rows", "2"),
            ("Contact configuration", "Rows a and b, positions 1, 2, ... , 9, 10"),
            (
                "Rated current",
                "Rated current measured at 20 °C, see derating curve for details",
            ),
            ("Termination method", c[f"web_{key}_mount"]),
        }
        require(checks <= pairs, "product feature mismatch")
        [derate] = meta["deratingJson"]
        points = [
            [v["temperature"], v["current"]] for v in derate["derating"]["values"]
        ]
        require(
            derate["limiting_temperature"] == 125
            and points == c["html_chart_temperature_current"],
            "chart data",
        )
    import pymupdf

    with pymupdf.open(root / "signal.pdf") as pdf:
        text = " ".join(pdf[1].get_text().split())
        require(
            "simultaneous power on all contacts" in text and "Types B, 2B, 3B" in text,
            "all contacts coverage",
        )
        require(
            "09 24 120 6922" in pdf[9].get_text()
            and "09 24 220 6824" in pdf[10].get_text(),
            "model catalog",
        )
    with pymupdf.open(root / "stack.pdf") as pdf:
        text = " ".join(pdf[14].get_text().split())
        require(
            "type 3B 20 2.9 THT 09 24 220 6824 09 24 120 6922 THT 3.0" in text,
            "exact pair",
        )
    return "DIGEST_AND_EXTRACTED_TEXT_MATCH_GRAPH_REVIEW_MANUAL"


def pin_map(d, c):
    b = d["board"]
    parts = distinct([(p["id"], p) for p in b["parts"]])
    net = distinct([(p, n) for n, ps in d["schematic"]["nets"].items() for p in ps])
    nc = set(d["schematic"]["nc"])
    require(not nc.intersection(net), "NC also on net")
    headers = d["headers"]
    ids = {group["id"] for group in headers.values()}
    require(
        len(ids) == len(headers) and ids == set(d["header_design"]["ratings"]),
        "header roster",
    )
    rows = []
    unused = []
    # Preserve every connected pin, including every original return, even on the same net.
    for name, group in sorted(headers.items(), key=lambda v: (v[0] != "supply", v[0])):
        ref = group["id"]
        p = parts[ref]
        rating = d["header_design"]["ratings"][ref]
        sites = p["package"]["sites"]
        n = len(sites)
        require(
            n in (4, 6)
            and p["mpn"] == rating["mpn"] == f"M20-8760{n // 2}42"
            and rating["parameters"]["mate_candidate"] == f"M20-7870{n // 2}42",
            "unreviewed Harwin pair",
        )
        lim = rating["limits"]
        require(
            lim["simultaneous_current_verified"] is False
            and lim["verified_array_current_a"] is None
            and lim["verified_temperature_rise_k"] is None
            and lim["initial_mohm_max"] == 20
            and lim["conditioned_mohm_max"] == 30
            and lim["per_contact_a_max"] == 3,
            "unreviewed Harwin limits",
        )
        expected = {str(i): v for i, v in enumerate(group["pins"], 1) if v}
        require(
            len(group["pins"]) <= n
            and expected == p["bind"]
            and b["ground"] in expected.values(),
            "header wiring",
        )
        names = {f"{ref}.{i}" for i in range(1, n + 1)}
        require(
            {t for t in net.keys() | nc if t.split(".")[0] == ref} == names,
            "unaccounted pins",
        )
        for i, (number, label, role, xy, pad) in enumerate(
            sorted(sites, key=lambda s: int(s[0])), 1
        ):
            terminal = f"{ref}.{i}"
            signal = expected.get(number)
            require(
                number == pad == str(i)
                and net.get(terminal) == signal
                and (signal is None) == (terminal in nc) == (role == "unused"),
                "physical pin / NC",
            )
            if signal is None:
                unused.append(terminal)
            else:
                rows.append(
                    {
                        "old": terminal,
                        "function": name,
                        "net": signal,
                        "role": role,
                        "ground": signal == b["ground"],
                    }
                )
    capacity = len(c["contact_rows"]) * c["positions_per_row"]
    require(len(rows) <= capacity, "bank capacity")
    assignment = {}
    for i in range(capacity):
        address = c["contact_rows"][i % 2] + str(1 + i // 2)
        assignment[address] = rows[i] if i < len(rows) else None
    return {
        "proposed_by_contact_designation": assignment,
        "old_unused": unused,
        "connected": len(rows),
        "ground_terminals": sum(r["ground"] for r in rows),
        "spare": capacity - len(rows),
        "actual_mate_pin_transform_verified": False,
    }


def pressure(d, pins, c, common):
    a = d["supply_audit"]
    operating = a["demand"]
    inputs = [
        p
        for p in pins["proposed_by_contact_designation"].values()
        if p and p["function"] == "supply"
    ]
    [feed] = [p for p in inputs if p["role"] == "source" and not p["ground"]]
    [out] = [p for p in inputs if p != feed and not p["ground"]]
    gnd = {p["old"] for p in inputs if p["ground"]}
    require(len(gnd) == 2 and feed["net"] != out["net"], "two-wire supplies")
    draws = [g for g in a["domains"] if g["net"] == feed["net"]]
    require(
        draws
        and all(
            g["source"][0] == feed["old"]
            and g["source"][1] in gnd
            and 0 < g["current_a"]
            for g in draws
        ),
        "supply allocation",
    )
    i = math.fsum(g["current_a"] for g in draws)
    ledger = operating["rails"][feed["net"]]
    require(
        math.isclose(ledger["pressure_ma"], 1000 * i, rel_tol=1e-10)
        and ledger["upper_ma"] == operating["input_upper_ma"]
        and (not ledger["missing"] or ledger["upper_ma"] is None),
        "inconsistent pressure or working limit",
    )
    for name, rail in operating["rails"].items():
        total = math.fsum(g["current_a"] for g in a["domains"] if g["net"] == name)
        require(
            math.isclose(rail["pressure_ma"], 1000 * total, rel_tol=1e-10),
            "domain pressure disagrees with rail ledger",
        )
    req = operating["rails"][out["net"]]["branches"][out["old"]]
    require(
        req["scope"] == "external_request"
        and req["max_ma"] == a["current"]["external_ma"] > 0,
        "external demand",
    )
    o = req["max_ma"] / 1000
    require(
        i >= o
        and any(
            g["net"] == out["net"]
            and g["feed"] == [out["old"]]
            and len(g["returns"]) == 1
            and g["returns"][0] in gnd
            and g["returns"][0] != draws[0]["source"][1]
            and math.isclose(g["current_a"], o)
            for g in a["domains"]
        ),
        "output branch",
    )
    worst = i + o
    lo, hi = common["ambient_c"]
    rise = common["max_temperature_rise_c"]
    require(lo <= hi and rise > 0, "environment")
    ambient = hi + rise
    floor = c["curve_reading"]
    tmin, tmax = floor["ambient_c"]
    applicable = tmin <= hi <= ambient <= tmax
    current = floor["min_allowable_a"] if applicable else None
    corners = []
    # Independent upper envelopes per power contact. Two returns can each reach the
    # absolute sum under this restricted stress model, not necessarily simultaneously.
    for factor in 1, 2:
        r = factor * c["contact_max_mohm"]
        loss = r * (i * i + o * o + 2 * worst**2)
        corners.append(
            dict(
                multiplier=factor,
                r_mohm=r,
                vin_added_mv=r * (i + worst),
                vext_added_mv=r * (o + worst),
                upstream_v_to_keep_pad_min=a["input_connector_v"][0]
                + r * (i + worst) / 1000,
                power_contacts_mw=loss,
                isolated_thermal_budget_k_per_w=1000 * rise / loss,
            )
        )
    return {
        "pressure_only_a": {
            "input": i,
            "external": o,
            "single_return_excursion": worst,
        },
        "input_operating_max_ma_in_source": operating["input_upper_ma"],
        "other_ports_bounded": False,
        "full_application_rating": None,
        "pressure_sensitivity": corners,
        "ambient_c": [lo, hi],
        "adjacent_screen_max_c": ambient,
        "all_contacts_curve_floor_a": current,
        "pressure_to_floor_margin_a": None if current is None else current - worst,
        "entire_environment_inside_audited_curve": applicable and lo >= tmin,
        "material_range_contains_screen": c["temperature_limits_c"][0] <= lo
        and ambient <= c["temperature_limits_c"][1],
        "board_rise_verified": False,
        "absolute_signal_currents_verified": False,
    }


def envelope(p):
    # Include mask extensions outside the body. Use a symmetric envelope for both
    # sides, losing some legitimate placements but never moving other devices.
    package = p["package"]
    x, y = p["at"]
    half = [(v + 1) // 2 for v in package["body"]]
    for pad, _, _, offset, _ in package["sites"]:
        land = package["lands"][pad]
        for i in (0, 1):
            half[i] = max(
                half[i],
                abs(offset[i]) + (max(land["mask"][i], land["size"][i]) + 1) // 2,
            )
    if p["rot"] in (90, 270):
        half.reverse()
    else:
        require(p["rot"] in (0, 180), "non-cardinal part")
    u, v = [h + package["court"] + package.get("tolerance", 0) for h in half]
    return x - u, y - v, x + u, y + v


def placement(d, c):
    b = d["board"]
    ids = {h["id"] for h in d["headers"].values()}
    w, h = b["size"]
    edge = b["rules"]["edge_um"]
    gap = b["gap"]
    grid = b["grid"]
    require(w > 0 and h > 0 and grid > 0 and min(edge, gap) >= 0, "placement units")
    constraints = b["rules"]
    windows = [region for ref, region in constraints["window"].items() if ref in ids]
    xmin = max([0] + [lo[0] for lo, hi in windows])
    xmax = min([w] + [hi[0] for lo, hi in windows])
    ymin = max([0] + [lo[1] for lo, hi in windows])
    ymax = min([h] + [hi[1] for lo, hi in windows])
    empty = xmin > xmax or ymin > ymax
    boxes = [envelope(p) for p in b["parts"] if p["id"] not in ids]
    width, depth = c["placement_rectangle_um"]

    def scan(u, v):
        total = common = 0
        for x in range(((edge + u + grid - 1) // grid) * grid, w - edge - u + 1, grid):
            blocked = [
                (y0 - v - gap, y1 + v + gap)
                for x0, y0, x1, y1 in boxes
                if x0 - gap - u < x < x1 + gap + u
            ]
            for y in range(
                ((edge + v + grid - 1) // grid) * grid, h - edge - v + 1, grid
            ):
                if any(a < y < b for a, b in blocked):
                    continue
                total += 1
                common += int(xmin <= x <= xmax and ymin <= y <= ymax)
        return dict(
            center_points_ignoring_header_windows=total,
            center_points_inside_all_windows=common,
        )

    remap = [
        rule
        for rule in constraints["near"]
        if any(t.split(".")[0] in ids for t in rule[:2])
    ]
    prior_area = (
        sum(math.prod(p["package"]["body"]) for p in b["parts"] if p["id"] in ids) / 1e6
    )
    return {
        "grid_um": grid,
        "center_window_intersection_empty": empty,
        "window_count": len(windows),
        "former_body_area_mm2": prior_area,
        "proposed_rectangle_area_mm2": width * depth / 1e6,
        "required_terminal_rules_to_remap": remap,
        "unverified_proposed_layout": True,
        "broadside": scan((width + 1) // 2, (depth + 1) // 2),
        "endwise": scan((depth + 1) // 2, (width + 1) // 2),
        "unmodeled": [
            "exact PTH centers",
            "hole ring, antipad and DFM",
            "mate protrusion",
            "mounting tolerance",
            "trace access and copper",
            "assembly process",
            "test access",
            "edge keepouts outside the rectangular screen",
        ],
    }


def audit(source, public, raw=None):
    c = card()
    d = read(source)
    common = read(public)["common"]
    pins = pin_map(d, c)
    geo = placement(d, c)
    budget = pressure(d, pins, c, common)
    errors = []
    if geo["center_window_intersection_empty"]:
        errors.append("NO_COMMON_ORIGINAL_WINDOW")
    if not any(
        geo[k]["center_points_ignoring_header_windows"]
        for k in ("broadside", "endwise")
    ):
        errors.append("NO_BODY_SCREEN_POINT")
    if not budget["material_range_contains_screen"]:
        errors.append("MATERIAL_TEMPERATURE")
    if (
        budget["pressure_to_floor_margin_a"] is not None
        and budget["pressure_to_floor_margin_a"] < 0
    ):
        errors.append("PRESSURE_ABOVE_AUDITED_FLOOR")
    unknown = [
        "ACTUAL_LOAD_AND_SIGNAL_RETURN",
        "NEIGHBOR_HEATING_AND_RISE",
        "CONDITIONED_CONTACT_BOUND",
        "PTH_DFM_AND_REDESIGN",
        "MATING_GEOMETRY",
        "ACTUAL_PORT_POLARITY_DRAWING",
        "MOUNT_PROCESS_DISAGREEMENT",
        "POWER_TRANSFER_AT_PINS",
        "APPLICATION_WORKING_VOLTAGE",
    ]
    if not budget["entire_environment_inside_audited_curve"]:
        unknown.append("PARTIAL_CURVE_COVERAGE")
    return dict(
        schema="header-bank-screen/1",
        source_sha256=sha256(Path(source).read_bytes()).hexdigest(),
        canonical_interface_sha256=sha256(canonical(common).encode()).hexdigest(),
        reviewed_card_sha256=REVIEW,
        review=raw_sources(c, raw) if raw else "OFFLINE_CARD_ONLY",
        male=c["male"],
        mate=c["female"],
        assembly_status="EXPLORATION_ONLY",
        hard_conflicts=errors,
        unknown=unknown,
        pins=pins,
        screen=budget,
        geometry=geo,
        installed_array_rating_a=None,
        verified_results_transferred=False,
    )


def verify(data, source, public, raw=None):
    require(
        canonical(audit(source, public, raw)) == canonical(data),
        "report does not replay",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("public", type=Path)
    parser.add_argument("--raw", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--out", type=Path)
    group.add_argument("--check", type=Path)
    a = parser.parse_args()
    if a.check:
        verify(read(a.check), a.source, a.public, a.raw)
        print("Reproduced candidate evidence only")
    else:
        data = audit(a.source, a.public, a.raw)
        if a.out:
            require(
                a.out.resolve()
                not in {f.resolve() for f in (a.source, a.public, CARD)},
                "output would overwrite input",
            )
            a.out.write_bytes(
                (
                    json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
                    + "\n"
                ).encode("utf8")
            )
        else:
            print(canonical(data))
