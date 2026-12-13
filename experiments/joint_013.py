"""Independent branch controls and energetic counterexample, plus ECO and resolution trials."""

import tempfile
from review_013 import (
    review,
    job,
    cam,
    Path,
    edit,
    branch,
    OUT,
    load,
    save,
    revision,
    decision,
)
from verify_011 import verify


def run(tmp):
    d = review(op="snapshot", base=job("edge-25"), view="document")
    source = (Path(cam("edge-25")) / "source.board").read_text("utf8")

    def add(ref, x):
        return branch(
            edit(
                "/board/part~1" + ref,
                dict(device='device("ERA6AEB104V")', placement=f"at({x}mm,28mm)"),
            ),
            *[
                edit(
                    "/board/net~1" + net,
                    sorted(d["board"]["net/" + net] + [ref + "." + str(i + 1)]),
                )
                for i, net in enumerate(["VCC", "GND"])
            ],
        )

    a, b = add("RX", 15), add("RY", 31)
    cases = []
    for upper in [0.000283, 0.000350]:
        spec = dict(
            d["input"],
            source=source,
            goals=d["input"]["goals"] + [dict(metric="current", max=upper, unit="A")],
        )
        baseline = dict(input=spec)
        results = []
        for title, left, right, n in [
            ("base", branch(), branch(), 0),
            ("A", a, branch(), 1),
            ("B", branch(), b, 1),
            ("joint", a, b, 2),
        ]:
            folder = tmp / (str(upper) + title)
            v = review(
                op="merge",
                base=baseline,
                a=left,
                b=right,
                out=folder.as_posix(),
                revision=revision(baseline),
            )
            r = decision(folder)
            snap = review(
                op="snapshot", base=(folder / "job").as_posix(), view="objects"
            )
            current = snap["metric/current"]
            expected = results[0]["current"] + n * 3.3 / 100000 if n else current
            assert abs(expected - current) < 1e-12
            assert v["accepted"] == (expected <= upper)
            if not v["accepted"]:
                assert any(x["cause"] == "current" for x in r["diagnostics"]["top"])
            results.append(
                dict(
                    branch=title,
                    current=current,
                    expected=expected,
                    accepted=v["accepted"],
                    metrics=r["solver"]["metrics"],
                    readback=verify(folder / "cam") if v["accepted"] else None,
                )
            )
        cases.append(dict(limit_a=upper, left=a, right=b, controls=results))
    sample = {}
    for name in ["edge-eco", "edge-merge", "edge-conflict", "edge-resolve"]:
        dest = tmp / name
        q = load("examples/review/" + name + ".json")
        ans = review(**dict(q, out=dest.as_posix()))
        result = decision(dest)
        assert ans["accepted"] == (name != "edge-conflict")
        sample[name] = dict(
            accepted=ans["accepted"],
            status=ans["status"],
            changes=result["changes"],
            actual=result.get("executed"),
            conflicts=result["conflicts"],
        )
        if ans["accepted"]:
            sample[name]["readback"] = verify(dest / "cam")
    # Start from the actual failing ATtiny placement. No geometry actions are authorized.
    base = {
        "path": "examples/mcu.board",
        "config": {"manufacturing": {"profile": "economy"}},
    }
    eco = dict(
        id="scope",
        base=revision(base),
        reason="audit only",
        goal="title only",
        allow=["/input/title"],
        edits=[edit("/input/title", "restricted")],
    )
    dest = tmp / "scope"
    denied = review(op="eco", base=base, eco=eco, steps=12, out=dest.as_posix())
    r = decision(dest)
    assert (
        not denied["accepted"]
        and "out of scope" in r["error"]
        and r["solver"]["candidate"]
    )
    # Allow two placements, then test the complete set of regenerated poses.
    allow = eco["allow"] + ["/board/pose~1K_R", "/board/pose~1M_C"]
    permitted = review(
        op="eco",
        base=base,
        eco=dict(eco, allow=allow),
        steps=12,
        out=(tmp / "authorized").as_posix(),
    )
    limited = permitted
    assert not limited["accepted"] and "out of scope" in limited["error"]
    allow += ["/board/pose~1D_R", "/board/pose~1M_U"]
    permitted = review(
        op="eco",
        base=base,
        eco=dict(eco, allow=allow, keep_parts=["J1", "J2", "J3"]),
        steps=12,
        out=(tmp / "placed").as_posix(),
    )
    y = decision(tmp / "placed")
    assert permitted["accepted"], permitted
    verify(tmp / "placed/cam")
    print("ECO", denied["error"], permitted["accepted"], permitted["error"])
    save(
        OUT / "joint.json",
        dict(
            merges=cases,
            examples=sample,
            scope=dict(
                blocked=denied["error"],
                partial_scope=limited["error"],
                unapproved=r["regenerated"],
                authorized=permitted["accepted"],
                allow=allow,
                actual=y.get("executed"),
                error=y.get("error"),
            ),
        ),
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        run(Path(work))
