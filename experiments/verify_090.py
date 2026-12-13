"""Separate evidence audit. Holdout PDFs are never published or inserted into the library."""

import collections
import subprocess
import json
import math
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "knowledge"))
from sheet import load, dump, checked, quantity, sha
import build
import store
from parts import mapping
from qualify import validate, fixture, run

LIB = ROOT / "library/knowledge"


def close(x, y):
    if isinstance(x, list) and isinstance(y, list):
        return len(x) == len(y) and all(close(a, b) for a, b in zip(x, y))
    if isinstance(x, (int, float)) and isinstance(y, (int, float)):
        return math.isclose(x, y, rel_tol=1e-8)
    return x == y


def legacy(cs):
    targets = {}

    def diff(k, field, old, new, reason=""):
        targets.setdefault(k, []).append(
            dict(
                field=field, old=old, observed=new, equal=close(old, new), reason=reason
            )
        )

    for id, c in cs.items():
        if not (ROOT / "library" / (id + ".json")).exists():
            continue
        v = load(ROOT / "library" / (id + ".json"))
        p = ROOT / "library/electrical" / (id + ".json")
        model = load(p) if p.exists() else {}
        m = model.get("parameters", {})
        f = c["fields"]

        def val(k):
            return f[k][0]["si"]

        if "supply_mv" in v:
            diff(
                id,
                "supply_v",
                [i / 1000 for i in v["supply_mv"]],
                [val("supply_min"), val("supply_max")],
                "old board envelope vs source input range, not unconditional usable limits",
            )
        if c["category"] == "amplifier":
            diff(
                id,
                "gbw_typ_hz",
                load(ROOT / "library/roles" / (id + ".json"))["parameters"][
                    "gbw_typ_hz"
                ],
                val("gbw"),
            )
        if c["category"] == "ldo":
            diff(id, "regulated_output", m["vout_v"], val("output_v"))
            diff(id, "vdo_max", model["branches"][0]["dropout"], val("dropout_max"))
        if c["pins"] and c["category"] in ("amplifier", "ldo", "mcu"):
            labels = {
                "V-": "VSS",
                "V+": "VDD",
                "IN1-": "INA_N",
                "IN1+": "INA_P",
                "IN2-": "INB_N",
                "IN2+": "INB_P",
                "OUT1": "OUTA",
                "OUT2": "OUTB",
            }
            diff(
                id,
                "pins",
                [p["name"] for p in v["pins"]],
                [labels.get(p["name"], p["name"]) for p in c["pins"]],
            )
        for k in ["rated_w", "rated_v", "tolerance"]:
            if k in m and k in f:
                diff(id, k, m[k], val(k))
        if c["category"] == "capacitor":
            diff(id, "nominal", quantity(m["nominal"])["si"], val("nominal"))
        if c["category"] == "inductor":
            diff(id, "L", model["branches"][0]["value"], val("nominal"))
            diff(id, "DCR", model["branches"][1]["value"], val("dcr"))
        if c["category"] == "diode":
            diff(
                id,
                "vf_typ",
                m["vf_v"],
                [u["si"] for u in f["forward_v"] if u["kind"] == "typical"][1:3],
            )
    return targets


def holdout(raw, cache):
    manifest, docs, _ = build.inputs(raw, cache, ROOT / "knowledge/holdout.json")
    reports = {}
    totals = collections.Counter()
    for k, m in manifest.items():
        d = docs[k]
        fields, flags = {}, []
        try:
            c = next(c for c in build.variants(m, d, docs) if c["mpn"] == m["mpn"])
        except (ValueError, KeyError, StopIteration) as err:
            c = None
            flags.append(str(err) or "unconfirmed package option")
        if c:
            try:
                validate(c)
                totals["validated"] += 1
                if fixture(c):
                    totals["fixture_built"] += 1
            except (ValueError, KeyError) as err:
                flags.append(str(err))
        expected = m.get("expected_pins", [])
        pins = (
            mapping(d, m, "D" if m["category"] == "amplifier" else "DBV")
            if expected
            else []
        )
        for i, label in enumerate(expected, 1):
            totals["pin_total"] += 1
            match = [p for p in pins if p["number"] == i]
            if match:
                totals["pin_attempted"] += 1
                totals["pin_correct"] += int(
                    len(match) == 1 and match[0]["name"] == label
                )
        for name, wanted in (m["fields"] | dict(mpn=m["mpn"])).items():
            found = None
            refs = []
            if c and name == "mpn":
                found = c["mpn"]
                refs = [c["evidence"][0]]
            elif c and name in c["fields"]:
                entries = c["fields"][name]
                got = [v.get("si", v.get("value")) for v in entries]
                found = got[0] if len(got) == 1 else got
                refs = [c["evidence"][v["evidence"]] for v in entries]
            totals["fields"] += 1
            if found is not None:
                totals["extracted"] += 1
                totals["correct"] += int(close(found, wanted))
                if name == "mpn":
                    totals["identity"] += 1
                    totals["wrong_identity"] += int(wanted != found)
                if isinstance(wanted, (float, int)):
                    totals["scalar"] += 1
                    if found and abs(math.log10(abs(found / wanted))) >= 2.9:
                        totals["orders_of_magnitude_error"] += 1
                pp = (
                    m["order"][0]
                    if name == "mpn" and m["profile"] == "option"
                    else 1
                    if name == "mpn"
                    else m.get("roc", 2 if m["profile"] in ("led", "schottky") else 1)
                )
                # Verify against the visually read page number and the original region.
                valid = all(
                    r["doc"] == d["sha256"] and r["page"] == pp and r.get("bbox")
                    for r in refs
                )
                totals["location_ok"] += int(bool(valid))
            fields[name] = dict(
                expected=wanted,
                actual=found,
                status="unknown"
                if found is None
                else "match"
                if close(found, wanted)
                else "mismatch",
                evidence=[dict(page=r["page"], bbox=r.get("bbox")) for r in refs[:1]],
            )
        reports[k] = dict(
            fields=fields, pins=[x["name"] for x in pins], issues=flags, imported=False
        )
    return dict(results=reports, counts=totals)


