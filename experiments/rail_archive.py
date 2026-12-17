"""Verify paired rail inputs against the archived copper, stimulus and results."""
import json
from pathlib import Path

from cold_052 import digest, enc, require, sha
from check_mcu_export_053 import check_answer

ROOT = Path(__file__).resolve().parents[1]

# Artifact identities, not expected answers. Both are listed in v0.67.0/validation.json.
SUM = "04a75890c69923ab2514a85412ce7308e12b19ffab9984188929b537bd66edc3"
MESH = "9605a0302435d8310b7612dbd7a3f06b00ba065b94e4113b4a721b8f59deee82"
MODES = ("slices", "plane", "fine", "slices-detail", "plane-detail")
EXTRA = {"conductors", "iteration_log", "thermal", "port_volts", "potential_reference"}
TIME = {"elapsed_us", "elapsed_ms", "elapsed_ns"}


def parse(raw):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "duplicate key")
        return obj
    obj = json.loads(raw, object_pairs_hook=unique)
    enc(obj)  # rejects NaN or infinite values, including overflowing exponents
    return obj


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def semantic(a):
    # No timers in the .67 reference. Only allow explicit root timing fields.
    require(all(type(a[k]) in (float, int) and a[k] >= 0 for k in TIME & a.keys()), "timer")
    return {k:v for k,v in a.items() if k not in TIME}


def inputs(project, modes):
    def checked(rel, expected):
        raw = (project / rel).read_bytes()
        require(digest(raw) == expected, f"archive mismatch: {rel}")
        return parse(raw)

    exposure = checked("exposure/summary.json", SUM)
    mesh = checked("physical/mesh.json", MESH)
    prefix = "cold/initial/package/"
    rc = checked(prefix+"receipt.json", exposure["receipt"])
    src, design = [checked(prefix+n, rc["entries"][n]) for n in ("source.json", "design.json")]
    key = rc["board"]
    require(key == exposure["board"] == mesh["board"] == src["key"] == design["key"]
            and rc["revision"] == mesh["revision"] == exposure["revision"]
            and mesh["engine"] == exposure["engine"]
            and canonical(src["routes"]) == canonical(design["routes"])
            and canonical(src["board"]) == canonical(design["board"])
            and digest(canonical(src["routes"])) == mesh["routes_sha256"], "copper identity")
    peak = max(src["physical"]["cases"], key=lambda a: sum(a["conditions"]["watts"].values()))
    require(peak["id"] == mesh["stress"], "load identity")
    tests = {}
    for name in modes:
        fine = name == "fine"
        n = int(name.startswith("plane"))
        c = dict(peak["conditions"], pitch_um=200, h_w_m2k=7, plane_refinement=n+1,
                 heat_model="refined" if fine else "slices")
        q = dict(op="rail_audit", board=src["board"], routes=src["routes"], conditions=c)
        if fine or name.endswith("-detail"):
            q["detail"] = True
        # thermal_corner_053.bind uses sorted ASCII, whereas the actual wire uses common_024.enc.
        c["basis"] += " | request-sha256=" + digest(canonical(q))
        if fine:
            row, = [r for r in mesh["data"] if r["pitch_um"] == 200 and r["h_w_m2k"] == 7]
            require(row["request_sha256"] == digest(enc(q)), "fine input")
            ref = checked("physical/fine/200-7.json", row["answer_sha256"])
        else:
            row = exposure["rows"][n]
            old = checked(f"exposure/{n}/request.json", row["request"])
            ref = checked(f"exposure/{n}/answer.json", row["sha256"])
            if name.endswith("-detail"):
                old["detail"] = True
                old["conditions"]["basis"] = c["basis"]
            require(enc(q) == enc(old), "changed slices input")
        tests[name] = (q, ref)
    return dict(board=key, revision=rc["revision"], receipt=exposure["receipt"],
                routes_sha256=mesh["routes_sha256"], archived_engine=mesh["engine"]), tests


def validate(q, a, ref, board):
    require(a["converged"] is True and a["qualified"] is False and a["measured"] is False,
            "unqualified converged screening only")
    result = check_answer(q, a, board)
    result.update(iterations=a["iterations"], kcl_a=None, energy_error_w=None,
                  thermal_residual_inf=None, conductor_residual_inf=None,
                  terminal_power_error_w=abs(a["copper_w"]-result["copper_w"]))
    clean = semantic(a)
    compare = clean
    if q.get("detail"):
        conductors = a["conductors"]
        nets = {p["id"]+"."+k: v for p in q["board"]["parts"] for k,v in p["bind"].items()}
        expected = {nets[t] for row in q["conditions"]["loads"] for t in row["source"]}
        require({x["net"] for x in conductors} == expected and len(conductors)==len(expected),
                "conductor coverage")
        trace = a["iteration_log"]
        require(len(trace)==a["iterations"] and trace[-1]["change_k"] < 0.01
                and trace[-1]["change_a"] < 1e-6 and trace[-1]["heat_error_w"] == a["balance_w"],
                "closure trace")
        result.update(kcl_a=max(abs(x["kcl_a"]) for x in conductors),
                      energy_error_w=max(abs(x["energy_error_w"]) for x in conductors),
                      thermal_residual_inf=abs(a["thermal"]["residual_inf"]),
                      conductor_residual_inf=max(abs(x["solver"]["residual_inf"]) for x in conductors))
        require(result["kcl_a"] < 1e-7 and result["energy_error_w"] < 1e-8
                and result["conductor_residual_inf"] <= 1e-10
                and result["thermal_residual_inf"] <= 1e-10, "solver residual")
        if "conductors" not in ref:
            # Optional detail variant only. Compare both engines' FULL results separately below.
            require(EXTRA <= clean.keys(), "detail response")
            compare = {k:v for k,v in clean.items() if k not in EXTRA}
            compare["basis"] = ref["basis"]  # detail changes request-sha256, validated above
    result["archive_equal"] = canonical(compare) == canonical(semantic(ref))
    return result
