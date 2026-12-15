//! Offline transfer from the signed device records to the dynamic fault engine.
//! All estimates distinguish specified limits from assumed loads and timing.
use super::*;
type Card = assembly::Record;
pub(super) struct Candidate {
    pub upper: String,
    pub fast: bool,
    pub delay_logic: bool,
}
fn part<'a>(b: &'a Book, key: &str) -> Res<&'a Card> {
    let i = &b.interfaces;
    let mpn = if i[key].is_object() {
        text(&i[key], "mpn")?
    } else if i["control"][key].is_string() {
        text(&i["control"], key)?
    } else {
        text(&i["passives"], key)?
    };
    b.get(mpn)
}
fn delta(q: &Request, reference: f64) -> f64 {
    (q.ambient_c[0] - reference)
        .abs()
        .max((q.ambient_c[1] + q.max_rise_k - reference).abs())
}
fn resistor(q: &Request, b: &Book, key: &str) -> Res<[f64; 3]> {
    let p = &part(b, key)?.parameters;
    let r = number(p, "r_ohm")?;
    let t = number(p, "tolerance_pct")? * 0.01;
    let drift = number(p, "tcr_ppm_per_k")? * delta(q, 20.) * 1e-6;
    require(
        r > 0. && (0.0..1.).contains(&t) && (0.0..1.).contains(&drift),
        "resistance bounds",
    )?;
    Ok([r * (1. - t) * (1. - drift), r, r * (1. + t) * (1. + drift)])
}
fn supervise(q: &Request, b: &Book, rail: &str, divider: Option<&str>, min: f64) -> V {
    let c = part(b, if divider.is_some() { "uv" } else { "logic_uv" })?;
    let trip = number(&c.parameters, "trip_v")?;
    let err = number(&c.limits, "accuracy_pct")? * 0.01;
    let hyst = number(&c.limits, "hysteresis_max_pct")? * 0.01;
    let mut lo = trip * (1. - err);
    let mut hi = trip * (1. + err);
    let mut rise = hi * (1. + hyst);
    if let Some(key) = divider {
        let [a, _, z] = resistor(q, b, key)?;
        let [c0, _, c1] = resistor(q, b, "r1k")?;
        let bias = number(&c.limits, "sense_na")? * 1e-9 * z;
        lo = lo * (1. + a / c1) - bias;
        hi = hi * (1. + z / c0) + bias;
        rise = rise * (1. + z / c0) + bias;
    }
    let delay = if q.delay_logic && rail == "V33" {
        let [lo, hi] = parse::<[f64; 2]>(&c.limits["ct_vdd_ohm"])?;
        let [a, _, z] = resistor(q, b, "r100k")?;
        require(a >= lo && z <= hi, "CT pullup bounds")?;
        "reset_ms_ct_vdd"
    } else {
        "reset_ms_ct_open"
    };
    let reset = parse::<[f64; 2]>(&c.limits[delay])?;
    Ok(
        json!({"net":rail,"assert_v":[lo,hi],"release_max_screen_v":rise,"min_operating_screen_v":min,
        "startup_margin_v":min-rise,"reset_delay_ms":reset,
        "scope":"Falling threshold corners, rising sensitivity margin. No supply sequence or collapse-rate guarantee."}),
    )
}
struct FrontEnd {
    s: f64,
    zero: f64,
    delta_v: f64,
    report: Value,
}
fn frontend(q: &Request, b: &Book) -> Res<FrontEnd> {
    let sensor = part(b, "sensor")?;
    let p = &sensor.parameters;
    let l = &sensor.limits;
    let s = number(p, "sensitivity_v_per_a")?;
    let zero = number(p, "zero_v")?;
    let dv = q.pwm_v * 0.06;
    let dt = delta(q, 25.);
    let gain = q.range_a
        * (number(l, "sensitivity_error_pct")? * 0.01
            + number(l, "sensitivity_drift_ppm_per_k")? * dt * 1e-6);
    let offset = (number(l, "offset_mv")? * 1e-3 + number(l, "offset_uv_per_k")? * 1e-6 * dt) / s;
    let psrr = number(l, "psrr_ma_per_v")? * dv * 1e-3;
    let life =
        number(l, "offset_life_ma")? * 1e-3 + q.range_a * number(l, "sensitivity_life_pct")? * 0.01;
    let nonlin = number(p, "nonlinearity_typ_pct")? * 0.01 * q.pwm_v / s;
    let fresh = gain + offset + psrr + nonlin;
    let total = fresh + life;
    let delta_v = zero
        * (number(l, "ref_error_pct")? * 0.01 + number(l, "ref_drift_ppm_per_k")? * dt * 1e-6)
        + number(l, "ref_psrr_uv_per_v")? * 1e-6 * dv;
    let v = [
        zero - delta_v - s * (q.range_a + total),
        zero + delta_v + s * (q.range_a + total),
    ];
    let [lo, hi] = parse::<[f64; 2]>(&l["linear_a"])?;
    let linear = -q.range_a >= lo && q.range_a <= hi && v[0] >= 0.1 && v[1] <= q.pwm_v - dv - 0.2;
    let report = json!({"readout":"(VOUT - VREF)/S at separate high-impedance host inputs for each channel","s_v_per_a":s,
        "external_target_a":q.error_a,"signal_v":v,"linear_screen":linear,"rail_excursion_v":dv,
        "error_a":{"gain":gain,"offset":offset,"psrr":psrr,"nonlinearity_typ_span":nonlin,"lifetime":life,"fresh":fresh,"total":total,"remaining":q.error_a-total},
        "scope":"3% regulation plus 3% distribution allocated, unverified. Nonlinearity is typical only, modeled against 3.3 V span. Host error, noise, common-mode transients, magnetic crosstalk, channel lag and ground shifts not bounded."});
    Ok(FrontEnd {
        s,
        zero,
        delta_v,
        report,
    })
}
struct Threshold {
    nominal: f64,
    range: [f64; 2],
    valid: bool,
    report: Value,
}
fn threshold(q: &Request, b: &Book, fe: &FrontEnd, key: &str) -> Res<Threshold> {
    let a = part(b, "sensor")?;
    let p = &a.parameters;
    let l = &a.limits;
    let [r0, r, r1] = resistor(q, b, key)?;
    let [y0, y, y1] = resistor(q, b, "r1k")?;
    let load = number(l, "voc_input_min_ohm")?;
    let bot = y0 * load / (y0 + load);
    let span = fe.zero + fe.delta_v;
    let droop = number(p, "ref_load_typ_mv_per_ma")? * span / (r0 + bot);
    let minref = fe.zero - fe.delta_v - droop;
    let maxref = span + droop;
    let gain = number(p, "oc_divisor")? / fe.s;
    let err = number(l, "oc_error_pct")? * 0.01;
    let nominal = fe.zero * y / (y + r) * gain;
    let low = minref * bot / (r1 + bot);
    let high = maxref * y1 / (r0 + y1);
    let range = [low * gain * (1. - err), high * gain * (1. + err)];
    let valid = y1 < number(l, "voc_bottom_ohm_exclusive")?
        && low >= number(l, "voc_min_v")?
        && high <= 0.94 * q.pwm_v;
    let report = json!({"divider_ohm":[r,y],"nominal_a":nominal,"threshold_a":range,"voc_v":[low,high],"divider_valid":valid,
        "scope":"VOC shunt to ground at minimum impedance vs open. VREF load regulation typical, divider errors independent. Input current direction, external VREF loading and transients not bounded."});
    Ok(Threshold {
        nominal,
        range,
        valid,
        report,
    })
}

