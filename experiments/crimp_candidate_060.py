"""Independent M20-107 + M20-116 candidate selection, dimensions in micrometres.
No insertion, crimp execution, external drive or current derating is inferred.
"""

from argparse import ArgumentParser
from copy import deepcopy
from hashlib import sha256
import json
from math import hypot
from pathlib import Path

SOURCES = {
    "M20-107.pdf": {
        "url": "https://content.harwin.com/asset/b4f1d83e-6b34-4617-ba41-3cc2c2450892/DRG-00377-Technical-Drawing-Datasheet-M20-107-pdf.pdf",
        "sha256": "7513566cebc528557216c6ae7c62ef6b3fa0aed6053fee02690e33d4172b0731",
    },
    "M20-1070200.html": {
        "url": "https://www.harwin.com/products/M20-1070200",
        "sha256": "00df6d01ba7e8f9bb143071fc6b026e71533b7aa9cd42b59f1d572520a569fef",
    },
    "M20-1070300.html": {
        "url": "https://www.harwin.com/products/M20-1070300",
        "sha256": "e33f4ec5e711f0f9a376dd8485d85c4f8968454b82d3684e62e209e7667e095a",
    },
    "M20-116.pdf": {
        "url": "https://content.harwin.com/asset/c59b673f-5a4c-4b37-a69f-92a18780211f/DRG-00378-Technical-Drawing-Datasheet-M20-116-pdf.pdf",
        "sha256": "27b6aaa43bfa13671d8dd64f177026b55727d0e0c286256c4891e45da8b5ff41",
    },
    "M20-1160042.html": {
        "url": "https://www.harwin.com/products/M20-1160042",
        "sha256": "eb26a5d4ed8a327028fe22451599e904cff34a987c5f583e86d350bfebef74b6",
    },
    "M20-783.pdf": {
        "url": "https://content.harwin.com/asset/d6e23765-84b2-4c9c-8c92-6f718b2b03f9/DRG-00386-Technical-Drawing-Datasheet-M20-783-pdf.pdf",
        "sha256": "1d9e362c05cbd275228b8920da59c5b1719dac5d960838b61b94693021be26a5",
    },
    "M20-788.pdf": {
        "url": "https://content.harwin.com/asset/6cf58e40-bf83-49f3-bc68-e7696f2c9dfa/DRG-00395-Technical-Drawing-Datasheet-M20-788-pdf.pdf",
        "sha256": "1e8e33e33a2007ec012f045ad25af9a69ead95d3d83c714e4fcae5dd6d387e70",
    },
    "M20-792R.pdf": {
        "url": "https://content.harwin.com/asset/329b33e0-c659-44bb-96f0-1d1a2178afd8/DRG-02614-Technical-Drawing-Datasheet-M20-792R-pdf.pdf",
        "sha256": "e28ea2eed2eb1d3c3757991376fba67dca02736ce14f4fd036065486813c4ca1",
    },
    "876.pdf": {
        "url": "https://content.harwin.com/asset/58514218-c0a5-4d91-b39d-5a41b3e99943/DRG-00406-Technical-Drawing-Datasheet-M20-876-pdf.pdf",
        "sha256": "aa2517cc5200de31f864be6a10f34f0ee20f24d19581c6a4157a6b964b2390ae",
    },
    "C00120.pdf": {
        "url": "https://content.harwin.com/asset/92486137-0a45-4017-9b78-1edaa8709008/C001-C001XX-Component-Specification-M20-Series-2-54mm-pitch-PCB-connectors.pdf",
        "sha256": "886a13d7e7e8d0b1546a685b321fdaeeca5a596eafe4769e2911d8af88fab403",
    },
    "M20-8760242.html": {
        "url": "https://www.harwin.com/products/M20-8760242",
        "sha256": "c5b81104f75e6d5e1f79224ba3c37b8b5ace6836604d84ea14457bf8ccea29ed",
    },
    "M20-8760342.html": {
        "url": "https://www.harwin.com/products/M20-8760342",
        "sha256": "3679adf190ec79e4e6e0d003aa9f95029a55307318a572b797bacc7076bddd1d",
    },
}
PLUGS = {"M20-8760242": ("M20-1070200", 2), "M20-8760342": ("M20-1070300", 3)}
CONTACT = "M20-1160042"
WIRE_URL = "https://www.alphawire.com/products/wire/hook-up-wire/premium/3050?popup=pdf"
CABLE = "Alpha Wire 3050"
DOCUMENTATION = {
    "housing": "M20-107XX00 issue 8, sheet 2. Notes 1-5, specifications and X.XX tolerance.",
    "crimp": "M20-11600XX issue 13, sheet 2. Ordering 42. Notes 2,4-6,9.",
    "plug": "M20-876XXXX issue 22, sheet 2. Free mating pin and pitch; actual board positions checked separately.",
    "family": "C00120 issue 20 sections 2.2-2.4. Cable housing temperature and force classes specific to 116/8.",
    "wire": WIRE_URL,
    "other": "M20-783 issue 13, M20-788 issue 12, M20-792R issue 5: 1000 VAC voltage proof only, no working VDC inferred.",
}


