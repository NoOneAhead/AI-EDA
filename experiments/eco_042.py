"""Cold physical ECO replay on three public briefs, including genuine held upstream cases."""

from argparse import ArgumentParser
from collections import Counter
from common_024 import EXE, Path, deepcopy, enc, read, run, save, sha
from hashlib import sha256
import json

SCENARIOS = [(5, "R1", -600), (9, "RB0", -600), (1, "R1", 400)]
PUBLIC = Path("examples/acceptance/public.json")


def original(k, briefs):
    if briefs:
        return read(briefs / str(k) / "review.json")
    row = next(v for v in read(PUBLIC)["projects"] if v["id"] == k)
    return run(
        dict(
            op="hardware_brief",
            text=row["requirement"],
            size_mm=row["size_mm"],
            layers=row["layers"],
            stage="review",
            detail=True,
        ),
        strict=False,
    )


def legacy(folder, prev, edits):
    original = {k: prev[k] for k in ("key", "board", "routes")}
    rev = sha256(
        json.dumps(
            [prev["key"], prev["routes"]], sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()
    rows = []
    for n in (1, 5000):
        q = dict(
            op="patch",
            previous=original,
            revision=rev,
            edits=edits,
            detail=True,
            board_limit=n,
        )
        v = run(q, strict=False)
        save(folder / f"legacy-{n}.json", v)
        assert "error" not in v, v.get("error")
        # The old solver may retry the entire board with a fresh limit.
        rows.append(
            dict(
                limit=n,
                selected=v["selected"],
                reports=len(v["reports"]),
                selected_expanded=v["expanded"],
                attempt_expanded=[t["expanded"] for t in v["reports"]],
                ok=v["ok"],
                retained=v["retained"],
                open=v["open"],
            )
        )
    return rows


def move(x, name, dx):
    original = next(p for p in x["board"]["parts"] if p["id"] == name)
    a, b = original["at"]
    return dict(op="move", id=name, at=[a + dx, b])


def check_local(prev, edits, result):
    after = result["candidate"]
    expected = deepcopy(prev["board"])
    affected = set()
    for edit in edits:
        p = next(v for v in expected["parts"] if v["id"] == edit["id"])
        p["at"] = edit["at"]
        affected.update(p["bind"].values())
    assert expected == after["board"]
    same = 0
    old = 0
    fixed = 0
    changed_vias = 0
    log = result["change"]
    for orig, new in zip(prev["routes"], after["routes"], strict=True):
        assert orig["net"] == new["net"] and orig["probe"] == new["probe"]
        if orig["net"] not in affected:
            assert orig == new
        same += int(orig == new)
        old += len(orig["lines"])
        count = Counter(enc(s) for s in orig["lines"]) & Counter(
            enc(s) for s in new["lines"]
        )
        fixed += sum(count.values())
        for a, b in zip(orig["vias"], new["vias"], strict=True):
            assert dict(a, at=b["at"]) == b
            changed_vias += int(a != b)
    assert same == log["retained"] and changed_vias == log["vias_moved"]
    assert old == log["segments_old"] and fixed == log["segments_retained"]
    assert (
        sum(v["expanded"] for v in log["details"])
        == result["expanded"]
        <= result["budget"]
    )
    assert set(log["touched"]) == affected
    assert prev["contacts"] == after["contacts"] and result["contacts_preserved"]
    assert not result["qualified"] and not result["release"] and not result["measured"]


def cold(folder, k, d, candidate, result, cam):
    b = candidate["board"]
    routes = candidate["routes"]
    check = dict(op="check", board=b, routes=routes)
    if "link" in d:
        check["link"] = d["link"]
    snap = run(check)
    save(folder / "cold-check.json", snap)
    assert snap["ok"] and not snap["open"]
    if k == 5:
        assert result["link_ok"] and candidate["verification"]["link"]["ok"]
        assert d["link"]["full_trunk"]
    data = deepcopy(d)
    data.get("solution", data)["board"] = b
    routing = data.get("solution", data.get("result"))
    routing["routes"] = routes
    for current in (data, routing):
        if "key" in current:
            current["key"] = candidate["key"]
    if isinstance(routing.get("coupled"), list):
        routing["coupled"] = snap["coupled"]
        # The parent copper must no longer be accepted as the child.
        parent = d.get("solution", d.get("result"))
        if "key" in parent and routing["key"] != parent["key"]:
            wrong = deepcopy(data)
            wrong.get("solution", wrong.get("result"))["key"] = parent["key"]
            rejected = run(
                dict(
                    op="fabrication_review", design=wrong, fixture=candidate["fixture"]
                )
            )
            assert not rejected["ok"] and "upstream" in rejected["holds"]
            save(folder / "foreign-key.json", rejected)
    q = dict(
        op="fabrication_review", design=data, fixture=candidate["fixture"], detail=True
    )
    export = folder / "cam" if cam and result["ok"] else None
    check = run(q, export, strict=False)
    save(folder / "cold-fabrication.json", check)
    assert check["ok"] == result["ok"] and check["holds"] == result["holds"]
    assert (
        check["candidate"]["routes"] == routes
        and check["candidate"]["contacts"] == candidate["contacts"]
    )
    assert check["power"] == result["review"]["power"]
    assert check["artifact"].get("manifest_sha256") == result["artifact"]
    assert check["assembly"]["binding"] == "exact"
    if not export:
        assert not (folder / "cam").exists()
        return None
    from cam_022 import verify

    lib = read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")
    audit = verify(export, b, routes, lib)
    assert audit["status"] == "consistent" and audit["nets"] == len(routes)
    assert sha(export / "manifest.json") == result["artifact"]
    if k == 5:
        import readback_034 as reader

        # Reader reconstructs all conductors from films and holes, without using route seeds.
        logic = {key: d[key] for key in ("bom", "nets", "nc")}
        save(
            folder / "no-routes.json",
            dict(board=b, schematic=logic, fixture=candidate["fixture"]),
        )
        independent = reader.audit(export, folder / "no-routes.json")
        save(folder / "independent.json", independent)
        assert not independent["access"]["missing_dedicated"]
        actual = {x["net"]: (tuple(x["at"]), x["layer"]) for x in candidate["contacts"]}
        reconstructed = {
            x["net"]: (tuple(x["point"]), x["face"])
            for x in independent["access"]["dedicated"]
        }
        assert actual == reconstructed
        audit["route_free_contacts"] = len(actual)
    return audit


def undo(t, c):
    return dict(
        t,
        action="undo",
        base_revision=t["revision"],
        revision=c["revision"],
        candidate=c["candidate"],
    )


def faults(folder, t, c):
    errors = {}

    def deny(name, q, expected):
        v = run(q, strict=False)
        save(folder / f"{name}.json", v)
        message = v.get("error", v.get("rejection", ""))
        assert not v.get("ok") and expected in message, (name, message)
        if "error" not in v:
            assert v["revision"] == t["revision"] and not v["updated"]
            assert v["expanded"] <= q["budget"]
            same = v["current"]
            assert all(
                same[k] == t["previous"][k]
                for k in ("board", "routes", "contacts", "key")
            )
        errors[name] = message

    p = t["previous"]
    deny("zero", dict(t, budget=0), "budget")
    deny("one", dict(t, budget=1), "budget")
    deny("old_revision", dict(t, revision=c["revision"]), "baseline")
    deny("courtyard", dict(t, edits=[move(p, "R1", 400)]), "courtyard")
    deny("paired", dict(t, edits=[move(p, "D1", 100)]), "protected")
    deny("duplicate", dict(t, edits=t["edits"] * 2), "repeated")
    deny(
        "batch_rollback", dict(t, edits=t["edits"] + [move(p, "D1", 100)]), "protected"
    )
    deny("unknown", dict(t, edits=[dict(t["edits"][0], id="absent")]), "unknown")
    fake = deepcopy(t)
    fake["previous"]["routes"][0]["lines"].append([[1, 1], [2, 2], 1])
    deny("route_key_unchanged", fake, "witness routes")
    fake = deepcopy(t)
    fake["previous"]["contacts"][0]["at"][0] += 1
    deny("contact", fake, "witness contacts")
    fake = deepcopy(t)
    fake["previous"]["fixture"]["tip_um"] += 2
    deny("fixture", fake, "witness fixture")
    fake = deepcopy(t)
    fake["design"]["link"]["max_delay_ps"] += 1
    deny("relaxed", fake, "baseline")
    fake = deepcopy(undo(t, c))
    fake["candidate"]["routes"][0]["lines"].append([[1, 1], [2, 2], 1])
    deny("undo_forged", fake, "witness routes")
    deny("undo_stale", dict(undo(t, c), base_revision=c["revision"]), "baseline")
    deny("undo_head", dict(undo(t, c), revision=t["revision"]), "candidate")
    return errors


def main(out, briefs, cam):
    out.mkdir(parents=True, exist_ok=False)
    report = dict(
        engine=sha(EXE),
        public=sha(PUBLIC),
        cases={},
        qualified=False,
        measured=False,
        release=False,
    )
    for k, id, dx in SCENARIOS:
        folder = out / str(k)
        review = original(k, briefs)
        d = review["design"]
        p = review["review"]["candidate"]
        q = dict(op="route_eco", action="snapshot", design=d, previous=p)
        save(folder / "base.json", q)
        old = run(q)
        assert old["ok"] and old["key"] == p["key"]
        save(folder / "snapshot.json", old)
        edits = [move(p, id, dx)]
        earlier = legacy(folder, p, edits)
        t = dict(
            q,
            action="preview",
            revision=old["revision"],
            edits=edits,
            budget=5000,
            detail=True,
        )
        save(folder / "request.json", t)
        v = run(t)
        save(folder / "preview.json", v)
        check_local(p, edits, v)
        audit = cold(folder, k, d, v["candidate"], v, cam)
        entry = {
            z: v[z]
            for z in (
                "status",
                "holds",
                "revision",
                "expanded",
                "change",
                "local_us",
                "elapsed_us",
                "artifact",
                "link_ok",
            )
        }
        entry.update(
            legacy=earlier,
            base_sha256=sha(folder / "base.json"),
            edits=edits,
            cam=audit,
        )
        if k == 1:
            assert not v["ok"] and not v["updated"] and v["revision"] == old["revision"]
            assert "upstream" in v["holds"] and "power_or_thermal" in v["holds"]
        else:
            assert v["ok"] and v["updated"] and v["revision"] != old["revision"]
            back = run(undo(t, v))
            save(folder / "undo.json", back)
            assert (
                back["ok"]
                and not back["updated"]
                and back["revision"] == old["revision"]
            )
            assert all(
                back["current"][z] == p[z]
                for z in ("board", "routes", "contacts", "key")
            )
            entry["undo"] = back["status"]
        report["cases"][str(k)] = entry
        print(k, v["status"], v["change"]["retained"], v["expanded"], flush=True)
        if k == 5:
            small = run(dict(t, detail=False))
            assert (
                "candidate" not in small
                and small["revision"] == v["revision"]
                and len(enc(small)) < 2048
            )
            entry["compact_bytes"] = len(enc(small))
            report["negative"] = faults(folder / "fault", t, v)
        save(out / "summary.json", report)


if __name__ == "__main__":
    ap = ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--briefs", type=Path)
    ap.add_argument("--cam", action="store_true")
    args = ap.parse_args()
    main(args.out, args.briefs, args.cam)
