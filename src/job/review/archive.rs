//! Local append-only review ledger. Compare-and-swap uses a new hard link per revision.
use super::*;
pub(super) fn stage(out: &Path) -> Res<PathBuf> {
    check(!out.exists(), "output already exists")?;
    let parent = out.parent().ok_or("E_REVIEW invalid destination")?;
    fs::create_dir_all(parent).map_err(store::io)?;
    let tmp = parent.join(format!(
        ".review-{}-{}-{}",
        std::process::id(),
        stamp(),
        short(&json!(out))
    ));
    fs::create_dir(&tmp).map_err(store::io)?;
    Ok(tmp)
}
pub(super) fn finish(tmp: &Path, dest: &Path, name: &str, v: &Value) -> Res<()> {
    let bytes = v.to_string();
    store::publish(&tmp.join(name), &bytes)?;
    store::publish(&tmp.join("review.sha256"), &fab::hash(&bytes))?;
    check(!dest.exists(), "competing transaction")?;
    fs::rename(tmp, dest).map_err(store::io)
}
fn request_key(input: &Value) -> String {
    let mut clean = input.clone();
    if let Some(m) = clean.as_object_mut() {
        m.remove("title");
        if let Some(src) = m.get("source").and_then(Value::as_str) {
            let lines = src
                .lines()
                .filter_map(|s| {
                    let line = s.trim();
                    if line.starts_with("#@") {
                        Some(line)
                    } else {
                        line.split('#')
                            .next()
                            .map(str::trim)
                            .filter(|x| !x.is_empty())
                    }
                })
                .collect::<Vec<_>>()
                .join("\n");
            m.insert("source".into(), json!(lines));
        }
    }
    digest(&clean)
}
pub(super) fn receipt(
    p: &Project,
    input: &Value,
    ev: &Value,
    contract: &Value,
    library: &str,
    dir: &Path,
) -> Res<Value> {
    let lock = store::read(&dir.join("cam/manifest.json"))?;
    let payload = json!({"engine":VERSION,"contract":contract,"created_ms":stamp(),"library":library,"request":request_key(input),"original":digest(input),
        "state":p.version["state"],"evidence":p.version["evidence"],"object_ids":p.rows.keys().map(|k|p.id(k)).collect::<Vec<_>>(),
        "schematic":super::diff::electrical_key(p),"routes":ev["graph"]["routes_sha256"],"models":lock["models"],"source":lock["board"],
        "process":lock["profile"],"snapshot":input["manufacturing"]["supply"],"conditions":{"intent":input["intent"],"requirements":input["requirements"],"physical":input["physical"],"tests":input["simulations"],"goals":input["goals"]},
        "precision":"native integer um and f64, replay tolerance 1e-12 relative to max(1,abs)","scope":ev["constraints"],"result":ev["metrics"],"quality":ev["quality"],"manifest":digest(&lock),"publisher":"unauthenticated"});
    let sha = digest(&payload);
    store::publish(&dir.join("receipt.json"), &payload.to_string())?;
    Ok(json!({"digest":sha,"file":"receipt.json","state":p.version["state"]}))
}
fn evidence(q: &Value) -> Res<Value> {
    let root = Path::new(text(&q["dir"])?);
    let path = root.join("receipt.json");
    if !path.is_file() {
        return Ok(json!({"validity":"missing","reused":false}));
    }
    let bytes = store::data(&path)?;
    let v = parse(&bytes)?;
    let id = fab::hash(&bytes);
    let pinned = q["trusted_digest"] == id;
    let mut reason = "not anchored";
    let mut source = None;
    let mut status = if !pinned {
        "unverified"
    } else if v["engine"] != VERSION {
        "incompatible"
    } else if v["library"] != store::stamp()? {
        reason = "library changed";
        "stale"
    } else {
        let job = root.join("job");
        let (input, h) = store::open(&job, true)?;
        let s = selected(&h, &json!({"state":v["state"]}))?;
        check(
            s["evidence"] == v["evidence"]
                && s["quality"]["eligible"] == true
                && equivalent(&s["metrics"], &v["result"])
                && request_key(&input) == v["request"],
            "receipt diverges",
        )?;
        let cam = root.join("cam");
        let manifest = store::read(&cam.join("manifest.json"))?;
        check(digest(&manifest) == v["manifest"], "manifest changed")?;
        for (k, x) in obj(&manifest["sha256"]) {
            check(
                !k.contains(['/', '\\', ':']) && fab::hash(&store::data(&cam.join(k))?) == *x,
                "changed output",
            )?
        }
        let p = source::load(&q["base"], &json!({}))?;
        let req = merge::request(&p.doc(), &p)?;
        let mut r = "stale";
        reason = "request differs";
        if request_key(&req) == v["request"]
            && p.contract == v["contract"]
            && p.data.is_null()
            && !p.cam
            && p.routes.is_null()
        {
            r = if digest(&req) == v["original"] {
                "valid"
            } else {
                "reusable"
            };
            reason = "locked inputs equal";
            source = Some(job)
        } else if diff::electrical_key(&p) == v["schematic"] {
            r = "partially_reusable";
            reason = "review nominal dependencies only"
        }
        r
    };
    let mut cold = Value::Null;
    if let Some(root) = source
        && q["cold"] == true
    {
        cold = crate::job::api(&root, &json!({"op":"verify","state":v["state"]}))?;
        if cold["match"] != true {
            status = "stale"
        }
    }
    Ok(
        json!({"validity":status,"reused":matches!(status,"valid"|"reusable"),"scope":"same job checks only","digest":id,"publisher":"unauthenticated","reason":reason,"cold":cold,"state":v["state"]}),
    )
}
fn read(root: &Path, to: Option<u64>) -> Res<Value> {
    let mut h = json!({"rev":0,"parent":null,"issues":{},"tasks":{},"queue":[],"assumptions":[]});
    if !root.exists() {
        check(to.is_none_or(|n| n == 0), "revision range")?;
        return Ok(h);
    }
    let mut latest = 0;
    for it in fs::read_dir(root).map_err(store::io)? {
        let file = it.map_err(store::io)?.file_name();
        if let Some(n) = file
            .to_str()
            .and_then(|s| s.strip_suffix(".review"))
            .and_then(|s| s.parse::<u64>().ok())
        {
            latest = latest.max(n)
        }
    }
    check(
        latest < 100000 && to.is_none_or(|n| n <= latest),
        "revision range",
    )?;
    for i in 1..=to.unwrap_or(latest) {
        let value = store::read(&root.join(format!("{i:08}.review")))?;
        let raw = text(&value["body"])?;
        let cur = parse(raw)?;
        check(
            value["digest"] == fab::hash(raw)
                && cur["rev"] == i
                && cur["parent"] == h["digest"]
                && cur["issues"].is_object()
                && cur["tasks"].is_object()
                && cur["queue"].is_array(),
            "review chain mismatch",
        )?;
        h = cur;
        h["digest"] = value["digest"].clone();
    }
    Ok(h)
}
fn record(h: &mut Value, q: &Value) -> Res<()> {
    let opts = json!({"op":"review","solve":q["solve"]});
    let (a, b) = (
        source::load(&q["base"], &opts)?,
        source::load(&q["candidate"], &opts)?,
    );
    let review = diff::compare(&a, &b, &opts)?;
    let revision = b.key();
    let mut ids = Names::new();
    let mut events = json!({});
    let scope = json!([a.key(), q["solve"] == true, q["conditions"]]);
    for issue in list(&review["issues"]) {
        let id = text(&issue["id"])?;
        ids.insert(id.into());
        let prev = &h["issues"][id];
        let status = if prev.is_null() {
            "new"
        } else if prev["status"] == "resolved" {
            "reopened"
        } else if prev["issue"] == *issue {
            "existing"
        } else {
            "changed"
        };
        h["issues"][id] = json!({"issue":issue,"status":status,"scope":scope,"revision":revision});
        events[id] = json!(status);
    }
    for (id, x) in map(&mut h["issues"])? {
        if ids.contains(id) {
            continue;
        }
        let state = if x["scope"] == scope
            && review["summary"]["ambiguous"] == 0
            && a.warnings.is_empty()
            && b.warnings.is_empty()
        {
            "resolved"
        } else {
            "unverified"
        };
        x["status"] = json!(state);
        events[id] = json!(state);
    }
    let mut assumptions = vec![];
    for old in list(&h["assumptions"]) {
        let mut x = old.clone();
        if x["revision"] != revision || x["scope"] != scope {
            x["valid"] = json!(false)
        }
        assumptions.push(x);
    }
    if let Some(note) = q.get("assumption") {
        check(
            note["conditions"].is_object() && !string(&note["reason"]).is_empty(),
            "assumption scope required",
        )?;
        assumptions.push(json!({"revision":revision,"scope":scope,"note":note,"valid":true,"origin":"caller assertion, no approval"}));
    }
    h["assumptions"] = json!(assumptions);
    h["last"] = json!({"events":events,"review":review["summary"],"evidence":review["evidence"],"comment":q["comment"],"conditions":q["conditions"]});
    Ok(())
}
fn work(h: &mut Value, q: &Value) -> Res<()> {
    let action = text(&q["action"])?;
    let id = text(&q["id"])?;
    check(!id.is_empty() && id.len() < 100, "task name")?;
    let old = h["tasks"][id].clone();
    if action == "assign" {
        let spec = &q["task"];
        let base = source::load(&q["base"], &json!({}))?;
        check(
            old.is_null()
                && spec["base"] == base.key()
                && spec["role"].is_string()
                && spec["contract"].is_object(),
            "task or baseline",
        )?;
        let locks = names(&spec["locks"])?;
        names(&spec["read"])?;
        names(&spec["allow"])?;
        names(&spec["deny"])?;
        for (_, other) in obj(&h["tasks"]) {
            if other["status"] == "active" {
                for lock in &locks {
                    check(
                        !names(&other["spec"]["locks"])?.iter().any(|k| {
                            format!("{k}/").starts_with(&format!("{lock}/"))
                                || format!("{lock}/").starts_with(&format!("{k}/"))
                        }),
                        "overlapping lock",
                    )?;
                }
            }
        }
        h["tasks"][id] = json!({"spec":spec,"status":"active"});
    } else {
        check(old["status"] == "active", "inactive task")?;
        match action {
            "submit" => {
                let p = source::load(&q["base"], &json!({}))?;
                check(old["spec"]["base"] == p.key(), "stale task")?;
                let d = p.doc();
                let candidate = merge::patch(&d, &q["patch"])?;
                let changes = merge::edits(&d, &candidate)?;
                merge::authorize(&changes, &old["spec"])?;
                for (other, t) in obj(&h["tasks"]) {
                    if other != id && t["status"] == "active" {
                        merge::authorize(
                            &changes,
                            &json!({"allow":old["spec"]["allow"],"deny":t["spec"]["locks"]}),
                        )?;
                    }
                }
                check(
                    candidate["contract"] == d["contract"]
                        && obj(&old["spec"]["contract"])
                            .all(|(k, v)| candidate.pointer(k) == Some(v)),
                    "interface contract changed",
                )?;
                push(
                    &mut h["queue"],
                    json!({"id":id,"patch":q["patch"],"digest":digest(&candidate),"evidence":q["evidence"],"status":"pending_review"}),
                );
                h["tasks"][id]["status"] = json!("queued")
            }
            "handoff" => h["tasks"][id]["spec"]["role"] = json!(text(&q["role"])?),
            "cancel" => h["tasks"][id]["status"] = json!("cancelled"),
            _ => return Err("E_REVIEW task operation".into()),
        }
    }
    h["last"] = json!({"action":action,"id":id});
    Ok(())
}
pub(super) fn api(q: &Value) -> Res<Value> {
    if q["op"] == "evidence" {
        return evidence(q);
    }
    let root = Path::new(text(&q["dir"])?);
    let mut h = read(root, q["at"].as_u64())?;
    if let Some(anchor) = q.get("anchor") {
        check(*anchor == h["digest"], "unexpected ledger head")?
    }
    if q["op"] == "review_status" {
        if q["view"] == "full" {
            return Ok(h);
        }
        if let Some(id) = q["id"].as_str() {
            let t = &h["tasks"][id];
            let mut d = json!({});
            if let Some(desc) = q.get("base") {
                let p = source::load(desc, &json!({}))?;
                check(p.key() == t["spec"]["base"], "stale context")?;
                let doc = p.doc();
                for k in names(&t["spec"]["read"])? {
                    d[&k] = doc.pointer(&k).cloned().unwrap_or_default();
                }
            }
            return Ok(json!({"task":t,"context":d,"rev":h["rev"]}));
        }
        if q["since"] == h["rev"] {
            return Ok(json!({"rev":h["rev"],"changed":false}));
        }
    } else {
        check(uint(&h["rev"]) < 99999, "review ledger full")?;
        check(
            q["revision"] == h["rev"] && q.get("at").is_none(),
            "stale ledger revision",
        )?;
        if q["op"] == "record" {
            record(&mut h, q)?
        } else {
            work(&mut h, q)?
        }
        fs::create_dir_all(root).map_err(store::io)?;
        let rev = uint(&h["rev"]) + 1;
        h["parent"] = h["digest"].take();
        map(&mut h)?.remove("digest");
        h["rev"] = json!(rev);
        h["time_ms"] = json!(stamp());
        let raw = h.to_string();
        let seal = fab::hash(&raw);
        store::publish(
            &root.join(format!("{rev:08}.review")),
            &json!({"body":raw,"digest":seal}).to_string(),
        )?;
        h["digest"] = json!(seal);
    }
    Ok(
        json!({"rev":h["rev"],"head":h["digest"],"last":h["last"]["action"],"events":h["last"]["events"],"queued":list(&h["queue"]).len(),"automated":h["last"]["review"]["status"],"human":"unverified","factory":"unverified","hardware":"unverified"}),
    )
}
