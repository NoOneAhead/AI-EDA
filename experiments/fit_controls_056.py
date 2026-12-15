"""Reject stale layouts and unreviewed physical output banks before a solve."""

from copy import deepcopy
from common_024 import read, enc, run, sha
from contract_051 import need


def negative(exe, source, trials):
    old = read(source)
    response = read(trials)
    need(response["source_sha256"] == sha(source), "stale ECO proof")
    req = dict(op="mcu_supply_trials", source_json=source.read_bytes().decode())
    summary = run(req, exe=exe)
    need(
        "layout" not in summary
        and summary["eligible_count"] == 0
        and len(summary["alternatives"]) == len(response["layout"])
        and [r["id"] for r in summary["alternatives"]]
        == [t["trial"] for t in response["layout"]],
        "summary mismatch",
    )
    rows = {}

    def reject(tag, q):
        r = run(q, strict=False, exe=exe)
        need(
            isinstance(r.get("error"), str)
            and "alternatives" not in r
            and not r.get("ok"),
            "unrejected " + tag,
        )
        rows[tag] = r["error"]

    reject("malformed", dict(req, source_json="{"))
    reject("coordinates", dict(req, placement=[]))
    reject("choose", dict(req, selected=0))
    reject("promotion", dict(req, qualified=True))
    reject("no_raw", dict(op=req["op"], source=old))
    for name, change in {
        "board": lambda d: d.update(key="stale"),
        "trace": lambda d: d["timing"].update(routes_sha256="0" * 64),
        "omitted_net": lambda d: d["routes"].pop(),
        "pin": lambda d: d["schematic"]["nc"].append(d["bypass"][0][0]),
        "orphan": lambda d: d["terminal_map"].update(stale="X0.1"),
        "source": lambda d: d["schematic"]["bom"].update(
            {d["board"]["parts"][0]["id"]: "unknown"}
        ),
        "missing_bypass": lambda d: d.update(bypass=[]),
    }.items():
        bad = deepcopy(old)
        change(bad)
        reject(name, dict(req, source_json=enc(bad).decode()))
    example = response["layout"][0]
    deck = example["placement"]["board"]
    banks = response["alternatives"][0]["power_banks"]
    first, second = list(banks)[:2]
    a, b = [
        next(p for p in deck["parts"] if p["id"] == banks[k]["id"])
        for k in (first, second)
    ]
    pins = banks[first]["ports"]["output"]
    output = [v.split(".")[1] for v in pins]
    for name in ("split", "open", "competing", "mismatched_package", "unlisted"):
        board = deepcopy(deck)
        x, y = [next(p for p in board["parts"] if p["id"] == k["id"]) for k in (a, b)]
        if name == "split":
            x["bind"][output[1]] = second
        if name == "open":
            del x["bind"][output[1]]
        if name == "competing":
            for lead in banks[second]["ports"]["output"]:
                y["bind"][lead.split(".")[1]] = first
        if name == "mismatched_package":
            x["package"]["source"]["ref"] = "unreviewed"
        if name == "unlisted":
            x["mpn"] = "UNREVIEWED-ALT"
        reject(name, dict(op="check", board=board, routes=[]))
    result = run(dict(op="check", board=deck, routes=[]), strict=False, exe=exe)
    need(
        result.get("geometry_drc")
        and not result["ok"]
        and len(result["open"]) == example["erc"]["nets"],
        "unrouted positive control",
    )
    return dict(
        engine=sha(exe),
        source=sha(source),
        trial_table=sha(trials),
        rejected=rows,
        summary_bytes=len(enc(summary)),
        standalone_erc=result,
    )
