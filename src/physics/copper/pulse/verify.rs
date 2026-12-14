//! Evidence is data. No external pass flags are accepted as numeric evidence.
use super::*;
use std::collections::{BTreeMap as Map, BTreeSet as Set};

pub(super) fn execute(q: &Value) -> V {
    let r = match string(q, "op")? {
        "sample_audit" => samples(q),
        "repair" => repair(q),
        "compare_repairs" => rank(q),
        "verify_system" | "diagnose" => verify(q),
        _ => Err(invalid("engineering op")),
    }?;
    Ok(if q["detail"] == true {
        r
    } else {
        r["summary"].clone()
    })
}

fn samples(q: &Value) -> V {
    let a = pos(q, "accuracy_a")?;
    let n = count(q, "channels", 3, 128)?;
    if n == 0 {
        return Err(invalid("channels"));
    }
    let mut groups = Map::new();
    let mut rejects = vec![];
    let (mut valid, mut accurate, mut combined, mut direct, mut worst) = (0, 0, 0, 0, 0_f64);
    let mut why = Map::new();
    let mut rows = vec![];
    let points = list(q, "points", 100_000)?;
    if points.is_empty() {
        return Err(invalid("empty coverage"));
    }
    for (j, p) in points.iter().enumerate() {
        let time = rf::nonnegative(p, "time_s")?;
        let drive = p
            .get("drive")
            .filter(|x| x.is_string() || x.is_number())
            .ok_or("E_DRIVE")?;
        let corner = p["corner"].as_u64().ok_or("E_CORNER")?;
        let phase = p["phase"]
            .as_u64()
            .filter(|i| *i < n as u64)
            .ok_or("E_PHASE")? as usize;
        let e = num(p, "phase_error_a")?.abs();
        let window = p["valid"].as_bool().ok_or("E_WINDOW")?;
        let observable = p["observable"].as_bool().ok_or("E_OBSERVABLE")?;
        if window && !observable {
            return Err(invalid("inconsistent visibility"));
        }
        let ok = window && e <= a;
        let phases = groups
            .entry((drive.to_string(), corner, time.to_bits()))
            .or_insert_with(Map::new);
        if phases.insert(phase, ok).is_some() {
            return Err(invalid("duplicate sample"));
        }
        valid += usize::from(window);
        direct += usize::from(observable);
        accurate += usize::from(e <= a);
        combined += usize::from(ok);
        if window {
            worst = worst.max(e);
            if !ok {
                rejects.push(j)
            }
        }
        if !ok {
            *why.entry(if window {
                "accuracy"
            } else {
                string(p, "status")?
            })
            .or_insert(0usize) += 1;
        }
        rows.push(json!({"point":j,"observable":observable,"window":window,"within_error":e<=a,"joint":ok,"margin_a":a-e}));
    }
    let complete = groups.values().all(|z| z.len() == n)
        && points.len() == count(q, "expected", points.len(), 100_000)?;
    let simultaneous = groups
        .values()
        .filter(|x| x.len() == n && x.values().all(|v| *v))
        .count();
    let summary = json!({"ok":true,"total":points.len(),"complete":complete,"observable":direct,"valid":valid,"accurate":accurate,"combined":combined,"rejected":rejects.len(),"worst_valid":(valid!=0).then_some(worst),"groups":groups.len(),"simultaneous":simultaneous,"status":if !complete{"BLOCKED"}else if combined==points.len(){"PASS"}else{"FAIL"}});
    Ok(json!({"ok":true,"summary":summary,"counterexamples":rejects,"breakdown":why,"rows":rows}))
}
fn proof<'a>(facts: &'a Value, r: &Value) -> Option<&'a Value> {
    let root = facts.get(r["artifact"].as_str()?)?;
    root.pointer(r["pointer"].as_str()?)
        .filter(|z| !z.is_null())
}
fn verify(q: &Value) -> V {
    let spec = q["requirements"].as_object().ok_or("E_REQUIREMENTS")?;
    let mut bindings = Set::new();
    let mut ids = Set::new();
    let mut rows = vec![];
    let mut graph = vec![];
    let mut count_by = Map::new();
    let mut modules: Map<String, Vec<&str>> = Map::new();
    let mut failures = 0;
    let mut unknown = 0;
    let mut required = 0;
    let mut worst: Map<&str, (f64, &str)> = Map::new();
    let mut upstream = Map::new();
    for r in list(q, "bindings", 4096)? {
        let id = string(r, "id")?;
        if id.is_empty() || !ids.insert(id) {
            return Err(invalid("duplicate requirement"));
        }
        let module = string(r, "module")?;
        let method = string(r, "method")?;
        let key = string(r, "key")?;
        let unit = string(r, "unit")?;
        for k in [
            "type",
            "source",
            "condition",
            "model",
            "artifact",
            "pointer",
        ] {
            if string(r, k)?.is_empty() {
                return Err(invalid("traceability"));
            }
        }
        for k in ["parts", "ports"] {
            if !r[k].is_array() {
                return Err(invalid("requirement scope"));
            }
        }
        let hard = r["hard"].as_bool().ok_or("E_HARD")?;
        let limit = spec.get(key).ok_or("E_UNKNOWN_REQUIREMENT")?;
        bindings.insert(key);
        let fact = proof(&q["evidence"], r);
        let mut margin = None;
        let mut cause = "outside limit";
        let dep = r["requires"]
            .as_array()
            .into_iter()
            .flatten()
            .find(|i| i.as_str().and_then(|s| upstream.get(s)) != Some(&"PASS"));
        let v = || fact.and_then(Value::as_f64).ok_or("E_QUANTITY");
        let lim = || limit.as_f64().ok_or("E_LIMIT");
        let mut status = if method == "unsupported" {
            "UNSUPPORTED"
        } else if let Some(data) = fact {
            match method {
                "max" | "min" | "interval" => {
                    let x = v()?;
                    let m = match method {
                        "max" => lim()? - x,
                        "min" => x - lim()?,
                        _ => (x - num(limit, "min")?).min(num(limit, "max")? - x),
                    };
                    if !m.is_finite() {
                        return Err(invalid("nonfinite margin"));
                    }
                    margin = Some(m);
                    let w = worst.entry(unit).or_insert((m, id));
                    if m < w.0 {
                        *w = (m, id);
                    }
                    if m >= 0. { "PASS" } else { "FAIL" }
                }
                "equal" => {
                    // Compare an integer and a JSON decimal by exact representable value.
                    // Leave distinct large integer IDs distinct beyond IEEE-754 precision.
                    let same_number = limit
                        .as_f64()
                        .zip(data.as_f64())
                        .is_some_and(|(x, y)| x == y && x.abs() < 9_007_199_254_740_992.);
                    if limit == data || same_number {
                        "PASS"
                    } else {
                        "FAIL"
                    }
                }
                "contains" => {
                    if data.as_array().ok_or("E_SET")?.contains(limit) {
                        "PASS"
                    } else {
                        "FAIL"
                    }
                }
                "all" => {
                    let a = data.as_array().ok_or("E_STATUSES")?;
                    if a.iter().any(|x| x == "FAIL") {
                        "FAIL"
                    } else if !a.is_empty() && a.iter().all(|x| x == "PASS") {
                        "PASS"
                    } else {
                        "UNKNOWN"
                    }
                }
                "evidence" => {
                    if data.is_array() && data.as_array().is_some_and(|x| !x.is_empty()) {
                        "PASS"
                    } else {
                        "UNKNOWN"
                    }
                }
                _ => return Err(invalid("comparison method")),
            }
        } else {
            "UNKNOWN"
        };
        if r.get("requires").is_some_and(|v| !v.is_array()) {
            return Err(invalid("requires list"));
        }
        if status == "PASS" && dep.is_some() {
            status = "BLOCKED";
        }
        if matches!(status, "UNKNOWN" | "UNSUPPORTED" | "BLOCKED") {
            cause = match status {
                "BLOCKED" => "prerequisite",
                "UNKNOWN" => "missing or inconclusive evidence",
                _ => "no qualified solver",
            };
        }
        upstream.insert(id, status);
        if hard {
            required += 1;
            failures += usize::from(status == "FAIL");
            unknown += usize::from(!matches!(status, "FAIL" | "PASS"));
            modules.entry(module.into()).or_default().push(status)
        }
        *count_by.entry(status).or_insert(0usize) += 1;
        if status != "PASS" {
            let mut sources = vec![];
            for c in r["causes"].as_array().into_iter().flatten() {
                let value = proof(&q["evidence"], c).and_then(Value::as_f64);
                let sensitivity = real(c, "sensitivity", 1.)?;
                sources.push(json!({"root":string(c,"root")?,"value":value,"gradient":sensitivity,"impact":value.map(|v|v*sensitivity),"artifact":c["artifact"],"pointer":c["pointer"]}))
            }
            sources.sort_by(|x, y| {
                y["impact"]
                    .as_f64()
                    .unwrap_or_default()
                    .abs()
                    .total_cmp(&x["impact"].as_f64().unwrap_or_default().abs())
            });
            graph.push(json!({"id":id,"module":module,"category":r["type"],"reason":cause,"status":status,"blocked_by":dep,"causes":sources,"affected":r["parts"],"ports":r["ports"]}));
        }
        rows.push(json!({"requirement":r,"limit":limit,"measured":fact,"margin":margin,"status":status,"reason":(status!="PASS").then_some(cause),"blocked_by":dep}));
    }
    let unbound = spec
        .keys()
        .filter(|k| !bindings.contains(k.as_str()))
        .collect::<Vec<_>>();
    let state = |states: &Vec<&str>| {
        if states.contains(&"FAIL") {
            "FAIL"
        } else if states.iter().all(|&s| s == "PASS") {
            "PASS"
        } else {
            "BLOCKED"
        }
    };
    let sections = modules
        .iter()
        .map(|(m, v)| (m, state(v)))
        .collect::<Map<_, _>>();
    let blocked = unknown + unbound.len();
    let status = if failures > 0 {
        "FAIL"
    } else if blocked > 0 || required == 0 {
        "BLOCKED"
    } else {
        "PASS"
    };
    let summary = json!({"ok":true,"status":status,"hard":required,"failed":failures,"blocked":blocked,"counts":count_by,"modules":sections,"unbound":unbound.len(),"physical_approval":null});
    Ok(
        json!({"ok":true,"summary":summary,"unbound":unbound,"checks":rows,"issues":graph,"worst_by_unit":worst,"evidence_digest":hash(&q["evidence"].to_string())}),
    )
}

