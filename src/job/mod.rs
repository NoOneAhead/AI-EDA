//! Deterministic engineering jobs on immutable, independently verifiable design snapshots.
use crate::{design, engine::Snapshot, fab, mfg, model::*};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    path::{Path, PathBuf},
    rc::Rc,
    time::Instant,
};
mod actions;
mod budget;
mod evaluate;
mod graph;
mod planner;
pub(crate) mod review;
mod store;
pub(crate) use budget::{checkpoint, metered, spend};
use planner::*;
use store::{get, put};
fn digest(v: &Value) -> String {
    fab::hash(&v.to_string())
}
fn require(ok: bool, msg: &str) -> Res<()> {
    if ok {
        Ok(())
    } else {
        Err(format!("E_JOB {msg}"))
    }
}
fn list(v: &Value) -> &[Value] {
    v.as_array().map_or(&[], Vec::as_slice)
}
fn uint(v: &Value) -> u64 {
    v.as_u64().unwrap_or(0)
}
fn text(v: &Value) -> Res<&str> {
    v.as_str().ok_or("E_JOB expected text".into())
}
fn add(h: &mut Value, k: &str, amount: u64) {
    h[k] = json!(uint(&h[k]).saturating_add(amount))
}
fn push(h: &mut Value, x: Value) {
    h.as_array_mut().unwrap().push(x)
}
fn strip(v: &mut Value) {
    match v {
        Value::Array(a) => a.iter_mut().for_each(strip),
        Value::Object(m) => {
            m.retain(|k, _| {
                !k.ends_with("_us")
                    && !k.ends_with("_ns")
                    && !matches!(
                        k.as_str(),
                        "reuse_base" | "reuse_copper" | "compute_ms" | "cache_hits"
                    )
            });
            for y in m.values_mut() {
                strip(y)
            }
        }
        _ => {}
    }
}
fn validate(v: &Value) -> Res<()> {
    require(
        v.is_object() && (v["source"].is_string() || v["intent"].is_object()),
        "require source or intent",
    )?;
    for k in v.as_object().unwrap().keys() {
        require("source source_file source_hash intent intent_file intent_hash title freeze objectives budget channels manufacturing synthesis physical simulations goals experience mechanical protect priority_nets substitutions requirements variants strategy".split_whitespace().any(|s|s==k),&format!("unknown input {k}"))?
    }
    for k in [
        "freeze",
        "budget",
        "manufacturing",
        "synthesis",
        "mechanical",
        "requirements",
    ] {
        require(v.get(k).is_none_or(Value::is_object), k)?
    }
    for k in [
        "goals",
        "objectives",
        "physical",
        "simulations",
        "protect",
        "priority_nets",
        "substitutions",
        "variants",
    ] {
        require(
            v.get(k)
                .is_none_or(|x| x.as_array().is_some_and(|a| a.len() <= 128)),
            k,
        )?
    }
    if v.get("mechanical").is_some() {
        require(
            v["intent"].is_object() && v["source"].is_null(),
            "mechanical input requires synthesis, use board manufacture for existing designs",
        )?
    }
    require(
        v.get("channels")
            .is_none_or(|n| n.is_u64() && v["intent"].is_object()),
        "channels require intent",
    )?;
    for g in list(&v["goals"]) {
        require(
            ["min", "max"]
                .iter()
                .all(|k| g.get(*k).is_none_or(Value::is_number)),
            "goal interval",
        )?;
    }
    require(
        v.get("experience").is_none_or(Value::is_boolean),
        "experience flag",
    )?;
    require(
        v.get("strategy")
            .is_none_or(|x| x == "fifo" || x == "best_first"),
        "strategy",
    )?;
    require(
        v["manufacturing"].get("op").is_none(),
        "job owns manufacturing operation",
    )?;
    require(
        v["freeze"]
            .as_object()
            .into_iter()
            .flatten()
            .all(|(k, _)| matches!(k.as_str(), "parts" | "regions" | "nets")),
        "freeze keys",
    )?;
    require(
        v["source"].as_str().is_none_or(|s| s.len() <= 131072),
        "source size",
    )?;
    require(
        matches!(v["channels"].as_u64().unwrap_or(1), 1 | 2 | 4),
        "channels",
    )?;
    let mut ids = BTreeSet::new();
    for c in list(&v["goals"]) {
        let id = text(&c["metric"])?;
        require(
            ids.insert(id)
                && !id.is_empty()
                && (c["min"].is_number() || c["max"].is_number())
                && c.get("hard").is_none_or(Value::is_boolean),
            "invalid or duplicate metric",
        )?;
        if let (Some(a), Some(b)) = (c["min"].as_f64(), c["max"].as_f64())
            && a > b
        {
            return Err(format!("E_CONFLICT empty interval {id}"));
        }
    }
    let mut names = BTreeSet::new();
    for k in ["simulations", "physical"] {
        for c in list(&v[k]) {
            let s = text(&c["id"])?;
            require(
                c["query"].is_object()
                    && !s.is_empty()
                    && s.chars().all(|v| v.is_ascii_alphanumeric() || v == '_')
                    && names.insert(s)
                    && c.get("hard").is_none_or(Value::is_boolean),
                "analysis query or repeated ID",
            )?
        }
    }
    for k in v["requirements"]
        .as_object()
        .into_iter()
        .flatten()
        .map(|(k, _)| k)
    {
        require(
            matches!(
                k.as_str(),
                "allow_rebind" | "bindings" | "supply_v" | "stress" | "known" | "required_probes"
            ),
            "unknown requirement",
        )?;
    }
    if v["requirements"].get("stress").is_some() {
        require(
            v["requirements"]["stress"] == "reference_box"
                && v["requirements"]["supply_v"].is_array(),
            "stress envelope",
        )?
    }
    if v["requirements"].get("supply_v").is_some() {
        require(v["intent"].is_object(), "supply requires intent")?
    }
    for name in ["required_probes", "known"] {
        if let Some(a) = v["requirements"].get(name) {
            require(
                a.is_array() && !list(a).is_empty() && list(a).iter().all(Value::is_string),
                "requirement names",
            )?
        }
    }
    for k in list(&v["substitutions"]) {
        require(
            k["part"].is_string()
                && k["allow"].is_array()
                && list(&k["allow"]).len() <= 32
                && list(&k["allow"]).iter().all(Value::is_string)
                && v["intent"].is_null(),
            "allowed part alternatives on board only",
        )?
    }
    for k in ["parts", "nets", "regions"] {
        require(
            v["freeze"].get(k).is_none_or(Value::is_array),
            "freeze lists",
        )?
    }
    require(
        v["requirements"]
            .get("bindings")
            .is_none_or(Value::is_object),
        "bindings",
    )?;
    require(
        v["budget"]["output_bytes"]
            .as_u64()
            .is_none_or(|n| n >= 192),
        "summary limit below 192",
    )?;
    budget::validate(&v["budget"])
}

