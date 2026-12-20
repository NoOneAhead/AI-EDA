//! Bind exposed rail loads separately from signal terminations. Voltages,
//! quiescent currents, dropout and current ratings come from sealed models.
use super::*;

pub(super) type Loads = BTreeMap<String, f64>;

pub(super) fn fixture(raw: &Value) -> Res<(Option<Transfer>, Loads)> {
    let mut fields = raw.clone();
    let mut loads = Loads::new();
    if let Some(data) = fields
        .as_object_mut()
        .and_then(|m| m.remove("rail_load_ma"))
    {
        loads = parse(&data).map_err(|e| format!("E_MODULE_MODEL rail_load_ma {e}"))?;
        valid(
            !loads.is_empty() && loads.values().all(|v| v.is_finite() && *v >= 0.),
            "rail_load_ma requires nonnegative currents in mA",
        )?;
        if fields.as_object().is_some_and(|row| row.is_empty()) {
            return Ok((None, loads));
        }
    }
    // Normalize the original single-output declaration before validation.
    // Both spellings use exactly one circuit and one set of fixture loads.
    if let Some(row) = fields.as_object_mut()
        && let Some(output) = row.remove("output")
    {
        valid(
            !row.contains_key("outputs"),
            "use output or outputs, not both",
        )?;
        let net = output
            .as_str()
            .ok_or("E_MODULE_MODEL output must name a signal")?;
        let mut target = json!({});
        for key in ["load_ohm", "dc_v", "ac"] {
            if let Some(value) = row.remove(key) {
                target[key] = value;
            }
        }
        row.insert("outputs".into(), json!({(net):target}));
    }
    let stimulus: Transfer = parse(&fields).map_err(|e| format!("E_MODULE_MODEL fixture {e}"))?;
    valid(
        fields.get("drives").is_none() || !stimulus.drives.is_empty(),
        "drives requires at least one additional connector signal",
    )?;
    validate(&stimulus)?;
    Ok((Some(stimulus), loads))
}

pub(super) fn drive(parts: &mut Vec<Value>, ports: &Set<&str>, loads: &Loads) -> Res<()> {
    for (net, ma) in loads {
        if !ports.contains(net.as_str())
            || !parts.iter().any(|p| p["type"] == "ldo" && p["p"] == *net)
        {
            return Err(format!(
                "E_MODULE_MODEL net={net} rail_load_ma requires a regulated connector output"
            ));
        }
        parts.push(
            json!({"id":format!("@load/{net}"),"type":"load","p":net,"n":"GND","value":ma / 1000.}),
        );
    }
    Ok(())
}

// Only accept fixed, local force/sense sources whose feed, setpoint and
// rating match the pin map and independently sealed electrical model.
pub(super) fn regulator(
    id: &str,
    stages: &[Value],
    outputs: &[(&str, u32)],
    inputs: &[&str],
) -> Res<()> {
    if let ([p], [(net, mv)], [feed]) = (stages, outputs, inputs)
        && p["type"] == "ldo"
        && p["p"] == *net
        && p["cp"] == *feed
        && p["n"] == "GND"
        && p["value"].as_f64() == Some(f64::from(*mv) / 1000.)
        && p["rated_a"].as_f64().is_some_and(|v| v > 0.)
        && p["id"] == id
    {
        return Ok(());
    }
    Err(format!(
        "E_MODULE_MODEL terminal={id} incompatible regulator model or rail assignment"
    ))
}

// LDO input current follows its load. An ideal amplifier sourcing from
// a downstream rail therefore also draws from each upstream series element.
pub(super) fn account(parts: &mut [Value], sourced: Map<&str, Vec<String>>) -> Res<()> {
    let mut upstream = Map::new();
    for part in parts.iter().filter(|p| p["type"] == "ldo") {
        upstream.insert(text(part, "p")?, text(part, "cp")?);
    }
    let mut current = Map::<String, Vec<String>>::new();
    for (mut rail, amps) in sourced {
        let mut path = Set::new();
        while let Some(&input) = upstream.get(rail) {
            valid(path.insert(rail), "cyclic amplifier supply")?;
            current
                .entry(rail.to_owned())
                .or_default()
                .extend_from_slice(&amps);
            rail = input;
        }
    }
    for p in parts.iter_mut().filter(|p| p["type"] == "ldo") {
        p["amp_loads"] = json!(current.remove(text(p, "p")?).unwrap_or_default());
    }
    Ok(())
}

pub(super) fn measures(m: &Value) -> Res<Vec<String>> {
    let mut keys = Vec::new();
    for part in m["parts"].as_array().ok_or("E_MODULE_MODEL components")? {
        if part["type"] == "ldo" {
            let id = text(part, "id")?;
            keys.extend(
                ["headroom_v", "amp_draw_a", "demand_a", "loss_w"].map(|k| format!("{k}:{id}")),
            );
        }
    }
    Ok(keys)
}

