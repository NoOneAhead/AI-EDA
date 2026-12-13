use super::*;
#[derive(Default)]
pub struct Session {
    pub board: Option<Rc<Snapshot>>,
    pub mfg: mfg::Cache,
    pub base: Option<Rc<Snapshot>>,
    pub fields: crate::physics::Cache,
    pub prior: Option<(String, Value)>,
}
fn row(name: &str, status: &str, actual: Value, hard: bool, evidence: &str) -> Value {
    json!({"id":name,"status":status,"value":actual,"hard":hard,"priority":if hard{0}else{1},"unit":"state","source":"engine","condition":"declared inputs","target":"pass","method":"direct","evidence":evidence,"depends_on":[evidence]})
}
fn check_status(v: &Value) -> &'static str {
    match v.as_str() {
        Some("pass" | "computed" | "feasible" | "ok") => "pass",
        Some("fail" | "failed" | "blocked" | "error" | "invalid") => "fail",
        Some("unknown") => "unknown",
        Some("unsupported") => "unsupported",
        Some("budget" | "budget_exhausted") => "budget_exhausted",
        Some("unconverged") => "unconverged",
        _ => "unknown",
    }
}
pub fn classify(error: &str) -> &'static str {
    if error.contains("E_BUDGET") || error.contains("E_TIMEOUT") {
        "budget_exhausted"
    } else if error.contains("E_CONVERGE") || error.contains("E_RESIDUAL") {
        "unconverged"
    } else if error.contains("E_MISSING")
        || error.contains("E_CATALOG")
        || error.contains("E_MODEL")
    {
        "unknown"
    } else if error.contains("E_UNSUPPORTED") {
        "unsupported"
    } else {
        "fail"
    }
}
fn collect(metrics: &mut Value, prefix: &str, x: &Value) {
    for (k, v) in x.as_object().into_iter().flatten() {
        if v.is_number() {
            metrics[format!("{prefix}{k}")] = v.clone()
        }
    }
}
fn goal(c: &Value, m: &Value) -> Res<Value> {
    let name = text(&c["metric"])?;
    let val = m[name].as_f64();
    let mut margin = None;
    if let Some(x) = val {
        let a = c["min"].as_f64().map_or(f64::INFINITY, |y| x - y);
        let z = c["max"].as_f64().map_or(f64::INFINITY, |y| y - x);
        margin = Some(a.min(z));
    }
    let hard = c["hard"] != false;
    let status = match margin {
        Some(y) if y >= 0. => "pass",
        Some(_) if hard => "fail",
        Some(_) => "warning",
        None => "unknown",
    };
    let mut item = row(
        name,
        status,
        m[name].clone(),
        hard,
        &format!("/metrics/{name}"),
    );
    item["target"] = json!([c["min"], c["max"]]);
    item["margin"] = json!(margin);
    item["source"] = json!("input.goals");
    for k in [
        "unit",
        "priority",
        "condition",
        "object",
        "method",
        "depends_on",
    ] {
        if let Some(v) = c.get(k) {
            item[k] = v.clone()
        }
    }
    Ok(item)
}
fn add_limit(rows: &mut Vec<Value>, metrics: &Value, id: &str, max: i64) -> Res<()> {
    let mut c = goal(&json!({"metric":id,"max":max,"unit":"violations"}), metrics)?;
    c["source"] = json!("design gates");
    rows.push(c);
    Ok(())
}
pub fn quality(rows: &[Value]) -> Value {
    let mut pass = 0;
    let mut hard = 0;
    let mut fail = 0;
    let mut unknown = 0;
    let mut missing = 0;
    for c in rows {
        if c["hard"] == true {
            hard += 1;
            if c["status"] == "pass" {
                pass += 1
            } else if c["status"] == "fail" {
                fail += 1
            } else {
                missing += 1
            }
        }
        if !matches!(
            c["status"].as_str(),
            Some("pass" | "fail" | "warning" | "not_applicable")
        ) {
            unknown += 1
        }
    }
    json!({"hard":hard,"pass":pass,"fail":fail,"missing":missing,"unknown":unknown,"eligible":hard>0&&hard==pass})
}
pub fn failure(error: &str) -> Value {
    let id = error
        .split_whitespace()
        .find(|v| v.starts_with("E_"))
        .unwrap_or("error");
    let c = row(id, classify(error), json!(error), true, "/error");
    json!({"constraints":[c],"error":error,"metrics":{},"quality":quality(&[c])})
}
pub fn facts(input: &Value, spec: &Value, ctx: &mut Session) -> Res<Value> {
    checkpoint()?;
    let src = text(&spec["source"])?;
    let mut rows = vec![];
    let process = &spec["process"];
    let (mut metrics, mut evidence) = (json!({}), json!({}));
    let meta = &spec["trace"];
    let qinput = &input["requirements"];
    for (id, mpn) in qinput["bindings"].as_object().into_iter().flatten() {
        let found = crate::lang::compile(src, true)?
            .electrical
            .devices
            .get(id)
            .is_some_and(|v| mpn == v);
        rows.push(row(
            &format!("binding/{id}"),
            if found { "pass" } else { "fail" },
            json!(found),
            true,
            "/source",
        ));
    }
    // Logical preflight can reject invalid netlists before invoking the router.
    let same = ctx.board.as_ref().is_some_and(|x| x.code == src);
    if !same {
        let b = crate::lang::parse(src)?;
        // Only retain copper when placement and *all* geometric / routing inputs match.
        // A local change that can alter path selection receives a canonical cold route.
        let previous = ctx.board.as_ref().map(|v| &v.d).filter(|d| {
            let a = &d.board;
            a.pads == b.pads
                && a.nets == b.nets
                && a.stack == b.stack
                && a.rules == b.rules
                && a.constraints == b.constraints
                && a.electrical.links == b.electrical.links
                && a.size == b.size
                && a.variant == b.variant
                && a.mech == b.mech
                && a.pour == b.pour
        });
        let board = Rc::new(Snapshot {
            d: crate::route::solve(b, previous)?,
            code: src.to_owned(),
        });
        ctx.board = Some(board);
    }
    let s = ctx.board.as_ref().unwrap();
    if let Some(old) = &ctx.base
        && input["freeze"].is_object()
    {
        design::frozen(old, s, &input["freeze"])?
    }
    crate::check::design(&s.d)?;
    let board = &s.d.board;
    if ctx.base.is_none() {
        if input["freeze"].is_object() {
            design::frozen(s, s, &input["freeze"])?
        }
        ctx.base = Some(s.clone())
    }
    let mut summary = s.summary();
    let costs = summary.as_object_mut().unwrap().remove("cost");
    summary.as_object_mut().unwrap().remove("reused_nets");
    collect(&mut metrics, "", &summary);
    rows.push(row(
        "connectivity",
        "pass",
        json!("DRC and terminal connectivity"),
        true,
        "/board",
    ));
    rows.push(row(
        "erc",
        check_status(&summary["erc"]),
        summary["erc"].clone(),
        board.electrical.active(),
        "/board/erc",
    ));
    evidence["board"] = summary;
    let made = mfg::job(s, process, &mut ctx.mfg)?;
    let mut unmet = vec![];
    for domain in ["dfm", "dfa"] {
        let counts = &made[domain]["summary"]["counts"];
        metrics[domain] = json!(uint(&counts["error"]));
        add_limit(&mut rows, &metrics, domain, 0)?;
        let mut missing = BTreeSet::new();
        for item in list(&made[domain]["issues"]) {
            let k = text(&item["rule"])?;
            let level = text(&item["severity"])?;
            if matches!(level, "unknown" | "unsupported" | "warning") && missing.insert(k) {
                rows.push(row(
                    &format!("{domain}/{k}"),
                    level,
                    item["impact"].clone(),
                    level == "unsupported",
                    &format!("/manufacturing/{domain}"),
                ));
                if level != "warning" {
                    unmet.push(k)
                }
            }
        }
        collect(&mut metrics, "margin.", &made[domain]["min_margin"]);
    }
    metrics["edge_um"] = made["dfm"]["min_margin"]["edge"].clone();
    metrics["assembly_um"] = made["dfa"]["min_margin"]["assembly_gap"].clone();
    metrics["coverage_ppm"] = made["plan"]["summary"]["coverage_ppm"].clone();
    metrics["accessible"] = made["plan"]["summary"]["accessible"].clone();
    metrics["production"] = made["panel"]["production"].clone();
    metrics["conversion_usd"] = json!(
        made["cost"]["micro_usd"]["conversion_per_produced"]
            .as_f64()
            .map(|x| x * 1e-6)
    );
    let mut classification = json!({});
    for item in list(&made["plan"]["tests"]) {
        let n = text(&item["net"])?;
        classification[n] = json!({"accessible":!list(&made["plan"]["missing"]).contains(&item["net"]),"required":list(&qinput["required_probes"]).contains(&item["net"]),"protected":list(&input["protect"]).contains(&item["net"])||list(&board.mech.spec["test"]["no_stub"]).contains(&item["net"]),"contacts":item["contacts"]});
    }
    evidence["probe_policy"] = classification;
    evidence["dimensions"] = spec["dimensions"].clone();
    if let Some(nets) = qinput.get("required_probes") {
        let missing: Vec<_> = list(nets)
            .iter()
            .filter(|n| {
                !list(&made["plan"]["points"])
                    .iter()
                    .any(|p| p["net"] == **n)
                    || list(&made["plan"]["missing"]).contains(n)
            })
            .collect();
        rows.push(row(
            "required_probes",
            if missing.is_empty() { "pass" } else { "fail" },
            json!({"absent":missing,"requested":nets}),
            true,
            "/manufacturing/plan",
        ));
    }
    for k in list(&qinput["known"]) {
        let name = text(k)?;
        let state = if let Some(c) = rows.iter_mut().find(|r| {
            r["id"]
                .as_str()
                .is_some_and(|id| id.ends_with(&format!("/{name}")))
        }) {
            c["hard"] = json!(true);
            continue;
        } else if ["finish", "height"].contains(&name) {
            "pass"
        } else {
            "unknown"
        };
        rows.push(row(
            &format!("known/{name}"),
            state,
            k.clone(),
            true,
            "/manufacturing",
        ));
    }
    let supply = &made["cost"]["supply"];
    if !supply.is_null() {
        let priced = supply["cost"]["cash_per_board"]
            .as_str()
            .and_then(|s| s.parse::<f64>().ok())
            .filter(|_| list(&made["cost"]["no_mpn"]).is_empty());
        metrics["cash"] = json!(priced);
        metrics["purchasable"] = json!(i32::from(priced.is_some()));
        for miss in list(&supply["shortages"]) {
            if let Some(mpn) = miss[0].as_str() {
                let query = json!({"op":"find_alternative","mpn":mpn,"limit":20});
                evidence["screening"][mpn] = crate::knowledge::query(&query)
                    .unwrap_or_else(|s| json!({"status":"unknown","error":s}));
            }
        }
        let acceptable = priced.is_some() && list(&supply["shortages"]).is_empty();
        rows.push(row(
            "supply",
            if acceptable {
                "pass"
            } else if supply["unavailable"].is_string() || !list(&made["cost"]["no_mpn"]).is_empty()
            {
                "unknown"
            } else {
                "fail"
            },
            supply["coverage"].clone(),
            true,
            "/manufacturing/cost",
        ));
        if let (Some(cash), Some(conv)) = (priced, metrics["conversion_usd"].as_f64()) {
            metrics["total_usd"] = json!(cash + conv)
        }
    }
    evidence["missing_inputs"] = json!(unmet);
    evidence["graph"] = graph::build(s, meta);
    evidence["manufacturing"] = made;
    let mut reuse = false;
    let mut expensive = json!({});
    // Process-only edits cannot change electrical or field domains. The exact source is the cache key.
    let analysis_key = digest(&json!([src, spec["binding_ref"], spec["options"]]));
    if let Some((key, cache)) = &ctx.prior
        && key == &analysis_key
    {
        expensive = cache.clone();
        reuse = true
    } else {
        if spec["intent"].is_object() {
            let cp = design::bridge::recheck(
                &spec["intent"],
                meta,
                s,
                &spec["options"],
                input["channels"].as_u64().unwrap_or(1) as usize,
                &input["requirements"],
            );
            match cp {
                Ok(v) => expensive["intent"] = v,
                Err(e) if e.contains("E_BUDGET") => return Err(e),
                Err(e) => expensive["intent_error"] = json!(e),
            }
        }
        for k in ["simulations", "physical"] {
            for req in list(&input[k]) {
                let name = text(&req["id"])?;
                let q = &req["query"];
                checkpoint()?;
                let result = if k == "physical" {
                    ctx.fields.request(Some(s), q)
                } else {
                    crate::electric::cli(src, q)
                };
                let response = match result {
                    Ok(v) => v,
                    Err(e) if e.contains("E_BUDGET") => return Err(e),
                    Err(e) => json!({"status":classify(&e),"error":e}),
                };
                expensive[k][name] = response;
            }
        }
        ctx.prior = Some((analysis_key, expensive.clone()))
    }
    if let Some(e) = expensive["intent_error"].as_str() {
        rows.push(row(
            "intent",
            classify(e),
            json!(e),
            true,
            "/analysis/intent_error",
        ))
    } else if spec["intent"].is_object() {
        let cp = &expensive["intent"];
        collect(&mut metrics, "", &cp["metrics"]);
        if qinput.get("stress").is_some() {
            let sweeps = list(&cp["stress"]["sweeps"]);
            let status = if sweeps.len() != 2 {
                "unknown"
            } else if sweeps
                .iter()
                .all(|x| x["failed"] == 0 && x["rail_crossings"] == 0)
            {
                "pass"
            } else {
                "fail"
            };
            rows.push(row(
                "stress",
                status,
                json!(sweeps),
                true,
                "/analysis/intent/stress",
            ))
        }
        if qinput.get("supply_v").is_some() {
            rows.push(row(
                "supply_v",
                if list(&cp["supply_sweep"]).len() == 2 {
                    "pass"
                } else {
                    "unknown"
                },
                cp["supply_sweep"].clone(),
                true,
                "/analysis/intent/supply_sweep",
            ))
        }

        rows.push(row(
            "intent",
            "pass",
            json!("declared engineering checks"),
            true,
            "/analysis/intent",
        ));
        if spec["intent"]["function"] == "mcu" {
            rows.push(row(
                "firmware",
                "unknown",
                json!("chip function, firmware configuration and oscillator startup"),
                false,
                "/analysis/intent/review",
            ))
        } else {
            rows.push(row(
                "silicon",
                "unknown",
                json!("unmodeled drift, dynamic loading and hardware spread"),
                false,
                "/analysis/intent",
            ))
        }
        if uint(&input["channels"]) > 1 {
            rows.push(row(
                "channel_coupling",
                "unknown",
                json!("interchannel interaction and joint corner space"),
                false,
                "/analysis/intent/replicas",
            ))
        }
    }
    for k in ["simulations", "physical"] {
        for req in list(&input[k]) {
            let name = text(&req["id"])?;
            let v = &expensive[k][name];
            let key = format!("{k}/{name}");
            collect(&mut metrics, &format!("{name}."), &v["metrics"]);
            rows.push(row(
                &key,
                check_status(&v["status"]),
                v["status"].clone(),
                req["hard"] != false,
                &format!("/analysis/{key}"),
            ));
        }
    }
    for c in list(&input["goals"]) {
        rows.push(goal(c, &metrics)?)
    }
    evidence["reuse"] = json!({"routing":costs,"snapshot":same,"analysis":reuse,"copper":evidence["manufacturing"]["summary"]["reuse_copper"]});
    evidence["analysis"] = expensive;
    evidence["metrics"] = metrics;
    evidence["quality"] = quality(&rows);
    evidence["constraints"] = json!(rows);
    evidence["diagnostics"] = graph::diagnostics(&evidence);
    strip(&mut evidence);
    Ok(evidence)
}