def verify(exe, out, raw=None, cache=None):
    idx = store.snapshot(LIB)
    cs = {}
    for k, r in idx["parts"].items():
        c = store.verify(LIB, k, r)
        cs[k] = c
        if c.get("test"):
            validate(c)
            file = LIB / "fixtures" / (k + ".circuit")
            circuit, expected = fixture(c)
            assert load(file) == circuit
            v = run(exe, "sim", file)
            assert v["status"] == "pass"
            value = v["metrics"]["v:out"] if v["op"] == "dc" else v["waveform"][0][1]
            assert math.isclose(value, expected, rel_tol=1e-5, abs_tol=1e-10)
        if c["status"] == "qualified":
            checked(
                run(exe, "component", json.dumps(dict(op="validate_component", mpn=k)))[
                    "status"
                ]
                == "qualified",
                k,
            )
    new = {
        k: v for k, v in cs.items() if not (ROOT / "library" / (k + ".json")).exists()
    }
    result = dict(
        total=len(cs),
        new=len(new),
        documents=len(idx["documents"]),
        digest_scope=collections.Counter(
            d["digest_of"] for d in idx["documents"].values()
        ),
        families=len(set(c["family"] for c in cs.values())),
        order=collections.Counter(c["order"] for c in cs.values()),
        new_classes=collections.Counter(c["category"] for c in new.values()),
        new_families=len(set(c["family"] for c in new.values())),
        new_capabilities=collections.Counter(
            t for c in new.values() for t in c["capabilities"]
        ),
        capabilities=collections.Counter(
            t for c in cs.values() for t in c["capabilities"]
        ),
        field_states=collections.Counter(
            x["state"]
            for c in cs.values()
            for terms in c["fields"].values()
            for x in terms
        ),
        legacy=legacy(cs),
    )
    out.mkdir(exist_ok=True, parents=True)
    if raw:
        with tempfile.TemporaryDirectory() as work:
            target = Path(work) / "catalog"
            build.build(raw, cache, exe, target)

            def tree(d):
                return {
                    p.relative_to(d): sha(p.read_bytes())
                    for p in d.rglob("*")
                    if p.is_file()
                }

            assert tree(target) == tree(LIB), "recompiled snapshot differs"
            result.update(rebuilt_files=len(tree(target)))
        # Walk the public evidence pointer and verify the CLI can recover the actual region.
        with tempfile.TemporaryDirectory() as tmp:
            row = run(
                exe,
                "component",
                json.dumps(
                    dict(op="explain_parameter", mpn="TLV9002IDR", field="vos_max")
                ),
            )["observations"][0]
            dest = Path(tmp) / "review.png"
            query = {**row["source"], "cache": str(cache), "png": str(dest)}
            check = subprocess.run(
                [
                    sys.executable,
                    "-X",
                    "utf8",
                    str(ROOT / "knowledge"),
                    "evidence_region",
                    json.dumps(query),
                ],
                capture_output=True,
                check=True,
                timeout=20,
            )
            data = dest.read_bytes()
            assert (
                data.startswith(b"\x89PNG")
                and sha(data) == json.loads(check.stdout)["sha256"]
            )
        h = holdout(raw, cache)
        dump(out / "holdout.json", h)
        print("holdout", h["counts"])
    dump(out / "catalog.json", result)
    print({k: v for k, v in result.items() if k != "legacy"})
    print(
        "differences",
        [
            (k, a["field"], a["old"], a["observed"])
            for k, r in result["legacy"].items()
            for a in r
            if not a["equal"]
        ],
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires assertions")
    verify(*map(Path, sys.argv[1:]))
