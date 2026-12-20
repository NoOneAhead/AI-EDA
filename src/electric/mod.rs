//! Electrical analysis is opt-in. No simulation state is stored in the physical board.
pub(crate) mod board;
pub(crate) mod corners;
pub(crate) mod ir;
mod lab;
pub(crate) mod matrix;
pub(crate) mod pcb;
mod solve;
mod study;
pub(crate) mod synth;
mod waves;
pub use lab::Lab;
#[cfg(test)]
mod tests;
use crate::{fab::hash, model::Res};
use ir::*;
use matrix::at;
use serde_json::{Value, json};
use solve::*;
use std::collections::BTreeMap;

fn check(metric: &str, x: f64, lo: Option<f64>, hi: Option<f64>, reason: &str) -> Value {
    let margin = lo
        .map_or(f64::INFINITY, |v| x - v)
        .min(hi.map_or(f64::INFINITY, |v| v - x));
    json!({"metric":metric,"model":if reason.starts_with("user"){"declared circuit"}else{"static/equivalent"},"target":"inside inclusive range","actual":x,"range":[lo,hi],"margin":margin,"status":if margin>=0.{"pass"}else{"fail"},"evidence":reason,"impact":metric.split_once(':').map(|v|v.1),"uncovered":"outside declared model and operating conditions","suggestion":if margin<0.{"review loading, rating and component selection"}else{"none"}})
}
fn dc(c: &Circuit, s: &State, q: &Value, checks: &mut Vec<Value>) -> Res<Value> {
    use Kind::*;
    let mut data = json!({});
    let full = q["detail"] == true || q["select"].is_null() && c.nodes <= 8;
    let keys = q["select"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .chain(
            q["checks"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(|c| c["metric"].as_str()),
        )
        .collect::<std::collections::BTreeSet<_>>();
    let mut input = 0.;
    let mut digital = BTreeMap::new();
    for (id, &i) in &c.index {
        if full || keys.contains(format!("v:{id}").as_str()) {
            data[format!("v:{id}")] = json!(at(&s.x, i).0)
        }
    }
    for (d, i) in c.parts.iter().zip(&s.currents) {
        let id = &d.id;
        let u = d.drop(&s.x).0;
        let i = i.0;
        let mut w = u * i;
        if d.kind == Output
            && let Some((other, value)) = digital.insert((d.p, d.n), (id, d.v))
            && value != d.v
        {
            checks.push(check(
                &format!("driver_conflict_v:{other}/{id}"),
                (value - d.v).abs(),
                None,
                Some(0.),
                "incompatible digital drivers",
            ))
        }
        if d.kind == Ldo {
            let vin = (at(&s.x, d.a) - at(&s.x, d.n)).0;
            let headroom = vin - u - num(&d.opt["dropout"], "V")?;
            data[format!("headroom_v:{id}")] = json!(headroom);
            checks.push(check(
                &format!("headroom_v:{id}"),
                headroom,
                Some(0.),
                None,
                "regulated-mode validity",
            ));
            checks.push(check(
                &format!("load_a:{id}"),
                -i,
                Some(0.),
                None,
                "no reverse operation",
            ));
            w = vin * (d.aux - i) + u * i;
            if let Some(range) = d.opt.get("input_range_mv") {
                let [lo, hi]: [u32; 2] = serde_json::from_value(range.clone())
                    .map_err(|_| "E_MODEL regulator input range")?;
                checks.push(check(
                    &format!("input_v:{id}"),
                    vin,
                    Some(f64::from(lo) / 1000.),
                    Some(f64::from(hi) / 1000.),
                    "private regulator operating window",
                ));
            }
            if d.opt.get("amp_loads").is_some() {
                // The ideal amplifier stamp only constrains its output. At a
                // fixed regulated voltage, account for positive output current
                // separately. Sinking current returns to ground. Leave raw MNA
                // branch measurements intact.
                let mut demand = 0.;
                for index in d.amplifier_loads(c)? {
                    demand += (-s.currents[index].0).max(0.);
                }
                let total = demand - i;
                let loss = w + (vin - u) * demand;
                if !loss.is_finite() || !total.is_finite() {
                    return Err("E_NUMERIC regulator power".into());
                }
                data[format!("amp_draw_a:{id}")] = json!(demand);
                data[format!("demand_a:{id}")] = json!(total);
                data[format!("loss_w:{id}")] = json!(loss);
                checks.push(check(
                    &format!("demand_a:{id}"),
                    total,
                    Some(0.),
                    Some(num(&d.opt["rated_a"], "A")?),
                    "regulated load including amplifier sourcing",
                ));
            }
        }
        if !w.is_finite() {
            return Err("E_NUMERIC power".into());
        }
        if matches!(d.kind, V | Output | Ldo) {
            data[format!("supply_a:{id}")] = json!(-i);
            if d.kind == V {
                input -= w
            }
        }
        if full
            || keys
                .iter()
                .any(|k| k.split_once(':').is_some_and(|(_, d)| d == id))
        {
            data[format!("i:{id}")] = json!(i);
            data[format!("w:{id}")] = json!(w);
            data[format!("drop_v:{id}")] = json!(u)
        }
        for (key, label, x, unit, low) in [
            ("rated_w", "power_w", w.abs(), "W", false),
            ("rated_a", "abs_a", i.abs(), "A", false),
            ("rated_v", "abs_v", u.abs(), "V", false),
            ("min_v", "drop_v", u, "V", true),
            ("max_v", "drop_v", u, "V", false),
            ("min_c", "temp_c", c.temp, "C", true),
            ("max_c", "temp_c", c.temp, "C", false),
        ] {
            if let Some(r) = d.opt.get(key) {
                let r = num(r, unit)?;
                checks.push(check(
                    &format!("{label}:{id}"),
                    x,
                    low.then_some(r),
                    (!low).then_some(r),
                    "declared rating",
                ))
            }
        }
        if d.opt["supply"] == true {
            checks.push(check(
                &format!("supply_v:{id}"),
                u,
                Some(0.),
                None,
                "supply polarity",
            ));
            checks.push(check(
                &format!("supply_a:{id}"),
                -i,
                Some(0.),
                None,
                "non-sinking supply",
            ))
        }
    }
    data["input_w"] = json!(input);
    Ok(data)
}
fn analyze(
    c: &Circuit,
    q: &Value,
    solver: &mut Solver,
    last: Option<&State>,
) -> Res<(Value, State)> {
    let op = q["op"].as_str().unwrap_or("dc");
    let mut checks = vec![];
    let mut out = json!({});
    let limit = count(q, "iterations", 100, 500)?;
    let mut metrics;
    let state;
    match op {
        "dc" | "analyze" | "measure" => {
            state = solver.run(c, Mode::Dc, last, limit)?;
            metrics = dc(c, &state, q, &mut checks)?;
        }
        "ac" => {
            (metrics, state) = waves::ac(c, q, solver, &mut out, limit)?;
            dc(c, &state, &json!({}), &mut checks)?;
        }
        "tran" => {
            (metrics, state) = waves::tran(c, q, solver, &mut out, limit, &mut checks)?;
        }
        _ => return Err(format!("E_UNSUPPORTED analysis {op}")),
    }
    if let Some(v) = q.get("checks") {
        for t in v.as_array().ok_or("E_QUERY checks array")? {
            let key = name(&t["metric"])?;
            let x = metrics[key]
                .as_f64()
                .ok_or_else(|| format!("E_MISSING {key}"))?;
            let bound = |k: &str| {
                t.get(k)
                    .map(|n| num(n, t["unit"].as_str().unwrap_or("")))
                    .transpose()
            };
            let (lo, hi) = (bound("min")?, bound("max")?);
            if lo.is_none() && hi.is_none() || lo.zip(hi).is_some_and(|(a, b)| a > b) {
                return Err("E_RANGE target".into());
            }
            checks.push(check(key, x, lo, hi, "user constraint"))
        }
    }
    if let Some(list) = q.get("select") {
        let mut selected = json!({});
        for k in list.as_array().ok_or("E_QUERY select")? {
            let k = name(k)?;
            selected[k] = metrics
                .get(k)
                .ok_or_else(|| format!("E_MISSING {k}"))?
                .clone();
        }
        metrics = selected
    }
    if q["matrix"] == true
        && let Some(m) = &solver.matrix
    {
        out["matrix"] = json!({"labels":c.labels,"rows":m.a.iter().map(|r|r.iter().map(|(j,v)|json!([j,v.0,v.1])).collect::<Vec<_>>()).collect::<Vec<_>>(),"rhs":m.b.iter().map(|z|[z.0,z.1]).collect::<Vec<_>>()});
    }
    out["op"] = json!(op);
    out["metrics"] = metrics;
    out["status"] = json!(if checks.iter().any(|v| v["status"] == "fail") {
        "fail"
    } else {
        "pass"
    });
    out["check_count"] = json!(checks.len());
    if q["detail"] != true {
        checks.retain(|c| c["status"] != "pass")
    }
    out["checks"] = json!(checks);
    out["numeric"] = solver.stats.report(c);
    Ok((out, state))
}
fn trace(root: &Value, q: &Value, temp: f64) -> Value {
    trace_input(&root.to_string(), q, temp)
}
fn trace_input(serialized: &str, q: &Value, temp: f64) -> Value {
    json!({"engine":env!("CARGO_PKG_VERSION"),"model":"eir1","input":hash(serialized),"query":hash(&q.to_string()),"temp_c":temp,"units":"SI","scope":"declared equivalent circuit only"})
}
fn evaluate(root: &Value, q: &Value, solver: &mut Solver) -> Res<(Circuit, Value, State)> {
    crate::job::spend("simulations")?;
    let c = Circuit::build(root)?;
    let (mut result, state) = analyze(&c, q, solver, None)?;
    result["trace"] = trace(root, q, c.temp);
    Ok((c, result, state))
}

pub(crate) fn run(root: &Value, q: &Value) -> Res<Value> {
    Ok(evaluate(root, q, &mut Solver::default())?.1)
}

pub fn error(e: &str) -> Value {
    let code = e.split_whitespace().next().unwrap_or("E_SIM");
    let status = match code {
        "E_UNSUPPORTED" => "unsupported",
        "E_MISSING" | "E_MODEL" => "unknown",
        "E_CONVERGE" | "E_RESIDUAL" | "E_CONDITION" | "E_NUMERIC" => "unconverged",
        _ => "fail",
    };
    json!({"status":status,"error":code,"message":e})
}
pub fn cli(src: &str, query: &Value) -> Res<Value> {
    if query["op"] == "pcb" {
        let snapshot = crate::engine::Snapshot::build(src.to_string(), None)?;
        return physical(&snapshot, query);
    }
    let is_board = !src.trim_start().starts_with('{');
    let mut root: Value = if is_board {
        board::bind(&crate::lang::compile(src, true)?, src, query)?
    } else {
        serde_json::from_str(src).map_err(|e| format!("E_MODEL {e}"))?
    };
    let q = if query.is_null() {
        root["analysis"].clone()
    } else {
        query.clone()
    };
    if !q.is_null() && !q.is_object() {
        return Err("E_QUERY analysis object".into());
    }
    if matches!(q["op"].as_str(), Some("synthesize" | "optimize")) {
        return synth::synth(&q);
    }
    if is_board && q["op"] != "ir" && q["op"] != "explain" {
        root.as_object_mut().unwrap().remove("design");
    }
    let changes = lab::patch(&mut root, &q)?;
    board::scope(&mut root, &q)?;
    if matches!(
        q["op"].as_str(),
        Some("sweep" | "corner" | "monte_carlo" | "sensitivity" | "worst")
    ) {
        let mut out = study::study(&root, &q)?;
        out["trace"] = trace(&root, &q, val(&root, "temp_c", "C", 25.)?);
        if is_board {
            out["trace"]["design"] = json!(hash(src))
        }
        if is_board
            && (root["erc"]["status"] != "pass"
                || root["missing"].as_array().is_some_and(|m| !m.is_empty()))
            && out["status"] == "pass"
        {
            out["status"] = json!("unknown")
        }
        return Ok(out);
    }
    if q["op"] == "ir" || q["op"] == "explain" {
        return Ok(json!({"status":"ir","ir":root}));
    }
    if is_board && (q["op"] == "review" || q["op"].is_null()) {
        if changes != json!({}) || q.get("scope").is_some() {
            return Err(
                "E_QUERY review uses full board and conditions, use dc for overrides".into(),
            );
        }
        let mut out = board::review(&root, &q)?;
        out["trace"] = json!({"design":hash(src),"model_input":hash(&root.to_string()),"conditions":hash(&q.to_string()),"engine":env!("CARGO_PKG_VERSION")});
        return Ok(out);
    }
    let mut out = run(&root, &q)?;
    if changes != json!({}) {
        out["set"] = changes
    }
    if is_board {
        out["trace"]["design"] = json!(hash(src));
        out["topology"] = root["erc"]["status"].clone();
        if root["erc"]["status"] != "pass" && out["status"] == "pass" {
            out["status"] = json!("unknown")
        }
        if root["erc"]["status"] == "fail" {
            out["status"] = json!("fail")
        }
        if root["missing"].as_array().is_some_and(|v| !v.is_empty()) {
            if out["status"] == "pass" {
                out["status"] = json!("unknown")
            }
            out["missing"] = root["missing"].clone()
        }
    }
    if let Some(v) = root.get("excluded") {
        out["excluded"] = v.clone()
    }
    Ok(out)
}

pub fn physical(s: &crate::engine::Snapshot, q: &Value) -> Res<Value> {
    let mut data = pcb::extract(&s.d, q)?;
    data["trace"] = json!({"engine":env!("CARGO_PKG_VERSION"),"design":hash(&s.code),"query":hash(&q.to_string())});
    Ok(data)
}
mod evidence;
pub use evidence::{export, verify};
pub fn inverse(query: &str) -> Res<Value> {
    let q: Value = serde_json::from_str(query).map_err(|e| format!("E_QUERY {e}"))?;
    let mut r = synth::synth(&q)?;
    r["trace"] = json!({"input":hash(query),"engine":env!("CARGO_PKG_VERSION")});
    Ok(r)
}

pub(crate) fn capacitance(s: &str) -> Res<f64> {
    positive(num(&json!(s), "F")?)
}
