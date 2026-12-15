"""Keep exposed-pad land, actual wettable area and drill-tenting clearance separate."""

from copy import deepcopy
from collections import Counter
import shapely as sh
from bank_pressure.selection import identity
from supply_trials_056 import need, load
from thermal_gate_055 import read
from common_024 import save
import bank_spread_057 as spread
import fit_fab_057 as fab
import wet_guard_058 as wet

TOOL_PLUS = 75
FINISH_PLUS = 76
DRILL_AXIS = 50


def groups(t, pads, thermal, book):
    contacts = set()
    bypass = set()
    ep = set()
    for b in t["power_banks"].values():
        aperture = book["parts"][b["mpn"]]["ep"]
        exposed = b["id"] + "." + str(aperture["pin"])
        need(
            not aperture["vip_um"] and exposed in b["ports"]["ground"],
            "unreviewed exposed pad",
        )
        ep.add(exposed)
        for kind in ("input", "output", "ground"):
            contacts.update(b["ports"][kind])
    for row in t["bypass_banks"]:
        bypass.add(row["capacitor"].split(".")[0])
    need(ep == {p for _, p in thermal}, "EP identity")
    result = {}
    for p in pads:
        role = t["roles"][p]
        if p in ep:
            group = "exposed_pad"
        elif (
            p in contacts
            or role in ("power_in", "ground_in")
            or role.startswith("source(")
        ):
            group = "supply_terminal"
        elif p.split(".")[0] in bypass:
            group = "bypass_passive"
        else:
            group = "other"
        result[p] = group
    return result


def holes(a, pad, opening, windows):
    """Exact XY rectangle support for independent drill and mask offsets."""
    values = []
    b = a["board"]
    for r in a["routes"]:
        for v in r["vias"]:
            tool, finish, land = b["through_um"]
            need(
                [v[k] for k in ("tool", "finished", "land")] == b["through_um"]
                and (v["first"], v["last"]) == (1, len(b["copper"]))
                and not any(v[k] for k in ("vip", "filled", "capped", "nfp")),
                "unsupported bore construction",
            )
            center = sh.Point(v["at"])
            bore = max(tool + TOOL_PLUS, finish + FINISH_PLUS) / 2
            values.append(
                dict(
                    at=v["at"],
                    net=r["net"],
                    tool_nominal_um=center.distance(wet.rectangle(pad)) - tool / 2,
                    bore_to_EP_um=center.distance(wet.rectangle(pad, DRILL_AXIS))
                    - bore,
                    bore_to_mask_um=center.distance(
                        wet.rectangle(opening, DRILL_AXIS + wet.OFFSET)
                    )
                    - bore,
                    land_to_mask_um=center.distance(wet.rectangle(opening, wet.OFFSET))
                    - land / 2,
                    bore_to_stencil_nominal_registration_um=min(
                        center.distance(wet.rectangle(v, DRILL_AXIS)) - bore
                        for v in windows
                    ),
                )
            )
    need(values, "missing ground exits")
    minima = {}
    for metric in (
        "tool_nominal_um",
        "bore_to_EP_um",
        "bore_to_mask_um",
        "land_to_mask_um",
        "bore_to_stencil_nominal_registration_um",
    ):
        target = min(values, key=lambda r: r[metric])
        need(target[metric] > 0, "bore exclusion " + metric)
        minima[metric] = dict(value=target[metric], net=target["net"], at=target["at"])
    return minima


