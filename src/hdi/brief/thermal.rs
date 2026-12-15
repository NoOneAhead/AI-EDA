//! Bound each exploratory branch to the original assumptions and test access.
//! Never give an unreviewed derivative its parent's status or CAM.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Options {
    adc_choice: Option<String>,
    buck_efficiency: Option<f64>,
    spread: Option<Growth>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Growth {
    budget: usize,
    via_limit: usize,
    radius_um: i32,
    outer_um: Option<i32>,
    refine_um: Option<i32>,
}

pub(super) fn compile(op: &str, options: &Value, spec: &mut Value) -> Res<()> {
    let p: Options = parse(options)?;
    let bus = op == "can485_design";
    require(
        (bus || op == "analog_capture")
            && (p.adc_choice.is_some() || p.buck_efficiency.is_some() || p.spread.is_some()),
        "thermal portfolio requires ADC, efficiency or copper search",
    )?;
    if let Some(mpn) = p.adc_choice {
        require(
            !bus && !mpn.is_empty(),
            "ADC alternative requires acquisition",
        )?;
        spec["adc_choice"] = json!(mpn);
    }
    if let Some(x) = p.buck_efficiency {
        require(
            bus && (0.5..=0.99).contains(&x) && p.spread.is_none(),
            "converter sensitivity needs efficiency in [0.5,0.99] and unmodified sense branches",
        )?;
        spec["buck_efficiency"] = json!(x);
        spec["local_pickup"] = json!(true);
    }
    if let Some(g) = p.spread {
        require(
            (1..=100000).contains(&g.budget)
                && g.via_limit <= 128
                && (500..=6000).contains(&g.radius_um)
                && (bus || g.outer_um.is_none())
                && g.refine_um.is_none_or(|x| (100..=2000).contains(&x)),
            "thermal budget, pitch or stack",
        )?;
    }
    Ok(())
}

pub(super) fn explore(p: &Value, design: &Value, review: &Value, detail: bool) -> V {
    let access = &review["candidate"];
    require(access["ok"] == true, "no complete DFT candidate")?;
    let growth: Growth = parse(p)?;
    let mut q = json!({"op":"heat_spread","board":access["board"],"routes":access["routes"],
        "radius_um":growth.radius_um,"via_limit":growth.via_limit,"budget":growth.budget,"detail":true});
    if let Some(h) = growth.outer_um {
        q["outer_um"] = json!(h);
    }
    let mut cases: Vec<Value> = if let Some(conditions) = design.get("recommended_conditions") {
        let field = &design["field"];
        let voltage = field["nominal_logic_v"]
            .as_f64()
            .ok_or("E_HEAT logic rail")?;
        q["plane_case"] = json!({"request":field["request"],"max_rise_c":conditions["max_rise_c"],
            "max_pair_mv":voltage * 1000. * conditions["max_drop_fraction"].as_f64().ok_or("E_HEAT drop limit")?});
        vec![conditions.clone()]
    } else {
        design["physical"]["cases"]
            .as_array()
            .ok_or("E_HEAT conditions")?
            .iter()
            .map(|x| x["conditions"].clone())
            .collect()
    };
    if let Some(h) = growth.refine_um {
        let n = cases.len();
        for i in 0..n {
            let mut extra = cases[i].clone();
            require(
                extra["pitch_um"].as_i64().is_some_and(|k| k > i64::from(h)),
                "finer secondary pitch required",
            )?;
            extra["pitch_um"] = json!(h);
            cases.push(extra);
        }
    }
    q["conditions"] = Value::Array(cases);
    let s = spread::run(&q)?;
    let check = dft::run(
        &json!({"op":"power_access","board":s["board"],"routes":s["routes"]}),
        None,
    )?;
    let mut result = json!({"ok":s["ok"]==true && check["ok"]==true,
        "mode":s["selected"],"changed":s["changed"],"candidate":s["candidate_key"],
        "routes":s["candidate_routes"],"max_rise_k":s["max_rise_k"],
        "min_drop_margin_mv":s["min_drop_margin_mv"],"peak_ratio":[s["before_peak_fraction"],s["after_peak_fraction"]],
        "added_vias":s["added_vias"],"expanded":s["expanded"],"access":check["status"],
        "qualified":false,"adopted":false,"scope":"Conditional copper candidate. Original verdict retained. Recheck process, full circuit, SI and mesh."});
    if detail {
        result["design"] = s;
        result["access_review"] = check;
        result["conditions"] = q["conditions"].take();
        result["plane_case"] = q["plane_case"].take();
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_unsafe_option_combinations() {
        for v in [
            json!({}),
            json!({"buck_efficiency":1.}),
            json!({"adc_choice":"auto"}),
            json!({"spread":{"budget":0,"via_limit":2,"radius_um":800}}),
            json!({"buck_efficiency":0.8,"spread":{"budget":5,"via_limit":2,"radius_um":800}}),
            json!({"buck_efficiency":0.8,"ignore_dft":true}),
        ] {
            assert!(compile("can485_design", &v, &mut json!({})).is_err());
        }
        let mut spec = json!({});
        compile("can485_design", &json!({"buck_efficiency":0.85}), &mut spec).unwrap();
        assert_eq!(spec, json!({"buck_efficiency":0.85,"local_pickup":true}));
    }
}
