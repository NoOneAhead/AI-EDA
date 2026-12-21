"""Check indexed order codes against the source table, projections and installed pads."""

import argparse
from collections import Counter
from copy import deepcopy
from contextlib import closing, contextmanager
from decimal import Decimal
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sqlite3

from common_024 import sha

INDEX = Path("library/components/index.sqlite")
SERIES = Path("knowledge/data21/series.json")


@contextmanager
def sources(root=Path(".")):
    if not __debug__:
        raise RuntimeError("enable assertions")
    index = root / INDEX
    digest = sha(index)
    assert digest == index.with_suffix(".sha256").read_text().strip()
    reference = json.loads((root / SERIES).read_bytes())
    with closing(
        sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("PRAGMA query_only=on")
        db.execute("BEGIN")
        assert db.execute("PRAGMA user_version").fetchone()[0] == 21
        yield db, reference, digest


def decode(body, checksum):
    assert sha256(body.encode()).hexdigest() == checksum
    return json.loads(body)


def record(context, name, placed=None):
    db, table, digest = context
    match = re.fullmatch(r"CRCW(\d{4})(\d+[RKM]\d*)FKEA", name)
    assert match and name in table["orders"], name
    size, code = match.groups()
    unit = next(x for x in "RKM" if x in code)
    significand = Decimal(code.replace(unit, "."))
    factor = 1000 ** "RKM".index(unit)
    ohms = significand * factor
    stored = float(significand) * factor
    assert abs(stored - float(ohms)) <= math.ulp(float(ohms))
    drawing = table["sizes"][size]
    length, width, height = (bounds[-1] for bounds in drawing["dimensions"])
    gap, x, y, span = drawing["land_um"]
    assert span == gap + 2 * x
    row = db.execute(
        "SELECT body,sha FROM part WHERE mpn=? AND dataset='order_match'", (name,)
    ).fetchone()
    assert row, name
    p = decode(*row)
    rev = p.pop("revision")
    raw = json.dumps(
        p, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False
    )
    assert sha256(raw.encode()).hexdigest() == rev
    assert p["mpn"] == name and p["maker"] == table["maker"]
    assert p["supply"]["sku"] == table["orders"][name] and p["supply"]["stock"] is None
    assert p["sources"] == [
        *table["sources"][:2],
        dict(table["sources"][2], sku=table["orders"][name]),
    ]
    assert p["dimensions"] == drawing["dimensions"] and p["package"] == "R" + size
    assert p["contract"]["verified"] and not p["conflicts"]
    capabilities = {k: v["status"] for k, v in p["capabilities"].items()}
    assert capabilities["footprint"] == capabilities["electrical"] == "qualified"
    assert all(
        capabilities[k] in ("conditional", "qualified")
        for k in ("assembly", "layout", "synthesis")
    )
    assert p["review"]["proof"]["power"] is True
    for key, unit, value, condition in [
        ("rated_w", "W", drawing["p70"], "P70 standard, specified substrate"),
        ("rated_v", "V", drawing["volts"], "operating voltage, subject to power limit"),
    ]:
        (attr,) = [a for a in p["attributes"] if a["key"] == key]
        assert attr["condition"] == p["conditions"][key] == condition
        assert attr["kind"] == "rating" and attr["unit"] == unit and attr["source"] == 0
        assert attr["value"] == p["parameters"][key] == value
    parts = {}
    for kind, body, checksum in db.execute(
        "SELECT kind,body,sha FROM projection WHERE mpn=?", (name,)
    ):
        assert p["digests"][kind] == checksum
        obj = decode(body, checksum)
        assert obj["mpn"] == name and obj["format"] == 1
        assert obj["sources"][0] == table["sources"][0]["url"]
        params = obj["parameters"]
        assert params["r_ohm"] == stored and params["tolerance"] == 0.01
        assert (
            params["rated_v"] == drawing["volts"]
            and params["rated_w"] == drawing["p70"]
        )
        parts[kind] = obj, checksum
    device, source = parts["devices"]
    model, _ = parts["electrical"]
    assert (
        device["package"] == p["package"] and device["manufacturer"] == table["maker"]
    )
    assert device["pins"] == [
        dict(name=k, number=i, role="passive") for i, k in enumerate("AB", 1)
    ]
    pattern = re.fullmatch(r"chip\(([^()]+)\)", device["geometry"])
    assert pattern and [
        Decimal(v.removesuffix("mm")) * 1000 for v in pattern[1].split(",")
    ] == [gap + x, x, y, length, width]
    assert model["branches"] == [{"p": "1", "n": "2", "type": "R", "value": stored}]
    parts["standard"] = dict(
        profile="component_rating", mode="standard", standard_w=drawing["p70"],
        index_sha256=digest, revision=rev, pdf_sha256=table["sources"][0]["sha256"],
        condition="P70 standard, specified substrate",
    )
    if placed is not None:
        pkg = placed["package"]
        assert placed["mpn"] == name
        assert pkg["source"]["ref"] == f"catalog:{name} SHA256 {source}"
        proof = pkg["source"]["component"]
        assert proof["device_sha256"] == source and proof["index_sha256"] == digest
        assert proof["revision"] == rev and proof["drawing"] == table["sources"][0]
        for feature in ("layout", "manufacturing"):
            assert proof[feature] == capabilities[feature]
        assert (
            pkg["kind"] == p["package"]
            and pkg["body"] == [length, width]
            and pkg["height"] == height
        )
        assert len(pkg["lands"]) == len(pkg["sites"]) == 2
        for i, direction in enumerate((-1, 1)):
            pad = str(i + 1)
            assert pkg["sites"][i] == [
                pad,
                "AB"[i],
                "passive",
                [direction * (gap + x) // 2, 0],
                pad,
            ]
            land = pkg["lands"][pad]
            assert land["size"] == land["paste"] == [x, y]
            assert (
                land["rect"]
                and land["mask"] == [x + 100, y + 100]
                and not land.get("pth_um")
            )
    return parts


def projection(name, kind, placed=None):
    with sources() as context:
        return record(context, name, placed)[kind]


def standard(name, card, model, checksum):
    if card.get("package", "")[:1] != "R":
        return None
    with sources() as context:
        if name not in context[1]["orders"]:
            return None
        row = context[0].execute(
            "SELECT dataset FROM part WHERE mpn=?", (name,)
        ).fetchone()
        if not row or row[0] != "order_match":
            return None
        verified = record(context, name)
        assert (model, checksum) == verified["electrical"]
        assert card == verified["devices"][0]
        return verified["standard"]


def envelope(library, name):
    """The manufacturing gate supplies an explicit library, possibly outside the cwd."""
    assert library.name == "library"
    with sources(library.parent) as context:
        device, digest = record(context, name)["devices"]
        drawing = context[1]["sizes"][device["package"][1:]]
        return digest, device, [axis[2] for axis in drawing["dimensions"]]


def installed(paths):
    """Verify every indexed placement in the supplied packages, including negative controls."""
    summary = {}
    changes = {
        "catalog ref": ("source", "ref"),
        "source page": ("source", "component", "drawing", "page"),
        "stale revision": ("source", "component", "revision"),
        "index mismatch": ("source", "component", "index_sha256"),
        "device mismatch": ("source", "component", "device_sha256"),
        "layout status": ("source", "component", "layout"),
        "fabrication status": ("source", "component", "manufacturing"),
        "body length": ("body", 0),
        "height": ("height",),
        "pin polarity": ("sites", 0, 1),
        "pin position": ("sites", 0, 3, 0),
        "copper": ("lands", "1", "size", 0),
        "mask": ("lands", "2", "mask", 1),
        "paste": ("lands", "1", "paste", 1),
    }
    with sources() as context:
        for path in paths:
            placements = json.loads((path / "design.json").read_bytes())["board"][
                "parts"
            ]
            for placed in placements:
                name = placed["mpn"]
                pkg = placed["package"]
                if "component" not in pkg["source"]:
                    # Some legacy assembly cards share a part number with a
                    # projection. Resolve the actual library precedence.
                    assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,39}", name)
                    assert any(
                        (Path("library") / folder / (name + ".json")).is_file()
                        for folder in (
                            "",
                            "power/devices",
                            "system/devices",
                            "options/devices",
                            "knowledge/devices",
                        )
                    ), name
                    continue
                record(context, name, placed)
                for label, fields in changes.items():
                    trial = deepcopy(placed)
                    value = trial["package"]
                    for key in fields[:-1]:
                        value = value[key]
                    last = fields[-1]
                    value[last] = (
                        value[last] + 1 if isinstance(value[last], int) else None
                    )
                    try:
                        record(context, name, trial)
                    except AssertionError:
                        continue
                    raise AssertionError((name, label))
                summary[str(path) + "/" + placed["id"]] = name
    assert summary
    return dict(placed=summary, rejected_per_placement=list(changes))


def _require_rating(tr, placed, verified):
    """Check completeness and provenance even if every P70 field was removed."""
    name, ref = placed["mpn"], placed["id"]
    expected = verified["standard"]
    device = tr["devices"][name]
    assert device["device"] == verified["devices"][1]
    assert device["model"] == verified["electrical"][1]
    assert device.get("p70") == expected, name
    rated = expected["standard_w"]
    nominal = tr["dissipation"]["nominal"]
    assert tr["dc_p70"]["count"] == len(nominal)
    row = nominal[ref]
    assert row["limit_w"] == rated and 0 <= row["dc_w"] <= rated
    assert math.isclose(row["dc_w"] + row["margin_w"], rated, abs_tol=1e-12)
    interval = tr.get("corners", {}).get("interval")
    if interval is not None:
        peak = interval["power"][ref]
        assert peak["limit_w"] == rated
        assert 0 <= peak["peak_w"] <= rated
        assert peak["peak_w"] + 1e-12 >= row["dc_w"]


def required_ratings(paths):
    """Use in addition to the independent nodal / tolerance and artwork replays."""
    result = {}
    with sources() as context:
        for path in paths:
            live = json.loads((path / "design.json").read_bytes())
            tr = live["source"]["transfer"]
            for placed in live["board"]["parts"]:
                if "component" not in placed["package"]["source"]:
                    continue
                name, ref = placed["mpn"], placed["id"]
                verified = record(context, name, placed)
                _require_rating(tr, placed, verified)
                rejected = []
                for label, keys in [
                    ("omitted", ("devices", name, "p70")),
                    ("wrong mode", ("devices", name, "p70", "mode")),
                    ("wrong source", ("devices", name, "p70", "pdf_sha256")),
                    ("wrong nominal limit", ("dissipation", "nominal", ref, "limit_w")),
                    ("missing nominal", ("dissipation", "nominal", ref)),
                    ("wrong count", ("dc_p70", "count")),
                    ("wrong peak limit", ("corners", "interval", "power", ref, "limit_w")),
                ]:
                    if keys[0] == "corners" and "interval" not in tr.get("corners", {}):
                        continue
                    trial = deepcopy(tr)
                    node = trial
                    for key in keys[:-1]:
                        node = node[key]
                    if label in ("omitted", "missing nominal"):
                        del node[keys[-1]]
                    else:
                        node[keys[-1]] = None
                    try:
                        _require_rating(trial, placed, verified)
                    except (AssertionError, KeyError):
                        rejected.append(label)
                    else:
                        raise AssertionError((name, label))
                result[str(path) + "/" + ref] = dict(
                    mpn=name,
                    standard_w=verified["standard"]["standard_w"],
                    nominal_w=tr["dissipation"]["nominal"][ref]["dc_w"],
                    rejected=rejected,
                )
    assert result
    return result


def audit():
    counts = Counter()
    rounding = {}
    with sources() as context:
        for (name,) in context[0].execute(
            "SELECT mpn FROM part WHERE dataset='order_match' ORDER BY mpn"
        ):
            device, _ = record(context, name)["devices"]
            counts[device["package"]] += 1
            value = device["parameters"]["r_ohm"]
            code = name[8:-4]
            symbol = next(k for k in "RKM" if k in code)
            exact = Decimal(code.replace(symbol, ".")) * 1000 ** "RKM".index(symbol)
            if Decimal(str(value)) != exact:
                rounding[name] = [str(exact), value]
    assert counts
    return dict(
        index_sha256=context[2],
        series_sha256=sha(SERIES),
        packages=dict(counts),
        checked=sum(counts.values()),
        rounded=rounding,
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("enable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", nargs="*", type=Path)
    parser.add_argument(
        "--require-ratings", action="store_true",
        help="require source-backed P70 for every indexed order code in transfer reports",
    )
    args = parser.parse_args()
    if args.require_ratings and not args.packages:
        parser.error("--require-ratings needs packages")
    result = audit()
    if args.packages:
        result["installed"] = installed(args.packages)
        if args.require_ratings:
            result["ratings"] = required_ratings(args.packages)
    print(json.dumps(result, sort_keys=True))
