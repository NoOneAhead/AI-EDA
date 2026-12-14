//! Job entry points into the same intent solver, node bindings and electrical/field checks.
use super::*;

pub fn seed(spec: &Value, q: &Value) -> Res<Value> {
    let mut options = q.clone();
    options["intent"] = spec.clone();
    options["detail"] = json!(true);
    options["level"] = json!(if spec.get("sourcing").is_some() {
        "E"
    } else {
        "C"
    });
    let mut search = Engine::default().request(&options, None)?;
    let rows = search["candidates"]
        .as_array_mut()
        .ok_or("E_MISSING candidates")?;
    for row in rows {
        row["electrical"] = Value::Null;
        row["physical"] = Value::Null;
    }
    Ok(search)
}

pub fn recheck(
    spec: &Value,
    notes: &Value,
    s: &Snapshot,
    opts: &Value,
    channels: usize,
    requirements: &Value,
) -> Res<Value> {
    let x = Intent::parse(spec)?;
    let mut b = Budget::new(opts)?;
    let proposal = Proposal {
        code: s.code.clone(),
        notes: notes.clone(),
        rule: String::new(),
        metrics: Value::Null,
    };
    let mut metrics = json!({"parts":s.d.board.parts.len(),"vias":s.summary()["vias"],"length":number(&s.summary()["length_um"])?*1e-6,"area":s.d.board.size.0 as f64*s.d.board.size.1 as f64*1e-12,"layers":s.d.board.stack.count(),"bom":s.d.board.electrical.devices.values().collect::<BTreeSet<_>>().len()});
    let e = check::electric_test(&x, &proposal, &mut b, &mut metrics)?;
    let mut responses = vec![];
    let mut shared = vec![];
    let mut supply_runs = vec![];
    let mut stress = Value::Null;
    if let Some(range) = requirements.get("supply_v") {
        let bounds = intent::interval(range, "V")?;
        if x.kind == "mcu"
            || bounds[0] < x.rail
            || bounds[0] > x.supply
            || bounds[1] < x.supply
            || bounds[1] > 5.5
        {
            return Err("E_UNSUPPORTED supply envelope".into());
        }
        for vin in bounds {
            let mut ir = e["ir"].clone();
            let pin = ir["parts"]
                .as_array_mut()
                .ok_or("E_MODEL parts")?
                .iter_mut()
                .find(|p| p["id"] == "supply/VIN")
                .ok_or("E_MISSING VIN")?;
            pin["value"] = json!(vin);
            let d = b.simulate(&ir, json!({"op":"dc","select":["v:OUT","v:VCC","v:VREF"]}))?;
            let bias = number(&d["metrics"]["v:OUT"])?;
            if x.dc.is_some_and(|[lo, hi]| bias < lo || bias > hi) {
                return Err("E_TARGET supply bias".into());
            }
            supply_runs.push(json!({"vin":vin,"metrics":d["metrics"]}));
        }
        if requirements["stress"] == "reference_box" {
            stress = stress::envelope(&x, &e["ir"], notes, bounds)?;
            if channels > 1 {
                let model =
                    electric::board::model(stress["reference"].as_str().ok_or("E_REFERENCE")?)?
                        .ok_or("E_REFERENCE model")?;
                let initial = number(&model["parameters"]["tolerance"])?;
                let mut outputs = vec!["v:OUT".to_owned(), "v:VCC".into(), "v:VREF".into()];
                outputs.extend((2..=channels).map(|i| format!("v:CH{i}_OUT")));
                for vin in bounds {
                    for rail in [0.99, 1.01] {
                        for r in [1. - initial, 1. + initial] {
                            let mut ir = e["ir"].clone();
                            for part in ir["parts"].as_array_mut().ok_or("E_MODEL parts")? {
                                if part["id"] == "supply/VIN" {
                                    part["value"] = json!(vin)
                                }
                                if part["type"] == "ldo" {
                                    if part["p"] == "VREF" {
                                        part["value"] = json!(r * x.rail)
                                    }
                                    if part["p"] == "VCC" {
                                        part["value"] = json!(rail * x.rail)
                                    }
                                }
                            }
                            let d = b.simulate(&ir, json!({"op":"dc","select":outputs}))?;
                            for name in &outputs {
                                let y = number(&d["metrics"][name])?;
                                let ok = match name.as_str() {
                                    "v:VCC" => (y - rail * x.rail).abs() < 1e-6,
                                    "v:VREF" => (y - r * x.rail).abs() < 1e-6,
                                    _ => x.dc.is_none_or(|[l, h]| l <= y && y <= h),
                                };
                                if !ok {
                                    return Err(format!("E_TARGET shared {name} {y}"));
                                }
                            }
                            shared.push(json!({"vin":vin,"vcc_factor":rail,"reference_factor":r,"metrics":d["metrics"]}));
                        }
                    }
                }
            }
        }
    }

    for i in 2..=channels {
        let name = format!("CH{i}_OUT");
        let sweep = b.simulate(
            &e["ir"],
            json!({"op":"ac","out":name,"start":0.001,"stop":20000.0,"points":241,"waveform":true}),
        )?;
        let bias = number(&e["dc"]["metrics"][format!("v:{name}")])?;
        let gain = number(&sweep["waveform"][0][3])?;
        let cutoff = number(&sweep["metrics"]["high_3db_hz"])?;
        for (key, y, limits) in [
            ("gain", gain, x.gain),
            ("bias", bias, x.dc),
            ("cutoff", cutoff, x.fc),
        ] {
            if let Some([lo, hi]) = limits
                && (y < lo || y > hi)
            {
                return Err(format!("E_TARGET {name} {key} {y}"));
            }
        }
        let mut corners = vec![];
        if x.raw["tolerance"] == "corners" {
            let mut trial = e["ir"].clone();
            let mut axes = vec![];
            for a in e["axes"].as_array().ok_or("E_MODEL axes")? {
                let target = format!("CH{i}_{}", a[1].as_str().ok_or("E_MODEL axis")?);
                let idx = trial["parts"]
                    .as_array()
                    .ok_or("E_MODEL parts")?
                    .iter()
                    .position(|d| d["id"] == target)
                    .ok_or("E_MODEL replica axis")?;
                let d = &trial["parts"][idx];
                let value =
                    electric::ir::num(&d["value"], if d["type"] == "R" { "Ohm" } else { "F" })?;
                axes.push((idx, value, number(&d["tolerance"])?));
            }
            for mask in 0..(1usize << axes.len()) {
                for (bit, &(idx, v, t)) in axes.iter().enumerate() {
                    trial["parts"][idx]["value"] =
                        json!(v * (1. + if mask & (1 << bit) == 0 { -t } else { t }));
                }
                let output = format!("v:{name}");
                let d = b.simulate(&trial, json!({"op":"dc","select":[output]}))?;
                let ac=b.simulate(&trial,json!({"op":"ac","out":name,"start":0.001,"stop":0.001,"points":1,"waveform":true}))?;
                let y = number(&d["metrics"][&output])?;
                let g = number(&ac["waveform"][0][3])?;
                if x.dc.is_some_and(|[l, h]| y < l || y > h)
                    || x.gain.is_some_and(|[l, h]| g < l || g > h)
                {
                    return Err(format!("E_TARGET replica {name} mask {mask}"));
                }
                corners.push(json!([mask, y, g]));
            }
        }
        responses.push(json!({"net":name,"gain":gain,"bias_v":bias,"cutoff_hz":cutoff,"independent_dc_gain":corners}));
    }
    let f = check::field(&x, &proposal, &mut b, s, &e, &mut metrics)?;
    check::constraints(&x, &metrics, true)?;
    Ok(
        json!({"shared_supply_reference_dc":shared,"stress":stress,"supply_sweep":supply_runs,"metrics":metrics,"review":e["review"],"corners":e["corners"],"dc":e["dc"]["metrics"],"ac":e["ac"]["metrics"],"transient":e["transient"]["metrics"],"replicas":responses,"field":f,"simulations":b.sim,"physics":b.fields}),
    )
}

