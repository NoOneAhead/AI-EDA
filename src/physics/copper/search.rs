//! Enumerate manufacturable extensions on a single verified route.
//! Preserve failed trials and compare only fully recomputed feasible points.
use super::*;
fn rank(a: &Value, goal: &str) -> Res<[f64; 4]> {
    let m = &a["results"][0]["metrics"];
    let data = [
        num(m, "max_drop_v")?,
        num(m, "sheet_w")? + num(m, "barrel_w")?,
        num(m, "rise_k")?,
        a["loops"].as_array().map_or(0., |v| {
            v.iter()
                .filter(|x| x["kind"] == goal || goal == "area")
                .map(|x| x["projected_mm2"].as_f64().unwrap_or_default())
                .sum()
        }),
    ];
    Ok(data)
}
pub(super) fn optimize(q: &Value, out: Option<&Path>) -> V {
    let source = string(q, "text")?;
    if q.get("cases").is_some() || !q["conditions"].is_object() || q.get("board").is_some() {
        return Err(invalid("single operating point on text board"));
    }
    let objective = q["objective"].as_str().unwrap_or("drop");
    let goal = match objective {
        "drop" => 0,
        "copper" => 1,
        "rise" => 2,
        "area" => 3,
        _ => return Err(invalid("objective")),
    };
    if goal == 3 && q.get("loops").is_none() {
        return Err(invalid("area requires loops"));
    }
    let start = std::time::Instant::now();
    let snap = Snapshot::build(source.into(), None)?;
    let mut trials = vec![q["reinforce"].clone()];
    let mut variants = BTreeMap::new();
    if q.get("variants").is_some() {
        for v in list(q, "variants", 8)? {
            let i = v.as_u64().filter(|i| *i < 256).ok_or("E_VARIANT")?;
            let mut seen = false;
            let mut text = String::new();
            for line in source.lines() {
                if line.trim_start().starts_with("variant =") {
                    seen = true;
                    text.push_str(&format!("variant = {i}"));
                } else {
                    text.push_str(line)
                }
                text.push('\n');
            }
            if !seen {
                return Err(invalid("variant = line"));
            }
            variants.insert(trials.len(), (i, text));
            trials.push(q["reinforce"].clone())
        }
    }
    if let Some(v) = q.get("candidates") {
        trials.extend(
            v.as_array()
                .filter(|v| v.len() <= 20)
                .ok_or("E_CANDIDATES")?
                .iter()
                .cloned(),
        );
    }
    if let Some(spec) = q.get("design") {
        let rail = string(spec, "net")?;
        let mut z = spec.clone();
        let l = count(spec, "layer", 1, snap.d.board.stack.count())?;
        z["stacks_um"] = json!([[snap.d.board.stack.copper[l - 1].thickness]]);
        let plan = plan(&z)?;
        let floor = snap.d.board.width(rail);
        let hi = count(spec, "available_um", 0, 15000)? as i32;
        if hi < floor || hi % 2 != 0 {
            return Err(invalid("available width"));
        }
        let want = plan["candidates"][0]["width_um"].as_f64().ok_or("E_PLAN")? as i32;
        let target = want.clamp(floor, hi);
        for w in [target, (hi + target) / 2, hi] {
            let candidate =
                json!({"widths":{(rail):{"width_um":(w+1)/2*2,"max_neck_um":spec["max_neck_um"]}}});
            if !trials.contains(&candidate) {
                trials.push(candidate)
            }
        }
    }
    if trials.len() < 2 {
        return Err(invalid("no candidates"));
    }
    let workers = std::thread::available_parallelism().map_or(1, |k| k.get().min(3));
    let eval = |id: usize, proposal: &Value, detail: bool, dir: Option<&Path>| {
        let mut z = q.clone();
        z["op"] = json!("power_board");
        z["detail"] = json!(detail);
        if proposal.is_null() {
            z.as_object_mut().unwrap().remove("reinforce");
        } else {
            z["reinforce"] = proposal.clone()
        }
        if let Some((_, text)) = variants.get(&id) {
            z["text"] = json!(text);
            return run(&z, dir);
        }
        let mut design = snap.d.clone();
        design.work.physical = Some(Arc::new(build::from_design(&design, &z)?));
        let mut cand = Snapshot {
            code: snap.code.clone(),
            d: design,
        };
        evaluate(&mut cand, &z, dir, &mut Cache::default())
    };
    let mut rows = Vec::new();
    let mut feasible = Vec::new();
    for chunk in trials.chunks(workers) {
        std::thread::scope(|s| -> Res<()> {
            let base = rows.len();
            let jobs = chunk
                .iter()
                .enumerate()
                .map(|(i, t)| s.spawn(move || eval(base + i, t, false, None)))
                .collect::<Vec<_>>();
            for j in jobs {
                let i = rows.len();
                let item = match j.join().map_err(|_| "E_THREAD")? {
                    Ok(v) => {
                        let score = rank(&v, objective)?;
                        if v["ok"] == true {
                            feasible.push((i, score));
                        }
                        json!({"id":i,"ok":v["ok"],"revision":v["revision"],"metrics":score,"checks":v["results"][0]["checks"],"compute_us":v["compute_us"]})
                    }
                    Err(e) => json!({"id":i,"ok":false,"error":e}),
                };
                let mut item = item;
                if let Some((v, _)) = variants.get(&i) {
                    item["variant"] = json!(v)
                }
                rows.push(item);
            }
            Ok(())
        })?;
    }
    let dominates = |a: &[f64; 4], b: &[f64; 4]| a.iter().zip(b).all(|(u, v)| u <= v) && a != b;
    let frontier = feasible
        .iter()
        .filter(|(_, b)| !feasible.iter().any(|(_, a)| dominates(a, b)))
        .map(|x| x.0)
        .collect::<Vec<_>>();
    let win = feasible
        .iter()
        .filter(|x| frontier.contains(&x.0))
        .min_by(|a, b| a.1[goal].total_cmp(&b.1[goal]))
        .map(|x| x.0);
    let mut value = json!({"ok":win.is_some(),"objective":objective,"selected":win,"pareto":frontier,"columns":["max_drop_v","copper_w","rise_k","projected_mm2"],"trials":rows,"workers":workers,"qualified":false});
    if let Some(i) = win {
        value["change"] = trials[i].clone();
        if let Some((v, _)) = variants.get(&i) {
            value["variant"] = json!(v)
        }
        if out.is_some() || q["detail"] == true {
            let best = eval(i, &trials[i], q["detail"] == true, out)?;
            if best["revision"] != rows[i]["revision"] || best["ok"] != true {
                return Err("E_REPLAY changed candidate".into());
            }
            value["best"] = best;
        }
    }
    value["compute_us"] = json!(start.elapsed().as_micros());
    Ok(value)
}
