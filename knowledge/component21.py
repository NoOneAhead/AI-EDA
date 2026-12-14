"""Content-addressed Component IR compiler. Only reviewed declarative inputs are eligible for projection."""

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import subprocess
import tempfile
from pathlib import Path

L = Path(os.getenv("AIEDA_LIBRARY", "library"))
SRC = Path(__file__).resolve().parent / "data21"
DEST = L / "components" / "index.sqlite"
EXE = os.getenv("AIEDA_EXE", "aieda")


def read(p):
    return json.loads(Path(p).read_bytes())


def dump(o):
    return json.dumps(
        o, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False
    )


def save(p, o):
    p = Path(p)
    p.parent.mkdir(exist_ok=True, parents=True)
    p.write_bytes((dump(o) + "\n").encode())


def sha(s):
    return hashlib.sha256(s.encode() if isinstance(s, str) else s).hexdigest()


def digest(p):
    with open(p, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def require(x, msg):
    if not x:
        raise ValueError(msg)


def seal(path):
    path.with_suffix(".sha256").write_bytes((digest(path) + "\n").encode())


def native(*args, data=None):
    r = subprocess.run(
        [EXE, *args],
        input=dump(data).encode() if data is not None else None,
        capture_output=True,
        timeout=120,
    )
    require(r.returncode == 0, (str(args)[:180], r.stdout[:260], r.stderr[:200]))
    return json.loads(r.stdout)


SCHEMA = """
pragma user_version=21;
create table part(mpn text primary key,uid text unique,maker text,family text,category text,package text,dataset text,lifecycle text,sha text,body text);
create table attr(mpn text,key text,unit text,value real,kind text,condition text,guaranteed integer);
create table projection(mpn text,kind text,sha text,body text,primary key(mpn,kind)) without rowid;
create table curve(mpn text,id text,sha text,body text,primary key(mpn,id)) without rowid;
create table dependency(mpn text,path text,owner text,primary key(mpn,path,owner)) without rowid;
create table capability(mpn text,name text,status text);
create table function(mpn text,name text);
create table alias(mpn text,name text);
create virtual table terms using fts5(mpn,description);
create table history(mpn text,revision text,sha text,body text,primary key(mpn,revision));
create table document(sha text primary key,body text);
"""
INDICES = """
create index category on part(category,mpn);
create index maker on part(maker,mpn);
create index family on part(family,mpn);
create index package on part(package,mpn);
create index life on part(lifecycle,mpn);
create index dataset on part(dataset,mpn);
create index range_key on attr(key,unit,value,mpn);
create index reverse_attr on attr(mpn);
create index state on capability(name,status,mpn);
create index func on function(name,mpn);
create index names on alias(name,mpn);
"""
KEYS = {
    "nominal_f": "F",
    "cap_f": "F",
    "effective_f": "F",
    "esr_ohm": "Ohm",
    "r_ohm": "Ohm",
    "rated_v": "V",
    "rated_a": "A",
    "height_max_mm": "m",
    "rated_w": "W",
    "tolerance": "ratio",
    "l_h": "H",
    "dcr_ohm": "Ohm",
    "dcr_max_ohm": "Ohm",
    "isat_typ_a": "A",
    "irp_40k_a": "A",
    "hz": "Hz",
    "hz_min": "Hz",
    "hz_max": "Hz",
    "abs_max_v": "V",
    "high_ohm": "Ohm",
    "low_ohm": "Ohm",
    "vfb_v": "V",
    "min_v": "V",
    "max_v": "V",
    "out_v": "V",
    "headroom_v": "V",
    "theta_ja_k_w": "K/W",
    "gbw_hz": "Hz",
    "offset_v": "V",
    "slew_v_s": "V/s",
    "baud_hz": "Hz",
    "feedback_min_v": "V",
    "feedback_max_v": "V",
    "offset_max_v": "V",
    "dropout_v": "V",
}
CAPS = "search compare select symbol electrical synthesis footprint layout assembly power thermal manufacturing measured".split()
ROLES = {
    "sync": {
        "VIN": "power_in",
        "GND": "ground_in",
        "EN": "input",
        "CB": "passive",
        "SW": "output",
        "FB": "input",
    },
    "ldo": {
        "IN": "power_in",
        "GND": "ground_in",
        "EN": "input",
        "NC": "nc",
        "OUT": "source",
    },
}


def roles(pins):
    return {p["name"]: p["role"].split("(")[0] for p in pins}


def contract(raw, device):
    c = raw.copy()
    kind = c["kind"]
    p = device["parameters"]
    pins = device["pins"]
    keys = {
        "sync": "min_v max_v rated_a headroom_v out_v cin_f cout_f l_min_h l_max_h bootstrap_f bootstrap_v bypass_f",
        "ldo": "min_v max_v rated_a headroom_v out_v cin_f cout_f",
        "inductor": "bias_a rated_a",
        "capacitor": "cap_f rated_v",
        "resistor": "",
        "connector": "",
    }
    for key in keys[kind].split():
        require(math.isfinite(c[key]) and c[key] > 0, key)
    if kind in ROLES:
        require(
            roles(pins) == ROLES[kind] and len(pins) == len(ROLES[kind]), "pin roles"
        )
        lo, hi = device["supply_mv"]
        require(
            lo <= 1000 * c["min_v"] <= 1000 * c["max_v"] <= hi
            and c["out_v"] + c["headroom_v"] < c["min_v"],
            "supply domain",
        )
        require(
            all(
                c["aux"][k]
                for k in (
                    ["connector", "input", "output"]
                    if kind == "ldo"
                    else ["connector", "bypass", "bootstrap"]
                )
            ),
            "aux",
        )
        if kind == "sync":
            require(
                0 < p["hz_min"] <= p["hz"] <= p["hz_max"]
                and 0
                < p["feedback_v"][0]
                <= p["vfb_v"]
                <= p["feedback_v"][1]
                < c["out_v"],
                "feedback or frequency",
            )
            require(
                c["max_v"] < p["abs_max_v"]
                and c["rated_a"] <= p["rated_a"]
                and p["high_ohm"] > 0
                and p["low_ohm"] > 0,
                "rating",
            )
        else:
            require(
                roles(pins)["OUT"] == "source"
                and p["vout_mv"] == round(c["out_v"] * 1000),
                "fixed output",
            )
    elif kind == "connector":
        require(len(pins) == 4 and all(a["role"] == "passive" for a in pins), "header")
    else:
        require(
            len(pins) == 2 and all(a["role"] == "passive" for a in pins), "passive pins"
        )
        if kind == "inductor":
            require(
                p["l_h"] > 0
                and 0 < p["tolerance"] < 1
                and p["dcr_ohm"] > 0
                and "reference_c" in p,
                "coil",
            )
        if kind == "capacitor":
            require(
                all(c[k] == p.get(k, c[k]) for k in ["cap_f", "rated_v"]),
                "cap conflict",
            )
        if kind == "resistor":
            require(p["r_ohm"] > 0 and 0 < p["tolerance"] < 1, "resistor")
    c.update(verified=True, scope="bounded preliminary topology only")
    return c


def detect(package, ks, p):
    if "r_ohm" in p or package.startswith("R0"):
        return "resistor"
    if "cap_f" in p or package.startswith("C0") or package.startswith("C1"):
        return "capacitor"
    if "l_h" in p:
        return "inductor"
    if package.startswith("TSW"):
        return "connector"
    return ks.get("category", package)


def checked(path):
    if path.with_suffix(".sha256").exists():
        require(
            path.with_suffix(".sha256").read_text().strip() == digest(path), str(path)
        )
    return read(path)


def legacy():
    market = read(L / "supply/market.json")["data"]
    mech = read(L / "mechanical/packages.a3lib")["models"]
    old = read(L / "knowledge/index.json")
    docs = old["documents"]
    out = {}
    for folder, kind in [
        ("", "devices"),
        ("power/devices", "devices"),
        ("options/devices", "devices"),
        ("system/devices", "devices"),
        ("electrical", "electrical"),
        ("options/electrical", "electrical"),
        ("knowledge/records", "record"),
        ("knowledge/devices", "devices"),
        ("knowledge/electrical", "electrical"),
        ("mux", "mux"),
        ("roles", "roles"),
    ]:
        for f in sorted((L / folder).glob("*.json")):
            x = checked(f)
            mpn = f.stem
            t = out.setdefault(mpn, {"paths": {}, "legacy": True})
            if kind == "record":
                require(old["parts"][mpn]["sha256"] == digest(f), mpn)
            if kind in t:
                t.setdefault("variants", []).append(
                    dict(kind=kind, path=f.relative_to(L).as_posix(), sha=digest(f))
                )
            else:
                t[kind] = x
                t["paths"][kind] = f
    for mpn in sorted(set(mech) | set(market["catalog"])):
        out.setdefault(mpn, {"paths": {}, "legacy": True})
    for mpn, t in out.items():
        d = t.get("devices", {})
        rec = t.get("record", {})
        offer = market["catalog"].get(mpn, {})
        m = mech.get(mpn, {})
        maker = (
            d.get("manufacturer") or rec.get("manufacturer") or offer["manufacturer"]
        )
        package = d.get("package") or rec.get("package") or offer.get("package")
        sources = [
            {
                "locator": x,
                "method": "legacy",
                "file": k,
                "sha256": digest(t["paths"][k]),
            }
            for k in ["devices", "electrical"]
            if k in t
            for x in t[k].get("sources", [])
        ]
        for ev in rec.get("evidence", []):
            h = ev.get("doc")
            if h in docs:
                sources.append(
                    {
                        **docs[h],
                        **{k: v for k, v in ev.items() if k not in ("raw", "doc")},
                        "sha256": h,
                    }
                )
        if offer:
            sources.append(
                dict(
                    locator="supply/market.json",
                    sha256=digest(L / "supply/market.json"),
                    method="snapshot",
                )
            )
        if m:
            sources.append(
                dict(
                    locator="mechanical/packages.a3lib",
                    sha256=digest(L / "mechanical/packages.a3lib"),
                    method="archive",
                    model=m,
                )
            )
        t.update(
            mpn=mpn,
            maker=maker,
            family=rec.get("family"),
            package=package,
            category=detect(package, rec, d.get("parameters", {})),
            pins=d.get("pins") or rec.get("pins", []),
            geometry=d.get("geometry") or rec.get("geometry"),
            dimensions=m.get("dimensions"),
            lifecycle=offer.get("lifecycle", rec.get("lifecycle", "unknown")),
            suffix=rec.get("suffix"),
            sources=sources,
            supply={
                "as_of": market["as_of"],
                "catalog": offer,
                "offers": [a for a in market["offers"] if a["mpn"] == mpn],
            },
            parameters=d.get("parameters", {}),
        )
    return out


def canonical(maker):
    return {
        "Vishay Dale": "Vishay",
        "Vishay Intertech": "Vishay",
        "TI": "Texas Instruments",
        "TDK Corporation": "TDK",
        "Würth Elektronik": "Wurth Elektronik",
        "Kemet": "KEMET",
    }.get(maker, maker)


def obs(
    key,
    value,
    unit,
    kind="nominal",
    condition="unspecified",
    guaranteed=False,
    source=0,
):
    require(type(value) in (float, int) and math.isfinite(value), key)
    require(
        not guaranteed
        or (kind in ("minimum", "maximum", "limit") and condition != "unspecified"),
        "unsupported guarantee",
    )
    return dict(
        key=key,
        value=value,
        unit=unit,
        kind=kind,
        condition=condition,
        guaranteed=guaranteed,
        source=source,
    )


def observations(t):
    attrs = list(t.get("attributes", []))
    existing = {a["key"] for a in attrs}
    for key, x in {**t.get("contract", {}), **t["parameters"]}.items():
        if key not in KEYS or key in existing or type(x) not in (float, int):
            continue
        kind = (
            "typical"
            if key
            in (
                "dcr_ohm",
                "isat_typ_a",
                "high_ohm",
                "low_ohm",
                "theta_ja_k_w",
                "gbw_hz",
                "slew_v_s",
            )
            else ("rating" if key.startswith("rated") else "nominal")
        )
        cond = t.get("conditions", {}).get(
            key,
            {
                "theta_ja_k_w": "JEDEC comparison only",
                "high_ohm": "Tj=25C",
                "low_ohm": "Tj=25C",
                "dcr_ohm": str(t["parameters"].get("reference_c", "unknown")) + " C",
            }.get(key, "unspecified"),
        )
        if key.endswith("_min_v") or key in ("min_v", "hz_min"):
            kind = "minimum"
        elif key.endswith("_max_v") or key in (
            "max_v",
            "hz_max",
            "dcr_max_ohm",
            "height_max_mm",
        ):
            kind = "maximum"
        field = {"cap_f": "cap_code", "height": "height_max_mm"}.get(key, key)
        source = next(
            (i for i, x in enumerate(t["sources"]) if x.get("field") == field), 0
        )
        cond = t.get("conditions", {}).get(field, cond)
        attrs.append(
            obs(
                key if key != "height_max_mm" else "height",
                x if key != "height_max_mm" else x * 0.001,
                KEYS[key],
                kind,
                cond,
                source=source,
            )
        )
    for k, a in t.get("record", {}).get("fields", {}).items():
        for v in a:
            u = {
                "frequency": "Hz",
                "voltage": "V",
                "current": "A",
                "resistance": "Ohm",
                "capacitance": "F",
                "inductance": "H",
                "power": "W",
            }.get(v.get("dimension"))
            if u and type(v.get("si")) in (float, int):
                attrs.append(
                    obs(
                        k,
                        v["si"],
                        u,
                        v["kind"],
                        v.get("conditions") or "unspecified",
                        source="knowledge/records",
                    )
                )
    if (
        t.get("dimensions")
        and t["dimensions"][2][2]
        and not any(a["key"] == "height" for a in attrs)
    ):
        attrs.append(
            obs("height", t["dimensions"][2][2] * 1e-6, "m", "maximum", "body only")
        )
    return attrs


def review_hash(t):
    return sha(
        dump(
            {
                k: t.get(k)
                for k in (
                    "mpn",
                    "maker",
                    "package",
                    "category",
                    "parameters",
                    "pins",
                    "geometry",
                    "dimensions",
                    "contract",
                    "models",
                    "sources",
                    "conditions",
                    "attributes",
                    "devices",
                    "electrical",
                )
            }
        )
    )


def assemble(t, ledger, curves=()):
    mpn = t["mpn"]
    maker = canonical(t["maker"])
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9+._-]{0,79}", mpn), mpn)
    sources = t["sources"]
    require(
        sources
        and all(
            re.fullmatch("[0-9a-f]{64}", a.get("sha256", ""))
            and (a.get("url") or a.get("locator"))
            for a in sources
        ),
        f"{mpn}: evidence",
    )
    review = ledger.get(mpn, {})
    approved = bool(
        review
        and review["input"] == review_hash(t)
        and review.get("reviewer")
        and review.get("proof")
    )
    reasons = (
        []
        if approved
        else [
            "input changed; revalidate" if review else "independent validation missing"
        ]
    )
    pins = t.get("pins", [])
    good = bool(
        pins
        and [a.get("number") for a in pins] == list(range(1, len(pins) + 1))
        and all(a.get("role") and a.get("name") for a in pins)
    )
    if t.get("project"):
        require(
            t.get("devices", {}).get("mpn") == mpn and good, "physical pin identity"
        )
        require(
            all(
                t["devices"].get(k) == t.get(k)
                for k in ("pins", "geometry", "package", "parameters")
            ),
            "stale projection",
        )
    attrs = observations(t)
    for a in attrs:
        require(a["unit"] and a["key"] and math.isfinite(a["value"]), "quantity")
        if a.get("guaranteed"):
            require(
                approved
                and a.get("condition") not in (None, "", "unspecified")
                and a["kind"] in ("minimum", "maximum", "limit"),
                "unreviewed guarantee",
            )
        if isinstance(a["source"], int):
            require(0 <= a["source"] < len(sources), "bad provenance")
    models = dict(t.get("models", {}))
    p = t["parameters"]
    if t.get("electrical"):
        models["legacy_electrical"] = {
            k: v
            for k, v in t["electrical"].items()
            if k in ("level", "scope", "validation", "parameters", "revision")
        }
    for key, model in [("r_ohm", "R"), ("cap_f", "C"), ("l_h", "L")]:
        if key in p:
            require(math.isfinite(p[key]) and p[key] > 0, "nonpositive passive")
            models["linear"] = {
                model: p[key],
                "scope": "nominal lumped SI; no unlisted losses",
            }
            if model == "L" and p.get("dcr_ohm"):
                models["linear"].update(R=p["dcr_ohm"], series=True)
    if (
        t["category"] == "amplifier"
        and p.get("gbw_hz")
        and p.get("offset_v") is not None
    ):
        models["unity_follower"] = dict(
            pole_hz=p["gbw_hz"],
            offset_v=p["offset_v"],
            scope="unity gain single pole hypothesis, typical only; no nonlinear, stability or noise proof",
        )
    if t["category"] == "transceiver" and p.get("baud_hz"):
        models["rate_envelope"] = dict(
            max_bps=p["baud_hz"],
            supply_mv=t["supply_mv"],
            scope="logic and supply only; no bus waveform or isolation",
        )
    if p.get("r_ohm") and p.get("rated_w"):
        models["loss"] = dict(
            equation="I_rms^2 R",
            limit_w=p["rated_w"],
            condition=t.get("conditions", {}).get(
                "rated_w", "check substrate and ambient"
            ),
        )
    if p.get("dcr_ohm"):
        models["loss"] = dict(
            equation="I_rms^2 DCR",
            reference_c=p.get("reference_c"),
            core_w=p.get("core_w"),
        )
    if "theta_ja_k_w" in p:
        models["thermal_comparison"] = dict(
            k_w=p["theta_ja_k_w"], board_applicable=False
        )
    proof = review.get("proof", {}) if approved else {}
    projection = {}
    digests = {
        k: digest(v)
        for k, v in t.get("paths", {}).items()
        if k in ("devices", "electrical")
    }
    if t.get("project") and proof.get("pins") and proof.get("geometry"):
        for k in ["devices", "electrical"]:
            if k in t and (k == "devices" or proof.get("model")):
                require(k not in digests, "cannot replace frozen projection")
                projection[k] = dump(t[k])
                digests[k] = sha(projection[k])
    c = (
        contract(t["contract"], t["devices"])
        if t.get("contract")
        and approved
        and all(proof.get(k) for k in ("pins", "geometry", "contract"))
        and "devices" in digests
        else None
    )
    if c and c["kind"] in ROLES:
        models["steady"] = dict(
            topology=c["kind"],
            operating_domain=c,
            scope="screening, control dynamics unknown",
        )
    known3 = bool(
        t.get("dimensions")
        and all(len(x) == 3 and x[2] and x[2] > 0 for x in t["dimensions"])
        and len(t["dimensions"]) == 3
    )
    caps = {}

    def add(k, state, scope, missing=()):
        caps[k] = dict(
            status=state,
            scope=scope,
            met=[scope] if state in ("qualified", "conditional") else [],
            missing=list(missing),
            source="sources",
            version="21.1",
            invalidated=reasons if k not in ("search", "compare") else [],
        )

    add("search", "qualified", "identity + provenance")
    add(
        "compare",
        "qualified" if attrs else "unknown",
        "dimensioned facts",
        [] if attrs else ["SI observations"],
    )
    add(
        "select",
        "conditional" if attrs else "unknown",
        "preliminary only",
        ["operating conditions and lifecycle"],
    )
    add(
        "symbol",
        "qualified" if good else "unknown",
        "numbered terminals",
        [] if good else ["complete numbered pins"],
    )
    enabled = bool(
        good and t.get("geometry") and proof.get("geometry") and proof.get("pins")
    )
    add(
        "footprint",
        "qualified"
        if enabled
        else "conditional"
        if t.get("geometry") and good
        else "unknown",
        "dimensions and film validation",
        [] if enabled else ["independent land check"],
    )
    add(
        "layout",
        "conditional" if enabled and "devices" in digests else "blocked",
        "candidate only",
        ["board DRC", "assembly process"]
        if enabled
        else ["checked pin to pad projection"],
    )
    checked_model = bool(proof.get("model") and models)
    add(
        "electrical",
        "qualified" if checked_model else "conditional" if models else "unsupported",
        "listed model scope only",
        [] if checked_model else ["independent electrical check"],
    )
    add(
        "synthesis",
        "conditional" if c else "blocked",
        "supported topology and operating domain",
        ["board level checks"] if c else ["validated topology contract", *reasons],
    )
    add(
        "assembly",
        "conditional" if known3 and enabled else "unknown",
        "maximum body only",
        ["mount and tool clearance"] if known3 else ["all maximum dimensions"],
    )
    add(
        "power",
        "conditional"
        if proof.get("power") and ("loss" in models or "steady" in models)
        else "unknown",
        "steady submodel",
        ["bias, loss corners, derating"],
    )
    add(
        "thermal",
        "unsupported" if "thermal_comparison" in models else "unknown",
        "no junction transfer",
        ["package path on target board"],
    )
    add(
        "manufacturing",
        "conditional" if enabled and known3 else "blocked",
        "CAM candidate only",
        ["process, DFM, DFA, DFT, assembly audit"],
    )
    add("measured", "unknown", "no bench data", ["calibrated measurement"])
    require(set(caps) == set(CAPS), "capabilities")
    state = {
        k: t.get(k)
        for k in "mpn category package family lifecycle suffix pins geometry dimensions sources parameters aliases supply variants conditions constraints".split()
    }
    state.update(
        format=21,
        uid=sha(maker + "|" + mpn),
        maker=maker,
        manufacturer=t["maker"],
        dataset=t.get("dataset", "legacy"),
        capabilities=caps,
        models=models,
        attributes=attrs,
        contract=c,
        curves=[
            dict(
                id=v["id"],
                name=v["name"],
                condition=v["condition"],
                sha256=sha(dump(v)),
            )
            for v in curves
        ],
        digests=digests,
        review=review if approved else None,
        pin_signature=[[x["number"], x["role"], x["name"]] for x in pins]
        if good
        else None,
        summary={
            k: v
            for k, v in p.items()
            if k
            in (
                "value",
                "rated_v",
                "rated_w",
                "rated_a",
                "hz",
                "cap_f",
                "l_h",
                "r_ohm",
                "dcr_ohm",
                "tolerance",
            )
        },
        archive={k: f.relative_to(L).as_posix() for k, f in t.get("paths", {}).items()},
        model_revision=t.get("devices", {}).get("revision"),
        conflicts=t.get("conflicts", []),
    )
    state["revision"] = sha(dump(state))
    return state, projection


