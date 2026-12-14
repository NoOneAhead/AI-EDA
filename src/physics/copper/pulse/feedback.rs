//! Recompute copper, dynamic losses and the board heat problem before ranking.
use super::*;
pub(super) fn junction(q: &Value) -> V {
    let v = model::record(string(q, "mpn")?)?;
    let Some(tc) = q.get("case_c") else {
        return Ok(
            json!({"ok":false,"junction_c":null,"missing":"independent fixed case temperature"}),
        );
    };
    let tc = tc.as_f64().ok_or_else(|| invalid("case_c"))?;
    let rows: Vec<[f64; 2]> =
        serde_json::from_value(q["dwell_s_w"].clone()).map_err(|_| invalid("dwell_s_w"))?;
    if rows.is_empty()
        || rows.len() > 8192
        || rows
            .iter()
            .any(|&[t, w]| t <= 0. || w < 0. || t > 1000. || w > 1e7)
    {
        return Err(invalid("duration, power"));
    }
    let poles: Vec<[f64; 2]> =
        serde_json::from_value(v["zth"]["foster_s_k_w"].clone()).map_err(|_| invalid("Foster"))?;
    if poles.is_empty() || poles.len() > 256 || poles.iter().any(|&[t, r]| t <= 0. || r <= 0.) {
        return Err(invalid("Foster signs"));
    }
    let period = rows.iter().map(|p| p[0]).sum::<f64>();
    let mut x = vec![0.; poles.len()];
    let next = |x: &mut [f64], h: f64, power: f64| {
        for (z, &[t, r]) in x.iter_mut().zip(&poles) {
            *z += (power * r - *z) * -(-h / t).exp_m1()
        }
    };
    if q["periodic"] == true {
        for &[h, p] in &rows {
            next(&mut x, h, p)
        }
        for (z, &[t, _]) in x.iter_mut().zip(&poles) {
            *z /= -(-period / t).exp_m1()
        }
    }
    let init = x.clone();
    let mut trace = vec![[0., tc + x.iter().sum::<f64>()]];
    let mut t = 0.;
    for [h, p] in rows {
        next(&mut x, h, p);
        t += h;
        trace.push([t, tc + x.iter().sum::<f64>()])
    }
    let residual = x
        .iter()
        .zip(init)
        .map(|(a, b)| (a - b).abs())
        .fold(0., f64::max);
    let mut result = json!({"ok":true,"junction_c":trace.last().unwrap()[1],"endpoints_max_c":trace.iter().map(|p|p[1]).fold(f64::NEG_INFINITY,f64::max),"cycle_difference_k":residual,"qualified":false,"scope":"Declared fixed case, JC only. Normalized raster fit, no PCB superposition or sub-resolution certification","model":v["digest"]});
    if q["detail"] == true {
        result["trace_s_c"] = json!(trace)
    }
    Ok(result)
}
pub(super) fn binding(q: &Value, s: &Snapshot) -> Res<()> {
    // Make schematic substitutions explicit. No implicit component swaps on a routed board.
    let board = &s.d.board;
    let ids = &q["bind"];
    let part = |key| -> Res<&Part> {
        let id = string(ids, key)?;
        board
            .parts
            .iter()
            .find(|x| x.id == id)
            .ok_or_else(|| invalid("bound site"))
    };
    let mpn = string(q, "mpn")?;
    if part("low")?.value != mpn
        || part("high")?.value != mpn
        || part("driver")?.value != string(&q["driver"], "mpn")?
    {
        return Err(invalid("BOM model mismatch"));
    }
    if let Some(rc) = q.get("snubber") {
        let v = |id: &str| -> Res<f64> {
            board
                .parts
                .iter()
                .find(|a| a.id == id)
                .and_then(|a| {
                    a.value.parse::<f64>().ok().or_else(|| {
                        let item = &q["bom"][id];
                        (item["mpn"] == a.value
                            && item["source"]
                                .as_str()
                                .is_some_and(|x| x.starts_with("https://")))
                        .then(|| item["si"].as_f64())
                        .flatten()
                    })
                })
                .ok_or_else(|| invalid("snubber SI BOM"))
        };
        if v("Rsn")? != pos(rc, "r_ohm")? || v("Csn")? != pos(rc, "c_f")? {
            return Err(invalid("snubber mismatch"));
        }
    }
    let r = part("gate_r")?
        .value
        .replace('R', ".")
        .parse::<f64>()
        .map_err(|_| invalid("gate resistor encoding"))?;
    if (r - pos(q, "rg_ohm")?).abs() > 1e-8 {
        return Err(invalid("gate resistor differs from BOM"));
    }
    let has = |basis: &str, key: &str| -> bool {
        let Some(site) = ids[key].as_str() else {
            return false;
        };
        q["loops"]
            .as_array()
            .into_iter()
            .flatten()
            .filter(|z| z["kind"] == basis)
            .any(|z| {
                z["paths"].as_array().into_iter().flatten().any(|p| {
                    p.as_array().into_iter().flatten().any(|a| {
                        a.as_str()
                            .is_some_and(|pin| pin.split('.').next() == Some(site))
                    })
                })
            })
    };
    for (k, n) in [
        ("low_gate", "gate_r"),
        ("low_gate", "driver"),
        ("low_gate", "low"),
        ("high_gate", "high"),
        ("commutation", "high"),
        ("commutation", "low"),
    ] {
        if !has(k, n) {
            return Err(invalid("binding outside port basis"));
        }
    }
    Ok(())
}
pub(super) fn prepare(q: &Value, alt: &Value) -> V {
    let rg = alt
        .get("rg_ohm")
        .unwrap_or(&q["rg_ohm"])
        .as_f64()
        .ok_or("E_GATE")?;
    let mut z = q.clone();
    let source = string(q, "text")?;
    let variant = alt
        .get("variant")
        .map(|x| x.as_u64().filter(|v| *v < 8).ok_or("E_VARIANT"))
        .transpose()?;
    let site = string(&q["bind"], "gate_r")?;
    let mut lines = vec![];
    for line in source.lines() {
        let mut text = line.to_string();
        if line.starts_with("variant = ")
            && let Some(i) = variant
        {
            text = format!("variant = {i}")
        }
        if line.starts_with(&format!("{site} = part(")) {
            let (a, b) = line.split_once(", \"").ok_or("E_GATE declaration")?;
            let (_, c) = b.split_once('"').ok_or("E_GATE value")?;
            text = format!("{a}, \"{}\"{c}", rg.to_string().replace('.', "R"))
        }
        if let Some(areas) = alt.get("placement") {
            for (id, area) in areas.as_object().ok_or("E_PLACEMENT")? {
                if line.starts_with(&format!("{id} = "))
                    && let Some((prefix, _)) = line.split_once(" | auto(")
                {
                    let [a, b, c, d]: [u32; 4] = serde_json::from_value(area.clone())
                        .map_err(|_| invalid("placement mm"))?;
                    text = format!("{prefix} | auto({a}mm,{b}mm,{c}mm,{d}mm)")
                }
            }
        }
        lines.push(text)
    }
    if let Some(rc) = alt.get("snubber") {
        let r = pos(rc, "r_ohm")?;
        let c = pos(rc, "c_f")?;
        let bus = string(q, "bus_net")?;
        let sw = string(q, "switch_net")?;
        let drain = string(&q["bind"], "high_drain")?;
        let source = string(&q["bind"], "high_source")?;
        if ![bus, sw, drain, source].iter().all(|s| {
            s.bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
        }) {
            return Err(invalid("pin or net"));
        }
        let n = lines
            .iter()
            .position(|l| l.starts_with("net "))
            .ok_or("E_NET")?;
        lines.insert(
            n,
            format!("Csn = part(\"C0805\", \"{c}\") | near({source},max=9mm)"),
        );
        lines.insert(
            n,
            format!("Rsn = part(\"R0805\", \"{r}\") | near({drain},max=9mm)"),
        );
        for (id, pin) in [(bus, "Rsn.1"), (sw, "Csn.2")] {
            let line = lines
                .iter_mut()
                .find(|l| l.starts_with(&format!("net {id} = [")))
                .ok_or("E_NET")?;
            *line = line.replacen(']', &format!(",{pin}]"), 1)
        }
        lines.push("net RCsn = [Rsn.2,Csn.1]".into());
        z["loops"].as_array_mut().ok_or("E_LOOPS")?.push(
            json!({"kind":"snubber","paths":[[drain,"Rsn.1"],["Rsn.2","Csn.1"],["Csn.2",source]]}),
        );
        z["snubber"] = rc.clone();
    }
    z.as_object_mut().unwrap().remove("candidates");
    z["text"] = json!(lines.join("\n") + "\n");
    z["rg_ohm"] = json!(rg);
    z["detail"] = json!(true);
    z["op"] = json!("dpt");
    z.as_object_mut().unwrap().remove("scenarios");
    Ok(z)
}
pub(super) fn candidate(q: &Value, alt: &Value) -> V {
    let mut z = prepare(q, alt)?;
    let mut snap = assemble(&z)?;
    binding(&z, &snap)?;
    let mut heat = z.clone();
    heat["detail"] = json!(false);
    heat["op"] = json!("power_board");
    let off = string(&q["bind"], "low")?;
    let high = string(&q["bind"], "high")?;
    let hz = pos(&z, "hz")?;
    let mut history = vec![];
    let mut temp = real(&z, "temp_c", 25.)?;
    let mut cache = Cache::default();
    let limit = count(q, "thermal_iterations", 5, 20)?;
    let basis = if z["distributed"] == true {
        Some(volume::run(Some(&snap), &z)?)
    } else {
        None
    };
    for _ in 0..limit {
        z["temp_c"] = json!(temp);
        let em = if let Some(basis) = &basis {
            robust::scale(basis, ir::Material::load(&z)?.resistivity(temp)?)?
        } else {
            em::board(&snap, &z)?
        };
        let pulse = bridge::run(&z, &em)?;
        let events = &pulse["events"];
        let metric = &pulse["metrics"];
        let sum = |k| -> Res<f64> { Ok(num(&events["on"], k)? + num(&events["off"], k)?) };
        let energy = sum("device_j")?;
        let mos = model::Mos::load(&z)?;
        let gate = pos(&z, "gate_v")?;
        let r = 1. / positive(mos.current(0., gate).1, "conductance")?;
        let duration = |name: &str| -> Res<f64> {
            let p = &events[name]["window_s"];
            Ok(p[1].as_f64().unwrap() - p[0].as_f64().unwrap())
        };
        let mut env = z["conditions"].clone();
        // Event windows replace the corresponding dwell times, no Eoss/Qrr addition.
        for (site, event, j) in [(off, "on", energy), (high, "off", sum("high_j")?)] {
            let mut duty = 0.;
            let mut ms = 0.;
            for row in list(&env["switching"][site], "period", 256)? {
                let (t, on, i): (f64, bool, f64) =
                    serde_json::from_value(row.clone()).map_err(|_| invalid("duty"))?;
                if on {
                    duty += t;
                    ms += t * i * i
                }
            }
            if duty < duration(event)? * hz || duty > 1. {
                return Err(invalid("event exceeds duty"));
            }
            if env["watts"].get(site).is_some() {
                return Err(invalid("duplicate watts"));
            }
            let cond = r * ms * (1. - duration(event)? * hz / duty);
            env["watts"][site] = json!(cond + hz * j)
        }
        if z.get("snubber").is_some() {
            env["watts"]["Rsn"] = json!(hz * sum("snubber_j")?)
        }
        let switching = env["switching"].as_object_mut().ok_or("E_SWITCH")?;
        switching.remove(off);
        switching.remove(high);
        if switching.is_empty() {
            env.as_object_mut().unwrap().remove("switching");
        }
        heat["conditions"] = env;
        let board = evaluate(&mut snap, &heat, None, &mut cache)?;
        if board["ok"] != true {
            return Err("E_HEAT".into());
        }
        let h = &board["results"][0]["metrics"];
        let next = num(h, "max_c")?;
        history.push(json!({"temp_proxy_c":temp,"next_c":next,"loss_j":energy,"peak_v":metric["peak_v"],"watts":heat["conditions"]["watts"]}));
        if (next - temp).abs() <= 0.15 {
            let mut metrics = metric.clone();
            metrics["loss_j"] = json!(energy);
            metrics["snubber_w"] = json!(hz * sum("snubber_j")?);
            for k in ["power_h", "gate_h", "ground_f"] {
                metrics[k] = pulse["pcb"][k].clone()
            }
            for k in ["max_drop_v", "rise_k", "max_c", "sheet_w"] {
                metrics[k] = h[k].clone()
            }
            let mut violations = vec![];
            if pulse["ok"] != true {
                violations.push("rating_or_edges")
            }
            let limits = q["limits"].as_object().ok_or("E_LIMITS")?;
            if limits.is_empty() {
                return Err(invalid("limits"));
            }
            for k in limits.keys() {
                if num(&metrics, k)? > num(&q["limits"], k)? {
                    violations.push(k)
                }
            }
            return Ok(
                json!({"ok":violations.is_empty(),"violations":violations,"metrics":metrics,"history":history,"revision":em["revision"],"key":pulse["key"],"numeric":pulse["numeric"],"query":z,"thermal_query":heat}),
            );
        }
        temp = next
    }
    Err("E_THERMAL feedback did not converge".into())
}

