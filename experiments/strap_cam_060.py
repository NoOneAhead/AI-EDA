"""Independent readback of a strap repair's CAM directory.

Do not synthesize an assembly drawing, receipt or signed package. The
legacy source supplies verified footprint definitions for retained parts.
"""

import json
from math import cos, pi
import re
import mcu_fab_053 as profile
from strap_audit_060 import (
    classify,
    iface,
    need,
    partition,
)
from clock_feedback_053 import read
import fit_fab_057 as fit
import mcu_fab_052 as fab
import readback_034 as rb


def consume(files, ac, query):
    q = query["schematic"]
    design = dict(**ac, bypass=query["bypass"], schematic=q)
    profile.family_contract(design)
    role = classify(q)
    b = ac["board"]
    placement = rb.inventory(files, b, q)
    pp = rb.csv_map(
        files["placement.csv"], ["ref", "x_um", "y_um", "face", "ccw_after_mirror"]
    )
    need(
        all(
            pp[key] == [str(x), str(y), "T", str(turn)]
            for key, (x, y, _, turn) in placement.items()
        ),
        "PLACEMENT",
    )
    edge = rb.outline(files, b)
    process = rb.read(files["process.json"])
    need(
        process["key"] == ac["key"]
        and process["review_only"] is True
        and process["process"] == b["process"] == "ML23"
        and process["policy"] == rb.reference("library/hdi/parts23.json")["ML23"]
        and process["copper_um"] == b["copper"]
        and process["dielectric_um"] == b["dielectric"]
        and process["planes"] == b["planes"] == {"2": "GND", "3": "VCC"}
        and process["mechanical"] == "tented both sides"
        and "ENIG" in process["sequence"],
        "PROCESS",
    )
    pads, mask, prints, nets, ep, polar = fit.marks(ac)
    need(
        not ep
        and not polar
        and nets == partition(q)[0]
        and all(len(v) == 1 for v in prints.values()),
        "ASSEMBLY_SCOPE",
    )
    for part in b["parts"]:
        if part["mpn"] in profile.SMT_HEADERS:
            profile.smt.check_part(part)
    stencil = {k: v[0] for k, v in prints.items()}
    holes, leads = fab.holes(
        b, design, process, rb.signals(files, "PTH_L1-L4.drl"), pads, stencil
    )
    need(not leads, "THROUGH_LEADS")
    copper, openings, paste, shapes = fab.read_copper(
        files, b, design, edge, pads, mask, stencil, holes, leads, process
    )
    analytic = fab.artwork(b, design, shapes, holes, pads, leads, mask)
    voids = [v for v in analytic.pop("same_net_near") if v["open_um"] > 1e-6]
    body = {
        p["id"]: rb.rect(p["at"], *fab.flip(p["package"]["body"], p["rot"]))
        for p in b["parts"]
    }
    tests = fab.dft(design, b, process, body, openings, paste, shapes, edge, holes)
    # The physical island reader tessellates circular lands and antipads
    # identically, so their concentric polygons' apothem difference is smaller
    # than the exact radial gap. Keep both quantities and verify the geometry.
    gaps = []
    for hole in holes.values():
        gaps.append((hole["anti"] - hole["land"]) / 2)
    radial = min(gaps)
    projected = radial * cos(pi / (4 * 96))
    # fit.balance receives dark annuli and clear antipads with the plane last.
    cols = {k: (v[1:] + v[:1] if k in (2, 3) else v) for k, v in shapes.items()}
    fill = fit.balance(b, cols, holes)
    need(
        copper["nets_and_nc"] == role["nc"] + role["nets"]
        and not copper["header_holes"]
        and len(placement) == role["parts"],
        "CAM_PARTITION",
    )
    return dict(
        nominal_partition=role["mode"],
        inventory=len(placement),
        landing_count=len(pads),
        stencil=fit.stencil_policy(pads, prints),
        plated_barrels=len(holes),
        copper=copper,
        radial_gap_um=radial,
        concentric_polygon_gap_um=projected,
        analytic=analytic,
        open_slits=voids,
        balance=fill,
        probe_access=tests,
        assembly_artwork="NOT_SUPPLIED",
        installation="UNKNOWN",
        measured=False,
        qualified=False,
        production=False,
    )


