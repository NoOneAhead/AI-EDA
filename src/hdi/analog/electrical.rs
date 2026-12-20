//! Conditional engineering screens. A component limit remains attached to its
//! measurement conditions. No calibration, ADC kickback or tolerance distribution.
use super::*;
use std::f64::consts::TAU;

fn bounds(p: &Value, key: &str) -> Res<[f64; 2]> {
    let [lo, hi]: [f64; 2] = parse(&p[key])?;
    require(lo < hi, "invalid range")?;
    Ok([lo, hi])
}

fn factors(p: &Value, dt: f64) -> Res<[f64; 3]> {
    let tol = number(p, "tolerance_pct")? / 100.;
    let drift = number(p, "tcr_ppm_per_k")? * dt * 1e-6;
    require(
        (0.0..1.).contains(&tol) && (0.0..1.).contains(&drift),
        "passive tolerance",
    )?;
    Ok([(1. - tol) * (1. - drift), 1., (1. + tol) * (1. + drift)])
}

fn poles(r: &Request, book: &Book, dt: f64, gbw: f64) -> V {
    let pool = &book.interfaces["filter"];
    let mut rows = vec![];
    let mut choice = None;
    for resistor in pool["resistors"].as_array().ok_or("E_BOOK resistors")? {
        let a = text(resistor, "mpn")?;
        let rp = &book.get(a)?.parameters;
        let ohm = number(rp, "r_ohm")?;
        let rd = factors(rp, dt)?;
        for capacitor in pool["capacitors"].as_array().ok_or("E_BOOK capacitors")? {
            let b = text(capacitor, "mpn")?;
            let cp = &book.get(b)?.parameters;
            let farad = number(cp, "c_f")?;
            let cd = factors(cp, dt)?;
            require(
                ohm > 0.
                    && farad > 0.
                    && cp["dielectric"] == "C0G"
                    && ohm == number(resistor, "ohm")?
                    && farad == number(capacitor, "farad")?
                    && rd == factors(resistor, dt)?
                    && cd == factors(capacitor, dt)?,
                "filter pool and parts",
            )?;
            let tau = |dir: f64| {
                let i = (dir + 1.) as usize;
                (r.source_ohm + ohm * rd[i]) * farad * cd[i]
            };
            let db = |f: f64, dir: f64| 10. * (1. + (TAU * f * tau(dir)).powi(2)).log10();
            // Do not count extra amplifier roll-off toward stopband compliance.
            let pass = db(r.pass_hz, 1.) + 10. * (1. + (r.pass_hz / gbw).powi(2)).log10();
            let stop = db(r.stop_hz, -1.);
            let margin = (r.max_loss_db - pass).min(stop - r.min_stop_db);
            let ok = margin >= 0.;
            if ok && choice.is_none_or(|(_, best)| margin > best) {
                choice = Some((rows.len(), margin));
            }
            rows.push(json!({"resistor":a,"capacitor":b,"ohm":ohm,"farad":farad,
                "tau_s":[tau(-1.),tau(0.),tau(1.)],"pass_loss_db":pass,"stop_loss_db":stop,
                "margin_db":margin,"feasible":ok}));
        }
    }
    let (index, _) = choice.ok_or("E_ANALOG no tolerance-safe RC")?;
    let selected = &rows[index];
    let tau = number(selected, "farad")? * (number(selected, "ohm")? + r.source_ohm);
    // Replay the nominal front end through the native AC matrix solver. The
    // follower is represented as a unity controlled source with typical GBW.
    let model = json!({"parts":[["V","V","IN","0",0,{"ac":1}],
         ["RS","R","IN","SRC",r.source_ohm],["RF","R","SRC","F",selected["ohm"]],
         ["CF","C","F","0",selected["farad"]],["BUF","E","B","0",1,{"cp":"F","cn":"0"}],
         ["POLE_R","R","B","ADC",1],["POLE_C","C","ADC","0",1./(TAU*gbw)]]});
    let mut replay = vec![];
    for f in [r.pass_hz, r.stop_hz] {
        let q = json!({"op":"ac","in":"IN","out":"ADC","start":f,"stop":f,"points":1});
        let ac = crate::electric::run(&model, &q)?;
        let calc = -number(&ac["metrics"], "peak_db")?;
        let formula = 10. * ((1. + (TAU * f * tau).powi(2)) * (1. + (f / gbw).powi(2))).log10();
        require(
            ac["status"] == "pass" && (calc - formula).abs() < 1e-7,
            "AC model mismatch",
        )?;
        replay.push(json!({"hz":f,"loss_db":calc,"error_db":calc-formula,"numeric":ac["numeric"]}));
    }
    Ok(
        json!({"selected":selected,"evaluated":rows,"chosen_index":index,"eir":model,"nominal_ac":replay,
             "assumptions":"First order RC, source resistance exact, unloaded resistive input. Typical unity follower pole. No switched ADC input or compensation model."}),
    )
}

