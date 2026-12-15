"""Validate signal-only headers from all actual contacts and the change trace."""

from collections import Counter


def need(condition, message):
    if not condition:
        raise ValueError("E_HEADER_" + message)


def signal_only(src):
    p = src["supply_audit"]
    split = p.get("split") or {}
    flags = split.get("signal_only")
    edits = [r for r in src["changes"] if r.get("purpose") == "signal_only_header"]
    if flags is None:
        need(
            not edits
            and all(
                src["headers"][slot["interface"]]["pins"][0] == "VCC"
                and slot["header"] + ".1" in src["schematic"]["nets"]["VCC"]
                for slot in src["mux"]["selected"]
            ),
            "NO_MARKER",
        )
        return set()
    need(
        isinstance(flags, list)
        and flags
        and flags == sorted(set(flags))
        and len(edits) == len(flags),
        "EDITS",
    )
    q = src["schematic"]
    nets = q["nets"]
    links = {pad: key for key, pads in nets.items() for pad in pads}
    parts = {r["id"]: r for r in src["board"]["parts"]}
    need(
        len(links) == sum(map(len, nets.values()))
        and len(parts) == len(src["board"]["parts"]),
        "UNIQUE",
    )
    supply = src["headers"]["supply"]
    h = supply["id"]
    need(
        supply["pins"] == ["VIN", "GND", "VEXT", "GND"]
        and split["port"] == [h + ".3", h + ".4"]
        and all(links[h + "." + str(i)] == n for i, n in enumerate(supply["pins"], 1)),
        "DEDICATED_SUPPLY",
    )
    eligible = set()
    expected = []
    marker = []
    retained = set()
    headers = set()
    for slot in src["mux"]["selected"]:
        name = slot["interface"]
        item = src["headers"][name]
        ident = item["id"]
        need(ident == slot["header"] and ident not in headers and ident != h, "OWNER")
        headers.add(ident)
        body = parts[ident]
        assign = slot["assignments"]
        pins = item["pins"]
        need(len(pins) >= 2 and pins[0] in ("VCC", "") and pins[1] == "GND", "ORDER")
        # The circuit keeps the native electrical role even when a physical
        # site is unconnected. Bidirectional signals use passive package sites.
        counterpart = {
            "input": "output",
            "output": "input",
            "open_drain": "signal",
            "io": "signal",
        }
        data = {a["header_pin"]: counterpart.get(a["role"]) for a in assign.values()}
        need(
            len(data) == len(assign)
            and all(3 <= k <= len(pins) and data[k] for k in data),
            "PEER",
        )
        for site in body["package"]["sites"]:
            j = int(site[0])
            pad = ident + "." + str(j)
            native = data.get(j, "passive")
            physical = "passive" if native == "signal" else native
            if j > len(pins) or not pins[j - 1]:
                need(
                    pad not in links
                    and site[0] not in body["bind"]
                    and q["nc"].count(pad) == 1,
                    "NC",
                )
                physical = "unused"
            need(src["roles"].get(pad) == native and site[2] == physical, "ROLE")
        for j, network in enumerate(pins, 1):
            label = str(j)
            pad = ident + "." + label
            (site,) = [r for r in body["package"]["sites"] if r[0] == label]
            if network:
                need(
                    links.get(pad) == body["bind"].get(label) == network
                    and pad not in q["nc"]
                    and site[2] not in ("unused", "nc"),
                    "ACTIVE",
                )
            else:
                need(
                    j == 1
                    and pad not in links
                    and label not in body["bind"]
                    and q["nc"].count(pad) == 1
                    and site[2] == "unused"
                    and src["roles"][pad] == "passive",
                    "ISOLATION",
                )
        if pins[0] == "VCC":
            retained.add(ident + ".1")
            continue
        need(
            set(assign) in ({"RX", "TX"}, {"SCL", "SDA"}) and len(pins) == 4, "FUNCTION"
        )
        roles = {
            "RX": "input",
            "TX": "output",
            "SCL": "open_drain",
            "SDA": "open_drain",
        }
        need(
            {a["header_pin"] for a in assign.values()} == {3, 4}
            and all(
                roles[k] == a["role"] and pins[a["header_pin"] - 1] == a["net"]
                for k, a in assign.items()
            ),
            "MUX",
        )
        expected.append((ident, "1", "VCC", "NC", name))
        marker.append(ident + ".1")
        eligible.add(name)
    need(
        flags == sorted(marker)
        and Counter(expected)
        == Counter(
            (r["id"], r["pin"], r["from"], r["to"], r["interface"]) for r in edits
        ),
        "TRACE",
    )
    need(src["headers"]["debug"]["id"] + ".1" in retained, "DEBUG_REFERENCE")
    for key in ("domains", "declared_domains"):
        (reference,) = [r for r in p[key] if r["name"] == "reference"]
        need(sorted(reference["feed"]) == sorted(retained), "REFERENCE")
        for row in p[key]:
            need(
                not (set(row["feed"] + row["returns"] + row["source"]) & set(flags)),
                "LOAD_DOMAIN",
            )
    for cases in (p["cases"], src.get("physical", {}).get("cases", [])):
        for case in cases:
            for load in case["conditions"]["loads"]:
                need(
                    not set(load["source"] + load["sink"]) & set(flags), "DECLARED_LOAD"
                )
    return eligible
