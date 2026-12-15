//! Additional upper-load fixed-power study. All three networks use
//! physical endpoints. Ground drops include both input and output returns.
use super::*;

fn window(p: &Value, delta: f64) -> Res<[f64; 2]> {
    let nominal = number(p, "r_ohm")?;
    let tol = number(p, "tolerance_pct")? * 0.01;
    let drift = number(p, "tcr_ppm_per_k")? * delta * 1e-6;
    require(
        nominal > 0. && (0.0..1.0).contains(&tol) && (0.0..1.0).contains(&drift),
        "resistor uncertainty",
    )?;
    Ok([
        nominal * (1. - tol) * (1. - drift),
        nominal * (1. + tol) * (1. + drift),
    ])
}

pub(super) fn limits(d: &Value, spec: &Value, book: &Book) -> V {
    let rating = &d["schematic"]["ratings"];
    let [vlo, vhi]: [f64; 2] = parse(&rating["logic_supply_v"])?;
    let interface = &book.interfaces;
    let delta = (number(&d["recommended_conditions"], "ambient_c")?
        + number(&d["recommended_conditions"], "max_rise_c")?
        - 20.)
        .abs()
        .max(25.);
    let can = &interface["can"];
    let rs = &interface["rs485"];
    let bias = text(can, "bias_mpn")?;
    require(text(rs, "bias_mpn")? == bias, "shared pull specification")?;
    let part = book.get(bias)?;
    let pull = window(&part.parameters, delta)?;
    let dir_v = 2. * number(rs, "input_leakage_abs_ua")? * 1e-6 * pull[1];
    let max_bias_a = vhi / pull[0];
    let t = window(&interface["termination"], delta)?;
    let requested = number(spec, "termination_ohm")?;
    let tol = number(spec, "termination_tolerance")?;
    let spare = (requested * (1. + tol) - t[1]).min(t[0] - requested * (1. - tol));
    let ranges: [f64; 2] = parse(&can["voltage_v"])?;
    let bus: [f64; 2] = parse(&rs["voltage_v"])?;
    let supply = [ranges[0].max(bus[0]), ranges[1].min(bus[1])];
    let sense = number(rs, "v_il_max_v")?;
    let total = number(&spec["screening"], "can_ma")?
        + number(&spec["screening"], "rs485_ma")?
        + 2000. * max_bias_a;
    let converter = &rating["conversion"]["limits"];
    require(
        spare >= 0.
            && dir_v <= sense
            && pull[0] >= 1000.
            && pull[1] <= 10000.
            && total <= number(converter, "rated_ma")?
            && vhi * max_bias_a <= number(&part.limits, "rated_w_70c")?
            && vlo >= supply[0]
            && vhi <= supply[1],
        "carrier, bias, termination drift or combined current ceiling",
    )?;
    let feed: [f64; 2] = parse(&converter["voltage_v"])?;
    let low = feed[0]
        .max(vhi + number(converter, "pwm_headroom_v")?)
        .max(number(converter, "en_vih_min_v")?);
    Ok(
        json!({"device_v":supply,"min_input_v":low,"bias_ohm":pull,"component_delta_k":delta,
        "max_bias_a":max_bias_a,"max_output_ma":total,"dir_idle_v":dir_v,"idle_threshold_margin_v":sense-dir_v,
        "local_termination_ohm":t,"resistor_only_margin_ohm":spare,
        "basis":"20 C nominal plus ambient and allowed board rise, at least 25 K sweep. Both TX inputs low. DIR tied high externally during transmit, default-receive checked separately. Termination bounds exclude shunt/copper and self-heating. Power derating beyond 70 C not characterized."}),
    )
}

fn dissipate(board: &Board, id: &str, total: f64, watts: &mut Value) -> Res<()> {
    let pins = board
        .pins
        .iter()
        .filter(|p| !p.net.is_empty() && p.id.split_once('.').is_some_and(|(owner, _)| owner == id))
        .collect::<Vec<_>>();
    require(
        !pins.is_empty() && total > 0.,
        "connected dissipation ports",
    )?;
    for p in &pins {
        watts[&p.id] = json!(total / pins.len() as f64);
    }
    Ok(())
}

pub(super) fn simulate(
    d: &Value,
    b: &Board,
    runs: &[Run],
    pitch: i32,
    kind: &str,
    limits: &Value,
) -> V {
    joined(d, b, runs, pitch, kind, limits, None)
}

pub(super) struct Receiver<'a> {
    pub gate: &'a str,
    pub regulator_a: f64,
    pub driver_a: f64,
    pub eta: f64,
}