def classify(a, t, updated, book):
    spread.guard(a, t)
    revised = dict(a, routes=updated)
    spread.guard(revised, t)
    pads, mask, paste, nets, thermal, _ = fab.marks(a)
    stencil = fab.stencil_policy(pads, paste)
    labels = groups(t, pads, thermal, book)
    delta = wet.exposed(a, updated)
    old = wet.metal(a, pads, nets)
    new = wet.metal(revised, pads, nets)
    ep = {}
    ordinary = {}
    for pin, role in labels.items():
        if pin in delta:
            ordinary[pin] = dict(group=role, role=t["roles"][pin], **delta[pin])
        if role != "exposed_pad":
            continue
        p = wet.rectangle(pads[pin])
        m = wet.rectangle(mask[pin])
        n = nets[pin]
        lower = old[n].intersection(m).area
        upper = new[n].intersection(m).area
        apertures = paste[pin]
        exposed_area = sum(wet.rectangle(k).area for k in apertures)
        need(
            n == a["board"]["ground"]
            and len(apertures) == 4
            and stencil["arrays"][pin]["count"] == 4,
            "EP window assignment",
        )
        ep[pin] = dict(
            land_um2=p.area,
            opening_um2=m.area,
            aperture_um2=exposed_area,
            paste_over_land=exposed_area / p.area,
            paste_over_old_open_copper=exposed_area / lower,
            paste_over_new_open_copper=exposed_area / upper,
            exclusions=holes(revised, pads[pin], mask[pin], apertures),
        )
    counts = Counter(labels.values())
    changes = Counter(labels[k] for k in delta)
    return dict(
        baseline=identity(a["routes"]),
        candidate=identity(updated),
        pad_classes={k: dict(total=v, changes=changes[k]) for k, v in counts.items()},
        untouched_non_ep=all(labels[k] == "exposed_pad" for k in delta),
        changes=ordinary,
        exposed=ep,
        area_status="SENSITIVITY_ONLY",
        actual_solder_joint="UNKNOWN",
        qualified=False,
        limits=dict(
            mask_axis_um=wet.OFFSET,
            drill_axis_um=DRILL_AXIS,
            tool_plus_um=TOOL_PLUS,
            finish_plus_um=FINISH_PLUS,
        ),
        scope="Land fraction uses supplier pad geometry. Open copper ratios are sensitivities, not acceptance limits. Tenting integrity, actual stencil register, chemistry and solder voids require independent evidence.",
    )


def controls(a, t, updated, book):
    pads, mask, paste, _, ep, _ = fab.marks(a)
    pin = ep[0][1]
    mark = pads[pin]
    ap = mask[pin]
    cases = {}

    def reject(name, edit, reason):
        damaged = deepcopy(updated)
        [g] = [r for r in damaged if r["net"] == a["board"]["ground"]]
        edit(g["vias"][0])
        try:
            holes(dict(a, routes=damaged), mark, ap, paste[pin])
        except ValueError as exc:
            need(reason in str(exc), "unexpected diagnostic " + str(exc))
            cases[name] = str(exc)
            return
        raise AssertionError(name)

    x, y = mark[4]
    edge = x + mark[2] // 2
    reject("tool_center_in_pad", lambda v: v.update(at=[x, y]), "bore exclusion")
    reject(
        "nominal_drill_passes_but_extreme_hits_pad",
        lambda v: v.update(at=[edge + 250, y]),
        "bore_to_EP_um",
    )
    reject(
        "passes_pad_but_hits_mask",
        lambda v: v.update(at=[edge + 315, y]),
        "bore_to_mask_um",
    )
    reject("metal_land_mask", lambda v: v.update(at=[edge + 400, y]), "land_to_mask_um")
    reject("vip", lambda v: v.update(vip=True), "unsupported bore")
    reject("filled", lambda v: v.update(filled=True), "unsupported bore")
    reject("wrong_span", lambda v: v.update(last=2), "unsupported bore")
    reject("tool_drift", lambda v: v.update(tool=v["tool"] + 10), "unsupported bore")
    try:
        groups(t, pads, ep[1:], book)
    except ValueError as exc:
        need(str(exc) == "EP identity", "unexpected EP diagnostic")
        cases["missing_ep"] = str(exc)
    else:
        raise AssertionError("missing EP")
    return cases


def evaluate(trials, main, wet_folder, destination):
    obj = read(trials)
    book = load()
    rows = []
    for j, (t, row) in enumerate(zip(obj["alternatives"], obj["layout"], strict=True)):
        a = row["repair"]["access"]
        raw = read(main / "500" / f"case-{16 * j}" / "request.json")
        revised = read(wet_folder / f"routes{j}.json")
        nominal = classify(a, t, raw["routes"], book)
        guarded = classify(a, t, revised, book)
        report = read(wet_folder / f"review{j}.json")
        need(
            identity(t) == row["trial"]
            and raw["board"] == a["board"]
            and report["from_routes"] == nominal["candidate"]
            and report["proposed"] == guarded["candidate"]
            and report["initial"] == identity(a["routes"]),
            "mixed geometry",
        )
        need(guarded["untouched_non_ep"], "unprotected opening")
        rows.append(
            dict(
                layout=j,
                reference=nominal,
                guarded=guarded,
                negative_controls=controls(a, t, revised, book) if j == 0 else {},
            )
        )
    save(destination, rows)
    return rows
