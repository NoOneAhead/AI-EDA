"""Local query index and immutable revision locks. No database code in PCB solver."""

import json
import re
import sqlite3
from sheet import checked, load, sha, dump


def connect(path):
    db = sqlite3.connect(path)
    db.executescript("""
    PRAGMA foreign_keys=ON;
    CREATE TABLE IF NOT EXISTS model(
        mpn TEXT COLLATE NOCASE PRIMARY KEY, family TEXT, category TEXT, manufacturer TEXT,
        package TEXT,status TEXT,lifecycle TEXT,sha TEXT,meta TEXT);
    CREATE INDEX IF NOT EXISTS category_package ON model(category,package,mpn);
    CREATE TABLE IF NOT EXISTS parameter(
        k TEXT, x REAL, mpn TEXT COLLATE NOCASE REFERENCES model(mpn) ON DELETE CASCADE,
        PRIMARY KEY(k,mpn)) WITHOUT ROWID;
    CREATE INDEX IF NOT EXISTS ranges ON parameter(k,x,mpn);
    CREATE TABLE IF NOT EXISTS dependency(
        design TEXT, mpn TEXT, sha TEXT, PRIMARY KEY(design,mpn));
    """)
    return db


def upsert(db, mpn, r):
    db.execute(
        "INSERT OR REPLACE INTO model VALUES(?,?,?,?,?,?,?,?,?)",
        (
            mpn,
            r["family"],
            r["category"],
            r["manufacturer"],
            r["package"],
            r["status"],
            r["lifecycle"],
            r["sha256"],
            json.dumps(r, sort_keys=True, separators=(",", ":")),
        ),
    )
    db.executemany(
        "INSERT INTO parameter VALUES(?,?,?)",
        ((k, v, mpn) for k, v in r["params"].items() if type(v) in (int, float)),
    )


def snapshot(folder):
    raw = (folder / "index.json").read_bytes()
    checked(sha(raw) == (folder / "index.sha256").read_text().strip(), "index digest")
    return json.loads(raw)


def verify(folder, id, row):
    checked(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.+_-]{1,39}", id), "invalid identifier")

    def get(file, digest):
        raw = file.read_bytes()
        checked(sha(raw) == digest, "model digest " + id)
        return json.loads(raw)

    c = get(folder / "records" / (id + ".json"), row["sha256"])
    from build import index_entry

    checked(c["mpn"] == id and row == index_entry(c, row["sha256"]), "catalog mismatch")
    if "test" in c:
        get(folder / "fixtures" / (id + ".circuit"), c["test"]["sha256"])
    for k, digest in c.get("projections", {}).items():
        checked(k in ("electrical", "devices"), "invalid projection")
        obj = get(folder / k / (id + ".json"), digest)
        checked(
            obj["revision"] == c["revision"]
            and obj["mpn"] == id
            and (folder / k / (id + ".sha256")).read_text().strip() == digest,
            "projection mismatch",
        )
    return c


def refresh(db, folder):
    idx = snapshot(folder)["parts"]
    before = dict(db.execute("SELECT mpn,sha FROM model"))
    changed = [id for id, r in idx.items() if before.get(id) != r["sha256"]]
    removed = sorted(before.keys() - idx.keys())
    with db:
        for id in changed:
            verify(folder, id, idx[id])
            upsert(db, id, idx[id])
        db.executemany("DELETE FROM model WHERE mpn=?", [(id,) for id in removed])
    return dict(changed=changed, removed=removed)


