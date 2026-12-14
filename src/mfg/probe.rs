use super::*;
pub fn plan(b: &Board, v: &Value, p: &Value, a: &[Mark]) -> Res<Value> {
    let t = &v["test"];
    let lim = &p["limits"];
    let nominal = |k: &str, default| lim[k].as_i64().map_or(default, |n| n as i32);
    let dia = num(t, "diameter", nominal("probe", 600))?;
    ensure(
        dia > 0 && dia % 2 == 0 && dia >= nominal("probe", 0),
        "probe diameter",
    )?;
    let edge = nominal("probe_edge", 1000);
    let gap = nominal("probe_body", 250);
    let face_req = t["face"].as_str().unwrap_or("both");
    let mode = t["mode"].as_str().unwrap_or("flying");
    ensure(
        matches!(face_req, "top" | "bottom" | "both") && matches!(mode, "flying" | "bed"),
        "probe config",
    )?;
    let pitch = if mode == "bed" {
        num(t, "pitch", 0)?
            .max(nominal("probe_pitch", 1270))
            .max(dia)
    } else {
        0
    };
    let mut nets: BTreeSet<String> = b.nets.keys().cloned().collect();
    if t.get("nets").is_some() {
        nets = array(t, "nets")?
            .iter()
            .map(|x| x.as_str().unwrap_or("").to_string())
            .collect();
        ensure(
            !nets.is_empty() && nets.iter().all(|n| b.nets.contains_key(n)),
            "unknown probe net",
        )?
    }
    type Contact = (i32, String, usize, Pt, &'static str);
    let mut hits: BTreeMap<String, Vec<Contact>> = BTreeMap::new();
    let mut reject = BTreeMap::<&str, usize>::new();
    let n = b.stack.count();
    let mut added = 0i64;
    for l in [1, n] {
        if (l == 1 && face_req == "bottom") || (l == n && face_req == "top") {
            continue;
        }
        let file = mask_layer(l);
        let masks: BTreeMap<_, _> = a
            .iter()
            .filter(|x| x.file == file)
            .map(|x| (&x.id, x))
            .collect();
        let cu = fab::copper_name(l, n);
        for m in a
            .iter()
            .filter(|x| x.file == cu && matches!(x.role, "via" | "pad") && nets.contains(&x.net))
        {
            let id = m.id.split('.').next().unwrap();
            let part = b.parts.iter().find(|x| x.id == id);
            let tp = part.is_some_and(|x| x.kind == "TP");
            let bore = if m.role == "via" {
                b.rules.drill
            } else {
                b.pad(&m.id)?.drill
            };
            if tp && id.starts_with("TPM") {
                added += i64::from(m.size.0) * i64::from(m.size.1)
            }
            let s = Shape::circle(m.at, dia);
            let reason = if t["assembled_only"] == true && dnp(v, id) {
                "unpopulated"
            } else if bore > 0 && (!flag(t, "crown", false)? || bore + 100 > dia) {
                "requires_crown"
            } else if !tp && bore == 0 && !dnp(v, id) {
                "assembled"
            } else if m.size.0.min(m.size.1) < dia {
                "diameter"
            } else if !masks.get(&m.id).is_some_and(|x| {
                x.size.0 >= dia + 2 * (x.at.0 - m.at.0).abs()
                    && x.size.1 >= dia + 2 * (x.at.1 - m.at.1).abs()
            }) {
                "mask"
            } else if b.mech.edge(s, b.size) < edge as f64 || !b.mech.clear(s, gap, true) {
                "edge_or_fixture"
            } else if b.parts.iter().any(|x| {
                x.kind != "TP"
                    && !dnp(v, &x.id)
                    && (x.face == l || thru(x))
                    && !(id == x.id && x.face != l && bore > 0)
                    && s.too_close(crate::footprint::geometry(x).1, gap)
            }) {
                "body"
            } else {
                ""
            };
            if !reason.is_empty() {
                *reject.entry(reason).or_default() += 1;
                continue;
            }
            hits.entry(m.net.clone()).or_default().push((
                if id.starts_with("TPM") {
                    2
                } else if tp {
                    0
                } else {
                    1
                },
                m.id.clone(),
                l,
                m.at,
                if bore > 0 { "crown" } else { "pad" },
            ));
        }
    }
    let mut order: Vec<_> = nets.iter().collect();
    order.sort_by_key(|k| hits.get(*k).map_or(0, Vec::len));
    let mut chosen: Vec<(usize, Pt)> = vec![];
    let mut points = vec![];
    let mut missing = vec![];
    let mut plan = vec![];
    for net in order {
        let count = num(&t["counts"], net, 1)?;
        ensure((1..=32).contains(&count), "probe count")?;
        let mut selected = vec![];
        let candidates = hits.entry(net.clone()).or_default();
        candidates.sort_by_key(|x| x.0);
        for (_, id, l, at, kind) in candidates {
            if selected.contains(id)
                || chosen
                    .iter()
                    .any(|(layer, pos)| *l == *layer && pos.d2(*at) < i64::from(pitch).pow(2))
            {
                *reject.entry("spacing").or_default() += 1;
                continue;
            }
            chosen.push((*l, *at));
            selected.push(id.clone());
            points.push(json!({"pin":id,"net":net,"face":l,"at":xy(*at),"contact":kind,"role":if selected.len()>1{"sense"}else{"probe"},"diameter":dia}));
            if selected.len() == count as usize {
                break;
            }
        }
        if selected.len() < count as usize {
            missing.push(net)
        }
        let terminals: Vec<_> = b
            .pads
            .iter()
            .filter(|x| x.net == *net)
            .map(|x| &x.id)
            .collect();
        plan.push(json!({"id":format!("T{}",plan.len()+1),"requirement":"connectivity","net":net,"contacts":selected,"affected":terminals,"stimulus":"unpowered continuity","instrument":"flying probe / fixture","limits":null,"model":"same logical net","status":"candidate","risks":"opens, shorts, assembly access; fixture and limits unverified"}))
    }
    for m in array(t, "measure")? {
        let net = m["net"].as_str().ok_or("E_TEST net")?;
        ensure(
            nets.contains(net)
                && m["function"].is_string()
                && m["condition"].is_string()
                && m["instrument"].is_string()
                && m["model_source"].is_string(),
            "test evidence",
        )?;
        let mut row = m.clone();
        if let (Some(pred), Some(tol), Some(err)) = (
            m["prediction"].as_f64(),
            m["part_error"].as_f64(),
            m["measurement_error"].as_f64(),
        ) {
            ensure(
                tol >= 0. && err >= 0. && pred.abs() + tol + err < 1e50,
                "test budget",
            )?;
            row["candidate_interval"] = json!([pred - tol - err, pred + tol + err])
        }
        row["id"] = json!(format!("T{}", plan.len() + 1));
        row["status"] = json!("candidate_only");
        row["accessible"] = json!(!missing.iter().any(|x| x.as_str() == net));
        row["affected"] = json!(
            b.pads
                .iter()
                .filter(|x| x.net == net)
                .map(|x| &x.id)
                .collect::<Vec<_>>()
        );
        plan.push(row)
    }
    let required = nets.len();
    let available = required - missing.len();
    Ok(
        json!({"mode":mode,"face":face_req,"points":points,"tests":plan,"summary":{"network_count":b.nets.len(),"required":required,"accessible":available,"point_count":chosen.len(),"coverage_ppm":(available*1000000).checked_div(required),"new_pad_bbox_um2":added,"electrical_coverage":null,"structural":null,"functional":null},"rejected":reject,"missing":missing,"pitch":pitch,"limitations":["geometric candidates only","confirm fixture travel, pressure, measurement uncertainty and assembled clearances","no instrument execution"]}),
    )
}
