//! Lumped, monotonic 30-to-70% RC charge with explicit dark current.
//! Board path resistance is deliberately put in series with the total
//! load ONCE. This is a sensitivity calculation, not a cable model.
use super::*;

fn wire(b: &Board, runs: &[Run], net: &str, temp: f64) -> Res<f64> {
    let run = one(runs.iter().filter(|r| r.net == net), "I2C run")?;
    let leads = b
        .fixed_barrels()
        .iter()
        .filter(|(i, _)| b.pins[*i].net == net);
    let mut resistance = physics::rail::series_ohm(b, run, temp);
    for (_, v) in leads {
        let wall = 0.25
            * std::f64::consts::PI
            * (f64::from(v.tool).powi(2) - f64::from(v.finished).powi(2));
        resistance += 0.01724 * (1. + 0.00393 * (temp - 20.)) * f64::from(b.depth(v)) / wall;
    }
    require(
        resistance.is_finite() && resistance >= 0.,
        "clock bus resistance",
    )?;
    Ok(resistance)
}
fn charge(vpull: f64, vref: f64, r: f64, leak: f64, cap: f64) -> Option<f64> {
    let residual = vpull - leak * r - 0.7 * vref;
    (residual > 0.).then(|| (0.4 * vref / residual).ln_1p() * r * cap * 1e-3)
}
fn discharge(v: f64, r: f64, net_a: f64, cap: f64) -> Option<f64> {
    let residual = net_a * r - 0.7 * v;
    (residual > 0.).then(|| (0.4 * v / residual).ln_1p() * r * cap * 1e-3)
}
pub(super) struct Line {
    pub value: Value,
    pub rise: Option<f64>,
    pub fall: f64,
}
pub(super) fn check(s: &Screen<'_>, k: &Limits) -> Res<Line> {
    let [min, max] = k.rail_v;
    let [cold, hot] = s.req.ambient_c;
    let names: [String; 2] = parse(&s.c.i2c["nets"])?;
    let net_r = [
        wire(s.b, s.runs, &names[0], hot)?,
        wire(s.b, s.runs, &names[1], hot)?,
    ];
    let wire = net_r[0].max(net_r[1]);
    let spec = &s.book.interfaces["bus"];
    let value_for_pull = number(s.c.profile, "pull_ohm")?;
    let tol = number(spec, "tolerance_pct")? * 0.01;
    let delta = (cold - 20.).abs().max((hot - 20.).abs()) * number(spec, "tcr_ppm_per_k")? * 1e-6;
    let rmin = value_for_pull * (1. - tol) * (1. - delta);
    let rmax = value_for_pull * (1. + tol) * (1. + delta) + wire;
    require(
        rmin > 0.
            && rmax >= rmin
            && min > 2.7
            && max < 3.6
            && max >= min
            && k.per_pin_ua > 0.
            && k.peer_iol_ma > 0.
            && k.mc_iol_ma >= k.peer_iol_ma,
        "clock DC bounds",
    )?;
    let pins = 1 + u32::from(s.req.test.peer_count.unwrap_or(1));
    let leak = f64::from(pins) * k.per_pin_ua * 1e-6;
    let cap = s.req.bus_pf;
    let rise = charge(min, max, rmax, leak, cap);
    let common = charge(min, min, rmax, leak, cap);
    let fast = charge(max, min, rmin, -leak, cap);
    let tau = rmax * cap * 1e-3;
    let leak_limit_ua = 1e6 * (min - max * (0.7 + 0.4 / (300. / tau).exp_m1())) / rmax;
    let sink0 = (max - k.vol_v) / rmin;
    let sink_ua = 1e6 * (sink0 + leak);
    let weakest = k.peer_iol_ma.min(k.mc_iol_ma);
    let low = k.vol_v + sink_ua * 1e-6 * wire;
    let rise_screen = rise.is_some_and(|r| r <= 300.);
    let fall = s.req.test.fall_ns.unwrap_or(number(spec, "fall_max_ns")?);
    let mut value = json!({"total_pf":cap,"pins":pins,"assumed_ua":leak*1e6,"max_ua":leak_limit_ua,
         "rise_ns":rise,"margin_ns":rise.map(|n|300.-n),"rise_ok":rise_screen,
         "status":if rise_screen{"PASS_IN_MODEL"}else{"FAIL_IN_MODEL"}});
    let timed = s.book.interfaces.get("synchronized").is_some();
    if s.req.detail || timed {
        let model = |ma: f64| discharge(max, rmin, ma * 1e-3 - leak, cap);
        let cap_limit = rise.map(|t| cap * 300. / t);
        value["limits"] = json!({"net":names,"series_ohm":net_r,"pull_min_ohm":rmin,
            "effective_rmax_ohm":rmax,"common_rail_ns":common,"fast_cross_ns":fast,
            "rise_limit_pf":cap_limit,"total_load_margin_pf":cap_limit.map(|v|v-cap),
            "max_pins_by_rise":(leak_limit_ua/k.per_pin_ua).floor().max(0.),
            "min_20ns_checked":fast.is_some_and(|t|t>=20.),
            "max_400pf_checked":cap<=400.,
            "input_current_scope":"UM10204 T10 Fast-mode endpoints only during threshold crossing. FT leakage specified by ST at 5 V only. Real endpoints not verified."});
        value["sink"] = json!({"at_vol_v":k.vol_v,"required_ua":sink_ua,
            "dc_margin_ua":weakest*1000.-sink_ua,"low_at_far_end_v":low,"low_margin_v":0.3*min-low,
            "peer_constant_sink_fall_ns":model(k.peer_iol_ma),
            "host_constant_sink_fall_ns":model(k.mc_iol_ma),"required_min_bus_fall_ns":20.*max/5.5,
            "output_limit_ns":k.output_fall_max_ns,"assumed_bus_fall_ns":fall,
            "dynamic_fall_bounded":false,
            "scope":"Worst rail combinations, no ground shift. Constant sinks through the entire falling edge are conditional only. DC at VOL is not a transient guarantee."});
        if timed {
            let fastest = max + rmin * leak;
            let slowest = min - rmax * leak;
            require(
                low < 0.3 * min && slowest > 0.7 * max,
                "F0 input threshold unreachable",
            )?;
            let onset = rmin * cap * 1e-3 * ((fastest - low) / (fastest - 0.3 * min)).ln();
            let wide = tau * ((slowest - 0.3 * min) / (slowest - 0.7 * max)).ln();
            value["feedback"] = json!({
                "model":"RM0091 counters begin after internal detection",
                "sync_cycles_per_edge":[2,3],"input_threshold_vdd":[0.3,0.7],
                "max_assumed_release_v":low,"release_to_input_low_threshold_min_ns":onset,
                "wide_threshold_ns":wide,"settled_low_verified":false,
                "scope":"Conditional on a passive lumped load, a settled low before release and bounded endpoint leakage. No minimum credited for falling slope."});
            value["limits"]["input_current_scope"] = json!(
                "UM10204 T10 compliance assumption for both endpoints. No adjacent current injection, DS9826 T53. Remote leakage unverified."
            );
        } else {
            // Existence test in the zero-leak, common-rail subset of the
            // assumed endpoints. ST gives a production high threshold 0.65
            // VDD, not a guaranteed minimum feedback or synchronization delay.
            let example_tau = (value_for_pull + net_r[0]) * cap * 1e-3;
            value["feedback"] = json!({
            "model_example_v0":0.,"min_extra_delay_proved":false,
            "zero_leak_to_vih_ns":-(0.35_f64).ln()*example_tau,
            "zero_leak_to_vil_ns":-(0.65_f64).ln()*example_tau,
            "trise_included_in_high":true,"tfall_included_in_low":true,
            "feedback_delay_ns":null,"synchronizer_delay_ns":null,
            "input_threshold_vdd":[0.35,0.65]});
        }
        value["scope"] = json!(
            "One total bus capacitance including board and both endpoints, no extra pullups. Independent rail limits with shared ground, lumped wire, no distributed AC, lead contact or connector leakage proof."
        );
    }
    Ok(Line { value, rise, fall })
}