fn timing(r: &Request, book: &Book) -> V {
    let spec = &book.interfaces["adc"];
    let adc = book.get(text(spec, "mpn")?)?;
    let clock = r
        .sclk_hz
        .unwrap_or(number(&book.interfaces["spi"], "sclk_hz")?);
    require(
        (number(spec, "min_sclk_hz")?..=number(spec, "max_sclk_hz")?).contains(&clock)
            && r.rate_hz <= number(spec, "max_sps")?
            && adc.parameters["serial"] == "tristate_output",
        "ADC rate or tri-state",
    )?;
    if spec.get("conversion_min_ns").is_some() {
        return converters::timing(r, spec, adc, clock);
    }
    let period = 1e9 / clock;
    let frames = number(spec, "frame_clocks")?;
    let window = 1e9 / (r.channels as f64 * r.rate_hz);
    let last = period * (frames - 0.5);
    let release = number(spec, "release_max_ns")?;
    let quiet = number(spec, "quiet_min_ns")?;
    // Only one chip-select asserted. Check both the final falling edge and CS rise.
    let gap = window - period * frames;
    let setup = period * 0.5 - number(spec, "setup_min_ns")?.max(number(spec, "enable_max_ns")?);
    let data = period - number(spec, "access_max_ns")?;
    let acquisition =
        window * r.channels as f64 - period * frames - number(&adc.limits, "acquisition_max_ns")?;
    require(
        gap >= quiet + release && setup >= 0. && data > 0. && acquisition >= 0.,
        "SPI release or acquisition margin",
    )?;
    Ok(
        json!({"host_required":true,"clock_idle":"high","capture_edge":"falling",
        "sclk_hz":clock,"bits_per_frame":frames,"slot_ns":window,"sample_on":"CS falling",
        "first_fall_ns":period/2.,"last_fall_ns":last,"cs_low_ns":frames*period,
        "release_max_ns":release,"quiet_min_ns":quiet,"idle_margin_ns":gap-release-quiet,
        "release_margin_ns":window-last-release,"quiet_margin_ns":window-last-release-quiet,
        "first_margin_ns":setup,"next_bit_setup_available_ns":data,
        "hold_available_ns":number(spec,"hold_min_ns")?,"acquisition_margin_ns":acquisition,
        "schedule":(1..=r.channels).map(|i|format!("CS{i}")).collect::<Vec<_>>(),"startup":if r.channels == 2 {"Both CS high. After supply stabilizes discard one complete frame per ADC."}
        else {"All CS high. After supply stabilizes discard one complete frame per ADC."},
        "scope":"Mutually exclusive active-low CS required. Shared tri-state SDATA. Host pad limits, timing and signal quality unverified."}),
    )
}

