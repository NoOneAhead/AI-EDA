//! A shared input and return with two separately regulated local domains.
use super::*;

pub(super) fn condition(
    c: &Circuit,
    old: &Value,
    design: &Value,
    corner: usize,
    channel: usize,
) -> V {
    let mut cond = supply::host_loads(c, old, corner)?;
    if let Some(link) = design["port"].get("can") {
        cond["basis"] = json!(format!(
            "{}. {}",
            text(&cond, "basis")?,
            text(link, "heat")?
        ));
    }
    let vin = number(&cond["loads"][0], "voltage_v")?;
    let e = &design["analog"];
    let pins = &design["pin_map"];
    let reference = parse::<f64>(&e["reference_v"][0])?;
    let adc = number(e, "adc_ma")? * 1e-3;
    let load = number(e, "load_ma")? * 1e-3;
    let pull = number(e, "pull_ma")? * 1e-3;
    let count = parse::<usize>(&design["source"]["analog"]["channels"])?;
    let buf = number(e, "buffer_ma")? * 1e-3 / (count / 2) as f64;
    let data = number(e, "sdata_ma")? * 1e-3;
    let input = number(e, "input_ma")? * 1e-3;
    let vdd = parse::<usize>(&pins["vdd"])?;
    let gnd = parse::<usize>(&pins["gnd"])?;
    let host = text(&old["design"]["trace"]["mux"], "controller")?;
    let host_sink = c.ordinal(&format!(
        "{host}.{}",
        text(&design["port"]["roles"]["SDATA"], "pin")?
    ))?;
    let origin = &cond["loads"][0]["source"];
    let header = json!({"source":origin,"sink":["AUR.4","AUR.1"],"voltage_v":vin,"amps":input});
    let loads = cond["loads"].as_array_mut().ok_or("E_MIXED host loads")?;
    let end = loads.len();
    let pad = |s: &str| -> Res<Pt> {
        let (id, pin) = s.split_once('.').ok_or("E_PORT terminal")?;
        let p =
            c.a.parts
                .iter()
                .find(|p| p["id"] == id)
                .ok_or("E_PORT missing part")?;
        let pins = p["package"]["sites"].as_array().ok_or("E_PORT sites")?;
        parse(&pins.iter().find(|v| v[0] == pin).ok_or("E_PORT site")?[3])
    };
    let input_site = pad(host_sink)?;
    let mut returns = vec![];
    for item in loads.iter().skip(1) {
        let lead = item["sink"][1].as_str().ok_or("E_PORT return")?;
        if lead.split_once('.').is_some_and(|(id, _)| id == host) && !lead.is_empty() {
            returns.push((pad(lead)?.taxicab(input_site), lead.to_string()));
        }
    }
    let ret = returns.into_iter().min().ok_or("E_PORT host return")?.1;
    loads.push(header);
    for n in 1..=count {
        loads.push(json!({"source":["AUR.6","AUR.1"],"sink":[format!("AU{n}.{vdd}"),format!("AU{n}.{gnd}")],"voltage_v":reference,"amps":adc}));
    }
    let mut heat = vec![("AUR".to_string(), vin * input - reference * load)];
    for pair in 0..count / 2 {
        let id = analog::bank_id("AUB", pair);
        loads.push(json!({"source":["AUR.6","AUR.1"],"sink":[format!("{id}.8"),format!("{id}.4")],"voltage_v":reference,"amps":buf}));
        heat.push((id, reference * buf));
    }
    for (pos, neg, amps) in [
        (format!("ARP{channel}.1"), ret.as_str(), pull),
        (format!("AU{channel}.{vdd}"), ret.as_str(), data),
    ] {
        loads.push(
            json!({"source":["AUR.6","AUR.1"],"sink":[pos,neg],"voltage_v":reference,"amps":amps}),
        );
    }
    let mut accounted = 0.;
    heat.push((format!("ARP{channel}"), reference * pull));
    for i in 1..=count {
        heat.push((
            format!("AU{i}"),
            reference * (adc + if channel == i { data } else { 0. }),
        ));
    }
    for (id, power) in heat {
        let leads =
            c.a.parts
                .iter()
                .find(|p| p["id"] == id)
                .and_then(|p| p["bind"].as_object())
                .ok_or("E_MIXED heat")?;
        require(
            !leads.is_empty() && power >= 0.,
            "positive power allocation",
        )?;
        for pin in leads.keys() {
            cond["watts"][format!("{id}.{pin}")] = json!(power / (leads.len() as f64));
        }
        accounted += power;
    }
    require(
        (accounted - vin * input).abs() < 1e-9,
        "analogue energy balance",
    )?;
    cond["basis"] = json!(format!(
        "{} plus SAR channel {channel}, {} host return. DC endpoint envelopes, equal analogue lead allocation. Not transient or measured.",
        text(&cond, "basis")?,
        ret
    ));
    Ok(
        json!({"conditions":cond,"host_load_count":end,"channel":channel,"corner":corner,"return":ret,"analogue_w":accounted}),
    )
}

