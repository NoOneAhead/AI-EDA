"""Verify the same physical, electrical and edit contracts through nested modules."""

from copy import deepcopy
from hashlib import sha256
from common_024 import enc, read, save
import hardware_037
import module_catalog as catalog
import module_ranges as ranges
import module_readback as reader
import module_trials as trials


def inputs():
    from pathlib import Path

    def example(name):
        return read(Path("examples/composition") / f"{name}.json")

    cases = {}
    edits = {}

    def variant(name, parent, *changes):
        edits[name] = (parent, list(changes))
        cases[name] = trials.patched(cases[parent], changes)

    def set_value(id, param, value):
        return dict(op="set", id=id, param=param, value=value)

    for key in ("divider", "passive"):
        q = example(key)
        for x in q["brief"]["instances"]:
            if x.get("module") == "header":
                x["module"] = "edge"
        cases[key] = q
    q = example("passive")
    for x in q["brief"]["instances"]:
        if x.get("module") == "rc":
            x["module"] = "rc_series"
    cases["pair"] = q
    variant("asymmetric", "pair", set_value("fa", "stages", 2))
    variant("both", "asymmetric", set_value("fb", "stages", 2))
    variant("fast", "both", set_value("fb", "resistor", "CRCW08051K00FKEA"))
    q = example("powered-filter")
    parts = q["brief"]["instances"]
    parts.remove(next(p for p in parts if p["id"] == "shaper"))
    stage = next(p for p in parts if p["id"] == "buffer")
    stage["module"] = "filtered_buffer"
    stage["requires"] = "=1.0.0"
    stage["bind"]["IN"] = "AIN"
    cases["active"] = q
    profile = q["brief"]["electrical"]["ac"]
    limits = [[-1, 0], [-8, -4], [-36, -29]]
    ac = [dict(p, gain_db=limit) for p, limit in zip(profile, limits, strict=True)]
    variant(
        "cascade",
        "active",
        set_value("buffer", "stages", 2),
        dict(op="constrain", electrical=dict(ac=ac)),
    )
    q = example("bus")
    parts = q["brief"]["instances"]
    parts.remove(next(p for p in parts if p["module"] == "termination"))
    phy = next(p for p in parts if p["module"] == "rs485")
    phy["module"] = "rs485_port"
    cases["segment"] = q
    variant("terminated", "segment", set_value("phy", "termination", "120R"))
    variant("replaced", "terminated", set_value("phy", "driver", "THVD1450DR"))
    return cases, edits


def misses(cases):
    return {
        "count": ("pair", [dict(op="set", id="fb", param="stages", value=3)]),
        "resistor": (
            "pair",
            [dict(op="set", id="fa", param="resistor", value="INVALID")],
        ),
        "units": (
            "active",
            [
                dict(
                    op="set", id="buffer", param="stages", value=dict(value=2, unit="V")
                )
            ],
        ),
        "gain": (
            "cascade",
            [
                dict(
                    op="constrain",
                    electrical=dict(ac=cases["active"]["brief"]["electrical"]["ac"]),
                )
            ],
        ),
        "tomid": ("asymmetric", [dict(op="bind", id="fb", port="OUT", net="BIN")]),
        "driver": (
            "segment",
            [dict(op="set", id="phy", param="driver", value="missing")],
        ),
        "alias": ("terminated", [dict(op="bind", id="phy", port="A", net="B")]),
        "end": (
            "terminated",
            [dict(op="set", id="phy", param="termination", value="1k")],
        ),
    }


def plan():
    cases, edits = inputs()
    denials = misses(cases)
    parent, changes = denials.pop("gain")
    return cases, edits, {"gain": (parent, changes, "E_MODULE_LIMIT")}, denials


def negative(root, api, cases, denials, exe=None):
    plan = read(root / "freeze.json")
    rejected = {}
    for k, (parent, changes) in denials.items():
        base = root / parent
        attempt = trials.patched(cases[parent], changes)
        path = root / "refused" / k
        if exe:
            report = catalog.blocked(exe, attempt, path, api, hardware_037.tokenizer())
            save(path.with_suffix(".json"), report)
        report = read(path.with_suffix(".json"))
        digest = sha256(enc(attempt)).hexdigest()
        assert (
            report["input_sha256"] == plan["negative"][k] == digest
            and not path.exists()
        )
        reply = report["reply"]
        assert not reply.get("artifacts") and reply["status"] == "error"
        code = reply["code"]
        assert code in ("E_SYSTEM", "E_HDI") and reply["error"].startswith(code + " ")
        step = {
            "from": read(base / "package/receipt.json")["revision"],
            "changes": changes,
        }
        out = root / "refused" / (k + "-edit.json")
        trials._reject_preview(
            base,
            step,
            out,
            plan["frozen"],
            api,
            exe,
            target=None,
            expected=reply["error"],
        )
        rejected[k] = reply["error"]
    return rejected


def study(root, api, exe):
    cases, edits, controls, denials = plan()
    ranges.execute(
        root,
        api,
        exe,
        cases,
        edits,
        controls,
        nested=True,
        negative={
            k: sha256(enc(trials.patched(cases[parent], changes))).hexdigest()
            for k, (parent, changes) in denials.items()
        },
    )
    negative(root, api, cases, denials, exe)
    daily(root, api, cases, edits, exe)
    assert read(root / "freeze.json")["frozen"] == api.fingerprint(exe)
    return audit(root, api)


