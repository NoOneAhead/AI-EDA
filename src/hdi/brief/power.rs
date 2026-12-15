//! Compile a variable set of buck outputs; never infer a missing rating.
use super::*;
use units::{count, measure, normalize, pct, range};
fn limits(s: &str) -> Res<[f64; 2]> {
    fn fraction(s: &str) -> Res<f64> {
        let v = s
            .strip_suffix('%')
            .ok_or("E_UNIT load %")?
            .parse::<f64>()
            .map_err(|_| "E_UNIT load %")?;
        if !(0.0..=100.).contains(&v) {
            return Err("E_RANGE load fraction".into());
        }
        Ok(v / 100.)
    }
    let (l, h) = s.split_once("至").ok_or("E_MISSING low and high load")?;
    let span = [fraction(l)?, fraction(h)?];
    if span[0] >= span[1] {
        return Err(format!("E_CONFLICT load {s}"));
    }
    Ok(span)
}
fn outputs(s: &str) -> V {
    let mut rows = vec![];
    for branch in s.split(['和', '与', '、']) {
        let pos = branch.find('V').ok_or("E_UNIT voltage V")?;
        let (v, a) = branch.split_at(pos + 1);
        let volts = measure(v, "V", 1.)?;
        let amps = measure(a, "A", 1.)?;
        if volts == 0. || amps == 0. {
            return Err("E_RANGE positive output values required".into());
        }
        rows.push(json!({"voltage_v":volts,"rated_a":amps}));
    }
    Ok(json!(rows))
}
fn parse(s: &str) -> Res<Vec<(&'static str, Value)>> {
    if let Some(t) = s.strip_suffix("输入").or_else(|| s.strip_prefix("输入")) {
        return Ok(vec![("vin_v", json!(range(t, "V")?))]);
    }
    if let Some((n, topology)) = s.split_once('路')
        && matches!(
            topology,
            "各自独立的降压开关稳压输出" | "独立降压输出" | "独立同步降压输出"
        )
    {
        return Ok(vec![("branches", count(n)?)]);
    }
    if let Some((interval, error)) = s.split_once("负载稳态偏差≤") {
        return Ok(vec![
            ("load_fraction", json!(limits(interval)?)),
            ("accuracy", json!(pct(error)?)),
        ]);
    }
    if let Some((bw, bound)) = s
        .split_once("带宽测算纹波峰峰值≤")
        .or_else(|| s.split_once("带宽纹波峰峰值≤"))
    {
        return Ok(vec![
            ("bandwidth_hz", json!(measure(bw, "Hz", 1.)?)),
            ("ripple_pp_v", json!(measure(bound, "V", 1.)?)),
        ]);
    }
    if let Some((qual, p)) = s.split_once("效率≥") {
        let n = match qual {
            "额定双路同时输出" => 2,
            "额定单路输出" => 1,
            "额定满载" | "全部满载" => 0,
            _ => return Err("E_MISSING full load condition".into()),
        };
        return Ok(vec![
            ("full_load", json!(n)),
            ("min_efficiency", json!(pct(p)?)),
        ]);
    }
    if s.ends_with('A') {
        return Ok(vec![("outputs", outputs(s)?)]);
    }
    Err(format!("E_UNSUPPORTED supply clause {s}"))
}

pub(super) fn compile(r: &Brief, p: &Value) -> Res<(Value, Value, Value)> {
    if r.layers != 4 {
        return Err("E_UNSUPPORTED buck process needs four layers".into());
    }
    if r.core_ma.is_some()
        || r.baud.is_some()
        || r.can_ma.is_some()
        || r.rs485_ma.is_some()
        || r.portfolio.is_some()
    {
        return Err("E_CONFLICT buck options".into());
    }
    let mut facts = json!({});
    let mut source = json!({});
    for (index, raw) in r.text.split(['。', '，', '；', ';', ',', '\n']).enumerate() {
        let s = normalize(raw)?;
        if s.is_empty() {
            continue;
        }
        for (k, v) in parse(&s).map_err(|e| format!("{e} at clause {}", index + 1))? {
            if let Some(old) = facts.get(k)
                && *old != v
            {
                return Err(format!(
                    "E_CONFLICT {k} at clauses {} and {}",
                    source[k],
                    index + 1
                ));
            }
            facts[k] = v;
            if source[k].is_null() {
                source[k] = json!([])
            }
            source[k].as_array_mut().unwrap().push(json!(index + 1))
        }
    }
    let keys = "vin_v outputs load_fraction accuracy bandwidth_hz ripple_pp_v min_efficiency";
    fields(&facts, keys, "branches full_load")?;
    let n = facts["outputs"].as_array().unwrap().len();
    if facts["branches"] != n || (facts["full_load"] != 0 && facts["full_load"] != n) {
        return Err(format!(
            "E_CONFLICT {} rated outputs vs {} branches and {} loaded",
            n, facts["branches"], facts["full_load"]
        ));
    }
    let mut policy = p["buck"].clone();
    policy["ambient_c"] = p["ambient_c"].clone();
    let mut spec = policy.clone();
    spec["op"] = json!("buck_layout");
    spec["size_mm"] = json!(r.size_mm);
    for k in keys.split_ascii_whitespace() {
        spec[k] = facts[k].clone()
    }
    Ok((spec, json!({"facts":facts,"clauses":source}), policy))
}

#[test]
fn rating_count_and_units_are_binding() {
    let mut q = json!({"op":"hardware_brief","layers":4,"size_mm":[65,43],
        "text":"输入10V至14V，一路独立降压输出，5000mV900mA。5%~100%负载稳态偏差<=2.8%，20000kHz带宽纹波峰峰值<=0.04V。额定单路输出效率>=82%。"});
    let (spec, _, _) = super::compile(&super::parse::<Brief>(&q).unwrap()).unwrap();
    assert_eq!(spec["outputs"][0]["rated_a"], 0.9);
    assert_eq!(spec["ripple_pp_v"], 0.04);
    let t = q["text"].as_str().unwrap().to_owned();
    for m in [
        t.replace('一', "两"),
        t.replace("900mA", "900"),
        t.replace("单路", "双路同时"),
        t.replace("5%~100%", "100%~5%"),
        format!("{t}绝缘耐压500V"),
    ] {
        q["text"] = json!(m);
        assert!(super::compile(&super::parse::<Brief>(&q).unwrap()).is_err())
    }
}
