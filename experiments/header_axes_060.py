"""M20-876 board end, catalogue and demand witnesses. No mating assumptions."""

import argparse
from copy import deepcopy
from fractions import Fraction as F
import json
from pathlib import Path
import re

from clock_feedback_053 import read, sha
import application_058 as app
import m20_interface_056 as mate

# Independently transcribed from the cited original drawing, the series
# specification and the two exact order-code pages. Compare the full records,
# including the stated limitations (no array or temperature-rise qualification).
LIMITS = dict(
    rated_vdc=250,
    rated_vac=250,
    ta_c=[-40, 105],
    per_contact_a_max=3,
    initial_mohm_max=20,
    conditioned_mohm_max=30,
    contact_durability_operations=300,
    coplanarity_max_um=100,
    insulation_basis="lower_of_drawing_and_other",
    insulation_conflict=True,
    insulation_drawing_mohm_min=500,
    insulation_series_other_mohm_min=1000,
    insulation_mohm_min=500,
    soldering_heat_c=260,
    soldering_heat_max_s=10,
    simultaneous_current_verified=False,
    verified_array_current_a=None,
    verified_temperature_rise_k=None,
)
ORDERS = {"M20-8760242": 4, "M20-8760342": 6}
DOCS = {"drawing": "876.pdf", "spec": "C00120.pdf"}


def need(ok, msg):
    if not ok:
        raise ValueError("E_HEADER_" + msg)


def same(x, y):
    return json.dumps(x, sort_keys=True, allow_nan=False) == json.dumps(
        y, sort_keys=True, allow_nan=False
    )


def sources(raw):
    verified = mate.references(raw)
    extra = {}
    if raw is not None:
        for order, n in ORDERS.items():
            page = (Path(raw) / (order + ".html")).read_text("utf8")
            (payload,) = re.findall(
                r'<script id="__NEXT_DATA__" type="application/json">(.+?)</script>',
                page,
                re.S,
            )
            product = json.loads(payload)["props"]["pageProps"]["product"]
            detail = product["technicalDetails"]
            material = detail["materials"]["values"]
            desc = detail["productCharacteristics"]["values"]
            need(
                material["contactBaseMaterial"]["value"] == "Brass"
                and material["terminationFinish"]["value"] == "100% Tin over Nickel"
                and material["housingMaterial"]["value"] == "Polyamide (Nylon) 6T"
                and material["flammabilityRating"]["value"] == "UL94V-0"
                and desc["solderingData"]["value"]
                == "Max Solder Temperature: 260°C for 10 seconds"
                and desc["totalNoOfContacts"]["value"] == n,
                "ORDER",
            )
            extra[order] = sorted(e["value"] for e in product["related"]["matings"])
    return dict(
        evidence=verified,
        additional_listed_options=extra if raw is not None else None,
        reviewed_locator=[
            "M20-876 issue 22 sheet 2. Order suffix 42, voltage rating AC/DC, temperature, materials, insulation and two-to-twelve position coplanarity.",
            "C00120 issue 20 pp.2-3 sections 2.2-2.5. Per contact, conditioned resistance, gold durability, SMT heat.",
        ],
        interpretation=[
            "https://www.harwin.com/blog/power-and-voltage-ratings-for-connectors",
            "https://www.harwin.com/blog/derating-curves-power-ratings-maximum-current-ratings",
        ],
        limits=LIMITS,
    )


