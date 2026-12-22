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

// Identify a mismatched constraint without returning the whole board.
fn difference(a: &Value, b: &Value) -> String {
    match (a, b) {
        (Value::Object(x), Value::Object(y)) => {
            for k in x.keys().chain(y.keys()) {
                if !x.contains_key(k) || !y.contains_key(k) || !same(&a[k], &b[k]) {
                    return format!("/{k}{}", difference(&a[k], &b[k]));
                }
            }
        }
        (Value::Array(x), Value::Array(y)) => {
            for i in 0..x.len().max(y.len()) {
                if x.get(i).is_none() || y.get(i).is_none() || !same(&a[i], &b[i]) {
                    return format!("/{i}{}", difference(&a[i], &b[i]));
                }
            }
        }
        _ => {}
    }
    if a.is_number() && b.is_number() {
        format!(" expected {a} found {b}")
    } else {
        String::new()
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
        let (expected, observed) = (json!(deck), json!(actual));
        if !same(&expected, &observed) {
            return Err(format!(
                "mixed deck or geometry constraints changed at /board{}",
                difference(&expected, &observed)
            ));
        }
    }
    if q["composition"].get("swd").is_some() && d.get("mux").is_some() {
        require(same(&d["mux"], &expected["mux"]), "inconsistent SWD mux")?;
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
    fn swd_port_has_its_own_version_and_keeps_the_reset_circuit() {
        let mut req: Value = serde_json::from_str(include_str!(
            "../../../../examples/composition/request.json"
        ))
        .unwrap();
        let b = &mut req["brief"];
        b["stage"] = json!("compile");
        let netlist = |b: &Value| -> V {
            let spec = &brief::run(b, None)?["spec"];
            let old = controller(spec)?;
            let option = &old["options"][0];
            Ok(compile(spec, &old, option, &library()?)?.1)
        };
        b["instances"][0]["requires"] = json!("^1.0.0");
        let legacy = netlist(b).unwrap();
        assert!(legacy["port"].get("swd").is_none());
        b["instances"][0]["requires"] = json!("=2.0.0");
        let new = netlist(b).unwrap();
        let swd = &new["port"]["swd"];
        assert_eq!(swd["pins"], json!(["VTREF", "GND", "SWDIO", "SWCLK"]));
        assert_eq!(
            swd["nets"],
            json!(["VCC", "GND", "DEBUG_SWDIO", "DEBUG_SWCLK"])
        );
        assert_eq!(swd["reference"], "sense_only");
        assert_eq!(swd["nrst_probe_requested"], false);
        assert_eq!(swd["cable_verified"], false);
        assert_eq!(swd["pitch_um"], 2540);
        let id = swd["id"].as_str().unwrap();
        let mut before = legacy["schematic"].clone();
        let cut = json!(format!("{id}.5"));
        let spare = json!(format!("{id}.6"));
        assert!(before["nets"]["NRST"].as_array().unwrap().contains(&cut));
        assert!(before["nc"].as_array().unwrap().contains(&spare));
        before["nets"]["NRST"]
            .as_array_mut()
            .unwrap()
            .retain(|p| p != &cut);
        before["nc"].as_array_mut().unwrap().retain(|p| p != &spare);
        before["bom"][id] = swd["mpn"].clone();
        assert_eq!(new["schematic"], before);
        let part = new["request"]["board"]["parts"]
            .as_array()
            .unwrap()
            .iter()
            .find(|p| p["id"] == id)
            .unwrap();
        let sites = part["package"]["sites"].as_array().unwrap();
        assert_eq!(sites.len(), 4);
        for (s, x) in sites.iter().zip([-3810, -1270, 1270, 3810]) {
            assert_eq!(s[3], json!([x, 0]));
            assert_eq!(
                part["package"]["lands"][s[0].as_str().unwrap()]["pth_um"][1],
                1020
            );
        }
        b["instances"]
            .as_array_mut()
            .unwrap()
            .push(json!({"id":"rst","module":"probe","requires":"=1.0.0","bind":{"P":"NRST"}}));
        let observed = netlist(b).unwrap();
        assert_eq!(observed["required_access"], json!(["NRST"]));
        assert_eq!(observed["port"]["swd"]["nrst_probe_requested"], true);
        assert_eq!(observed["schematic"], before);
        b["layout"] = json!({"banks":[{"side":"east","signals":["DEBUG_SWDIO"]}],"connectors":{"DEBUG_SWDIO":"B6B-XH-A(LF)(SN)"}});
        assert!(netlist(b).is_err());
    }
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
