"""Independent steady-film and heat projection diagnostics. SI at the energy boundary."""

from collections import defaultdict
from math import fsum, pi, isfinite, hypot, dist


def need(ok, why):
    if not ok:
        raise ValueError("film: " + why)


def num(v, *, positive=False):
    need(
        type(v) in (int, float) and isfinite(v) and (v > 0 if positive else v >= 0),
        "physical magnitude",
    )
    return v


def rectangle(origin, size, orientation, offset=(0, 0)):
    x, y = offset
    w, h = size
    need(orientation in (0, 90, 180, 270) and min(w, h) > 0, "orthogonal frame")
    for _ in range(orientation // 90):
        x, y = -y, x
        w, h = h, w
    x += origin[0]
    y += origin[1]
    return x - w / 2, y - h / 2, x + w / 2, y + h / 2


def union(boxes):
    """Exact rectangular union area in square micrometres."""
    xs = sorted({x for box in boxes for x in box[::2]})
    value = 0
    for left, right in zip(xs, xs[1:]):
        top = 0
        for y, b in sorted((y, b) for x, y, a, b in boxes if x < right and a > left):
            value += (right - left) * max(0, b - max(y, top))
            top = max(top, b)
    return value


def surface(board, routes):
    w, h = board["size"]
    need(
        not board["npth"] and min(w, h) > 0 and len(board["copper"]) > 1,
        "rectangular bare substrate",
    )
    bores = []
    for run in routes:
        for v in run["vias"]:
            x, y = v["at"]
            r = num(v["finished"], positive=True) / 2
            need(
                v["drill"] == "through"
                and v["first"] == 1
                and v["last"] == len(board["copper"])
                and not any(v[k] for k in ("filled", "capped", "backdrill"))
                and min(x, w - x, y, h - y) >= r
                and all(hypot(x - u, y - t) >= r + s for u, t, s in bores),
                "unsupported or intersecting aperture",
            )
            bores.append((x, y, r))
    hole = pi * fsum(r * r for x, y, r in bores)
    faces = [[], []]
    for p in board["parts"]:
        x, y, a, b = rectangle(p["at"], p["package"]["body"], p["rot"])
        region = max(0, x), max(0, y), min(w, a), min(h, b)
        need(region[0] < region[2] and region[1] < region[3], "unplaced body")
        faces[int(p["bottom"])].append(region)
    covered = list(map(union, faces))
    gross = 2 * w * h
    solid = gross - 2 * hole
    # Hole union and body union may overlap. Subtract at most their sum,
    # at least the larger area on each face. No double-counted exact claim.
    shaded_low = solid - sum(covered)
    shaded_high = gross - sum(max(hole, a) for a in covered)
    need(
        0 < shaded_low <= shaded_high + 1e-6 and shaded_high <= solid + 1e-6,
        "area order",
    )
    return dict(
        gross_m2=gross * 1e-12,
        solid_m2=solid * 1e-12,
        bores=len(bores),
        bore_per_side_mm2=hole * 1e-6,
        body_projection_mm2=[a * 1e-6 for a in covered],
        blocked_body_area_range_m2=[shaded_low * 1e-12, shaded_high * 1e-12],
    )


def sources(board, watts):
    pins = {}
    for p in board["parts"]:
        for name, role, _, offset, key in p["package"]["sites"]:
            pin = p["id"] + "." + name
            if pin not in watts:
                continue
            land = p["package"]["lands"][key]
            need(
                pin not in pins
                and not p["bottom"]
                and land["rect"]
                and not land.get("extra_copper_um")
                and not land.get("pth_um"),
                "unsupported heat contact",
            )
            box = rectangle(p["at"], land["size"], p["rot"], offset)
            x, y, a, b = box
            need(
                x >= 0 and y >= 0 and a <= board["size"][0] and b <= board["size"][1],
                "contact extent",
            )
            area = (a - x) * (b - y) * 1e-6
            pins[pin] = dict(
                role=role,
                box_um=list(box),
                area_mm2=area,
                power_w=num(watts[pin]),
                projected_w_mm2=watts[pin] / area,
            )
    need(pins.keys() == watts.keys() and fsum(watts.values()) > 0, "unmapped heat")
    return {pin: r for pin, r in pins.items() if r["power_w"] > 0}


def locate(pins, reply):
    (x, y), layer, temp = reply["hotspot"]
    if reply.get("heat_model") == "refined":
        x0, y0, x1, y1 = reply["refined"]["hotspot_region_um"]
    else:
        step = reply["pitch_um"]
        need(
            step > 0 and x % step == step // 2 and y % step == step // 2,
            "off-grid peak",
        )
        x0, y0 = x - step // 2, y - step // 2
        x1, y1 = x0 + step, y0 + step
    need(x1 > x0 and y1 > y0 and (x, y) == ((x0 + x1) // 2, (y0 + y1) // 2), "hot cell")
    hits = []
    center = []
    distances = defaultdict(lambda: float("inf"))
    nearest = []
    for pin, r in pins.items():
        a, b, u, v = r["box_um"]
        owner = pin.rsplit(".", 1)[0]
        nearest.append((dist((x, y), ((a + u) / 2, (b + v) / 2)), pin))
        distances[owner] = min(
            distances[owner], hypot(max(a - x, x - u, 0), max(b - y, y - v, 0))
        )
        if layer != 1:
            continue
        if a <= x <= u and b <= y <= v:
            center.append(pin)
        dx = min(x1, u) - max(x0, a)
        dy = min(y1, v) - max(y0, b)
        if dx > 0 and dy > 0:
            hits.append(pin)
    return dict(
        hotspot=reply["hotspot"],
        cell_um=[x0, y0, x1, y1],
        center_hits=sorted(center),
        cell_hits=sorted(hits),
        nearest_xy_center=min(nearest)[1],
        lateral_to_device_heated_land_um=dict(distances),
    )


def budget(area, watts, h, limit):
    watts = num(watts)
    target = num(limit, positive=True)
    film = num(h, positive=True)
    lo, hi = area["blocked_body_area_range_m2"]
    solid = area["solid_m2"]
    need(0 < lo <= hi <= solid * (1 + 1e-12), "exposed area")
    return dict(
        solid_floor_k=watts / (solid * film),
        solid_required_h=watts / (solid * target),
        tolerable_area_loss_fraction=1 - watts / (solid * film * target),
        shaded_required_h=[watts / (hi * target), watts / (lo * target)],
        shaded_violates_even_best_area=watts > target * film * hi + 1e-10,
    )


def ledger(audit, c):
    """Necessary power inequality if the declared external service is actually met."""
    domains = {d["name"]: d for d in audit["declared_domains"]}
    incoming = domains["input"]["source"]
    external = domains["external"]
    (pin,) = external["feed"]
    (g,) = external["returns"]
    need(
        len(domains) == len(audit["declared_domains"]) and len(incoming) == 2,
        "domain identity",
    )
    amps = fsum(
        num(i["amps"], positive=True) for i in c["loads"] if i["source"] == incoming
    )
    external_a = fsum(
        num(i["amps"], positive=True) for i in c["loads"] if i["sink"] == [pin, g]
    )
    need(
        amps >= external_a > 0 and abs(external_a - external["current_a"]) <= 1e-12,
        "input or external load",
    )
    pin_w = amps * num(audit["input_connector_v"][1], positive=True)
    pout = external_a * num(audit["output_spec_v"][0], positive=True)
    total = fsum(num(v) for v in c["watts"].values())
    gap = total + pout - pin_w
    return dict(
        input_a=amps,
        input_max_w=pin_w,
        target_export_min_w=pout,
        device_heat_w=total,
        excess_before_copper_w=gap,
        mixed_if_target_met=gap > 1e-10,
    )


def check(q, reply, key, area):
    c = q["conditions"]
    step = c["pitch_um"]
    model = c["heat_model"]
    need(
        reply["board"] == key
        and c["basis"] == reply["basis"]
        and reply["pitch_um"] == step
        and reply["heat_model"] == model
        and type(step) is int
        and step > 0
        and 1 <= reply["hotspot"][1] <= len(q["board"]["copper"])
        and all(
            0 <= i < edge
            for i, edge in zip(reply["hotspot"][0], q["board"]["size"], strict=True)
        )
        and model in ("slices", "refined")
        and all(d % step == 0 for d in q["board"]["size"])
        and reply["converged"] is True
        and all(reply[k] is False for k in ("mesh_qualified", "measured", "qualified")),
        "unbound or promoted",
    )
    need(len(c["loads"]) == len(reply["terminals"]) > 0, "port denominator")
    work = []
    for demand, t in zip(c["loads"], reply["terminals"], strict=True):
        need(all(demand[k] == t[k] for k in ("source", "sink")), "work contact")
        a, b = demand["source"]
        p, g = demand["sink"]
        v = reply["port_volts"]
        work.append((v[a] - v[p] + v[g] - v[b]) * demand["amps"])
    copper = num(reply["copper_w"])
    joule = fsum(num(v) for row in reply["conductors"] for v in row["joule_w"].values())
    need(
        abs(joule - copper) < 1e-8 and abs(fsum(work) - copper) < 1e-8, "copper balance"
    )
    balance = abs(reply["balance_w"])
    total = fsum(c["watts"].values()) + joule
    rise = num(reply["max_rise_k"])
    mapping = 0 if model == "slices" else abs(reply["refined"]["heat_mapping_error_w"])
    film = num(c["h_w_m2k"], positive=True)
    exposed = area["gross_m2" if model == "slices" else "solid_m2"]
    floor = (total - balance - mapping) / (film * exposed)
    need(
        balance < 1e-7
        and mapping < 1e-9
        and rise + 1e-8 >= floor
        and abs(reply["hotspot"][2] - rise - c["ambient_c"]) < 1e-7
        and abs(reply["thermal_margin_k"] + rise - c["max_rise_c"]) < 1e-7,
        "film balance",
    )
    pin = sources(q["board"], c["watts"])
    return dict(
        **locate(pin, reply),
        no_package_model="no contact, junction" in reply["scope"],
        rise_k=rise,
        total_w=total,
        copper_w=copper,
        film_area_m2=exposed,
        mean_floor_k=floor,
        reported_abs_balance_w=balance,
        terminal_work_gap_w=abs(copper - fsum(work)),
        status=reply["status"],
    )


def coverage(requirements, records, missing, unresolved):
    """Evidence limits of this input only. Never translate a scalar film value to a field guarantee."""
    need(records and all(r["h"] > 0 for r in records), "thermal evidence")
    assumed = sorted(set(r["h"] for r in records))
    declared = requirements.get("h_w_m2k")
    return dict(
        modeled_film_values=assumed,
        requested_film=declared,
        ambient_film_evidence="NO_MODEL" if declared is None else "REVIEW_REQUIRED",
        junction_transfer="NO_MODEL"
        if all(x["no_package_model"] for x in records)
        else "REVIEW_REQUIRED",
        original_operating_current="NO_MODEL" if missing else "REVIEW_REQUIRED",
        alternate_operating_current="NO_MODEL" if unresolved else "REVIEW_REQUIRED",
    )