fn digest(v: &Value) -> String {
    hash(&v.to_string())
}
fn mutate(base: &Value, rule: &Value) -> V {
    let mut v = base.clone();
    let mut inverse = vec![];
    let mut changed = Set::new();
    for change in list(rule, "edits", 1024)? {
        let pointer = string(change, "path")?;
        if !pointer.starts_with('/') || !changed.insert(pointer) {
            return Err(invalid("duplicate transaction path"));
        }
        let slot = v.pointer_mut(pointer).ok_or("E_PATCH path")?;
        if let Some(prev) = change.get("from")
            && prev != slot
        {
            return Err("E_CONFLICT preimage".into());
        }
        let new = change.get("to").ok_or("E_PATCH missing after")?;
        if new == slot {
            return Err(invalid("empty edit"));
        }
        inverse.push(json!({"path":pointer,"from":new,"to":slot}));
        *slot = new.clone();
    }
    if inverse.is_empty() {
        return Err(invalid("empty transaction"));
    }
    inverse.reverse();
    let key = digest(&v);
    let mut dirty = Set::new();
    for p in changed {
        dirty.insert(p.to_owned());
    }
    Ok(json!({"state":v,"key":key,"rollback":{"base":key,"edits":inverse},"paths":dirty}))
}
fn repair(q: &Value) -> V {
    let state = q.get("state").ok_or("E_STATE")?;
    let base = digest(state);
    let mut seen = Set::new();
    seen.insert(base.clone());
    for k in q["failed"].as_array().into_iter().flatten() {
        seen.insert(k.as_str().ok_or("E_FAILED")?.to_owned());
    }
    let mut choices = vec![];
    let mut rule_ids = Set::new();
    let mut skipped = vec![];
    let mut blocked = vec![];
    if let Some(t) = q.get("transaction") {
        if t["base"] != base {
            return Err("E_CONFLICT branch".into());
        }
        let mut v = mutate(state, t)?;
        let mut valid = true;
        if q["route"] == true {
            if v["state"]["op"] != "hardware_system" {
                return Err(invalid("route requires a complete system contract"));
            }
            let result = hardware::run(&v["state"])
                .unwrap_or_else(|error| json!({"ok":false,"error":error}));
            valid = result["ok"] == true;
            v["recheck"] = result;
            if !valid {
                v["rejected"] = v["key"].take();
                v["key"] = json!(base);
                v["state"] = state.clone();
                v["rollback"] = Value::Null;
            }
        }
        v["ok"] = json!(valid);
        v["summary"] = json!({"ok":valid,"key":v["key"],"base":base,"rolled_back":!valid});
        return Ok(v);
    }
    let issues = verify(&q["verification"])?;
    for rule in list(q, "rules", 1024)? {
        let id = string(rule, "id")?;
        if !rule_ids.insert(id) {
            return Err(invalid("duplicate repair rule"));
        }
        let reason = issues["issues"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|x| x["category"] == rule["when"] && x["status"] != "UNSUPPORTED")
            .map(|x| &x["id"])
            .collect::<Vec<_>>();
        if reason.is_empty() {
            continue;
        }
        let Ok(mut v) = mutate(state, rule) else {
            blocked.push(id);
            continue;
        };
        if !seen.insert(string(&v, "key")?.to_owned()) {
            skipped.push(id);
            continue;
        }
        let mut dirty = Set::new();
        for p in list(&v, "paths", 1024)? {
            dirty.insert(p.as_str().ok_or("E_DIRTY")?);
        }
        let edges = q["dependencies"].as_object().ok_or("E_DEPENDENCY")?;
        loop {
            let n = dirty.len();
            for (a, b) in edges {
                if dirty.contains(a.as_str()) {
                    for x in b.as_array().ok_or("E_GRAPH")? {
                        dirty.insert(x.as_str().ok_or("E_EDGE")?);
                    }
                }
            }
            if dirty.len() == n {
                break;
            }
        }
        let affected = json!(dirty);
        v["invalidated"] = affected;
        v["candidate"] = json!(id);
        v["reason"] = json!(reason);
        v["transaction"] = json!({"base":base,"edits":rule["edits"]});
        for k in ["operation", "estimate", "risk"] {
            v[k] = rule.get(k).ok_or("E_PROVENANCE")?.clone();
        }
        choices.push(v);
    }
    let head = json!({"ok":true,"key":base,"generated":choices.len(),"inapplicable":blocked.len(),"duplicates":skipped.len()});
    Ok(json!({"ok":true,"summary":head,"branches":choices,"skipped":skipped,"conflicts":blocked}))
}

