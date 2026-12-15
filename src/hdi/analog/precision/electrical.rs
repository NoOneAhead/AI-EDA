//! Conditional component budget. Do not reinterpret a typical noise
//! density, table test point or unknown bias limit as a guaranteed bound.
use super::*;

fn timing(r: &Request, adc: &Value, tau: f64) -> V {
    let get = |k| number(adc, k);
    let sclk = r.sclk_hz.unwrap_or(get("spi_hz")?);
    let tol = get("clock_tolerance")?;
    let clk = get("clock_hz")?;
    let tmod = get("mod_div")? / clk;
    let delay = get("delay_tmod")?;
    let conversion = (get("first_tmod")? + delay) * tmod / (1. - tol);
    let shortest_delay = delay * tmod / (1. + tol);
    let period_ns = 1e9 / sclk;
    // WREG INPMUX, START and RDATA plus three bytes, no STATUS or CRC.
    // One microsecond guard on both sides and high between each transaction.
    let serial = 64. / sclk + 9e-6;
    let slot = 1. / (r.channels as f64 * r.rate_hz);
    require(
        (1e4..=1e7).contains(&sclk)
            && period_ns / 2. >= 40.
            && period_ns / 2. > 30.
            && (0.0..1.).contains(&tol)
            && conversion > 0.
            && shortest_delay > 0.
            && (8. / sclk) < 32768. / (clk * (1. + tol))
            && slot >= conversion + serial,
        "multiplexed rate or SPI timing",
    )?;
    let residual = (r.input_v[1] - r.input_v[0]) * (-shortest_delay / tau).exp();
    Ok(
        json!({"mode":"single-shot low latency, PGA bypass, x1, chop off, external reference, positive buffer only",
        "mux":"One WREG INPMUX, START command with START/SYNC low, DRDY wait, RDATA. No STATUS, CRC or IDAC.",
        "data_sps":get("data_sps")?,"sclk_hz":sclk,"serial_clocks":64,"host_guard_us":9,"serial_us":serial*1e6,
        "min_delay_us":shortest_delay*1e6,"conversion_max_us":conversion*1e6,"slot_us":slot*1e6,
        "remaining_host_us":(slot-conversion-serial)*1e6,"max_channel_sps":1./(r.channels as f64*(conversion+serial)),
        "read_setup_before_falling_ns":period_ns/2.-30.,"reset_wait_us":4096./(clk*(1.-tol))*1e6,
        "rc_step_mv":residual*1e3,
        "scope":"Settled steady operation only. 50 percent SCLK, 20 pF and 100k load condition. Require external setup and hold, startup reference settling and DRDY service. No host implementation."}),
    )
}

