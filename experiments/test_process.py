"""Offline public process propagation and independent comparison. Does not grade new boards."""

import argparse
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
import json

from common_024 import read, save
import cold_052 as cold
import carrier_window_061 as window
import general_fab_061 as fab
import public_matrix_052 as matrix


def test_web():
    """Compare exact distances including coincidences, ties and dissimilar radii."""
    from itertools import combinations
    from random import Random
    import shapely as sh

    rng = Random(79)
    shapes = [sh.box(-10, -10, -1, 1), sh.box(1000, 50, 1010, 55)]
    assert window.minimum_web([]) is window.minimum_web(shapes[:1]) is None
    for i in range(18):
        point = sh.Point(rng.randrange(-600,600), rng.randrange(-300,300))
        shapes.append(point.buffer(rng.randrange(2,42), quad_segs=8))
        if i == 17:
            shapes.append(shapes[-1])
        rng.shuffle(shapes)
        expected = [a.distance(b) for a, b in combinations(shapes, 2)]
        rows = list(window.pair_distances(list(enumerate(shapes))))
        assert [(i,j) for i,j,_ in rows] == list(combinations(range(len(shapes)),2))
        assert [v for i,j,v in rows] == expected
        assert window.minimum_web(shapes) == min(expected)
    assert window.minimum_web(shapes) == 0


def test_process():
    test_web()
    source = read(matrix.PUBLIC)
    seeds = deepcopy(source)
    changes = {}
    for row in source["projects"]:
        i = row["id"]
        q = cold.request(i, source)
        assert q["common"] == {**source["common"], **row.get("process", {})}
        assert q["brief"] == dict(
            op="hardware_brief",
            text=row["requirement"],
            layers=row["layers"],
            size_mm=row["size_mm"],
            stage="review",
        )
        if q["common"] != source["common"]:
            changes[i] = q
    assert set(changes) == {9, 11, 15}
    alias = cold.request(9, source)
    alias["brief"]["size_mm"][0] = 0
    alias["common"]["budget"]["manual_edits"] = 999
    alias["common"]["minimum_trace_gap_mm"][0] = 0
    assert source == seeds
    # No question ID in the implementation. Partial declarations inherit the remaining defaults.
    item = dict(source["projects"][0], id=987, process=dict(min_finished_via_mm=0.25))
    example = dict(source, projects=[item])
    assert cold.request(item["id"], example)["common"] == source["common"]
    errors = []

    def reject(label, run):
        try:
            run()
        except ValueError as error:
            errors.append([label, str(error)[:100]])
        else:
            raise AssertionError(label)

    for bad in [
        None,
        [],
        {},
        {"finish": "ENIG"},
        {"budget": {"time_s": 1}},
        {"foo": True},
        *[
            dict(minimum_trace_gap_mm=v)
            for v in ([1], [-1, 0.2], [True, 0.1], [0.15, 0], [0.1, 0.1, 0.1], "0.1", 0.15)
        ],
        *[
            dict(min_finished_via_mm=v)
            for v in (0, -0.2, False, "0.2", None, [0.2], float("inf"), float("nan"), 10**400)
        ],
    ]:
        item["process"] = bad
        reject("invalid rule", lambda: cold.request(item["id"], example))

    def record(job):
        e = dict(op=job["op"], brief=job["brief"], common=job["common"], books=[])
        return dict(execution=e, execution_digest=window.canonical(e))

    with TemporaryDirectory() as tmp:
        package = Path(tmp)
        for n, q in changes.items():
            good = record(q)
            assert cold.execution_matches(good, q)
            save(package / "request.json", q["brief"])
            save(package / "receipt.json", good)
            assert window.public_common(package) == q["common"]
            check_window(package)
            for label, fake in [
                ("lost override", record(dict(q, common=source["common"]))),
                ("mixed brief", record(changes[11 if n != 11 else 15])),
                ("even lower", record(dict(q, common=dict(q["common"], min_finished_via_mm=0.18)))),
                ("lost common", dict(good, execution={"op": "hardware_project"})),
                ("tampered digest", dict(good, execution_digest="0" * 64)),
                ("boolean zero", record(dict(q, common=dict(q["common"], ambient_c=[False, 45])))),
            ]:
                assert not cold.execution_matches(fake, q)
                save(package / "receipt.json", fake)
                reject(label, lambda: window.public_common(package))
            save(package / "receipt.json", good)
            save(package / "request.json", dict(brief=q["brief"], common=source["common"]))
            reject("contradictory wrapper", lambda: window.public_common(package))
            save(package / "request.json", q["brief"])
            save(package / "receipt.json", dict(execution=q["brief"]))
            assert window.public_common(package) == source["common"]
    # Preserve prior reporting exactly, including historical software failures.
    archived = {}
    for version in range(52, 65):
        root = Path(f"output/v0.{version}.0/project{version}")
        for p in [root, *sorted((root / "peers").glob("*"))]:
            folder = p / "cold/initial/package"
            if not folder.is_dir():
                continue
            desc = read(p / "contract.json")
            receipt = read(folder / "receipt.json")
            job = read(p / "cold/cold.json")
            k = str(desc["project"])
            assert window.public_common(folder) == source["common"]
            result = matrix.replace_one({k: {}}, desc, job, receipt, desc["engine"])
            assert result[k]["status"] == desc["status"]
            archived[f"{version}/{k}"] = desc["status"]
    assert archived["52/2"] == "FAIL" and len(archived) == 25
    assert fab.window is window
    return dict(
        contract=sha256(matrix.PUBLIC.read_bytes()).hexdigest(),
        overrides=sorted(changes),
        frozen=archived,
        negative=errors,
    )