def insert(db, v, proj, curves=(), deps=(), previous=None):
    m = v["mpn"]
    s = dump(v)
    old = db.execute("select sha,body from part where mpn=?", (m,)).fetchone()
    if old:
        oldv = json.loads(old[1])
        require(
            oldv["uid"] == v["uid"] and previous == oldv["revision"],
            "stale revision or manufacturer collision",
        )
        db.execute(
            "insert or ignore into history values (?,?,?,?)", (m, previous, *old)
        )
        for table in (
            "part",
            "attr",
            "projection",
            "curve",
            "function",
            "alias",
            "capability",
            "terms",
        ):
            db.execute("delete from " + table + " where mpn=?", (m,))
    db.execute(
        "insert into part values(?,?,?,?,?,?,?,?,?,?)",
        (
            *(
                v.get(k)
                for k in (
                    "mpn",
                    "uid",
                    "maker",
                    "family",
                    "category",
                    "package",
                    "dataset",
                    "lifecycle",
                )
            ),
            sha(s),
            s,
        ),
    )
    db.executemany(
        "insert into projection values(?,?,?,?)",
        [(m, k, sha(t), t) for k, t in proj.items()],
    )
    for a in curves:
        raw = dump(a)
        db.execute("insert into curve values(?,?,?,?)", (m, a["id"], sha(raw), raw))
    db.executemany(
        "insert into attr values(?,?,?,?,?,?,?)",
        [
            (
                m,
                *(
                    a[k]
                    for k in ("key", "unit", "value", "kind", "condition", "guaranteed")
                ),
            )
            for a in v["attributes"]
        ],
    )
    db.executemany(
        "insert into capability values(?,?,?)",
        [(m, k, a["status"]) for k, a in v["capabilities"].items()],
    )
    fn = sorted(
        set(
            [v["category"]]
            + [a["name"] for a in v["pins"]]
            + [x for a in v["pins"] for x in a.get("functions", [])]
        )
    )
    db.executemany("insert into function values(?,?)", [(m, x) for x in fn])
    db.executemany(
        "insert into alias values(?,?)", [(m, x) for x in v.get("aliases") or []]
    )
    db.execute(
        "insert into terms values(?,?)",
        (m, " ".join(str(a) for a in [v["maker"], v["family"], v["package"], *fn])),
    )
    db.executemany(
        "insert or ignore into dependency values(?,?,?)", [(m, *a) for a in deps]
    )
    for a in v["sources"]:
        if "url" in a:
            db.execute(
                "insert or ignore into document values(?,?)",
                (
                    a["sha256"],
                    dump({k: a[k] for k in ("url", "version", "title") if k in a}),
                ),
            )