pub(super) fn screen(r: &Request, b: &Book) -> V {
    let cfg = &b.interfaces;
    let adc = &cfg["adc"];
    let reference = &cfg["reference"];
    let buf = &cfg["buffer"];
    let a = b.get(text(adc, "mpn")?)?;
    let f = b.get(text(reference, "mpn")?)?;
    let u = b.get(text(buf, "mpn")?)?;
    let p = b.get(text(&cfg["spi"], "pullup_mpn")?)?;
    let bits: usize = parse(&adc["bits"])?;
    let v = number(reference, "output_v")?;
    let supply = [
        r.supply_v * (1. - r.input_tolerance),
        r.supply_v * (1. + r.input_tolerance),
    ];
    let [lo, hi] = bounds(&f.limits, "voltage_v")?;
    require(
        (0.0..=0.2).contains(&r.input_tolerance)
            && supply[0] >= lo
            && supply[1] <= hi
            && supply[0] >= v + number(reference, "dropout_max_v")?,
        "reference headroom",
    )?;
    require(
        (1..=24).contains(&bits)
            && r.min_bits > 0
            && r.min_bits <= bits
            && a.parameters["bits"] == bits
            && a.parameters["reference"] == "VDD"
            && f.parameters["output_v"] == v
            && (r.logic_v - v).abs() < 1e-9
            && (r.channels == 2 || (r.embedded && matches!(r.fanout(), 2 | 4))),
        "ADC bits, channel count or logic level",
    )?;
    require(
        r.input_v[0] > 0.
            && r.input_v[0] < r.input_v[1]
            && r.input_v[1] < v
            && (0.1..=1e7).contains(&r.source_ohm)
            && (1.0..=1e6).contains(&r.rate_hz)
            && r.pass_hz > 0.
            && r.pass_hz < r.stop_hz
            && r.stop_hz <= r.rate_hz / 2.
            && r.max_loss_db > 0.
            && r.min_stop_db > r.max_loss_db
            && (1e-9..=0.2).contains(&r.max_dc_fraction),
        "analog input or frequency requirements",
    )?;
    let [low, high] = r.ambient_c.unwrap_or([0., 45.]);
    require(low <= high && high <= 70. && low >= -40., "ambient")?;
    let rise = r.project.map_or(30., |v| v[0]);
    for part in [u, f, a] {
        let [cold, hot] = bounds(&part.limits, "ambient_c")?;
        require(
            cold <= low && high + rise <= hot,
            "component temperature under declared rise",
        )?;
    }
    let dt = (25. - low).abs().max((high + rise - 25.).abs());
    let [cold, hot] = bounds(&f.limits, "ambient_c")?;
    let rated = number(reference, "rated_ma")?;
    let tolerance = number(&f.limits, "initial_pct_25c")? / 100.
        + 1e-6
            * (number(&f.limits, "drift_box_ppm_per_k")? * (hot - cold)
                + number(&f.limits, "line_ppm_per_v")? * (hi - v)
                + number(&f.limits, "source_ppm_per_ma")? * rated);
    let v_min = v * (1. - tolerance);
    let v_max = v * (1. + tolerance);
    for chip in [u, a] {
        let [lo, hi] = bounds(&chip.limits, "voltage_v")?;
        require(lo <= v_min && hi >= v_max, "regulated voltage")?;
    }
    if let Some(bounds) = a.limits.get("model_voltage_v") {
        let [lo, hi] = parse::<[f64; 2]>(bounds)?;
        require(lo <= v_min && v_max <= hi, "ADC model voltage")?;
    }
    let pull_ohm = number(&p.parameters, "r_ohm")? * factors(&p.parameters, dt)?[0];
    let pull_ma = 1000. * v_max / pull_ohm;
    let adc_ma = number(adc, "iq_test_ma")?;
    let channels = r.channels as f64;
    let buf_ma = (number(&u.limits, "iq_max_ua_per_channel_at_5v5")?
        + number(&a.limits, "input_leak_ua")?)
        * (channels * 0.001);
    // The receiver and all inactive converters share the SDATA test load.
    // CS and SCLK are driven by the host.
    let sdata_ma = 0.2;
    let inactive = r.fanout() as f64 - 1.;
    let leak = number(&a.limits, "sdata_off_leak_ua")? * inactive;
    let [min_duty, max_duty] = bounds(&a.limits, "duty_pct")?;
    let off = number(&a.limits, "sdata_off_cap_pf")? * inactive;
    require(
        min_duty <= 50.
            && max_duty >= 50.
            && off >= 0.
            && leak >= 0.
            && leak < sdata_ma * 1000.
            && adc
                .get("sdata_load_pf_test")
                .is_none_or(|v| v.as_f64().is_some_and(|c| c > off))
            && a.limits
                .get("v_digital_max_v")
                .is_none_or(|v| v.as_f64().is_some_and(|hi| r.logic_v.max(v_max) <= hi)),
        "ADC duty, digital voltage or shared data-line budget",
    )?;
    let load_ma = channels * adc_ma + buf_ma + pull_ma + sdata_ma;
    let iq_ma = 0.001 * number(&f.limits, "iq_max_ua")?;
    require(
        load_ma <= rated
            && rated == number(&f.limits, "rated_ma")?
            && pull_ma * v_max <= 1000. * number(&p.limits, "rated_w_70c")?,
        "load or pull power",
    )?;
    let mut cap_uf = [0., 0.];
    for (item, key, count) in [
        (reference, "output_bypass_mpn", 1.),
        (adc, "bypass_mpn", channels),
        (buf, "bypass_mpn", channels / 2.),
    ] {
        let part = b.get(text(item, key)?)?;
        let nominal = number(&part.parameters, "c_f")? * count * 1e6;
        let delta = number(&part.parameters, "tolerance_pct")? / 100.;
        cap_uf[0] += nominal * (1. - delta);
        cap_uf[1] += nominal * (1. + delta);
    }
    let [cmin, cmax] = bounds(&f.limits, "output_cap_uf")?;
    require(
        cmin <= cap_uf[0] && cap_uf[1] <= cmax,
        "reference capacitance",
    )?;
    let timing = timing(r, b)?;
    let filter = poles(r, b, dt, number(&u.parameters, "gbw_typ_hz")?)?;
    let rf = number(&filter["selected"], "ohm")?;
    let error_bias = number(&u.parameters, "input_bias_typ_pa")? * 1e-12 * (r.source_ohm + rf);
    let vos = 0.001 * number(&u.limits, "vos_max_mv_at_5v_midrail")?;
    let lsb = v / (1 << bits) as f64;
    let metric = if a.limits.get("tue_lsb").is_some() || adc.get("conversion_min_ns").is_some() {
        "tue_lsb"
    } else {
        "adc_b_grade_tue_lsb"
    };
    let tue = lsb * number(&a.limits, metric)?;
    require(tue >= 0., "ADC negative error bound")?;
    let fs = r.input_v[1] - r.input_v[0];
    let model_error =
        (vos + error_bias + r.input_v[1] * tolerance) / (1. - tolerance) + tue + 0.5 * lsb;
    require(
        r.input_v[0] > vos + error_bias
            && r.input_v[1] + vos + error_bias < v_min
            && model_error <= fs * r.max_dc_fraction,
        "ADC range or conditional DC error",
    )?;
    Ok(
        json!({"filter":filter,"spi":timing,"supply_v":supply,"reference_v":[v_min,v_max],
        "load_ma":load_ma,"input_ma":load_ma+iq_ma,"adc_ma":adc_ma,"buffer_ma":buf_ma,"pull_ma":pull_ma,
        "sdata_ma":sdata_ma,"external_sdata_budget_ua":sdata_ma*1000.-leak,"vref_monitor":"high impedance only",
        "capacitance_uf":cap_uf,"ambient_c":[low,high],"passive_temperature_c":[low,high+rise],"bits":bits,
        "dc":{"span_v":fs,"reference_fraction":tolerance,"lsb_v":lsb,"adc_tue_v":tue,
            "bias_typ_v":error_bias,"offset_at_5v_midrail_v":vos,"conditional_v":model_error,
            "conditional_fraction":model_error/fs,"limit_v":fs*r.max_dc_fraction,
            "guaranteed":false,"scope":"Datasheet test conditions differ. No guaranteed 3.3 V bias, offset, loaded swing, ADC acquisition, capacitor derating, noise or drift calibration."}}),
    )
}
