"""Independent intent, material and final-board binding for standalone DC outputs."""

from copy import deepcopy
from pathlib import Path
import json
import re

from common_024 import read, sha
from peer_origin_061 import digest
from schematic_045 import flatten
from usb_parts_032 import rejects, require


def intent(query, policy):
    """Restricted Chinese steady-state contract. Do not skip unmatched clauses."""
    brief, common = query["brief"], query["common"]
    require(
        set(query) <= {"op", "common", "brief", "detail"}
        and query["op"] == "hardware_project"
        and set(brief) == {"op", "text", "size_mm", "layers", "stage"}
        and brief["op"] == "hardware_brief"
        and brief["stage"] == "review"
        and brief["layers"] == 4
        and common["ambient_c"] == policy["ambient_c"]
        and common["max_temperature_rise_c"] == policy["buck"]["max_rise_k"]
        and common["finish"] == "ENIG"
        and common["solder_mask"] == "both",
        "buck input profile",
    )
    n = r"([0-9]+(?:\.[0-9]+)?)"
    expr = (
        rf"{n}至{n}V输入，([一二两])路各自独立的降压开关稳压输出，"
        rf"({n}V{n}A(?:和{n}V{n}A)?)，"
        rf"{n}%至{n}%负载稳态偏差≤{n}%，"
        rf"{n}MHz带宽测算纹波峰峰值≤{n}mV。额定([单双])路同时输出效率≥{n}%。"
    )
    m = re.fullmatch(expr, re.sub(r"\s+", "", brief["text"]))
    require(m, "unrecognized buck brief")
    lo, hi, count, values, *tail = m.groups()
    low, high, acc, bw, ripple, loaded, eff = tail[-7:]
    outputs = [dict(voltage_v=float(v), rated_a=float(a)) for v, a in re.findall(rf"{n}V{n}A", values)]
    require(
        len(outputs) == (1 if count == "一" else 2) == (1 if loaded == "单" else 2),
        "simultaneous branch count",
    )
    return dict(
        policy["buck"],
        op="buck_layout",
        ambient_c=policy["ambient_c"],
        vin_v=[float(lo), float(hi)],
        outputs=outputs,
        load_fraction=[float(low) / 100, float(high) / 100],
        accuracy=float(acc) / 100,
        bandwidth_hz=float(bw) * 1e6,
        ripple_pp_v=float(ripple) / 1000,
        min_efficiency=float(eff) / 100,
        size_mm=list(map(float, brief["size_mm"])),
    )


def contract(query, idx, path):
    expected = intent(query, read(path))
    require(
        idx["books"] == ["buck"]
        and idx["engine"] == expected["op"]
        and idx["policy_digest"] == sha(path)
        and digest(idx["base_spec"])
        == digest(idx["design_spec"])
        == digest(json.loads(json.dumps(expected, sort_keys=True))),
        "buck request, process policy or electrical limits",
    )
    return expected


def history(idx, src, d, review):
    trials, s = src["trials"], src["solution"]
    request = src["request"]
    require(
        trials
        and idx["earlier_attempts"] == trials
        and 1 <= len(trials) == src["attempts"] <= idx["base_spec"]["variants"]
        and src["selected"] == len(trials) - 1
        and all(
            t["index"] == i
            and t["ok"] is (i == len(trials) - 1)
            and re.fullmatch("[0-9a-f]{64}", t["plan_sha256"])
            for i, t in enumerate(trials)
        )
        and trials[-1]["plan_sha256"] == digest(json.loads(json.dumps(request, sort_keys=True)))
        and request["op"] == "arrange"
        and src["ok"] is src["geometry_ok"] is s["ok"] is True
        and src["status"] == "geometry_only"
        and src["open"] == s["open"] == d["open"] == []
        and src["connected"]
        == trials[-1]["connected"]
        == s["connected"]
        == src["nets"]
        == len(d["schematic"]["nets"])
        and src["parts"] == len(d["schematic"]["bom"])
        and src["key"] == d["key"] == d["base_key"]
        and all(s[k] == d[k] for k in ["board", "routes"])
        and s["dft"]["contacts"] == d["contacts"]
        and s["dft"]["fixture"] == d["fixture"]
        and src["dft_missing"] == [],
        "buck search, selected plan or stale access",
    )
    require(
        src["mode"] == "standalone_buck"
        and not src["release"]
        and src["holds"] == ["external_audit_required"]
        and idx["power"] == review["power"] == {"status": "not_supplied"}
        and idx["holds"] == d["holds"] == review["holds"] == ["upstream"]
        and d["status"] == "structure_only"
        and not d["ok"]
        and idx["evidence_gaps"]
        == ["post_layout_regulation", "converter_losses_and_temperature", "external_loads_and_assembly"],
        "unverified electrical release or missing evidence gap",
    )