def projections(t, kind):
    if t.get("legacy") or not t.get("geometry"):
        return
    sources = [x.get("url", x.get("locator")) for x in t["sources"]]
    d = dict(
        format=1,
        mpn=t["mpn"],
        manufacturer=t["maker"],
        revision="21.1",
        geometry=t["geometry"],
        package=t["package"],
        pins=t["pins"],
        parameters=t["parameters"],
        constraints=t.get("constraints", {}),
        recommended=t.get("recommended", ["Check actual application and process"]),
        sources=sources,
    )
    for key in ("supply_mv", "route_keepout_um", "functions"):
        if key in t:
            d[key] = t[key]
    t.update(devices=d, project=True)
    if kind in ("resistor", "capacitor", "inductor"):
        t["electrical"] = dict(
            format=1,
            mpn=t["mpn"],
            revision="21.1",
            level=2,
            validation="bounded nominal submodel",
            scope="lumped only, without unlisted losses or bias",
            sources=sources,
            parameters={"nominal": d["parameters"]["value"], **d["parameters"]},
        )
        p = d["parameters"]
        if kind == "inductor":
            t["electrical"]["branches"] = [
                dict(suffix="L", type="L", p="1", n="@winding", value=p["l_h"]),
                dict(suffix="DCR", type="R", p="@winding", n="2", value=p["dcr_ohm"]),
            ]
        else:
            t["electrical"]["branches"] = [
                dict(
                    type="C" if kind == "capacitor" else "R",
                    p="1",
                    n="2",
                    value=p["cap_f" if kind == "capacitor" else "r_ohm"],
                )
            ]


