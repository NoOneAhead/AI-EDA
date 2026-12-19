//! Bind the same numbered pads used by ERC and CAM to electrical branches.
use super::*;
use crate::{catalog, erc::Role, model::Board};
use std::collections::BTreeSet;
pub fn model(mpn: &str) -> Res<Option<Value>> {
    let mut projection = None;
    let mut p = catalog::root()?
        .join("electrical")
        .join(format!("{mpn}.json"));
    if !p.try_exists().map_err(|e| e.to_string())? {
        if catalog::root()?.join(format!("{mpn}.json")).is_file()
            || catalog::root()?
                .join("system/devices")
                .join(format!("{mpn}.json"))
                .is_file()
        {
            return Ok(None);
        }
        let opt = catalog::root()?
            .join("options/electrical")
            .join(format!("{mpn}.json"));
        p = if opt.is_file() {
            opt
        } else if catalog::root()?
            .join("options/devices")
            .join(format!("{mpn}.json"))
            .is_file()
        {
            // Optional catalog entries also permit pin-only devices. Never
            // inherit a different projection's electrical parameters.
            return Ok(None);
        } else {
            if let Some(s) = crate::components::projection(mpn, "electrical")? {
                projection = Some(s);
                p
            } else if crate::components::projection(mpn, "devices")?.is_some() {
                return Ok(None);
            } else {
                crate::knowledge::projection(mpn, "electrical")?
            }
        };
    }
    let projected = projection.is_some();
    let src = match projection {
        Some(s) => s,
        None => std::fs::read_to_string(&p).map_err(|e| e.to_string())?,
    };
    let digest = hash(&src);
    if src.len() > 131072
        || !projected
            && std::fs::read_to_string(p.with_extension("sha256"))
                .unwrap_or_default()
                .trim()
                != digest
    {
        return Err(format!("E_DIGEST electrical {mpn}"));
    }
    let mut m: Value = serde_json::from_str(&src).map_err(|e| format!("E_MODEL {e}"))?;
    if m["mpn"] != mpn
        || m["format"] != 1
        || m["level"].as_u64().is_none_or(|n| n > 4)
        || m["sources"].as_array().is_none_or(Vec::is_empty)
    {
        return Err(format!("E_MODEL identity/level/source {mpn}"));
    }
    for k in ["revision", "validation", "scope"] {
        name(&m[k])?;
    }
    m["sha256"] = json!(digest);
    Ok(Some(m))
}
/// Project validated model terminals into either board or hierarchy nets.
pub(crate) fn branches<'a>(
    id: &str,
    mpn: &str,
    model: &Value,
    pin: impl Fn(&str) -> Res<&'a str>,
) -> Res<Vec<Value>> {
    let branches = model["branches"]
        .as_array()
        .ok_or("E_MODEL missing branches")?;
    let mut parts = Vec::new();
    for v in branches {
        let mut d = v.clone();
        for key in ["p", "n", "cp", "cn"] {
            if let Some(label) = d[key].as_str() {
                d[key] = if let Some(local) = label.strip_prefix('@') {
                    json!(format!("@{id}/{}", crate::lang::ident(local)?))
                } else {
                    json!(pin(label)?)
                }
            }
        }
        d["id"] = json!(
            d["suffix"]
                .as_str()
                .map_or_else(|| id.to_owned(), |x| format!("{id}/{x}"))
        );
        d["mpn"] = json!(mpn);
        parts.push(d);
    }
    Ok(parts)
}

