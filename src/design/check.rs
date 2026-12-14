use super::*;

pub fn constraints(x: &Intent, m: &Value, final_step: bool) -> Res<()> {
    for (k, &lim) in &x.limits {
        if let Some(v) = m[k].as_f64() {
            if if k == "input_r" { v < lim } else { v > lim } {
                return Err(format!("E_TARGET {k} actual={v} bound={lim}"));
            }
        } else if final_step {
            return Err(format!("E_MISSING hard.{k}"));
        }
    }
    Ok(())
}
fn bound(label: &str, y: f64, r: Option<[f64; 2]>) -> Res<()> {
    if !y.is_finite() {
        return Err(format!("E_NUMERIC {label}"));
    }
    if let Some([a, b]) = r
        && (y < a || y > b)
    {
        return Err(format!("E_TARGET {label} {y} outside [{a},{b}]"));
    }
    Ok(())
}
fn ac(f: f64) -> Value {
    json!({"op":"ac","out":"OUT","start":f,"stop":f,"points":1,"waveform":true})
}
pub fn electric_test(x: &Intent, p: &Proposal, b: &mut Budget, m: &mut Value) -> Res<Value> {
    let root = electric::cli(&p.code, &json!({"op":"ir"}))?["ir"].take();
    electric_ir(x, p, b, m, root)
}