def need(ok, msg):
    if not ok:
        raise ValueError("E_CRIMP " + msg)


def strict(d):
    return json.dumps(
        d, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def sha(file):
    return sha256(file.read_bytes()).hexdigest()


def read(file):
    def check(items):
        v = dict(items)
        need(len(items) == len(v), "duplicate key")
        return v

    obj = json.loads(file.read_bytes(), object_pairs_hook=check)
    strict(obj)
    return obj


def sources(raw, plug_raw):
    if raw is None and plug_raw is None:
        return False
    need(raw is not None and plug_raw is not None, "partial raw evidence")
    for name, data in SOURCES.items():
        directory = plug_raw if name.startswith(("876", "C00120", "M20-876")) else raw
        need(sha(Path(directory) / name) == data["sha256"], "source " + name)
    for plug, (mate, _) in PLUGS.items():
        a = (Path(plug_raw) / (plug + ".html")).read_text("utf8")
        b = (Path(raw) / (mate + ".html")).read_text("utf8")
        need(
            '"value":"' + mate + '","type":"matings"' in a
            and '"value":"' + plug + '","type":"matings"' in b,
            "bilateral mating",
        )
        need(
            all(
                k in b
                for k in (CONTACT, "3A per contact", "-25°C to +85°C", "0.64mm square")
            ),
            "housing page",
        )
    c = (Path(raw) / (CONTACT + ".html")).read_text("utf8")
    need(
        all(
            k in c
            for k in (
                "M20-107",
                "22-30 AWG",
                "Gold",
                "3A per contact",
                "-40°C to +105°C",
            )
        ),
        "terminal page",
    )
    return True


def turn(x, y, angle):
    need(type(angle) is int and angle in (0, 90, 180, 270), "pose")
    return ((x, y), (-y, x), (-x, -y), (y, -x))[angle // 90]


def terminal(wire):
    need(
        wire["maker"] + " " + wire["mpn"] == CABLE
        and wire["source"] == WIRE_URL
        and wire["gauge_awg"] == 24
        and wire["strands"] == 7
        and wire["strand_awg"] == 32,
        "wire ID",
    )
    lo, hi = wire["insulation_od_um"]
    need(
        [lo, hi] == [round(d * 25400, 1) for d in (0.054, 0.058)]
        and wire["current_rating_a"] is None,
        "insulation or unsupported ampacity",
    )
    return dict(
        mpn=CONTACT,
        wire=CABLE,
        awg=24,
        insulation_od_um=[lo, hi],
        insulation_slack_um=[round(lo - 900, 1), round(1600 - hi, 1)],
        specified_strip_um=[3000, 4000],
        conductor_crimp_height_um=[830, 890],
        minimum_contact_crimp_pull_off_n=29,
        minimum_contact_retention_n=7.84,
        wire_current_capacity_a=None,
        executable=False,
    )


def schedule(plug, populated, temperature):
    mate, n = PLUGS[plug]
    need(type(populated) is int and 0 < populated <= 2 * n, "contact count")
    # Do not promote the 3A individual contact spec or 250VAC to a joint rating.
    spare = [temperature[0] + 25, 85 - temperature[1]]
    return dict(
        mate=mate,
        contact=CONTACT,
        rows=2,
        columns=n,
        body_max_um=[n * 2540 + 300, 5300],
        body_length_um=[13800, 14200],
        housing_temperature_c=[-25, 85],
        requested_temperature_c=temperature,
        temperature_slack_k=spare,
        temperature_in_catalog=min(spare) >= 0,
        free_post_um=[5600, 6000],
        required_post_um=[5500, 6300],
        post_window_slack_um=[100, 300],
        nominal_seated_height_um=9930 - 5800 + 14000,
        axial_extra_separation_screen_um=100,
        crimp_insert_per_contact_n_max=1.2,
        crimp_withdraw_per_contact_n_min=0.8,
        insert_sum_max_n=round(populated * 1.2, 1),
        withdraw_minima_sum_n=round(populated * 0.8, 1),
        gold_catalog_operations=300,
        housing_rating_vac_max=250,
        housing_drawing_proof_vac_1min=1000,
        family_106_107_116_118_proof_vac_1min=800,
        mated_working_vdc=None,
        per_contact_catalog_a=3,
        joint_hot_a=None,
        qualified=False,
    )


def matches(p, design, refdata, assembly=None):
    ref = p["id"]
    plug = p["mpn"]
    need(
        plug in PLUGS and not p["bottom"] and design["ratings"][ref]["mpn"] == plug,
        "board header",
    )
    settings = design["ratings"][ref]["parameters"]
    key, n = PLUGS[plug]
    need(
        settings["positions_per_row"] == n
        and settings["rows"] == 2
        and settings["mating_pitch_um"] == settings["mating_row_pitch_um"] == 2540
        and settings["pin1"] == "upper_left_board_convention"
        and settings["keyed"] is False
        and settings["mount"] == "SMT",
        "mating geometry",
    )
    need(key != settings["mate_candidate"], "pre-existing mate must stay distinct")

    def pos(x, y):
        return [v + d for v, d in zip(p["at"], turn(x, y, p["rot"]), strict=True)]

    rows = []
    for i, (site, base) in enumerate(
        zip(p["package"]["sites"], design["mating"][ref], strict=True)
    ):
        pin = str(i + 1)
        x = (i // 2 * 2 - (n - 1)) * 1270
        y = 1270 if i % 2 == 0 else -1270
        post = pos(x, y)
        land = pos(x, 2525 if y > 0 else -2525)
        name = ref + "." + pin
        net = p["bind"].get(pin)
        need(
            site[0] == base["pin"] == pin
            and site[1] == base["name"] == "P" + pin
            and base["post_um"] == post
            and settings["mating_post_centers_um"][i] == [x, y]
            and base["pad_um"] == land == pos(*site[3]),
            "post vs SMT land",
        )
        need(
            net == refdata[name] and (net is None) == (site[2] == "unused"),
            "terminal binding",
        )
        if assembly is not None:
            actual = assembly["pins"][i]
            need(
                actual["id"] == name
                and actual["mark"] == ("1" if i == 0 else "")
                and actual["at"] == land
                and actual["post_um"] == post
                and actual["net"] == (net or "")
                and base["net"] == net,
                "parent P1 map",
            )
        rows.append(
            dict(
                board=name,
                net=net,
                contact=CONTACT if net else None,
                post_um=post,
                harness_rear_xy_um=[x, y],
                pin1_symbol=i == 0,
            )
        )
    need(
        len(rows) == 2 * n and sum(r["net"] == "GND" for r in rows) > 0,
        "ground or pole count",
    )
    return rows


def clearance(p, b, plug_rows):
    # Full-height 2-D bounding box. Count even low adjacent parts, omit no
    # neighboring connector. Each mated shell includes its 876 seating body.
    def spans(v):
        part = v["package"]
        x, y = part["body"]
        if v["id"] in plug_rows:
            a, c = plug_rows[v["id"]]["selection"]["body_max_um"]
            x, y = max(x, a), max(y, c)
        return [abs(t) + 2 * part["tolerance"] for t in turn(x, y, v["rot"])]

    shell = plug_rows[p["id"]]["selection"]
    dimensions = list(map(abs, turn(*shell["body_max_um"], p["rot"])))
    size = spans(p)
    # This is a budget on centring, not an assertion that manufactured parts
    # or harness alignment stay within that budget.
    centered = [
        (v - w) / 2
        for v, w in zip(p["package"]["body"], shell["body_max_um"], strict=True)
    ]
    edge = min(
        min(x, w - x) - d / 2 for x, w, d in zip(p["at"], b["size"], size, strict=True)
    )
    gaps = []
    for other in b["parts"]:
        if other["id"] == p["id"] or other["bottom"]:
            continue
        delta = [
            max(0, abs(x - u) - (a + c) / 2)
            for x, u, a, c in zip(p["at"], other["at"], size, spans(other), strict=True)
        ]
        gaps.append((hypot(*delta), other["id"]))
    margin, name = min(gaps)
    return dict(
        housing_max_xy_um=dimensions,
        centered_local_slack_um=centered,
        edge_um=edge,
        nearest=name,
        clear_um=margin,
        upper_screen_height_no_wire_um=p["package"]["height"]
        - shell["free_post_um"][0]
        + shell["body_length_um"][1],
        planar_screen_ok=min(centered) >= 0 and edge >= 0 and margin > 0,
    )


def proposed(b, schematic, headers, assembly, temperature, wire):
    assignment = {p: k for k, v in schematic["nets"].items() for p in v}
    assignment.update({p: None for p in schematic["nc"]})
    need(
        len(assignment)
        == sum(map(len, schematic["nets"].values())) + len(schematic["nc"]),
        "duplicate terminal",
    )
    h = {p["id"]: p for p in b["parts"] if p["mpn"] in PLUGS}
    need(
        h and h.keys() == headers["ratings"].keys() == headers["mating"].keys(),
        "header set",
    )
    for doc, file in (("drawing", "876.pdf"), ("spec", "C00120.pdf")):
        need(
            all(headers["sources"][doc][k] == v for k, v in SOURCES[file].items()),
            "drawing binding",
        )
    groups = {}
    for name, p in h.items():
        need(schematic["bom"][name] == p["mpn"], "MPN")
        rows = matches(
            p, headers, assignment, None if assembly is None else assembly[name]
        )
        count = sum(bool(v["contact"]) for v in rows)
        groups[name] = dict(
            plug=p["mpn"],
            selection=schedule(p["mpn"], count, temperature),
            populated=count,
            cavities=rows,
        )
    for name, p in h.items():
        groups[name]["neighborhood"] = clearance(p, b, groups)
    return dict(
        groups=groups,
        contact=terminal(wire),
        housings=len(h),
        positions=sum(len(v["cavities"]) for v in groups.values()),
        crimp_count=sum(v["populated"] for v in groups.values()),
        fits=all(
            v["neighborhood"]["planar_screen_ok"]
            and v["selection"]["temperature_in_catalog"]
            for v in groups.values()
        ),
        adopted=False,
        applied_to_pcb=False,
        m02="UNKNOWN",
        qualified=False,
        production=False,
        measured=False,
    )


def challenge(board, schematic, headers, assembly, temp, wire, candidate):
    denied = []
    first = next(iter(candidate["groups"]))

    def trial(name, change):
        state = deepcopy(
            dict(
                board=board,
                schematic=schematic,
                headers=headers,
                assembly=assembly,
                temp=temp,
                wire=wire,
                answer=candidate,
            )
        )
        change(state)
        try:
            result = proposed(
                *(
                    state[k]
                    for k in (
                        "board",
                        "schematic",
                        "headers",
                        "assembly",
                        "temp",
                        "wire",
                    )
                )
            )
            need(strict(state["answer"]) == strict(result), "forged derived result")
        except ValueError as e:
            need(str(e).startswith("E_CRIMP "), "unexpected rejection")
            denied.append(name)
            return
        raise ValueError("missed " + name)

    def header(s):
        return next(v for v in s["board"]["parts"] if v["id"] == first)

    def answer(s):
        return s["answer"]["groups"][first]

    for k, bad in [
        ("mate", "M20-1060200"),
        ("contact", "M20-1160046"),
        ("body_max_um", [5080, 5100]),
        ("required_post_um", [5400, 6300]),
        ("crimp_insert_per_contact_n_max", 2),
        ("mated_working_vdc", 250),
        ("joint_hot_a", 3),
        ("gold_catalog_operations", 500),
        ("qualified", True),
    ]:
        trial("unsupported_" + k, lambda s: answer(s)["selection"].update({k: bad}))
    trial("wire_over_od", lambda s: s["wire"].update(insulation_od_um=[1371, 1601]))
    trial("wire_wrong_awg", lambda s: s["wire"].update(gauge_awg=30))
    trial("unsupported_ampacity", lambda s: s["wire"].update(current_rating_a=3))
    trial(
        "p1_move",
        lambda s: s["headers"]["mating"][first][0].update(
            post_um=s["headers"]["mating"][first][0]["pad_um"]
        ),
    )
    trial("wrong_shell", lambda s: header(s).update(rot=(header(s)["rot"] + 180) % 360))
    trial("p1_reversed", lambda s: answer(s)["cavities"].reverse())
    trial("phantom_board_approval", lambda s: s["answer"].update(m02="PASS"))
    trial("changed_ground", lambda s: header(s)["bind"].update({"2": "VIN"}))
    trial("unlisted_voltage", lambda s: s["answer"]["contact"].update(vdc=250))
    trial(
        "crimp_height",
        lambda s: s["answer"]["contact"].update(conductor_crimp_height_um=[690, 750]),
    )
    trial(
        "zero_pull",
        lambda s: s["answer"]["contact"].update(minimum_contact_crimp_pull_off_n=0),
    )
    if assembly is not None:
        trial(
            "incorrect_p1_legend",
            lambda s: s["assembly"][first]["pins"][0].update(mark=""),
        )
    plug = candidate["groups"][first]["plug"]
    need(schedule(plug, 1, [-25, 85])["temperature_in_catalog"], "inclusive")
    need(not schedule(plug, 1, [-25, 86])["temperature_in_catalog"], "over-temperature")
    return denied


def review(
    pkg,
    request,
    receipt_sha256,
    branch=None,
    *,
    wire_book=Path("library/harness/parts.json"),
    raw=None,
    plug_raw=None,
):
    """Receipt and request must already belong to the intended public trial."""
    pkg = Path(pkg)
    receipt = read(pkg / "receipt.json")
    need(sha(pkg / "receipt.json") == receipt_sha256, "receipt")
    for f in ("source.json", "design.json", "assembly.json", "request.json"):
        need(sha(pkg / f) == receipt["entries"][f], "entry " + f)
    need(strict(request["brief"]) == strict(read(pkg / "request.json")), "brief")
    ambient = request["common"]["ambient_c"]
    ceiling = request["common"]["max_temperature_rise_c"]
    need(
        len(ambient) == 2
        and all(type(v) in (int, float) for v in [*ambient, ceiling])
        and ambient[0] <= ambient[1]
        and ceiling > 0,
        "condition",
    )
    temp = [ambient[0], ambient[1] + ceiling]
    source = read(pkg / "source.json")
    layout = read(pkg / "design.json")
    assembly = read(pkg / "assembly.json")
    need(
        assembly["view"] == "top"
        and assembly["board"] == layout["key"] == source["key"] == receipt["board"]
        and layout["board"] == source["board"],
        "parent",
    )
    wire = read(Path(wire_book))["interfaces"]["wire"]
    heads = source["header_design"]
    views = {v["id"]: v for v in assembly["parts"] if v["header"]}
    base = proposed(layout["board"], layout["schematic"], heads, views, temp, wire)
    groups = {"original": base}
    controls = {
        "original": challenge(
            layout["board"], layout["schematic"], heads, views, temp, wire, base
        )
    }
    branch_id = None
    if branch is not None:
        branch = Path(branch)
        report = read(branch / "cam_detail.json")
        need(
            all(
                sha(branch / name) == report["inputs"][name]
                for name in ("query.json", "repair_res.json", "cam_output.json")
            ),
            "branch input",
        )
        chosen = read(branch / "query.json")
        result = read(branch / "repair_res.json")["access"]
        need(
            result["ok"] is True
            and result["board"] == chosen["board"]
            and result["key"] == report["board"]
            and sha256(strict(result["routes"])).hexdigest() == report["route_sha"]
            and strict(read(branch / "cam_output.json")["candidate"]) == strict(result),
            "branch binding",
        )
        branch_id = sha(branch / "cam_detail.json")
        derived = proposed(
            result["board"], chosen["schematic"], heads, None, temp, wire
        )
        groups["branch"] = derived
        controls["branch"] = challenge(
            result["board"], chosen["schematic"], heads, None, temp, wire, derived
        )
    need(receipt_sha256 == sha(pkg / "receipt.json"), "package changed")
    return dict(
        source_receipt=receipt_sha256,
        brief_request=sha256(strict(request)).hexdigest(),
        branch_cam=branch_id,
        wire_book=sha(Path(wire_book)),
        sources=SOURCES,
        documentation=DOCUMENTATION,
        checked_originals=sources(raw, plug_raw),
        cases=groups,
        rejections=controls,
        scope="Unadopted harness only. Same PCB and physical posts. Each active cavity has one separate conductor. NC remains empty. Rear view uses local plug axes. No jumper or double crimp assumed.",
        missing=[
            "mated_working_vdc",
            "lateral_offset_and_wipe",
            "wire_dress_and_strain_relief",
            "combined_pin_current_at_temperature",
            "contact_rise_and_mated_loss",
            "true_duty_and_external_drivers",
            "misplug_control",
            "SMT_joint_load",
            "installation_and_crimp_quality",
            "external_debug_host_and_configuration",
        ],
        status="UNKNOWN",
        measured=False,
        production=False,
        qualified=False,
    )


def main():
    p = ArgumentParser()
    p.add_argument("pkg", type=Path)
    p.add_argument("request", type=Path)
    p.add_argument("receipt")
    p.add_argument("output", type=Path)
    p.add_argument("--branch", type=Path)
    p.add_argument("--wire-book", type=Path, default=Path("library/harness/parts.json"))
    p.add_argument("--raw", type=Path)
    p.add_argument("--plug-raw", type=Path)
    a = p.parse_args()
    d = review(
        a.pkg,
        read(a.request),
        a.receipt,
        a.branch,
        wire_book=a.wire_book,
        raw=a.raw,
        plug_raw=a.plug_raw,
    )
    need(d == json.loads(strict(d)), "round trip")
    with a.output.open("xb") as f:
        f.write(strict(d) + b"\n")
    for name, c in d["cases"].items():
        rows = [v["neighborhood"] for v in c["groups"].values()]
        print(
            name,
            c["fits"],
            c["positions"],
            c["crimp_count"],
            len(d["rejections"][name]),
            min(x["edge_um"] for x in rows),
            min(x["clear_um"] for x in rows),
        )


if __name__ == "__main__":
    main()