// A load terminal spans the outside pads. Interior traces carry the same
// branch current and need their own signed copper drop in the path budget.
pub(super) fn link_limits(port: &Value, limits: &mut Value) {
    let mut rows = vec![];
    for load in port["rail_shunts"]
        .as_object()
        .into_iter()
        .flat_map(|m| m.values())
    {
        if let Some(parts) = load["series"].as_array() {
            let links: Vec<_> = parts
                .windows(2)
                .map(|p| json!([p[0]["pads"][1], p[1]["pads"][0]]))
                .collect();
            rows.push(json!({"sink":load["sink"],"links":links}));
        }
    }
    if !rows.is_empty() {
        limits["series_links"] = json!(rows);
    }
}

fn check_links(target: &Value, conditions: &Value, solved: &Value, host: &mut Value) -> Res<()> {
    let Some(paths) = target.get("series_links") else {
        return require(
            conditions.get("bias_injections_a").is_none(),
            "orphan series injections",
        );
    };
    let mut report = vec![];
    let values = &solved["bias_port_offset_v"];
    let fraction = number(conditions, "max_drop_fraction")?;
    let loads = conditions["loads"]
        .as_array()
        .ok_or("E_MIXED missing loads")?;
    let mut expected = json!({});
    for path in paths.as_array().ok_or("E_MIXED series links")? {
        let i = loads
            .iter()
            .position(|v| v["sink"] == path["sink"])
            .ok_or("E_MIXED missing series branch")?;
        let amps = number(&loads[i], "amps")?;
        let outer = &solved["terminals"][i];
        let links: Vec<[String; 2]> = parse(&path["links"])?;
        require(!links.is_empty(), "empty series branch")?;
        let mut volts = 0.;
        for [a, z] in links {
            require(
                a != z && expected.get(&a).is_none() && expected.get(&z).is_none(),
                "duplicate series contact",
            )?;
            expected[&a] = json!(amps);
            expected[&z] = json!(-amps);
            let drop = number(values, &a)? - number(values, &z)?;
            require(drop >= -1e-10, "reversed series link current")?;
            volts += drop.max(0.);
        }
        let outside = number(outer, "feed_mv")? + number(outer, "return_mv")?;
        let total = outside + volts * 1000.;
        let margin = number(&loads[i], "voltage_v")? * fraction * 1000. - total.abs();
        if margin < 0. {
            host["ok"] = json!(false);
        }
        report.push(json!({"sink":path["sink"],"links_mv":volts*1000.,"links_w":volts*amps,"total_mv":total,"margin_mv":margin}));
    }
    require(
        !report.is_empty()
            && binding::same(&expected, &conditions["bias_injections_a"])
            && values.as_object().map(|v| v.len()) == expected.as_object().map(|v| v.len()),
        "series current or reference mismatch",
    )?;
    host["series_copper"] = json!(report);
    Ok(())
}

