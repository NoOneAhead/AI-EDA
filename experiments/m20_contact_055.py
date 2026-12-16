"""Electrical review of vertical Harwin M20-876 gold SMT headers.

Nominal contact calculations do not qualify the assembled cable, solder tails,
simultaneous derating, plug alignment or temperature rise.
"""

from math import fsum, isfinite

DRAWING = "https://content.harwin.com/asset/58514218-c0a5-4d91-b39d-5a41b3e99943/DRG-00406-Technical-Drawing-Datasheet-M20-876-pdf.pdf"
SPEC = "https://content.harwin.com/asset/92486137-0a45-4017-9b78-1edaa8709008/C001-C001XX-Component-Specification-M20-Series-2-54mm-pitch-PCB-connectors.pdf"
PARTS = {"M20-8760242": 4, "M20-8760342": 6}
RATINGS = dict(
    ta_c=[-40, 105],
    per_contact_a_max=3,
    rated_vdc=250,
    rated_vac=250,
    initial_mohm_max=20,
    conditioned_mohm_max=30,
    insulation_mohm_min=500,
    simultaneous_current_verified=False,
    verified_array_current_a=None,
    verified_temperature_rise_k=None,
)


def need(ok, reason):
    if not ok:
        raise ValueError("E_M20_" + reason)


def limits(mpn):
    need(mpn in PARTS, "MPN")
    mate = mpn.replace("-876", "-787")
    return dict(
        **RATINGS,
        drawing_sha256="aa2517cc5200de31f864be6a10f34f0ee20f24d19581c6a4157a6b964b2390ae",
        spec_sha256="886a13d7e7e8d0b1546a685b321fdaeeca5a596eafe4769e2911d8af88fab403",
        spec=SPEC,
        locator="M20-876XXXX issue 22 electrical. C00120 issue 20 p.2 sections 2.2-2.3.",
        mate_candidate=mate,
        mate_page="https://www.harwin.com/products/" + mate,
        insulation_drawing_mohm_min=500,
        insulation_series_other_mohm_min=1000,
        insulation_conflict=True,
        insulation_basis="lower_of_drawing_and_other",
        requires="Qualify the actual mating part, simultaneous loads and derating, contact temperature and return paths.",
    )


def per_case(vin_a, ext_a, resistance_mohm):
    need(
        type(resistance_mohm) in (int, float)
        and isfinite(resistance_mohm)
        and resistance_mohm > 0,
        "NONPOSITIVE_OR_INVALID_RESISTANCE",
    )
    need(
        all(type(x) in (float, int) and isfinite(x) and x >= 0 for x in (vin_a, ext_a))
        and max(vin_a, ext_a) <= RATINGS["per_contact_a_max"],
        "SINGLE_CONTACT",
    )
    # One mated connection per conductor. The input and output returns are
    # distinct in these samples. The relaxed envelope takes both magnitudes.
    r = resistance_mohm
    combined = vin_a + ext_a
    return dict(
        input_pair_mv=2 * r * vin_a,
        external_pair_mv=2 * r * ext_a,
        pair_heat_sum_mw=2 * r * (vin_a**2 + ext_a**2),
        return_sum_a=combined,
        relaxed_external_pair_mv=r * (ext_a + combined),
        relaxed_input_pair_mv=r * (vin_a + combined),
        scope="No extra return currents or externally imposed ground differences.",
    )


def power_contact(cases, ref):
    vin, ret, out, back = [f"{ref}.{k}" for k in range(1, 5)]
    contacts = {vin, ret, out, back}
    entries = {}
    named = ["id" in item for item in cases]
    need(all(named) or not any(named), "MIXED_IDS")
    for i, row in enumerate(cases):
        # design.json keeps conditions in the original order without source IDs.
        case = row.get("id", f"physical.cases[{i}]")
        source = []
        sink = []
        for load in row["conditions"]["loads"]:
            feeds = load["source"] == [vin, ret]
            draws = load["sink"] == [out, back]
            need(
                not (feeds and draws)
                and (feeds or not contacts.intersection(load["source"]))
                and (draws or not contacts.intersection(load["sink"])),
                "CONTACT_REMAP",
            )
            if feeds:
                source.append(load["amps"])
            elif draws:
                sink.append(load["amps"])
        need(
            isinstance(case, str)
            and case
            and case not in entries
            and source
            and len(sink) == 1
            and sink[0] == 0.08
            and all(type(a) in (float, int) and isfinite(a) and a >= 0 for a in source),
            "SAMPLE",
        )
        entries[case] = (fsum(source), sink[0])
    need(entries, "NO_CASES")
    worst = max(entries, key=entries.get)
    vin_a, ext_a = entries[worst]
    return dict(
        sample_count=len(entries),
        sample=worst,
        vin_a=vin_a,
        external_a=ext_a,
        initial=per_case(vin_a, ext_a, 20),
        conditioned=per_case(vin_a, ext_a, 30),
        scope="Recorded power pairs only. Does not establish actual demand, all-contact rating or thermal rise.",
    )


def check_header(d, p, actual, maximum):
    ref, mpn = p["id"], p["mpn"]
    result = limits(mpn)
    package = p["package"]
    n = PARTS[mpn]
    need(
        package["source"]["ref"] == DRAWING
        and package["kind"] == f"M20SMT2x{n // 2}"
        and len(package["sites"]) == n
        and len(package["lands"]) == n
        and 0 < maximum < result["rated_vdc"],
        "PART",
    )
    for i, row in enumerate(package["sites"], 1):
        ordinal, name, role, _, land = row
        label = f"{ref}.{i}"
        net = actual[label]
        need(
            ordinal == str(i)
            and name == f"P{i}"
            and not package["lands"][land].get("pth_um")
            and p["bind"].get(ordinal) == net
            and ((net is None) == (role == "unused"))
            and (net is not None or ordinal not in p["bind"]),
            "PIN",
        )
    result["applied_supply_max_v"] = maximum
    if "VIN" in p["bind"].values():
        need(
            n == 4
            and p["bind"]
            == dict(
                zip(("1", "2", "3", "4"), ("VIN", "GND", "VEXT", "GND"), strict=True)
            ),
            "PORT",
        )
        result["contact_screen"] = power_contact(d["physical"]["cases"], ref)
    return result