mod dynamic;

fn switch(q: &Request, b: &Book) -> V {
    let driver = part(b, "driver")?;
    let d = &driver.limits;
    let mos = part(b, "switch")?;
    let m = &mos.limits;
    let v = number(&driver.parameters, "vdd_v")?;
    let ig = v * 1.03 / resistor(q, b, "r100k")?[0];
    let charge = number(m, "qg_10v_max_nc")? * 1e-9;
    // UCC27282 SNVSAQ5B Eq.2 plus external gate resistor bleed.
    let qt = charge
        + (number(d, "hb_iq_max_ma")? * 1e-3 + (50e-6 + ig) * q.duty()) / f64::from(q.pwm_hz);
    let c = &part(b, "c100n")?.parameters;
    let cap = number(c, "c_f")? * (1. - number(c, "tolerance_pct")? * 0.01);
    let droop = qt / cap;
    let low = v * 0.94 - number(d, "boot_forward_80ma_max_v")? - droop;
    let hbmin = parse::<f64>(&d["hb_hs_v"][0])?;
    let qgate = charge * f64::from(q.pwm_hz);
    let dc = number(d, "iq_max_ma")? * 1e-3 + number(d, "hb_iq_max_ma")? * 1e-3 + 50e-6;
    let margin = number(m, "vds_v")? - q.vin_v[1];
    let current = 3. * (dc + 2. * qgate + ig);
    let ph = part(b, "sensor")?;
    let sense_loss = q.phase_rms_a.powi(2)
        * (number(&ph.parameters, "rin_typ_ohm")?
            + number(&ph.parameters, "rin_typ_uohm_per_k")?
                * 1e-6
                * (q.ambient_c[1] + q.max_rise_k - 25.).max(0.));
    let path = q.phase_rms_a.powi(2) * number(m, "rds_10v_max_mohm")? * 1e-3;
    let tau = number(m, "ciss_max_pf")?
        * 1e-3
        * (resistor(q, b, "r33")?[2] + number(m, "rg_max_ohm")? + 1.);
    let gate_to_min = tau * (v / parse::<f64>(&m["threshold_v"][0])?).ln();
    let guard = gate_to_min
        + number(d, "delay_match_max_ns")?
        + number(&part(b, "gate")?.limits, "delay_max_ns")?;
    Ok(
        json!({"interlock":driver.parameters["interlock"],"blocking_margin_v_before_ringing":margin,
        "dead_time_external_ns":q.dead(),"sensitivity_dead_min_ns":guard,"dead_margin_ns":q.dead()-guard,
        "vdrv_current_screen_a":current,"charge_per_cycle_nc":qt*1e9,"bootstrap_unbiased_min_nf":cap*1e9,"hb_drop_v":droop,"hb_at_end_v":low,
        "hb_reference_min_v":hbmin,"available_recharge_us":(1.-q.duty())*1e6/f64::from(q.pwm_hz),
        "hb_recharge_mean_ma":qt*f64::from(q.pwm_hz)/(1.-q.duty())*1e3,"vdd_uvlo_v":d["vdd_uvlo_fall_v"],"hb_uvlo_v":d["hb_uvlo_fall_v"],
        "phase_sensor_copper_typ_w":sense_loss,"phase_silicon_conduction_w":path,"drive_charge_loss_w":6.*v*qgate,
        "scope":"SNVSAQ5B pp5,17–19. 50 uA quiescent leakage, 1 V at 80 mA and Qg/Rds at 10 V are proxy conditions, not 12 V bounds. Driver sink 1 ohm assumed. Includes bleed. Effective MLCC bias, startup charge, refresh, propagation spread, Miller turn-on, SOA, avalanche, load dump, losses at operating temperature and thermal coupling are unverified."}),
    )
}
/// Shared async clear wins even at an arm edge, and no release without
/// another rising edge. No pulse generation or automatic restart.
fn state(was: bool, clear_n: bool, old: bool, new: bool) -> bool {
    clear_n && (was || !old && new)
}
fn logic(armed: bool, h: bool, l: bool) -> [bool; 2] {
    [armed && h && !l, armed && l && !h]
}
fn sequence() -> Value {
    let mut rows = vec![];
    let mut enabled = false;
    let mut prev = false;
    for (event, clear, arm) in [
        ("held_clear", false, false),
        ("recovered", true, false),
        ("arm_edge", true, true),
        ("trip", false, true),
        ("high_after_trip", true, true),
        ("deassert", true, false),
        ("fresh_edge", true, true),
        ("uv", false, false),
        ("inhibited_edge", false, true),
    ] {
        enabled = state(enabled, clear, prev, arm);
        rows.push(json!([event, clear, arm, enabled]));
        prev = arm;
    }
    let table = (0..8)
        .map(|k| {
            let [a, h, l] = [4, 2, 1].map(|m| k & m != 0);
            let [ho, lo] = logic(a, h, l);
            [a, h, l, ho, lo]
        })
        .collect::<Vec<_>>();
    json!({"events":rows,"columns":["event","clear_n","arm","enabled"],"interlock":table,"truth":["enabled","high","low","high_out","low_out"],
        "scope":"Ideal logic with valid rails. Both HI and LI asserted forces both off. Does not create dead time. External ARM edge only after all fault outputs valid, clear recovery and six PWM inputs low. No sensor-ready handshake or input debounce."})
}