def integrity(root, cases):
    """Keep the copper intact while falsifying a single level of the hierarchy."""
    pkg = root / "cascade" / "package"
    saved = read(pkg / "design.json")
    first = "root/buffer[0]/filter[0]/first[0]"
    series = "root/buffer[0]/filter[0]"
    item = "buffer_rc_first_R1"
    bad = [
        (["hierarchy", "lock", "rc", "version"], "1.0.9"),
        (["hierarchy", "lock", "rc_series", "digest"], "0" * 64),
        (["hierarchy", "lock", "filtered_buffer", "digest"], "0" * 64),
        (["hierarchy", "instances", first, "nets", "OUT"], "AOUT"),
        (["hierarchy", "instances", series, "parameters", "stages"], 1),
        (["hierarchy", "instances", series, "nets", "TAP"], "GND"),
        (["hierarchy", "instances", "orphan"], {}),
        (["owner", item], series),
        (["identity", item], series + "/R1"),
        (["bom", item, "mpn"], "CRCW08051K00FKEA"),
        (["bom", item, "zone"], "elsewhere"),
        (["bom", item, "pins"], {}),
        (["bypass", -1, 1], "ldo_U2.IN"),
    ]
    reader.declarations(cases["cascade"]["brief"], saved)
    for fields, value in bad:
        damaged = deepcopy(saved)
        o = damaged["source"]["composition"]["ir"]
        for k in fields[:-1]:
            o = o[k]
        o[fields[-1]] = value
        assert damaged != saved
        try:
            reader.declarations(cases["cascade"]["brief"], damaged)
        except AssertionError:
            continue
        raise AssertionError(fields)
    return len(bad)


def effects(root):
    from math import isclose

    def board(key):
        return read(root / key / "package/design.json")

    def transfer(key):
        return board(key)["source"]["transfer"]

    def branch(netlist, prefix):
        return {
            k: sorted(t for t in v if t.startswith(prefix))
            for k, v in netlist.items()
            if any(t.startswith(prefix) for t in v)
        }

    fa = branch(board("asymmetric")["schematic"]["nets"], "fa_")
    fb = branch(board("both")["schematic"]["nets"], "fb_")
    assert fa == branch(board("both")["schematic"]["nets"], "fa_")
    assert set(fa) & set(fb) == {"GND"} and len(fa) == len(fb) == 4
    assert board("both")["schematic"]["nets"] == board("fast")["schematic"]["nets"]
    assert (
        board("terminated")["schematic"]["nets"]
        == board("replaced")["schematic"]["nets"]
    )
    for k in ("terminated", "replaced"):
        line = board(k)["schematic"]
        assert line["bom"]["phy_end_RT"] == "CRCW0805120RFKEA"
        for n, pin in [("A", "1"), ("B", "2")]:
            assert "phy_end_RT." + pin in line["nets"][n]
    assert "phy_end_RT" not in board("segment")["schematic"]["bom"]
    for key, driver in [
        ("segment", "THVD1410DR"),
        ("terminated", "THVD1410DR"),
        ("replaced", "THVD1450DR"),
    ]:
        assert board(key)["schematic"]["bom"]["phy_line_U3"] == driver
    old, new = transfer("active"), transfer("cascade")
    assert isclose(old["dc_v"], new["dc_v"], abs_tol=1e-6)
    gain = {
        k: next(x["gain_db"] for x in v["ac"] if x["hz"] == 10000)
        for k, v in [("active", old), ("cascade", new)]
    }
    assert gain["active"] - gain["cascade"] > 12
    return gain


def daily(root, api, cases, edits, exe=None):
    """Recount actual five-command MCP sessions and match the detailed edit proof."""
    import module_confirm as confirm
    from module_review_cost import Record, capture

    plan = read(root / "freeze.json")
    bpe = hardware_037.tokenizer() if plan["tokenizer"] else None
    totals = []
    for k, (parent, changes) in edits.items():
        path = root / k / "edit"
        original = read(root / parent / "package/receipt.json")
        final = read(path / "cold/receipt.json")
        args = (cases[parent], changes, read(path / "session.json"), original, final)
        if exe:
            assert api.fingerprint(exe) == plan["frozen"]
            with capture(exe, path, "brief") as live:
                confirm.aligned(live, "follow", *args)
        record = Record(path, "brief", bpe)
        confirm.aligned(record, "follow", *args)
        record.done()
        assert len(record.rows) == 5
        totals.extend(record.rows)
    cost = api.pipe_cost(totals)
    if exe:
        save(root / "daily.json", cost)
    assert cost == read(root / "daily.json")
    return cost


def prior(root):
    """An earlier checker stopped on non-leaf instances. Its raw packages stay unchanged."""
    from common_024 import sha

    old = read(root / "prior.json")
    assert old["source"] == "experiments/module_readback.py"
    assert old["commit"] == "4e7a91e1d67051259555f96dcb67812f92160b3f"
    assert (
        old["sha256"]
        == "352f7680c22209141dfe39394b1ede69320f4eaf66a910667d9bd53c12a95179"
    )
    assert set(old["failed"]) == {"divider", "passive"}
    for name, evidence in old["failed"].items():
        path = root / name / "package/receipt.json"
        assert evidence == dict(
            revision=read(path)["revision"],
            receipt_sha256=sha(path),
            function="_leaves",
            line=144,
            exception="AssertionError",
        )
    return sorted(old["failed"])


def audit(root, api):
    cases, edits, controls, denials = plan()
    report = ranges.verify(root, api, cases, edits, controls)
    assert all(
        len(v) == 6 and set(v.values()) == {"PASS"} for v in report["checks"].values()
    )
    report["rejected"] = negative(root, api, cases, denials)
    if (root / "prior.json").exists():
        report["previous_rejections"] = prior(root)
    report["brief"] = daily(root, api, cases, edits)
    report["tampered"] = integrity(root, cases)
    report["nominal_gain_10khz_db"] = effects(root)
    return report
