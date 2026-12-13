//! Copper changes are proposed on a fresh snapshot with every original pose locked.
//! Even a DRC-clean trial stays pending until external CAM and appropriate models are available.
use super::*;
pub fn propose(s: &Snapshot, r: &Run, q: &Value) -> Res<Value> {
    let b = &s.d.board;
    let mut config = b.mech.spec.clone();
    if config.is_null() {
        config = json!({})
    }
    config["profile"] = r.profile.clone();
    config["propagate"] = json!(true);
    config["profile_sha256"] = json!(fab::hash(&r.profile.to_string()));
    let limits = checks::limits(&r.profile, b.stack.count());
    let ring = limits["via_ring"].as_i64().unwrap_or(0) as i32;
    let drill = b
        .rules
        .drill
        .max(limits["finished"].as_i64().unwrap_or(0) as i32);
    let drill = (drill + 1) / 2 * 2;
    let via = b.rules.via.max(drill + 2 * ring);
    ensure(via <= 2000, "via size beyond solver budget")?;
    let mut code = String::new();
    let mut found = false;
    for line in crate::edit::replay(&s.code, b)?.lines() {
        if line.trim_start().starts_with("manufacture ") {
            continue;
        }
        if line.trim_start().starts_with("rules ") {
            let mut tokens: Vec<_> = line
                .split_whitespace()
                .filter(|t| !t.starts_with("via=") && !t.starts_with("drill="))
                .collect();
            let diam = format!("via={}mm", mm(via));
            let bore = format!("drill={}mm", mm(drill));
            tokens.insert(1, &diam);
            tokens.insert(1, &bore);
            writeln!(code, "{}", tokens.join(" ")).unwrap();
        } else {
            writeln!(code, "{line}").unwrap()
        }
        if line.trim_start().starts_with("board ") {
            writeln!(code, "manufacture {config}").unwrap();
            found = true
        }
    }
    ensure(found && code.len() <= 131072, "source replay")?;
    let other = Rc::new(Snapshot::build(code, None)?);
    let d = &other.d;
    ensure(
        b.parts == d.board.parts && b.pads == d.board.pads,
        "frozen placement or terminal changed",
    )?;
    let changed: Vec<_> =
        s.d.routes
            .iter()
            .filter(|(n, old)| {
                d.routes.get(*n) != Some(*old)
                    || b.rules.via != via && !old.vias.is_empty()
                    || old
                        .lines
                        .iter()
                        .any(|(_, _, l)| b.width_on(n, *l) != d.board.width_on(n, *l))
            })
            .map(|(n, _)| n)
            .collect();
    for id in array(q, "freeze_nets")? {
        ensure(
            id.as_str().is_some_and(|x| b.nets.contains_key(x))
                && !changed.iter().any(|n| id == *n),
            "frozen net affected",
        )?
    }
    crate::check::design(d)?;
    let next = evaluate(&other, r.settings.clone(), &mut Cache::default())?;
    ensure(
        next.errors() < r.errors()
            && next.test["summary"]["accessible"].as_u64()
                >= r.test["summary"]["accessible"].as_u64(),
        "no safe improvement",
    )?;
    let mut rows = vec![];
    for item in array(q, "physical")? {
        let mut results = vec![];
        for snapshot in [s, &other] {
            let data = crate::physics::cli(Some(snapshot), &item["query"].to_string())?;
            ensure(
                matches!(data["status"].as_str(), Some("computed" | "pass" | "ok")),
                "physical model failed",
            )?;
            let metric = item["metric"].as_str().ok_or("E_METRIC")?;
            let y = data["metrics"][metric].as_f64().ok_or("E_METRIC value")?;
            ensure(
                y >= item["min"].as_f64().unwrap_or(f64::NEG_INFINITY)
                    && y <= item["max"].as_f64().unwrap_or(f64::INFINITY),
                "physical requirement violated",
            )?;
            results.push(json!(y))
        }
        rows.push(json!({"constraint":item,"values":results}))
    }
    Ok(
        json!({"result":"proposed_only","after":next.short(),"changed_nets":changed,"via_um":via,"drill_um":drill,"source":other.code,"physical":rows,"required":"independent CAM, unmodeled electrical and speed limits, manufacturing approval"}),
    )
}