pub(super) fn report(m: &Value, loads: &Loads, dc: &Value) -> V {
    let mut rails = json!({});
    for part in m["parts"].as_array().ok_or("E_MODULE_MODEL components")? {
        if part["type"] != "ldo" {
            continue;
        }
        let id = text(part, "id")?;
        let net = text(part, "p")?;
        let read = |k: &str| number(&dc["metrics"], &format!("{k}:{id}"));
        let current = read("demand_a")?;
        rails[net] = json!({"id":id,"input":part["cp"],"output_v":part["value"],
            "external_ma":loads.get(net).copied().unwrap_or(0.),
            "amp_draw_ma":display(read("amp_draw_a")?*1000.)?,"modeled_ma":display(current*1000.)?,"limit_ma":display(number(part,"rated_a")?*1000.)?,
            "headroom_mv":display(read("headroom_v")?*1000.)?,"loss_mw":display(read("loss_w")?*1000.)?});
    }
    Ok(rails)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn input(example: &str) -> Value {
        let path = format!("examples/composition/{example}.json");
        let mut q: Value = serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap();
        q["brief"]["stage"] = json!("compile");
        q
    }
    fn compile(q: &Value) -> V {
        Ok(crate::hdi::brief::run(&q["brief"], None)?["spec"].clone())
    }

    #[test]
    fn separate_equal_voltage_sources_keep_their_own_load_and_return() {
        let mut q = input("regulated");
        let mut spec = compile(&q).unwrap();
        let t = &spec["transfer"];
        assert!(t.get("dc_v").is_none() && t.get("ac").is_none());
        let r = &t["rails"];
        for (name, ma, max, drop, loss) in [
            ("V33", 80., 500., 1462., 136.125),
            ("REF", 5., 10., 1200., 8.86),
        ] {
            for (field, expected) in [
                ("modeled_ma", ma),
                ("limit_ma", max),
                ("headroom_mv", drop),
                ("loss_mw", loss),
            ] {
                assert!((number(&r[name], field).unwrap() - expected).abs() < 1e-8);
            }
        }
        constrain(&mut spec, &q["common"]).unwrap();
        spec["detail"] = json!(true);
        let saved: Value = serde_json::from_str(&spec.to_string()).unwrap();
        assert_eq!(rebuild(&saved).unwrap(), saved);
        q["brief"]["electrical"]["rail_load_ma"]["REF"] = json!(12);
        let err = compile(&q).unwrap_err();
        assert!(err.contains("E_MODULE_LIMIT") && err.contains("reference_V1"));
    }

    #[test]
    fn series_feed_tracks_a_loaded_signal_over_all_passive_ranges() {
        let mut q = input("powered-filter");
        q["brief"]["instances"][1]["bind"]["VIN"] = json!("MID");
        q["brief"]["instances"]
            .as_array_mut()
            .unwrap()
            .push(json!({"id":"branch","mpn":"CRCW080533R0FKEA","bind":{"1":"MID","2":"VIN"}}));
        q["brief"]["electrical"]["load_ohm"] = json!(1000.);
        let s = compile(&q).unwrap();
        let t = &s["transfer"];
        let i = 0.005145 + 1e5 / 100001. / 1000.;
        let f = &t["series_feeds"]["MID"];
        for (k, expected) in [
            ("current_a", i),
            ("input_v", 5. - 33. * i),
            ("loss_w", 33. * i * i),
        ] {
            assert!((number(f, k).unwrap() - expected).abs() < 1e-10, "{k}");
        }
        assert_eq!(t["corners"]["vertices"], 64);
        assert!(t["corners"]["interval"].is_object());
        q["brief"]["electrical"]["load_ohm"] = json!(38.);
        let e = compile(&q).unwrap_err();
        assert!(
            e.contains("input_v:ldo_U2") && e.contains("E_MODULE_LIMIT"),
            "{e}"
        );
    }
    #[test]
    fn regulator_accounts_for_output_current_and_source_order() {
        let mut q = input("powered-filter");
        let v = compile(&q).unwrap();
        let t = &v["transfer"];
        let rail = &t["rails"]["V33"];
        let signal = 1e5f64 / 100001.;
        let draw = signal / 100.;
        assert!((number(rail, "amp_draw_ma").unwrap() - draw).abs() < 1e-9);
        assert!((number(rail, "modeled_ma").unwrap() - (5.12 + draw)).abs() < 1e-9);
        assert_eq!(t["corners"]["vertices"], 32);
        assert!(t["corners"]["interval"].is_object());
        q["brief"]["electrical"]["rail_load_ma"]["V33"] = json!(499.875);
        let err = compile(&q).unwrap_err();
        assert!(
            err.contains("demand_a:ldo_U2") && err.contains("E_MODULE_LIMIT"),
            "{err}"
        );
    }

    #[test]
    fn invalid_loads_ties_and_supply_domains_are_refused() {
        let q = input("regulated");
        for invalid in [
            json!({}),
            json!({"REF":-0.1}),
            json!({"GND":1}),
            json!({"VIN":1}),
            json!({"REF":"10mA"}),
        ] {
            let mut patch = q.clone();
            patch["brief"]["electrical"]["rail_load_ma"] = invalid;
            assert!(compile(&patch).unwrap_err().contains("E_MODULE_MODEL"));
        }
        let mut bad = q.clone();
        bad["brief"]["instances"][2]["bind"]["VREF"] = json!("V33");
        assert!(
            compile(&bad)
                .unwrap_err()
                .contains("incompatible power binding")
        );
        let mut conflict = q.clone();
        let mut second = q["brief"]["instances"][1].clone();
        second["id"] = json!("auxiliary");
        conflict["brief"]["instances"]
            .as_array_mut()
            .unwrap()
            .push(second);
        assert!(
            compile(&conflict)
                .unwrap_err()
                .contains("conflicting regulated output")
        );
        let mut low = q;
        low["brief"]["instances"][0]["requires"] = json!("=2.0.0");
        low["brief"]["instances"][0]["params"] = json!({"supply":"source(3.3V)"});
        assert!(compile(&low).unwrap_err().contains("E_MODULE_POWER"));
        let mut hidden = input("powered-filter");
        hidden["brief"]["instances"][3]["bind"]["P3"] = json!("GND");
        assert!(
            compile(&hidden)
                .unwrap_err()
                .contains("requires a regulated connector output")
        );
    }
}
