//! Speculate on isolated snapshots. Only the existing eval/tx protocol may commit.
use super::*;
fn trial(s: &Snapshot, c: &Value) -> Res<Snapshot> {
    let fields = c.as_object().ok_or_else(|| invalid("candidate"))?;
    if fields.is_empty()
        || fields.keys().any(|k| {
            !matches!(
                k.as_str(),
                "patch" | "replace" | "variant" | "insert" | "edits"
            )
        })
    {
        return Err(invalid("candidate field"));
    }
    if c.get("edits").is_some() {
        if fields.len() != 1 {
            return Err(invalid("edits must be isolated"));
        }
        return Snapshot::build(s.edit(&c["edits"])?.code, None);
    }
    let mut code = if let Some(p) = c.get("patch") {
        s.patch(p)?
    } else {
        s.code.clone()
    };
    if let Some(n) = c.get("variant") {
        code = crate::explore::select(&code, n.as_u64().ok_or("E_VARIANT")?)?
    }
    if let Some(values) = c.get("replace") {
        for record in values
            .as_array()
            .filter(|v| v.len() <= 32)
            .ok_or("E_QUERY replace")?
        {
            let a = string(record, "old")?;
            let z = string(record, "new")?;
            let allow = [
                "layer ",
                "dielectric ",
                "class ",
                "zone ",
                "stitch ",
                "path ",
                "keepout pour ",
            ];
            if !allow.iter().any(|k| a.starts_with(k) && z.starts_with(k))
                || code.lines().filter(|&l| l == a).count() != 1
                || z.contains(['\n', '\r', '#'])
            {
                return Err(invalid("unique physical statement"));
            }
            code = code
                .lines()
                .map(|l| if l == a { z } else { l })
                .collect::<Vec<_>>()
                .join("\n")
                + "\n";
        }
    }
    if c.get("insert").is_some() {
        for statement in list(c, "insert", 16)? {
            let text = statement.as_str().ok_or_else(|| invalid("insert"))?;
            if text.contains(['\n', '\r', '#'])
                || !["stitch ", "keepout pour ", "path ", "zone "]
                    .iter()
                    .any(|p| text.starts_with(p))
            {
                return Err(invalid("new physical statement"));
            }
            code.push('\n');
            code.push_str(text);
            code.push('\n')
        }
    }
    Snapshot::build(code, None)
}
fn assess(cache: &mut Cache, s: &Snapshot, q: &Value) -> V {
    let mut input = q.clone();
    if let Some(a) = q.get("analysis") {
        input = a.clone()
    }
    if !matches!(
        input["op"].as_str(),
        Some(
            "impedance"
                | "signal"
                | "pair"
                | "pdn"
                | "return_path"
                | "extract"
                | "power"
                | "thermal"
                | "coupled"
                | "coupling"
                | "annotate"
        )
    ) {
        return Err(invalid("physical analysis"));
    }
    let mut report = cache.request(Some(s), &input)?;
    let b = &s.d.board;
    if !report["metrics"].is_object() {
        return Err(invalid("analysis has no numeric metrics"));
    }
    let mut electrical = json!({"status":b.electrical.status()});
    if let Some(a) = q.get("electrical") {
        electrical = crate::electric::cli(&s.code, a)?
    }
    if electrical["status"] != "pass"
        && matches!(report["status"].as_str(), Some("computed" | "pass"))
    {
        report["status"] = electrical["status"].clone()
    }
    let mut metrics = report["metrics"].take();
    metrics["via_count"] = json!(s.d.routes.values().map(|r| r.vias.len()).sum::<usize>());
    metrics["trace_um"] = json!(s.d.routes.values().map(Route::length).sum::<i32>());
    metrics["copper_um"] = json!(b.stack.copper.iter().map(|l| l.thickness).sum::<i32>());
    let mut r = json!({"status":report["status"],"metrics":metrics,"constraints":report["checks"],"erc":electrical["status"],"drc":"pass","level":report["level"],"scope":report["scope"],"evidence":report["trace"]});
    if q["detail"] == true {
        r["electrical"] = electrical;
        r["physical"] = report
    }
    Ok(r)
}
fn score(r: &Value, goals: &[Value]) -> Res<Vec<f64>> {
    goals
        .iter()
        .map(|goal| {
            let k = goal
                .as_str()
                .or_else(|| goal["metric"].as_str())
                .ok_or("E_QUERY objective")?;
            let x = num(&r["metrics"], k)?;
            Ok(if goal.get("target").is_some() {
                (x - num(goal, "target")?).abs()
            } else if goal["maximize"] == true {
                -x
            } else {
                x
            })
        })
        .collect()
}
pub(super) fn run(s: &Snapshot, q: &Value) -> V {
    let mut cache = Cache::default();
    let original = assess(&mut cache, s, q)?;
    if q["op"] == "physical_check" {
        return Ok(original);
    }
    let mut choices = q["candidates"].as_array().cloned().unwrap_or_default();
    if let Some(widths) = q.get("widths_um") {
        let class = string(q, "class")?;
        let stmt = s
            .code
            .lines()
            .find(|v| v.starts_with(&format!("class {class} ")))
            .ok_or("E_CLASS rail")?;
        let old = stmt
            .split_whitespace()
            .find(|v| v.starts_with("width="))
            .ok_or("E_CLASS width")?;
        for x in widths.as_array().ok_or("E_QUERY widths_um")? {
            let um = x
                .as_u64()
                .filter(|&v| (1..=2000).contains(&v))
                .ok_or("E_QUERY width_um")?;
            let next = stmt.replace(old, &format!("width={}mm", mm(um as i32)));
            choices.push(json!({"replace":[{"old":stmt,"new":next}]}))
        }
    }
    if choices.is_empty() || choices.len() > 32 {
        return Err(invalid("1..32 choices"));
    }
    let goals = list(q, "objectives", 8)?;
    let mut scores = vec![];
    let mut trials = vec![];
    let mut best_code = String::new();
    let mut best = None;
    let mut best_metrics = None;
    let mut best_delta = Value::Null;
    let frozen = if q.get("freeze").is_some() {
        list(q, "freeze", 256)?
            .iter()
            .map(|id| {
                id.as_str()
                    .filter(|v| s.d.board.parts.iter().any(|a| a.id == *v))
                    .ok_or("E_TARGET frozen reference")
            })
            .collect::<Result<Vec<_>, _>>()?
    } else {
        vec![]
    };
    for (i, c) in std::iter::once(&Value::Null).chain(&choices).enumerate() {
        let evaluate = || -> Res<Snapshot> {
            let next = trial(s, c)?;
            for id in &frozen {
                if s.d.board.parts.iter().find(|p| p.id == *id)
                    != next.d.board.parts.iter().find(|p| p.id == *id)
                {
                    return Err(format!("E_FROZEN {id}"));
                }
            }
            if let Some(ns) = q.get("freeze_nets") {
                for v in ns.as_array().ok_or("E_QUERY freeze_nets")? {
                    let n = v.as_str().ok_or("E_QUERY freeze_nets")?;
                    if !s.d.routes.contains_key(n)
                        || s.d.board.stack != next.d.board.stack
                        || s.d.routes.get(n) != next.d.routes.get(n)
                        || (1..=s.d.board.stack.count())
                            .any(|l| ir::shapes(&s.d, n, l) != ir::shapes(&next.d, n, l))
                    {
                        return Err(format!("E_FROZEN net={n}"));
                    }
                }
            }
            if s.d.board.pads.len() != next.d.board.pads.len()
                || s.d.board.size != next.d.board.size
                || s.d.board.nets.keys().ne(next.d.board.nets.keys())
                || s.d
                    .board
                    .pads
                    .iter()
                    .any(|p| !next.d.board.pad(&p.id).is_ok_and(|v| v.net == p.net))
            {
                return Err(invalid("topology change"));
            }
            if s.d.board.stack.count() != next.d.board.stack.count()
                || s.d.board.nets.keys().any(|n| {
                    (1..=s.d.board.stack.count()).any(|l| {
                        next.d.board.gap_on(n, l) < s.d.board.gap_on(n, l)
                            || next.d.board.width_on(n, l) < s.d.board.width_on(n, l)
                    })
                })
            {
                return Err(invalid("candidate weakens width or clearance"));
            }
            Ok(next)
        };
        let next = if i == 0 {
            None
        } else {
            match evaluate() {
                Ok(v) => Some(v),
                Err(e) => {
                    trials.push(json!({"id":i,"status":"rejected","error":e}));
                    continue;
                }
            }
        };
        let ns = next.as_ref().unwrap_or(s);
        let mut r = if i == 0 {
            original.clone()
        } else {
            match assess(&mut cache, ns, q) {
                Ok(v) => v,
                Err(e) => {
                    trials.push(json!({"id":i,"status":"rejected","error":e}));
                    continue;
                }
            }
        };
        r["id"] = json!(i);
        if i != 0 {
            let affected =
                s.d.board
                    .nets
                    .keys()
                    .filter(|n| {
                        s.d.routes.get(*n) != ns.d.routes.get(*n)
                            || s.d.board.stack != ns.d.board.stack
                            || (1..=s.d.board.stack.count())
                                .any(|l| ir::shapes(&s.d, n, l) != ir::shapes(&ns.d, n, l))
                    })
                    .collect::<Vec<_>>();
            r["affected"] = json!(affected)
        }
        if r["status"] == "computed" || r["status"] == "pass" {
            let v = score(&r, goals)?;
            if best_metrics.as_ref().is_none_or(|x| v < *x) {
                best = Some(i);
                best_metrics = Some(v.clone());
                best_code = ns.code.clone();
                let mut change = json!({});
                for (k, x) in r["metrics"].as_object().unwrap() {
                    if let Some((a, b)) = x.as_f64().zip(original["metrics"][k].as_f64()) {
                        change[k] = json!(a - b)
                    }
                }
                best_delta = change;
            }
            scores.push((i, v))
        }
        trials.push(r)
    }
    let front = scores
        .iter()
        .filter(|(_, x)| {
            !scores
                .iter()
                .any(|(_, y)| y != x && y.iter().zip(x).all(|(a, b)| a <= b))
        })
        .map(|p| p.0)
        .collect::<Vec<_>>();
    let mut out = json!({"status":if best.is_some(){"candidate"}else{"fail"},"committed":false,"level":original["level"],"baseline":original["metrics"],"best":best,"pareto":front,"delta":best_delta,"evaluated":trials.len(),"scope":"lexicographic objectives, feasible sampled candidates only","objectives":goals});
    if let Some(i) = best {
        out["affected"] = trials[i]["affected"].clone();
        out["change"] = json!(i.checked_sub(1).map(|idx| &choices[idx]));
        out["metrics"] = trials[i]["metrics"].clone();
        if q["detail"] != true {
            out.as_object_mut().unwrap().remove("baseline");
        }
        if q["source"] == true {
            out["source"] = json!(best_code)
        }
    }
    if q["detail"] == true {
        out["trials"] = Value::Array(trials)
    } else {
        out["states"] = json!(trials.iter().map(|r| &r["status"]).collect::<Vec<_>>())
    }
    Ok(out)
}