def symbols(mapping, d, review, pool):
    q = d["schematic"]
    require(
        mapping["board"] == d["key"]
        and mapping["binding"] == review["assembly"]
        and mapping["review"]["routes_sha256"] == digest(d["routes"])
        and mapping["schematic"]["bom"] == q["bom"]
        and flatten(mapping["schematic"]) == flatten(q)
        and set(mapping["parts"]) == set(q["bom"]),
        "buck terminal drawing",
    )
    for ref, m in q["bom"].items():
        p = pool["devices"][m]["parameters"]
        fields = [
            (k, p[key]) for key, k in (("cap_f", "c_f"), ("r_ohm", "r_ohm"), ("l_h", "l_h")) if key in p
        ]
        row = mapping["parts"][ref]
        v = row.get("nominal")
        require(
            row["mpn"] == m
            and (
                not v if not fields else v and v["book"] == "buck" and fields == [(v["field"], v["value"])]
            ),
            ref + " symbol value or part",
        )


def arrangement(path, src, d):
    b = d["board"]
    plan = src["request"]
    x = plan["board"]
    deck = read(path)
    stock = src["laminate"]
    require(
        src["stock_provenance"] == dict(source=deck["source"], scope=deck["scope"], sha256=sha(path))
        and stock in deck["choices"]
        and stock["dielectric_um"] == b["dielectric"]
        and stock["copper_um"] == b["copper"]
        and len(b["copper"]) == 4
        and src["drill_design"]["from_um"] == stock["through_um"]
        and src["drill_design"]["through_um"] == b["through_um"]
        and all(b.get(k) == v for k, v in x.items() if k not in {"rules", "parts"})
        and all(b["rules"].get(k) == v for k, v in x["rules"].items())
        and plan["placement"]["near"] == b["rules"]["near"]
        and b["planes"] == {"2": "GND", "3": "VIN"},
        "altered stock, planes or routing contract",
    )
    by_id = {p["id"]: p for p in b["parts"]}
    require(
        len(x["parts"]) == len(by_id) and {p["id"] for p in x["parts"]} == set(by_id),
        "arrangement inventory",
    )
    for part in deepcopy(x["parts"]):
        for land in part["package"]["lands"].values():
            land.setdefault("smd", False)
            land.setdefault("paste_offsets", None)
        require(
            set(part) == {"id", "mpn", "bind", "package"}
            and all(by_id[part["id"]].get(k) == v for k, v in part.items()),
            "different device in routing request",
        )


def origin(root, idx, src, d, review, mapping, query, *, mutate=False):
    import buck_erc as erc
    from buck_copper import replay, trunks

    folder = Path(root) / "library"
    policy = folder / "brief/screen.json"
    spec = contract(query, idx, policy)
    history(idx, src, d, review)
    stock = folder / "laminate/choices.json"
    arrangement(stock, src, d)
    pool = erc.cards(root)
    _, pins = erc.binding(d, src, spec, pool)
    trunks(src, d)
    symbols(mapping, d, review, pool)
    proof = dict(
        spec=digest(idx["base_spec"]),
        policy=sha(policy),
        terminals=digest(pins),
        stock=sha(stock),
        copper=replay(src["solution"], d),
        books=erc.sources(pool),
        trial=src["selected"],
        request=src["trials"][-1]["plan_sha256"],
    )
    bad = []
    if mutate:
        for name, key, value in (
            ("output_order", "outputs", spec["outputs"][::-1]),
            ("ripple_limit", "ripple_pp_v", 2 * spec["ripple_pp_v"]),
            ("frequency", "bandwidth_hz", 0),
            ("thermal_limit", "max_rise_k", spec["max_rise_k"] + 1),
        ):
            if spec[key] == value:
                continue
            edited = idx["base_spec"] | {key: value}
            rejects(lambda: contract(query, idx | dict(base_spec=edited, design_spec=edited), policy))
            bad.append("buck_" + name)
        for name, ref, key, value in (
            ("branch", "J0", "bind", {"1": "VIN"}),
            ("out", "J" + src["electrical"]["branches"][0]["id"], "mpn", "foreign"),
        ):
            clone = deepcopy(d)
            next(c for c in clone["board"]["parts"] if c["id"] == ref)[key] = value
            rejects(lambda: erc.binding(clone, src, spec, pool))
            bad.append("buck_" + name)
        for name, change in (
            ("release", {"release": True}),
            ("trial", {"trials": []}),
            ("copper", {"solution": src["solution"] | {"routes": []}}),
        ):
            rejects(lambda: history(idx, src | change, d, review))
            bad.append("buck_" + name)
        s = src["solution"]
        paths = []
        if s.get("bypass_edits"):
            paths.extend(
                [
                    ("bypass", ("bypass_edits", 0, "target"), "J0.1"),
                    ("prefix", ("before_bypass_sha256",), "0" * 64),
                ]
            )
        if s["surface"]["edits"]:
            paths.extend(
                [
                    ("surface", ("surface", "edits", 0, "delta_um"), -999999),
                    ("supply", ("surface", "edits", 0, "net"), "VIN"),
                ]
            )
        if s["ground_bridge"]["changed"]:
            paths.append(("anchor", ("ground_bridge", "bridges", 0, "points", 0), [-1, -1]))
        if s["dft"]["added"]:
            paths.append(("access", ("dft", "added", 0, "added_um"), -1))
        for name, path, value in paths:
            tmp = deepcopy(s)
            obj = tmp
            for k in path[:-1]:
                obj = obj[k]
            obj[path[-1]] = value
            rejects(lambda: replay(tmp, d))
            bad.append("buck_" + name)
    return proof, bad
