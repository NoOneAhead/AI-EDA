//! Re-evaluate the converter stress with the actual modified board and
//! receiver loads. Do not count TX and DIR bias in both cable and gate power.
use super::*;

fn same_pickup(before: &Value, runs: &[Run]) -> Res<usize> {
    let paths = before["local_sense"]["branches"]
        .as_array()
        .ok_or("E_JOIN pickup")?;
    require(paths.len() == 4, "missing converter pickup")?;
    let full: Vec<Run> = parse(&before["solution"]["routes"])?;
    for path in paths {
        let points: Vec<Pt> = parse(&path["path"])?;
        require(points.len() >= 2, "empty current pickup")?;
        let contains = |r: &Run| {
            points
                .windows(2)
                .all(|p| r.lines.contains(&(p[0], p[1], 1)))
        };
        let net = full
            .iter()
            .find(|r| contains(r))
            .ok_or("E_JOIN prior pickup route")?;
        require(
            runs.iter().any(|r| r.net == net.net && contains(r)),
            "existing feedback, ground or sense path changed",
        )?;
    }
    Ok(paths.len())
}

fn added<'a>(
    card: &'a Value,
    levels: &Value,
    gate: &Value,
    max_bias_a: f64,
) -> Res<stress::Receiver<'a>> {
    let edits = card["gates"].as_array().ok_or("E_JOIN receiver edits")?;
    let labels = levels["channels"]
        .as_array()
        .ok_or("E_JOIN driver stress")?;
    require(
        edits.len() == 2 && labels.len() == 2 && levels["quads"] == 1,
        "expected isolated UART receiver and direction",
    )?;
    let id = text(&edits[0], "gate")?;
    let mut current = number(gate, "iq_max_ua")?;
    for (func, bias) in [("DIR", "RDIR"), ("TX", "RPR")] {
        let g = edits
            .iter()
            .find(|g| g["signal"] == func)
            .ok_or("E_JOIN receiver function")?;
        let row = labels
            .iter()
            .find(|r| r["signal"] == func)
            .ok_or("E_JOIN receiver current")?;
        require(
            g["gate"] == id
                && g["bias"] == bias
                && g["output_bias"].is_null()
                && row["local"]["bias_ua"] == 0.,
            "bias moved to wrong side",
        )?;
        let load = number(&row["local"], "load_ua")?;
        require(
            (0.0..=number(gate, "test_ma")? * 1e3).contains(&load),
            "local output load",
        )?;
        let leakage = number(gate, "input_leak_ua")?;
        if func == "DIR" {
            // RDIR is powered by the other board. The converter stress
            // assumes its own VCC maximum is at least as high as the peer.
            let bias_ua = number(&row["front"], "wire_ua")? - leakage;
            require(
                bias_ua >= 0. && bias_ua <= max_bias_a * 1e6 + 1e-9,
                "external DIR drive exceeds resistor heat assumption",
            )?;
        }
        current += load + leakage;
    }
    let drivers = &levels["local_driver_stress_a"];
    let driver_a = number(drivers, "UR")?;
    require(
        current > 0. && driver_a > 0. && drivers.as_object().is_some_and(|m| m.len() == 1),
        "missing RS driver current",
    )?;
    Ok(stress::Receiver {
        gate: id,
        regulator_a: current * 1e-6,
        driver_a,
        eta: ETA,
    })
}

