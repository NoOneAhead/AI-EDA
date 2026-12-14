"""Count verified scopes from the shipped SQLite file, and check board poses against independent drawings."""

import collections
import copy
import math
import shutil
import sqlite3
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from component21 import (
    DEST,
    EXE,
    SRC,
    collect,
    digest,
    dump,
    native,
    read,
    require,
    save,
    update,
)
from freeze_021 import core
from review_021 import engineering
from views21 import render

OUTPUT = Path("output/v0.21.0")
V = OUTPUT / "components"


def registration():
    refs = engineering() | read(SRC / "oracles_holdout.json")
    data = {}
    checked = []
    for folder in sorted(OUTPUT.glob("[AB]/*/report.json")):
        b = read(folder)
        require(
            b["software"] and b["independent"]["cam_verified"], "board " + str(folder)
        )
        for ref, (m, version) in b["inputs"].items():
            if m not in data:
                data[m] = render(m, V / m, oracle=refs.get(m))
            p = data[m]
            require(version == p["revision"], "stale board " + m)
            if m not in refs:
                continue
            x = native("inspect", str(folder.with_name("source.board")), ref)
            c, s = [(1, 0), (0, 1), (-1, 0), (0, -1)][x["angle"] // 90]
            origin = x["center_um"]
            pads = refs[m]["pads"]
            require(len(x["pins"]) == len(pads), "physical contacts")
            for i, (pin, (a, d, w, h)) in enumerate(zip(x["pins"], pads, strict=True)):
                xy = [origin[0] + a * c - d * s, origin[1] + a * s + d * c]
                require(
                    xy == pin["at_um"] and pin["size_um"] == ([w, h] if c else [h, w]),
                    (m, ref, pin, i, xy),
                )
                require(
                    pin["id"] == f"{ref}.{i + 1}"
                    and pin["name"] == p["pins"][i]["name"],
                    "swapped terminal",
                )
            checked.append(
                dict(
                    board=folder.parent.name,
                    ref=ref,
                    mpn=m,
                    contacts=len(pads),
                    degrees=x["angle"],
                    pin1=x["pins"][0]["at_um"],
                    basis=refs[m].get("basis", "archived land"),
                )
            )
    for mpn in (
        "STM32F405VGT6",
        "STM32F103C8T6",
        "ISO1410DWR",
        "ADS8681IPWR",
        "RCV420KP",
        "TPS26600PWPR",
    ):
        data[mpn] = render(mpn, V / mpn)
    for m, p in data.items():
        logic = read(V / m / "logic.json")
        require(
            sorted(
                u[0]
                for sheet in logic["sheets"]
                for group in sheet.values()
                for u in group
            )
            == list(range(1, len(p["pins"]) + 1)),
            m,
        )
        for f in (V / m).glob("*.svg"):
            ET.parse(f)
    for m in read(SRC / "oracles_holdout.json"):
        require(any(x["mpn"] == m for x in checked), m)
    save(
        OUTPUT / "registration.json",
        dict(
            parts=sorted(data),
            checks=checked,
            terminals=sum(x["contacts"] for x in checked),
            scope="top side board placements, bottom view is a drawing transform only",
        ),
    )
    return data


def maintenance():
    records = collect()
    # Update a sandbox only. Manufacture a revision conflict, compare both stored rows byte for byte.
    row = copy.deepcopy(
        next(t for t in records.values() if t.get("dataset") == "order_match")
    )
    m = row["mpn"]
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "test.sqlite"
        for suffix in (".sqlite", ".sha256"):
            shutil.copyfile(DEST.with_suffix(suffix), f.with_suffix(suffix))
        db = sqlite3.connect(f)
        old = db.execute("select body from part where mpn=?", (m,)).fetchone()[0]
        before = read_body(old)
        # Lifecycle metadata only, reviewed engineering fields stay unchanged.
        row["lifecycle"] = "unknown - sandbox revision"
        r = update(f, row, read(SRC / "review.json"), before["revision"])
        require(
            r != before["revision"]
            and db.execute("select body from history where mpn=?", (m,)).fetchone()[0]
            == old,
            "lost revision",
        )
        stamp = digest(f)
        try:
            update(f, row, read(SRC / "review.json"), before["revision"])
        except ValueError as e:
            require("stale" in str(e), "wrong update rejection")
        else:
            raise ValueError("stale update accepted")
        require(digest(f) == stamp, "failed update changed store")
        db.close()
    return dict(history=True, stale_rejected=True, failed_write_preserved=True)


def read_body(b):
    import json

    return json.loads(b)


def qualify():
    parts = registration()
    db = sqlite3.connect(DEST.resolve().as_uri() + "?mode=ro", uri=True)

    def counts(field):
        return dict(
            db.execute("select " + field + ",count(*) from part group by " + field)
        )

    caps = {}
    for key, state, n in db.execute(
        "select name,status,count(*) from capability group by name,status"
    ):
        caps.setdefault(key, {})[state] = n
    report = native("component", "-", data={"op": "audit"})
    for x in caps.values():
        require(sum(x.values()) == report["parts"], "missing status")
    report.update(
        makers=counts("maker"),
        datasets=counts("dataset"),
        capabilities=caps,
        core=core()["sha256"],
        engine=digest(EXE),
        maintenance=maintenance(),
    )
    db.close()
    # Source association and dimensional checks against separately transcribed native SI values.
    metrics = collections.Counter()
    expected_units = dict(
        tolerance="ratio",
        height_max_mm="m",
        hz="Hz",
        hz_min="Hz",
        hz_max="Hz",
        slew_v_s="V/s",
    )
    units = dict(v="V", a="A", h="H", ohm="Ohm", hz="Hz", f="F")
    for m, expected in read(SRC / "oracles_holdout.json").items():
        part = parts[m]
        metrics["placements"] += 1
        origin = part["sources"][0]
        if any(i.get("order") == m and i.get("sku") for i in part["sources"]):
            metrics["supplemented_orders"] += 1
        else:
            require(
                origin["field"] == "order" and origin.get("bbox"),
                "no ordering evidence",
            )
            metrics["pdf_exact_orders"] += 1
        metrics["pins"] += len(part["pins"])
        for k, value in expected["facts"].items():
            require(part["parameters"][k] == value, (m, k))
            metrics["facts"] += 1
            if isinstance(value, str):
                continue
            si = value * 0.001 if k == "height_max_mm" else value
            unit = expected_units.get(k, units.get(k.split("_")[-1]))
            attr = next(
                a
                for a in part["attributes"]
                if a["key"] == ("height" if k == "height_max_mm" else k)
            )
            require(
                attr["unit"] == unit and math.isclose(attr["value"], si, rel_tol=1e-10),
                (m, k, attr, si),
            )
            metrics["numeric_units"] += 1
            key = "cap_code" if k == "cap_f" else k
            source = part["sources"][attr["source"]]
            require(
                source["field"] == key and source.get("bbox") and source.get("page"),
                (m, k, attr),
            )
            require(
                attr["condition"] == part["conditions"][key]
                and attr["condition"] != "unspecified"
                and not attr["guaranteed"],
                (m, k),
            )
            metrics["condition_links"] += 1
    report.update(
        holdout=dict(metrics), reviewed_dimensions=len(read(SRC / "review.json"))
    )
    save(OUTPUT / "coverage.json", report)
    print(dump(report))


if __name__ == "__main__":
    qualify()
