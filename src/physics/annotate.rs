//! Insert the actual signal port graph into a copy of the board Electrical IR.
use super::*;
pub(super) fn run(s: &Snapshot, q: &Value, m: &ir::Material, lines: &mut line::Lines) -> V {
    let d = &s.d;
    let b = &d.board;
    let mut ir = crate::electric::cli(&s.code, &json!({"op":"ir"}))?["ir"].take();
    if ir["missing"].as_array().is_none_or(|v| !v.is_empty()) || ir["erc"]["status"] != "pass" {
        return Err("E_MISSING complete board electrical model".into());
    }
    ir["temp_c"] = json!(m.temp);
    let g = string(&ir, "ground")?.to_string();
    let mut parts = ir["parts"].take().as_array().unwrap().clone();
    let mut report = json!({});
    let mut nets = BTreeSet::new();
    if q.get("links").is_some() {
        for (i, v) in list(q, "links", 32)?.iter().enumerate() {
            let net = string(v, "net")?;
            if !nets.insert(net) || net == g {
                return Err(invalid("one link per non-ground net"));
            }
            let mut request = v.clone();
            request["op"] = json!("extract");
            request["circuit"] = json!(true);
            request["plating_um"] = q["plating_um"].clone();
            let field = signal::run(d, &request, m, lines)?;
            let start = field["circuit"]["ports"][0]
                .as_str()
                .ok_or("E_MODEL line origin")?
                .to_owned();
            let map = |id: &str| {
                if id == "0" {
                    g.clone()
                } else if id == start {
                    net.to_string()
                } else {
                    format!("@{i}/{id}")
                }
            };
            for bind in list(v, "bind", 128)? {
                let name = string(bind, "branch")?;
                let pad = ir::port(b, string(bind, "pin")?)?;
                let terminal = string(bind, "terminal")?;
                if pad.net != net || !matches!(terminal, "p" | "n" | "cp" | "cn") {
                    return Err(invalid("endpoint"));
                }
                let branch = parts
                    .iter_mut()
                    .find(|p| p["id"] == name)
                    .ok_or_else(|| invalid(name))?;
                if branch[terminal] != net {
                    return Err(invalid("original branch endpoint"));
                }
                let Pt(x, y) = pad.entry(b.rules.grid);
                let label = format!("n{x}_{y}_1");
                let exists = field["circuit"]["parts"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .any(|p| p[2] == label || p[3] == label);
                if !exists {
                    return Err(invalid("terminal on unsplit edge"));
                }
                branch[terminal] = json!(map(&label))
            }
            for p in field["circuit"]["parts"].as_array().unwrap() {
                if q["resistive"] == true && p[1] == "C" {
                    continue;
                }
                let mut part = p.clone();
                part[0] = json!(format!("@{i}/{}", p[0].as_str().unwrap()));
                part[2] = json!(map(p[2].as_str().unwrap()));
                part[3] = json!(map(p[3].as_str().unwrap()));
                if q["resistive"] == true && p[1] == "L" {
                    part[1] = json!("V");
                    part[4] = json!(0.)
                }
                parts.push(part)
            }
            report[net] = field["metrics"].clone()
        }
    }
    if let Some(values) = q.get("gbw_hz") {
        for (id, f) in values.as_object().ok_or("E_QUERY gbw_hz by amp branch")? {
            let gbw = positive(f.as_f64().unwrap_or(0.), "gain bandwidth")?;
            let a = parts
                .iter_mut()
                .find(|v| v["id"] == *id && v["type"] == "amp")
                .ok_or_else(|| invalid(id))?;
            let gain = pos(a, "value")?;
            let p = a["p"].take();
            let n = a["n"].clone();
            let src = format!("@{id}/src");
            let pole = format!("@{id}/pole");
            a["p"] = json!(src);
            let mut follower = json!({"id":format!("@{id}/buffer"),"type":"E","p":p,"n":n,"cp":pole,"cn":n,"value":1});
            for k in ["min_v", "max_v"] {
                if a.get(k).is_some() {
                    follower[k] = a.as_object_mut().unwrap().remove(k).unwrap()
                }
            }
            parts.push(json!([format!("@{id}/r"), "R", src, pole, 1000]));
            parts.push(json!([
                format!("@{id}/c"),
                "C",
                pole,
                n,
                gain / (2. * PI * gbw * 1000.)
            ]));
            parts.push(follower);
        }
    }
    ir["parts"] = Value::Array(parts);
    let mut result = crate::electric::run(&ir, &q["analysis"])?;
    result["level"] = json!(2);
    result["scope"] = json!(
        "explicit pin bindings only, other terminals remain ideal at origin. Optional single dominant pole, no slew, saturation or temperature-dependent die model."
    );
    result["extracted"] = report;
    if q["circuit"] == true {
        result["circuit"] = ir
    }
    Ok(result)
}
