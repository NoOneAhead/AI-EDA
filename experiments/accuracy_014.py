"""Analytical distances, independent OBB SAT, swept slab intervals and deterministic property cases."""

from math import hypot, sqrt
import numpy as np
from assembly_014 import OUT, api, box, save
from bench_040 import Probe
from assembly_014 import EXE


def matrix(a):
    x, y, z = np.radians(a)
    sx, sy, sz = np.sin([x, y, z])
    cx, cy, cz = np.cos([x, y, z])
    return (
        np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
        @ np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
        @ np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    )


def overlap(a, b):
    # Separating axes from the two frames and every edge cross product.
    u, v = matrix(a["rotation"]), matrix(b["rotation"])
    axes = np.vstack((u.T, v.T, np.cross(u.T[:, None, :], v.T).reshape(9, 3)))
    ds = np.abs(axes @ (np.array(a["at"]) - b["at"]))
    radii = (
        np.abs(axes @ u) @ a["shape"]["size"] + np.abs(axes @ v) @ b["shape"]["size"]
    ) / 2
    return bool(np.all(ds < radii))


def main():
    p = Probe(EXE)
    rows, props = [], []

    def ask(op, **fields):
        r, stats = p.call("inspect", topic="assembly", query=dict(op=op, **fields))
        assert stats["ok"] or r.get("status") == "fail" and op == "motion", r
        return r

    def case(name, a, b, distance, intersects, prop=False):
        r = ask("distance", design=dict(objects=dict(a=a, b=b)), a="a", b="b")
        out = dict(
            test=name,
            expected=intersects,
            intersects=r["intersects"],
            status=r["status"],
        )
        if distance is not None:
            out.update(
                analytic_um=distance,
                measured_um=r["distance_um"],
                error_um=abs(distance - r["distance_um"]),
            )
        (props if prop else rows).append(out)

    for i, d in enumerate(
        [0, 0.0002, 0.1, 1, 1.99, 1.9999, 2, 2.0001, 2.01, 2.1, 3, 5, 10000]
    ):
        for k in ["box", "sphere", "cylinder"]:

            def body(x):
                if k == "box":
                    return box(at=[x, 0, 0])
                return dict(shape=dict(kind=k, radius=1, height=2), at=[x, 0, 0])

            case(f"{k}-{i}", body(0), body(d), max(d - 2, 0), d < 2)
    for i, (x, y, z) in enumerate(
        [(2, 3, 0), (6, 5, 0), (-5, -6, 8), (3, 3, 3), (0, 2, 2), (1, 1, -4)]
    ):
        case(
            f"diag-{i}",
            box(),
            box(at=[x, y, z]),
            hypot(*(max(abs(t) - 2, 0) for t in [x, y, z])),
            False,
        )
    for i, d in enumerate([0, 0.0001, 0.0009, 0.001, 0.002, 1, 101]):
        case(
            f"foil-{i}",
            box([11000, 3000, 0.001]),
            box([20, 100, 0.001], [0, 0, d]),
            max(d - 0.001, 0),
            d < 0.001,
        )
    for i, d in enumerate([1, 2, 2.2, 3, 5, 9, 50, 500]):
        gap = d - sqrt(2) - 1
        case(f"rot-{i}", box(rotation=45), box(at=[d, 0, 0]), max(gap, 0), gap < 0)
    outline = [[0, 0], [100, 0], [100, 30], [40, 30], [40, 100], [0, 100]]
    hole = [[10, 10], [10, 90], [20, 90], [20, 10]]
    shaped = dict(shape=dict(kind="prism", height=3, rings=[outline, hole]))
    for i, (x, y, gap) in enumerate(
        [
            (15, 30, 4),
            (11, 30, 0),
            (9, 50, -1),
            (40, 60, -1),
            (50, 60, 9),
            (90, 50, 19),
            (80, 30, -1),
            (15, 12, 1),
        ]
    ):
        case(f"slot-{i}", shaped, box(at=[x, y, 0]), max(gap, 0), gap < 0)
    for i, (unit, factor) in enumerate(
        [("m", 1e6), ("mm", 1000), ("mil", 25.4), ("inch", 25400), ("um", 1)]
    ):
        v = ask("convert", value=3, to="um", **{"from": unit})
        assert abs(v["value"] - 3 * factor) < 1e-10
        rows.append(dict(test=unit, expected_um=3 * factor, actual_um=v["value"]))
    rng = np.random.default_rng(1400)
    err = dict(roundtrip_um=0, matrix_um=0, sweep_um=0)
    for i in range(512):

        def random_box():
            return box(
                rng.uniform(0.1, 60, 3).tolist(),
                rng.uniform(-36, 36, 3).tolist(),
                rotation=rng.uniform(-180, 180, 3).tolist(),
            )

        a, b = random_box(), random_box()
        case("sat", a, b, None, overlap(a, b), True)
        if i >= 128:
            continue
        pt, t = np.array(a["at"]) * 1000, np.array(b["at"]) * 1000
        axes = ["x", "xz", "yz", "xyz"][i % 4]
        calc = (
            matrix(a["rotation"]) @ (pt * [-1 if k in axes else 1 for k in "xyz"]) + t
        )
        r = ask(
            "transform",
            point=pt.tolist(),
            frames=[dict(mirror=axes, rotation=a["rotation"], at=t.tolist())],
        )
        err["roundtrip_um"] = max(
            err["roundtrip_um"], np.linalg.norm(pt - r["roundtrip"])
        )
        err["matrix_um"] = max(err["matrix_um"], np.linalg.norm(calc - r["point"]))
        x, h, w = (
            rng.uniform(-1700, 1700),
            rng.uniform(0.001, 10),
            rng.uniform(0.001, 10),
        )
        a, b = box([w, 2, 2], passive=True), box([h, 3, 3], [x, 0, 0])
        r = ask(
            "motion",
            design=dict(objects=dict(a=a, b=b)),
            motion={"object": "a", "from": [-2000, 0, 0], "to": [2000, 0, 0]},
        )
        assert r["status"] == "fail" and r["b"] == "b", r
        err["sweep_um"] = max(
            err["sweep_um"], abs(r["travel_um"] - (x + 2000 - (h + w) / 2))
        )
    p.close()
    m = dict(
        kind="mesh",
        vertices=[[0, 0, 0], [4, 0, 0], [0, 4, 0], [0, 0, 4]],
        faces=[[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]],
    )
    for j, t in enumerate(([1, 1, 1], [2, 2, 2], [0, 0, 0], [4, 0, 0], [5, 0, 0])):
        r = api("contains", id="n", point=t, design=dict(objects=dict(n=dict(shape=m))))
        assert r["inside_or_on"] == (sum(t) <= 4)
        rows.append(dict(test=f"tetra-{j}", expected_inside=sum(t) <= 4))
    for invalid, msg in [
        (dict(m, faces=m["faces"][:-1]), "open mesh"),
        (dict(m, faces=[[0, 0, 1]]), "degenerate"),
        (dict(m, faces=[[0, 5, 1]]), "index"),
        (dict(m, faces=m["faces"] * 2), "nonmanifold"),
    ]:
        api("summary", design=dict(objects=dict(n=dict(shape=invalid))), error=msg)
    summary = dict(
        directed=len(rows),
        random_obb=len(props),
        random_overlap=sum(x["expected"] for x in props),
        motion=128,
        transforms=128,
        invalid_mesh=4,
        seed=1400,
        **err,
        distance_um=max(x.get("error_um", 0) for x in rows),
        unknown=sum(x.get("status") == "unknown" for x in rows + props),
        false_positive=sum(
            x.get("intersects", False) and not x["expected"] for x in rows + props
        ),
        false_negative=sum(
            x.get("expected", False) and not x["intersects"] for x in rows + props
        ),
    )
    save(
        OUT / "accuracy.json",
        dict(
            summary=summary,
            directed=rows,
            disagreements=[x for x in props if x["expected"] != x["intersects"]],
        ),
    )
    print(summary)
    assert (
        not summary["false_negative"]
        and not summary["false_positive"]
        and not summary["unknown"]
    )
    assert max(err.values()) < 0.00013 and summary["distance_um"] < 1e-5


if __name__ == "__main__":
    main()
