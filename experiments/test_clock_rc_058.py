"""Run from repository root with --package and --expect-receipt."""

import argparse
from copy import deepcopy
from pathlib import Path
import clock_rc_058 as rc


def audit(base, digest):
    source = rc.audit(base, digest)
    rejected = []

    def reject(name, fn):
        try:
            fn()
        except (ValueError, KeyError):
            rejected.append(name)
        else:
            raise AssertionError(name)

    reject("wrong receipt", lambda: rc.replay.current_inputs(base, "0" * 64))
    pkt = rc.svc.load(base)
    books = rc.svc.feedback.catalogs(rc.svc.LIB, None)
    b, row, _ = rc.svc.inspect(pkt, books)

    def inject(label, path, val):
        blob = deepcopy(pkt["source"])
        cur = blob
        for k in path[:-1]:
            cur = cur[k]
        cur[path[-1]] = val
        reject(label, lambda: rc.envelope(blob, b, row, books))

    limits = ["timing", "contract", "limits"]
    inject("slew source", limits + ["mc_iol_ma"], 20)
    inject("electrical pressure", limits + ["per_pin_ua"], 0.1)
    inject("not two pins", ["timing", "contract", "electrical", "pins"], 1)
    inject("temperature", ["timing", "conditions", "ambient_c"], [20, 25])
    inject(
        "counterfeit capacitance", ["timing", "contract", "electrical", "total_pf"], 60
    )
    head = source["board"]["counterpart"]["header"]
    inject(
        "invented perfect contacts",
        ["header_design", "ratings", head, "limits", "conditioned_mohm_max"],
        0,
    )
    damaged = deepcopy(pkt)
    damaged["source"]["timing"]["conditions"]["i2c"]["pins"] = ["0", "1"]
    reject("wrong mux", lambda: rc.svc.inspect(damaged, books))
    tamper = deepcopy(source)
    tamper["board"]["peer_installed"] = True
    reject("peer installation", lambda: rc.svc.same(tamper, source, "unearned status"))
    tamper = deepcopy(source)
    tamper["board"]["search"]["selected_branch"]["status"] = "APPLIED"
    reject(
        "candidate installation", lambda: rc.svc.same(tamper, source, "unearned status")
    )
    tamper = deepcopy(source)
    tamper["m07"]["guaranteed_hz"] = 400000
    reject("counter service", lambda: rc.svc.same(tamper, source, "unearned status"))
    # Different source, no reference to the fitted resistor values.
    trial = dict(pull=dict(ohm=1600, mpn="CRCW08051K60FKEA"))
    pulls = (rc.q("1575.288"), rc.q("1624.888"))
    fake = rc.select_pull(
        trial,
        [rc.q("3.201"), rc.q("3.399")],
        pulls,
        120,
        source["board"]["lines"],
        pkt["source"]["timing"]["contract"]["limits"],
    )
    rc.need(
        fake["selected_branch"]["status"] == "UNCHANGED"
        and not fake["selected_branch"]["changes"],
        "unnecessary swap",
    )
    no_solution = rc.select_pull(
        trial,
        [rc.q("3.201"), rc.q("3.399")],
        pulls,
        300,
        source["board"]["lines"],
        pkt["source"]["timing"]["contract"]["limits"],
    )
    rc.need(no_solution["selected_branch"] is None, "unearned solution")
    return dict(rejected=rejected, no_change=True, no_solution=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    parser.add_argument("--expect-receipt", required=True)
    args = parser.parse_args()
    print(rc.json.dumps(audit(args.package, args.expect_receipt)))
