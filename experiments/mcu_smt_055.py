"""Independent Harwin M20-876XX42 land and top-view assembly oracle.

Numbers are read from the manufacturer drawing, without importing the placement
engine, component library or the equivalent projected board under test.
"""

import math

DRAWING = "https://content.harwin.com/asset/58514218-c0a5-4d91-b39d-5a41b3e99943/DRG-00406-Technical-Drawing-Datasheet-M20-876-pdf.pdf"
SPEC = "https://content.harwin.com/asset/92486137-0a45-4017-9b78-1edaa8709008/C001-C001XX-Component-Specification-M20-Series-2-54mm-pitch-PCB-connectors.pdf"
DOCS = {
    "drawing": {
        "url": DRAWING,
        "sha256": "aa2517cc5200de31f864be6a10f34f0ee20f24d19581c6a4157a6b964b2390ae",
        "locator": "M20-876XXXX sheet 2, issue 22, note 3",
    },
    "specification": {
        "url": SPEC,
        "sha256": "886a13d7e7e8d0b1546a685b321fdaeeca5a596eafe4769e2911d8af88fab403",
        "locator": "C00120 issue 20 pp 2-3",
    },
}
# Legacy footprint names here describe only the electrical pin partition.
MATCH = {
    "M20-8760242": "TSW-102-07-G-D",
    "M20-8760342": "TSW-103-07-G-D",
}


def need(ok, code):
    if not ok:
        raise ValueError(code)


def count(mpn):
    need(mpn in MATCH, "E_UNLISTED_HEADER")
    return 2 if mpn == "M20-8760242" else 3


