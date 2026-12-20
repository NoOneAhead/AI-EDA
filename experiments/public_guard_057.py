"""A summary must never issue a new grade using only self-consistent labels."""

from copy import deepcopy
from pathlib import Path
import json

from common_024 import enc, read, sha
from contract_051 import need
from public_matrix_052 import bind, report


def mutations(project, live, *, generation=57):
    package = project / "cold/initial/package"
    receipt = read(package / "receipt.json")
    stored = read(project / "contract.json")
    bind(project, live, stored, receipt, generation=generation)
    rejected = {}

    def reject(label, changed, index=receipt, audit=live):
        try:
            bind(project, audit, changed, index, generation=generation)
        except ValueError as err:
            rejected[label] = str(err)
        else:
            raise AssertionError(label)

    invented = deepcopy(stored)
    invented.update(
        status="PASS",
        records={k: {"status": "PASS"} for k in stored["records"]},
        groups={k: "PASS" for k in stored["groups"]},
        remaining=[],
        counts={},
        routes_sha256="a" * 64,
    )
    reject("self_consistent_pass", invented)
    reject("legacy_injection", dict(stored, mode_sensitivity={}))
    reject("wrong_program", dict(stored, engine="0" * 64))
    reject("wrong_routes", dict(stored, routes_sha256="b" * 64))
    reject("cross_grade", dict(stored, hardware=True))
    # Also verify copper binding even if both dictionaries are edited together.
    both = {**live, "routes_sha256": "0" * 64}
    reject("forged_pair", dict(stored, routes_sha256="0" * 64), audit=both)
    for name in ("source.json", "design.json"):
        index = deepcopy(receipt)
        index["entries"][name] = "0" * 64
        reject("stale_" + name, stored, index)
    for label in stored["rejections"]:
        fake = deepcopy(stored)
        fake["rejections"][label] = "accepted"
        reject(label, fake)
    try:
        report(project.parent, project, stored["engine"])
    except ValueError as e:
        need(str(e) == "specify the independent contract generation", "wrong failure")
        rejected["omitted_generation"] = str(e)
    else:
        raise AssertionError("unchecked scoring")
    return dict(
        revision=stored["revision"],
        report_sha256=sha(project / "contract.json"),
        rejected=rejected,
        scope="Mutations of a copy only. This control never assigns an engineering grade.",
    )


if __name__ == "__main__":
    for n in range(53, 57):
        p = Path(f"output/v0.{n}.0/project{n}")
        data = read(p / "contract.json")
        # The earlier archived records only test the binding code.
        baseline = {k: v for k, v in data.items() if k != "rejections"}
        ctrls = mutations(p, json.loads(enc(baseline)), generation=n)
        print(n, len(ctrls["rejected"]))