def dependencies(allparts):
    out = {}
    rx = re.compile(r'(?m)^([\w.-]+)\s*=\s*device\("([^"]+)"\)')
    for root in [Path("examples"), L / "modules", Path("output")]:
        for f in sorted(root.rglob("*.board")):
            if root.name == "output" and "v0.21.0" in f.parts:
                continue
            for ref, m in rx.findall(f.read_text(encoding="utf8")):
                if m in allparts:
                    out.setdefault(m, set()).add(
                        (
                            (
                                (Path("library") / f.relative_to(L))
                                if root == L / "modules"
                                else f
                            ).as_posix(),
                            ref,
                        )
                    )
    for f in sorted((L / "modules").rglob("*.json")):
        for m in (
            set(re.findall(r'"([\w.+-]+)"', f.read_text(encoding="utf8")))
            & allparts.keys()
        ):
            out.setdefault(m, set()).add(
                ((Path("library") / f.relative_to(L)).as_posix(), "module")
            )
    return {k: sorted(v) for k, v in out.items()}


def family_rows(raw):
    for mpn, sku in raw["orders"].items():
        match = re.fullmatch(r"CRCW(0603|0805|1206|1210)(\d{1,3}[RKM]\d{0,2})FKEA", mpn)
        require(match and len(match[2]) == 4, "order code")
        code = match[2]
        mark = re.search("[RKM]", code)[0]
        r = float(code.replace(mark, ".")) * {"R": 1, "K": 1000, "M": 1000000}[mark]
        require(
            any(
                math.isclose(r, k * 10.0**i)
                for k in raw["e96"] + raw["e24"]
                for i in range(-1, 6)
            )
            and 10 <= r <= 1e6,
            "series",
        )
        x = raw["sizes"][match[1]]
        g, y, w, z = x["land_um"]
        require(z == g + 2 * y, "pad drawing")
        dims = x["dimensions"]
        yield dict(
            mpn=mpn,
            maker=raw["maker"],
            category="resistor",
            family="D/CRCW e3",
            package="R" + match[1],
            suffix="FKEA",
            sources=[*raw["sources"][:2], dict(raw["sources"][2], sku=sku)],
            dataset="order_match",
            pins=passive(),
            parameters=dict(
                value=f"{r:g}" if r < 1e3 else f"{r / 1000:g}k",
                r_ohm=r,
                tolerance=0.01,
                rated_w=x["p70"],
                rated_v=x["volts"],
            ),
            conditions={
                "rated_w": "P70 standard, specified substrate",
                "rated_v": "operating voltage, subject to power limit",
            },
            geometry=f"chip({(g + y) / 1000:g}mm,{y / 1000:g}mm,{w / 1000:g}mm,{dims[0][2] / 1000:g}mm,{dims[1][2] / 1000:g}mm)",
            dimensions=dims,
            contract={"kind": "resistor"},
            supply={"sku": sku, "reel": 5000, "stock": None},
            lifecycle="unknown",
        )


