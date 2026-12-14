"""Directed gate against explicit expectations, including refused operations."""

import collections
import copy
import math
import os
import shutil
import sqlite3
import subprocess
import tempfile

from common_017 import Probe
from common_020 import solve
from component21 import (
    DEST,
    EXE,
    SRC,
    Path,
    assemble,
    collect,
    digest,
    dump,
    read,
    require,
    save,
)
from doc21 import browse, document, map_pins, supplement
from freeze_021 import core
from plots21 import convert
from review_021 import check_layers, land, verify

OUTPUT = Path("output/v0.21.0")
H = Path("examples/component21/oracles.json")


def refuses(fn):
    try:
        fn()
    except (ValueError, KeyError):
        return True
    return False


def injected(q, data, oracle, ledger):
    m = q["mpn"]
    a = copy.deepcopy(data[m])
    k = q["mode"]
    if k == "no_source":
        a["sources"] = []
        return refuses(lambda: assemble(a, ledger))
    if k == "changed_parameter":
        a["parameters"]["rated_a"] = 1e6
        a["devices"]["parameters"] = a["parameters"]
        v, p = assemble(a, ledger)
        return (
            not p
            and not v["contract"]
            and v["capabilities"]["layout"]["status"] == "blocked"
            and len(v["capabilities"]["layout"]["invalidated"]) > 0
        )
    if k == "junction":
        a["parameters"]["theta_ja_k_w"] = 1
        v, _ = assemble(a, ledger)
        return (
            v["models"]["thermal_comparison"]["board_applicable"] is False
            and v["capabilities"]["thermal"]["status"] == "unsupported"
        )
    if k == "broken_pin":
        a["pins"][1]["number"] = 1
    if k == "wrong_role":
        a["pins"][0]["role"] = "nc"
    return refuses(lambda: verify(a, oracle[m]))


def geometry(q, data, oracle):
    m = q["mpn"]
    ref = oracle[m]
    v = copy.deepcopy(land(data[m]["geometry"], 0))
    a = v["pads"]
    k = q["mutation"]
    if k == "flip":
        for pad in a:
            pad["copper"][0][0] *= -1
    elif k == "count":
        a.pop()
    elif k == "pin1":
        a[0], a[1] = a[1], a[0]
    elif k == "stencil":
        a[0]["paste"] = []
    elif k == "scale":
        a[0]["copper"][0][2] *= 1000
    elif k == "mask":
        a[0]["mask"][0][2] += 2000
    return refuses(lambda: check_layers(v, ref["pads"]))


