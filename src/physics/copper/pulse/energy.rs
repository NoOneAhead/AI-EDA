//! Multirate board boundaries. No command generation or implicit source sink.
use super::*;
use std::collections::BTreeMap;

fn storage(q: &Value) -> V {
    let v0 = pos(q, "initial_v")?;
    let c = pos(q, "cap_f")?;
    let r = rf::nonnegative(q, "esr")?;
    let stop = pos(q, "max_v")?;
    let reverse = q["reverse_block"] == true;
    let sink = rf::nonnegative(q, "supply_sink_w")?;
    if q["reverse_block"].as_bool().is_none() || reverse && sink > 0. {
        return Err(invalid("inconsistent reverse path"));
    }
    let step = pos(q, "step_s")?;
    let mut v = v0;
    let mut peak = v;
    let mut sum = 0.;
    let mut loss = 0.;
    let mut absorbed = 0.;
    let mut brake = 0.;
    let mut peak_i = 0_f64;
    let mut t = 0.;
    let mut rows = vec![];
    let mut budget = 0;
    let mut sq = 0.;
    for pulse in list(q, "pulses", 4096)? {
        let dur = pos(pulse, "s")?;
        let n = (dur / step).ceil().max(1.) as usize;
        if n > 2_000_000 - budget {
            return Err(invalid("storage grid"));
        }
        budget += n;
        let h = dur / n as f64;
        let p = num(pulse, "j")? / dur;
        for j in 0..n {
            let source = sink.min((p + (v * v - v0 * v0) * 0.5 * c / h).max(0.));
            let resistor = if let Some(b) = q.get("brake") {
                let on = rf::nonnegative(b, "threshold_v")?;
                let cap = pos(b, "max_w")?;
                if v > on {
                    (v * v / pos(b, "ohm")?)
                        .min(cap)
                        .min((p - source + (v * v - on * on) * 0.5 * c / h).max(0.))
                } else {
                    0.
                }
            } else {
                0.
            };
            let net = p - source - resistor;
            // Midpoint terminal power balances capacitor energy exactly.
            let z = r + h / (2. * c);
            let discr = v * v + 4. * z * net;
            if discr < 0. {
                return Err(invalid("storage collapse"));
            }
            let i = 2. * net / (v + discr.sqrt());
            let u = v + z * i;
            peak_i = peak_i.max(i.abs());
            peak = peak.max(u);
            sq += i * i * h;
            v += i * h / c;
            if !v.is_finite() || v <= 0. {
                return Err(invalid("depleted capacitor"));
            }
            peak = peak.max(v);
            sum += p * h;
            loss += i * i * r * h;
            absorbed += source * h;
            brake += resistor * h;
            t += h;
            if q["detail"] == true && (j == n - 1 || j % (n / 64).max(1) == 0) && rows.len() < 50000
            {
                rows.push([t, u, v, i, source, resistor]);
            }
        }
    }
    let delta = 0.5 * c * (v * v - v0 * v0);
    let residual = (sum - loss - absorbed - brake - delta).abs();
    let ok = residual <= 1e-8 * (1. + sum.abs());
    let head = json!({"ok":ok,"status":if !ok{"UNKNOWN"}else if peak>stop{"FAIL"}else{"PASS"},"peak_v":peak,"end_v":v,"margin_v":stop-peak,"start_j":0.5*c*v0*v0,"delta_j":delta,"input_j":sum,"esr_j":loss,"sink_j":absorbed,"brake_j":brake,"residual_j":residual,"peak_a":peak_i,"rms_a":(sq/t).sqrt(),"steps":budget});
    Ok(
        json!({"ok":ok,"summary":head,"columns":["s","terminal_v","cap_v","a","supply_w","brake_w"],"trace":rows,"scope":"Constant power pulses at DC terminals. Conditional sink limits, no guaranteed brake or capacitor rating."}),
    )
}

