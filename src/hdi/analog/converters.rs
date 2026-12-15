//! Cross-package converter choice. Rebuild terminals, power returns, timing,
//! placement and copper for each device before comparing the results.
use super::*;
#[cfg(test)]
mod tests;

pub(super) fn timing(r: &Request, spec: &Value, adc: &assembly::Record, clock: f64) -> V {
    // SLAS465 Fig 1 and Table 1. A high-idle SCLK falling at T/2 gives
    // 2.5 periods of acquisition. The first zero precedes SCLK fall #1.
    let t = 1e9 / clock;
    let slot = 1e9 / (r.channels as f64 * r.rate_hz);
    let frames = number(spec, "frame_clocks")?;
    let sample = 2.5 * t;
    let conversion = 13. * t;
    let release = number(spec, "release_max_ns")?;
    let quiet = number(spec, "quiet_min_ns")?;
    let eoc = sample + conversion;
    let gap = slot - frames * t;
    let first = t * 0.5 - number(spec, "setup_min_ns")?.max(number(spec, "enable_max_ns")?);
    let data = t * 0.5 - number(spec, "access_max_ns")?;
    let acq = sample - number(spec, "acquisition_min_ns")?;
    let conv = conversion - number(spec, "conversion_min_ns")?;
    let [lo, hi] = parse::<[f64; 2]>(&adc.limits["duty_pct"])?;
    let budget = number(spec, "sdata_load_pf_test")? - number(&adc.limits, "sdata_off_cap_pf")?;
    require(
        lo <= 50.
            && hi >= 50.
            && frames == 16.
            && adc.parameters["leading_zeros"] == 4
            && t <= number(spec, "t_cycle_max_ns")?
            && first >= 0.
            && acq >= 0.
            && conv >= 0.
            && data > 0.
            && gap >= number(spec, "cs_high_min_ns")?
            && gap >= release + quiet
            && budget > 0.,
        "shared ADC sample, conversion, access or release margin",
    )?;
    Ok(
        json!({"host_required":true,"clock_idle":"high","capture_edge":"rising","valid_rising_edges":[4,15],"ignore_rising_edges":[1,2,3,16],"shift":"MSB changes at fall 4, LSB at fall 15, high impedance after fall 16. Discard final floating cycle.",
        "sclk_hz":clock,"bits_per_frame":frames,"slot_ns":slot,"sample_on":"third SCLK falling","first_fall_ns":t*0.5,
        "last_fall_ns":eoc,"cs_low_ns":frames*t,"release_max_ns":release,"quiet_min_ns":quiet,"idle_margin_ns":gap-release-quiet,
        "release_margin_ns":slot-eoc-release,"quiet_margin_ns":slot-eoc-release-quiet,"first_margin_ns":first,"next_bit_setup_available_ns":data,
        "hold_available_ns":t*0.5+number(spec,"hold_min_ns")?.min(number(spec,"hold_eoc_min_ns")?),
        "acquisition_ns":sample,"conversion_ns":conversion,"acquisition_margin_ns":acq,"conversion_margin_ns":conv,
        "schedule":["CS1","CS2"],"startup":"After VDD stabilizes initialize CS low then high on each ADC separately. Discard initial conversions. Shared data contention before both devices reach high impedance is unverified.",
        "test_edge_ns":spec["edge_ns_test"],"sdata_load_test_pf":spec["sdata_load_pf_test"],"nominal_sdata_pf_after_inactive_output":budget,
        "scope":spec["scope"],"assumptions":"CPOL=1 CPHA=1. 50% duty. No host, switched load, timing tolerance, startup contention or route SI closure. RC before the buffer does not isolate ADC kickback."}),
    )
}

fn substitute(b: &mut Book, mut ext: Book) -> Res<()> {
    let spec = ext.interfaces["adc"].take();
    let mpn = text(&spec, "mpn")?;
    let record = ext.parts.remove(mpn).ok_or("E_BOOK ADC not found")?;
    let bypass = &b.get(text(&spec, "bypass_mpn")?)?.parameters;
    require(
        record.parameters["serial"] == "tristate_output"
            && (number(&record.parameters, "bypass_nf")? - number(bypass, "c_f")? * 1e9).abs()
                < 1e-8,
        "ADC bypass or tri-state mismatch",
    )?;
    require(
        b.parts.insert(mpn.into(), record).is_none(),
        "duplicate converter",
    )?;
    b.interfaces["adc"] = spec;
    Ok(())
}