pub(super) fn electric_ir(
    x: &Intent,
    p: &Proposal,
    b: &mut Budget,
    m: &mut Value,
    mut root: Value,
) -> Res<Value> {
    if root["erc"]["status"] != "pass" {
        return Err(format!("E_ERC {}", root["erc"]));
    }
    root["temp_c"] = json!(x.temp);
    if x.kind == "mcu" {
        b.check()?;
        if b.sim >= b.max_sim {
            return Err("E_BUDGET simulations".into());
        }
        b.sim += 1;
        let r = electric::cli(
            &p.code,
            &json!({"op":"review","detail":true,"conditions":{"bus_f":1e-10,"rise_max_s":1e-6,"reset_fraction":0.7,"loads":{"VCC":0.01}}}),
        )?;
        if r["status"] == "fail" {
            return Err(format!("E_ELECTRICAL {}", r["failures"]));
        }
        return Ok(
            json!({"review":r,"ir":root,"scope":"external interface screening, MCU function unknown"}),
        );
    }
    if root["missing"].as_array().is_none_or(|a| !a.is_empty()) {
        return Err(format!("E_MISSING {}", root["missing"]));
    }
    let dc = b.simulate(&root, json!({"op":"dc","detail":true}))?;
    let d = &dc["metrics"];
    let bias = number(&d["v:OUT"])?;
    bound("bias", bias, x.dc)?;
    m["bias_v"] = json!(bias);
    let rail = if x.supply == x.rail { "VCC" } else { "VIN" };
    let current = number(&d[format!("supply_a:supply/{rail}")])?;
    m["current"] = json!(current);
    m["power"] = json!(current * x.supply + number(&d["w:Stimulus"])?.abs());
    let mut anchors = json!({});
    let mut mask = |label: &str, f: f64| -> Res<f64> {
        let r = b.simulate(&root, ac(f))?;
        let db = -20. * number(&r["waveform"][0][1])?.log10();
        anchors[label] = r;
        Ok(db)
    };
    if let Some([f, t]) = x.pass {
        let loss = mask("pass", f)?;
        bound("pass_db", loss, Some([-300., t]))?;
        m["pass_db"] = json!(loss);
        m["pass_margin_db"] = json!(t - loss)
    }
    if let Some([f, t]) = x.stop {
        let loss = mask("stop", f)?;
        bound("stop_db", loss, Some([t, 1000.]))?;
        m["stop_db"] = json!(loss);
        m["stop_margin_db"] = json!(loss - t)
    }
    let sweep=b.simulate(&root,json!({"op":"ac","in":p.notes["input"],"out":"OUT","current":"Stimulus","zout":true,"start":0.001,"stop":x.stop.map_or(20000.,|v|(2.*v[0]).max(20000.)),"points":241,"waveform":true}))?;
    let first = &sweep["waveform"][0];
    let gain = number(&first[3])?;
    m["gain"] = json!(gain);
    m["input_r"] = json!(number(&first[7])? - x.rs);
    m["output_r"] = first[8].clone();
    m["cutoff_hz"] = sweep["metrics"]["high_3db_hz"].clone();
    bound("gain", gain, x.gain)?;
    if x.fc.is_some() {
        bound("cutoff", number(&m["cutoff_hz"])?, x.fc)?
    }
    m["accuracy"] = json!((gain - x.gain.map_or(1., |[a, b]| (a + b) * 0.5)).abs());
    let f = x.freq();
    let tr=b.simulate(&root,json!({"op":"tran","out":"OUT","method":"trap","step":1./(80.*f),"stop":3./f,"waveform":true}))?;
    let min = number(&tr["metrics"]["min_v"])?;
    let max = number(&tr["metrics"]["peak_v"])?;
    bound("output_min", min, Some([0., x.rail]))?;
    bound("output_max", max, Some([0., x.rail]))?;
    m["swing_v"] = json!([min, max]);
    if p.notes["signal"]["used_channels"] != 0 {
        if x.limits.contains_key("output_r") || x.limits.contains_key("input_r") {
            return Err("E_MISSING finite op amp impedance bound".into());
        }
        // Conservative nominal linear-use screen. This is not a guaranteed headroom specification.
        bound(
            "linear headroom",
            min.min(x.rail - max),
            Some([0.1, x.rail]),
        )?;
        if x.load < 10000. {
            return Err("E_MISSING amplifier drive below 10k".into());
        }
    }
    constraints(x, m, false)?;
    let mut corners = vec![];
    let mut varied = vec![];
    for (i, d) in root["parts"].as_array().unwrap().iter().enumerate() {
        let name = d["id"].as_str().unwrap_or("");
        let why = p.notes["parts"][name]["why"].as_str().unwrap_or("");
        if matches!(d["type"].as_str(), Some("R" | "C"))
            && (why.contains('/') || why == "output.bias" && d["type"] == "R")
        {
            let v = electric::ir::num(&d["value"], if d["type"] == "R" { "Ohm" } else { "F" })?;
            varied.push((i, name.to_owned(), v, number(&d["tolerance"])?))
        }
    }
    if varied.len() > 9 {
        return Err("E_LIMIT tolerance axes".into());
    }
    let mut trial = root.clone();
    for mask in 0..(1 << varied.len()) {
        for (j, (i, _, v, t)) in varied.iter().enumerate() {
            trial["parts"][*i]["value"] =
                json!(v * (1. + if mask & (1 << j) != 0 { *t } else { -t }))
        }
        let dc = b.simulate(&trial, json!({"op":"dc","select":["v:OUT"]}))?;
        let bias = number(&dc["metrics"]["v:OUT"])?;
        let mut met = bound("bias", bias, x.dc).is_ok();
        let mut result = json!({"mask":mask,"bias_v":bias});
        for (key, band) in [("pass_db", x.pass), ("stop_db", x.stop)] {
            if let Some([f, d]) = band {
                let r = b.simulate(&trial, ac(f))?;
                let loss = -20. * number(&r["waveform"][0][1])?.log10();
                met &= if key == "pass_db" {
                    loss <= d
                } else {
                    loss >= d
                };
                result[key] = json!(loss)
            }
        }
        if x.gain.is_some() || x.fc.is_some() {
            let r = b.simulate(&trial, ac(0.001))?;
            let g = number(&r["waveform"][0][3])?;
            met &= bound("gain", g, x.gain).is_ok();
            result["gain"] = json!(g);
            if let Some([lo, hi]) = x.fc {
                let low = number(&b.simulate(&trial, ac(lo))?["waveform"][0][1])?;
                let high = number(&b.simulate(&trial, ac(hi))?["waveform"][0][1])?;
                met &= low >= g.abs() / 2f64.sqrt() && high <= g.abs() / 2f64.sqrt();
                result["edge_magnitudes"] = json!([low, high])
            }
        }
        result["in_mask"] = json!(met);
        corners.push(result)
    }
    let misses = corners.iter().filter(|v| v["in_mask"] != true).count();
    m["corner_misses"] = json!(misses);
    if x.raw["tolerance"] == "corners" && misses > 0 {
        return Err(format!("E_TARGET tolerance {misses} corner misses"));
    }
    Ok(
        json!({"ir":root,"dc":dc,"ac":sweep,"anchors":anchors,"transient":tr,"corners":corners,"axes":varied,"scope":"nominal equivalent DC input power, small signal, independent signal R/C and divider R corners. Excludes dynamic IQ, aging, bias loss and process spread."}),
    )
}

