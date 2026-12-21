//! Rebuild the electrical contract from the portable source on every
//! review, including branch edits. Never replay geometry during this check.
use super::*;

pub(super) fn same(a: &Value, b: &Value) -> bool {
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
    let structured = q.get("composition").is_some();
    if structured {
        require(
            same(q, &brief::modules::rebuild(q)?),
            "module lock, graph or constraints changed",
        )?;
    }
    if let Some(common) = q.get("common") {
        let board = d.get("solution").unwrap_or(d);
        carrier::project::check_rules(common, q, &board["board"])?;
        let m = &q["material"];
        let expected_stock = if structured {
            brief::modules::material(q)?
        } else {
            assembly::stock::stock(parse(&m["laminate"]["entry"])?)?
        };
        require(
            same(m, &expected_stock)
                && q.get("copper_um")
                    .is_none_or(|layers| *layers == m["laminate"]["copper_um"])
                && board["board"]["through_um"] == m["drill_design"]["through_um"]
                && board["board"]["copper"] == m["laminate"]["copper_um"]
                && board["board"]["dielectric"] == m["laminate"]["dielectric_um"],
            "module process mismatch",
        )?;
    }
    require(
        q["op"] == "mixed_capture"
            && (structured || (q["digital"]["op"] == "mcu_brief" && q["analog"]["channels"] == 2))
            && q["analog"]["op"] == "analog_capture"
            && q["analog"]["stage"] == "netlist"
            && (q["analog"]["adc_choice"] == "auto"
                || structured && d["adc"].is_string() && q["analog"]["adc_choice"] == d["adc"])
            && (q["analog"]["layers"] == 4 || (structured && q["layers"] == 2))
            && q["digital"]["board"]["layers"] == q["analog"]["layers"]
            && q["analog"]["size_um"] == q["size_um"]
            && q["digital"]["ambient_c"] == q["analog"]["ambient_c"]
            && d["production"] == false
            && d["qualified"] == false
            && d["measured"] == false,
        "invalid mixed source or evidence scope",
    )?;
    let old = controller(q)?;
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
    if q.get("common").is_some() {
        // Placement and DFT may set poses and probe names only. Re-derive
        // all other geometry, pad maps, limits and material from the intent.
        let mut deck = compose::source(&expected["request"])?;
        let actual: Deck = parse(&d.get("solution").unwrap_or(d)["board"])?;
        for (part, placed) in deck.parts.iter_mut().zip(&actual.parts) {
            part.at = placed.at;
            part.rot = placed.rot;
        }
        deck.probes = actual.probes.clone();
        require(
            same(&json!(deck), &json!(actual)),
            "mixed deck or geometry constraints changed",
        )?;
    }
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
        "required_access",
        "package_revisions",
        "selection",
        "adc_mpn",
        "laminate",
        "drill_design",
        "stock_provenance",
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
