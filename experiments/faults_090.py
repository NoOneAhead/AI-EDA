"""Run without PDF sources. Mutation inputs are independent of shipped model generation."""

import copy
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "knowledge"))
from sheet import (
    checked,
    quantity,
    expression,
    load,
    dump,
    atom,
    ingest,
    table_fields,
    interpolate,
)
from parts import field, decode
from qualify import validate
import store

LIB = ROOT / "library/knowledge"


def main(dest):
    results = []

    def reject(test, call, data):
        try:
            call()
        except (ValueError, RuntimeError, KeyError, IndexError, OSError) as e:
            results.append(dict(name=test, mutation=data, reason=str(e)[:180]))
            return
        raise AssertionError(test + " was accepted")

    def modified(id, test, path, value):
        c = load(LIB / "records" / (id + ".json"))
        original = c
        for key in path[:-1]:
            original = original[key]
        old = original[path[-1]]
        original[path[-1]] = value
        reject(test, lambda: validate(c), dict(mpn=id, path=path, old=old, new=value))

    amp = "TLV9002IDR"
    cap = "C0805C103F5GACTU"
    reg = "TLV73333PDBVR"
    modified(amp, "temperature grade", ["temperature_c", 0], 40)
    modified(amp, "typical as limit", ["fields", "gbw", 0, "kind"], "maximum")
    modified(amp, "wrong package", ["package_code"], "DGK")
    modified(amp, "wrong device", ["mpn"], "TLV9002IPWR")
    modified(amp, "bottom view", ["orientation"], "bottom")
    modified(amp, "mirrored", ["orientation"], "mirrored")
    modified(amp, "duplicate pin", ["pins", 1, "number"], 1)
    modified(amp, "missing pin", ["pins", 7, "number"], 9)
    ep = load(LIB / "records" / (amp + ".json"))
    ep["ep_required"] = True
    reject("EP omitted", lambda: validate(ep), dict(base=amp, ep_required=True))
    modified(amp, "VDD on negative terminal", ["pins", 3, "name"], "V+")
    modified(reg, "NC changed to DNC", ["pins", 3, "name"], "DNC")
    modified(
        reg, "absolute as recommended", ["fields", "supply_max", 0, "kind"], "absolute"
    )
    modified(cap, "micro to nano", ["fields", "nominal", 0, "si"], 1e-11)
    modified(cap, "decimal shifted", ["fields", "rated_v", 0, "si"], 5)
    modified(cap, "wrong condition", ["fields", "nominal", 0, "conditions"], "100MHz")
    modified(cap, "wrong dimension", ["fields", "nominal", 0, "dimension"], "voltage")
    modified(cap, "page mixed", ["fields", "nominal", 0, "evidence"], 999)
    for k, source, target in [
        ("mA to A", "3A", "3mA"),
        ("negative sign lost", "40°C", "-40°C"),
    ]:
        reject(
            k,
            lambda: checked(
                quantity(source)["si"] == quantity(target)["si"], "reference mismatch"
            ),
            dict(candidate=source, reference=target),
        )
    v = load(LIB / "records" / (amp + ".json"))
    a = copy.deepcopy(v["evidence"][1])
    a["raw"] = "simulated revision"
    field(
        v,
        "supply_min",
        quantity("2V"),
        a,
        "recommended",
        v["fields"]["supply_min"][0]["conditions"],
    )
    assert [i["state"] for i in v["fields"]["supply_min"]] == ["conflicting"] * 2
    reject("document conflict", lambda: validate(v), v["fields"]["supply_min"])
    checks = {
        "1.2e-3 A": 0.0012,
        "3mA": 0.003,
        "2µF": 2e-6,
        "3nF": 3e-9,
        "−25 °C": -25,
        "1.5 MΩ": 1.5e6,
    }
    for s, x in checks.items():
        assert quantity(s)["si"] == x
    assert expression("10 V +3/-2%")["minus"]["si"] == 0.02
    assert expression("-40 to 125 °C")["min"]["si"] == -40
    assert expression("≤ 20 mA")["bound"]["si"] == 0.02
    assert decode("ERA6AEB153V")["order"] == "rule_only"
    assert decode("ERA6AZZ103V")["order"] == "unconfirmed"
    log = dict(
        points=[[1, 10], [100, 1000]], calibration=dict(x_scale="log", y_scale="log")
    )
    assert abs(interpolate(log, 10) - 100) < 1e-9
    reject("curve extrapolation", lambda: interpolate(log, 101), log)

    def index(d):
        return table_fields({"format": "pdf", "pages": d})

    heading = ["Parameter", "Conditions", "Min", "Typ", "Max", "Unit"]

    def pg(n, *rows):
        return dict(page=n, tables=[dict(cells=rows)])

    base = pg(
        1, ["Electrical Characteristics"], heading, ["Iq", "Vs 5V", "", "5", "", "mA"]
    )
    continuation = pg(
        2, ["Electrical Characteristics (continued)"], ["Vo", "25C", "1", "", "2", "V"]
    )
    assert len(index([base, continuation])["fields"]) == 2
    for name, row in [
        ("shifted header", ["Vo", "25C", "1", "", "2"]),
        ("conditions merged", ["Vo", "A", "B", "1", "2", "V"]),
        ("reversed bounds", ["Vo", "25C", "3", "2", "1", "V"]),
    ]:
        reject(
            name,
            lambda: checked(index([pg(1, heading, row)])["fields"], "ambiguous row"),
            row,
        )
    reject(
        "nonconsecutive table",
        lambda: checked(
            len(index([base, pg(3, *continuation["tables"][0]["cells"])])["fields"])
            == 2,
            "gap before continuation",
        ),
        [1, 3],
    )
    with tempfile.TemporaryDirectory() as work:
        tmp = Path(work)

        def file(name, text):
            p = tmp / name
            p.write_text(text, encoding="utf8")
            return p

        malicious = '<script>open("C:/invalid")</script><p>5 mA</p><iframe src="file:///x"></iframe>'
        doc = ingest(file("unsafe.html", malicious), tmp)
        assert [r["text"] for r in doc["pages"][0]["lines"]] == ["5 mA"]
        p = file("bad.pdf", "%PDF-damaged")
        reject("damaged pdf", lambda: ingest(p, tmp), p.read_text())
        p = file("ok.csv", "Parameter,Typ,Unit\nI,2,mA\n")
        d = ingest(p, tmp)
        assert not table_fields(d)["fields"][0]["guarantee"]
        cache = next((tmp / d["sha256"]).glob("1-*.json"))
        cache.write_text("{}")
        reject("page cache corruption", lambda: ingest(p, tmp), {})
        a = tmp / "before/knowledge"
        b = tmp / "after/knowledge"
        shutil.copytree(LIB, a)
        shutil.copytree(LIB, b)
        db = store.connect(tmp / "local.sqlite")
        first = store.refresh(db, a)
        assert len(first["changed"]) == len(store.snapshot(a)["parts"])
        assert not store.refresh(db, a)["changed"]
        locks = [
            store.lock_design(db, a, path)
            for path in sorted((ROOT / "output/v0.9.0").glob("*/search.json"))
        ]
        assert len(locks) == 2
        rec = b / "records" / (cap + ".json")
        c = load(rec)
        c["missing"].append("test annotation only")
        dump(rec, c)
        reject(
            "modified digest",
            lambda: store.verify(b, cap, store.snapshot(b)["parts"][cap]),
            dict(mpn=cap, missing=c["missing"]),
        )
        # Synthetic change isolated from released data. Dependency impact, then restore old index.
        idx = store.snapshot(b)
        from build import index_entry

        idx["parts"][cap] = index_entry(c, dump(rec, c))
        digest = dump(b / "index.json", idx)
        atom(b / "index.sha256", (digest + "\n").encode())
        impacted = store.delta(db, a, b)["changes"][cap]["projects"]
        assert len(impacted) == 2
        assert store.refresh(db, b)["changed"] == [cap]
        assert store.refresh(db, a)["changed"] == [cap]
        old = (a / "index.sha256").read_text().strip()
        store.activate(tmp, "before", old)
        reject(
            "stale lock",
            lambda: store.activate(tmp, "after", old),
            dict(version="after", expected=old),
        )
        assert load(tmp / "active.json")["name"] == "before"
        store.activate(tmp, "after", digest)
        rollback = store.activate(tmp, "before", old)
        assert rollback["name"] == "before" and rollback["previous"] == "after"
        assert store.search(
            db, {"category": "capacitor", "ranges": {"tolerance": [0, 0.01]}}
        )
        db.close()
    report = dict(
        rejections=results,
        unit_checks=checks,
        static_html=malicious,
        locks=locks,
        affected=sorted(impacted),
    )
    dump(dest / "faults.json", report)
    print(
        len(results),
        "rejections, all expected. Index update restored, affected:",
        len(impacted),
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions required")
    main(Path(sys.argv[1]))