def passive():
    return [dict(number=i + 1, name=n, role="passive") for i, n in enumerate("AB")]


def collect(root=SRC):
    out = legacy()
    for t in family_rows(read(root / "series.json")):
        if t["mpn"] in out:
            a = out[t["mpn"]]
            a["parameters"] = {**a["parameters"], **t["parameters"]}
            a["family"] = t["family"]
            a["conditions"] = t["conditions"]
            a["sources"] = t["sources"] + a["sources"]
            a["dimensions"] = t["dimensions"]
            a.setdefault("conflicts", []).append(
                dict(
                    reflow=t["geometry"],
                    archived=a["geometry"],
                    decision="retain archived land and ratings; distinct standard P70",
                )
            )
        else:
            out[t["mpn"]] = t
    for f in sorted(root.glob("parts*.json")):
        for t in read(f):
            m = t["mpn"]
            if m in out:
                a = out[m]
                require(a.get("legacy"), "duplicate " + m)
                for key, value in t.items():
                    if key == "sources":
                        a[key] = value + a[key]
                    elif key in ("parameters", "supply"):
                        a.setdefault(key, {}).update(value)
                    else:
                        a[key] = value
            else:
                out[m] = t
    for m, t in out.items():
        t.setdefault("parameters", {})
        t.setdefault("lifecycle", "unknown")
        projections(t, t["category"])
    return out