fn rank(q: &Value) -> V {
    let mut choices = vec![];
    let mut best = None;
    let mut ids = Set::new();
    let mut minimum = vec![];
    let mut feasible = false;
    let mut frontier: Vec<(&str, Vec<f64>)> = Vec::new();
    let dominates = |a: &[f64], b: &[f64]| {
        a[..2] < b[..2]
            || (a[..2] == b[..2]
                && a[2..] != b[2..]
                && a[2..].iter().zip(&b[2..]).all(|(x, y)| x <= y))
    };
    let axes = list(q, "minimize", 64)?;
    for v in list(q, "candidates", 4096)? {
        let id = string(v, "id")?;
        if !ids.insert(id) {
            return Err(invalid("duplicate candidate"));
        }
        let check = verify(&v["verification"])?;
        if check["summary"]["hard"] == 0 {
            return Err(invalid("no acceptance bindings"));
        }
        let mut scores = vec![
            num(&check["summary"], "failed")? + num(&check["summary"], "blocked")?,
            num(&check["summary"], "blocked")?,
        ];
        for k in axes {
            scores.push(num(&v["metrics"], k.as_str().ok_or("E_AXIS")?)?)
        }
        if minimum.is_empty() || scores < minimum {
            best = Some(id);
            minimum = scores.clone();
            feasible = check["summary"]["status"] == "PASS"
        }
        if !frontier.iter().any(|(_, x)| dominates(x, &scores)) {
            frontier.retain(|(_, x)| !dominates(&scores, x));
            frontier.push((id, scores.clone()));
        }
        choices.push(json!({"id":id,"objectives":scores,"verification":check["summary"]}));
    }
    let summary =
        json!({"ok":true,"selected":best,"tested":choices.len(),"all_bound_pass":feasible});
    Ok(
        json!({"ok":true,"summary":summary,"rank":choices,"minimize":axes,"frontier":frontier.iter().map(|x|x.0).collect::<Vec<_>>()}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn decimal_equality_and_tradeoffs() {
        let mut v = json!({"requirements":{"f":20000},"bindings":[{"unit":"Hz","hard":true,"module":"power","source":"test","type":"clock","condition":"running","artifact":"d","model":"M","method":"equal","pointer":"/f","parts":[],"ports":[],"id":"f","key":"f"}],"evidence":{"d":{"f":20000.0}}});
        assert_eq!(verify(&v).unwrap()["summary"]["status"], "PASS");
        let q = json!({"minimize":["w","s"],"candidates":[{"id":"a","metrics":{"w":1,"s":2},"verification":v},{"id":"b","metrics":{"w":2,"s":1},"verification":v},{"id":"c","metrics":{"w":3,"s":2},"verification":v}]});
        assert_eq!(rank(&q).unwrap()["frontier"], json!(["a", "b"]));
        v["requirements"]["f"] = json!(9007199254740993u64);
        v["evidence"]["d"]["f"] = json!(9007199254740992u64);
        assert_eq!(verify(&v).unwrap()["summary"]["status"], "FAIL");
    }
    #[test]
    fn rollback_rejects_unrelated_state() {
        let state = json!({"module":{"parts":["a","b"]}});
        let v = mutate(
            &state,
            &json!({"edits":[{"path":"/module/parts/1","to":"c"}]}),
        )
        .unwrap();
        let mut q = json!({"state":v["state"],"transaction":v["rollback"]});
        assert_eq!(repair(&q).unwrap()["state"], state);
        q["state"]["module"]["parts"][0] = json!("d");
        assert!(repair(&q).is_err())
    }
    #[test]
    fn coverage_requires_all_channels_and_accuracy() {
        let p = json!({"phase":0,"drive":1,"corner":1,"time_s":1e-6,"observable":true,"valid":true,"phase_error_a":-0.11});
        let mut q = json!({"accuracy_a":0.1,"channels":2,"expected":2,"points":[p]});
        assert_eq!(samples(&q).unwrap()["summary"]["status"], "BLOCKED");
        q["points"] = json!([p, p]);
        assert!(samples(&q).is_err());
        q["points"][1]["phase"] = json!(1);
        q["points"][1]["phase_error_a"] = json!(0.1);
        let v = samples(&q).unwrap();
        assert_eq!(v["summary"]["combined"], 1);
        assert_eq!(v["summary"]["simultaneous"], 0);
    }
    #[test]
    fn absent_evidence_and_unbound_limits_never_pass() {
        let mut q = json!({"requirements":{"drop":1,"margin":0.2},"bindings":[{"id":"A","source":"test","condition":"on","model":"M","parts":[],"ports":[],"module":"power","key":"drop","type":"voltage","method":"max","hard":true,"unit":"V","artifact":"run","pointer":"/v"}]});
        assert_eq!(verify(&q).unwrap()["summary"]["blocked"], 2);
        q["evidence"] = json!({"run":{"v":2}});
        assert_eq!(verify(&q).unwrap()["summary"]["status"], "FAIL");
        q["evidence"]["run"]["v"] = json!(0.5);
        assert_eq!(verify(&q).unwrap()["summary"]["status"], "BLOCKED");
    }
}
