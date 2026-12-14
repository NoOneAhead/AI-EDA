//! Offline small-signal acquisition. The high impedance sense taps do not
//! load the power network. Differential and common-mode pickup are distinct.
use super::*;
use three::Row;
#[derive(Clone, Copy)]
struct Chain {
    input: f64,
    amp: f64,
    output: f64,
    hold: f64,
    recover: f64,
}
struct Filter {
    ri: f64,
    ti: f64,
    ro: f64,
    co: f64,
    sw: f64,
    hold: f64,
    amp: f64,
    slew: f64,
    rail: f64,
    over: f64,
}
fn follow(x: f64, to: f64, dt: f64, tau: f64) -> f64 {
    if tau == 0. {
        to
    } else {
        x + (to - x) * -(-dt / tau).exp_m1()
    }
}
impl Filter {
    // Exact held-source flow for the connected two-capacitor RC subsystem.
    fn acquire(&self, z: &mut Chain, dt: f64, track: bool) {
        if !track {
            z.output = follow(z.output, z.amp, dt, self.co * self.ro);
            return;
        }
        if self.co == 0. {
            z.hold = follow(z.hold, z.amp, dt, (self.ro + self.sw) * self.hold);
            z.output = (self.sw * z.amp + self.ro * z.hold) / (self.ro + self.sw);
            return;
        }
        let a = 1. / (self.ro * self.co);
        let b = 1. / (self.sw * self.co);
        let d = 1. / (self.sw * self.hold);
        let trace = a + b + d;
        let gap = ((a + b - d).powi(2) + 4. * b * d).sqrt();
        let hi = (trace + gap) / 2.;
        let lo = a * d / hi;
        let e = (-hi * dt).exp();
        let t = ((-lo * dt).exp() - e) / gap;
        let x = z.output - z.amp;
        let y = z.hold - z.amp;
        z.output = z.amp + e * x + t * ((hi - a - b) * x + b * y);
        z.hold = z.amp + e * y + t * (d * x + (hi - d) * y)
    }
    fn step(&self, z: &mut Chain, diff: f64, gain: f64, ref_v: f64, h: f64, track: bool) -> bool {
        z.input = follow(z.input, diff, h, self.ti);
        let raw = ref_v + z.input * gain;
        let clipped = raw.clamp(0.05, self.rail);
        let hit = clipped != raw;
        if hit {
            z.recover = self.over
        } else {
            z.recover = (z.recover - h).max(0.)
        }
        let next = follow(z.amp, clipped, h, self.amp + z.recover);
        z.amp += (next - z.amp).clamp(-h * self.slew, h * self.slew);
        self.acquire(z, h, track);
        hit
    }
    fn bandwidth(&self) -> f64 {
        let mut lo = 0.;
        let mut hi = 1e8;
        for _ in 0..52 {
            let f = 0.5 * (lo + hi);
            let w = 2. * PI * f;
            let gain = (1. + (w * self.ti).powi(2))
                * (1. + (w * self.amp).powi(2))
                * ((1. - w * w * self.ro * self.co * self.sw * self.hold).powi(2)
                    + (w * (self.ro * (self.co + self.hold) + self.sw * self.hold)).powi(2));
            if gain > 2. { hi = f } else { lo = f }
        }
        lo
    }
}
struct Pickup {
    m: [f64; 9],
    r: f64,
}
pub(super) fn targets(m: &Value, stop: f64) -> Res<Vec<f64>> {
    let t: Vec<f64> =
        serde_json::from_value(m["samples_s"].clone()).map_err(|_| invalid("samples_s"))?;
    if t.is_empty()
        || t.len() > 512
        || t.iter().any(|&x| x <= 0. || x > stop)
        || t.windows(2).any(|w| w[1] <= w[0])
    {
        return Err(invalid("ordered ADC times within record"));
    }
    Ok(t)
}
fn measure(
    q: &Value,
    rows: &[Row],
    u: &Pickup,
    phase: usize,
    corner: &Value,
    filter: &Filter,
    detail: bool,
) -> V {
    let m = &q["monitor"];
    let b = &m["boundary"];
    let a = &m["amp"];
    let sh = &m["shunt"];
    let leg = &q["phases"][phase];
    let sensor = leg["instrument"].as_str();
    let inline = matches!(sensor, Some("inline" | "hall"));
    let hall = sensor == Some("hall");
    let base = 4 + phase * 10;
    let nominal = pos(sh, "r")?;
    if (nominal - pos(q, "shunt_ohm")?).abs() > 1e-12 {
        return Err(invalid("sensor and circuit shunt mismatch"));
    }
    let gain0 = pos(a, "gain")?;
    let temp = real(q, "temp_c", 25.)? - 25.;
    let sign = real(corner, "corner", 0.)?;
    if sign.abs() > 1. {
        return Err(invalid("corner sign"));
    }
    let gain = gain0
        * (1.
            + sign
                * (rf::nonnegative(a, "gain_limit")?
                    + temp.abs() * real(a, "gain_ppm", 0.)? * 1e-6));
    let r = nominal
        * (1. + sign * rf::nonnegative(sh, "tolerance")?)
        * (1. + temp * num(sh, "ppm")? * 1e-6);
    let vref = num(b, "ref_v")?;
    let adc = pos(b, "adc_v")?;
    let lsb = adc / 2f64.powi(count(b, "bits", 12, 24)? as i32);
    let budget = pos(b, "acquisition_us")? * 1e-6;
    let min_window = pos(m, "window_us")? * 1e-6;
    let clamp = pos(m, "clamp_v")?;
    let c = rf::nonnegative(m, "coupling_pf")?
        * 1e-12
        * positive(real(corner, "pickup_scale", 1.)?, "pickup")?;
    let cm_fraction = rf::nonnegative(m, "cm_fraction")?;
    let shunt_l = pos(q, "shunt_h")?;
    let dc = if hall {
        0.
    } else {
        10f64.powf(-num(a, "cmrr_db")? / 20.)
    };
    let (vmin, vmax) = (real(a, "cm_min_v", -1e6)?, real(a, "cm_max_v", 1e6)?);
    if vmin >= vmax {
        return Err(invalid("common mode range"));
    }
    let mut outside = 0usize;
    let hf = if hall {
        0.
    } else {
        10f64.powf(-num(m, "cm_hf_db")? / 20.)
    };
    let pole = 1. / (2. * PI * pos(m, "cm_pole_hz")?);
    let offset = sign
        * (rf::nonnegative(a, "offset_limit_v")?
            + rf::nonnegative(a, "drift_v_c")? * temp.abs()
            + rf::nonnegative(a, "bias_abs_a")? * u.r);
    let ref_bias = sign
        * (rf::nonnegative(b, "ref_error_v")?
            + rf::nonnegative(m, "ref_ohm")? * rf::nonnegative(a, "bias_abs_a")?);
    let noise = rf::nonnegative(m, "ref_noise_v")?;
    let freq = pos(m, "ref_hz")?;
    let events = events(q)?;
    let last = *events.last().ok_or("E_EDGE missing commutation")?;
    if m.get("samples_s").is_none() && last + budget > rows.last().ok_or("E_WAVE")?[0] {
        return Err(invalid("incomplete acquisition"));
    }
    let mut cm_lp = rows[0][base + 1] * r * 0.5;
    if inline {
        cm_lp += rows[0][base] - rows[0][2];
    }
    let init = r * rows[0][base + 1] + offset + dc * cm_lp;
    let x = vref + ref_bias + gain * init;
    let mut z = Chain {
        input: init,
        amp: x,
        output: x,
        hold: num(m, "adc_reset_v")?,
        recover: 0.,
    };
    let mut clean = z;
    let mut wave = vec![];
    let mut maxima = [0_f64; 8];
    let mut hits = 0;
    let mut clamps = 0;
    let mut windows = vec![];
    let (mut start, mut first, mut next, mut origin) = (None, None, 0, 0.);
    let mut final_ok = None;
    let mut deadline = None;
    let mut common_min = f64::INFINITY;
    let mut common_max = f64::NEG_INFINITY;
    let stop = rows.last().unwrap()[0];
    let periodic = q["op"] == "periodic" && q["pss"]["method"] != "window";
    let requested = if m.get("samples_s").is_some() {
        targets(m, stop)?
    } else {
        vec![]
    };
    let mut samples = vec![];
    let mut covered = 0.;
    let mut observable_s = 0.;
    let mut first_cont = None;
    let mut closure = 0_f64;
    let mut last_chain = [[0.; 6]; 2];
    let mut first_adc = None;
    let mut width = 0_f64;
    let mut min_width = f64::INFINITY;
    let mut longest = 0_f64;
    let passes = if periodic { 6 } else { 1 };
    for pass in 0..passes {
        let final_pass = pass + 1 == passes;
        if pass > 0 {
            next = 0;
            origin = 0.;
            start = None;
            first = None;
        }
        for pair in rows.windows(2) {
            let (p, t) = (&pair[0], &pair[1]);
            let dt = t[0] - p[0];
            let tracking = (next > 0 || pass > 0)
                && (requested.is_empty() || p[0] < origin + budget && next > 0);
            let i = t[base + 1];
            let current = 0.5 * (i + p[base + 1]);
            let cm = current * r * 0.5
                + t[2] * cm_fraction
                + if inline {
                    t[base] - t[2]
                } else if sensor == Some("bus") {
                    t[1] - t[2]
                } else {
                    0.
                };
            let in_range = (vmin..=vmax).contains(&cm);
            outside += usize::from(final_pass && !in_range);
            common_min = common_min.min(cm);
            common_max = common_max.max(cm);
            cm_lp = follow(cm_lp, cm, dt, pole);
            let cm_fast = (hf - dc) * (cm - cm_lp);
            let mut induced = 0.;
            for (j, &coupling) in u.m.iter().enumerate() {
                let k = 4 + 10 * (j / 3) + 3 + j % 3;
                induced -= coupling * (t[k] - p[k]) / dt
            }
            if hall {
                induced = 0.;
            }
            let capacitive = if hall {
                0.
            } else {
                (filter.ri + pos(m, "source_ohm")?) * c * (t[base] - p[base]) / dt
            };
            let spike = if hall {
                0.
            } else {
                shunt_l * (i - p[base + 1]) / dt
            };
            let physical = current * r + induced + capacitive + spike;
            let limited = physical.clamp(-clamp, clamp);
            clamps += usize::from(final_pass && limited != physical);
            let ref_v = vref
                + ref_bias
                + noise * (2. * PI * freq * (t[0] - (passes - 1 - pass) as f64 * stop)).sin();
            let bias = offset + dc * cm;
            let sat = filter.step(&mut z, limited + bias + cm_fast, gain, ref_v, dt, tracking);
            hits += usize::from(final_pass && sat);
            filter.step(
                &mut clean,
                current * r + bias,
                gain,
                vref + ref_bias,
                dt,
                tracking,
            );
            while next < events.len() && events[next] <= t[0] + 1e-19 {
                if next > 0 && final_pass {
                    windows.push(json!({"event_s":origin,"until_s":events[next],"ongoing_s":start,"first_valid_s":first}))
                }
                origin = events[next];
                next += 1;
                start = None;
                first = None;
                z.hold = num(m, "adc_reset_v")?;
                clean.hold = z.hold
            }
            if !final_pass {
                continue;
            }
            let desired = vref + ref_bias + gain * (i * r + bias);
            let err = z.hold - desired;
            let digital = ((z.hold / lsb).floor().clamp(0., adc / lsb - 1.) + 0.5) * lsb;
            let total = (digital - vref) / (gain0 * nominal) - i;
            let switch = z.hold - clean.hold;
            let continuous =
                err.abs() <= lsb / 2. && z.recover == 0. && z.hold >= 0. && z.hold <= adc;
            if !requested.is_empty() {
                let low = t[base + 6] >= 4.5 && t[base + 7] < 1.;
                let observable = in_range
                    && match sensor {
                        Some("inline" | "hall") => true,
                        Some("absent" | "bus") => false,
                        _ => low && (i + t[base + 2]).abs() <= pos(m, "observable_a")?,
                    };
                let available = next > 0 && t[0] <= origin + budget + 1e-18;
                if observable {
                    observable_s += dt;
                }
                if available && observable && continuous && tracking {
                    let begin = *first_cont.get_or_insert(t[0]);
                    width = t[0] - begin;
                    if width + 1e-18 >= min_window {
                        if first_adc.is_none() {
                            first_adc = Some(begin - origin)
                        }
                        covered += dt;
                        longest = longest.max(width)
                    }
                } else {
                    if width >= min_window {
                        min_width = min_width.min(width)
                    }
                    width = 0.;
                    first_cont = None;
                }
                if let Some(&wanted) = requested.get(samples.len())
                    && t[0] + 1e-18 >= wanted
                {
                    if (t[0] - wanted).abs() > 1e-17 {
                        return Err(invalid("sample point missing from time grid"));
                    }
                    let status = if !observable {
                        "unobservable"
                    } else if !available {
                        "outside_acquisition"
                    } else if z.recover > 0. {
                        "overload"
                    } else if (z.amp - desired).abs() > lsb / 2. {
                        "amplifier"
                    } else if !continuous || width + 1e-18 < min_window {
                        "adc_settling"
                    } else {
                        "valid"
                    };
                    let valid =
                        continuous && available && observable && width + 1e-18 >= min_window;
                    samples.push(json!({"time_s":wanted,"origin_s":origin,"phase_a":t[base+2],"shunt_a":i,"direction":t[base+2].signum(),"observable":observable,"differential_v":physical,"common_v":cm,"input_v":z.input,"amplifier_v":z.amp,"adc_v":z.output,"hold_v":z.hold,"code":(digital/lsb).floor() as u64,"interference_v":switch,"gain_v":i*nominal*(gain-gain0),"drift_v":gain*(i*nominal*(1.+sign*rf::nonnegative(sh,"tolerance")?)*temp*num(sh,"ppm")?*1e-6+sign*rf::nonnegative(a,"drift_v_c")?*temp.abs()),"settling_lsb":err/lsb,"phase_error_a":(digital-vref)/(gain0*nominal)+t[base+2],"width_s":width,"valid":valid,"status":if valid{"valid"}else{status}}));
                    if let Some(kind) = sensor {
                        let value = samples.last_mut().unwrap();
                        let k = gain0 * nominal;
                        let delta = gain * i * (r - nominal);
                        let tol = i * gain * nominal * sign * rf::nonnegative(sh, "tolerance")?;
                        let vtemp = sign * rf::nonnegative(a, "drift_v_c")? * temp.abs();
                        value["budget_a"] = json!({"path":i+t[base+2],"gain":i*nominal*(gain-gain0)/k,"shunt":tol/k,"offset":gain*(offset-vtemp)/k,"drift":(delta-tol+gain*vtemp)/k,"common":gain*dc*cm/k,"reference":ref_bias/k,"clean_settling":(clean.hold-desired)/k,"interference":switch/k,"adc":(digital-z.hold)/k});
                        value["instant_v"] = json!({"magnetic":induced,"capacitive":capacitive,"cm_hf":cm_fast,"shunt_l":spike,"reference":ref_v,"settling":err});
                        value["instrument"] = json!(kind);
                        value["direct"] = json!(match kind {
                            "absent" => "none",
                            "bus" => "input current",
                            "low" => "low branch",
                            _ => "negative phase current",
                        });
                    }
                }
            }
            if next > 0 {
                if continuous {
                    start.get_or_insert(t[0]);
                } else {
                    start = None;
                }
            }
            if let Some(s) = start
                && t[0] - s >= min_window
                && first.is_none()
            {
                first = Some(s)
            }
            if t[0] >= last {
                for (v, n) in maxima.iter_mut().zip([
                    switch,
                    induced,
                    spike,
                    capacitive,
                    cm_fast,
                    z.output - z.hold,
                    z.amp - clean.amp,
                    z.output - clean.output,
                ]) {
                    *v = v.max(n.abs())
                }
                if let Some(s) = start
                    && t[0] - s >= min_window
                    && s <= last + budget
                    && final_ok.is_none()
                {
                    final_ok = Some(s - last)
                }
                if t[0] <= last + budget {
                    deadline = Some(
                        json!({"t_s":t[0],"actual_a":i,"phase_a":t[base+2],"phase_error_a":(digital-vref)/(gain0*nominal)+t[base+2],"low_gate_v":t[base+6],"high_gate_v":t[base+7],"hold_v":z.hold,"error_lsb":err/lsb,"switch_v":switch,"total_a":total,"static_a":(desired-vref)/(gain0*nominal)-i,"quantization_v":digital-z.hold,"gain_term_v":i*nominal*(gain-gain0),"shunt_term_v":i*(r-nominal)*gain,"offset_v":gain*offset,"cm_v":gain*dc*cm,"reference_v":ref_bias,"clean_settle_v":clean.hold-desired,"valid":continuous}),
                    )
                }
            }
            if detail {
                wave.push([
                    t[0],
                    i,
                    physical,
                    cm,
                    z.input,
                    z.amp,
                    z.output,
                    z.hold,
                    total,
                    switch,
                    err / lsb,
                    induced,
                    spike,
                    capacitive,
                    ref_v,
                ])
            }
        }
        let now = [z.input, z.amp, z.output, z.hold, z.recover, cm_lp];
        if final_pass && periodic {
            closure = now
                .iter()
                .zip(last_chain[pass % 2])
                .map(|(x, y)| (x - y).abs())
                .fold(0., f64::max)
        }
        last_chain[pass % 2] = now;
    }
    windows.push(json!({"event_s":origin,"until_s":rows.last().unwrap()[0],"ongoing_s":start,"first_valid_s":first}));
    let end = deadline.ok_or("E_SAMPLE resolution")?;
    let mut v = json!({"phase":phase,"peak_v":maxima[0],"inductive_v":maxima[1],"shunt_spike_v":maxima[2],"capacitive_v":maxima[3],"hf_cm_v":maxima[4],"kick_v":maxima[5],"amp_v":maxima[6],"output_v":maxima[7],"cm_range_v":[common_min,common_max],"clipped_steps":clamps,"overload_steps":hits,"first_window_s":final_ok,"deadline":end,"met":final_ok.is_some()&&end["valid"]==true,"lsb_v":lsb});
    if sensor.is_some() {
        v["outside_cm_steps"] = json!(outside);
    }
    if !requested.is_empty() {
        if width >= min_window {
            min_width = min_width.min(width)
        }
        let valid = samples.iter().filter(|s| s["valid"] == true).count();
        if samples.len() != requested.len() {
            return Err(invalid("missing scheduled ADC sample"));
        }
        v["met"] = json!(valid == requested.len());
        v["schedule"] = json!({"points":samples,"valid":valid,"first_s":first_adc,"unobservable_s":stop-observable_s,"coverage":covered/stop,"min_window_s":min_width,"max_window_s":longest,"warmup_records":passes-1,"chain_end_change":closure})
    }
    if detail {
        v["trace"] = json!(wave);
        v["windows"] = json!(windows)
    }
    Ok(v)
}
pub(super) type Strap = (usize, String, f64, usize);
pub(super) fn run(q: &Value, rows: &[Row], field: &Value, ids: &[usize], straps: &[Strap]) -> V {
    let m = &q["monitor"];
    let a = &m["amp"];
    let corners = list(m, "corners", 64)?;
    let filters = list(m, "filters", 16)?;
    if rows.len() * filters.len() * corners.len() > 24_000_000 {
        return Err("E_LIMIT sampling budget".into());
    }
    let mut pickup = vec![];
    for &id in ids {
        let mut mutual = [0.; 9];
        for (x, (j, _, _, _)) in mutual.iter_mut().zip(straps) {
            *x = field["l_h"][id][*j].as_f64().ok_or("E_SENSOR basis")?
        }
        pickup.push(Pickup {
            m: mutual,
            r: field["r_ohm"][id][id].as_f64().ok_or("E_SENSOR copper")?,
        })
    }
    let mut results = vec![];
    let mut winner = None;
    let mut cost = f64::INFINITY;
    let mut traces = vec![];
    for (j, f) in filters.iter().enumerate() {
        let ri = rf::nonnegative(f, "rin_ohm")?;
        let filter = Filter {
            ri,
            ti: (2. * ri + pos(m, "source_ohm")?) * rf::nonnegative(f, "cin_f")?,
            ro: pos(m, "rout")? + rf::nonnegative(f, "rout_ohm")?,
            co: rf::nonnegative(f, "cout_f")?,
            sw: pos(m, "ron")?,
            hold: pos(m, "adc_pf")? * 1e-12,
            amp: 1. / (2. * PI * pos(a, "bw_hz")?),
            slew: pos(a, "slew_v_us")? * 1e6,
            rail: pos(m, "pin_rail_v")?,
            over: rf::nonnegative(m, "overload_us")? * 1e-6,
        };
        if filter.rail <= 0.05 {
            return Err(invalid("amplifier rail"));
        }
        let bw = filter.bandwidth();
        let mut ok = bw >= pos(m, "min_bw_hz")?;
        let mut peak = 0_f64;
        let mut tests = vec![];
        for (k, c) in corners.iter().enumerate() {
            for (i, p) in pickup.iter().enumerate() {
                let detail = q["detail"] == true && k == 0 && (j == 0 || m["trace_filter"] == j);
                let mut v = measure(q, rows, p, i, c, &filter, detail)?;
                if detail {
                    traces.push(json!({"filter":j,"phase":i,"wave":v["trace"].take(),"windows":v["windows"].take()}))
                }
                peak = peak.max(num(&v, "peak_v")?);
                ok &= v["met"] == true;
                v["corner"] = json!(k);
                tests.push(v)
            }
        }
        if ok && peak < cost {
            cost = peak;
            winner = Some(j)
        }
        let mut v = json!({"filter":j,"bw_hz":bw,"worst_v":peak,"met":ok,"count":tests.len()});
        if q["detail"] == true {
            v["tests"] = json!(tests)
        }
        results.push(v)
    }
    let mut v = json!({"winner":winner,"filters":results,"qualified":false,"scope":"High impedance taps. Paired interference and absolute DC error separate. Conditional saturation, clamp and sampling parameters."});
    if q["detail"] == true {
        v["traces"] = json!(traces);
        v["columns"]=json!("time_s shunt_a input_v cm_v conditioned_v amp_v adc_v hold_v total_a interference_v settling_lsb pickup_v shunt_l_v cap_v reference_v".split_whitespace().collect::<Vec<_>>())
    }
    Ok(v)
}

pub(super) fn events(q: &Value) -> Res<Vec<f64>> {
    let mut events = vec![];
    for ph in list(q, "phases", 3)? {
        for edge in ph["edges"].as_array().ok_or("E_EDGES")? {
            events.push(
                edge[0].as_f64().ok_or("E_EDGE")?
                    + edge[1].as_f64().ok_or("E_DEAD")?
                    + num(&q["driver"], "delay_on_s")?
                    + pos(&q["driver"], "command_s")?,
            )
        }
    }
    events.sort_by(f64::total_cmp);
    events.dedup();
    Ok(events)
}