pub(super) fn search(q: &Request, b: &Book, d: &Value) -> Res<(Candidate, Value)> {
    let sensor = part(b, "sensor")?;
    let ratio = number(&sensor.limits, "oc_step_ratio")?;
    let ocerr = number(&sensor.limits, "oc_error_pct")? * 0.01;
    let fe = frontend(q, b)?;
    let mut options = vec![];
    let mut best = None;
    let mut best_score = (false, false, false, false, 0u32);
    let mut winner = 0;
    let mut worst = 0.;
    for (fast, key) in [
        (false, "r3k"),
        (true, "r3k"),
        (true, "r3k32"),
        (true, "r3k65"),
    ] {
        if fast && q.policy.as_deref() == Some("initial") {
            break;
        }
        let t = threshold(q, b, &fe, key)?;
        let [min, max] = t.range;
        let load_margin = min - q.peak();
        let ratio_margin = q.trip_a - ratio * max;
        let scan = dynamic::run(q, b, &fe, &t, fast, 2.)?;
        let (elapsed, trip) = dynamic::screen(&scan)?;
        let spread = scan["summary"].clone();
        let score = (
            t.valid && load_margin > 0.,
            ratio_margin >= 0.,
            trip,
            fast,
            (min * 1e6) as u32,
        );
        if best.is_none() || score > best_score {
            best = Some(Candidate {
                upper: key.into(),
                fast,
                delay_logic: q.delay_logic,
            });
            winner = options.len();
            worst = elapsed;
            best_score = score;
        }
        let mut row = t.report;
        row["candidate"] = json!({"upper":key,"fast":fast,"load_margin_a":load_margin,"step_margin_a":ratio_margin,
            "oc_limit_condition_screen":ratio_margin>=0.,"measurement_margin_before_trip_a":min-q.range_a,
            "conditional_timing":trip,"conditional_gate_off_us":if elapsed>0.{Some(elapsed*1e6)}else{None},
            "fault_summary":spread,"en_disable_max_us":part(b,"driver")?.limits["disable_max_us"]});
        options.push(row);
    }
    let choice = best.ok_or("E_PHASE no choices")?;
    let t = threshold(q, b, &fe, &choice.upper)?;
    let replay = dynamic::run(q, b, &fe, &t, choice.fast, 1.)?;
    let (fine, timed) = dynamic::screen(&replay)?;
    let uv = [
        supervise(q, b, "BUS", Some("r43k2"), q.vin_v[0])?,
        supervise(
            q,
            b,
            "VDRV",
            Some("r24k9"),
            number(&part(b, "driver")?.parameters, "vdd_v")? * 0.94,
        )?,
        supervise(q, b, "V33", None, q.pwm_v * 0.94)?,
    ];
    let no_trip_required = q.range_a / (1. - ocerr);
    let max_nominal = q.trip_a / (ratio * (1. + ocerr));
    let switching = switch(q, b)?;
    let summary = json!({"index":winner,"enable_and_pwm_inhibit":choice.fast,"divider_ohm":options[winner]["divider_ohm"],
        "trip_a":t.range,"nominal_a":t.nominal,"peak_screen_a":q.peak(),"step_margin_a":q.trip_a-ratio*t.range[1],
        "full_range_below_trip":t.range[0]>q.range_a,"gate_off_screen_us":if fine>0.{Some(fine*1e6)}else{None},
        "functional_step_screen":timed&&best_score.0&&best_score.1,
        "dead_margin_ns":switching["dead_margin_ns"],"rail_recovery_margin_v":uv[2]["startup_margin_v"],
        "reset_delay_ms":uv[2]["reset_delay_ms"],"faults":replay["summary"]["counts"],
        "error_screen_a":fe.report["error_a"]["total"],"error_margin_a":fe.report["error_a"]["remaining"],
        "status":"BLOCKED"});
    let report = json!({"selected":summary,"conditions":{"request_target_a":q.trip_a,"deadline_us":q.shutdown_us,"sine_rms_a":q.phase_rms_a,"phase_peak_assumption":"sinusoidal","sensor_startup_typ_ms":sensor.parameters["startup_typ_ms"],"step_ratio":ratio},
        "measurement":fe.report,"switching":switching,"undervoltage":uv,
        "nominal_window_a":{"minimum_if_nuisance_free_through_range":no_trip_required,"maximum_for_step_test":max_nominal,"strict_overlap":no_trip_required<max_nominal},
        "ranking":"Valid divider and sine-peak immunity, step amplitude screen, dynamic response, independent PWM inhibition, largest minimum threshold. Report a blocked candidate even if none fits.",
        "alternatives":options,"state_machine":sequence(),"dynamic":replay,
        "grid":{"coarse_ns":2,"fine_ns":1,"delta_ns":if fine>0.&&worst>0.{Some((fine-worst).abs()*1e9)}else{None}},
        "bias_v":d["branches"].as_array().ok_or("E_PHASE regulators")?.iter().map(|x|&x["divider"]["selected"]["sensitivity_v"]).collect::<Vec<_>>(),
        "scope":["The 250 ns OC row is specified at a 120% step. Larger amplitudes are only screened by that proxy. Smaller steps retain the assumed delay for comparison only.",
            "Model-only 1 ns front end, 50 pF clear, static sink ratio, latch delay at 2 V, propagation at unloaded 12 V, enable typ only. Gate crossing is not current extinction.",
            "Illustrative 1 mH, 0.3 ohm RL, 10 mJ diagnostic threshold, fixed step not a coupled three-phase load. Single-path fault injection, no independent redundant path credit.",
            "Logic rail can prevent startup at the allocated minimum. V33 collapse, powered-off I/O, pulse widths, supply sequencing, pullups and fanout require verification. External PWM and measurement domain must share ground."]});
    Ok((choice, report))
}