def build(path=DEST, src=SRC):
    out = collect(src)
    ledger = read(src / "review.json")
    deps = dependencies(out)
    curves = {}
    for f in sorted(src.glob("curves*.json")):
        for v in read(f):
            require(
                v["mpn"] in out
                and v["points"]
                and all(a[0] < b[0] for a, b in zip(v["points"], v["points"][1:])),
                "curve order or identity",
            )
            curves.setdefault(v["mpn"], []).append(v)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        temp = Path(tmp) / path.name
        db = sqlite3.connect(temp)
        try:
            db.executescript(SCHEMA)
            with db:
                for m, t in sorted(out.items()):
                    group = curves.get(m, [])
                    v, proj = assemble(t, ledger, group)
                    insert(db, v, proj, group, deps.get(m, []))
            db.executescript(INDICES)
            require(
                db.execute("pragma integrity_check").fetchone()[0] == "ok",
                "SQLite validation",
            )
        finally:
            db.close()
        temp.replace(path)
    seal(path)
    print(
        dump(
            dict(
                index=str(path),
                sha256=digest(path),
                parts=len(out),
                curves=sum(map(len, curves.values())),
            )
        )
    )


def update(path, row, review, previous):
    require(
        digest(path) == path.with_suffix(".sha256").read_text().strip(),
        "index corruption",
    )
    projections(row, row["category"])
    v, pr = assemble(row, review)
    require(v["review"], "revalidation required")
    require(
        not row.get("legacy")
        and not row.get("paths")
        and row.get("dataset") not in (None, "legacy"),
        "external data origin required",
    )
    db = sqlite3.connect(path)
    try:
        with db:
            require(
                db.execute(
                    "select 1 from part where mpn=? and dataset='legacy'", (v["mpn"],)
                ).fetchone()
                is None,
                "historical projection is immutable",
            )
            require(
                db.execute("select 1 from curve where mpn=?", (v["mpn"],)).fetchone()
                is None,
                "curve-bearing revision needs a coordinated rebuild",
            )
            require(
                (previous is None)
                == (
                    db.execute("select 1 from part where mpn=?", (v["mpn"],)).fetchone()
                    is None
                ),
                "wrong base for update",
            )
            insert(db, v, pr, previous=previous)
    finally:
        db.close()
    seal(path)
    return v["revision"]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("op", choices=["build", "update", "validate", "migrate", "impact"])
    ap.add_argument("--index", type=Path, default=DEST)
    ap.add_argument("--source", type=Path, default=SRC)
    ap.add_argument("--record", type=Path)
    ap.add_argument("--review", type=Path)
    ap.add_argument("--previous")
    ap.add_argument("--mpn")
    a = ap.parse_args()
    if a.op == "build":
        build(a.index, a.source)
    elif a.op == "update":
        print(update(a.index, read(a.record), read(a.review), a.previous))
    elif a.op == "migrate":
        print(
            dump(
                {
                    m: [p.as_posix() for p in t["paths"].values()]
                    for m, t in legacy().items()
                }
            )
        )
    else:
        os.environ["AIEDA_COMPONENTS"] = str(a.index.resolve())
        print(dump(native("component", "-", data=dict(op=a.op, mpn=a.mpn))))