fn selected<'a>(h: &'a Value, q: &Value) -> Res<&'a Value> {
    state(h, q.get("state").unwrap_or(&h["best"])).ok_or_else(|| "E_JOB no such state".into())
}
fn brief(h: &Value) -> Value {
    let s = state(h, &h["best"]).unwrap_or(&Value::Null);
    let mut key = json!({});
    for name in [
        "dfm",
        "dfa",
        "assembly_um",
        "edge_um",
        "accessible",
        "coverage_ppm",
        "cash",
        "conversion_usd",
        "total_usd",
        "gain",
        "bias",
        "cutoff",
        "drop",
        "vias",
        "length_um",
    ] {
        if let Some(v) = s["metrics"].get(name) {
            key[name] = v.clone()
        }
    }
    let mut result = json!({"job":h["job"],"rev":h["rev"],"status":h["status"],"best_observed":h["best"],"quality":s["quality"],"evidence":s["evidence"],"metrics":key,"causes":s["root_causes"],"last_action":s["kind"],"difference":s["difference"],"remaining":budget::remaining(h),"used":h["used"],"pending":list(&h["queue"]).len(),"reason":h["stop_reason"].as_str().or_else(||s["error"].as_str()).map(|x|x.chars().take(140).collect::<String>()),"first_ms":h["first_ms"],"pareto_count":list(&h["pareto"]).len()});
    if s["quality"]["eligible"] == true {
        result["candidate"] = s["id"].clone()
    }
    let cap = budget::limit(h, "output_bytes") as usize;
    for k in [
        "difference",
        "causes",
        "metrics",
        "reason",
        "used",
        "remaining",
        "evidence",
        "job",
        "best_observed",
        "candidate",
        "quality",
    ] {
        if result.to_string().len() <= cap {
            break;
        }
        result.as_object_mut().unwrap().remove(k);
        result["truncated"] = json!(true);
    }
    result
}
fn equivalent(x: &Value, y: &Value) -> bool {
    match (x, y) {
        (Value::Number(a), Value::Number(b)) => {
            let (p, q) = (a.as_f64().unwrap(), b.as_f64().unwrap());
            (p - q).abs() <= 1e-12 * p.abs().max(q.abs()).max(1.)
        }
        (Value::Array(a), Value::Array(b)) => {
            a.len() == b.len() && a.iter().zip(b).all(|(p, q)| equivalent(p, q))
        }
        (Value::Object(a), Value::Object(b)) => {
            a.len() == b.len()
                && a.iter()
                    .all(|(k, v)| b.get(k).is_some_and(|w| equivalent(v, w)))
        }
        _ => x == y,
    }
}
fn replay(root: &Path, input: &Value, h: &Value, q: &Value, export: bool) -> Res<Value> {
    let st = selected(h, q)?;
    let spec = get(root, &st["spec"])?;
    let saved = get(root, &st["evidence"])?;
    let mut ctx = evaluate::Session::default();
    if input["freeze"].is_object()
        && let Some(base) = list(&h["states"]).iter().find(|x| x["error"].is_null())
    {
        let old = get(root, &base["spec"])?;
        ctx.base = Some(Rc::new(Snapshot::build(
            text(&old["source"])?.to_owned(),
            None,
        )?));
    }
    let mut current = evaluate::facts(input, &spec, &mut ctx)?;
    require(st["error"].is_null(), "failed state")?;
    for k in ["quality", "metrics"] {
        require(
            equivalent(&current[k], &st[k]),
            &format!("cold state mismatch {k}"),
        )?
    }
    let mut expected = saved;
    for x in [&mut current, &mut expected] {
        x.as_object_mut().unwrap().remove("reuse");
        strip(x)
    }
    for (k, v) in expected.as_object().unwrap() {
        require(
            equivalent(v, &current[k]),
            &format!("cold evidence mismatch {k}"),
        )?
    }
    require(
        current.as_object().unwrap().len() == expected.as_object().unwrap().len(),
        "incomplete evidence",
    )?;
    let mut report = json!({"state":st["id"],"job":h["job"],"quality":current["quality"],"match":true,"mode":"cold","candidate_only":true});
    if export {
        require(st["quality"]["eligible"] == true, "ineligible candidate")?;
        let mut p = spec["process"].clone();
        p["op"] = json!("manufacturing_package");
        let dest = Path::new(text(&q["out"])?);
        require(!dest.exists(), "new directory required")?;
        report["package"] =
            mfg::request(ctx.board.as_ref().unwrap(), &p, Some(dest), &mut ctx.mfg)?["package"]
                .clone();
    }
    Ok(report)
}
fn inspect(root: &Path, h: &Value, q: &Value, op: &str) -> Res<Value> {
    let view = q["view"].as_str().unwrap_or("summary");
    match (op, view) {
        ("inspect", "summary") => return Ok(brief(h)),
        ("inspect", "manifest") => return Ok(h.clone()),
        ("inspect", "states" | "experience" | "queue" | "pareto") => return Ok(h[view].clone()),
        ("inspect", "archive") => return get(root, &h["archives"][uint(&q["index"]) as usize]),
        ("propose" | "plan", _) => {
            let mut todo = list(&h["queue"]).to_vec();
            todo.sort_by_key(|v| uint(&v["priority"]));
            return Ok(
                json!({"pending":todo.len(),"actions":todo.iter().take(q["limit"].as_u64().unwrap_or(3) as usize).map(|x|get(root,&x["action"])).collect::<Res<Vec<_>>>()?}),
            );
        }
        ("compare", _) => {
            let read = |id: &Value| get(root, &state(h, id).ok_or("E_JOB state")?["evidence"]);
            return Ok(difference(&read(&q["a"])?, &read(&q["b"])?));
        }
        _ => {}
    }
    let st = selected(h, q)?;
    if op == "inspect" && matches!(view, "spec" | "action" | "evidence") {
        return get(root, &st[view]);
    }
    if op == "inspect" && view == "state" {
        return Ok(st.clone());
    }
    let e = get(root, &st["evidence"])?;
    match op {
        "explain" => graph::explain(&e["graph"], text(&q["target"])?, q["reverse"] == true),
        "diagnose" => {
            let mut out = json!({"issues":list(&e["diagnostics"]).len(),"top":[],"need":e["missing_inputs"],"evidence":st["evidence"]});
            for issue in list(&e["diagnostics"])
                .iter()
                .take(q["limit"].as_u64().unwrap_or(3) as usize)
            {
                push(
                    &mut out["top"],
                    json!({"cause":issue["root"],"confidence":issue["confidence"],"count":list(&issue["evidence"]).len(),"symptom":issue["example"],"action":issue["options"]}),
                );
                if out.to_string().len() > budget::limit(h, "output_bytes") as usize {
                    out["top"].as_array_mut().unwrap().pop();
                    out["truncated"] = json!(true);
                    break;
                }
            }
            Ok(out)
        }
        "inspect" if e.get(view).is_some() => Ok(e[view].clone()),
        "preflight" => crate::electric::cli(text(&get(root, &st["spec"])?["source"])?, &q["query"]),
        _ => Err("E_JOB unknown operation or view".into()),
    }
}