pub fn bind(b: &Board, code: &str, q: &Value) -> Res<Value> {
    let e = &b.electrical;
    let mut ground = BTreeSet::new();
    let mut pins = json!({});
    let mut domains = json!({});
    let mut models = json!({});
    let mut parts = vec![];
    let mut missing = vec![];
    let mut loads = vec![];
    for (mpn, dev) in &e.models {
        let m = model(mpn)?;
        models[mpn] = json!({"device":dev.digest,"supply_mv":dev.range_mv,"electrical":m})
    }
    for p in &b.pads {
        let role = e.roles.get(&p.id).copied().unwrap_or(Role::Passive);
        pins[&p.id] = json!([p.net, role.name(), e.labels.get(&p.id)]);
        if role == Role::Ground {
            ground.insert(&p.net);
        }
        if let Role::Source(mv) = role {
            domains[&p.net] = json!({"pin":p.id,"v":mv as f64/1000.})
        }
    }
    let mut annotations = json!({});
    for line in code
        .lines()
        .filter_map(|l| l.trim_start().strip_prefix("#@"))
    {
        let a: Value =
            serde_json::from_str(line).map_err(|e| format!("E_MODEL annotation: {e}"))?;
        for (k, v) in a.as_object().ok_or("E_MODEL annotation object")? {
            annotations[k] = v.clone()
        }
    }
    let reference = q
        .get("ground")
        .or_else(|| annotations.get("ground"))
        .map(name)
        .transpose()?;
    let g = match (ground.len(), reference) {
        (0, Some(net)) if b.nets.contains_key(net) => net,
        (1, v) if v.is_none() || v == ground.first().map(|n| n.as_str()) => {
            ground.first().unwrap().as_str()
        }
        _ => return Err("E_GROUND provide one consistent ground or declare a Ground pin".into()),
    };
    let mut leds = vec![];
    for p in &b.parts {
        let id = &p.id;
        let pin =
            |label: &str| -> Res<&str> { Ok(&b.pad(&e.resolve(&format!("{id}.{label}")))?.net) };
        let mpn = e.devices.get(id).map_or("", String::as_str);
        let m = &models[mpn]["electrical"];
        if matches!(p.kind.as_str(), "R0805" | "C0805") {
            let t = &p.kind[..1];
            let mut d =
                json!({"id":id,"type":t,"value":p.value,"p":pin("1")?,"n":pin("2")?,"mpn":mpn});
            if let Some(map) = m["parameters"].as_object() {
                for (k, v) in map {
                    d[k] = v.clone()
                }
            }
            parts.push(d);
        } else if m["branches"].is_array() {
            parts.extend(branches(id, mpn, m, pin)?);
        } else if m.get("led").is_some() {
            leds.push(json!([
                id,
                pin(name(&m["led"][0])?)?,
                pin(name(&m["led"][1])?)?
            ]));
            missing.push(format!("{id} LED operating curve"))
        } else if p.kind != "TP"
            && !p.kind.starts_with("HDR")
            && !e
                .models
                .get(mpn)
                .is_some_and(|d| d.raw["parameters"]["type"] == "connector")
        {
            missing.push(format!("{id} {mpn} behavior"))
        }
        if let Some(d) = e.models.get(mpn)
            && let Some(range) = d.range_mv
        {
            for (label, role) in &d.pins {
                if *role == Role::PowerIn {
                    loads.push(json!([id, pin(label)?, range, label]))
                }
            }
        }
    }
    for (net, d) in domains.as_object_mut().unwrap() {
        if let Some(reg) = parts.iter().find(|v| v["type"] == "ldo" && v["p"] == *net) {
            d["regulator"] = reg["id"].clone();
            d["input"] = reg["cp"].clone()
        } else {
            let source = name(&d["pin"])?;
            let owner = source.split('.').next().unwrap();
            if let Some(mpn) = e.devices.get(owner)
                && e.models[mpn].raw["parameters"]["type"] != "connector"
            {
                missing.push(format!("unmodeled source {owner}"));
                continue;
            }
            parts.push(json!({"id":format!("supply/{net}"),"p":net,"n":g,"type":"V","value":d["v"],"supply":true}))
        }
    }
    // Operating envelopes belong to every source feeding those pins, including
    // edited sources. Intersect the ranges of all consumers on the same domain.
    for d in &mut parts {
        if !matches!(d["type"].as_str(), Some("V" | "ldo")) {
            continue;
        }
        for load in &loads {
            if d["p"] != load[1] {
                continue;
            }
            let lo = num(&load[2][0], "")? / 1000.;
            let hi = num(&load[2][1], "")? / 1000.;
            d["min_v"] = json!(val(d, "min_v", "V", lo)?.max(lo));
            d["max_v"] = json!(val(d, "max_v", "V", hi)?.min(hi));
        }
    }
    for src in [&annotations, q] {
        if let Some(a) = src.get("extra") {
            parts.extend(a.as_array().ok_or("E_MODEL extra array")?.iter().cloned())
        }
    }
    let mut root = json!({"ground":g,"parts":parts,"pins":pins,"devices":e.devices,"models":models,"domains":domains,"loads":loads,"leds":leds,"missing":missing,"assumptions":annotations,"erc":e.report(b,None),"design":hash(code)});
    root["parts"] = json!(expanded(&root)?);
    root["features"] = features(&root)?;
    Ok(root)
}
fn features(root: &Value) -> Res<Value> {
    let mut f = vec![];
    let g = &root["ground"];
    let parts = root["parts"].as_array().unwrap();
    let rail = |n: &Value| root["domains"].get(n.as_str().unwrap_or("")).is_some();
    for (net, d) in root["domains"].as_object().unwrap() {
        f.push(json!([
            if d.get("regulator").is_some() {
                "regulator_output"
            } else {
                "supply_input"
            },
            net,
            d["pin"]
        ]))
    }
    for p in parts {
        let (a, b) = (&p["p"], &p["n"]);
        if p["type"] == "C" && (rail(a) && b == g || rail(b) && a == g) {
            f.push(json!([
                "decoupling",
                if rail(a) { a } else { b },
                p["id"],
                num(&p["value"], "F")?
            ]))
        }
        if p["type"] != "R" {
            continue;
        }
        let r = num(&p["value"], "Ohm")?;
        for (x, y) in [(a, b), (b, a)] {
            if y == g || rail(y) {
                continue;
            }
            if rail(x) || x == g {
                f.push(json!([
                    if rail(x) { "pull_up" } else { "pull_down" },
                    y,
                    p["id"],
                    r,
                    x
                ]))
            }
            for d in parts {
                if d["id"] == p["id"] {
                    continue;
                }
                let other = if d["p"] == *y {
                    &d["n"]
                } else if d["n"] == *y {
                    &d["p"]
                } else {
                    continue;
                };
                if d["type"] == "C" && other == g {
                    let tag = if root["pins"]
                        .as_object()
                        .unwrap()
                        .values()
                        .any(|v| v[0] == *y && matches!(v[2].as_str(), Some("RESET" | "NRST")))
                    {
                        "reset"
                    } else {
                        "rc"
                    };
                    f.push(json!([
                        tag,
                        y,
                        p["id"],
                        r * num(&d["value"], "F")?,
                        x,
                        d["id"]
                    ]))
                } else if d["type"] == "R" && other == g && rail(x) {
                    let r2 = num(&d["value"], "Ohm")?;
                    f.push(json!(["divider", y, p["id"], r2 / (r + r2), x, d["id"]]))
                }
            }
            for led in root["leds"].as_array().unwrap() {
                if led[1] == *y {
                    f.push(json!(["led_series", y, p["id"], r, x, led[0], led[2]]))
                }
            }
        }
    }
    for (id, v) in root["pins"].as_object().unwrap() {
        if v[1] == "open_drain" {
            f.push(json!(["open_drain", v[0], id]))
        }
    }
    Ok(json!(f))
}
pub fn scope(root: &mut Value, q: &Value) -> Res<()> {
    let Some(s) = q.get("scope") else {
        return Ok(());
    };
    let mut keep = BTreeSet::new();
    if let Some(ids) = s.get("ids") {
        for id in ids.as_array().ok_or("E_QUERY ids")? {
            keep.insert(name(id)?.to_string());
        }
    }
    let mut nets = BTreeSet::new();
    if let Some(n) = s.get("net").or_else(|| s.get("domain")) {
        nets.insert(name(n)?.to_string());
    }
    let parts = expanded(root)?;
    for _ in 0..count(s, "depth", 1, 32)? {
        let mut next = nets.clone();
        for p in &parts {
            let terminals = ["p", "n", "cp", "cn"]
                .into_iter()
                .filter_map(|k| p[k].as_str())
                .filter(|&n| n != root["ground"].as_str().unwrap_or("0"))
                .collect::<Vec<_>>();
            if terminals.iter().any(|n| nets.contains(*n)) {
                keep.insert(name(&p["id"])?.to_string());
                next.extend(terminals.into_iter().map(String::from))
            }
        }
        nets = next
    }
    let mut cut = vec![];
    let mut selected = vec![];
    for p in parts {
        if keep.remove(name(&p["id"])?) {
            selected.push(p)
        } else {
            cut.push(p["id"].clone())
        }
    }
    if selected.is_empty() || !keep.is_empty() {
        return Err("E_QUERY unknown or empty scope".into());
    }
    if let Some(boundary) = s.get("boundary") {
        selected.extend(
            boundary
                .as_array()
                .ok_or("E_QUERY boundary")?
                .iter()
                .cloned(),
        )
    }
    root["parts"] = Value::Array(selected);
    root["excluded"] = json!(cut);
    Ok(())
}

