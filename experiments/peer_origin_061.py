"""Reconstruct an autonomous design from both Windows receipts and visible sheets."""

import csv
from copy import deepcopy
from hashlib import sha256
import json

from cold_052 import request
from common_024 import enc, read, sha
from cold_052 import require as need


def digest(data):
    return sha256(enc(data)).hexdigest()


def partition(design, pkg):
    from schematic_045 import physical

    pins, bom = physical(design, {})
    with (pkg / "cam/BOM.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    need(
        rows[0] == ["ref", "part"]
        and len(rows) == len(bom) + 1
        and dict(rows[1:]) == bom,
        "physical BOM and CAM differ",
    )
    need(
        len(pins) > 0
        and all(
            p["mpn"]
            and p["package"]
            and set(p["bind"])
            <= {pin[0] for pin in p["package"]["sites"] if pin[2] != "missing"}
            for p in design["board"]["parts"]
        ),
        "unresolved material or nonexistent contact",
    )
    return pins, bom


def semantic_signature(source, receipt):
    """Ignore only runtime counters at known paths after verifying every file hash."""
    src, idx = deepcopy(source), deepcopy(receipt)
    del idx["entries"]["source.json"]

    def strip(row, k):
        if k in row:
            n = row.pop(k)
            need(type(n) is int and n >= 0, "bad clock counter")

    def trials(o):
        for row in o.get("trials", []):
            strip(row, "elapsed_ms")

    sol = src.get("solution", {})
    for current in (sol, sol.get("before_surface", {})):
        strip(current, "search_us")
        for row in current.get("reports", []):
            strip(row, "search_us")
    trials(src)
    for row in idx.get("earlier_attempts", []):
        trials(row)
        if "result" in row:
            result = row["result"]
            strip(result, "elapsed_us")
            for hist in result.get("history", []):
                strip(hist, "elapsed_us")
                trials(hist)
    return digest([src, idx])


def visible_status(pages, held):
    from xml.etree.ElementTree import fromstring

    for raw in pages.values():
        labels = [
            (t.text or "").split()
            for t in fromstring(raw).iter()
            if t.get("class") == "status"
        ]
        need(
            len(labels) == 1
            and labels[0]
            and labels[0][0] == ("HOLD" if held else "REVIEW"),
            "incorrect visible review status",
        )


def inventory(pkg):
    """Hash the actual package tree, including files absent from the receipt."""

    def local(path):
        need(
            not path.is_symlink() and not getattr(path, "is_junction", lambda: False)(),
            "linked file",
        )

    local(pkg)
    entries = {}
    for p in pkg.rglob("*"):
        local(p)
        if not p.is_dir():
            need(p.is_file(), "unexpected package entry")
            name = p.relative_to(pkg).as_posix()
            if name != "receipt.json":
                entries[name] = sha(p)
    return entries


