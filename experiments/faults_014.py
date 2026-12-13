"""Real CAM faults remain conditional. Explicit closed-world fixtures establish exact controls."""

from assembly_014 import OUT, api, base, box, check, design, save


def main():
    rows = {}

    def repair(name, d, path, candidates, rule, state="pass", infer=False):
        start = check(d)
        issues = start["issues"]
        evidence = [x for x in issues if x.get("rule") == rule]
        assert evidence, (name, issues)
        r = api(
            "repair",
            **base(d),
            allow=[path],
            variables=[dict(path=path, values=candidates, infer=infer)],
            view="full",
        )
        print(name, start["status"], "=>", r["status"], flush=True)
        assert (
            r["status"] == state
            and r["accepted"] == (state == "pass")
            and r["cold_match"]
        ), (name, r.get("trials"), r.get("report", {}).get("issues"))
        assert len(r["report"]["issues"]) < len(issues)
        assert (
            check(d)["revision"] == start["revision"]
            and check(r["design"])["issues"] == r["report"]["issues"]
        )
        rows[name] = dict(
            before=start["status"],
            fault=evidence[0],
            after=state,
            conditional=state == "unknown",
            attempts=[dict(patch=x["patch"], status=x["status"]) for x in r["trials"]],
            winner=r["edits"],
            retained=[x["a"] for x in r["report"]["issues"]],
            cold_match=r["cold_match"],
        )
        return rows[name]

    d = design("edge")
    d["case"]["top"] = 1300
    repair("lid", d, "/case/top", [1400, 9600], "A3.SPACE", "unknown", True)
    d = design("edge")
    d["case"]["openings"] = {"J1": False}
    repair("blocked_jack", d, "/case/openings/J1", [], "A3.TRAVEL", "unknown", True)
    d = design("edge")
    d["case"]["posts"] = {"H1": [4350, 4000]}
    repair("post", d, "/case/posts/H1", [], "A3.FIT", "unknown", True)
    d = design("edge")
    d["case"]["bottom"] = 700
    repair("tail", d, "/case/bottom", [3000], "A3.SPACE", "unknown", True)
    d = design("edge")
    d["objects"] = {
        "fixture": box([1000, 1000, 1900], [27625, 25375, 1750], role="component")
    }
    repair(
        "probe", d, "/objects/fixture/at", [[3300, 11000, 1750]], "A3.TRAVEL", "unknown"
    )
    d = design("edge")
    d["objects"] = {
        "aux": box([1000, 1000, 1000], [4000, 4000, 1400], role="component")
    }
    repair(
        "screw_head", d, "/objects/aux/at", [[4000, 11500, 1400]], "A3.SPACE", "unknown"
    )
    d = dict(
        objects=dict(
            tool=box([5, 5, 5], [0, 0, 0], role="plug", passive=True),
            guard=box([0.01, 30, 20], [54, 0, 0]),
        ),
        motions=dict(insert={"object": "tool", "from": [0, 0, 0], "to": [100, 0, 0]}),
    )
    r = repair("mid_path", d, "/objects/guard/at", [[54, 25, 0]], "A3.TRAVEL")
    assert (
        abs(r["fault"]["travel_um"] - 51.495) < 0.0002
        and r["fault"]["remaining_um"] > 48
    )
    d = dict(
        objects=dict(bottom=box(rotation=90, mirror="xz")),
        constraints=dict(pin1=dict(object="bottom", axis=[0, 1, 0], local_axis="x")),
    )
    repair("bottom_axis", d, "/objects/bottom/rotation", [0, 90, 180, 270], "A3.LIMIT")
    d = dict(objects=dict(a=box(tolerance=0.6), b=box(at=[3, 0, 0], tolerance=0.6)))
    assert (
        repair("tolerance", d, "/objects/b/at", [[3, 0, 0], [4, 0, 0]], "A3.SPACE")[
            "before"
        ]
        == "unknown"
    )
    d = dict(objects=dict(board=box(), chip=box(at=[5, 0, 0], quality="estimate")))
    r = check(d)
    assert r["status"] == "unknown" and r["first"]["rule"] == "A3.DATA"
    rows["missing"] = dict(
        before="unknown",
        fault=r["first"],
        after="unknown",
        action="request dimensional evidence",
    )
    model = design("bga")["model"]
    model["unit"] = "mm"
    error = api("package", model=model, error="unit")
    model["unit"] = "um"
    corrected = check(api("package", model=model))
    assert corrected["status"] == "pass"
    rows["unit"] = dict(
        before="error",
        fault=error,
        after="pass",
        action="restore original synthetic source units and regenerate",
    )
    q = design("merge")
    r = api(**q, view="full")
    assert (
        [x["status"] for x in r["branches"]] == ["pass", "pass"]
        and r["status"] == "fail"
        and not r["accepted"]
    )
    row = repair(
        "joint",
        r["design"],
        "/objects/rib/at",
        [[4850, 0, 1500], [4900, 0, 1500]],
        "A3.SPACE",
    )
    row["branches"] = r["branches"]
    d = dict(
        objects=dict(a=box(), b=box(at=[10, 0, 0])),
        motions=dict(
            board={"object": "a", "from": [14, 0, 0], "to": [0, 0, 0], "install": True},
            lid={
                "object": "b",
                "from": [0, 0, 10],
                "to": [0, 0, 0],
                "after": ["board"],
                "install": True,
            },
        ),
        sequence=["lid", "board"],
    )
    repair("order", d, "/sequence", [], "A3.ORDER", infer=True)
    q = design("repair")
    q.pop("out")
    r = api(**q, view="full")
    assert (
        r["accepted"]
        and r["metrics"]["cost_delta"] == 1
        and r["design"]["objects"]["rib"]["at"][0] == 4900
    )
    save(OUT / "faults.json", rows)
    print(len(rows), "cases")


if __name__ == "__main__":
    main()
