//! Device records remain separate from the application-dependent transition energies.
use super::*;
fn load(id: &str) -> V {
    if id.is_empty()
        || id.len() > 80
        || !id
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"-_".contains(&c))
    {
        return Err(invalid("mpn"));
    }
    let dir = crate::catalog::root()?.join("power/models24");
    let src = std::fs::read_to_string(dir.join(format!("{id}.json")))
        .map_err(|_| "E_MISSING power model")?;
    if std::fs::read_to_string(dir.join(format!("{id}.sha256")))
        .unwrap_or_default()
        .trim()
        != hash(&src)
    {
        return Err("E_DIGEST power model".into());
    }
    let v: Value = serde_json::from_str(&src).map_err(|_| invalid("model"))?;
    if v["mpn"] != id || v["format"] != 1 {
        return Err(invalid("model identity"));
    }
    for k in [
        "source",
        "revision",
        "method",
        "pages",
        "scope",
        "technology",
    ] {
        string(&v, k)?;
    }
    Ok(v)
}
fn term(q: &Value, k: &str) -> Res<f64> {
    let v = num(q, k)?;
    if v < 0. {
        return Err(invalid(k));
    }
    Ok(v)
}
fn calculate(q: &Value, t: f64) -> V {
    let m = load(string(q, "mpn")?)?;
    if m["kind"] != "nmos" {
        return Err(invalid("silicon MOSFET"));
    }
    let (v, g, f) = (pos(q, "bus_v")?, pos(q, "gate_v")?, pos(q, "hz")?);
    if v >= pos(&m, "max_v")? || g >= pos(&m, "max_gate_v")? {
        return Err("E_RATING absolute stress".into());
    }
    let mut curve = m["rdson"].clone();
    if !curve.is_object() {
        return Err(invalid("rdson table"));
    }
    curve["x"] = json!([t, g]);
    curve["op"] = json!("curve");
    let r = pos(&energy::run(&curve)?["metrics"], "value")?;
    let mut duty = 0.;
    let mut i2 = 0.;
    let mut on = 0;
    let mut off = 0;
    let states = list(q, "period", 4096)?;
    let mut prev = states.last().ok_or("E_PERIOD empty")?[1]
        .as_bool()
        .ok_or("E_STATE")?;
    for s in states {
        let (dt, en, i): (f64, bool, f64) =
            Deserialize::deserialize(s).map_err(|_| invalid("period fraction,gate,current"))?;
        if dt <= 0. || dt > 1. || i.abs() > pos(&m, "max_a")? {
            return Err(invalid("state duration or current rating"));
        }
        if en {
            i2 += dt * i * i
        }
        if en && !prev {
            on += 1
        }
        if !en && prev {
            off += 1
        }
        duty += dt;
        prev = en;
    }
    if (duty - 1.).abs() > 1e-9 {
        return Err(invalid("period fractions"));
    }
    let mut terms = json!({"conduction":i2*r});
    let mut unknown = vec![];
    let basis = string(q, "basis")?;
    let e = &q["events"];
    if !e.is_object()
        || e.as_object().unwrap().keys().any(|k| {
            !matches!(
                k.as_str(),
                "on_j"
                    | "off_j"
                    | "eoss_j"
                    | "qrr_c"
                    | "rise_s"
                    | "fall_s"
                    | "amps"
                    | "dead_s"
                    | "diode_v"
                    | "leak_a"
                    | "gate_c"
                    | "mode"
                    | "test"
                    | "recovery_owner"
            )
        })
    {
        return Err(invalid("events"));
    }
    let hz = f * f64::from(on);
    if on > 0 {
        match string(e, "mode")? {
            "inclusive" => {
                for k in [
                    "eoss_j", "qrr_c", "rise_s", "fall_s", "amps", "dead_s", "diode_v",
                ] {
                    if e.get(k).is_some() {
                        return Err("E_DUPLICATE inclusive event".into());
                    }
                }
                for k in ["gate_v", "bus_v", "edge_a", "rg_ohm", "temp_c"] {
                    if num(&e["test"], k)? != if k == "temp_c" { t } else { num(q, k)? } {
                        return Err(invalid("event test mismatch"));
                    }
                }
                terms["turn_on"] = json!(hz * term(e, "on_j")?);
                terms["turn_off"] = json!(hz * term(e, "off_j")?);
            }
            "exclusive" => {
                if e.get("on_j").is_some() || e.get("off_j").is_some() {
                    return Err("E_DUPLICATE event".into());
                }
                for (k, key) in [("rise_s", "turn_on"), ("fall_s", "turn_off")] {
                    if e.get(k).is_some() {
                        terms[key] = json!(hz * v * term(e, "amps")? * term(e, k)? * 0.5)
                    } else {
                        unknown.push(k)
                    }
                }
                for (k, key, weight) in [("eoss_j", "output", 1.), ("qrr_c", "recovery", v)] {
                    if e.get(k).is_some() {
                        terms[key] = json!(hz * weight * term(e, k)?)
                    } else {
                        unknown.push(k)
                    }
                }
                if e.get("dead_s").is_some() {
                    let dt = term(e, "dead_s")?;
                    if dt * hz >= 1. {
                        return Err(invalid("dead time"));
                    }
                    terms["dead"] = json!(hz * dt * term(e, "diode_v")? * term(e, "amps")?);
                } else {
                    unknown.push("dead_s")
                }
            }
            _ => return Err(invalid("event mode")),
        }
        if e.get("gate_c").is_some() {
            terms["driver"] = json!(hz * g * term(e, "gate_c")?)
        } else {
            unknown.push("gate_c")
        }
    }
    if e.get("leak_a").is_some() {
        let fraction = states
            .iter()
            .filter(|s| s[1] == false)
            .map(|s| s[0].as_f64().unwrap())
            .sum::<f64>();
        terms["leak"] = json!(fraction * v * term(e, "leak_a")?);
    } else {
        unknown.push("leak_a")
    }
    let total = terms
        .as_object()
        .unwrap()
        .values()
        .map(|v| v.as_f64().ok_or("E_POWER overflow"))
        .sum::<Result<f64, _>>()?;
    let driver = terms["driver"].as_f64().unwrap_or_default();
    Ok(
        json!({"mpn":m["mpn"],"level":2,"basis":basis,"turns":[on,off],"rms_a":i2.sqrt(),"rdson_ohm":r,"terms_w":terms,"driver_w":driver,"local_w":total-driver,"subtotal_w":total,"missing":unknown,"junction_c":null,"qualified":false,"origin":m["source"],"scope":"piecewise constant current, table condition projected to given current, explicit edge assumptions only, no driver dynamics or SOA qualification"}),
    )
}
pub(super) fn query(q: &Value) -> V {
    if q["op"] == "power_model" {
        return load(string(q, "mpn")?);
    }
    calculate(q, num(q, "temp_c")?)
}
pub(super) fn bind(job: &mut Value) -> Res<()> {
    let mut seen = BTreeSet::new();
    let mut loads = BTreeMap::<String, f64>::new();
    for (site, x) in job["switching"].as_object().ok_or("E_SWITCH devices")? {
        let a = calculate(x, num(job, "ambient_c")?)?;
        if x["events"].get("qrr_c").is_some()
            && !seen.insert(string(&x["events"], "recovery_owner")?.to_string())
        {
            return Err("E_DUPLICATE recovery event".into());
        }
        if job["watts"].get(site).is_some() || job["devices"].get(site).is_some() {
            return Err(invalid("duplicate switch"));
        }
        if term(&a, "driver_w")? > 0. {
            *loads.entry(string(x, "driver")?.to_owned()).or_default() += num(&a, "driver_w")?;
        }
    }
    for (k, w) in loads {
        if job["watts"].get(&k).is_some() || job["switching"].get(&k).is_some() {
            return Err(invalid("duplicate gate driver"));
        }
        job["watts"][k] = json!(w)
    }
    Ok(())
}
pub(in crate::physics) fn local(q: &Value, t: f64) -> V {
    calculate(q, t)
}