pub fn review(root: &Value, q: &Value) -> Res<Value> {
    let a = &q["conditions"];
    let mut checks = vec![];
    let mut unknown = vec![];
    let mut summary = json!({});
    let mut rails = BTreeMap::new();
    for (net, d) in root["domains"].as_object().unwrap() {
        let v = val(&a["supply"], net, "V", num(&d["v"], "V")?)?;
        rails.insert(net.as_str(), v);
        summary[net] = json!({"v":v});
        if v <= 0. {
            checks.push(check(net, v, Some(0.001), None, "polarity"))
        }
    }
    let mut total = BTreeMap::<String, f64>::new();
    for x in root["loads"].as_array().unwrap() {
        let n = name(&x[1])?;
        if let Some(&v) = rails.get(n) {
            checks.push(check(
                &format!("supply_v:{}.{}", name(&x[0])?, name(&x[3])?),
                v,
                Some(num(&x[2][0], "")? / 1000.),
                Some(num(&x[2][1], "")? / 1000.),
                "device supply_mv",
            ))
        } else {
            unknown.push(format!("supply {n}"))
        }
    }
    for f in root["features"].as_array().unwrap() {
        let tag = name(&f[0])?;
        let net = name(&f[1])?;
        let id = name(&f[2])?;
        match tag {
            "decoupling" => {
                let z = &mut summary[net]["nominal_f"];
                *z = json!(z.as_f64().unwrap_or(0.) + num(&f[3], "F")?)
            }
            "reset" | "rc" => {
                let tau = num(&f[3], "s")?;
                summary[net]["tau_s"] = json!(tau);
                if tag == "reset" {
                    if let Some(v) = a.get("reset_fraction") {
                        let ratio = num(v, "")?;
                        if !(0.0..1.0).contains(&ratio) {
                            return Err("E_RANGE reset_fraction".into());
                        }
                        let t = -tau * (1. - ratio).ln();
                        summary[net]["release_s"] = json!(t);
                        if let Some(hi) = a.get("reset_max_s") {
                            checks.push(check(
                                &format!("release_s:{net}"),
                                t,
                                None,
                                Some(num(hi, "s")?),
                                "external RC only",
                            ))
                        }
                    } else {
                        unknown.push(format!("reset threshold {net}"))
                    }
                }
            }
            "pull_down" => summary[net]["down_ohm"] = f[3].clone(),
            "pull_up" => {
                let pulls = root["features"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .filter(|v| v[0] == "pull_up" && v[1] == net)
                    .collect::<Vec<_>>();
                if pulls[0][2] != f[2] {
                    continue;
                }
                if pulls.iter().any(|v| v[4] != f[4]) {
                    unknown.push(format!("mixed pull-up domains {net}"));
                    continue;
                }
                let mut conductance = 0.;
                for pull in pulls {
                    conductance += 1. / positive(num(&pull[3], "Ohm")?)?
                }
                let r = 1. / conductance;
                summary[net]["up_ohm"] = json!(r);
                if root["features"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .any(|v| v[0] == "open_drain" && v[1] == net)
                {
                    if let (Some(cap), Some(limit)) = (a.get("bus_f"), a.get("rise_max_s")) {
                        let t = 0.8473 * r * positive(num(cap, "F")?)?;
                        summary[net]["rise_s"] = json!(t);
                        checks.push(check(
                            &format!("rise_s:{net}"),
                            t,
                            None,
                            Some(num(limit, "s")?),
                            "SLVA689 30-70% equivalent pull-up",
                        ));
                        if let Some(&v) = rails.get(name(&f[4])?) {
                            summary[net]["sink_a_at_0v"] = json!(v / r);
                            if let (Some(vol), Some(i)) = (a.get("vol_v"), a.get("iol_a")) {
                                checks.push(check(
                                    &format!("sink_a:{net}"),
                                    (v - num(vol, "V")?) / r,
                                    Some(0.),
                                    Some(num(i, "A")?),
                                    "declared VOL and sink capability",
                                ))
                            }
                        }
                    } else {
                        unknown.push(format!("bus capacitance/rise limit {net}"))
                    }
                }
            }
            "divider" => {
                if let Some(v) = rails.get(name(&f[4])?) {
                    summary[net]["unloaded_v"] = json!(v * num(&f[3], "")?)
                }
            }
            "led_series" => {
                let rail = name(&f[4])?;
                if let (Some(v), Some(vf)) = (rails.get(rail), a.get("led_vf")) {
                    let cathode = if f[6] == root["ground"] {
                        0.
                    } else if let Some(low) = a.get("led_low_v") {
                        num(low, "V")?
                    } else {
                        unknown.push(format!("LED return {net}"));
                        continue;
                    };
                    let r = positive(num(&f[3], "Ohm")?)?;
                    let i = ((v - num(vf, "V")? - cathode) / r).max(0.);
                    summary[net] = json!({"led_a":i,"series_w":i*i*r,"assumed_vf":vf});
                    *total.entry(rail.into()).or_default() += i;
                    if let Some(hi) = a.get("led_max_a") {
                        checks.push(check(
                            &format!("led_a:{id}"),
                            i,
                            None,
                            Some(num(hi, "A")?),
                            "assumed fixed Vf",
                        ))
                    }
                } else {
                    unknown.push(format!("LED {id} forward voltage"))
                }
            }
            _ => (),
        }
    }
    for d in root["parts"].as_array().unwrap() {
        let p = name(&d["p"])?;
        let n = name(&d["n"])?;
        if let Some(r) = d.get("rated_v")
            && let Some(v) = rails.get(p)
            && n == root["ground"]
        {
            checks.push(check(
                &format!("voltage_v:{}", name(&d["id"])?),
                v.abs(),
                None,
                Some(num(r, "V")?),
                "declared rating",
            ))
        }
        if d["type"] == "ldo" {
            let input = name(&d["cp"])?;
            let Some(&vin) = rails.get(input) else {
                unknown.push(format!("input {input}"));
                continue;
            };
            let v = num(&d["value"], "V")?;
            let head = vin - v - num(&d["dropout"], "V")?;
            summary[p]["headroom_v"] = json!(head);
            checks.push(check(
                &format!("headroom_v:{p}"),
                head,
                Some(0.),
                None,
                "datasheet screening dropout",
            ));
            if let Some(amps) = a["loads"].get(p) {
                let i = num(amps, "A")? + total.get(p).copied().unwrap_or(0.);
                let loss = (vin - v) * i + vin * num(&d["iq"], "A")?;
                summary[p]["load_a"] = json!(i);
                summary[p]["loss_w"] = json!(loss);
                checks.push(check(
                    &format!("load_a:{p}"),
                    i,
                    Some(0.),
                    Some(num(&d["rated_a"], "A")?),
                    "assumed loads + modeled LED",
                ));
                if let Some(t) = a.get("power_max_w") {
                    checks.push(check(
                        &format!("loss_w:{p}"),
                        loss,
                        Some(0.),
                        Some(num(t, "W")?),
                        "project budget, no junction model",
                    ))
                }
            } else {
                unknown.push(format!("aggregate load {p}"))
            }
        }
    }
    if let Some(ports) = a.get("logic") {
        for (port, x) in ports.as_object().ok_or("E_QUERY logic")? {
            for (output, input, high) in [("voh", "vih", true), ("vol", "vil", false)] {
                let d =
                    (num(&x[output], "V")? - num(&x[input], "V")?) * if high { 1. } else { -1. };
                checks.push(check(
                    &format!("{output}_margin_v:{port}"),
                    d,
                    Some(0.),
                    None,
                    "declared external logic levels",
                ))
            }
        }
    } else {
        unknown.push("external logic levels".to_owned())
    }
    for v in root["missing"].as_array().unwrap() {
        unknown.push(name(v)?.to_owned())
    }
    unknown
        .push("effective capacitance, thermal and external loads beyond declared scenario".into());
    let failures = checks
        .iter()
        .filter(|v| v["status"] == "fail")
        .collect::<Vec<_>>();
    let status = if !failures.is_empty() || root["erc"]["status"] == "fail" {
        "fail"
    } else {
        "unknown"
    };
    let mut out = json!({"status":status,"topology":root["erc"]["status"],"metrics":summary,"computed":checks.len(),"failures":failures,"uncovered":unknown,"levels":"L0 pin roles, L1 ratings, L2 nominal screening"});
    if q["detail"] == true {
        out["checks"] = json!(checks);
        out["features"] = root["features"].clone();
        out["conditions"] = a.clone();
        out["erc"] = root["erc"].clone()
    }
    Ok(out)
}