pub(super) fn joined(
    d: &Value,
    b: &Board,
    runs: &[Run],
    pitch: i32,
    kind: &str,
    limits: &Value,
    rx: Option<&Receiver>,
) -> V {
    let mut c = d["recommended_conditions"].clone();
    let ratings = &d["schematic"]["ratings"];
    let [vlo, vhi]: [f64; 2] = parse(&ratings["logic_supply_v"])?;
    let [min_v, max_v]: [f64; 2] = parse(&limits["device_v"])?;
    let vin: f64 = parse(&ratings["vin_v"][0])?;
    let bias = number(limits, "max_bias_a")?;
    let ext = vhi * bias;
    let mut loads = c["loads"]
        .as_array()
        .filter(|a| a.len() == 3)
        .ok_or("E_CONVERSION load map")?
        .clone();
    for bus in ["C", "R"] {
        loads.push(json!({"source":loads[1]["source"],"sink":[format!("RP{bus}.1"),format!("JL{bus}.1")],"amps":bias}));
    }
    let eta = rx.map_or(ETA, |x| x.eta);
    let mut dissipators = vec!["UC", "UR", "RPC", "RPR"];
    if let Some(g) = rx {
        let driver = number(&loads[2], "amps")? + g.driver_a;
        loads[2]["amps"] = json!(driver);
        loads.push(json!({"source":loads[1]["source"],"sink":[format!("{}.14",g.gate),format!("{}.7",g.gate)],"amps":g.regulator_a}));
        dissipators.push(g.gate);
    }
    let mut currents = vec![];
    for z in loads.iter_mut().skip(1) {
        z["voltage_v"] = json!(vhi);
        currents.push(number(z, "amps")?);
    }
    let output = currents.iter().sum::<f64>() * vhi;
    let input = output / eta;
    require(
        (0.5..1.).contains(&eta) && output.is_finite(),
        "conversion model",
    )?;
    c["basis"] = json!(
        "Low input and upper initial output. Two fixed TX sink currents, DIR heat powered externally, no cable export. All UC/UR terminal power on connected leads, converter+L/C loss once on EP. DC rails omit TX signal wire, switching and ripple."
    );
    if rx.is_some() {
        c["basis"] = json!(
            "Low VIN, high VCC. Both TX pull-ups charged once. Remote source drives DIR pull-down. Extra RS output and AND receiver static stress. Converter+LC lumped once at EP. No ripple, IOZ or measured efficiency."
        );
    }
    c["pitch_um"] = json!(pitch);
    c["heat_model"] = json!(kind);
    loads[0]["voltage_v"] = json!(vin);
    let mut feed = vin;
    let mut drops = vec![0.; dissipators.len()];
    let mut log = vec![];
    for _ in 0..5 {
        require(feed > 0., "converter input collapse")?;
        loads[0]["amps"] = json!(input / feed);
        c["loads"] = json!(loads);
        let mut heat = json!({"UP.9":input-output});
        for (j, &id) in dissipators.iter().enumerate() {
            dissipate(b, id, currents[j] * (vhi - drops[j]), &mut heat)?;
        }
        dissipate(b, "RDIR", ext, &mut heat)?;
        c["watts"] = heat;
        let a = inspect(b, runs, &c)?;
        let supplied = vin * input / feed + ext;
        let dissipated = number(&a, "copper_w")?
            + parse::<Map<String, f64>>(&c["watts"])?
                .values()
                .sum::<f64>();
        let residual = supplied - dissipated;
        let rows = a["terminals"]
            .as_array()
            .filter(|x| x.len() == loads.len())
            .ok_or("E_CONVERSION terminal order")?;
        let fed = number(&rows[0], "actual_v")?;
        let error = (input - fed * input / feed).abs();
        let mut changed = 0.0_f64;
        for (j, r) in rows.iter().skip(1).enumerate() {
            let v = number(r, "actual_v")?;
            changed = changed.max(((vhi - v) - drops[j]).abs() * currents[j]);
            drops[j] = vhi - v;
        }
        log.push(json!({"feed_v":fed,"source_residual_w":residual,"converter_error_w":error,"heat_change_w":changed}));
        if residual.abs().max(error).max(changed) <= 1e-7 {
            let margin = drops[..2]
                .iter()
                .map(|v| (vlo - v - min_v).min(max_v - vhi + v))
                .reduce(f64::min)
                .ok_or("E_CONVERSION output")?;
            let headroom = fed - number(limits, "min_input_v")?;
            return Ok(
                json!({"ok":a["ok"]==true && margin>=0. && headroom>=0.,"conditions":c,"audit":a,
                "efficiency_assumed":eta,"headroom_margin_v":headroom,"device_margin_v":margin,
                "output_w":output,"converter_input_w":input,"external_dir_w":ext,
                "source_total_w":supplied,"residual_w":residual,"power_iterations":log,
                "scope":"Subtract upper-load copper drops from each initial rail endpoint. This is static voltage headroom, not loaded tracking. TX sink power conservatively assigned to the local resistors."}),
            );
        }
        feed = fed;
    }
    Err("E_CONVERSION source balance did not converge".into())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn finite_two_sided_resistance() {
        let p = json!({"r_ohm":100.,"tolerance_pct":1.,"tcr_ppm_per_k":100.});
        let [lo, hi] = window(&p, 50.).unwrap();
        assert!((lo - 98.505).abs() < 1e-10 && (hi - 101.505).abs() < 1e-10);
        assert!(window(&p, 10000.).is_err());
    }
}