def inspect(pkg, query, *, mutate):
    from package_046 import revision
    from schematic_045 import altered_svg, check_pages

    entries = inventory(pkg)
    index = read(pkg / "receipt.json")
    design = read(pkg / "design.json")
    source = read(pkg / "source.json")
    review = read(pkg / "review.json")
    reply = read(pkg.parent / "stdout.json")
    copper = review["candidate"]
    execution = dict(
        op=query["op"], common=query["common"], brief=query["brief"], books=[]
    )
    spec = index["base_spec"]
    brief = query["brief"]
    board = design["board"]
    common = query["common"]
    need(
        reply["written"] is True
        and reply["board"] == design["key"]
        and reply["source_key"] == design["base_key"]
        and reply.get("adc_mpn") == source.get("adc_mpn")
        and reply.get("conditional_rise_k") == index["power"].get("max_rise_k")
        and reply["previous"] == len(index["earlier_attempts"])
        and reply["evidence_gaps"] == index["evidence_gaps"]
        and reply["nets"] == len(design["schematic"]["nets"])
        and reply["cam_files"] == sum(k.startswith("cam/") for k in entries)
        and reply["status"]
        == ("structure_only" if index.get("engineering_hold") else "review_only")
        and type(reply["ok"]) is bool
        and entries == index["entries"]
        and index["schema"] == "ReviewPackage/1"
        and index["execution"] == execution
        and index["execution_digest"]
        == digest(json.loads(json.dumps(execution, sort_keys=True)))
        and index["brief_digest"] == entries["request.json"]
        and read(pkg / "request.json") == brief
        and revision(entries) == index["revision"] == reply["revision"]
        and reply["receipt_sha256"] == sha(pkg / "receipt.json")
        and reply["receipt"] == index
        and all(
            v[k] is False
            for v in (reply, design, index, review, source)
            for k in ("production", "measured", "qualified")
            if k in v
        )
        and index["engine"] == spec["op"] == reply["engine"]
        and all(index["design_spec"][k] == v for k, v in spec.items())
        and spec["layers"] == brief["layers"] == len(board["copper"])
        and spec["size_um"] == board["size"] == [n * 1000 for n in brief["size_mm"]]
        and board["min_finished_um"] >= common["min_finished_via_mm"] * 1000
        and all(
            board[k] >= n * 1000
            for k, n in zip(
                ("line", "gap"), common["minimum_trace_gap_mm"], strict=True
            )
        ),
        "request, constraints or editable package changed",
    )
    need(
        source["key"] == design["base_key"] == copper["base_key"] == index["source_key"]
        and design["key"] == index["board"] == review["board"]
        and all(
            design[k] == copper[k]
            for k in ("key", "board", "routes", "open", "fixture", "contacts")
        )
        and all(
            design["schematic"][k] == source.get("schematic", source)[k]
            for k in ("bom", "nets", "nc")
        )
        and index["projection"]["mapping_sha256"] == entries["schematic.json"]
        and index["projection"]["schematic_sha256"]
        == review["assembly"]["schematic_sha256"]
        and read(pkg / "cam/manifest.json")
        == {
            k[4:]: v
            for k, v in entries.items()
            if k.startswith("cam/") and k != "cam/manifest.json"
        },
        "unrelated copper or CAM",
    )
    held = index.get("engineering_hold")
    if source.get("status") == "converter_review_required":
        need(
            source["ok"] is False
            and held is not None
            and "upstream" in held["holds"]
            and index["power"]["board"] == design["key"]
            and type(reply.get("conditional_rise_k")) in (int, float),
            "lost converter hold or final power",
        )
    if held is not None:
        need(
            reply["ok"] is design["ok"] is review["ok"] is False
            and reply["sheet_held"] is index["projection"]["held"] is True
            and design["geometry_ok"] is True
            and design["status"] == "structure_only"
            and design["holds"] == index["holds"] == held["holds"]
            and held == reply["engineering_hold"]
            and held["status"] == reply["status"] == "structure_only"
            and held["holds"] == reply["holds"] == review["holds"]
            and held["holds"]
            and set(held["holds"]) <= {"power_or_thermal", "upstream"}
            and review["artifact"]["status"] == "blocked"
            and held["manifest"] == entries["cam/manifest.json"],
            "concealed rejection",
        )
    else:
        need(
            reply["ok"] is design["ok"] is review["ok"] is True
            and reply["sheet_held"] is index["projection"]["held"] is False
            and not review["holds"]
            and review["artifact"]["status"] == "ready"
            and review["artifact"]["manifest_sha256"] == entries["cam/manifest.json"],
            "missing engineering hold",
        )
    pins, bom = partition(design, pkg)
    pages = {p.name: p.read_bytes() for p in pkg.glob("page-*.svg")}
    mapping = read(pkg / "schematic.json")
    need(
        len(pages) == len(mapping["pages"]) == reply["pages"]
        and len(pins) == reply["terminals"],
        "omitted drawing",
    )
    check_pages(pages, mapping, pins, bom, set(pins))
    visible_status(pages, held is not None)
    need(
        index["projection"]["upstream_ok"] is design["ok"]
        and index["projection"]["upstream_status"] == design["status"]
        and mapping["review"]["held"] is reply["sheet_held"]
        and index["projection"]["electrical_pass"] is None,
        "sheet or upstream mismatch",
    )
    rejected = []
    if mutate:
        rejected = altered_svg(pages, mapping, pins, bom, set(pins))
        for kind in ("omit", "rebind", "substitute"):
            bad = deepcopy(design)
            part = next(p for p in bad["board"]["parts"] if p["bind"])
            if kind == "omit":
                bad["board"]["parts"].remove(part)
            elif kind == "rebind":
                part["bind"][next(iter(part["bind"]))] = "__wrong_net__"
            else:
                part["mpn"] = "unknown"
            try:
                partition(bad, pkg)
            except ValueError:
                rejected.append(kind)
            else:
                raise ValueError("accepted " + kind)
    return dict(
        board=design["key"],
        revision=index["revision"],
        receipt=sha(pkg / "receipt.json"),
        semantic=semantic_signature(source, index),
        family=index["engine"],
        schematic=entries["schematic.json"],
        pages=len(pages),
        bom=digest(bom),
        routes=digest(design["routes"]),
        manifest=entries["cam/manifest.json"],
        stats=dict(
            parts=len(bom),
            pins=len(pins),
            nets=len(design["schematic"]["nets"]),
            nc=len(design["schematic"]["nc"]),
        ),
        engineering_hold=held,
        rejected=rejected,
    )


def audit(folder, project, engine):
    from contract_052 import budget
    from public_matrix_052 import PUBLIC, TERMS

    cold = read(folder / "cold.json")
    req = request(project, read(PUBLIC))
    idx = read(folder / "initial/package/receipt.json")
    need(
        cold["project"] == project
        and cold["engine"] == engine
        and cold["contract"] == sha(TERMS)
        and cold["public"] == sha(PUBLIC),
        "foreign cold request",
    )
    within = budget(cold, folder, req, idx, engine)
    first, second = (
        inspect(folder / k / "package", req, mutate=k == "initial")
        for k in ("initial", "repeat")
    )
    need(
        bool(within) == bool(cold["repeated"] and cold["within_budget"]),
        "resource claim",
    )
    return dict(
        engine=engine,
        public=cold["public"],
        cold=sha(folder / "cold.json"),
        **first,
        repeated_receipt=second["receipt"],
        within=within,
        consistent=all(
            first[k] == second[k] for k in first if k not in ("receipt", "rejected")
        ),
    )
