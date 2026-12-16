"""Independent, offline exact-delta verifier for a preset-link topology branch."""

from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
import json


def need(cond, tag):
    if not cond:
        raise ValueError(tag)


def encode(v):
    return json.dumps(
        v, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def one(values):
    result = list(values)
    need(len(result) == 1, "ambiguous terminal")
    return result[0]


def projection(board):
    keys = {}
    nc = []
    bom = {}
    nets = defaultdict(list)
    for part in board["parts"]:
        ref = part["id"]
        need(ref not in bom, "duplicate part")
        bom[ref] = part["mpn"]
        sites = part["package"]["sites"]
        ids = {key for key, *_ in sites}
        need(len(sites) == len(ids) and set(part["bind"]) <= ids, "unknown pin")
        for key, name, role, *_ in sites:
            term = f"{ref}.{key}"
            for x in (key, name):
                alias = f"{ref}.{x}"
                need(keys.setdefault(alias, term) == term, "pin alias")
            if key in part["bind"]:
                need(
                    role not in ("unused", "nc", "missing", "reserved", "dnu"),
                    "bound NC",
                )
                nets[part["bind"][key]].append(term)
            else:
                need(
                    role in ("unused", "nc", "missing", "reserved", "dnu"),
                    "floating signal",
                )
                nc.append(term)
    need(all(len(a) > 1 for a in nets.values()), "singleton")
    paths = board["rules"]["power"]["paths"]
    need(len({p["net"] for p in paths}) == len(paths), "rail count")
    for path in paths:
        need(sorted(path["terminals"]) == sorted(nets[path["net"]]), "power projection")
    return dict(bom=bom, nets=dict(nets), nc=sorted(nc)), keys


def source(s):
    b = s["board"]
    sc, aliases = projection(b)
    need(
        s["terminal_map"] == aliases
        and sc["bom"] == s["schematic"]["bom"]
        and sc["nc"] == sorted(s["schematic"]["nc"])
        and {k: sorted(v) for k, v in sc["nets"].items()}
        == {k: sorted(v) for k, v in s["schematic"]["nets"].items()},
        "original projection",
    )
    need(
        s["key"] == s["timing"]["candidate_key"]
        and s["timing"]["routes_sha256"] == sha256(encode(s["routes"])).hexdigest(),
        "original route identity",
    )
    marks = {x["net"]: x["probe"] for x in s["routes"] if x["probe"] is not None}
    need(
        set(marks) == set(b["probes"]) == {v["net"] for v in s["contacts"]}
        and len(marks) == len(s["contacts"])
        and all(
            x["contact"] == "probe" and marks[x["net"]] == [x["at"], x["layer"]]
            for x in s["contacts"]
        ),
        "probe contacts",
    )
    need(not b["locked"], "frozen route")
    parts = {v["id"]: v for v in b["parts"]}
    h = s["headers"]["debug"]["id"]
    terms = {pin: n for n, pins in sc["nets"].items() for pin in pins}
    triggers = {}
    mcu = s["mux"]["controller"]
    for role in ("NRST", "BOOT0"):
        net = terms[aliases[mcu + "." + role]]
        leg = one(x for x in s["supply_audit"]["contacts"]["legs"] if x["net"] == net)
        sw = parts[leg["switch"]]
        series = parts[leg["series"]]
        cfg = s["supply_audit"]["contacts"]["conditions"]
        need(
            sw["mpn"] == cfg["mpn"]
            and series["mpn"] == cfg["series"]
            and set(series["bind"].values()) == {net, leg["leg"]}
            and len(sc["nets"][leg["leg"]]) == 2,
            "control network",
        )
        for key, part in [
            ("common", sw),
            ("contact", sw),
            ("rail_pin", parts[leg["bias"]]),
        ]:
            need(aliases[leg[key]].startswith(part["id"] + "."), "contact identity")
        need(terms[aliases[leg["contact"]]] == leg["leg"], "contact node")
        triggers[role] = leg
    rst, boot = triggers["NRST"], triggers["BOOT0"]
    ground, rail = (terms[aliases[leg["common"]]] for leg in (rst, boot))
    need(
        ground == b["ground"]
        and rail != ground
        and ground in marks
        and rail in marks
        and terms[aliases[rst["rail_pin"]]] == rail
        and terms[aliases[boot["rail_pin"]]] == ground,
        "polarity",
    )
    linked = parts[h]["bind"]
    reset = one(pin for pin, n in linked.items() if n == rst["net"])
    need(
        rail in linked.values()
        and ground in linked.values()
        and len(set(linked.values())) == len(linked),
        "debug rail",
    )
    unused = set()
    for pin, _, role, *_ in parts[h]["package"]["sites"]:
        if pin not in linked:
            end = one(t for t in s["header_design"]["mating"][h] if t["pin"] == pin)
            need(
                end["net"] is None
                and role == end["role"] == "unused"
                and h + "." + pin in sc["nc"],
                "unconfirmed spare",
            )
            unused.add(h + "." + pin)
    return h, rst, boot, reset, unused


def check(s, candidates):
    h, rst, boot, reset, unused = source(s)
    required = {(pin, flag) for pin in unused for flag in (True, False)}
    result = []
    for item in candidates:
        a = item["limited"]
        exposed = item["exposed"]
        need(
            type(a) is bool
            and (exposed, a) in required
            and item["reset"] == h + "." + reset,
            "terminal assignment",
        )
        required.remove((exposed, a))
        pin = exposed[len(h) + 1 :]
        drop = {rst["switch"], boot["switch"]}
        if not a:
            drop.add(rst["series"])
        need(
            sorted(drop) == item["drop"]
            and not (set(s["board"]["rules"]["fixed"]) & (drop | {h})),
            "drop set",
        )
        # Reconstruct the exact original from the claimed result: restore the
        # two header sites and put removed parts back at their original indices.
        rebuilt = deepcopy(item["board"])
        retained = [v for v in s["board"]["parts"] if v["id"] not in drop]
        need(
            [v["id"] for v in retained] == [v["id"] for v in rebuilt["parts"]],
            "part order",
        )
        sc, _ = projection(rebuilt)
        need(encode(sc) == encode(item["schematic"]), "candidate schematic")
        header = one(x for x in rebuilt["parts"] if x["id"] == h)
        need(
            header["bind"].pop(pin) == boot["leg"]
            and header["bind"][reset] == (rst["leg"] if a else rst["net"]),
            "polarity",
        )
        header["bind"][reset] = rst["net"]
        site = one(x for x in header["package"]["sites"] if x[0] == pin)
        need(site[2] == "passive", "connector role")
        site[2] = "unused"
        retained = iter(rebuilt["parts"])
        rebuilt["parts"] = [
            x if x["id"] in drop else next(retained) for x in s["board"]["parts"]
        ]
        for path, before in zip(
            rebuilt["rules"]["power"]["paths"],
            s["board"]["rules"]["power"]["paths"],
            strict=True,
        ):
            need(
                path["terminals"]
                == [t for t in before["terminals"] if t.rsplit(".", 1)[0] not in drop],
                "power order",
            )
            path["terminals"] = before["terminals"]
        need(encode(rebuilt) == encode(s["board"]), "nonlocal edit")
        result.append(
            dict(
                limited=a,
                parts=len(sc["bom"]),
                nets=len(sc["nets"]),
                exposed=exposed,
                reset=item["reset"],
                board_sha256=sha256(encode(item["board"])).hexdigest(),
            )
        )
    need(not required and result, "missing candidates")
    return result


def controls(s, candidates):
    def wrong(name, bad, branches):
        try:
            check(bad, branches)
        except ValueError:
            return name
        raise AssertionError(name)

    failures = []
    for tag in (
        "missing rail terminal",
        "hidden role",
        "changed bias",
        "missing probe",
        "unrequested part motion",
        "stale branch",
        "locked net",
        "forged NC",
    ):
        src = deepcopy(s)
        rows = deepcopy(candidates)
        h, reset, boot, _, _ = source(s)
        if tag == "missing rail terminal":
            rows[0]["board"]["rules"]["power"]["paths"][0]["terminals"].pop()
        elif tag == "hidden role":
            one(
                x
                for x in src["header_design"]["mating"][h]
                if x["net"] is None and h + "." + x["pin"] == rows[0]["exposed"]
            )["role"] = "invalid"
        elif tag == "changed bias":
            src["supply_audit"]["contacts"]["legs"][0]["rail_pin"] = boot["contact"]
        elif tag == "missing probe":
            src["contacts"].pop()
        elif tag == "unrequested part motion":
            rows[0]["board"]["parts"][0]["at"][0] += 1
        elif tag == "stale branch":
            rows[0]["limited"] = not rows[0]["limited"]
        elif tag == "locked net":
            src["board"]["locked"].append(reset["net"])
        else:
            src["schematic"]["nc"].append(rows[0]["reset"])
        failures.append(wrong(tag, src, rows))
    return failures