// Partition the synthesized circuit at the regulator and precision-reference boundaries.
// Duplicate only downstream roles; each dual amplifier owns its buffer and gain channel.
pub fn expand(code: &str, trace: &mut Value, count: usize) -> Res<String> {
    if count == 1 {
        return Ok(code.into());
    }
    if !matches!(count, 2 | 4) || trace["signal"]["used_channels"].as_u64() != Some(2) {
        return Err("E_UNSUPPORTED replication requires dual active stage".into());
    }
    let original = trace.clone();
    let parts = original["parts"].as_object().ok_or("E_GRAPH roles")?;
    let mut shared: BTreeSet<_> = parts
        .iter()
        .filter(|(_, v)| {
            matches!(
                v["why"].as_str(),
                Some("supply -> rail" | "precision reference")
            )
        })
        .map(|(k, _)| k.clone())
        .collect();
    for (k, v) in parts {
        if let Some(target) = v["why"].as_str().and_then(|s| s.strip_prefix("bypass "))
            && shared.contains(target.split('.').next().unwrap())
        {
            shared.insert(k.clone());
        }
    }
    let local = |id: &str| !shared.contains(id.split('.').next().unwrap());
    let shared_net = |n: &str| matches!(n, "VCC" | "VIN" | "GND" | "VREF");
    let mut wires = original["nets"].as_object().ok_or("E_GRAPH nets")?.clone();
    let mut prefix = String::new();
    let mut stage = vec![];
    let mut tail = String::new();
    let mut nc = vec![];
    let mut settings = Value::Null;
    for line in code.lines() {
        if let Some(t) = line.strip_prefix("#@ ") {
            settings = serde_json::from_str(t).map_err(|_| "E_GRAPH stimulus")?
        } else if let Some(t) = line.strip_prefix("nc = [") {
            nc.extend(t.trim_end_matches(']').split(',').map(str::to_owned))
        } else if line.starts_with("net ") {
            continue;
        } else if line.starts_with("pour ") || line.starts_with("variant ") {
            tail.push_str(&format!("{line}\n"))
        } else if line.contains(" = device(")
            || line.starts_with("pin ")
            || line.starts_with("bypass ")
        {
            stage.push(line)
        } else {
            prefix.push_str(&format!("{line}\n"))
        }
    }
    let extras = settings["extra"]
        .as_array()
        .ok_or("E_GRAPH extras")?
        .clone();
    let mut body = stage.join("\n") + "\n";
    for i in 2..=count {
        let remap = |s: &str| format!("CH{i}_{s}");
        for &line in &stage {
            if let Some((k, _)) = line.split_once(" = device(") {
                if local(k) {
                    body.push_str(&format!("{}\n", remap(line)));
                    let mut row = parts[k].clone();
                    row["origin"] = json!(k);
                    row["why"] = json!("parallel channel");
                    trace["parts"][remap(k)] = row
                }
            } else if let Some(t) = line.strip_prefix("pin ") {
                if local(t) && !t.contains("source(") && !t.contains("ground") {
                    body.push_str(&format!("pin {}\n", remap(t)))
                }
            } else if let Some((a, z)) = line
                .strip_prefix("bypass ")
                .and_then(|v| v.split_once(" = "))
                && local(a)
            {
                body.push_str(&format!("bypass {} = {}\n", remap(a), remap(z)))
            }
        }
        for (net, terminals) in original["nets"].as_object().unwrap() {
            let name = if shared_net(net) {
                net.clone()
            } else {
                remap(net)
            };
            let list = wires
                .entry(name)
                .or_insert(json!([]))
                .as_array_mut()
                .unwrap();
            for pin in terminals
                .as_array()
                .unwrap()
                .iter()
                .filter_map(Value::as_str)
                .filter(|x| local(x))
            {
                // Additional signal headers share ground; their supply input is deliberately unconnected.
                if net == "VIN" || net == "VCC" && pin.starts_with("J1.") {
                    nc.push(remap(pin))
                } else {
                    list.push(json!(remap(pin)))
                }
            }
        }
        for mut item in extras.clone() {
            for k in [0, 2, 3] {
                if let Some(s) = item[k].as_str()
                    && !shared_net(s)
                {
                    item[k] = json!(remap(s))
                }
            }
            settings["extra"].as_array_mut().unwrap().push(item);
        }
        for path in ["/loads", "/reference_rail/loads"] {
            if let Some(loads) = original.pointer(path).and_then(Value::as_array) {
                for mut load in loads.clone() {
                    for key in ["pin", "return"] {
                        load[key] = json!(remap(load[key].as_str().ok_or("E_GRAPH load")?))
                    }
                    trace
                        .pointer_mut(path)
                        .unwrap()
                        .as_array_mut()
                        .unwrap()
                        .push(load)
                }
            }
        }
    }
    for (net, v) in &wires {
        let ids: Vec<_> = v
            .as_array()
            .unwrap()
            .iter()
            .filter_map(Value::as_str)
            .collect();
        if !ids.is_empty() {
            body.push_str(&format!("net {net} = [{}]\n", ids.join(",")))
        }
    }
    if !nc.is_empty() {
        body.push_str(&format!("nc = [{}]\n", nc.join(",")))
    }
    trace["nets"] = Value::Object(wires);
    Ok(format!("{prefix}{body}{tail}#@ {settings}\n"))
}