pub(super) fn optimize(q: &Value) -> V {
    let specs = list(q, "candidates", 64)?;
    let obj = list(q, "minimize", 16)?
        .iter()
        .map(|k| k.as_str().ok_or_else(|| invalid("metric")))
        .collect::<Res<Vec<_>>>()?;
    let mut rows = vec![];
    for group in specs.chunks(count(q, "workers", 3, 8)?) {
        let answers = std::thread::scope(|scope| {
            group
                .iter()
                .map(|p| scope.spawn(move || candidate(q, p)))
                .collect::<Vec<_>>()
                .into_iter()
                .map(|h| h.join().map_err(|_| "E_WORKER".to_string()).and_then(|a| a))
                .collect::<Vec<_>>()
        });
        for (answer, requested) in answers.into_iter().zip(group) {
            let mut r = answer.unwrap_or_else(|e| json!({"ok":false,"error":e}));
            r["change"] = requested.clone();
            rows.push(r)
        }
    }
    let mut points = vec![];
    for (i, row) in rows.iter().enumerate().filter(|(_, r)| r["ok"] == true) {
        let cost = obj
            .iter()
            .map(|k| num(&row["metrics"], k))
            .collect::<Res<Vec<_>>>()?;
        points.push((i, cost))
    }
    let front: Vec<_> = points
        .iter()
        .filter(|(_, cost)| {
            !points
                .iter()
                .any(|(_, other)| other != cost && other.iter().zip(cost).all(|(a, b)| a <= b))
        })
        .map(|p| p.0)
        .collect();
    let best = front.iter().min_by(|&&i, &&j| {
        rows[i]["metrics"][obj[0]]
            .as_f64()
            .unwrap()
            .total_cmp(&rows[j]["metrics"][obj[0]].as_f64().unwrap())
    });
    let mut v = json!({"ok":best.is_some(),"best":best,"pareto":front,"tried":rows.len(),"accepted":points.len(),"scope":"single leg periodic projection, hottest board cell as temperature proxy, excludes driver heat and reverse quadrant qualification"});
    if let Some(&i) = best {
        v["winner"] = rows[i]["metrics"].clone();
        v["change"] = rows[i]["change"].clone()
    }
    if q["detail"] == true {
        v["trials"] = json!(rows)
    }
    Ok(v)
}