// Use this for both the initial board and the independent post-probe replay.
// Retain the global thermal and current checks even when reviewing one regulator.
pub(in crate::hdi) fn check(target: &Value, conditions: &Value, result: &Value) -> V {
    let mut digital = conditions.clone();
    let mut subset = result.clone();
    let n = parse::<usize>(&target["host_load_count"])?;
    let tc = conditions["loads"]
        .as_array()
        .ok_or("E_MIXED missing loads")?;
    let terms = result["terminals"]
        .as_array()
        .ok_or("E_MIXED missing terminal voltages")?;
    let channels = target["channels"].as_u64().unwrap_or(2) as usize;
    require(
        n >= 2
            && matches!(channels, 2 | 4)
            && n.checked_add(3 + channels + channels / 2) == Some(tc.len())
            && tc.len() == terms.len(),
        "combined load count",
    )?;
    for (d, t) in tc.iter().zip(terms) {
        require(
            t["source"] == d["source"] && t["sink"] == d["sink"],
            "combined endpoint identity",
        )?;
    }
    digital["loads"] = json!(&tc[..n]);
    subset["terminals"] = json!(&terms[..n]);
    let mut host = electrical::check_rail(target, &target["limits"], digital, subset)?;
    check_links(target, conditions, result, &mut host)?;
    let obj = host.as_object_mut().ok_or("E_MIXED host checks")?;
    obj.remove("conditions");
    obj.remove("result");
    let [low, high]: [f64; 2] = parse(&target["reference_input_v"])?;
    let [v0, v1]: [f64; 2] = parse(&target["reference_v"])?;
    let delivered = number(&terms[n], "actual_v")?;
    let headroom = delivered - v1 - number(target, "reference_dropout_v")?;
    let mut worst = 0_f64;
    let mut load = 0.;
    for (request, t) in tc[n + 1..].iter().zip(&terms[n + 1..]) {
        require(
            request["source"] == json!(["AUR.6", "AUR.1"]) && number(request, "voltage_v")? == v0,
            "reference polarity or voltage",
        )?;
        load += number(request, "amps")?;
        worst = worst.max(number(t, "feed_mv")?.abs() + number(t, "return_mv")?.abs());
    }
    let remain = number(target, "limit_v")? - number(target, "conditional_v")? - worst * 1e-3;
    let ok = host["ok"] == true
        && headroom >= 0.
        && (low..=high).contains(&delivered)
        && remain >= 0.
        && load * 1e3 <= number(target, "reference_rated_ma")?;
    Ok(
        json!({"ok":ok,"host":host,"reference_input_v":delivered,"reference_dropout_margin_v":headroom,
    "reference_ma":load*1e3,"worst_pair_mv":worst,"conditional_remaining_mv":remain*1e3,
    "scope":"Pair copper sensitivity added to static conditional error. No dynamic load, source ground offset, ADC settling or VREF transient guarantee."}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn series_copper_uses_signed_differences_and_the_full_path_budget() {
        let t =
            json!({"series_links":[{"sink":["A.1","C.2"],"links":[["A.2","B.2"],["B.1","C.1"]]}]});
        let mut cond = json!({"loads":[{"amps":0.1,"sink":["A.1","C.2"],"voltage_v":3.0}],
            "max_drop_fraction":0.01,"bias_injections_a":{"A.2":0.1,"B.2":-0.1,"B.1":0.1,"C.1":-0.1}});
        let mut solved = json!({"terminals":[{"feed_mv":10.0,"return_mv":5.0}],
            "bias_port_offset_v":{"A.2":0.102,"B.2":0.1,"B.1":-0.02,"C.1":-0.023}});
        let mut host = json!({"ok":true});
        check_links(&t, &cond, &solved, &mut host).unwrap();
        let row = &host["series_copper"][0];
        assert_eq!(host["ok"], true);
        assert!((number(row, "total_mv").unwrap() - 20.).abs() < 1e-10);
        assert!((number(row, "links_w").unwrap() - 0.0005).abs() < 1e-12);
        solved["terminals"][0]["feed_mv"] = json!(23.);
        check_links(&t, &cond, &solved, &mut host).unwrap();
        assert_eq!(host["ok"], false);
        cond["bias_injections_a"]["A.2"] = json!(-0.1);
        assert!(check_links(&t, &cond, &solved, &mut host).is_err());
    }
}