pub fn field(
    x: &Intent,
    p: &Proposal,
    b: &mut Budget,
    s: &Snapshot,
    elec: &Value,
    m: &mut Value,
) -> Res<Value> {
    let mut cache = physics::Cache::default();
    let mut out = json!({});
    let mut backfilled = None;
    let mut run = |key: &str, mut q: Value| -> Res<Value> {
        b.check()?;
        if b.fields >= b.max_fields {
            return Err("E_BUDGET physics".into());
        }
        b.fields += 1;
        q["temp_c"] = json!(x.temp);
        q["plating_um"] = json!(20);
        let mut r = cache.request(Some(s), &q)?;
        r.as_object_mut().unwrap().remove("compute_us");
        if !matches!(r["status"].as_str(), Some("computed" | "pass")) {
            return Err(format!("E_PHYSICS {key} {}", r["status"]));
        }
        out[key] = json!({"request":q,"result":r});
        Ok(r)
    };
    let z = &p.notes;
    let has_load = z["loads"].as_array().is_some_and(|a| !a.is_empty());
    let mut watts = json!({});
    if x.kind != "mcu" {
        let mut link = z["trace"].clone();
        link["er"] = json!(4.2);
        if x.layers == 2 {
            link["assume_reference"] = json!("opposite")
        }
        link["bind"] = json!([{"branch":"Load","terminal":"p","pin":"J2.1"}]);
        let ann = run(
            "annotate",
            json!({"op":"annotate","circuit":true,"links":[link],"analysis":{"op":"dc","select":["i:Load"]}}),
        )?;
        backfilled = Some(ann["circuit"].clone());
        m["loaded_bias_v"] = json!(number(&ann["metrics"]["i:Load"])? * x.load);
        m["path_ohm"] = ann["extracted"]["OUT"]["r_dc_ohm"].clone();
        bound("copper DC", number(&m["loaded_bias_v"])?, x.dc)?;
        for (id, _) in z["parts"].as_object().unwrap() {
            let d = &elec["dc"]["metrics"];
            let diss = d[format!("w:{id}")]
                .as_f64()
                .or_else(|| d[format!("w:{id}/IQ")].as_f64())
                .unwrap_or(0.);
            if diss > 0. {
                watts[id] = json!(diss)
            }
        }
    } else {
        for ld in z["loads"].as_array().unwrap() {
            let key = ld["pin"].as_str().unwrap().split('.').next().unwrap();
            watts[key] = json!(watts[key].as_f64().unwrap_or(0.) + number(&ld["amps"])? * x.rail);
        }
    }
    let mut q = json!({"op":"thermal","ambient_c":x.temp,"h_w_m2k":10.,"watts":watts});
    if has_load {
        q["op"] = json!("coupled");
        q["rails"] = json!([{"source":z["source"][0],"return":z["source"][1],"volts":x.rail,"loads":z["loads"]}]);
    }
    if let Some(aux) = z.get("reference_rail") {
        q["rails"]
            .as_array_mut()
            .ok_or("E_MISSING reference feed")?
            .push(aux.clone());
    }
    if has_load || !watts.as_object().unwrap().is_empty() {
        let v = run("thermal", q)?;
        m["rise"] = v["metrics"]["rise_k"].clone();
        if has_load {
            m["drop"] = v["metrics"]["max_drop_v"].clone()
        }
    }
    if let Some(ir) = backfilled {
        let terminal = ir["parts"]
            .as_array()
            .and_then(|a| a.iter().find(|v| v["id"] == "Load"))
            .ok_or("E_MISSING extracted load")?["p"]
            .clone();
        let mut q = elec["ac"].clone();
        q = json!({"op":"ac","out":terminal,"start":0.001,"stop":q["waveform"][240][0],"points":241,"waveform":true});
        let scan = b.simulate(&ir, q)?;
        let gain = number(&scan["waveform"][0][3])?;
        bound("loaded gain", gain, x.gain)?;
        m["loaded_gain"] = json!(gain);
        m["loaded_fc_hz"] = scan["metrics"]["high_3db_hz"].clone();
        if x.fc.is_some() {
            bound("loaded cutoff", number(&m["loaded_fc_hz"])?, x.fc)?
        }
        out["loaded_ac"] = scan;
        for (k, pair) in [("pass", x.pass), ("stop", x.stop)] {
            if let Some([f, t]) = pair {
                let mut q = ac(f);
                q["out"] = terminal.clone();
                let v = b.simulate(&ir, q)?;
                let loss = -20. * number(&v["waveform"][0][1])?.log10();
                m[format!("loaded_{k}_db")] = json!(loss);
                bound(
                    k,
                    loss,
                    Some(if k == "pass" { [-300., t] } else { [t, 1000.] }),
                )?;
                out[k] = v;
            }
        }
    }
    out["scope"] = json!(
        "steady DC loss at specified operating point; external port loads, no die or firmware, idealized reference; no PI without a declared load"
    );
    Ok(out)
}
