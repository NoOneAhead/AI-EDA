//! Rebuild the electrical contract from the portable source on every
//! review, including branch edits. Never replay geometry during this check.
use super::*;

fn same(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Object(x), Value::Object(y)) => {
            x.len() == y.len() && x.iter().all(|(k, v)| y.get(k).is_some_and(|t| same(v, t)))
        }
        (Value::Array(x), Value::Array(y)) => {
            x.len() == y.len() && x.iter().zip(y).all(|(v, t)| same(v, t))
        }
        (Value::Number(x), Value::Number(y)) if x.is_f64() && y.is_f64() => x
            .as_f64()
            .zip(y.as_f64())
            .is_some_and(|(x, y)| (x - y).abs() <= 1e-13 * x.abs().max(y.abs()).max(1.)),
        _ => a == b,
    }
}

pub(in crate::hdi) fn verify(d: &Value) -> Res<()> {
    let q = &d["source"];
    require(
        q["op"] == "mixed_capture"
            && q["digital"]["op"] == "mcu_brief"
            && q["analog"]["op"] == "analog_capture"
            && q["analog"]["channels"] == 2
            && q["analog"]["stage"] == "netlist"
            && q["analog"]["adc_choice"] == "auto"
            && q["analog"]["layers"] == 4
            && q["digital"]["board"]["layers"] == 4
            && q["analog"]["size_um"] == q["size_um"]
            && q["digital"]["ambient_c"] == q["analog"]["ambient_c"]
            && d["production"] == false
            && d["qualified"] == false
            && d["measured"] == false,
        "invalid mixed source or evidence scope",
    )?;
    let old = crate::design::mcu_brief::module(&q["digital"])?;
    require(old["ok"] == true, "missing mixed controller")?;
    for (x, y) in [
        ("supply_v", "supply_v"),
        ("rail_v", "logic_v"),
        ("input_tolerance", "input_tolerance"),
    ] {
        require(
            (number(&old["intent"], x)? - number(&q["analog"], y)?).abs() <= 1e-9,
            "mixed supply mismatch",
        )?;
    }
    let option = old["options"]
        .as_array()
        .and_then(|list| {
            list.iter()
                .find(|v| v["unit"] == d["port"]["unit"] && v["config"] == d["port"]["config"])
        })
        .ok_or("E_MUX unknown port")?;
    let (c, mut expected) = compile(q, &old, option, &library()?)?;
    screen(&mut expected, &c, &old)?;
    for key in [
        "port",
        "schematic",
        "adc",
        "analog",
        "pin_map",
        "spi_screen",
        "mixed_cases",
        "electrical",
        "holds",
    ] {
        if !same(&d[key], &expected[key]) {
            return Err(format!("E_MIXED inconsistent {key}"));
        }
    }
    if d["ok"] == true {
        let mut links = c.bypass;
        let extra = compose::analog_links(&expected["request"], &links)?;
        require(!extra.is_empty(), "missing analogue bypasses")?;
        links.extend(extra);
        require(
            expected["spi_screen"]["ok"] == true
                && expected["electrical"]["nominal_screen"] == true
                && d["bypass"] == json!(links),
            "mixed screen or missing bypass",
        )?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn replay_preserves_keys_types_and_currents() {
        let a = json!({"samples":[1,3.3,0.0002],"optional":null});
        assert!(same(
            &a,
            &json!({"samples":[1,3.3000000000000003,0.0002],"optional":null})
        ));
        for b in [
            json!({"samples":[1,3.3,0.0002],"other":null}),
            json!({"samples":[1,3.3,0.000201],"optional":null}),
            json!({"samples":[1.0,3.3,0.0002],"optional":null}),
        ] {
            assert!(!same(&a, &b));
        }
    }
}