def check_window(pkg):
    """A boundary test, not a design. Missing laminate evidence must stay visible."""
    board = dict(
        size=[10000, 10000],
        process="ML23",
        copper=[18] * 8,
        through_um=[240, 200, 400],
        min_finished_um=200,
        line=100,
        gap=100,
        rules={},
    )
    data = dict(
        min_trace_um=100,
        min_copper_um=100,
        min_tent_clear_um=400,
        hole_gap_um=1000,
        drill_foreign_clear_um=1000,
        mask_expansions_um=[50],
        min_edge_um=400,
        mask_foreign_clear_um=100,
        mask_dam_um=110,
        paste_gap_um=120,
        min_package_gap_um=140,
        open_slits=0,
        cavities=0,
    )

    def review(package, **edits):
        return window.margins(
            {"board": board},
            {},
            dict(data, **edits),
            {"copper_fraction": dict.fromkeys(range(1, 9), 0.4)},
            {},
            {1: [(0, 0, 600, 600)]},
            package=package,
        )

    for process in (None, "unlisted"):
        if process is None:
            del board["process"]
        else:
            board["process"] = process
        try:
            review(pkg)
        except ValueError as exc:
            assert str(exc).strip() == "E_WINDOW_PROCESS"
        else:
            raise AssertionError("missing or unrecognized fabrication policy")
    for process in ("ML", "ML23"):
        board["process"] = process
        z = review(pkg)
        assert set(z["contract_margins"].values()) == {0.0}
        assert "NO_REFERENCED_BUILDUP" in z["gaps"]
    assert z["additional_pressure_margins"]["finished_um"] == -76
    assert "NO_REFERENCED_BUILDUP" in z["gaps"]
    assert "clearance_um" in review(pkg, min_copper_um=99)["failures"]
    assert "trace_um" in review(pkg, min_trace_um=99)["failures"]
    assert set(review(None)["contract_margins"].values()) == {-50.0}


def nominal(folder):
    # Rule declarations only. No pass claim about measured CAM, stack, aperture or plating.
    result = {}
    public = read(matrix.PUBLIC)
    for r in public["projects"]:
        if "process" not in r:
            continue
        i = r["id"]
        q = cold.request(i, public)
        x = read(folder / str(i) / "review.json")
        b = x["design"]["request"]["board"]

        def margins(common):
            limits = [*common["minimum_trace_gap_mm"], common["min_finished_via_mm"]]
            return [
                round(a - 1000 * g, 6)
                for a, g in zip((b["line"], b["gap"], b["through_um"][1]), limits, strict=True)
            ]

        result[i] = dict(
            engine=x["engine"],
            old_global_um=margins(public["common"]),
            effective_um=margins(q["common"]),
            finished_pressure_um=b["through_um"][1]
            - 76
            - max(b["min_finished_um"], 150, q["common"]["min_finished_via_mm"] * 1000),
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reviews", type=Path, help="optional legacy detailed reviews to compare")
    args = parser.parse_args()
    result = test_process()
    if args.reviews:
        result["declared_margins_only"] = nominal(args.reviews)
    print(json.dumps(result, ensure_ascii=False, indent=2))
