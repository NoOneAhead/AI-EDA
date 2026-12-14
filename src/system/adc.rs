//! Switched charge-sharing model. During track, coordinates are errors at
//! the package pin and at the hold capacitor. The source is locally constant.
use super::*;
use std::f64::consts::TAU;

struct Track {
    a: f64,
    b: f64,
    d: f64,
    slow: f64,
    fast: f64,
}
impl Track {
    fn new(r: f64, c: f64, ron: f64, ch: f64) -> Self {
        let (u, b, d) = (1. / (r * c), 1. / (ron * c), 1. / (ron * ch));
        let a = u + b;
        let fast = (a + d + ((a - d).powi(2) + 4. * b * d).sqrt()) / 2.;
        Self {
            a,
            b,
            d,
            slow: u * d / fast,
            fast,
        }
    }
    fn step(&self, pin: f64, hold: f64, t: f64) -> (f64, f64) {
        let lo = (-self.slow * t).exp();
        let weight = (lo - (-self.fast * t).exp()) / (self.fast - self.slow);
        let eval = |x, dx| lo * x + weight * (dx + self.slow * x);
        (
            eval(pin, self.b * hold - self.a * pin),
            eval(hold, self.d * (pin - hold)),
        )
    }
}
fn db(f: f64, fc: f64) -> f64 {
    10. * (1. + (f / fc).powi(2)).log10()
}
fn code(x: f64, v: f64) -> i32 {
    (x * 4096. / v).round().clamp(0., 4095.) as i32
}
pub(super) fn calculate(p: &V, state: &V, spec: &V, fw: &V) -> Res<V> {
    let n = list(&fw["adc"]).len();
    let input = &p["input"];
    let bias = num(&input["bias_v"]);
    let peak = num(&input["peak_v"]);
    let source = num(&input["source_ohm"]) + 33.;
    let gain = -100000. / (47000. + source);
    let fc = 1. / (TAU * 1e5 * num(&state["filter_nf"]) * 1e-9);
    let mid = num(&state["bias_ref_v"]) / 2.;
    let out = |x: f64| mid + gain * (x - mid);
    let dc = out(bias);
    let low = out(bias + peak);
    let high = out(bias - peak);
    let r = num(&state["driver_ohm"]) + 330.;
    let c = num(&state["pin_pf"]) * 1e-12;
    let ron = num(&spec["r_on_max"]);
    let ch = num(&spec["c_pf_max"]) * 1e-12;
    let freq = num(&fw["clock"]["adc_hz"]);
    let ts = num(&state["cycles"]) / freq;
    let conv = ts + num(&spec["sar_cycles"]) / freq;
    let v = num(&state["vdda_v"]);
    let lsb = v / 4096.;
    let track = Track::new(r, c, ron, ch);
    let count = if state["discard_first"] == true { 2 } else { 1 };
    let switch = |t: f64| {
        let (x, y) = track.step(0., high - low, t);
        if count == 2 {
            track.step(x * (-(conv - ts) / (r * c)).exp(), y, t).1
        } else {
            y
        }
    };
    let worst = switch(ts).abs();
    let dur = conv * (n * count) as f64 + 2. / freq;
    let sps = num(&p["sps"]);
    let order = list(&state["order"]);
    ensure(
        order.len() == n
            && order.iter().filter_map(V::as_u64).collect::<Set<_>>() == (0..n as u64).collect(),
        "scan permutation",
    )?;
    let mut pin = vec![0.; n];
    let mut held = low;
    let mut scan = vec![];
    let mut codes = vec![];
    let mut max_draw: f64 = 0.;
    for sweep in 0..2 {
        for (rank, id) in order.iter().enumerate() {
            let j = id.as_u64().unwrap() as usize;
            let vin = if state["stimuli"].is_array() {
                num(&state["stimuli"][j])
            } else {
                bias + peak * (2. * j as f64 / n.saturating_sub(1).max(1) as f64 - 1.)
            };
            let goal = out(vin);
            let prev = held;
            let mut x =
                pin[j] * (-((1. / sps - conv * count as f64).max(0.) + conv - ts) / (r * c)).exp();
            let mut first = 0.;
            for k in 0..count {
                let (a, b) = track.step(x, held - goal, ts);
                held = goal + b;
                if k == 0 {
                    first = b
                }
                x = a;
                if k + 1 < count {
                    x *= (-(conv - ts) / (r * c)).exp()
                }
            }
            pin[j] = x;
            max_draw = max_draw.max((held - prev).abs() * ch * sps);
            if sweep == 1 {
                let y = code(held, v);
                codes.push(y);
                scan.push(json!({"channel":j,"physical":fw["adc"][j]["channel"],"rank":rank,"pin":fw["adc"][j]["pin"],"input_v":vin,"protected_v":vin+(mid-vin)*source/(47000.+source),"goal_v":goal,"prior_hold_v":prev,"start_us":1e6*(2./freq+(rank*count) as f64*conv),"pin_error_v":x,"first_error_v":first,"held_v":held,"code":y,"quant_v":y as f64*lsb-held}))
            }
        }
    }
    let mut sweep = vec![];
    for z in list(&spec["sample_cycles"]) {
        let t = num(z) / freq;
        sweep.push(json!({"cycles":z,"opposite_lsb":switch(t).abs()/lsb,"scan_us":1e6*(2./freq+(t+conv-ts)*(n*count) as f64)}))
    }
    let pass = num(&p["limits"]["pass_hz"]);
    let edge = low.abs().max(high.abs());
    let dt = (num(&p["limits"]["ambient_c"]) - 25.).abs() + num(&p["limits"]["rise_k"]);
    let rt = 0.001 + 25e-6 * dt;
    let ng = 1. - gain;
    let path = num(&state["shared_drop_v"]);
    let gain_err = -gain * (2. * rt / (1. - rt) + 0.33 / 47000.);
    let vref = 0.0005 + 6e-6 * dt + 30e-6 * (n as f64 * 0.0165);
    let supply = 0.015 + path / 3.3;
    let terms = json!({"divider":mid*rt*ng,"gain":gain_err*((bias-mid).abs()+peak),
 "amplifier_pair":2.*0.004*ng,"shared_bias":mid*vref*ng,"vdda":edge*supply/(1.-supply),
 "ground":path*ng,"quant":lsb*0.5,"tue":num(&spec["errors_lsb"]["tue"])*lsb,
 "leak":1e-6*r*num(&spec["leakage_ua"]),"clamp":2e-6*source*(-gain),"settle":worst,"nominal_shift":(mid-1.65).abs()*ng});
    let total = terms.as_object().unwrap().values().map(num).sum::<f64>() * 1e3;
    let biggest = terms
        .as_object()
        .unwrap()
        .iter()
        .max_by(|a, b| num(a.1).total_cmp(&num(b.1)))
        .unwrap()
        .0;
    // Assumed independent uniform component deviations, shared die/reference
    // terms drawn once per board. Keep per-board maximum across all channels.
    let mut seed = 161031u64;
    let mut draw = || {
        seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1);
        (seed >> 11) as f64 / 4503599627370496. - 1.
    };
    let mut trials = vec![];
    let mut span = [f64::MAX, 0_f64];
    for _ in 0..256 {
        let common = mid * (1. + vref * draw());
        let supply_v = v * (1. + 0.015 * draw()) - path;
        let tue = draw() * num(&spec["errors_lsb"]["tue"]) * lsb;
        let mut max: f64 = 0.;
        for row in &scan {
            let (rf, ri, cf) = (1. + rt * draw(), 1. + rt * draw(), 1. + 0.01 * draw());
            let f = fc / (rf * cf);
            span = [span[0].min(f), span[1].max(f)];
            let b = common * (1. + rt * draw()) + 0.004 * (draw() + draw());
            let signal = b
                + gain * rf / ri * (num(&row["input_v"]) - b)
                + tue
                + draw() * 1e-6 * r
                + num(&row["held_v"])
                - num(&row["goal_v"]);
            max = max.max((code(signal, supply_v) as f64 * lsb - num(&row["goal_v"])).abs());
        }
        trials.push(max * 1e3)
    }
    trials.sort_by(f64::total_cmp);
    let mut data = json!({"level":2,"spec":spec,"reference_v":v,"bias_ref_v":2.*mid,"bits":12,"lsb_v":lsb,"sample_us":ts*1e6,"conversion_us":conv*1e6,"scan_us":dur*1e6,"cycles":state["cycles"],"discard_first":state["discard_first"],"switch_lsb":worst/lsb,"codes":codes,"scan":scan,"sweep":sweep,"max_abs_charge_a":max_draw,"static_100k_v":dc*1e5/(1e5+r),"dynamic_dc_v":dc,"rc":{"r_ohm":r,"c_pf":state["pin_pf"],"step_v":high-low,"hold_v_at_25ns":track.step(0.,high-low,25e-9).1}});
    data["chain"] = json!({"dc_v":dc,"gain":gain,"range_v":[low,high],"usable_v":[0.1,v-0.1],"cutoff_hz":fc,"pass_db":db(pass,fc),"nyquist_db":db(sps*0.5,fc),"pole_corners_hz":[fc/(1.+rt)/1.01,fc/(1.-rt)/0.99],"nominal_time_to_half_lsb_ms":1e3*((high-low)*2./lsb).ln()/(TAU*fc)});
    data["error"] = json!({"volts":terms,"absolute_mv":total,"largest":biggest,"scenario":"steady unsaturated, independent bounds added. Table 50 TUE includes offset gain and linearity. No ENOB claim.","assumptions":"4mV per amplifier, 2uA clamp, shared copper envelope, plus calibrated 14MHz TUE transferred to 4MHz. No noise, GBW, injection or full transient model.","mc":{"seed":161031,"samples":256,"distribution":"uniform scenario, shared VREF VDDA TUE, independent R C Vos leakage. Subset only","worst_channel_p95_mv":trials[243],"max_mv":trials[255],"cutoff_seen_hz":span},"sensitivity":{"out_per_input":gain,"out_per_bias_ref":ng/2.,"code_per_vdda":-4096.*dc/(v*v),"pole_per_nf":-fc/num(&state["filter_nf"])}});
    Ok(data)
}
/// Select an aperture from SMPR settings. A 3 us minimum track window
/// is a design guard for unmodelled settling, not a datasheet requirement.
pub(super) fn schedule(p: &V, fw: &V, state: &mut V, spec: &V) -> Res<()> {
    let n = list(&fw["adc"]).len();
    let min = p["timing"]["min_track_us"].as_f64().unwrap_or(3.);
    let cap = Track::new(
        330. + num(&state["driver_ohm"]),
        num(&state["pin_pf"]) * 1e-12,
        num(&spec["r_on_max"]),
        num(&spec["c_pf_max"]) * 1e-12,
    );
    let clk = num(&fw["clock"]["adc_hz"]);
    let mut trials = vec![];
    let mut chosen = None;
    for cycles in list(&spec["sample_cycles"]) {
        let t = num(cycles) / clk;
        let error = cap.step(0., 4096., t).1.abs();
        let scan = ((num(cycles) + num(&spec["sar_cycles"])) * n as f64 + 2.) / clk;
        let valid = t * 1e6 >= min
            && error <= num(&p["limits"]["settle_lsb"])
            && scan * num(&p["sps"]) <= 1.;
        if valid && chosen.is_none() {
            chosen = Some(num(cycles))
        }
        trials.push(
            json!({"cycles":cycles,"eligible":valid,"full_scale_lsb":error,"scan_us":scan*1e6}),
        );
    }
    if let Some(v) = chosen {
        state["cycles"] = json!(v)
    }
    let levels = list(&p["timing"]["expected_v"]);
    let mut order = (0..n).collect::<Vec<_>>();
    if !levels.is_empty() {
        ensure(
            levels.len() == n && levels.iter().all(|x| numeric(x, 0., 3.3)),
            "per-channel expected input",
        )?;
        let score = |a: &[usize]| {
            (0..n)
                .map(|i| (num(&levels[a[i]]) - num(&levels[a[(i + 1) % n]])).abs())
                .fold(0., f64::max)
        };
        // Exact cyclic minimax for <=8 channels. Fix channel zero to remove rotations.
        fn search(
            a: &mut [usize],
            i: usize,
            best: &mut Vec<usize>,
            score: &impl Fn(&[usize]) -> f64,
        ) {
            if i == a.len() {
                if score(a) < score(best) {
                    best.copy_from_slice(a)
                }
                return;
            }
            for j in i..a.len() {
                a.swap(i, j);
                search(a, i + 1, best, score);
                a.swap(i, j)
            }
        }
        search(&mut order.clone(), 1, &mut order, &score);
        state["order"] = json!(order);
        state["stimuli"] = json!(levels);
    }
    state["selection"] = json!({"trials":trials,"minimum_us":min,"qualified":chosen.is_some(),"order_basis":if levels.is_empty(){"no channel prior, worst-case ties"}else{"minimize cyclic maximum expected step"}});
    Ok(())
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn charge_and_semigroup() {
        let q = Track::new(380., 37e-12, 1000., 8e-12);
        let (a, b) = q.step(0., 1., 12e-9);
        assert!(a > 0. && a < b && a * 37. + b * 8. < 8.);
        assert!((q.step(a, b, 13e-9).1 - q.step(0., 1., 25e-9).1).abs() < 1e-14);
        assert_eq!(code(3.3, 3.3), 4095);
    }
}
