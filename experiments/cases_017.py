"""Directed tests. Independent oracles count actual pads and reject mutations."""

import math
from copy import deepcopy
from pathlib import Path

import common_016 as old
from common_017 import EXE, OUT, definition, digest, frozen, go, read, result, write


def ladder(n, odd=False):
    # One connected snake. Unused end pads explicitly NC. Optional third terminal
    # joins the adjacent net to exercise odd-sized pad and binding arrays.
    w = math.ceil(math.sqrt(n))
    h = math.ceil(n / w)
    src = [
        f"board chain = rect({w * 6}mm,{h * 6}mm) | layers(2)",
        "rules grid=0.25mm width=0.2mm gap=0.2mm edge=0.4mm via=0.6mm drill=0.3mm angles=45 strategy=balanced",
    ]
    for i in range(n):
        y, x = divmod(i, w)
        if y % 2:
            x = w - x - 1
        src.append(
            f'R{i} = part("R0805","1k") | rotate({180 if y % 2 else 0}) | auto({x * 6}mm,{y * 6}mm,{x * 6 + 6}mm,{y * 6 + 6}mm)'
        )
        if i:
            src.append(f"net N{i} = [R{i - 1}.2,R{i}.1]")
    if odd:
        src.append('T = part("TP","probe") | auto()')
        src.append("net endcap = [R0.1,T.1]")
        src.append(f"nc = [R{n - 1}.2]")
    else:
        src.append(f"nc = [R0.1,R{n - 1}.2]")
    return "\n".join(src) + "\n"


def main():
    frozen()
    checks = {}

    def expect(name, ok):
        assert name not in checks
        checks[name] = bool(ok)
        if not ok:
            print("mismatch", name, flush=True)

    for f in sorted(Path("library/modules").glob("*/1.0.0.json")):
        d = read(f)
        k = d["id"]
        q = dict(op="compile", view="full", module=k, mux={})
        r = result(q)
        directly = {
            i.split("/")[-1]: x for x, i in r["identity"].items() if i.count("/") == 1
        }
        expect(k + "/components", len(directly) == d["verify"]["parts"])
        expect(
            k + "/pads",
            sum(len(r["bom"][ref]["pins"]) for ref in directly.values())
            == d["verify"]["pads"],
        )
        expect(
            k + "/bind",
            len(r["nc"]) + sum(map(len, r["nets"].values()))
            == sum(len(p["pins"]) for p in r["bom"].values()),
        )
        corrupt = deepcopy(d)
        if d["parts"]:
            corrupt["parts"][0]["pins"].pop()
        elif d.get("instances"):
            corrupt["instances"][0]["bind"]["foreign"] = "UNKNOWN"
        elif d.get("holes"):
            corrupt["holes"][0]["at"] = ["$x"]
        else:
            corrupt["test"] = ["UNKNOWN"]
        v, m = go(dict(q, definitions={k: corrupt}))
        expect(k + "/invalid", v is None and "E_" in m.get("error", ""))
        lock = deepcopy(r["hierarchy"]["lock"])
        lock[k]["digest"] = "0" * 64
        v, m = go(dict(q, lock=lock))
        expect(k + "/lock", v is None and "lock" in m.get("error", ""))

    def nested(n):
        return dict(
            op="compile",
            view="full",
            module="root",
            definitions={
                "root": dict(
                    id="root",
                    version="1.0.0",
                    ports={},
                    parts=[],
                    globals=["GND", "VCC", "IN"],
                    buses=[dict(name="OUT", count=n)],
                    instances=[
                        dict(
                            id="node",
                            module="buffer",
                            requires="^1.0.0",
                            count=n,
                            bind=dict(IN="IN", OUT="OUT{i}", GND="GND", VCC="VCC"),
                        )
                    ],
                )
            },
        )

    for count in (1, 2, 5, 12, 32):
        q = nested(count)
        t = result(q)
        nodes = t["hierarchy"]["instances"]
        expect(
            f"private/{count}",
            len(set(x["nets"]["IDLE"] for k, x in nodes.items() if k != "root"))
            == count,
        )
        expect(
            f"bus/{count}",
            {x for x in t["nets"] if x.startswith("OUT")}
            == {f"OUT{i}" for i in range(count)},
        )
        expect(f"shared/{count}", len(t["nets"]["VCC"]) == 2 * count)
    for k, v in [
        ("count", 0),
        ("count", 4097),
        ("requires", "^2.0.0"),
        ("module", "root"),
        ("module", "../unknown"),
        ("bind", {"VCC": "GND"}),
        ("params", {"fake": 1}),
        ("box", [0.8, 0.2, 0.4, 0.3]),
    ]:
        q = nested(3)
        q["definitions"]["root"]["instances"][0][k] = v
        r, m = go(q)
        expect(f"invalid/{k}/{v}", not r and m["exit"] == 1)
    for v in [
        2999,
        3000,
        3010,
        197000,
        197001,
        dict(value=4000, unit="V"),
        dict(value=4400, unit="um"),
    ]:
        r, m = go(dict(op="compile", module="mount", params=dict(x=v)))
        ok = 3000 <= v <= 197000 if isinstance(v, int) else v["unit"] == "um"
        expect(f"unit/{v}", bool(r) == ok)
    renamed = definition("rc")
    renamed["parts"][0]["id"] = "series"
    x = result(
        dict(op="compile", module="rc", view="full", definitions=dict(rc=renamed))
    )
    renamed["parts"][0]["ref"] = "RA"
    y = result(
        dict(op="compile", module="rc", view="full", definitions=dict(rc=renamed))
    )
    expect("rename", x["identity"]["R1"] == y["identity"]["RA"])
    for n in (511, 512, 513):
        r, m = old.measured(["place", "-"], ladder(n).encode())
        expect(f"parts/{n}", r and len(r["parts"]) == n)
    for n in (2047, 2048, 2049):
        # Replace the two NC ends with a closing net so every pad is bound.
        code = ladder(n // 2, n % 2).split("nc = ")[0]
        end = f"R{n // 2 - 1}.2"
        if n % 2:
            code = code.replace("R0.1,T.1]", f"R0.1,T.1,{end}]")
        else:
            code += f"net close = [R0.1,{end}]\n"
        r, m = old.measured(["place", "-"], code.encode())
        expect(f"pads/{n}", r and r["pads"] == n)
        expect(f"terminals/{n}", r and r["nets"] == n // 2)
    code = ladder(2).replace("12mm,6mm", "490mm,490mm").replace("0.25mm", "0.1mm")
    r, m = old.measured(["eval", "-"], code.encode())
    expect("preflight", not r and "E_LIMIT" in m.get("error", ""))
    s = (
        ladder(2)
        .replace("auto(6mm,0mm,12mm,6mm)", "at(3mm,3mm)")
        .replace("auto(0mm,0mm,6mm,6mm)", "at(3mm,3mm)")
    )
    r, m = old.measured(["eval", "-"], s.encode())
    expect("collision", not r and "E_OVERLAP" in m.get("error", ""))
    profile = read("examples/system/industrial.json")
    r = result(dict(product=profile, op="solve"), "system")
    expect(
        "industrial",
        r["status"] == "blocked" and len(r["gaps"]) >= 5 and r["source"] is None,
    )
    summary = dict(
        sha256=digest(EXE),
        count=len(checks),
        passed=sum(checks.values()),
        checks=checks,
    )
    write(OUT / "cases.json", summary)
    print(summary["count"], summary["passed"])
    assert all(checks.values()) and len(checks) >= 150


if __name__ == "__main__":
    main()
