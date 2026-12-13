//! Explicit SI parameter changes and deterministic experiments.
use super::*;

pub fn change(root: &mut Value, params: &Value) -> Res<()> {
    let mut parts = expanded(root)?;
    for (key, v) in params.as_object().ok_or("E_QUERY set object")? {
        if key == "temp_c" {
            root["temp_c"] = v.clone();
            continue;
        }
        let (id, k) = key.split_once('.').unwrap_or((key, "value"));
        let d = parts
            .iter_mut()
            .find(|d| d["id"] == id)
            .ok_or_else(|| format!("E_TARGET {id}"))?;
        if !matches!(
            k,
            "value"
                | "p"
                | "n"
                | "cp"
                | "cn"
                | "type"
                | "esr"
                | "esl"
                | "bias_factor"
                | "tc"
                | "n_factor"
                | "ac"
                | "wave"
                | "iq"
                | "dropout"
                | "rout"
                | "ic"
        ) {
            return Err(format!("E_QUERY parameter {k}"));
        }
        d[k] = v.clone()
    }
    root["parts"] = Value::Array(parts);
    Ok(())
}
pub fn prepare(root: &Value) -> Res<Vec<Value>> {
    let mut parts = vec![];
    for mut d in expanded(root)? {
        for (key, ty, unit) in [("esr", "R", "Ohm"), ("esl", "L", "H")] {
            if let Some(v) = d.get(key) {
                if !matches!(name(&d["type"])?, "L" | "C") {
                    return Err("E_MODEL ESR/ESL requires storage element".into());
                }
                let x = num(v, unit)?;
                if x != 0. {
                    let id = format!("{}/{key}", name(&d["id"])?);
                    let node = format!("@{id}");
                    parts.push(json!({"id":id,"type":ty,"p":d["p"],"n":node,"value":positive(x)?}));
                    d["p"] = json!(node)
                }
            }
        }
        parts.push(d);
    }
    if parts.len() > 8192 {
        return Err("E_LIMIT expanded branches".into());
    }
    Ok(parts)
}
fn sample(root: &Value, patch: &Value, q: &Value) -> Res<(f64, bool)> {
    let mut root = root.clone();
    change(&mut root, patch)?;
    let mut a = q["analysis"].clone();
    if a.is_null() {
        a = json!({})
    }
    if !a.is_object() {
        return Err("E_QUERY analysis".into());
    }
    let k = name(&q["metric"])?;
    a["select"] = json!([k]);
    let r = run(&root, &a)?;
    Ok((
        r["metrics"][k].as_f64().ok_or("E_MISSING metric")?,
        r["status"] == "pass",
    ))
}
pub fn study(root: &Value, q: &Value) -> Res<Value> {
    let op = name(&q["op"])?;
    let mut axes = vec![];
    let mut names = vec![];
    for (id, v) in q["vary"].as_object().ok_or("E_QUERY vary")? {
        let a = if let Some(xs) = v.as_array() {
            xs.iter().map(|x| num(x, "")).collect::<Res<Vec<_>>>()?
        } else {
            let nominal = num(&v["nominal"], "")?;
            let tol = positive(num(&v["tolerance"], "")?)?;
            vec![nominal * (1. - tol), nominal * (1. + tol)]
        };
        if a.is_empty() || a.len() > 4096 {
            return Err("E_LIMIT axis".into());
        }
        names.push(id);
        axes.push(a)
    }
    if names.is_empty() || names.len() > 16 {
        return Err("E_LIMIT vary dimensions".into());
    }
    let mut samples = vec![];
    let mut seed = q["seed"].as_u64().unwrap_or(1);
    if op == "monte_carlo" {
        for _ in 0..count(q, "samples", 128, 4096)? {
            let mut p = json!({});
            for (k, a) in names.iter().zip(&axes) {
                if a.len() != 2 || a[0] > a[1] {
                    return Err("E_QUERY MC [min,max]".into());
                }
                seed = seed
                    .wrapping_mul(6364136223846793005)
                    .wrapping_add(1442695040888963407);
                p[*k] = json!(a[0] + (a[1] - a[0]) * ((seed >> 11) as f64 / (1u64 << 53) as f64));
            }
            samples.push(p)
        }
    } else if op == "sensitivity" {
        for (k, a) in names.iter().zip(&axes) {
            if a.len() != 2 || a[0] >= a[1] {
                return Err("E_QUERY sensitivity endpoints".into());
            }
            for v in a {
                let mut p = json!({});
                p[*k] = json!(v);
                samples.push(p)
            }
        }
    } else {
        samples.push(json!({}));
        for (k, a) in names.iter().zip(&axes) {
            if op == "corner" && a.len() != 2 {
                return Err("E_QUERY corner endpoints".into());
            }
            if samples.len() * a.len() > 4096 {
                return Err("E_LIMIT product".into());
            }
            let mut next = vec![];
            for s in samples {
                for v in a {
                    let mut p = s.clone();
                    p[*k] = json!(v);
                    next.push(p)
                }
            }
            samples = next
        }
    }
    let threads = count(q, "workers", 1, 8)?.min(samples.len());
    let values = std::thread::scope(|scope| {
        let tasks = samples
            .chunks(samples.len().div_ceil(threads))
            .map(|chunk| {
                scope.spawn(move || chunk.iter().map(|s| sample(root, s, q)).collect::<Vec<_>>())
            })
            .collect::<Vec<_>>();
        tasks
            .into_iter()
            .flat_map(|h| h.join().expect("sample worker"))
            .collect::<Vec<_>>()
    });
    let range = q
        .get("bounds")
        .map(|v| -> Res<_> {
            let (a, b) = (num(&v[0], "")?, num(&v[1], "")?);
            if a > b {
                return Err("E_RANGE invalid bounds".into());
            }
            Ok(a..=b)
        })
        .transpose()?;
    let mut sorted = vec![];
    let mut failed = 0;
    let mut errors = vec![];
    let (mut min, mut max) = (0, 0);
    let mut lo = f64::INFINITY;
    let mut hi = f64::NEG_INFINITY;
    for (i, r) in values.iter().enumerate() {
        match r {
            Ok((x, pass)) => {
                if *x < lo {
                    min = i;
                    lo = *x
                }
                if *x > hi {
                    max = i;
                    hi = *x
                }
                sorted.push(*x);
                failed += (!pass || range.as_ref().is_some_and(|r| !r.contains(x))) as usize
            }
            Err(e) => errors.push(json!([i, e])),
        }
    }
    if sorted.is_empty() {
        return Err(format!("E_MISSING all samples invalid: {}", errors[0]));
    }
    sorted.sort_by(f64::total_cmp);
    let quant = |p: f64| sorted[((sorted.len() - 1) as f64 * p).round() as usize];
    let mut impact = vec![];
    if op == "sensitivity" {
        for (j, k) in names.iter().enumerate() {
            if let (Ok((a, _)), Ok((b, _))) = (&values[2 * j], &values[2 * j + 1]) {
                impact.push(
                    json!({"parameter":k,"slope":(b-a)/(axes[j][1]-axes[j][0]),"span":(b-a).abs()}),
                )
            }
        }
        impact.sort_by(|a, b| {
            b["span"]
                .as_f64()
                .partial_cmp(&a["span"].as_f64())
                .unwrap_or(std::cmp::Ordering::Equal)
        })
    }
    let mut result = json!({"status":if failed>0{"fail"}else if errors.is_empty(){"pass"}else{"unknown"},"op":op,"coverage":match op{"monte_carlo"=>"uniform samples only, not yield","sensitivity"=>"one axis at a time","corner"=>"specified vertices only",_=>"enumerated grid only"},"metric":q["metric"],"seed":q["seed"].as_u64().unwrap_or(1),"samples":samples.len(),"failed":failed,"invalid":errors.len(),"first_error":errors.first(),"min":lo,"max":hi,"mean":sorted.iter().sum::<f64>()/sorted.len() as f64,"p05":quant(0.05),"p50":quant(0.5),"p95":quant(0.95),"min_at":samples[min],"max_at":samples[max],"influence":impact});
    if let Some(bounds) = q.get("bounds") {
        let (a, b) = (num(&bounds[0], "")?, num(&bounds[1], "")?);
        let margin = (lo - a).min(b - hi);
        result["margin"] = json!(margin);
        result["worst_tested"] = samples[if lo - a <= b - hi { min } else { max }].clone();
        if margin < 0. {
            result["status"] = json!("fail")
        }
    }
    if q["detail"] == true {
        result["points"] = json!(samples);
        result["measurements"] = json!(values.iter().map(|r| r.as_ref().ok()).collect::<Vec<_>>());
        result["errors"] = json!(errors)
    }
    Ok(result)
}
