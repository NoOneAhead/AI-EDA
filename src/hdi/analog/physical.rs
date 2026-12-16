//! Electrothermal sensitivity cases. One selected ADC at a time. Active
//! outputs return through the external SPI ground terminal in these scenarios.
use super::*;

fn condition(
    b: &Board,
    e: &Value,
    n: usize,
    spread: bool,
    pitch: i32,
    pins: &Value,
    limits: [f64; 2],
) -> V {
    let supply = e["supply_v"][1].as_f64().ok_or("E_RAIL supply")?;
    let v = e["reference_v"][0].as_f64().ok_or("E_RAIL reference")?;
    let adc = number(e, "adc_ma")? * 1e-3;
    let buf = number(e, "buffer_ma")? * 1e-3;
    let cs = number(e, "pull_ma")? * 1e-3;
    let data = number(e, "sdata_ma")? * 1e-3;
    let input = number(e, "input_ma")? * 1e-3;
    let load = number(e, "load_ma")? * 1e-3;
    let mut loads = vec![json!({"source":["JPWR.1","JPWR.2"],"sink":["UR.4","UR.1"],
        "voltage_v":supply,"amps":input})];
    let pull = format!("RP{n}.1");
    let vdd = parse::<usize>(&pins["vdd"])?;
    let gnd = parse::<usize>(&pins["gnd"])?;
    let drive = format!("U{n}.{vdd}");
    let pos = [format!("U1.{vdd}"), format!("U2.{vdd}")];
    let neg = [format!("U1.{gnd}"), format!("U2.{gnd}")];
    for (p, g, i) in [
        (pos[0].as_str(), neg[0].as_str(), adc),
        (pos[1].as_str(), neg[1].as_str(), adc),
        ("UB.8", "UB.4", buf),
        (pull.as_str(), "JSPI.1", cs),
        (drive.as_str(), "JSPI.1", data),
    ] {
        loads.push(json!({"source":["UR.6","UR.1"],"sink":[p,g],"voltage_v":v,"amps":i}));
    }
    let mut watts = Map::new();
    for (id, pin, power) in [
        ("UR", 4, input * supply - load * v),
        ("UB", 8, buf * v),
        ("U1", vdd, (adc + if n == 1 { data } else { 0. }) * v),
        ("U2", vdd, (adc + if n == 2 { data } else { 0. }) * v),
        (if n == 1 { "RP1" } else { "RP2" }, 1, cs * v),
    ] {
        if spread {
            let part =
                b.d.parts
                    .iter()
                    .find(|p| p.id == id)
                    .ok_or("E_RAIL power body")?;
            for lead in part.bind.keys() {
                watts.insert(format!("{id}.{lead}"), power / part.bind.len() as f64);
            }
        } else {
            watts.insert(format!("{id}.{pin}"), power);
        }
    }
    let total: f64 = watts.values().sum();
    require((total - input * supply).abs() < 1e-10, "power allocation")?;
    Ok(
        json!({"basis":"Upper VIN and lower reference, continuous selected ADC, all output work dissipated locally. Test-condition currents, not measured. Effective convection assumption.",
        "pitch_um":pitch,"ambient_c":e["ambient_c"][1],"h_w_m2k":10,"max_rise_c":limits[0],"max_drop_fraction":limits[1],"loads":loads,"watts":watts}),
    )
}

pub(in crate::hdi) fn pair_mv(result: &Value) -> Res<f64> {
    let ports = result["terminals"]
        .as_array()
        .filter(|a| !a.is_empty())
        .ok_or("E_RAIL missing ports")?;
    let mut worst = 0f64;
    for port in ports {
        worst = worst.max(number(port, "feed_mv")?.abs() + number(port, "return_mv")?.abs());
    }
    Ok(worst)
}

pub(in crate::hdi) fn dc_check(dc: &Value, pair_mv: f64) -> V {
    let base = number(dc, "conditional_v")?;
    let limit = number(dc, "limit_v")?;
    let total = base + pair_mv * 1e-3;
    require(
        base >= 0. && limit > 0. && pair_mv >= 0. && total.is_finite(),
        "DC budget range",
    )?;
    Ok(
        json!({"ok":total<=limit,"dc_with_pair_drop_v":total,"limit_v":limit,"worst_pair_mv":pair_mv}),
    )
}

pub(super) fn audit(
    b: &Board,
    runs: &[Run],
    e: &Value,
    detail: bool,
    pins: &Value,
    limits: [f64; 2],
) -> V {
    let Pt(w, h) = b.d.size;
    let pitch = [500, 400, 250, 200, 125, 100, 1000]
        .into_iter()
        .find(|v| w % v == 0 && h % v == 0 && (w / v) * (h / v) <= 150000)
        .ok_or("E_RAIL no exact pitch in budget")?;
    let mut rows = vec![];
    let mut rises = [0f64; 2];
    let mut drop = 0f64;
    let mut passes = true;
    for (index, spread) in [true, false].into_iter().enumerate() {
        for n in 1..=2 {
            let conditions = condition(b, e, n, spread, pitch, pins, limits)?;
            let result = physics::rail::audit(b, runs, &json!({"conditions":conditions}))?;
            let high = number(&result, "max_rise_k")?;
            rises[index] = rises[index].max(high);
            let worst = pair_mv(&result)?;
            drop = drop.max(worst);
            passes &= result["ok"] == true;
            let mut row = json!({"active":n,"spread_over_connected_pads":spread,"max_rise_k":high,
                "status":result["status"],"worst_pair_mv":worst});
            if detail {
                row["conditions"] = conditions;
                row["result"] = result;
            }
            rows.push(row);
        }
    }
    let check = dc_check(&e["dc"], drop)?;
    let dc_board = &check["dc_with_pair_drop_v"];
    let dc_ok = check["ok"] == true;
    let mut result = json!({"pitch_um":pitch,"spread_rise_k":rises[0],"single_pin_rise_k":rises[1],
        "dc_with_pair_drop_v":dc_board,"worst_pair_mv":drop,"all_screens_met":passes&&dc_ok,
        "qualified":false,"scope":"Conditional only. DC adds worst pair drop once. No host receiver, switching, contact, package heat map or grid qualification."});
    if detail {
        result["cases"] = json!(rows);
    }
    Ok(result)
}

/// One case for each source channel, under each of two heat allocations.
/// Exact source and wattage bounds are checked independently on delivery.
pub(in crate::hdi) fn coverage(cases: &Value) -> bool {
    let Some(rows) = cases.as_array().filter(|a| a.len() == 4) else {
        return false;
    };
    let mut counts: Map<String, Set<String>> = Map::new();
    for row in rows {
        let q = &row["conditions"];
        if !q["loads"].is_array() || !q["watts"].is_object() {
            return false;
        }
        counts
            .entry(q["loads"].to_string())
            .or_default()
            .insert(q["watts"].to_string());
    }
    counts.len() == 2 && counts.values().all(|s| s.len() == 2)
}
