"""Challenge a verified switched-board package without synthesis or path search."""

from copy import deepcopy
from pathlib import Path

from carrier_window_061 import supply_terminals
from buck_erc import cards, circuit
from common_024 import read, run, sha
from contract_051 import need


def variants(src, design, pool, targets, outputs):
    """Yield independent changes, expected missing probes and acceptance of structural denial."""
    base = deepcopy(src)
    base.pop("holds", None)
    yield "source", src, [], False
    yield "drop_hold", base, [], False
    minimal = deepcopy(base)
    minimal.pop("required_access", None)
    yield "no_list", minimal, [], False
    yield (
        "partial_list",
        dict(base, required_access=sorted(targets - outputs)),
        [],
        False,
    )

    lost = deepcopy(minimal)
    sol = lost["solution"]
    sol["board"]["probes"] = [n for n in sol["board"]["probes"] if n not in outputs]
    for r in sol["routes"]:
        if r["net"] in outputs:
            r["probe"] = None
    yield "physical_missing", lost, sorted(outputs), False

    header = pool["book"]["headers"]["power"]
    for rotate in [False, True]:
        x = deepcopy(base)
        b = x["solution"]["board"]
        p = next(
            p for p in b["parts"] if p["mpn"] == header and p["bind"]["1"] in outputs
        )
        pins = p["bind"]
        if not rotate:
            pins["1"], pins["2"] = pins["2"], pins["1"]
            yield "bare_pin_swap", x, [], True
            continue
        # Reverse the numbered 2x2 connector in board, schematic and terminal lists.
        # Copper remains in place but the physical odd/even polarity is exchanged.
        p["rot"] = (p["rot"] + 180) % 360
        ref = p["id"]
        p["bind"] = {str(5 - int(k)): v for k, v in pins.items()}
        change = {f"{ref}.{i}": f"{ref}.{5 - i}" for i in range(1, 5)}
        for group in [
            *x["schematic"]["nets"].values(),
            *(a["terminals"] for a in b["rules"]["power"]["paths"]),
        ]:
            group[:] = [change.get(i, i) for i in group]
        yield "polarity_renumber", x, [], True

    direct = dict(design, ok=True, holds=[], status="geometry_only")
    for tag, original, missing in [
        ("held_field", base, []),
        ("direct", direct, []),
        ("compound", minimal, []),
        ("compound_missing", lost, sorted(outputs)),
    ]:
        for role in [False, True]:
            x = deepcopy(original)
            if tag.startswith("compound"):
                x.pop("mode", None)
            changed = 0
            for p in x.get("solution", x)["board"]["parts"]:
                sites = p["package"]["sites"]
                if role and "l_h" in pool["devices"][p["mpn"]]["parameters"]:
                    sites[0][2] = "signal"
                elif not role and p["mpn"] == pool["book"]["regulator"]:
                    next(s for s in sites if s[1] == "FB")[1] = "FB_A"
                else:
                    continue
                changed += 1
                if changed == 1 and len(outputs) > 1 and tag == "compound_missing":
                    yield (
                        "one_branch_" + ("role" if role else "alias"),
                        deepcopy(x),
                        missing,
                        True,
                    )
            need(changed == len(outputs), "empty or incomplete mutation")
            yield tag + ("_role" if role else "_alias"), x, missing, True

    # A legitimate MPN and its real provenance still do not fit another land pattern.
    resistor = next(
        p
        for p in design["board"]["parts"]
        if "r_ohm" in pool["devices"][p["mpn"]]["parameters"]
    )
    for location, original, missing in [
        ("source", base, []),
        ("direct", direct, []),
        ("missing", lost, sorted(outputs)),
    ]:
        for ref in ["stale", "forged", "deleted"]:
            x = deepcopy(original)
            x.pop("mode", None)
            for p in x.get("solution", x)["board"]["parts"]:
                if "l_h" not in pool["devices"][p["mpn"]]["parameters"]:
                    continue
                p["mpn"] = x["schematic"]["bom"][p["id"]] = resistor["mpn"]
                src = p["package"]["source"]
                if ref == "forged":
                    src["ref"] = resistor["package"]["source"]["ref"]
                elif ref == "deleted":
                    del src["ref"]
            yield f"mismatch_{location}_{ref}", x, missing, True

    # The output obligation must not disappear when a declared through-hole
    # header is given false solder-paste lands on just its positive contacts.
    for tag, original, missing in [
        ("source", base, []),
        ("direct", direct, []),
        ("missing", lost, sorted(outputs)),
    ]:
        x = deepcopy(original)
        x.pop("mode", None)
        seen = set()
        for p in x.get("solution", x)["board"]["parts"]:
            if p["mpn"] != header or p["bind"]["1"] not in outputs:
                continue
            for pin in ("1", "3"):
                pad = p["package"]["lands"][pin]
                del pad["pth_um"]
                pad["paste"] = [1400, 1400]
            seen.add(p["bind"]["1"])
            if len(seen) == 1 and len(outputs) > 1 and tag == "missing":
                yield "recast_one_output", deepcopy(x), missing, True
        need(seen == outputs, "incomplete header mutation")
        yield "recast_" + tag, x, missing, True


