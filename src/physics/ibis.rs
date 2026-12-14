//! Selected IBIS component/pin/model only. Tables retain their native reference axes.
use super::*;
fn number(v: &str) -> Res<f64> {
    for suffix in ["ohm", "Ohm", "F", "H", "A", "V", "s", ""] {
        if let Some(x) = v.strip_suffix(suffix)
            && let Ok(y) = crate::electric::ir::num(&json!(x), "")
        {
            return Ok(y);
        }
    }
    Err(invalid("IBIS quantity/corner"))
}
fn words(s: &str) -> Vec<&str> {
    s.split(|c: char| c == '=' || c.is_ascii_whitespace())
        .filter(|x| !x.is_empty())
        .collect()
}
pub(super) fn run(q: &Value) -> V {
    let raw = string(q, "text")?;
    let component = string(q, "component")?;
    let pin = string(q, "pin")?;
    let model = string(q, "model")?;
    let col = match string(q, "corner")? {
        "typ" => 0,
        "min" => 1,
        "max" => 2,
        _ => return Err(invalid("corner")),
    };
    let mut blocks: Vec<(String, &str, Vec<&str>)> = vec![];
    let mut unsupported = BTreeSet::new();
    for row in raw.lines() {
        let s = row.split('|').next().unwrap().trim();
        if s.is_empty() {
            continue;
        }
        if let Some(t) = s.strip_prefix('[') {
            let (k, v) = t.split_once(']').ok_or("E_IBIS header")?;
            let k = k.to_ascii_lowercase();
            if k == "comment char" && !v.trim().is_empty() {
                return Err("E_UNSUPPORTED comment delimiter".into());
            }
            blocks.push((k, v.trim(), vec![]))
        } else {
            blocks
                .last_mut()
                .ok_or("E_IBIS unexpected preamble")?
                .2
                .push(s)
        }
    }
    if blocks.first().is_none_or(|b| b.0 != "ibis ver")
        || blocks.last().is_none_or(|b| b.0 != "end")
    {
        return Err("E_IBIS file bounds".into());
    }
    let mut active = false;
    let mut chosen = false;
    let mut found = false;
    let mut binding = None;
    let mut selector = BTreeSet::new();
    let mut pkg = json!({});
    let mut pin_rlc = Value::Null;
    let mut metrics = json!({});
    let mut tables = vec![];
    let mut kind = String::new();
    let mut counts = BTreeMap::new();
    let field =
        |v: &[&str], i: usize| -> Res<f64> { number(v.get(i).ok_or("E_IBIS missing corner")?) };
    for (k, arg, lines) in &blocks {
        let id = arg.split_whitespace().next().unwrap_or_default();
        let w = words(arg);
        match k.as_str() {
            "component" => {
                active = id == component;
                chosen = false;
                if active && std::mem::replace(&mut found, true) {
                    return Err(invalid("duplicate component"));
                }
            }
            "pin" if active => {
                for row in lines {
                    let v = words(row);
                    if v.first() == Some(&pin) {
                        if binding.replace(*v.get(2).ok_or("E_IBIS pin")?).is_some() {
                            return Err(invalid("duplicate pin"));
                        }
                        if v.len() >= 6 && v[3..6].iter().all(|x| *x != "NA") {
                            pin_rlc = json!([field(&v, 3)?, field(&v, 4)?, field(&v, 5)?])
                        }
                    }
                }
            }
            "package" if active => {
                for row in lines {
                    let v = words(row);
                    if !v.is_empty() {
                        pkg[v[0]] = json!(field(&v, col + 1)?)
                    }
                }
            }
            "model selector" => {
                active = false;
                chosen = false;
                if Some(id) == binding {
                    for line in lines {
                        if let Some(m) = line.split_whitespace().next() {
                            selector.insert(m);
                        }
                    }
                }
            }
            "model" => {
                active = false;
                chosen = id == model;
                if !chosen {
                    continue;
                }
                if !kind.is_empty() {
                    return Err(invalid("duplicate model"));
                }
                for row in lines {
                    let a = words(row);
                    if a.len() < 2 {
                        return Err(invalid("model field"));
                    }
                    match a[0].to_ascii_lowercase().as_str() {
                        "model_type" => kind = a[1].to_ascii_lowercase(),
                        "c_comp" => metrics["c_comp_f"] = json!(field(&a, col + 1)?),
                        "vinl" | "vinh" => metrics[a[0]] = json!(field(&a, 1)?),
                        _ => {
                            unsupported.insert(a[0]);
                        }
                    }
                }
            }
            "voltage range" if chosen => metrics["reference_v"] = json!(field(&w, col)?),
            "temperature range" if chosen => metrics["temperature_c"] = json!(field(&w, col)?),
            "ramp" if chosen => {
                for row in lines {
                    let v = words(row);
                    if v[0].eq_ignore_ascii_case("r_load") {
                        metrics["r_load_ohm"] = json!(field(&v, 1)?);
                        continue;
                    }
                    let (a, b) = v
                        .get(col + 1)
                        .and_then(|s| s.split_once('/'))
                        .ok_or("E_IBIS ramp")?;
                    metrics[v[0]] = json!(number(a)? / positive(number(b)?, "ramp time")?)
                }
            }
            "pullup" | "pulldown" | "gnd clamp" | "power clamp" | "rising waveform"
            | "falling waveform"
                if chosen =>
            {
                let mut data = vec![];
                let mut fixture = json!({});
                let wave = k.ends_with("waveform");
                for row in lines {
                    let v = words(row);
                    if wave && row.contains('=') {
                        fixture[v[0]] = json!(field(&v, 1)?);
                        continue;
                    }
                    data.push([field(&v, 0)?, field(&v, col + 1)?]);
                }
                if data.len() < 2 {
                    return Err(invalid("IBIS short table"));
                }
                if data[0][0] > data[1][0] && !wave {
                    data.reverse()
                }
                if data.windows(2).any(|a| a[0][0] >= a[1][0]) {
                    return Err(invalid("IBIS axis"));
                }
                if !wave && q.get("bias_v").is_some() {
                    let x = num(q, "bias_v")?;
                    if let Some(u) = data.windows(2).find(|v| v[0][0] <= x && x <= v[1][0]) {
                        metrics[format!("{k}_a")] = json!(
                            u[0][1] + (x - u[0][0]) * (u[1][1] - u[0][1]) / (u[1][0] - u[0][0])
                        )
                    } else {
                        unsupported.insert("bias outside table");
                    }
                }
                *counts.entry(k).or_insert(0) += data.len();
                if q["detail"] == true {
                    tables.push(json!({"name":k,"fixture":fixture,"xy":data}))
                }
            }
            "end" | "manufacturer" => (),
            _ if chosen || active => {
                unsupported.insert(k.as_str());
            }
            _ => (),
        }
    }
    if binding != Some(model) && !selector.contains(model) {
        return Err("E_IBIS pin/model selector".into());
    }
    if !matches!(kind.as_str(), "input" | "output" | "i/o") {
        return Err("E_UNSUPPORTED model type".into());
    }
    if num(&metrics, "c_comp_f")? < 0. {
        return Err(invalid("C_comp"));
    }
    if kind != "input"
        && (!counts.contains_key(&"pulldown".to_string())
            || !counts.contains_key(&"pullup".to_string()))
    {
        unsupported.insert("incomplete driver IV");
    }
    Ok(
        json!({"level":1,"source":hash(raw),"component":component,"pin":pin,"model":model,"model_type":kind,"selector":binding,"corner":q["corner"],"package":pkg,"pin_rlc":pin_rlc,"metrics":metrics,"points":counts,"tables":tables,"unsupported":unsupported,"scope":"Partial binding, selected corner, table-axis interpolation only. No arbitrary syntax, clamp extrapolation, waveform de-embedding or switching transistor simulation."}),
    )
}
