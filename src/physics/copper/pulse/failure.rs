//! Offline threshold chain. The required action comes from the healthy stimulus,
//! independently of the injected defect and the simulated action.
use super::*;
use std::collections::{BTreeMap, BTreeSet};
fn lp(x: f64, u: f64, h: f64, t: f64) -> f64 {
    x + (u - x) * -(-h / t).exp_m1()
}
fn interp(x: f64, p: [f64; 2], q: [f64; 2]) -> f64 {
    p[1] * (q[1] / p[1]).powf((x / p[0]).ln() / (q[0] / p[0]).ln())
}
fn soa(r: &Value, v: f64, t: f64) -> Res<Option<f64>> {
    let mut last = 0.;
    let mut prev = None;
    let mut answer = None;
    for z in list(r, "soa", 256)? {
        let s = pos(z, "s")?;
        if s <= last {
            return Err(invalid("ordered pulse times"));
        }
        let a: Vec<[f64; 2]> =
            serde_json::from_value(z["va"].clone()).map_err(|_| invalid("SOA points"))?;
        if !(2..=2048).contains(&a.len())
            || a.iter().any(|x| x[0] <= 0. || x[1] <= 0.)
            || a.windows(2).any(|p| p[0][0] >= p[1][0])
        {
            return Err(invalid("ordered positive V,I"));
        }
        let y = a
            .windows(2)
            .find(|p| p[0][0] <= v && v <= p[1][0])
            .map(|w| interp(v, w[0], w[1]));
        if t == s {
            answer = y
        } else if last < t
            && t < s
            && let (Some(x), Some(y)) = (prev, y)
        {
            answer = Some(interp(t, [last, x], [s, y]))
        }
        prev = y;
        last = s;
    }
    Ok(answer)
}
fn rating(q: &Value) -> V {
    let r = &q["rating"];
    let mut rows = vec![];
    let mut counts = BTreeMap::new();
    let mut worst: BTreeMap<&str, (f64, &str)> = BTreeMap::new();
    for stress in list(q, "stresses", 8192)? {
        let id = string(stress, "id")?;
        let mut missing = vec![];
        let mut margins = BTreeMap::new();
        for x in list(r, "limits", 128)? {
            let prop = string(x, "quantity")?;
            let Some(value) = stress.get(prop).and_then(Value::as_f64) else {
                missing.push(prop);
                continue;
            };
            if let Some(limit) = x["absolute"].as_f64() {
                let mut cap = limit;
                if let Some(temp) = x.get("derating") {
                    let Some(tc) = stress["case_c"].as_f64() else {
                        missing.push("case_c");
                        continue;
                    };
                    cap *= ((num(temp, "zero_c")? - tc)
                        / positive(num(temp, "zero_c")? - num(temp, "knee_c")?, "T interval")?)
                    .clamp(0., 1.)
                }
                let delta = cap - value.abs();
                margins.insert(prop, delta);
                let w = worst.entry(prop).or_insert((delta, id));
                if delta < w.0 {
                    *w = (delta, id);
                }
            } else {
                missing.push(prop)
            }
        }
        let mut envelope = None;
        if r.get("soa").is_some() {
            envelope = soa(r, pos(stress, "voltage_v")?, pos(stress, "duration_s")?)?;
            if let Some(a) = envelope {
                margins.insert("soa_a", a - rf::nonnegative(stress, "pulse_a")?);
            } else {
                missing.push("soa_a")
            }
            if stress["case_c"] != r["reference_c"] || stress["case_c"].is_null() {
                missing.push("soa_thermal_boundary")
            }
            if stress["single"] != true {
                missing.push("repetition")
            }
        }
        let status = if margins.values().any(|v| *v < 0.) {
            "FAIL"
        } else if !missing.is_empty() {
            "UNKNOWN"
        } else {
            "PASS"
        };
        rows.push(
            json!({"id":id,"margins":margins,"unknown":missing,"soa_a":envelope,"status":status}),
        );
        *counts.entry(status).or_insert(0) += 1;
    }
    let summary = json!({"ok":true,"counts":counts,"worst":worst,"tested":rows.len()});
    Ok(json!({"ok":true,"summary":summary,"ratings":rows,"source":r["source"]}))
}