def integration(k, data, oracle, ledger, tmp):
    if k in ("A", "p06"):
        results = read(OUTPUT / f"thermal/{k}.json")["results"]
        pads = [i["metrics"]["max_c"] for i in results if i["method"] == "pads"]
        expected = [45.86834, 59.52982] if k == "A" else [43.28375, 47.06409]
        return len(pads) == 2 and max(abs(x - y) for x, y in zip(pads, expected)) < 1e-4
    if k == "holdout":
        return (
            core()["files"]
            == read(OUTPUT / "freeze/before.json")["files"]
            == read(OUTPUT / "freeze/after.json")["files"]
            and read(OUTPUT / "freeze/outcome.json")["success"] == 9
        )
    if k == "eco":
        ds = read(OUTPUT / "C/decisions.json")
        return (
            not ds["approved"]
            and {r["height_increase_um"] for r in ds["analysis"]} == {350, 400}
            and len(list((OUTPUT / "C").glob("*/*.json"))) == 32
        )
    if k == "current":
        v = read(OUTPUT / "B/fixture/report.json")["electrothermal"]
        return (
            v["numeric"]["kcl_a"] < 1e-7 and abs(v["metrics"]["heat_w"] - 0.05) < 1e-8
        )
    if k == "power":
        q = read("examples/component21/buck.json")
        return not solve(dict(q, peak_a=2), strict=False).get("board")
    if k == "typical":
        d = copy.deepcopy(data["LMR54410DBVR"])
        d["attributes"] = [
            dict(
                key="high_ohm",
                unit="Ohm",
                value=0.45,
                kind="typical",
                condition="25 C",
                source=0,
                guaranteed=True,
            )
        ]
        return refuses(lambda: assemble(d, ledger))
    if k in ("corrupt", "schema"):
        f = tmp / f"{k}.sqlite"
        shutil.copyfile(DEST, f)
        shutil.copyfile(DEST.with_suffix(".sha256"), f.with_suffix(".sha256"))
        c = sqlite3.connect(f)
        if k == "corrupt":
            c.execute("update part set body='{}' where mpn='LMR54410DBVR'")
        else:
            c.execute("pragma user_version=999")
        c.commit()
        c.close()
        for op in ["inspect", "audit"]:
            z = subprocess.run(
                [EXE, "component", "-"],
                input=dump(dict(op=op, mpn="LMR54410DBVR")).encode(),
                capture_output=True,
                env=dict(os.environ, AIEDA_COMPONENTS=str(f)),
            )
            if not z.returncode or not any(
                t in z.stdout for t in [b"E_DIGEST", b"E_INDEX"]
            ):
                return False
        return True
    if k == "cross_page":
        d = {
            "pages": [
                dict(page=i, tables=[dict(cells=[["pin", "name"], [i, "GND"]])])
                for i in (1, 2)
            ]
        }
        x = browse(d, dict(op="tables"))
        return (
            len(x) == 1 and x[0]["cells"][-1] == [2, "GND"] and x[0]["pages"] == [1, 2]
        )
    if k == "footnote":
        f = tmp / "note.txt"
        f.write_text("Maximum (1)\n(1) pulses under 1 ms", encoding="utf8")
        d = document(f, tmp, {})
        s = supplement(
            d,
            dict(
                field="current",
                origin="inferred",
                confidence=0.4,
                document=d["sha256"],
                page=1,
                text="pulses under 1 ms",
            ),
        )
        return not s["eligible"] and s["evidence"]["lines"] == [1, 1]
    if k in ("ground", "orientation", "wrong_role"):
        d = dict(
            sha256="test",
            pages=[dict(page=n, lines=[dict(text="GND " + str(n))]) for n in [1, 2]],
        )
        t = dict(
            roles={"GND": "ground_in"},
            names={"GND": "GND"},
            pages=[1, 2],
            count=2,
            view="top",
            regex=r"(?P<label>GND) (?P<number>\d)",
        )
        if k == "orientation":
            return refuses(lambda: map_pins(d, dict(t, view="bottom")))
        if k == "wrong_role":
            return refuses(
                lambda: map_pins(d, dict(t, properties={"GND": {"forbidden": True}}))
            )
        a, _ = map_pins(d, t)
        return [v["name"] for v in a] == ["GND", "GND_2"]
    if k == "assembly":
        return (
            read(OUTPUT / "A/p06/report.json")["mechanical"]["counts"]["unknown"] == 2
        )
    if k == "invalid_rating":
        t = copy.deepcopy(data["LMR54410DBVR"])
        t["contract"]["max_v"] = 60.0
        return refuses(lambda: verify(t, oracle[t["mpn"]]))
    if k == "false_review":
        a = data["SN65HVD72DR"]
        v, u = assemble(a, {"SN65HVD72DR": dict(input="edited", proof={"pins": True})})
        return not u and not v["review"]
    if k in ("table", "scanned", "external"):
        if k == "table":
            f = tmp / "facts.csv"
            f.write_text("tag,V\nabc,2.5\n", encoding="utf-8")
            return (
                browse(document(f, tmp, {}), dict(op="tables"))[0]["cells"][1][1]
                == "2.5"
            )
        if k == "scanned":
            import fitz

            f = tmp / "s.pdf"
            d = fitz.open()
            d.new_page().draw_rect((1, 1, 200, 200))
            d.save(f)
            d.close()
            return document(f, tmp, {})["pages"][0]["status"] == "unknown"
        f = tmp / "sample.s2p"
        f.write_text("# MHz S RI R 50\n1 0 0 1 0 1 0 0 0")
        return document(f, tmp, {})["metadata"]["option"] == ["# MHz S RI R 50"]
    if k == "voltages":
        q = read("examples/component21/ldo.json")
        return not solve(dict(q, vin_max_v=6.1), strict=False).get("board")
    if k == "energy":
        rows = read(OUTPUT / "thermal/p06-focus.json")["results"]
        return all(
            r["numeric"]
            and max(r["numeric"][x] for x in ("mapping_w", "electrical_w", "thermal_w"))
            < 1e-7
            for r in rows
        )
    if k == "thermals":
        r = read(OUTPUT / "thermal/p06-focus.json")["results"]
        return (
            len(r) > 3
            and r[-1]["streak"] >= 3
            and r[-1]["observation"]["junction_c"] is None
        )
    if k == "tabs":
        return math.isclose(convert(0.5, [1, 100], "log"), 10) and math.isclose(
            convert(0.5, [0, 100], "linear"), 50
        )
    return False


def run():
    data = collect()
    ledger = read(SRC / "review.json")
    oracle = read(SRC / "oracles_holdout.json")
    results = []
    counts = collections.Counter()
    p = Probe(EXE)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            for a in read(H):
                q = a["input"]
                group = a["group"]
                exp = a["expect"]
                why = ""
                try:
                    if group == "land":
                        ok = geometry(q, data, oracle)
                    elif group == "fault":
                        ok = injected(q, data, oracle, ledger)
                    elif group == "integration":
                        ok = integration(q["mode"], data, oracle, ledger, Path(tmp))
                    else:
                        v, stats = p.call("inspect", topic="component", query=q)
                        if exp == "reject":
                            ok = not stats["ok"] and bool(v.get("code"))
                        elif not stats["ok"]:
                            ok = False
                        elif group == "pin":
                            pin = v["value"][exp[0] - 1]
                            ok = [pin["number"], pin["name"], pin["role"]] == exp
                        else:
                            ok = all(
                                key in v
                                and (
                                    math.isclose(
                                        v[key], val, rel_tol=1e-11, abs_tol=1e-18
                                    )
                                    if type(val) in (float, int)
                                    else v[key] == val
                                )
                                for key, val in exp.items()
                            )
                        if not ok:
                            why = str(v)[:159]
                except Exception as e:
                    ok = False
                    why = repr(e)
                if ok:
                    counts[group] += 1
                else:
                    print(a["id"], q, why[:170])
                results.append(dict(id=a["id"], passed=ok, issue=why or None))
    finally:
        p.close()
    failed = [r["id"] for r in results if not r["passed"]]
    save(
        OUTPUT / "cases.json",
        dict(
            engine=digest(EXE),
            oracles=digest(H),
            counts=dict(counts),
            failed=failed,
            passed=len(results) - len(failed),
            total=len(results),
            results=results,
        ),
    )
    print(len(results), len(failed), dict(counts))
    require(not failed, "directed cases failed")


if __name__ == "__main__":
    run()