pub(in crate::hdi) fn receiver_stress(source: &Value, target: &Value, gate: &Value) -> V {
    let d = &source["design"];
    let post = &target["review"]["candidate"];
    let b = Board::compile(parse(&post["board"])?, &library()?)?;
    let runs: Vec<Run> = parse(&post["routes"])?;
    require(
        target["source_key"] == d["key"]
            && target["review"]["access"]["status"] == "geometry_pass"
            && b.key == post["key"]
            && b.verify(&runs)?.is_empty(),
        "probe board changed",
    )?;
    fabrication::terminals(&target["design"]["schematic"], &b)?;
    let intact = same_pickup(d, &runs)?;
    let limits = &source["limits"];
    let mut rx = added(
        target,
        &target["electrical"],
        gate,
        number(limits, "max_bias_a")?,
    )?;
    let ratings = &d["schematic"]["ratings"];
    let parts = &ratings["conversion"]["limits"];
    let total = number(limits, "max_output_ma")? + 1000. * (rx.regulator_a + rx.driver_a);
    let amp_margin = number(parts, "rated_ma")? - total;
    let [start, end]: [f64; 2] = parse(&ratings["logic_supply_v"])?;
    let [lo, hi]: [f64; 2] = parse(&gate["supply_v"])?;
    let pitch: i32 = parse(&d["recommended_conditions"]["pitch_um"])?;
    require(
        pitch >= 200 && pitch % 2 == 0 && amp_margin >= 0.,
        "converter current or pitch",
    )?;
    let mut cases = vec![];
    let mut worst = 0f64;
    let mut valid = true;
    for (eta, mesh, model, extra) in [
        (0.9, pitch, "point", false),
        (0.85, pitch, "point", false),
        (ETA, pitch, "point", false),
        (ETA, pitch, "slices", false),
        (ETA, pitch / 2, "point", false),
        (0.65, pitch / 2, "point", true),
    ] {
        rx.eta = eta;
        let mut point = stress::joined(d, &b, &runs, mesh, model, limits, Some(&rx))?;
        let audit = &point["audit"];
        let gate_v = number(&audit["terminals"][5], "actual_v")?;
        let domain_margin = (start - end + gate_v - lo).min(hi - gate_v);
        require(
            audit["terminals"][5]["sink"][0] == format!("{}.14", rx.gate),
            "missing receiver power sink",
        )?;
        let pass = point["ok"] == true && domain_margin >= 0.;
        if !extra {
            valid &= pass;
            worst = worst.max(number(audit, "max_rise_k")?);
        }
        point["gate_margin_v"] = json!(domain_margin);
        point["ok"] = json!(pass);
        point["outside_design_set"] = json!(extra);
        cases.push(point);
    }
    Ok(
        json!({"conditional_screen":valid,"probe_key":b.key,"gate":rx.gate,"receiver_a":rx.regulator_a,
      "driver_allowance_a":rx.driver_a,"current_ma":total,"rated_margin_ma":amp_margin,
      "retained_pickups":intact,"worst_k":worst,"studies":cases,"measured":false,"qualified":false,
      "scope":"Static 80/85/90% efficiency assumptions with original 60/50 mA bus loads or their declared replacements. 65% is a separate adverse sensitivity. Charge both TX pulls locally once, DIR externally once. Gate stress covers zero-switch ICC and input/output leakage, RS drive is extra. No sum of independent board powers for the cable. Gate release, bias turn-on, regulation, energy in load edges and actual minimum efficiency unresolved."}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cable_bias_is_not_receiver_current() -> Res<()> {
        let mut card = json!({"gates":[
           {"gate":"U9","signal":"DIR","bias":"RDIR","output_bias":null},
           {"gate":"U9","signal":"TX","bias":"RPR","output_bias":null}
        ]});
        let mut loads = json!({"quads":1,"local_driver_stress_a":{"UR":0.00008},"channels":[
           {"signal":"DIR","front":{"wire_ua":746.},"local":{"bias_ua":0.,"load_ua":4.}},
           {"signal":"TX","front":{"wire_ua":746.},"local":{"bias_ua":0.,"load_ua":2.}}
        ]});
        let gate = json!({"iq_max_ua":10.,"input_leak_ua":5.,"test_ma":0.1});
        let x = added(&card, &loads, &gate, 742e-6)?;
        assert!((x.regulator_a - 26e-6).abs() < 1e-15);
        assert_eq!(x.driver_a, 8e-5);
        assert!(added(&card, &loads, &gate, 730e-6).is_err());
        loads["channels"][0]["local"]["load_ua"] = json!(100.01);
        assert!(added(&card, &loads, &gate, 742e-6).is_err());
        loads["channels"][0]["local"]["load_ua"] = json!(4.);
        card["gates"][0]["output_bias"] = json!("RDIR");
        assert!(added(&card, &loads, &gate, 742e-6).is_err());
        Ok(())
    }
}
