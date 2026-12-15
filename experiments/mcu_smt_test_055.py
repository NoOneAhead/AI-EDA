"""Synthetic geometry and invalid-input tests for the SMT assembly oracle."""

from copy import deepcopy
import argparse
import json
from pathlib import Path
from hashlib import sha256

import mcu_smt_055 as smt
import mcu_header_fit_053 as fit
import mcu_fab_053 as family


def read(path):
    return json.loads(path.read_bytes())


def verify(package, library):
    path = library / "parts.json"
    digest = sha256(path.read_bytes()).hexdigest()
    smt.need(
        path.with_suffix(".sha256").read_text(encoding="ascii").strip() == digest,
        "E_LIBRARY",
    )
    book = read(path)
    receipt = read(package / "receipt.json")
    for filename in ("design.json", "assembly.json", "source.json", "cam/process.json"):
        smt.need(
            sha256((package / filename).read_bytes()).hexdigest()
            == receipt["entries"][filename],
            "E_REFERENCE",
        )
    original = read(package / "design.json")
    original_assembly = read(package / "assembly.json")
    process = read(package / "cam/process.json")
    base = dict(
        revision=receipt["revision"],
        board=original["key"],
        selection={"controller": family.MCU},
    )
    smt.need(family.MCU in original["schematic"]["bom"].values(), "E_REFERENCE_MCU")
    family.family_contract(original)
    historical = fit.inspect(
        {"design": original, "assembly": original_assembly, "cam/process": process},
        base,
    )
    smt.need(
        historical["plated_header_pins"] > 0 and not historical["smt_header_pins"],
        "E_REFERENCE_PTH",
    )
    revised = deepcopy(original)
    assembly = deepcopy(original_assembly)
    refs = {p["id"]: p for p in assembly["parts"] if p["header"]}
    parts = {}
    for p in revised["board"]["parts"]:
        if p["id"] not in refs:
            continue
        ident = p["id"]
        parts[ident] = p
        h = refs[ident]
        next_part = book["interfaces"]["alternatives"][p["mpn"]]
        c = book["parts"][next_part]
        h["mpn"] = p["mpn"] = revised["schematic"]["bom"][ident] = next_part
        pkg = p["package"]
        pkg.update(
            kind=c["package"],
            source={"ref": c["source"]},
            body=c["body_um"],
            height=c["height_um"],
        )
        posts = c["parameters"]["mating_post_centers_um"]
        for j, site in enumerate(pkg["sites"]):
            local = c["pads_um"][j]
            site[3] = local[:2]
            pkg["lands"][site[0]] = dict(
                size=local[2:],
                mask=[a + 100 for a in local[2:]],
                paste=local[2:],
                paste_offsets=None,
                rect=True,
                smd=False,
            )
        for angle in (0, 90, 180, 270, h["rotation"]):
            p["rot"] = h["rotation"] = angle

            def point(pair):
                u, v = family.oracle.dt.turn(*pair, angle)
                return [u + h["at"][0], v + h["at"][1]]

            for pin in h["pins"]:
                idx = int(pin["id"].split(".")[1]) - 1
                pin.update(at=point(c["pads_um"][idx][:2]), post_um=point(posts[idx]))
            smt.nominal(h, p)
    family.family_contract(revised)
    process_no_leads = deepcopy(process)
    process_no_leads["drill_table"] = [
        t for t in process["drill_table"] if not t.get("component_terminal")
    ]
    case = {"design": revised, "assembly": assembly, "cam/process": process_no_leads}
    result = fit.inspect(case, base)
    smt.need(
        result["status"] == "NOT_APPLICABLE"
        and result["smt_header_pins"] == historical["plated_header_pins"]
        and result["plated_header_pins"] == 0,
        "E_WRONG_DOMAIN",
    )
    isolated = deepcopy(revised)
    nc_count = 0
    for p in isolated["board"]["parts"]:
        if (
            p["id"] in refs
            and len(p["bind"]) == 4
            and p["bind"].get("1") == "VCC"
            and p["bind"].get("2") == "GND"
        ):
            key = p["id"] + ".1"
            p["bind"].pop("1")
            p["package"]["sites"][0][2] = "unused"
            isolated["schematic"]["nets"]["VCC"].remove(key)
            isolated["schematic"]["nc"].append(key)
            nc_count += 1
    smt.need(nc_count > 0, "E_NC_NOT_EXERCIZED")
    family.family_contract(isolated)
    rejected = []

    def reject(name, code, call):
        try:
            call()
        except ValueError as exc:
            smt.need(str(exc).startswith(code), "E_UNEXPECTED_" + str(exc))
            rejected.append(name)
        else:
            raise ValueError("E_ACCEPTED_" + name)

    reject(
        "old_pth_map",
        "E_HEADER_MAP",
        lambda: fit.inspect(dict(case, **{"cam/process": process}), base),
    )
    first = next(iter(parts))
    for name, code, edit in [
        (
            "reassigned_mate",
            "E_POST",
            lambda h, p: h["pins"][0].update(post_um=h["pins"][0]["at"]),
        ),
        ("missing_post", "E_POST", lambda h, p: h["pins"][1].pop("post_um")),
        ("reflected_pin", "E_SITE", lambda h, p: p["package"]["sites"][0][3].reverse()),
        (
            "through_lead",
            "E_LAND",
            lambda h, p: p["package"]["lands"]["1"].update(pth_um=[1060, 1020, 20]),
        ),
        (
            "deleted_paste",
            "E_LAND",
            lambda h, p: p["package"]["lands"]["1"].update(paste_offsets=[]),
        ),
        ("lost_nc", "E_SMT_TERMINAL", lambda h, p: h["pins"][0].update(net="wrong")),
        (
            "lost_identifier",
            "E_HEADER_LABEL",
            lambda h, p: h["pins"][0].update(id=h["id"] + ".99"),
        ),
        (
            "substituted_drawing",
            "E_SMT_ORIGIN",
            lambda h, p: p["package"]["source"].update(ref="unknown"),
        ),
        (
            "undersized_body",
            "E_ENVELOPE",
            lambda h, p: p["package"].update(height=9930),
        ),
        (
            "undersized_mask",
            "E_MASK_EXPANSION",
            lambda h, p: p["package"]["lands"]["1"].update(mask=[1000, 3150]),
        ),
    ]:
        h, p = deepcopy((refs[first], parts[first]))
        edit(h, p)
        reject(name, code, lambda: smt.nominal(h, p))

    src = read(package / "source.json")
    proof = {
        "changes": [],
        "ratings": {},
        "mating": {},
        "sources": book["interfaces"]["sources"],
        "ok": True,
        "stage": "headers_unrouted",
    }
    src["header_design"] = proof
    src["changes"] = []
    for ref, p in parts.items():
        original_mpn = original["schematic"]["bom"][ref]
        record = {"id": ref, "old": original_mpn, "new": p["mpn"]}
        proof["changes"].append(record)
        src["changes"].append(record)
        row = book["parts"][p["mpn"]]
        proof["ratings"][ref] = {k: row[k] for k in ("source", "limits", "parameters")}
        proof["ratings"][ref]["mpn"] = p["mpn"]
        records = []
        pins = {t["id"]: t for t in refs[ref]["pins"]}
        for site in p["package"]["sites"]:
            pin = pins[ref + "." + site[0]]
            records.append(
                dict(
                    pin=site[0],
                    name=site[1],
                    role=site[2],
                    net=pin["net"] or None,
                    post_um=pin["post_um"],
                    pad_um=pin["at"],
                )
            )
        proof["mating"][ref] = records
    smt.trace(src, parts.values())
    for name, code, fn in [
        (
            "stale_tail",
            "E_SMT_STALE",
            lambda x: x["header_design"]["mating"][first][0].update(pad_um=[0, 0]),
        ),
        (
            "detached_alias",
            "E_SMT_ALIAS",
            lambda x: x["terminal_map"].pop(first + ".P1"),
        ),
        ("missing_bom_move", "E_SMT_CHANGES", lambda x: x["changes"].pop()),
        (
            "wrong_mate",
            "E_SMT_MATE",
            lambda x: x["header_design"]["ratings"][first]["parameters"].update(
                mate_candidate="unverified"
            ),
        ),
    ]:
        bad = deepcopy(src)
        fn(bad)
        reject(name, code, lambda: smt.trace(bad, parts.values()))
    protected = deepcopy(isolated)
    q = protected["schematic"]
    debug = next(
        k
        for k in q["bom"]
        if q["bom"][k] in smt.MATCH and k + ".3" in q["nets"]["DEBUG_SWDIO"]
    )
    q["nets"]["VCC"].remove(debug + ".1")
    q["nc"].append(debug + ".1")
    reject("lost_swd_vref", "E_F072_NETWORK", lambda: family.family_contract(protected))
    return {
        "scope": "Synthetic projection of existing PTH reference, no route, placement or artwork verdict.",
        "source_revision": receipt["revision"],
        "library_sha256": digest,
        "headers": len(parts),
        "contacts": result["smt_header_pins"],
        "rotations": 4,
        "synthetic_isolated_ports": nc_count,
        "rejected": rejected,
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for key in ("package", "library", "out"):
        ap.add_argument("--" + key, type=Path, required=True)
    args = ap.parse_args()
    report = verify(args.package, args.library)
    with args.out.open("x", encoding="utf8") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")
    print(len(report["rejected"]), report["scope"])
