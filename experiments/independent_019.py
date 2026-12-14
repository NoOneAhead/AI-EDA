"""Independent linear solve of the proposed geometry and review of its physical changes."""

from cluster_019 import baseline
from common_019 import DC, OUT, read, save
from reference_019 import scipy_check


def main():
    f = OUT / "cluster/E/system.board"
    result = scipy_check(f, DC)
    assert result["ok"]
    a = read(OUT / "cluster/A/cam_routes.json")["routes"]
    b = read(OUT / "cluster/E/cam_routes.json")["routes"]
    assert set(a) == set(b)
    affected = {x["net"] for x in baseline()}
    changed = [k for k in a if a[k] != b[k]]
    targets = []
    for x in baseline():

        def matches(t):
            return any(
                l == x["layer"] and {tuple(x["a"]), tuple(x["b"])} == {(a, b), (c, d)}
                for a, b, c, d, l in t[x["net"]]["segments"]
            )

        targets.append(
            dict(
                net=x["net"],
                old=matches(a),
                new=matches(b),
                a=x["a"],
                b=x["b"],
                layer=x["layer"],
            )
        )
    assert all(x["old"] for x in targets)
    print(
        "independent",
        result["delta"],
        len(changed),
        len(affected),
        sum(not x["new"] for x in targets),
    )
    save(
        OUT / "independent.json",
        dict(
            dc=result, changed=changed, target_nets=sorted(affected), targeted=targets
        ),
    )


if __name__ == "__main__":
    main()