def controls(files, ac, query):
    rejected = {}

    def trial(label, path, change, error):
        altered = dict(files)
        altered[path] = change(files[path])
        need(altered[path] != files[path], "NO_MUTATION")
        altered["manifest.json"] = json.dumps(rb.digests(altered)).encode()
        try:
            consume(altered, ac, query)
        except ValueError as ex:
            need(str(ex).startswith(error), "DIAGNOSTIC_" + label + " " + str(ex))
            rejected[label] = str(ex)[:130]
        else:
            raise AssertionError(label)

    header = classify(query["schematic"])["header"]
    part = iface.by_id(ac["board"]["parts"])[header]
    prefix = header.encode() + b","

    def wrong_turn(data):
        return b"".join(
            (
                line.rsplit(b",", 1)[0]
                + b","
                + str((part["rot"] + 180) % 360).encode()
                + b"\n"
            )
            if line.startswith(prefix)
            else line
            for line in data.splitlines(keepends=True)
        )

    trial("reversed_debug_header", "placement.csv", wrong_turn, "E_PNP")
    trial(
        "installed_socket",
        "BOM.csv",
        lambda data: data.replace(part["mpn"].encode(), b"M20-7870342"),
        "E_BOM",
    )
    trial(
        "missing_plated_hole",
        "PTH_L1-L4.drl",
        lambda data: re.sub(rb"(?m)^X[0-9.]+Y[0-9.]+\r?\n", b"", data, count=1),
        "E_EXCELLON",
    )
    trial(
        "power_probe_map",
        "process.json",
        lambda data: json.dumps({**rb.read(data), "fixture": {}}).encode(),
        "E_MASK",
    )
    trial(
        "promoted",
        "process.json",
        lambda data: json.dumps({**rb.read(data), "review_only": False}).encode(),
        "E_STRAP_PROCESS",
    )
    x, y = fit.marks(ac)[0][header + ".6"][4]
    flash = f"X{x * 1000}Y{y * 1000}D03*".encode()
    for fname, code in [("Mask1.gbr", "E_MASK"), ("Paste1.gbr", "E_PASTE")]:
        trial(
            "lost_control_" + fname,
            fname,
            lambda data: data.replace(flash, b"", 1),
            code,
        )

    def false_copper(data):
        # Addition inside the same pad preserves connectivity. Independent
        # artwork comparison must still reject this CAM-only extra flash.
        return data.replace(flash, flash + b"\n" + flash, 1)

    trial("unmapped_pad", "L1.gbr", false_copper, "E_COPPER_ART")
    return rejected


def bind(root, query, reply, files):
    req = read(root / "cam_request.json")
    ac = reply["access"]
    need(
        req
        == dict(
            op="fabrication_review",
            detail=True,
            repair=False,
            fixture=ac["fixture"],
            design=dict(
                ok=True,
                board=ac["board"],
                routes=ac["routes"],
                schematic=query["schematic"],
            ),
        ),
        "EXPORT_REQUEST",
    )
    for name, op in [("cam_output", "review_export"), ("replay", "exact")]:
        v = read(root / (name + ".json"))
        need(
            v["ok"]
            and v["board"] == ac["key"]
            and v["candidate"] == ac
            and v["assembly"] == reply["after"]
            and not v["holds"]
            and v["power"]["status"] == "not_supplied"
            and not any(v[k] for k in ("qualified", "measured", "production")),
            "EXPORT_SCOPE",
        )
        need(
            v["artifact"]
            == dict(
                status=op,
                differences=[],
                files=len(files),
                first=None,
                mismatch_count=0,
                manifest_sha256=rb.sha(files["manifest.json"]),
            ),
            "EXPORT_HASH",
        )