/// Reuse the locked intent, tolerances, stress axes and test budgets for sample-only overlays.
pub(crate) fn laboratory(project: &Value, ir: Value) -> Res<Value> {
    let input = &project["input"];
    let x = Intent::parse(&input["intent"])?;
    let notes = &project["trace"];
    let proposal = Proposal {
        code: input["source"].as_str().ok_or("E_MODEL board")?.into(),
        notes: notes.clone(),
        rule: String::new(),
        metrics: Value::Null,
    };
    let mut b = Budget::new(&json!({}))?;
    let mut metrics = json!({});
    let e = check::electric_ir(&x, &proposal, &mut b, &mut metrics, ir)?;
    let req = &input["requirements"];
    let sweeps = if req["stress"] == "reference_box" {
        let bounds = intent::interval(&req["supply_v"], "V")?;
        stress::envelope(&x, &e["ir"], notes, bounds)?["sweeps"].take()
    } else {
        Value::Null
    };
    let ok = metrics["corner_misses"] == 0
        && sweeps.as_array().is_none_or(|a| {
            a.iter()
                .all(|r| r["failed"] == 0 && r["rail_crossings"] == 0)
        });
    Ok(
        json!({"ok":ok,"metrics":metrics,"corners":e["corners"].as_array().map(Vec::len),"sweeps":sweeps}),
    )
}