def controls(pkg, *, exe=None, recorded=None, root="."):
    pkg = Path(pkg)
    need((exe is None) != (recorded is None), "ambiguous power control replay")
    receipt = read(pkg / "receipt.json")
    bound = {k: sha(pkg / k) for k in ["source.json", "design.json"]}
    need(all(receipt["entries"][k] == v for k, v in bound.items()), "package mismatch")
    d, s = read(pkg / "design.json"), read(pkg / "source.json")
    need(all(d[k] == s["solution"][k] for k in ["board", "routes"]), "source mismatch")
    pool = cards(Path(root))
    pins = circuit(d, s["electrical"], pool)
    bom = d["schematic"]["bom"]
    targets = supply_terminals(bom, pins, pool, d["board"]["ground"])
    outputs = {
        pins[ref + ".2"]
        for ref, mpn in bom.items()
        if "l_h" in pool["devices"][mpn]["parameters"]
    }
    need(
        outputs and outputs < targets and set(d["board"]["probes"]) == targets,
        "supply probes",
    )
    rows = {}
    for tag, x, missing, corrupt in variants(s, d, pool, targets, outputs):
        need(tag not in rows, "duplicate output challenge")
        if exe is not None:
            cam = run(dict(op="fabrication_review", design=x, repair=False, detail=True),
                      strict=False, exe=exe)
            if cam.get("status") == "error":
                need(cam.get("code") == "E_HDI", "wrong power rejection class")
                row = dict(rejection=cam["error"])
            else:
                a = cam["candidate"]
                sheet = run(dict(op="schematic_review", design=x, books=receipt["books"]),
                            strict=False, exe=exe)
                need(sheet.get("held") is True and sheet["board"] == cam["board"]
                     and cam["ok"] is False and cam["artifact"] == {"status":"blocked"},
                     "sheet or fabrication approved " + tag)
                row = dict(held=True, artifact="blocked", holds=cam["holds"], nets=a["nets"],
                           missing=cam["access"]["missing"], power=cam["power"]["status"],
                           same={k:a[k] == d[k] for k in ("board","key","routes")})
        else:
            row = recorded.get("cases", {}).get(tag)
        need(isinstance(row,dict), "missing power challenge " + tag)
        if "rejection" in row:
            need(corrupt and set(row) == {"rejection"}
                 and isinstance(row["rejection"], str) and row["rejection"].startswith("E_HDI "),
                 "unexpected rejection " + tag)
        else:
            need(row.get("held") is True and row.get("artifact") == "blocked"
                 and row.get("power") == "not_supplied"
                 and row.get("holds") == (["upstream","access_or_geometry"] if missing else ["upstream"])
                 and row.get("nets") == sorted(targets) and row.get("missing") == missing
                 and set(row.get("same",{})) == {"board","key","routes"}
                 and all(type(v) is bool and (v or corrupt or missing) for v in row["same"].values()),
                 "lost output or approval changed " + tag)
        rows[tag] = row
    result = dict(bound=bound, revision=receipt["revision"], targets=sorted(targets),
                  outputs=sorted(outputs), cases=rows)
    need(recorded is None or result == recorded, "reopen provenance or cases changed")
    return result