fn aux(q: &Value) -> V {
    let root = string(q, "source")?;
    let mut rails = BTreeMap::from([(root, pos(q, "source_v")?)]);
    let mut loads = BTreeMap::from([(root, [0_f64; 3])]);
    let mut times = BTreeMap::from([(root, 0_f64)]);
    let mut order = vec![];
    for x in list(q, "rails", 256)? {
        let id = string(x, "id")?;
        let parent = string(x, "parent")?;
        if !rails.contains_key(parent) || rails.insert(id, pos(x, "v")?).is_some() {
            return Err(invalid("ordered unique supply tree"));
        }
        let rise = pos(x, "ramp_s")?;
        times.insert(id, times[parent] + rise);
        let mut a = [0., 0., rf::nonnegative(x, "cap_f")? * rails[id] / rise];
        for load in list(x, "loads", 256)? {
            let i = rf::nonnegative(load, "mean_a")?;
            let p = rf::nonnegative(load, "peak_a")?;
            if i > p {
                return Err(invalid("peak < average"));
            }
            a[0] += i;
            a[1] += p;
            a[2] += i;
        }
        loads.insert(id, a);
        order.push((id, parent, x));
    }
    let mut rows = vec![];
    let mut headroom = f64::INFINITY;
    let mut watts = 0.;
    let mut worst = "";
    for (id, parent, x) in order.into_iter().rev() {
        let vin = rails[parent];
        let v = rails[id];
        let eff = if x["linear"] == true {
            v / vin
        } else {
            pos(x, "eff")?
        };
        if eff > 1. {
            return Err(invalid("efficiency"));
        }
        let i = loads[id];
        let iq = rf::nonnegative(x, "iq_a")?;
        let draw = i.map(|z| z * v / eff / vin + iq);
        for (j, u) in draw.into_iter().enumerate() {
            loads.get_mut(parent).unwrap()[j] += u
        }
        let peak = i[1].max(i[2]);
        let drop = rf::nonnegative(x, "path_ohm")? * peak;
        let sag = rf::nonnegative(x, "ripple_pp_v")? / 2. + drop;
        let margin = pos(x, "limit_a")? - peak;
        let w = (1. / eff - 1.) * i[0] * v + iq * vin;
        if margin < headroom {
            headroom = margin;
            worst = id
        }
        watts += w;
        let ok = vin >= pos(x, "min_input_v")?
            && vin <= pos(x, "max_input_v")?
            && margin >= 0.
            && v - sag >= pos(x, "min_v")?;
        rows.push(json!({"id":id,"mpn":x["mpn"],"parent":parent,"mean_a":i[0],"peak_a":i[1],"start_a":i[2],"margin_a":margin,"min_v":v-sag,"drop_v":drop,"loss_w":w,"ready_s":times[id],"ok":ok}));
    }
    let pass = rows.iter().all(|x| x["ok"] == true);
    let head = json!({"ok":true,"status":if pass{"PASS"}else{"FAIL"},"worst":worst,"margin_a":headroom,"source_a":loads[root],"loss_w":watts,"ready_s":times.values().copied().fold(0.,f64::max)});
    Ok(
        json!({"ok":true,"summary":head,"rails":rows,"scope":"Coincident load envelopes, triangular startup current approximated by mean C*dV/dt, ripple and line resistance bounds; no control-loop model"}),
    )
}