pub fn api(root: &Path, q: &Value) -> Res<Value> {
    let op = q["op"].as_str().unwrap_or("inspect");
    let create = op == "create";
    let readonly = matches!(
        op,
        "inspect" | "compare" | "explain" | "diagnose" | "plan" | "propose" | "preflight"
    );
    require(
        q.is_object() && (!create || q.get("base").is_none()),
        "request object or unexpected base",
    )?;
    let (input, mut h) = if create {
        store::create(root, q["input"].clone())?
    } else {
        store::open(root, !readonly)?
    };
    if let Some(base) = q.get("base") {
        require(*base == h["rev"], "revision conflict")?
    }
    if !create && !store::current(&input, &h)? {
        return Ok(
            json!({"job":h["job"],"status":"stale","reason":"input or library changed","action":"create a new job with current inputs"}),
        );
    }
    if readonly {
        if let Some(from) = q.get("since") {
            let old = state(&h, from).ok_or("E_JOB invalid since state")?;
            let best = selected(&h, q)?;
            return Ok(
                json!({"rev":h["rev"],"state":best["id"],"change":difference(&get(root,&old["evidence"])?,&get(root,&best["evidence"])?)}),
            );
        }
        return inspect(root, &h, q, op);
    }
    if matches!(op, "verify" | "export") {
        return replay(root, &input, &h, q, op == "export");
    }
    require(h["status"] != "cancelled", "cancelled job")?;
    if matches!(op, "pause" | "cancel") {
        let status = if op == "pause" { "paused" } else { "cancelled" };
        fs::write(root.join("stop"), status).map_err(store::io)?;
        h["status"] = json!(status);
        store::commit(root, &mut h)?;
        return Ok(brief(&h));
    }
    if let Some(ex) = q.get("extend") {
        require(ex.is_object(), "budget")?;
        budget::validate(ex)?;
        for (k, v) in ex.as_object().unwrap() {
            require(uint(v) >= budget::limit(&h, k), "cannot reduce budget")?;
            h["budget"][k] = v.clone()
        }
    }
    if op == "experience" {
        if let Some(k) = q["clear"].as_str() {
            if k == "*" {
                h["experience"] = json!({})
            } else {
                h["experience"].as_object_mut().unwrap().remove(k);
            }
        }
        if let Some(b) = q["enabled"].as_bool() {
            h["experience_enabled"] = json!(b)
        }
        store::commit(root, &mut h)?;
        return Ok(brief(&h));
    }
    if matches!(op, "branch" | "rollback" | "design_goal") {
        let parent = selected(&h, q)?.clone();
        let spec = get(root, &parent["spec"])?;
        if let Some(v) = q.get("objectives") {
            require(v.is_array(), "objectives")?;
            h["objectives"] = v.clone()
        }
        require(
            list(&h["states"]).len() < (budget::limit(&h, "branches") as usize),
            "branch limit, extend before continuing",
        )?;
        add(&mut h, "epoch", 1);
        h["status"] = json!("ready");
        h["queue"] = json!([]);
        h["first_ms"] = Value::Null;
        rank(&mut h);
        schedule(
            root,
            &mut h,
            &parent["id"],
            spec,
            actions::record(
                op,
                "revalidate saved state under original gates",
                json!({}),
                0,
            ),
            0,
        )?;
        store::commit(root, &mut h)?;
    } else {
        require(
            matches!(
                op,
                "create" | "run" | "resume" | "repair" | "optimize" | "evaluate"
            ),
            "unsupported job operation",
        )?
    }
    if !matches!(op, "create" | "branch" | "rollback" | "design_goal") || q["run"] == true {
        if root.join("stop").exists() {
            fs::remove_file(root.join("stop")).map_err(store::io)?
        }
        h["stop_reason"] = Value::Null;
        h["status"] = json!("ready");
        drive(root, &input, &mut h, q)?;
        if !store::current(&input, &h)? {
            return Ok(json!({"status":"stale","reason":"inputs changed during job"}));
        }
    }
    Ok(brief(&h))
}
