"""Two-sided energy bounds for ideal circular contacts in a homogeneous sheet.

The metal area is bracketed from inside and outside. Neither estimate assumes
the native finite-volume model is on the accurate side. Resistance is expressed
in squares and all equations are normalized to a sheet resistance of one.
"""

from dataclasses import dataclass


def need(predicate, message):
    if not predicate:
        raise ValueError(message)


@dataclass(frozen=True)
class Sheet:
    size: tuple
    edge: int
    cuts: tuple
    contacts: tuple


def planes(board, runs):
    need(
        not board["npth"]
        and all(not p.get("bottom") and not p.get("barrels") for p in board["parts"]),
        "unsupported drills",
    )
    barrels = [(r["net"], v) for r in runs for v in r["vias"]]
    for i, name in board["planes"].items():
        valid = [(n, v) for n, v in barrels if v["first"] <= int(i) <= v["last"]]
        need(
            all(not v["nfp"] and v["land"] > v["tool"] for n, v in valid),
            "unsupported annuli",
        )
        cuts = tuple((*v["at"], v["anti"]) for n, v in valid if n != name)
        taps = tuple((*v["at"], v["land"]) for n, v in valid if n == name)
        yield (
            int(i),
            name,
            Sheet(tuple(board["size"]), board["rules"]["edge_um"], cuts, taps),
        )