def check_section(part, card, source):
    order = part["mpn"]
    need(order in ORDERS and card["mpn"] == order, "ORDER")
    n = ORDERS[order]
    for key, name in DOCS.items():
        url, digest = mate.DOCUMENTS[name]
        need(source[key]["url"] == url and source[key]["sha256"] == digest, "DOCUMENT")
    need(
        card["source"] == source["drawing"]["url"] == part["package"]["source"]["ref"],
        "DRAWING",
    )
    need(same(card["limits"], LIMITS), "LIMITS")
    param = card["parameters"]
    fields = dict(
        type="connector",
        positions_per_row=n // 2,
        rows=2,
        mount="SMT",
        orientation="vertical",
        holes=False,
        keyed=False,
        pin1="upper_left_board_convention",
        mating_pitch_um=2540,
        mating_row_pitch_um=2540,
        land_row_pitch_um=5050,
        contact="brass",
        housing="PA6T UL94V-0 black",
        packaging="bag",
        finish="selective gold on contacts, tin on tails over nickel",
        source_page=mate.URL + order,
        nominal_size_um=[2540 * (n // 2), 7200, 9930],
        mating_post_centers_um=[mate.slot(n, i) for i in range(n)],
    )
    need(all(same(param.get(k), v) for k, v in fields.items()), "PHYSICAL")
    sites = part["package"]["sites"]
    need(len(sites) == n and len(part["package"]["lands"]) == n, "COUNT")
    for i, (pin, name, _, xy, land) in enumerate(sites):
        expected = [
            fields["mating_post_centers_um"][i][0],
            2525 if i % 2 == 0 else -2525,
        ]
        lp = part["package"]["lands"][land]
        need(
            pin == str(i + 1)
            and name == "P" + pin
            and same(xy, expected)
            and same(lp["size"], [1000, 3150])
            and lp["rect"] is True
            and not lp.get("pth_um"),
            "LAND",
        )
    return n


def margins(req, output_pin):
    # Independent axes. The common 30 K, if met at the header, is already
    # counted. Exceeding the design allowance alone is not a measured failure.
    lo, hi = req["ambient_c"]
    allowance = req["max_rise_c"]
    need(
        all(type(v) in (int, float) for v in (lo, hi, allowance))
        and lo <= hi
        and allowance >= 0,
        "ENV",
    )
    data = dict(
        ambient_low_k=lo - LIMITS["ta_c"][0], ambient_high_k=LIMITS["ta_c"][1] - hi
    )
    extra = LIMITS["ta_c"][1] - hi - allowance
    if output_pin:
        # Input and external output are two specified differential pairs.
        # No common-ground offset or additional signal level is assumed.
        for k in ("input", "output"):
            a, b = req[k + "_v"]
            need(0 < a <= b, "VOLTAGE")
            data[k + "_to_own_return_v"] = float(F(LIMITS["rated_vdc"]) - F(str(b)))
        load = F(str(req["external_a"]))
        need(load > 0, "LOAD")
        data["specified_external_contact_ma"] = float(
            (LIMITS["per_contact_a_max"] - load) * 1000
        )
    return dict(
        status="FAIL" if min(data.values()) < 0 else "PASS",
        independent_margins=data,
        compliant_local_rise_headroom_k=extra,
        temperature_envelope_contained=extra >= 0
        and min(data["ambient_low_k"], data["ambient_high_k"]) >= 0,
    )


def evaluate(job, req):
    d = job["source"]
    required = mate.bounds(job)
    need(same(req, required), "REQUIREMENT")
    plan = mate.expected_job(job)
    state = d["header_design"]
    need(set(state["ratings"]) == set(plan) == set(state["mating"]), "SCOPE")
    parts = mate.by_id(d["board"]["parts"])
    summary = {}
    binds = d["schematic"]["nets"]
    contacts = d["supply_audit"]["demand"]["rails"]["VEXT"]["branches"]
    seen = []
    for ref in sorted(plan):
        part = parts[ref]
        card = state["ratings"][ref]
        count = check_section(part, card, state["sources"])
        roles = {p["plug_pin"]: p["remote_role"] for p in plan[ref]["pins"]}
        pins = {}
        for i in range(1, count + 1):
            key = f"{ref}.{i}"
            net = part["bind"].get(str(i))
            need(
                set(k for k, labels in binds.items() if key in labels)
                == ({net} if net else set())
                and (key in d["schematic"]["nc"]) == (net is None),
                "NET",
            )
            pins[key] = dict(net=net, external_role=roles[key])
        feed = [k for k, v in pins.items() if v["net"] == "VEXT"]
        if feed:
            need(
                len(feed) == 1
                and {v["net"] for v in pins.values()} == {"VIN", "VEXT", "GND"},
                "FEED",
            )
            output = feed[0]
            need(
                contacts[output]["scope"] == "external_request"
                and contacts[output]["mpn"] == part["mpn"]
                and F(str(contacts[output]["max_ma"]))
                == 1000 * F(str(req["external_a"])),
                "DUTY",
            )
            seen.extend(feed)
        summary[ref] = dict(
            order=part["mpn"],
            pins=pins,
            pitch_and_reference_checked=True,
            board_end=margins(req, bool(feed)),
        )
    need(len(seen) == 1, "EXTERNAL")
    return summary


def controls(job, req):
    ref = next(
        k
        for k, v in job["source"]["header_design"]["ratings"].items()
        if v["mpn"] in ORDERS
    )
    failures = {}

    def reject(name, change, code):
        copy = deepcopy(job)
        state = copy["source"]["header_design"]
        part = mate.by_id(copy["source"]["board"]["parts"])[ref]
        change(state["ratings"][ref], part, state)
        try:
            # A changed land also invalidates the enclosing board identity.
            # Exercise the drawing comparison directly for this unit case.
            if code == "LAND":
                check_section(part, state["ratings"][ref], state["sources"])
            else:
                evaluate(copy, req)
        except ValueError as e:
            need(str(e) == "E_HEADER_" + code, name + str(e))
            failures[name] = str(e)
        else:
            raise AssertionError(name)

    for k, v in dict(
        rated_vdc=600,
        rated_vac=500,
        ta_c=[-40, 125],
        per_contact_a_max=4,
        initial_mohm_max=10,
        conditioned_mohm_max=20,
        contact_durability_operations=500,
        coplanarity_max_um=200,
        soldering_heat_c=285,
        insulation_conflict=False,
        insulation_mohm_min=1000,
        simultaneous_current_verified=True,
        verified_array_current_a=3,
        verified_temperature_rise_k=30,
    ).items():
        reject(k, lambda card, part, state: card["limits"].update({k: v}), "LIMITS")
    for k, v in dict(
        keyed=True,
        packaging="tube",
        mount="THT",
        land_row_pitch_um=2540,
        finish="tin",
        contact="copper",
    ).items():
        reject(
            k, lambda card, part, state: card["parameters"].update({k: v}), "PHYSICAL"
        )
    reject(
        "wrong_land",
        lambda card, part, state: part["package"]["lands"]["1"].update(
            size=[1000, 3100]
        ),
        "LAND",
    )
    reject(
        "document",
        lambda card, part, state: state["sources"]["spec"].update(sha256="a" * 64),
        "DOCUMENT",
    )
    edge = margins(dict(req, external_a=3), True)
    need(
        edge["status"] == "PASS"
        and margins(dict(req, external_a=3.00001), True)["status"] == "FAIL",
        "CURRENT_EDGE",
    )
    need(
        margins(dict(req, ambient_c=[0, 106]), False)["status"] == "FAIL",
        "TEMPERATURE_EDGE",
    )
    x = margins(dict(req, ambient_c=[0, 80]), False)
    need(
        x["status"] == "PASS" and not x["temperature_envelope_contained"], "RISE_SCOPE"
    )
    return dict(rejected=failures, edge_cases=4)


def review(package, receipt_sha256, erc_file, erc_sha256, *, raw=None, mutate=True):
    need(
        sha(package / "receipt.json") == receipt_sha256 and sha(erc_file) == erc_sha256,
        "BINDING",
    )
    job = mate.read_job(package)
    req = mate.bounds(job)
    index = sources(raw)
    covered = evaluate(job, req)
    erc = read(erc_file)
    need(
        erc["receipt"] == receipt_sha256
        and erc["key"] == job["identity"]["board"]
        and erc["revision"] == job["identity"]["revision"],
        "ERC",
    )
    assembled = app.audit(package, erc["m02"], job["receipt"]["execution"]["common"])
    need(assembled["binding"]["receipt"] == receipt_sha256, "APPLICATION")
    for ref, row in covered.items():
        qualified = assembled["components"][ref]
        need(
            qualified["mpn"] == row["order"]
            and {ref + "." + k: v for k, v in qualified["pins"].items()}
            == {k: x["net"] for k, x in row["pins"].items()},
            "PINMAP",
        )
        row["installed_joint_rating"] = dict(
            status=qualified["status"],
            source=qualified["review_sha256"],
            requires=qualified["requires"],
            failed=qualified["violations"],
        )
    check = controls(job, req) if mutate else None
    need(same(req, mate.bounds(job)), "ISOLATION")
    return dict(
        schema="HeaderCatalogueAxes/1",
        identity=job["identity"],
        erc_sha256=erc_sha256,
        requirement=req,
        manufacturer=index,
        headers=covered,
        controls=check,
        methods={
            Path(x).name: sha(Path(x)) for x in (__file__, mate.__file__, app.__file__)
        },
        scope=[
            "Board-end order codes, geometry, manufacturer ratings and individually specified input/output pairs only.",
            "250 V is the plug voltage rating. No working voltage of a mated or cabled product is inferred from any proof voltage.",
            "The 3 A per-contact ceiling is not a simultaneous hot-load curve. Specified load comparison is not a bound for adjacent returns, inrush or external drivers.",
            "Temperature envelope containment is conditional on the design meeting its own single local temperature-rise limit.",
            "Assembly qualification requires the separate trusted application envelope. No mating assumption grants a pass.",
        ],
        production=None,
        measured=None,
        certification=None,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--package", required=True, type=Path)
    cli.add_argument("--receipt-sha256", required=True)
    cli.add_argument("--erc", required=True, type=Path)
    cli.add_argument("--erc-sha256", required=True)
    cli.add_argument("--raw", type=Path)
    cli.add_argument("--out", required=True, type=Path)
    arg = cli.parse_args()
    evidence = review(
        arg.package, arg.receipt_sha256, arg.erc, arg.erc_sha256, raw=arg.raw
    )
    text = json.dumps(
        evidence, allow_nan=False, ensure_ascii=False, sort_keys=True, indent=2
    )
    need(json.loads(text) == evidence, "ROUNDTRIP")
    with arg.out.open("x", encoding="utf8") as f:
        f.write(text)
    print(
        [
            (r, x["board_end"]["status"], x["installed_joint_rating"]["status"])
            for r, x in evidence["headers"].items()
        ]
    )
    print(len(evidence["controls"]["rejected"]), evidence["controls"]["edge_cases"])