def search(db, q, *, materialize=False):
    cond, params = [], []
    for k, v in q.items():
        if k in [
            "mpn",
            "category",
            "manufacturer",
            "family",
            "package",
            "lifecycle",
            "status",
        ]:
            cond.append("m." + k + "=?")
            params.append(v)
        elif k == "prefix":
            cond.append("m.mpn LIKE ? ESCAPE '!'")
            params.append(
                v.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
            )
        elif k == "ranges":
            for key, (lo, hi) in v.items():
                checked(lo <= hi, "inverted range")
                cond.append(
                    "m.mpn IN (SELECT mpn FROM parameter WHERE k=? AND x BETWEEN ? AND ?)"
                    if materialize
                    else "EXISTS(SELECT 1 FROM parameter p WHERE p.k=? AND p.mpn=m.mpn AND p.x BETWEEN ? AND ?)"
                )
                params.extend([key, lo, hi])
        elif k == "capability":
            cond.append(
                "EXISTS (SELECT 1 FROM json_each(m.meta,'$.capabilities') WHERE value=?)"
            )
            params.append(v)
        elif k != "limit":
            raise ValueError("unknown filter " + k)
    params.append(min(100, max(1, int(q.get("limit", 8)))))
    sql = (
        "SELECT m.mpn,m.package,m.status FROM model m WHERE "
        + (" AND ".join(cond) or "1")
        + " ORDER BY mpn LIMIT ?"
    )
    return db.execute(sql, params).fetchall()


def lock_design(db, folder, path):
    """Save explicit versions, not just names. Refuse silently rolling a project forward."""
    project = load(path)
    rows = set()
    for board in project["candidates"]:
        for item in board["trace"]["parts"].values():
            rows.add((item["mpn"], item["device"], item.get("model")))
    idx = snapshot(folder)["parts"]
    deps = {}
    for mpn, device, model in rows:
        if mpn not in idx:
            continue
        row = idx[mpn]
        c = verify(folder, mpn, row)
        if not c.get("projections"):
            continue
        checked(
            device == c["projections"]["devices"]
            and model == c["projections"]["electrical"],
            "design lock mismatch",
        )
        deps[mpn] = row["sha256"]
    with db:
        design = sha(path.read_bytes())
        db.executemany(
            "INSERT OR IGNORE INTO dependency VALUES(?,?,?)",
            [(design, k, v) for k, v in deps.items()],
        )
    return dict(
        project=design,
        locks=deps,
        scope="additional qualified projections; base digests remain in design evidence",
    )


def delta(db, old, new):
    a, b = snapshot(old)["parts"], snapshot(new)["parts"]
    changes = {}
    for id in sorted(a.keys() | b.keys()):
        if a.get(id) == b.get(id):
            continue
        c = verify(old, id, a[id]) if id in a else {}
        d = verify(new, id, b[id]) if id in b else {}
        fields = sorted(
            k
            for k in set(c.get("fields", {})) | set(d.get("fields", {}))
            if c.get("fields", {}).get(k) != d.get("fields", {}).get(k)
        )
        impacted = [
            r[0]
            for r in db.execute(
                "SELECT design FROM dependency WHERE mpn=? AND sha=?",
                (id, a.get(id, {}).get("sha256")),
            )
        ]
        changes[id] = dict(
            before=a.get(id, {}).get("sha256"),
            after=b.get(id, {}).get("sha256"),
            fields=fields,
            structure=[
                k
                for k in (
                    "pins",
                    "package",
                    "geometry",
                    "land",
                    "revision",
                    "status",
                    "test",
                    "projections",
                    "evidence",
                    "missing",
                )
                if c.get(k) != d.get(k)
            ],
            projects=impacted,
            required=[
                "requalify",
                "designcheck locked snapshot",
                "regenerate",
                "compare corners and CAM",
            ],
        )
    return dict(changes=changes, automatic_replacement=False)


def activate(root, name, expected):
    """Local snapshot registry. Caller supplies expected digest for switch or rollback."""
    checked(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,39}", name), "snapshot name")
    path = root / name / "knowledge"
    idx = snapshot(path)
    digest = sha((path / "index.json").read_bytes())
    checked(digest == expected, "unreviewed digest")
    for id, r in idx["parts"].items():
        verify(path, id, r)
    lock = root / "active.json"
    last = load(lock).get("name") if lock.exists() else None
    selected = dict(
        name=name,
        previous=last,
        sha256=digest,
        AIEDA_LIBRARY=str(path.parent.resolve()),
    )
    dump(lock, selected)
    return selected