fn series(q: &Value) -> V {
    let l = pos(q, "load_h")?;
    let r = pos(q, "load_ohm")?;
    let bus = pos(q, "bus_v")?;
    let target = pos(q, "threshold_a")?;
    let tol = rf::nonnegative(q, "tolerance_a")?;
    let mut i: [f64; 3] =
        serde_json::from_value(q["initial_a"].clone()).map_err(|_| invalid("initial current"))?;
    if i.iter().sum::<f64>().abs() > 1e-8 {
        return Err(invalid("floating neutral"));
    }
    let peak0 = i.map(f64::abs);
    let mut peak = peak0;
    let mut sq = [0.; 3];
    let mut harmonic = [[0.; 2]; 3];
    let mut elapsed = 0.;
    let mut kcl = 0_f64;
    let mut trace = vec![];
    let mut stress = [0.; 3];
    let mut dwell = [0.; 3];
    let mut periods = vec![];
    let mut work = 0.;
    let mut energy = 0.;
    let mut emf_work = 0.;
    let mut changes = 0usize;
    let mut min = i;
    let mut max = i;
    let freq = pos(q, "fundamental_hz")?;
    let segments = list(q, "cycles", 25000)?;
    for cycle in segments {
        let mut local = [0.; 3];
        let mut duration = 0.;
        for f in list(cycle, "segments", 32)? {
            let dt = pos(f, "s")?;
            let u: [f64; 3] =
                serde_json::from_value(f["terminal_v"].clone()).map_err(|_| invalid("terminal"))?;
            let e: [f64; 3] =
                serde_json::from_value(f["emf_v"].clone()).map_err(|_| invalid("EMF"))?;
            if u.iter().any(|z| *z < 0. || *z > bus) || e.iter().any(|z| z.abs() > 1e6) {
                return Err(invalid("source range"));
            }
            let neutral = (u.iter().sum::<f64>() - e.iter().sum::<f64>()) / 3.;
            let tau = l / r;
            let decay = -(-dt / tau).exp_m1();
            let phase = 2. * std::f64::consts::PI * freq * (elapsed + 0.5 * dt);
            for j in 0..3 {
                let start = i[j];
                let inf = (u[j] - e[j] - neutral) / r;
                let diff = start - inf;
                i[j] = start - diff * decay;
                let int = inf * dt + diff * tau * decay;
                let integral = inf * inf * dt
                    + 2. * inf * diff * tau * decay
                    + diff * diff * tau * 0.5 * decay * (2. - decay);
                let p = start.abs().max(i[j].abs());
                if p > peak[j] {
                    peak[j] = p
                }
                min[j] = min[j].min(i[j]);
                max[j] = max[j].max(i[j]);
                local[j] += integral;
                sq[j] += integral;
                work += int * u[j];
                emf_work += int * e[j];
                energy += integral * r;
                harmonic[j][0] += int * phase.cos();
                harmonic[j][1] += int * phase.sin();
                if start * i[j] >= 0.
                    && start.abs().min(i[j].abs()) >= target - tol
                    && p <= target + tol
                {
                    dwell[j] += dt;
                } else {
                    dwell[j] = 0.;
                }
                if dwell[j] > stress[j] {
                    stress[j] = dwell[j]
                }
            }
            changes += 1;
            elapsed += dt;
            duration += dt;
            kcl = kcl.max(i.iter().sum::<f64>().abs());
            if q["segments"] == true {
                trace.push([elapsed, i[0], i[1], i[2], neutral, energy]);
            }
        }
        periods.push(
            json!({"end_s":elapsed,"end_a":i,"rms_a":local.map(|v|(v.max(0.)/duration).sqrt())}),
        );
    }
    let delta =
        l * 0.5 * (i.iter().map(|v| v * v).sum::<f64>() - peak0.iter().map(|v| v * v).sum::<f64>());
    let residual = (work - emf_work - energy - delta).abs();
    if !elapsed.is_finite() || !residual.is_finite() {
        return Err(invalid("electrical range"));
    }
    let ok = kcl < 1e-7 && residual < 1e-7 * (1. + work.abs());
    let cycles = elapsed * freq;
    let integer_periods = cycles >= 1. - 1e-10 && (cycles - cycles.round()).abs() < 1e-8;
    let head = json!({"ok":ok,"seconds":elapsed,"segments":changes,"kcl_a":kcl,"peak_a":peak,"min_a":min,"max_a":max,"rms_a":sq.map(|v|(v.max(0.)/elapsed).sqrt()),"fundamental_rms_a":integer_periods.then(||harmonic.map(|x|2_f64.sqrt()*x[0].hypot(x[1])/elapsed)),"continuous_dwell_s":stress,"source_j":work,"resistor_j":energy,"emf_j":emf_work,"delta_j":delta,"residual_j":residual});
    Ok(
        json!({"ok":ok,"summary":head,"cycles":periods,"trace":trace,"scope":"Exact held-voltage star RL segments. Fundamental projection uses midpoint phase. No switch or semiconductor loss inference."}),
    )
}
pub(super) fn execute(q: &Value) -> V {
    let v = match string(q, "op")? {
        "power_tree" => aux(q),
        "regeneration" => storage(q),
        "electrical_record" => series(q),
        _ => Err(invalid("boundary")),
    }?;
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
    fn blocked_sources_cannot_absorb() {
        let mut q = json!({"initial_v":10,"max_v":15,"cap_f":0.01,"esr":0,"reverse_block":true,"supply_sink_w":2,"step_s":1e-5,"pulses":[{"s":0.01,"j":0.22}]});
        assert!(storage(&q).is_err());
        q["supply_sink_w"] = json!(0);
        let v = storage(&q).unwrap();
        assert!((v["summary"]["end_v"].as_f64().unwrap() - 12.).abs() < 1e-11);
    }
    #[test]
    fn neutral_cancels_common_mode() {
        let q = json!({"load_h":0.001,"load_ohm":0.3,"bus_v":25,"threshold_a":2,"tolerance_a":0,"initial_a":[0,0,0],"fundamental_hz":50,"cycles":[{"segments":[{"s":0.02,"terminal_v":[24,24,24],"emf_v":[1,1,1]}]}]});
        assert_eq!(
            series(&q).unwrap()["summary"]["peak_a"],
            json!([0., 0., 0.])
        );
    }
}
