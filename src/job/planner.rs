use super::*;
pub fn start(root: &Path, input: &Value, h: &mut Value) -> Res<()> {
    let mut process = input["manufacturing"].clone();
    if process.is_null() {
        process = json!({})
    }
    let mut opts = input["synthesis"].clone();
    if opts.is_null() {
        opts = json!({})
    }
    if let Some(m) = input["intent"].get("function")
        && m != "mcu"
        && input["intent"]["tolerance"] == "corners"
    {
        opts["corners"] = json!(true)
    }
    let mut spec = json!({"process":process,"options":opts});
    if input["intent"].is_object() {
        spec["seed"] = input["intent"].clone()
    }
    if let Some(src) = input["source"].as_str() {
        spec["source"] = json!(src)
    }
    schedule(
        root,
        h,
        &Value::Null,
        spec,
        actions::record("baseline", "evaluate declared requirements", json!({}), 0),
        0,
    )
}
pub(super) fn schedule(
    root: &Path,
    h: &mut Value,
    parent: &Value,
    spec: Value,
    action: Value,
    depth: u64,
) -> Res<()> {
    if depth > budget::limit(h, "depth")
        || list(&h["states"]).len() + list(&h["queue"]).len()
            >= budget::limit(h, "branches") as usize
    {
        add(&mut h["used"], "truncated", 1);
        return Ok(());
    }
    let id = store::put_spec(root, &spec)?;
    if ["states", "queue"].iter().any(|k| {
        list(&h[*k])
            .iter()
            .any(|x| (x["spec"] == id || x["request"] == id) && x["epoch"] == h["epoch"])
    }) {
        add(&mut h["used"], "duplicates", 1);
        return Ok(());
    }
    let name = text(&action["kind"])?;
    let stat = &h["experience"][name];
    let bonus = if h["experience_enabled"] == false {
        0
    } else {
        (uint(&stat["improved"]) * 8) / (uint(&stat["attempts"]) + 1)
    };
    let parent_score = state(h, parent)
        .map(|v| quality_rank(v).0.min(1000))
        .unwrap_or(0);
    let candidate = json!({"parent":parent,"epoch":h["epoch"],"spec":id,"action":put(root,&action)?,"depth":depth,"priority":parent_score*100+uint(&action["rank"]).saturating_sub(bonus)+depth,"hint":bonus,"kind":name});
    push(&mut h["queue"], candidate);
    add(&mut h["used"], "branches", 1);
    Ok(())
}
pub fn state<'a>(h: &'a Value, id: &Value) -> Option<&'a Value> {
    list(&h["states"]).iter().find(|v| v["id"] == *id)
}
fn quality_rank(v: &Value) -> (u64, u64, u64) {
    let q = &v["quality"];
    (
        if q["eligible"] == true {
            0
        } else if v["error"].is_string() {
            1000
        } else {
            uint(&q["fail"]) + uint(&q["missing"]) + 1
        },
        uint(&q["unknown"]),
        uint(&v["violation_count"]),
    )
}
fn score(v: &Value, goal: &Value) -> f64 {
    let name = goal
        .as_str()
        .or_else(|| goal["metric"].as_str())
        .unwrap_or("");
    match v["metrics"][name].as_f64() {
        Some(x) if goal["direction"] == "max" => -x,
        Some(x) => x,
        None => f64::INFINITY,
    }
}
fn cmp(a: &Value, b: &Value, goals: &Value) -> std::cmp::Ordering {
    quality_rank(a)
        .cmp(&quality_rank(b))
        .then_with(|| {
            let margin = |v: &Value| v["worst_relative"].as_f64().unwrap_or(f64::NEG_INFINITY);
            margin(b).total_cmp(&margin(a))
        })
        .then_with(|| {
            list(goals)
                .iter()
                .map(|g| score(a, g).total_cmp(&score(b, g)))
                .find(|x| !x.is_eq())
                .unwrap_or(std::cmp::Ordering::Equal)
        })
        .then_with(|| uint(&a["depth"]).cmp(&uint(&b["depth"])))
}
pub fn rank(h: &mut Value) {
    let goals = &h["objectives"];
    let mut states: Vec<_> = list(&h["states"])
        .iter()
        .filter(|s| s["epoch"] == h["epoch"] && s["withdrawn"] != true)
        .collect();
    states.sort_by(|a, b| cmp(a, b, goals));
    let candidate = states.first().map_or(Value::Null, |s| s["id"].clone());
    let frontier: Vec<_> = states
        .iter()
        .filter(|a| {
            a["quality"]["eligible"] == true
                && !states.iter().any(|b| {
                    b["quality"]["eligible"] == true
                        && quality_rank(b) <= quality_rank(a)
                        && list(goals).iter().all(|g| score(b, g) <= score(a, g))
                        && (quality_rank(b) < quality_rank(a)
                            || list(goals).iter().any(|g| score(b, g) < score(a, g)))
                })
        })
        .map(|x| x["id"].clone())
        .collect();
    h["best"] = candidate;
    h["pareto"] = json!(frontier);
}
fn generate(root: &Path, h: &mut Value, input: &Value, task: &Value, spec: &mut Value) -> Res<()> {
    let mut archive = design::bridge::seed(&spec["seed"], &spec["options"])?;
    strip(&mut archive);
    let id = put(root, &archive)?;
    push(&mut h["archives"], id.clone());
    if list(&archive["candidates"]).is_empty() {
        return Err(format!(
            "E_SYNTHESIS {} {}",
            archive["summary"]["status"], archive["summary"]["reason"]
        ));
    }
    let mut pool = vec![];
    for row in list(&archive["candidates"]) {
        let mut trace = row["trace"].clone();
        let channels = input["channels"].as_u64().unwrap_or(1) as usize;
        let mut code = design::bridge::expand(text(&row["source"])?, &mut trace, channels)?;
        if let Some(board) = spec["source"].as_str() {
            let actual = crate::lang::compile(board, true)?;
            for (refdes, v) in trace["parts"].as_object().ok_or("E_MISSING parts")? {
                require(
                    actual
                        .electrical
                        .devices
                        .get(refdes)
                        .is_some_and(|m| v["mpn"] == *m),
                    "synthesized parts differ from board",
                )?;
            }
            code = board.to_string();
        } else if input["mechanical"].is_object() {
            code = actions::with_mech(&code, &input["mechanical"])
        }
        let binding = put(root, &json!({"intent":archive["intent"],"trace":trace}))?;
        pool.push(json!({"source":code,"binding_ref":binding,"intent":archive["intent"],"synthesis":id,"topology":row["topology"],"trace":trace,"process":spec["process"],"options":spec["options"]}))
    }
    *spec = pool.remove(0);
    for other in pool {
        schedule(
            root,
            h,
            &task["parent"],
            other,
            actions::record("synthesize", "alternative retained topology", json!({}), 30),
            uint(&task["depth"]),
        )?
    }
    Ok(())
}
fn evaluate_step(
    root: &Path,
    input: &Value,
    h: &mut Value,
    ctx: &mut evaluate::Session,
    task: &Value,
) -> Res<()> {
    checkpoint()?;
    let mut spec = get(root, &task["spec"])?;
    let estimate = (8 << 20) + h.to_string().len() * 3 + spec.to_string().len() * 4;
    if estimate as u64 > budget::limit(h, "memory_mib") << 20 {
        return Err("E_BUDGET memory admission".into());
    }

    let action = get(root, &task["action"])?;
    if ctx.base.is_none()
        && input["freeze"].is_object()
        && let Some(k) = list(&h["states"]).iter().find(|x| x["error"].is_null())
    {
        let initial = get(root, &k["spec"])?;
        ctx.base = Some(Rc::new(Snapshot::build(
            text(&initial["source"])?.to_string(),
            None,
        )?));
    }
    let result = (|| {
        if spec.get("seed").is_some() {
            generate(root, h, input, task, &mut spec)?
        }
        if let Some(r) = spec.get("source") {
            let round = (r.as_str().map_or(0, str::len) as u64) / 1024;
            if budget::limit(h, "memory_mib") < 8 + round / 4 {
                return Err("E_BUDGET memory admission".to_string());
            }
        }
        actions::dimensions(&mut spec)?;
        evaluate::facts(input, &spec, ctx)
    })();
    let mut evidence = match result {
        Ok(f) => f,
        Err(e) if evaluate::classify(&e) == "budget_exhausted" => return Err(e),
        Err(e) => evaluate::failure(&e),
    };
    checkpoint()?;
    if evidence["diagnostics"].is_null() {
        evidence["diagnostics"] = graph::diagnostics(&evidence)
    }
    let req = &input["requirements"];
    let blocked = list(&req["required_probes"])
        .iter()
        .filter(|v| {
            list(&input["protect"]).contains(v)
                && list(&evidence["manufacturing"]["plan"]["missing"]).contains(v)
        })
        .collect::<Vec<_>>();
    if !blocked.is_empty() {
        evidence["conflict"] = json!({"scope":"existing contacts and allowed stub actions","conflict":["required_probes","protect"],"nets":blocked,"next":"provide approved contact or an alternative fixture"})
    }
    let parent = task["parent"].clone();
    let blob = store::put_spec(root, &spec)?;
    let id = json!(digest(&json!([
        h["job"],
        h["epoch"],
        parent,
        blob,
        task["action"]
    ])));
    let mut worst = None;
    for c in list(&evidence["constraints"]) {
        if let Some(a) = c["margin"].as_f64()
            && c["source"] == "input.goals"
        {
            let scale = list(&c["target"])
                .iter()
                .filter_map(Value::as_f64)
                .map(f64::abs)
                .fold(1e-12, f64::max);
            worst = Some(worst.map_or(a / scale, |x: f64| x.min(a / scale)))
        }
    }
    let count = uint(&evidence["metrics"]["dfm"]) + uint(&evidence["metrics"]["dfa"]);
    let mut st = json!({"id":id,"parent":parent,"epoch":h["epoch"],"spec":blob,"request":task["spec"],"depth":task["depth"],"action":task["action"],"kind":task["kind"],"quality":evidence["quality"],"metrics":evidence["metrics"],"violation_count":count,"worst_relative":worst,"error":evidence["error"],"reuse":evidence["reuse"],"library":h["library"],"evidence":put(root,&evidence)?,"root_causes":list(&evidence["diagnostics"]).iter().take(5).map(|v|&v["root"]).collect::<Vec<_>>()});
    if let Some(prev) = state(h, &parent) {
        st["observation"] = json!({"tested":action["parameters"],"before":prev["evidence"],"after":st["evidence"],"scope":"this transaction only, correlated changes possible"});
        let prior = get(root, &prev["evidence"])?;
        st["difference"] = difference(&prior, &evidence);
        let improved = cmp(&st, prev, &h["objectives"]).is_lt();
        let kind = text(&action["kind"])?;
        if h["experience_enabled"] != false {
            let lib = h["library"].clone();
            let x = &mut h["experience"][kind];
            add(x, "attempts", 1);
            if improved {
                add(x, "improved", 1)
            }
            x["last_outcome"] = st["quality"].clone();
            x["library"] = lib;
            x["last_action"] = task["action"].clone();
        }
        st["improved"] = json!(improved);
    }
    let mut active = input.clone();
    active["objectives"] = h["objectives"].clone();
    let mut children = if evidence["error"].is_null() {
        actions::next(&active, &spec, ctx.board.as_ref(), &evidence)?
    } else {
        vec![]
    };
    children.extend(actions::parts(input, &spec, &evidence));
    if let Some(error) = evidence["error"].as_str() {
        children.extend(actions::peripherals(input, &spec, error))
    }
    // Router failures trigger alternate search strategies within the original constraint envelope.
    if let Some(err) = evidence["error"].as_str()
        && let Some(src) = spec["source"].as_str()
        && [
            "E_PATH",
            "E_ROUTE",
            "E_AUTO",
            "E_LENGTH",
            "E_BYPASS",
            "E_LIMIT route",
            "E_UNROUTED",
            "E_PAIR",
        ]
        .iter()
        .any(|k| err.starts_with(k))
    {
        let placement = err.starts_with("E_AUTO");
        let grouped = src.contains("cluster=bypass");
        let mut plans = vec![];
        if placement
            && !grouped
            && src.contains("bypass ")
            && src.lines().any(|l| l.starts_with("rules "))
        {
            let code = src.replacen("rules ", "rules cluster=bypass ", 1);
            for i in 0..2 {
                plans.push((code.clone(), i, "cluster", 20 + i))
            }
        }
        for i in 0..4 {
            plans.push((src.into(), i, "reroute", 18 + i))
        }
        for (source, i, kind, priority) in plans {
            if let Ok(code) = crate::explore::select(&source, i) {
                let mut n = spec.clone();
                n["source"] = json!(code);
                children.push((
                    n,
                    actions::record(kind, err, json!({"variant":i}), priority),
                ))
            }
        }
    }
    checkpoint()?;
    push(&mut h["states"], st);
    rank(h);
    if h["first_ms"].is_null() && evidence["quality"]["eligible"] == true {
        h["first_ms"] = json!(uint(&h["used"]["ms"]))
    }
    for (child, reason) in children.drain(..) {
        schedule(root, h, &id, child, reason, uint(&task["depth"]) + 1)?
    }
    Ok(())
}
pub fn difference(a: &Value, b: &Value) -> Value {
    let mut delta = json!({});
    for (k, x) in b["metrics"].as_object().into_iter().flatten() {
        if let (Some(x), Some(y)) = (x.as_f64(), a["metrics"][k].as_f64())
            && x != y
        {
            delta[k] = json!(x - y)
        }
    }
    let roots = |e: &Value| {
        list(&e["diagnostics"])
            .iter()
            .filter_map(|r| r["root"].as_str().map(str::to_owned))
            .collect::<BTreeSet<_>>()
    };
    let (old, new) = (roots(a), roots(b));
    json!({"delta":delta,"resolved":old.difference(&new).collect::<Vec<_>>(),"introduced":new.difference(&old).collect::<Vec<_>>(),"scope":"observed counterfactual on this design only"})
}
pub fn drive(root: &Path, input: &Value, h: &mut Value, q: &Value) -> Res<()> {
    let cap = q["steps"].as_u64().unwrap_or(u64::MAX);
    let mut ctx = evaluate::Session::default();
    for _ in 0..cap {
        if list(&h["queue"]).is_empty() {
            break;
        }
        if budget::left(h, "actions") == 0 || budget::left(h, "ms") == 0 {
            h["status"] = json!("budget_exhausted");
            break;
        }
        if input["strategy"] != "fifo" {
            h["queue"]
                .as_array_mut()
                .unwrap()
                .sort_by_key(|x| uint(&x["priority"]))
        }
        let task = h["queue"][0].clone();
        let mut candidate = h.clone();
        candidate["queue"].as_array_mut().unwrap().remove(0);
        budget::begin(root, h);
        let result = evaluate_step(root, input, &mut candidate, &mut ctx, &task);
        let actual = budget::end(&mut candidate);
        if let Err(e) = result {
            h["used"] = candidate["used"].clone();
            h["stop_reason"] = json!(e);
            h["status"] = json!(if root.join("stop").exists() {
                fs::read_to_string(root.join("stop")).map_err(store::io)?
            } else if evaluate::classify(&e) == "budget_exhausted" {
                "budget_exhausted".to_string()
            } else {
                "blocked".to_string()
            });
            break;
        }
        add(&mut candidate["used"], "actions", 1);
        let last = candidate["states"]
            .as_array_mut()
            .unwrap()
            .last_mut()
            .unwrap();
        last["cost"] = actual;
        if candidate["first_ms"].is_number() && h["first_ms"].is_null() {
            candidate["first_ms"] = candidate["used"]["ms"].clone()
        }
        candidate["status"] = json!("running");
        store::commit(root, &mut candidate)?;
        *h = candidate;
        if q["first"] == true
            && state(h, &h["best"]).is_some_and(|x| x["quality"]["eligible"] == true)
        {
            break;
        }
    }
    if h["status"] == "running" || h["status"] == "ready" {
        h["status"] = json!(if !list(&h["queue"]).is_empty() {
            "paused"
        } else if state(h, &h["best"]).is_some_and(|x| x["quality"]["eligible"] == true) {
            "candidate"
        } else if uint(&h["used"]["truncated"]) > 0 {
            "budget_exhausted"
        } else {
            "not_found_in_scope"
        })
    }
    store::commit(root, h)
}
