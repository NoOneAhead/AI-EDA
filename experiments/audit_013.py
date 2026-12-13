"""Independent design-edit oracles. No expected values come from the semantic diff."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import random
import re
import shutil
from review_013 import (
    review,
    EXE,
    OUT,
    Path,
    revision,
    tempfile,
    subprocess,
    sha,
    save,
    load,
    job,
    cam,
    edit,
    time,
    json,
)


def trials():
    base = Path("examples/filter.board").read_text("utf8")

    def board(code):
        return {"source": code}

    a = board(base)
    for k in range(1, 13):
        yield (
            f"passive-value-{k}",
            "part/R1",
            a,
            board(base.replace('"1k"', f'"{10 + k}k"', 1)),
            {},
        )
    for k in range(4):
        yield (
            f"placement-{k}",
            "place/R1",
            a,
            board(base.replace("12mm, 18mm", f"{13 + k}mm, 18mm")),
            {},
        )
    for angle in [90, 180, 270]:
        yield (
            f"rotation-{angle}",
            "place/R2",
            a,
            board(base.replace("at(12mm, 16mm)", f"at(12mm, 16mm) | rotate({angle})")),
            {},
        )
    for field, val in zip(
        ["width", "gap", "edge", "via", "drill", "grid"],
        ["0.3", "0.3", "0.5", "0.7", "0.35", "0.1"],
    ):
        y = re.sub(rf"\b{field}=[\d.]+mm", field + "=" + val + "mm", base)
        yield "rule-" + field, "rule/routing", a, board(y), {}
    for k, change in enumerate(
        [
            ("R1.1", "R1.2"),
            ("C2.1", "C2.2"),
            ("J1.1", "J1.2"),
            ("J2.1", "J2.2"),
            ("TP1.1", "TP2.1"),
            ("R1.2", "C2.1"),
        ]
    ):
        x, z = change
        y = base.replace(x, "ZZ.8").replace(z, x).replace("ZZ.8", z)
        yield f"swap-{k}", "pin/", a, board(y), {}
    for x in ["IN1", "IN2", "GND", "OUT1", "OUT2", "R1", "C1", "TP2", "J2", "R2"]:
        target = "ALT" + x
        yield (
            "rename-" + x,
            "rename:" + x + ":" + target,
            a,
            board(base.replace(x, target)),
            {},
        )
    for i in range(6):
        lines = base.splitlines()
        indices = [j for j, s in enumerate(lines) if " = part(" in s]
        parts = [lines[j] for j in indices]
        random.Random(i).shuffle(parts)
        for j, x in zip(indices, parts):
            lines[j] = x
        yield f"order-{i}", "same", a, board("\n".join(lines)), {}
    for i, x in enumerate(
        [
            base + "\n# Owner comment",
            base.replace(" = ", "  =   "),
            base.replace(", ", ","),
            base.replace("[J1.1, R1.1]", "[R1.1,J1.1]"),
            base.replace("\n", "\r\n"),
        ]
    ):
        yield "format-" + str(i), "same", a, board(x), {}

    def route(segments, via=(), width=200):
        return dict(
            routes=dict(routes={"A": dict(width_um=width, segments=segments, vias=via)})
        )

    old = route([[0, 0, 10000, 0, 1]])
    for i in [1, 100, 2000, 4000, 7500, 9999]:
        yield (
            f"collinear-{i}",
            "same",
            old,
            route([[i, 0, 0, 0, 1], [10000, 0, i, 0, 1]]),
            {},
        )
    for i in [1, 10, 100, 300]:
        yield f"same-length-{i}", "route/A", old, route([[0, i, 10000, i, 1]]), {}
    yield "trace-alt-layer", "route/A", old, route([[0, 0, 10000, 0, 2]]), {}
    yield "trace-width", "route/A", old, route([[0, 0, 10000, 0, 1]], width=300), {}
    yield "via", "via/A", old, route([[0, 0, 10000, 0, 1]], [[10000, 0]]), {}

    def data(k, v):
        return dict(data={k: v})

    for k, x, y in [
        ("rated_v", 25, 16),
        ("hard", True, False),
        ("voltage_range", [3.0, 5.5], [3.2, 5.2]),
        ("temp", [-20, 70], [0, 60]),
        ("required_tests", ["GND", "SDA"], ["GND"]),
        ("corners", [1, 2, 3, 4], [1, 2, 3]),
        ("axes", ["R", "C"], ["C"]),
        ("denominator", 7, 6),
        ("frequencies", [1, 10, 100, 1000], [1, 100]),
        ("samples", 100, 20),
        ("model", "measured_curve", "ideal"),
        ("datasheet", "rev1", "rev2"),
        ("status", "fail", "pass"),
        ("status", "unknown", "pass"),
        ("revision", "active", "stale"),
        ("unit_price", "1.05", None),
        ("price", None, 0),
        ("price", 0.15, 0),
        ("shortages", ["missing"], []),
        ("lifecycle", "active", "NRND"),
        ("pinout", dict(p1="IN", p2="OUT"), dict(p1="OUT", p2="IN")),
        ("tolerance", 0.001, 0.01),
        ("evidence_hash", "a", "b"),
        ("stimulus", 1, 0.45),
        ("coverage_ppm", 999000, 500000),
        ("required_probes", ["D+", "D-"], ["D+"]),
        ("power_rating", 1, 0.25),
        ("case", dict(hard=True, min=50), dict(hard=False, min=25)),
    ]:
        yield "risk-" + k + "-" + str(x), "risk", data(k, x), data(k, y), {}
    for k, x, y in [
        ("bom", {"M1": 2}, {"M1": 3}),
        ("panel", 2, 4),
        ("budget", 100, 125),
        ("stock", 30, 15),
        ("mpn", "A", "B"),
        ("firmware", ["SPI"], ["UART"]),
        ("module", "gain", "limiter"),
        ("purchases", dict(a=2, b=3), dict(a=4, b=1)),
        ("holes", [], [[1, 2]]),
        ("quantity", 100, 50),
    ]:
        yield "property-" + k, "data/" + k, data(k, x), data(k, y), {}
    for k in [2, 4]:
        raw = (Path(cam(f"adc-{k}")) / "source.board").read_text("utf8")
        lines = raw.splitlines()
        indices = [j for j, s in enumerate(lines) if " = device(" in s]
        for j, y in zip(indices, reversed([lines[j] for j in indices])):
            lines[j] = y
        yield f"channel-order-{k}", "same", board(raw), board("\n".join(lines)), {}
        y = re.sub(r"\bCH(\d+)_", r"UNIT\1_", raw)
        yield f"channel-structure-{k}", "channels:" + str(k), board(raw), board(y), {}
    yield (
        "historical-blob",
        "same",
        dict(git="v0.12.0", path="examples/filter.board"),
        "examples/filter.board",
        {},
    )
    yield "same-net-fill", "film/B_Cu.gbr", cam("edge-25"), cam("edge-50"), {}
    yield "test-removal", "test/", cam("edge-100"), cam("stock-capacitor"), {}
    yield (
        "intent",
        "requirement/channels",
        "examples/jobs/adc-1.json",
        "examples/jobs/adc-2.json",
        {},
    )
    yield (
        "divider",
        "part/",
        str(next(Path("output/v0.9.0/sensor_gain").glob("*/source.board"))),
        str(next(Path("output/v0.10.0/reference").glob("*/source.board"))),
        {},
    )


def one(case):
    name, expect, a, b, q = case
    r = review(base=a, candidate=b, view="full", **q)
    changes = r["changes"]
    same = r["equivalence"]["semantic"] == "equivalent"
    if expect == "same":
        ok = same
    elif expect.startswith("rename:"):
        _, x, y = expect.split(":")
        ok = same and any(
            v["kind"] == ["renamed"]
            and v.get("from", "").endswith("/" + x)
            and v["object"].endswith("/" + y)
            for v in changes
        )
    elif expect == "risk":
        ok = bool(r["summary"]["blocking"])
    elif expect.startswith("channels:"):
        expected = int(expect.split(":")[1])
        groups = r["channels"]["after"]["groups"]
        ok = len(groups) == 1 and len(next(iter(groups.values()))) == expected
    else:
        ok = not same and any(x["object"].startswith(expect) for x in changes)
    return dict(
        name=name,
        expect=expect,
        ok=ok,
        semantic=r["equivalence"]["semantic"],
        changes=len(changes),
        ambiguous=r["summary"]["ambiguous"],
        issues=sorted({i["code"] for i in r["issues"]}),
    )


def cam_permutation(temp):
    src = Path(cam("edge-25"))
    alt = temp / "reordered"
    shutil.copytree(src, alt)
    f = alt / "B_Cu.gbr"
    text = f.read_text("ascii")
    prefix, body = text.split("G01*\n")
    chunks = re.findall(r"D\d+\*\n(?:X.*\n)+", body)
    assert "".join(chunks) + "M02*\n" == body
    f.write_text(
        prefix + "G01*\n" + "".join(reversed(chunks)) + "M02*\n",
        encoding="ascii",
        newline="\n",
    )
    m = load(alt / "manifest.json")
    m["sha256"][f.name] = sha(f)
    save(alt / "manifest.json", m)
    r = review(op="equivalence", base=src.as_posix(), candidate=alt.as_posix())
    assert (
        r["manufacturing_image"] == "equivalent"
        and r["semantic"] == "equivalent"
        and not r["text"]
    )
    f.write_text(
        prefix + "G01*\n" + "".join(chunks[:-1]) + "M02*\n",
        encoding="ascii",
        newline="\n",
    )
    review(base=src.as_posix(), candidate=alt.as_posix(), fail=True)
    m["sha256"][f.name] = sha(f)
    save(alt / "manifest.json", m)
    r = review(base=src.as_posix(), candidate=alt.as_posix(), view="full")
    assert (
        r["summary"]["blocking"] > 0
        and r["geometry"]["files"][f.name]["same_geometry_set"] is False
    )
    return dict(permutation=True, deleted_stroke=True, rehash_disagreement=True)


def protections(temp):
    out = temp / "evidence"
    src = job("tiny-economy")
    result = review(
        op="revalidate", base=src, revision=revision(src), out=out.as_posix()
    )
    assert result["accepted"], result
    q = dict(
        op="evidence", base=src, dir=out.as_posix(), trusted_digest=result["record"]
    )
    assert review(**q, cold=True)["cold"]["match"]
    assert review(**dict(q, trusted_digest="untrusted"))["validity"] == "unverified"
    assert not review(**dict(q, base=job("tiny-fine")))["reused"]
    path = out / "receipt.json"
    data = load(path)
    data["result"]["dfm"] = 55
    save(path, data)
    assert not review(**q)["reused"]
    review(**dict(q, trusted_digest=sha(path)), fail=True)
    ledger = (temp / "ledger").as_posix()
    a = dict(data={"temperature": [-20, 70]})
    bad = dict(data={"temperature": [5, 55]})
    history = []
    for n, v in enumerate([bad, bad, a, bad]):
        r = review(op="record", dir=ledger, base=a, candidate=v, revision=n)
        history.append(next(iter(r["events"].values())))
    assert history == ["new", "existing", "resolved", "reopened"]
    file = Path(ledger) / "00000003.review"
    h = load(file)
    h["body"] = h["body"].replace("resolved", "changed")
    h["digest"] = hashlib.sha256(h["body"].encode()).hexdigest()
    save(file, h)
    review(op="review_status", dir=ledger, fail=True)
    ledger = (temp / "race").as_posix()
    task = dict(
        base=revision(src),
        role="layout",
        locks=["/board/part~1D_R"],
        read=["/board/part~1D_R"],
        deny=[],
        allow=["/board/part~1D_R"],
        contract={},
    )
    q = dict(
        op="workspace",
        action="assign",
        id="layout-1",
        dir=ledger,
        base=src,
        revision=0,
        task=task,
    )
    review(**q)
    candidate = dict(
        q,
        action="submit",
        revision=1,
        patch=[edit("/board/part~1D_R/device", 'part("R0805","6.8k")')],
    )

    def submit(_):
        return subprocess.run(
            [EXE, "review", "-"],
            input=json.dumps(candidate).encode(),
            capture_output=True,
        ).returncode

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(pool.map(submit, range(2)))
    assert codes == [0, 1], codes
    review(**candidate, fail=True)
    state = review(op="review_status", dir=ledger)
    assert state["queued"] == 1 and state["rev"] == 2
    # Interrupt an expensive candidate, verify that the parent and the visible publication are intact.
    root = job("probe-stm32")
    base = revision(root)
    dest = temp / "pending"
    req = dict(op="revalidate", revision=base, base=root, out=dest.as_posix())
    proc = subprocess.Popen(
        [EXE, "review", "-"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    proc.stdin.write(json.dumps(req).encode())
    proc.stdin.close()
    start = time.monotonic()
    while time.monotonic() - start < 10 and not list(
        temp.glob(".review-*/job/revisions/00000001.json")
    ):
        time.sleep(0.02)
    pending = list(temp.glob(".review-*/job/revisions/00000001.json"))
    assert pending and proc.poll() is None
    proc.kill()
    proc.wait()
    assert not dest.exists() and revision(root) == base
    recovered = review(op="review_status", dir=ledger)
    assert recovered == state
    retry = review(**req)
    assert retry["accepted"] and revision(root) == base
    assert load(dest / "decision.json")["cold"]["match"]
    return dict(
        cold_restart_verified=True,
        concurrent_exit=codes,
        queued=state["queued"],
        history=history,
        old_parent_rejected=True,
        foreign_evidence_rejected=True,
        receipt_rehash_rejected=True,
        checkpoint_interrupt=True,
        recovery="no partial publication; old review head intact; restart isolated candidate",
    )


def main():
    rows = [one(c) for c in trials()]
    stats = {}
    for k, subset in {
        "all": rows,
        "equal": [
            r
            for r in rows
            if r["expect"] == "same" or r["expect"].startswith("rename:")
        ],
        "identity": [r for r in rows if r["expect"].startswith("rename:")],
        "changed": [
            r
            for r in rows
            if r["expect"] != "same" and not r["expect"].startswith("rename:")
        ],
        "guards": [r for r in rows if r["expect"] == "risk"],
        "pins": [r for r in rows if r["expect"] == "pin/"],
    }.items():
        stats[k] = {
            "n": len(subset),
            "correct": sum(r["ok"] for r in subset),
            "ambiguous": sum(r["ambiguous"] > 0 for r in subset),
        }
    print(stats, [r["name"] for r in rows if not r["ok"]])
    with tempfile.TemporaryDirectory() as tmp:
        extra = cam_permutation(Path(tmp))
        protected = protections(Path(tmp))
    save(
        OUT / "audit.json", dict(stats=stats, rows=rows, cam=extra, integrity=protected)
    )
    assert (
        len(rows) >= 112
        and stats["all"]["correct"] == stats["all"]["n"]
        and stats["guards"]["correct"] == stats["guards"]["n"]
        and stats["pins"]["correct"] == stats["pins"]["n"]
    )


if __name__ == "__main__":
    main()
