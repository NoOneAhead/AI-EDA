//! Deterministic, paired interval screening. Bounds are not distributions.
use super::*;

pub(super) fn scale(em: &Value, rho: f64) -> V {
    let ratio = rho / pos(em, "rho_ohm_m")?;
    let mut v = em.clone();
    for row in v["r_ohm"].as_array_mut().ok_or("E_R")? {
        for x in row.as_array_mut().ok_or("E_ROW")? {
            *x = json!(x.as_f64().ok_or("E_R")? * ratio)
        }
    }
    v["rho_ohm_m"] = json!(rho);
    Ok(v)
}
fn trial(base: &Value, em: &Value, s: &Value) -> V {
    let mut job = base.clone();
    for (k, v) in s.as_object().ok_or("E_SCENARIO")? {
        match k.as_str() {
            "up_ohm" | "down_ohm" => job["driver"][k] = v.clone(),
            "compact" | "package_corner" | "bus_v" | "gate_v" | "gate_scale" | "temp_c"
            | "c_scale" | "r_scale" | "bulk_esr" | "bulk_f" | "load_h" | "snub_cap_scale"
            | "snub_esl_h" | "snub_esr_ohm" => job[k] = v.clone(),
            _ => return Err(format!("E_SCENARIO unsupported {k}")),
        }
    }
    job["detail"] = json!(false);
    let mat = ir::Material::load(&job)?;
    let m = scale(em, mat.resistivity(real(&job, "temp_c", 25.)?)?)?;
    let mut result = bridge::run(&job, &m)?;
    let metrics = &mut result["metrics"];
    metrics["loss_j"] = json!(num(metrics, "eon_j")? + num(metrics, "eoff_j")?);
    metrics["snubber_w"] = json!(pos(&job, "hz")? * num(metrics, "snubber_j")?);
    let mut worst = 0f64;
    let mut dominant = "";
    let mut failed = vec![];
    for k in base["limits"].as_object().ok_or("E_LIMITS")?.keys() {
        if matches!(k.as_str(), "rise_k" | "max_drop_v") {
            continue;
        }
        let score = num(metrics, k)? / pos(&base["limits"], k)?;
        if score > worst {
            dominant = k;
            worst = score
        }
        if score > 1. {
            failed.push(k.as_str())
        }
    }
    if dominant.is_empty() {
        return Err(invalid("screen limits"));
    }
    if result["ok"] != true {
        failed.push("rating_or_edges")
    }
    result["violations"] = json!(failed);
    result["ok"] = json!(failed.is_empty());
    result["burden"] = json!(worst);
    result["dominant"] = json!(dominant);
    Ok(result)
}
// Paired linear association with the maximum normalized burden; no causal claim.
fn sensitivity(s: &[Value], rows: &[Value]) -> Vec<Value> {
    let Some(keys) = s[0].as_object() else {
        return vec![];
    };
    let mut items = vec![];
    for k in keys.keys() {
        let Some(x) = s.iter().map(|a| a[k].as_f64()).collect::<Option<Vec<_>>>() else {
            continue;
        };
        let Some(y) = rows
            .iter()
            .map(|a| a["burden"].as_f64())
            .collect::<Option<Vec<_>>>()
        else {
            continue;
        };
        let center = |v: &[f64]| v.iter().sum::<f64>() / v.len() as f64;
        let (a, b) = (center(&x), center(&y));
        let mut xx = 0.;
        let mut yy = 0.;
        let mut xy = 0.;
        for (u, v) in x.iter().zip(y) {
            xx += (u - a).powi(2);
            yy += (v - b).powi(2);
            xy += (u - a) * (v - b)
        }
        if xx * yy > 0. {
            items.push((xy / (xx * yy).sqrt(), k))
        }
    }
    items.sort_by(|a, b| b.0.abs().total_cmp(&a.0.abs()));
    items
        .into_iter()
        .map(|(r, k)| json!({"input":k,"correlation":r}))
        .collect()
}
fn screen(q: &Value, alt: &Value, scenarios: &[Value]) -> V {
    let z = feedback::prepare(q, alt)?;
    let snap = assemble(&z)?;
    feedback::binding(&z, &snap)?;
    let em = volume::run(Some(&snap), &z)?;
    let rows: Vec<_> = scenarios
        .iter()
        .map(|s| trial(&z, &em, s).unwrap_or_else(|e| json!({"ok":false,"error":e})))
        .collect();
    let worst = rows
        .iter()
        .position(|a| a.get("error").is_some())
        .unwrap_or_else(|| {
            (0..rows.len())
                .max_by(|&a, &b| {
                    rows[a]["burden"]
                        .as_f64()
                        .unwrap()
                        .total_cmp(&rows[b]["burden"].as_f64().unwrap())
                })
                .unwrap()
        });
    let loss = rows
        .iter()
        .filter_map(|r| r["metrics"]["loss_j"].as_f64())
        .fold(0f64, f64::max);
    let failed = rows.iter().filter(|r| r["ok"] != true).count();
    Ok(
        json!({"change":alt,"revision":em["revision"],"nominal":rows[0]["burden"],"worst":worst,"burden":rows[worst]["burden"],"worst_loss_j":loss,"added_parts":if z.get("snubber").is_some(){2}else{0},"failed":failed,"ok":failed==0,"sensitivity":sensitivity(scenarios,&rows),"rows":rows}),
    )
}
pub(super) fn run(q: &Value) -> V {
    let specs = list(q, "candidates", 64)?;
    let sc = list(q, "scenarios", 256)?;
    if sc.is_empty() || specs.is_empty() || specs.len() * sc.len() > 2048 {
        return Err(invalid("screen budget"));
    }
    let mut rows = vec![];
    for group in specs.chunks(count(q, "workers", 3, 8)?) {
        std::thread::scope(|scope| {
            let tasks: Vec<_> = group
                .iter()
                .map(|alt| scope.spawn(move || screen(q, alt, sc)))
                .collect();
            for (task, alt) in tasks.into_iter().zip(group) {
                rows.push(
                    task.join()
                        .map_err(|_| "E_WORKER".to_string())
                        .and_then(|r| r)
                        .unwrap_or_else(|e| json!({"ok":false,"error":e,"change":alt})),
                )
            }
        })
    }
    let ordered: Vec<_> = (0..rows.len())
        .filter(|&i| rows[i]["burden"].is_number())
        .collect();
    let valid: Vec<_> = ordered
        .iter()
        .copied()
        .filter(|&i| rows[i]["ok"] == true)
        .collect();
    let cost = |i: usize, k: &str| rows[i][k].as_f64().unwrap();
    let best = |set: &[usize], k: &str| {
        set.iter().copied().min_by(|&i, &j| {
            cost(i, k)
                .total_cmp(&cost(j, k))
                .then_with(|| cost(i, "burden").total_cmp(&cost(j, "burden")))
        })
    };
    let keys = ["burden", "worst_loss_j", "added_parts"];
    let front: Vec<_> = valid
        .iter()
        .filter(|&&i| {
            !valid.iter().any(|&j| {
                keys.iter().all(|k| cost(j, k) <= cost(i, k))
                    && keys.iter().any(|k| cost(j, k) < cost(i, k))
            })
        })
        .collect();
    let mut r = json!({"ok":!valid.is_empty(),"qualified":false,"candidates":specs.len(),"conditions":sc.len(),"passed":valid.len(),"least_burden":best(&ordered,"burden"),"nominal":best(&ordered,"nominal"),"robust":best(&valid,"burden"),"low_loss":best(&valid,"worst_loss_j"),"low_bom":best(&valid,"added_parts"),"pareto":front,"scope":"Finite electrical screen. Reuse for uniform copper resistivity only. Thermal, drop, SOA and component ratings require separate recheck. No yield inference."});
    if q["detail"] == true {
        r["trials"] = json!(rows)
    }
    Ok(r)
}