fn transient(q: &Value, f: &Value, s: &Value, wave: bool) -> V {
    let cfg = &q["chain"];
    let d = &q["dynamics"];
    let rail = pos(cfg, "rail_v")?;
    let level = num(f, "value")?;
    let mode = string(f, "mode")?;
    let corner = num(f, "corner")?;
    let nominal = level * pos(s, "scale")? + num(s, "offset")?;
    let (lo, hi) = (num(s, "low")?, num(s, "high")?);
    let u = rf::nonnegative(s, "uncertainty_v")?;
    let nominal_in = num(s, "normal_v")?;
    let duration = pos(f, "duration_s")?;
    let h = pos(d, "step_s")?;
    let tail = pos(d, "recovery_s")?;
    let n = ((duration + tail) / h).ceil() as usize;
    if corner.abs() > 1. || lo + u >= hi - u || n > 200000 || duration < h {
        return Err(invalid("fault grid or threshold"));
    }
    let expected = if matches!(
        mode,
        "cold" | "input_loss" | "restart" | "supply_loss" | "logic_loss" | "ground_loss"
    ) || nominal < lo - u
        || nominal > hi + u
    {
        "trip"
    } else if nominal > lo + u && nominal < hi - u {
        "normal"
    } else {
        "uncertain"
    };
    let ordinary = nominal + num(f, "error_v")?;
    let mut uncertain = false;
    let observed = match mode {
        "open" | "logic_loss" | "ground_loss" => {
            uncertain = true;
            nominal_in
        }
        "short" | "stuck_low" | "supply_loss" | "restart" => 0.,
        "stuck_high" => rail,
        "stuck_mid" => nominal_in,
        "exposure" | "deviation" | "clear_open" | "latch_stuck" | "oe_stuck" | "cold"
        | "input_loss" | "contact" | "ref_shift" | "pull_open" | "enable_open" => ordinary,
        _ => return Err(invalid("fault mode")),
    };
    let shift = real(f, "shift_v", 0.)?;
    let low = lo - corner * u + shift;
    let high = hi + corner * u + shift;
    let hyst = rf::nonnegative(d, "hysteresis_v")?;
    let delay = pos(s, "delay_s")? * (1. + corner * rf::nonnegative(d, "delay_spread")?);
    let rc = pos(s, "tau_s")?;
    let latch = pos(d, "latch_s")?;
    let oe = pos(d, "disable_s")?;
    let driver = pos(d, "driver_s")?;
    let pull = pos(d, "pull_ohm")?;
    let sink = pos(d, "sink_ohm")?;
    let line = pos(d, "line_f")?;
    let g0 = pos(d, "gate_v")?;
    let gtau = pos(d, "gate_f")? * pos(d, "gate_ohm")?;
    let threshold = pos(d, "gate_threshold_v")?;
    let l = pos(d, "load_h")?;
    let r = pos(d, "load_ohm")?;
    let ron = pos(d, "rds")?;
    let bus = rf::nonnegative(f, "bus_v")?;
    let mut current = rf::nonnegative(f, "current_a")?;
    let mut input = nominal_in;
    let mut clear = rail;
    let mut gate = g0;
    let mut comparator = false;
    let mut timer = 0.;
    let mut latched = mode == "cold";
    let mut held = 0.;
    let mut sense = None;
    let mut captured = if latched { Some(0.) } else { None };
    let mut off = None;
    let mut rows = vec![];
    let mut energy = 0.;
    let mut exposure = 0.;
    let mut peak = 0_f64;
    let mut power = 0_f64;
    let mut diode = 0.;
    let mut max_channel = 0_f64;
    let mut crossing = None;
    if delay < 0. || threshold >= g0 {
        return Err(invalid("timing"));
    }
    if latched {
        gate = 0.
    }
    let mut enabled = true;
    for j in 1..=n {
        let t = h * j as f64;
        let active = t - h < duration;
        let present = active && !(mode == "contact" && t > duration * 0.4);
        input = lp(input, if present { observed } else { nominal_in }, h, rc);
        let release = if comparator { hyst } else { 0. };
        if input < low + release || input > high - release {
            crossing.get_or_insert(t);
            timer += h;
            comparator = timer >= delay;
        } else {
            timer = 0.;
            comparator = false;
        }
        if comparator {
            sense.get_or_insert(t);
        }
        let shorted = comparator && mode != "clear_open";
        let a = if mode == "pull_open" { 0. } else { 1. / pull };
        let g = a + if shorted { 1. / sink } else { 0. };
        if g > 0. {
            clear = lp(clear, rail * a / g, h, line / g)
        } else {
            uncertain = true;
        }
        if clear < rail * 0.3 {
            held += h
        } else {
            held = 0.
        }
        if held >= latch && mode != "latch_stuck" {
            latched = true;
            captured.get_or_insert(t);
        }
        let inhibited = (mode != "oe_stuck" && captured.is_some_and(|s| t >= s + oe))
            || matches!(
                mode,
                "enable_open" | "input_loss" | "supply_loss" | "restart"
            );
        if inhibited {
            off.get_or_insert(t);
        }
        enabled = off.is_none_or(|x| t < x + driver);
        gate = lp(gate, if enabled { g0 } else { 0. }, h, gtau);
        let fraction = ((gate - threshold) / (g0 - threshold)).clamp(0., 1.);
        let volt = (1. - fraction) * bus + fraction * current * ron;
        let channel = current * fraction;
        max_channel = max_channel.max(channel);
        let p = volt * channel;
        if active {
            energy += p * h;
            exposure += bus * channel * h;
            diode += (current - channel) * 0.75 * h;
        }
        power = power.max(p);
        peak = peak.max(volt);
        current = lp(
            current,
            (if active { fraction * bus } else { 0. } - (1. - fraction) * 0.75)
                / (r + ron * fraction),
            h,
            l / (r + ron * fraction),
        )
        .max(0.);
        if gate < threshold {
            off.get_or_insert(t);
        }
        if wave {
            rows.push([
                t,
                input,
                clear,
                f64::from(latched),
                f64::from(enabled),
                gate,
                channel,
                volt,
                current,
                energy,
                0.5 * l * current * current,
            ]);
        }
    }
    let shutdown = off.map(|t| {
        if mode == "cold" {
            0.
        } else {
            t + driver + gtau * (g0 / threshold).ln()
        }
    });
    let deadline = pos(f, "deadline_s")?;
    let limit = pos(f, "max_j")?;
    let timely = shutdown.is_some_and(|x| x <= duration.min(deadline));
    let outcome = if uncertain || expected == "uncertain" {
        "UNKNOWN"
    } else if (expected == "trip" && (!timely || energy > limit))
        || (expected == "normal" && off.is_some())
    {
        "FAIL"
    } else {
        "PASS"
    };
    let risk = if uncertain {
        "power or floating input undefined"
    } else if outcome == "FAIL" {
        "incorrect state, deadline or stress"
    } else {
        "unvalidated propagation, dynamic SOA, thermal path and rearm"
    };
    let mut v = json!({"id":string(f,"id")?,"object":s["object"],"channel":s["id"],"mode":mode,"condition":f,"domain":f["domain"],"expected":expected,"threshold_s":crossing,"detected_s":sense,"capture_s":captured,"inhibit_s":off,"gate_off_s":shutdown,"latched":latched,"enabled":enabled,"overlap_j":energy,"exposure_j":exposure,"freewheel_j":diode,"remaining_j":0.5*l*current*current,"peak_v":peak,"peak_a":max_channel,"peak_w":power,"direct":if uncertain{Value::Null}else{json!(observed)},"path":s["path"],"common":f["affected"],"effect":if latched{"arm required"}else if enabled{"drive retained"}else{"inhibited"},"conditional":outcome,"residual":risk,"qualification":if outcome=="FAIL"{"FAIL"}else{"BLOCKED"},"junction_c":null});
    if wave {
        v["wave"] = json!(rows)
    }
    Ok(v)
}
fn cases(q: &Value) -> V {
    let sensors = list(&q["chain"], "detectors", 128)?;
    let d = &q["dynamics"];
    let steps = pos(d, "step_s")?;
    let tail = pos(d, "recovery_s")?;
    let mut names = BTreeSet::new();
    for s in sensors {
        if !names.insert(string(s, "id")?) {
            return Err(invalid("duplicate detector"));
        }
    }
    let mut ids = BTreeSet::new();
    let mut stats = BTreeMap::new();
    let mut results = vec![];
    let mut budget = 0.;
    let mut common = vec![];
    for f in list(q, "cases", 8192)? {
        let id = string(f, "id")?;
        if !ids.insert(id) {
            return Err(invalid("duplicate case"));
        }
        let key = string(f, "channel")?;
        let s = sensors
            .iter()
            .find(|x| x["id"] == key)
            .ok_or("E_DETECTOR")?;
        let detail = q["traces"].as_array().is_some_and(|a| a.contains(&f["id"]));
        budget += (pos(f, "duration_s")? + tail) / steps * if detail { 24. } else { 1. };
        if budget > 25e6 {
            return Err(invalid("fault simulation budget"));
        }
        let v = transient(q, f, s, detail)?;
        *stats
            .entry(string(&v, "conditional")?.to_owned())
            .or_insert(0usize) += 1;
        results.push(v)
    }
    for x in q["shared"].as_array().into_iter().flatten() {
        let k = string(x, "object")?;
        let affected = sensors
            .iter()
            .filter(|s| {
                s["path"]
                    .as_array()
                    .is_some_and(|p| p.iter().any(|z| z == k))
            })
            .map(|s| &s["id"])
            .collect::<Vec<_>>();
        if affected.len() >= 2 {
            common.push(json!({"object":k,"channels":affected,"risk":x["risk"],"status":"BLOCKED"}))
        }
    }
    let head = json!({"ok":true,"cases":results.len(),"common":common.len(),"counts":stats,"qualified":false,"scope":"Offline reduced RC, delayed latch, effective gate and RL freewheel. No fault-rate or functional safety claim."});
    Ok(
        json!({"ok":true,"summary":head,"rows":results,"common":common,"sources":q["sources"],"columns":["s","input_v","clear_v","latched","drive","gate_v","switch_a","switch_v","winding_a","heat_j","inductor_j"]}),
    )
}
pub(super) fn execute(q: &Value) -> V {
    let v = if q["op"] == "rating_audit" {
        rating(q)?
    } else {
        cases(q)?
    };
    Ok(if q["detail"] == true {
        v
    } else {
        v["summary"].clone()
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn no_soa_extrapolation() {
        let q = json!({"soa":[{"s":1e-5,"va":[[1,40],[100,4]]},{"s":1e-3,"va":[[1,10],[100,1]]}]});
        assert!(soa(&q, 101., 1e-4).unwrap().is_none());
        assert!(soa(&q, 10., 1e-6).unwrap().is_none());
        assert!((soa(&q, 10., 1e-4).unwrap().unwrap() - 20. / 10f64.sqrt()).abs() < 1e-10);
    }
}
