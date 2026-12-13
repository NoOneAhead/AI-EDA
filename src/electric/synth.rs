//! Bounded discrete inverse design. Every returned candidate has a forward evaluation.
use super::*;
use std::f64::consts::TAU;
pub(crate) fn preferred(name: &str) -> Res<Vec<f64>> {
    let r: &[u16] = match name {
        "E6" => &[10, 15, 22, 33, 47, 68],
        "E48" | "E96" => {
            // IEC 60063, geometric progression rounded to three significant digits.
            let n = if name == "E48" { 48 } else { 96 };
            return Ok((0..n)
                .map(|i| (100. * 10f64.powf(i as f64 / n as f64)).round() / 10.)
                .collect());
        }
        "E12" => &[10, 12, 15, 18, 22, 27, 33, 39, 47, 56, 68, 82][..],
        "E24" => &[
            10, 11, 12, 13, 15, 16, 18, 20, 22, 24, 27, 30, 33, 36, 39, 43, 47, 51, 56, 62, 68, 75,
            82, 91,
        ][..],
        _ => return Err("E_UNSUPPORTED series".into()),
    };
    Ok(r.iter().map(|x| *x as f64).collect())
}
fn resistors(q: &Value) -> Res<Vec<f64>> {
    if let Some(a) = q.get("resistors") {
        return list(a, "Ohm");
    }
    let series = preferred(q["series"].as_str().unwrap_or("E12"))?;
    let lo = val(q, "min_r", "Ohm", 100.)?;
    let hi = val(q, "max_r", "Ohm", 1e6)?;
    let mut rs = vec![];
    for decade in -4..=10 {
        for r in &series {
            let x = *r * 10_f64.powi(decade);
            if (lo..=hi).contains(&x) {
                rs.push(x)
            }
        }
    }
    Ok(rs)
}
fn list(a: &Value, u: &str) -> Res<Vec<f64>> {
    let xs = a.as_array().ok_or("E_QUERY discrete choices")?;
    if xs.is_empty() || xs.len() > 512 {
        return Err("E_LIMIT choices 1..512".into());
    }
    xs.iter().map(|x| positive(num(x, u)?)).collect()
}
fn forward(parts: Value, q: Value, key: &str) -> Res<f64> {
    let c = Circuit::build(&json!({"parts":parts}))?;
    let (out, _) = analyze(&c, &q, &mut Solver::default(), None)?;
    if out["status"] != "pass" {
        return Err("E_RANGE forward constraint".into());
    }
    out["metrics"][key]
        .as_f64()
        .ok_or_else(|| format!("E_MISSING {key}"))
}
struct Choice {
    values: Value,
    actual: f64,
    margin: f64,
    power: f64,
    cost: f64,
    error: f64,
    mpns: Vec<String>,
}
impl Choice {
    fn objectives(&self) -> [f64; 4] {
        [self.error, self.cost, self.power, -self.margin]
    }
    fn dominates(&self, b: &Self) -> bool {
        let a = self.objectives();
        let b = b.objectives();
        a != b && a.iter().zip(&b).all(|(x, y)| x <= y)
    }
}
pub fn synth(q: &Value) -> Res<Value> {
    let goal = name(&q["goal"])?;
    let mut feasible = 0;
    let mut evaluated = 0;
    let mut front = Vec::<Choice>::new();
    let mut stock = vec![];
    if let Some(ids) = q.get("stock") {
        for m in ids.as_array().ok_or("E_QUERY stock MPNs")? {
            let mpn = name(m)?;
            let d = crate::catalog::load(mpn, false)?;
            let unit = match d.package.as_str() {
                "R0805" => "Ohm",
                "C0805" => "F",
                _ => continue,
            };
            stock.push((unit, num(&d.raw["parameters"]["value"], unit)?, mpn));
        }
    }
    let cost =
        |mpn: &str| -> Res<f64> { val(&q["cost"], mpn, "", if mpn.is_empty() { 1. } else { 0. }) };
    let price = |x: f64, u: &str| -> Res<(f64, String)> {
        let id = stock
            .iter()
            .find(|(k, v, _)| *k == u && (*v - x).abs() < 1e-10 * x)
            .map_or("", |s| s.2);
        Ok((cost(id)?, id.to_string()))
    };
    let mut submit = |c: Choice| {
        if c.margin < 0. || !c.actual.is_finite() || c.objectives().iter().any(|x| !x.is_finite()) {
            return;
        }
        feasible += 1;
        if !front.iter().any(|p| p.dominates(&c)) {
            front.retain(|p| !c.dominates(p));
            front.push(c)
        }
    };
    let rs = resistors(q)?;
    let unit;
    match goal {
        "divider" | "rc" => {
            let rc = goal == "rc";
            unit = if rc { "Hz" } else { "V" };
            let target = positive(num(&q["target"], unit)?)?;
            let tol = positive(val(q, "relative", "", 0.05)?)?;
            let vin = if rc {
                1.
            } else {
                positive(num(&q["vin"], "V")?)?
            };
            let limit = positive(val(q, "max_a", "A", 1e9)?)?;
            let second = if rc {
                list(&q["capacitors"], "F")?
            } else {
                rs.clone()
            };
            if rs.len() * second.len() > 65536 {
                return Err("E_LIMIT pair space".into());
            }
            for &r in &rs {
                for &x in &second {
                    evaluated += 1;
                    let (approx, i) = if rc {
                        (1. / (TAU * r * x), 0.)
                    } else {
                        (vin * x / (r + x), vin / (r + x))
                    };
                    let err = (approx / target - 1.).abs();
                    if err > tol || i > limit {
                        continue;
                    }
                    let (actual, values) = if rc {
                        let gain = forward(
                            json!([["V","V","p","0",0,{"ac":1}],["R","R","p","o",r],["C","C","o","0",x]]),
                            json!({"op":"ac","out":"o","in":"p","start":approx,"stop":approx,"points":1}),
                            "peak",
                        )?;
                        if (gain - 0.5_f64.sqrt()).abs() > 1e-9 {
                            return Err("E_NUMERIC cutoff".into());
                        }
                        (approx, json!({"R":r,"C":x}))
                    } else {
                        let v = forward(
                            json!([
                                ["V", "V", "p", "0", vin],
                                ["R1", "R", "p", "o", r],
                                ["R2", "R", "o", "0", x]
                            ]),
                            json!({}),
                            "v:o",
                        )?;
                        (v, json!({"R1":r,"R2":x}))
                    };
                    let (a, ma) = price(r, "Ohm")?;
                    let (b, mb) = price(x, if rc { "F" } else { "Ohm" })?;
                    submit(Choice {
                        actual,
                        values,
                        margin: (1. - err / tol).min(1. - i / limit),
                        power: vin * i,
                        cost: a + b,
                        error: err,
                        mpns: vec![ma, mb],
                    })
                }
            }
        }
        "i2c" => {
            unit = "s";
            let v = positive(num(&q["vin"], "V")?)?;
            let cap = positive(num(&q["bus_f"], "F")?)?;
            let rise = positive(num(&q["rise_max_s"], "s")?)?;
            let vol = num(&q["vol_v"], "V")?;
            let sink = positive(num(&q["iol_a"], "A")?)?;
            if vol < 0. || vol >= v {
                return Err("E_RANGE VOL".into());
            }
            for r in rs {
                evaluated += 1;
                let t = (0.7_f64 / 0.3).ln() * r * cap;
                let i = forward(
                    json!([
                        ["V", "V", "p", "0", v],
                        ["R", "R", "p", "q", r],
                        ["L", "V", "q", "0", vol]
                    ]),
                    json!({}),
                    "i:R",
                )?;
                let (cost, m) = price(r, "Ohm")?;
                submit(Choice {
                    actual: t,
                    values: json!({"R":r}),
                    margin: (1. - t / rise).min(1. - i / sink),
                    power: (v - vol) * i,
                    cost,
                    error: t / rise,
                    mpns: vec![m],
                })
            }
        }
        "ldo" => {
            unit = "W";
            let lo = positive(num(&q["vin_min"], "V")?)?;
            let hi = positive(num(&q["vin_max"], "V")?)?;
            let load = positive(num(&q["load"], "A")?)?;
            let budget = positive(num(&q["max_w"], "W")?)?;
            let target = positive(num(&q["target"], "V")?)?;
            if lo > hi {
                return Err("E_RANGE input".into());
            }
            for item in q["candidates"].as_array().ok_or("E_QUERY candidates")? {
                evaluated += 1;
                let id = name(item)?;
                let device = crate::catalog::load(id, false)?;
                let (a, b) = device.range_mv.ok_or("E_MODEL supply range")?;
                let m = board::model(id)?.ok_or("E_MODEL regulator")?;
                let mut d = m["branches"][0].clone();
                if d["type"] != "ldo" {
                    return Err("E_MODEL expected LDO".into());
                }
                let v = num(&d["value"], "V")?;
                let drop = num(&d["dropout"], "V")?;
                if v != target
                    || lo < a as f64 / 1000.
                    || hi > b as f64 / 1000.
                    || lo < v + drop
                    || load > num(&d["rated_a"], "A")?
                {
                    continue;
                }
                d["p"] = json!("o");
                d["n"] = json!("0");
                d["cp"] = json!("p");
                d["id"] = json!("U");
                let mut power = 0_f64;
                for vin in [lo, hi] {
                    power = power.max(forward(
                        json!([["V", "V", "p", "0", vin], d, ["L", "load", "o", "0", load]]),
                        json!({}),
                        "w:U",
                    )?)
                }
                submit(Choice {
                    actual: power,
                    values: json!({"mpn":id}),
                    margin: (1. - power / budget).min((lo - v - drop) / lo),
                    power,
                    cost: cost(id)?,
                    error: 0.,
                    mpns: vec![id.into()],
                })
            }
        }
        _ => return Err("E_QUERY goal divider|rc|i2c|ldo".into()),
    }
    let order = match q["prefer"].as_str().unwrap_or("error") {
        "cost" => 1,
        "margin" => 3,
        "power" => 2,
        "error" => 0,
        _ => return Err("E_QUERY prefer".into()),
    };
    front.sort_by(|a, b| {
        a.objectives()[order]
            .total_cmp(&b.objectives()[order])
            .then_with(|| a.error.total_cmp(&b.error))
            .then_with(|| a.cost.total_cmp(&b.cost))
            .then_with(|| a.power.total_cmp(&b.power))
    });
    let rows=front.iter().take(count(q,"limit",3,100)?).map(|p|json!({"set":p.values,"actual":p.actual,"normalized_margin":p.margin,"power_w":p.power,"cost":p.cost,"error":p.error,"mpn":p.mpns})).collect::<Vec<_>>();
    Ok(
        json!({"status":if rows.is_empty(){"fail"}else{"pass"},"goal":goal,"unit":unit,"evaluated":evaluated,"feasible":feasible,"pareto_count":front.len(),"candidates":rows,"scope":"nominal forward verification, cost in user units, stock defaults 0 vs 1, RC idle DC"}),
    )
}