fn score(v: &Value, amps: f64) -> (bool, bool, std::cmp::Reverse<u64>, std::cmp::Reverse<u64>) {
    let ph = &v["physical"];
    let worst = ph["spread_rise_k"]
        .as_f64()
        .unwrap_or(f64::MAX)
        .max(ph["single_pin_rise_k"].as_f64().unwrap_or(f64::MAX));
    (
        v["ok"] == true,
        v["geometry_ok"] == true,
        std::cmp::Reverse(worst.to_bits()),
        std::cmp::Reverse(amps.to_bits()),
    )
}

pub(super) fn select(r: &Request, stage: &str, solver: &str, out: Option<&Path>) -> V {
    let mut b = Book::read("analog", "AnalogParts/1")?;
    let base = text(&b.interfaces["adc"], "mpn")?.to_owned();
    let pref = r.adc_choice.as_deref().unwrap_or(&base);
    let lib = library()?;
    let mut rows = vec![];
    let mut best = None;
    let mut winner = None;
    let mut ext = if pref == base {
        None
    } else {
        Some(Book::read("thermal_parts", "ThermalParts/1")?)
    };
    let mut options = vec![base.clone()];
    if let Some(catalog) = &ext {
        options.push(text(&catalog.interfaces["adc"], "mpn")?.to_owned())
    }
    for (i, mpn) in options.iter().enumerate() {
        if pref != "auto" && pref != mpn {
            continue;
        }
        if i > 0 {
            substitute(&mut b, ext.take().ok_or("E_BOOK missing alternative")?)?
        }
        let spec = &b.interfaces["adc"];
        let ma = number(spec, "iq_test_ma")?;
        require(ma > 0., "ADC current")?;
        match candidate(r, stage, solver, &lib, &b, out.is_some()) {
            Ok(mut result) => {
                let rank = score(&result, ma);
                let p = &result["physical"];
                let mut row = json!({"mpn":mpn,"ok":result["ok"],"status":result["status"],"key":result["key"],
                    "stress_ma_per_adc":ma,"spread_rise_k":p["spread_rise_k"],"single_pin_rise_k":p["single_pin_rise_k"],
                    "dc_v":result["dc"]["conditional_v"],"board_dc_v":p["dc_with_pair_drop_v"],"attempts":result["attempts"]});
                if r.detail {
                    row["trials"] = result["trials"].clone();
                    row["iq_test"] = json!({"v":spec["iq_test_v"],"sps":spec["iq_test_sps"],"hz":spec["iq_test_sclk_hz"]});
                    if let Some(x) = spec.get("scope") {
                        row["scope"] = x.clone()
                    }
                } else {
                    row = json!({"mpn":mpn,"ok":result["ok"],"status":result["status"],"single_pin_rise_k":p["single_pin_rise_k"]});
                }
                rows.push(row);
                if best.is_none_or(|old| rank > old) {
                    if r.adc_choice.is_some() {
                        result["adc_mpn"] = json!(mpn)
                    }
                    best = Some(rank);
                    winner = Some(result)
                }
            }
            Err(e) if pref == "auto" => {
                rows.push(json!({"mpn":mpn,"ok":false,"status":"rejected","error":e}))
            }
            Err(e) => return Err(e),
        }
    }
    require(!rows.is_empty(), "unknown ADC candidate")?;
    let mut result=winner.unwrap_or_else(||json!({"ok":false,"status":"no_eligible_converter","stage":stage,"qualified":false,"measured":false,"acceptance":"unknown"}));
    if r.adc_choice.is_some() {
        result["selection"] = json!({"candidates":rows});
        if r.detail {
            result["selection"]["objective"] = json!(
                "Same requested stage and budget per ADC. Prefer conditional checks, then complete geometry, then lower worst thermal rise and lower test current. No upper bound for actual supply current."
            );
        }
    }
    if let Some(path) = out {
        if result["ok"] == true {
            let board = Board::compile(parse(&result["solution"]["board"])?, &lib)?;
            let runs: Vec<Run> = parse(&result["solution"]["routes"])?;
            require(board.verify(&runs)?.is_empty(), "selected ADC geometry")?;
            cam::emit(path, &board, &runs)?;
            result["cam"] = json!("geometry_review_only");
        } else if result["geometry_ok"] == true {
            result["cam"] = json!("blocked")
        }
        if !r.detail {
            result
                .as_object_mut()
                .ok_or("E_ADC result")?
                .remove("solution");
        }
    }
    Ok(result)
}
