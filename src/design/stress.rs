//! Deterministic interval corners for a buffered, independently referenced inverting LP.
//! Conditions and additional stress assumptions are those of the 0.10 comparison experiment.
use super::*;
pub(super) fn envelope(x: &Intent, ir: &Value, trace: &Value, bounds: [f64; 2]) -> Res<Value> {
    if trace["signal"]["sequence"] != json!(["active_lp"]) {
        return Err("E_UNSUPPORTED stress requires one active pole".into());
    }
    let parts = ir["parts"].as_array().ok_or("E_MODEL parts")?;
    let part = |kind: &str, p: &str, n: &str| -> Res<&Value> {
        let mut matched = parts
            .iter()
            .filter(|v| v["type"] == kind && v["p"] == p && v["n"] == n);
        let v = matched
            .next()
            .ok_or_else(|| format!("E_UNSUPPORTED stress {kind} {p}/{n}"))?;
        if matched.next().is_some() {
            return Err("E_UNSUPPORTED parallel network".into());
        }
        Ok(v)
    };
    let amp = part("amp", "OUT", "GND")?;
    let a = number(&amp["value"])?;
    let buf = number(&part("amp", "REF", "GND")?["value"])?;
    let axes = [
        part("R", "VREF", "MID")?,
        part("R", "MID", "GND")?,
        part("R", "IN", "S0_n")?,
        part("R", "OUT", "S0_n")?,
        part("C", "OUT", "S0_n")?,
    ];
    if axes[4]["dielectric"] != "C0G" {
        return Err("E_UNSUPPORTED capacitor temperature model".into());
    }
    let mut values = [0.; 5];
    let mut tol = values;
    let mut tcr = values;
    for (i, v) in axes.iter().enumerate() {
        values[i] = electric::ir::num(&v["value"], if i < 4 { "Ohm" } else { "F" })?;
        tol[i] = number(&v["tolerance"])?;
        tcr[i] = if i < 4 {
            number(&v["tcr_bound"])?
        } else {
            30e-6
        };
    }
    let id = part("ldo", "VREF", "GND")?["mpn"]
        .as_str()
        .ok_or("E_MISSING reference")?;
    let model = electric::board::model(id)?.ok_or("E_MISSING reference drift")?;
    let p = &model["parameters"];
    let u = number(&p["vout_v"])?;
    let initial = number(&p["tolerance"])?;
    let drift =
        (number(&p["range_c"][1])? - number(&p["range_c"][0])?) * number(&p["box_ppm_c"])? * 1e-6;
    let line = number(&p["line_ppm_v"])? * 1e-6;
    let load = number(&p["load_ppm_ma"])? * 1e-3;
    let max_a = number(&p["rated_a"])?;
    if bounds[0] < u + 0.5
        || bounds[1] > 5.5
        || bounds[0] > x.supply
        || bounds[1] < x.supply
        || u != x.rail
    {
        return Err("E_TARGET unsupported supply range".into());
    }
    let ranges = [x.gain, x.dc, x.fc].map(|v| v.ok_or("E_MISSING stress limits"));
    let [gain, bias, cutoff] = ranges;
    let limits = [gain?, bias?, cutoff?];
    let mut rows = vec![];
    let sign = |m: usize, j: usize| if m & (1 << j) == 0 { -1. } else { 1. };
    for full in [false, true] {
        let mut worst = [f64::INFINITY; 3];
        let mut locations = [0; 3];
        let mut fails = [0; 3];
        let mut swing = 0;
        let mut bad = 0;
        let count = if full { 1 << 21 } else { 1 << 16 };
        for k in 0..count {
            if k & 4095 == 0 {
                crate::job::checkpoint()?
            }
            let temp: f64 = if k & (1 << 13) == 0 { -20. } else { 70. };
            let mut y = values;
            for j in 0..5 {
                let delta = (temp - if j < 4 { 20. } else { 25. }).abs();
                y[j] *= (1. + sign(k, j) * tol[j]) * (1. + sign(k, j + 5) * delta * tcr[j]);
            }
            let [rt, rb, ri, rf, c] = y;
            let vin = bounds[(k >> 20) & 1];
            let vr = if full {
                u * (1.
                    + sign(k, 16) * initial
                    + sign(k, 17) * drift
                    + sign(k, 18) * (vin - u - 0.05) * line)
                    / (1. - sign(k, 19) * load * u / (rt + rb))
            } else {
                u
            };
            if vr / (rt + rb) > max_a {
                return Err("E_TARGET reference overload".into());
            }
            let vcc = x.rail * (1. + sign(k, 10) * 0.01);
            let eff = if k & (1 << 14) == 0 { 0.98 } else { 1. };
            let r = x.load * if k & (1 << 15) == 0 { 0.5 } else { 2. };
            let mid = vr * rb / (rt + rb);
            let plus = (mid + sign(k, 11) * 0.0016) / (1. + 1. / buf) + sign(k, 12) * 0.0016;
            let gi = 1. / (ri + x.rs);
            let gf = 1. / rf;
            let d = gf + (gi + gf) / a;
            let attenuation = r / (r + 50.);
            let g = -gi / d * attenuation;
            let out = ((gi + gf) * plus - gi * x.bias) / d * attenuation;
            let f = d / (std::f64::consts::TAU * c * eff * (1. + 1. / a));
            let mut valid = true;
            for (i, v) in [g, out, f].into_iter().enumerate() {
                if !v.is_finite() {
                    return Err("E_NUMERIC stress".into());
                }
                let margin = (v - limits[i][0]).min(limits[i][1] - v);
                if margin < worst[i] {
                    worst[i] = margin;
                    locations[i] = k
                }
                if margin < 0. {
                    fails[i] += 1;
                    valid = false
                }
            }
            if !valid {
                bad += 1
            }
            if out + g.abs() * x.peak > vcc || out - g.abs() * x.peak < 0. {
                swing += 1
            }
        }
        rows.push(json!({"samples":count,"failed":bad,"rail_crossings":swing,"events":fails,"worst_margin":worst,"mask":locations,"vary_reference":full}))
    }
    Ok(
        json!({"reference":id,"supply":bounds,"axes":axes,"order":["gain","bias_v","cutoff_hz"],"sweeps":rows,"assumptions":"linear finite gain, 50 ohm output, +/-1.6mV stage offsets, C0G 30ppm/K, -20/70C, 0.98/1 Ceff, 0.5/2 load, +/-1% VCC. Primary channel only. No startup or hardware guarantee."}),
    )
}