pub(super) fn screen(r: &Request, b: &Book) -> V {
    let c = &b.interfaces;
    let adc = &c["adc"];
    let reference = &c["reference"];
    let mpn = |k| text(&c["passives"], k);
    let regulator = b.get(mpn("ldo")?)?;
    let param = |k| b.get(mpn(k)?).map(|v| &v.parameters);
    let a = |k| number(adc, k);
    let rf = |k| number(reference, k);
    let reg = |k| number(&regulator.limits, k);
    let bits = parse::<usize>(&adc["bits"])?;
    let [amin, amax]: [f64; 2] = parse(&adc["avdd_v"])?;
    let [dmin, dmax]: [f64; 2] = parse(&adc["dvdd_v"])?;
    let vref = rf("output_v")?;
    let [lo, hi] = r.input_v;
    let [cold, hot] = r.ambient_c;
    let temperature = (25. - cold).abs().max((hot + 30. - 25.).abs());
    let vin = [
        r.supply_v * (1. - r.input_tolerance),
        r.supply_v * (1. + r.input_tolerance),
    ];
    let avdd_min = vin[0] - 0.03 * r.supply_v;
    let tol = reg("output_tolerance")?;
    let logic = number(&regulator.parameters, "output_v")?;
    let dvdd = [logic * (1. - tol - 0.03), logic * (1. + tol)];
    let [ldo_min, ldo_max]: [f64; 2] = parse(&regulator.limits["input_v"])?;
    require(
        (1..=4).contains(&r.channels)
            && r.channels <= parse::<usize>(&adc["channels"])?
            && (1..=bits).contains(&r.min_bits)
            && (1..=32).contains(&bits)
            && r.logic_v == logic
            && (1e-3..=a("data_sps")?).contains(&r.rate_hz)
            && (0.0..=1e5).contains(&r.source_ohm)
            && lo >= 0.
            && lo < hi
            && hi < vref
            && (0.0..=0.2).contains(&r.input_tolerance)
            && (-40.0..=55.).contains(&cold)
            && cold <= hot
            && hot + 30. <= 85.
            && (1e-9..=100.).contains(&r.max_input_error_mv)
            && (1e-9..=100.).contains(&r.max_reference_pp_mv),
        "precision limits",
    )?;
    require(
        amin <= avdd_min
            && avdd_min >= ldo_min
            && vin[1] <= amax
            && vin[1] <= ldo_max
            && avdd_min >= dvdd[1] + reg("dropout_max_v")?
            && dvdd[0] >= dmin
            && dvdd[1] <= dmax,
        "precision supply",
    )?;

    let coeff = |p: &Value| -> Res<f64> {
        Ok((1. + number(p, "tolerance_pct")? * 0.01)
            * (1. + number(p, "tcr_ppm_per_k")? * 1e-6 * temperature))
    };
    let mode = &c["mode"];
    require(
        mode["type"] == "single_shot"
            && mode["clock"] == "internal"
            && mode["filter"] == "low_latency"
            && mode["gain"] == 1
            && mode["pga_bypass"] == true
            && mode["refp_buffer"] == true
            && mode["refn_buffer"] == false
            && mode["external_reference_pair"] == 0
            && [
                "chop",
                "status",
                "crc",
                "gpio",
                "idac",
                "internal_reference",
            ]
            .iter()
            .all(|k| mode[*k] == false)
            && mode["spi_mode"] == 1
            && mode["spi_clocks_per_channel"] == 64,
        "unreviewed conversion mode",
    )?;
    let series = text(mode, "analog_series")?;
    let rs = &b.get(series)?.parameters;
    let cs = param("filter")?;
    let rmax = r.source_ohm + number(rs, "r_ohm")? * coeff(rs)?;
    let cmax = number(cs, "c_f")? * coeff(cs)?;
    let lower = |p: &Value| -> Res<f64> {
        Ok((1. - number(p, "tolerance_pct")? * 0.01)
            * (1. - number(p, "tcr_ppm_per_k")? * 1e-6 * temperature))
    };
    let tau_min = number(rs, "r_ohm")? * lower(rs)? * number(cs, "c_f")? * lower(cs)?;
    let tau = rmax * cmax;
    require(tau > 0. && tau.is_finite(), "input filter")?;
    let corner = [
        1. / (std::f64::consts::TAU * tau),
        1. / (std::f64::consts::TAU * tau_min),
    ];
    let in_guide = corner[0] >= a("data_sps")? && corner[1] <= 10. * a("data_sps")?;
    let schedule = timing(r, adc, tau)?;
    // Line regulation referred to the manufacturer's test rail. Box
    // drift is specified across the entire reference temperature span.
    let supply = vref + 0.5;
    let line = (avdd_min - supply).abs().max((vin[1] - supply).abs());
    let static_ppm = rf("initial_ppm")?
        + rf("tcr_ppm_per_k")? * rf("box_span_k")?
        + rf("line_ppm_per_v")? * line
        + rf("load_source_ppm_per_ma")?.max(rf("load_sink_ppm_per_ma")?) * super::REF_LOAD_MA;
    let ripple = r.max_reference_pp_mv * 1e-3 / vref;
    let deviation = static_ppm * 1e-6 + ripple;
    require(
        deviation < 1.
            && hi < vref * (1. - deviation)
            && avdd_min >= vref * (1. + deviation) + rf("dropout_max_v")?,
        "precision reference range",
    )?;
    let offset = (a("offset_uv")? + a("offset_drift_nv_per_k")? * temperature * 1e-3) * 1e-3;
    let gain = (a("gain_ppm")? + a("gain_drift_ppm_per_k")? * temperature) * 1e-6;
    let max_span = 2. * vref * (1. + deviation);
    let inl = max_span * a("inl_ppm_fsr")? * 1e-3;
    let lsb = max_span * 1000. / 2f64.powi(bits as i32);
    let psrr = ((vin[1] - avdd_min) * 10f64.powf(-a("psrr_avdd_db")? / 20.)
        + (dvdd[1] - dvdd[0]) * 10f64.powf(-a("psrr_dvdd_db")? / 20.))
        * 1e3;
    let cmrr = vin[1] * 0.5 * 10f64.powf(-a("cmrr_db")? / 20.) * 1e3;
    let settle = number(&schedule, "rc_step_mv")?;
    let bias = a("bias_na_typ")? * rmax * 1e-6;
    let flat = offset + inl + psrr + cmrr + settle + 0.5 * lsb + bias;
    // Bound independent signed gain and reference extremes by the worst
    // rational transfer, including their interaction with the additive terms.
    let bound = |e: f64| (hi * 1e3 * (gain + e) + (1. + gain) * flat) / (1. - e);
    let base = bound(static_ppm * 1e-6);
    let total = bound(deviation);
    let remaining = r.max_input_error_mv - total;
    let low_pp = rf("noise_ppm_pp_typ")? * vref * 1e-3;
    let scope = if remaining < 0. {
        "conditional_budget_exceeded"
    } else {
        "open_terms"
    };
    Ok(
        json!({"status":scope,"guaranteed":false,"input_v":r.input_v,"supply_v":vin,"avdd_if_budget_met_v":[avdd_min,vin[1]],
        "dvdd_if_budget_met_v":dvdd,"temperature_c":[cold,hot+30.],"schedule":schedule,
        "filter":{"resistor":series,"capacitor":mpn("filter")?,"tau_max_us":tau*1e6,"total_r_max_ohm":rmax,
            "corner_hz":corner,"within_nominal_odr_to_10x":in_guide,
            "c_max_f":cmax,"scope":"First order step. Switch charge, external settling, anti-alias spectrum and capacitor leakage excluded."},
        "reference":{"v":vref,"static_ppm":static_ppm,"load_ma_assumed":super::REF_LOAD_MA,
            "range_if_budget_met_v":[vref*(1.-deviation),vref*(1.+deviation)],"noise_mv_pp_typ_0p1_10hz":low_pp,
            "noise_mv_rms_typ_10_1000hz":rf("noise_ppm_rms_typ")?*vref*1e-3,
            "required_mv_pp":r.max_reference_pp_mv,"board_ripple_mv_pp":null,"ripple_verified":false,
            "scope":"0.1 to 10 Hz typical peak-to-peak and 10 Hz to 1 kHz typical RMS are separate. Full allowed peak-to-peak excursion is charged to the error budget."},
        "converter":{"mpn":text(adc,"mpn")?,"bits":bits,"gain_fraction":gain,"offset_mv":offset,"inl_mv":inl,"lsb_mv":lsb,"psrr_mv":psrr,"cmrr_mv":cmrr,"bias_mv_typ":bias},
        "budget":{"base_mv":base,"conditional_mv":total,"remaining_mv":remaining,"limit_mv":r.max_input_error_mv,
            "remaining_if_all_leakage_na":remaining.max(0.)*(1.-deviation)/(1.+gain)/rmax*1e6,
            "sensitivity_mv_per_mv_reference":(hi*1e3+flat)*(1.+gain)/(1.-deviation).powi(2)/(vref*1e3)},
        "unbounded":["ADC INL test at half supply common mode. Absolute bias typical only, excluding 0 V.",
            "Reference load, capacitor bias and ESR, PCB offsets, hysteresis, aging and switched interference.",
            "Missing full-temperature converter noise and interface timing under actual loading."]}),
    )
}