def frame(mpn):
    n = count(mpn)
    center = (8200 - 3150) // 2
    pads = [
        [2540 * i - 1270 * (n - 1), s * center, 1000, 3150]
        for i in range(n)
        for s in (1, -1)
    ]
    # Include housing length tolerance and the mask over the maximum land span.
    # Drawing height chain goes to the centerline, then half of the lead width.
    height = 5800 + 200 + 2540 + 150 + 1270 + 200 + (640 + 150) // 2
    return (
        [n * 2540 + 350, 8200 + 100 + 2 * 50, 2 * ((height + 1) // 2)],
        [f"P{i + 1}" for i in range(n * 2)],
        pads,
    )


def project(part, number, mating):
    n = count(part["mpn"])
    need(type(number) is int and 1 <= number <= 2 * n, "E_ORDINAL")
    r = part["rot"]
    need(type(r) is int and r in (0, 90, 180, 270), "E_HEADER_ORIENTATION")
    offset = 1270 if mating else 2525
    x = (1 - n + 2 * ((number - 1) // 2)) * 1270
    y = offset if number % 2 else -offset
    dx, dy = [(x, y), (-y, x), (-x, -y), (y, -x)][r // 90]
    return [part["at"][0] + dx, part["at"][1] + dy]


def check_part(part):
    pkg = part["package"]
    size, names, pads = frame(part["mpn"])
    need(
        not part["bottom"]
        and pkg["source"]["ref"] == DRAWING
        and not pkg.get("body_offset")
        and not pkg.get("overhang_um"),
        "E_SMT_ORIGIN",
    )
    need(pkg["body"] + [pkg["height"]] == size, "E_ENVELOPE")
    need(len(pkg["lands"]) == len(pkg["sites"]) == len(names), "E_CONTACTS")
    for i, (site, pad) in enumerate(zip(pkg["sites"], pads, strict=True), 1):
        key = str(i)
        need(
            site[0] == site[4] == key
            and site[1] == names[i - 1]
            and site[3] == pad[:2],
            "E_SITE",
        )
        land = pkg["lands"][key]
        need(
            land["rect"]
            and not land["smd"]
            and land.get("pth_um") is None
            and land.get("paste_offsets") is None
            and land["paste"] == land["size"] == pad[2:]
            and not land.get("vip_um")
            and not land.get("extra_copper_um")
            and not land.get("paste_windows_um"),
            "E_LAND",
        )
        need(land["mask"] == [a + 100 for a in pad[2:]], "E_MASK_EXPANSION")


def nominal(h, part):
    check_part(part)
    mpn = part["mpn"]
    need(
        h["header"]
        and h["mpn"] == mpn
        and h["at"] == part["at"]
        and h["rotation"] == part["rot"]
        and h["id"] == part["id"],
        "E_HEADER_IDENTITY",
    )
    names = {t["id"]: t for t in h["pins"]}
    need(len(names) == len(h["pins"]) == 2 * count(mpn), "E_HEADER_CONTACTS")
    tails, posts = {}, {}
    for j in range(1, len(names) + 1):
        key = part["id"] + "." + str(j)
        need(key in names, "E_HEADER_LABEL")
        tails[key] = project(part, j, False)
        posts[key] = project(part, j, True)
        row = names[key]
        need(
            row["at"] == tails[key]
            and row["net"] == part["bind"].get(str(j), "")
            and row["mark"] == ("1" if j == 1 else ""),
            "E_SMT_TERMINAL",
        )
        need(row.get("post_um") == posts[key], "E_POST")
    # The drawing controls pitch and end span, not independent post sweeps.
    # Results below are stated explicitly for a centered symmetric model.
    pitch_dev = (200 + 100) / 2
    width_min, post_width_max, post_width_min = 1000 - 50, 640 + 150, 640 - 150
    loc = part["package"]["tolerance"]
    lateral = pitch_dev + loc
    toe = (8200 - 100 - (7200 + 300)) / 2 - loc
    overlap = min(post_width_min, width_min, (width_min + post_width_min) / 2 - lateral)
    need(toe >= 0 and overlap > 0 and math.isfinite(overlap), "E_PROJECTED_SEATING")
    return dict(
        id=part["id"],
        mpn=mpn,
        mount="SMT",
        positions_um=tails,
        mating_posts_um=posts,
        mate_candidate=f"M20-787{count(mpn):02d}42",
        assembly_map="explicit_board_pin1",
        hole_fit="NOT_APPLICABLE",
        nominal_position_check="matched",
        models={
            "symmetric_tail": dict(
                toe_min_um=toe,
                transverse_overlap_min_um=overlap,
                full_width_clearance_um=(width_min - post_width_max) / 2 - lateral,
                coplanarity_um=100,
                excludes=[
                    "tail sweep, wetting and stencil transfer",
                    "mated envelope and retention",
                    "joint-process qualification",
                ],
            )
        },
    )


def trace(source, parts):
    """Cross-check the pre-route header proposal against final placements and BOM."""
    chosen = {p["id"]: p for p in parts if p["mpn"] in MATCH}
    block = source.get("header_design") or {}
    need(
        block.get("ok") is True
        and block.get("stage") == "headers_unrouted"
        and set(block.get("mating", {}))
        == set(block.get("ratings", {}))
        == set(chosen),
        "E_SMT_TRACE",
    )
    for topic, local in (("drawing", "drawing"), ("spec", "specification")):
        source_doc = block["sources"][topic]
        need(
            source_doc["url"] == DOCS[local]["url"]
            and source_doc["sha256"] == DOCS[local]["sha256"],
            "E_SMT_DATASHEET",
        )
    changes = block["changes"]
    need(len(changes) == len(chosen), "E_SMT_CHANGES")
    for ref, p in chosen.items():
        mpn = p["mpn"]
        record = {"id": ref, "old": MATCH[mpn], "new": mpn}
        need(
            changes.count(record) == source["changes"].count(record) == 1,
            "E_SMT_CHANGES",
        )
        rating = block["ratings"][ref]
        need(
            rating["mpn"] == mpn
            and rating["source"] == DRAWING
            and rating["parameters"]["mate_candidate"] == f"M20-787{count(mpn):02d}42"
            and rating["limits"]["simultaneous_current_verified"] is False,
            "E_SMT_MATE",
        )
        expected = []
        for number, site in enumerate(p["package"]["sites"], 1):
            net = p["bind"].get(str(number))
            need((net is None) == (site[2] in ("unused", "nc")), "E_SMT_ROLE")
            name = f"{ref}.{number}"
            need(
                source["terminal_map"].get(name) == name
                and source["terminal_map"].get(f"{ref}.{site[1]}") == name,
                "E_SMT_ALIAS",
            )
            expected.append(
                {
                    "pin": str(number),
                    "name": site[1],
                    "role": site[2],
                    "net": net,
                    "post_um": project(p, number, True),
                    "pad_um": project(p, number, False),
                }
            )
        need(expected == block["mating"][ref], "E_SMT_STALE")
