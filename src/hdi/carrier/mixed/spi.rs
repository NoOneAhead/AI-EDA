//! Static levels and launch/sample budgets across VCC and VREF. This
//! screen does not establish simultaneous power-up or data validity.
use super::*;

fn receiver<'a>(interfaces: &'a Value, mpn: &str) -> Res<Option<&'a Value>> {
    let other = interfaces
        .get("additional_receivers")
        .map(|v| v.as_array().ok_or("E_SPI receiver list"))
        .transpose()?;
    let mut rows = std::iter::once(&interfaces["receiver"])
        .chain(other.into_iter().flatten())
        .filter(|r| r["mpn"] == mpn);
    let chosen = rows.next();
    require(rows.next().is_none(), "duplicate serial receiver")?;
    Ok(chosen)
}

pub(in crate::hdi) fn describe(mpn: &str) -> V {
    let spec = assembly::Book::read("mixed_spi", "MixedSPI/1")?;
    let Some(r) = receiver(&spec.interfaces, mpn)? else {
        return Ok(Value::Null);
    };
    Ok(
        json!({"controller":spec.interfaces["controller"]["mpn"],"cpol":r["cpol"],"cpha":r["cpha"],
        "valid_edges":if r["cpha"] == 0 {&r["valid_falling_edges"]} else {&r["valid_rising_edges"]},
        "locator":r["locator"],"source_sha256":r["source_sha256"]}),
    )
}

pub(super) fn assess(d: &Value, old: &Value, analog: &Value) -> V {
    let spec = assembly::Book::read("mixed_spi", "MixedSPI/1")?;
    let ctrl = &spec.interfaces["controller"];
    let receiver = receiver(&spec.interfaces, text(d, "adc")?)?;
    let link = &d["port"];
    let bank = &ctrl["banks"][text(link, "unit")?];
    let Some(receiver) = receiver.filter(|_| ctrl["mpn"] == old["mcu"]) else {
        return Ok(json!({"status":"unsupported_combination","ok":false,"verified":false}));
    };
    let book = text(receiver, "book")?;
    require(
        !book.is_empty() && book.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_'),
        "invalid receiver book",
    )?;
    let (source, raw) = assembly::Book::document(book, text(receiver, "schema")?)?;
    let record: Value = serde_json::from_str(&raw).map_err(|e| format!("E_BOOK {e}"))?;
    let adc = &source.interfaces["adc"];
    let limits = &source.get(text(adc, "mpn")?)?.limits;
    let device = &record["parts"][text(receiver, "mpn")?];
    let timing = &d["analog"]["spi"];
    let falling = receiver["cpha"] == 0;
    let bits = parse::<usize>(&adc["bits"])?;
    let frames = parse::<usize>(&adc["frame_clocks"])?;
    require(
        bits > 0 && bits < frames && frames <= 64,
        "serial word length",
    )?;
    let valid = if falling {
        timing["capture_edge"] == "falling"
            && receiver["valid_falling_edges"] == json!([frames - bits + 1, frames])
            && receiver["first_fall_fraction"] == 0.5
    } else {
        receiver["cpha"] == 1
            && timing["capture_edge"] == "rising"
            && receiver["valid_rising_edges"] == json!([frames - bits, frames - 1])
            && timing["valid_rising_edges"] == receiver["valid_rising_edges"]
    };
    let pins: [String; 4] = parse(&bank["pins"])?;
    let ordinals: [u64; 4] = parse(&bank["pad_ordinals"])?;
    let chip = text(&d["mux"], "controller")?;
    for (i, id) in ["SCLK", "SDATA", "CS1"].into_iter().enumerate() {
        require(
            link["roles"][id]["terminal"] == format!("{chip}.{}", ordinals[i]),
            "incorrect SPI physical pad",
        )?;
    }
    let signal = &link["roles"];
    let ft = parse::<bool>(&bank["ft"])?;
    let divs: Vec<u64> = parse(&ctrl["spi_dividers"])?;
    require(
        adc["mpn"] == receiver["mpn"]
            && receiver["cpol"] == 1
            && valid
            && number(timing, "bits_per_frame")? == frames as f64
            && device["source"] == receiver["source"]
            && text(device, "source_sha256")? == text(receiver, "source_sha256")?
            && divs.contains(&parse(&link["divider"])?)
            && link["roles"]["SCLK"]["pin"] == pins[0]
            && signal["SDATA"]["pin"] == pins[1]
            && signal["CS1"]["pin"] == pins[2]
            && timing["clock_idle"] == "high"
            && receiver["clock_idle"] == timing["clock_idle"],
        "SPI pin or active window",
    )?;
    let [lo, hi]: [f64; 2] = parse(&d["analog"]["reference_v"])?;
    let v = number(&old["intent"], "rail_v")?;
    let tol = number(&old["intent"], "output_tolerance")?;
    let (vmin, vmax) = (v * (1. - tol), v * (1. + tol));
    let [low, high]: [f64; 2] = parse(&ctrl["vi_ttl_fraction"])?;
    let drop = number(ctrl, "vo_drop_v")?;
    let ceiling = if ft {
        number(ctrl, "ft_ceiling_v")?
    } else {
        vmin + number(ctrl, "standard_ceiling_above_vdd_v")?
    };
    let logic_limit = if let Some(v) = limits.get("v_digital_max_v") {
        parse::<f64>(v)?
    } else {
        number(receiver, "logic_screen_ceiling_v")?
    };
    let edge = if let Some(v) = adc.get("edge_ns_test") {
        parse::<f64>(v)?
    } else {
        number(receiver, "edge_ns_test")?
    };
    let margins = [
        vmin - drop - number(limits, "vih_min_v_at_3v")?,
        number(limits, "vil_max_v_at_3v")? - drop,
        logic_limit - vmax.max(hi),
        lo - number(limits, "voh_below_vdd_at_200ua")? - high * vmax,
        low * vmin - number(limits, "vol_max_v_at_200ua")?,
        ceiling - hi,
    ];
    let drift = number(&d["electrical"]["hse"], "frequency_fraction")?;
    let hz = number(link, "hz")?;
    let peak = hz * (1. + drift);
    let slow = hz * (1. - drift);
    let t = 1e9 / peak;
    let [a, b]: [f64; 2] = parse(&limits["duty_pct"])?;
    // Sampling on the launch edge captures the previous bit. Include the
    // CS-to-first-bit interval and the same-edge hold floor, including EOC.
    let (setup, hold) = if falling {
        let lead = t * number(receiver, "first_fall_fraction")?;
        let first = lead - number(adc, "enable_max_ns")? - number(ctrl, "setup_ns")?;
        let data = t - number(adc, "access_max_ns")? - number(ctrl, "setup_ns")?;
        (
            first.min(data).min(lead - number(adc, "setup_min_ns")?),
            number(adc, "hold_min_ns")? - number(ctrl, "hold_ns")?,
        )
    } else {
        (
            t * (1. - b * 0.01) - number(adc, "access_max_ns")? - number(ctrl, "setup_ns")?,
            t * a * 0.01 + number(adc, "hold_min_ns")?.min(number(adc, "hold_eoc_min_ns")?)
                - number(ctrl, "hold_ns")?,
        )
    };
    let rate = number(analog, "rate_hz")?;
    let hclk = number(&d["electrical"]["i2c"], "hclk_hz")?;
    let slots = rate * number(analog, "channels")?;
    let count = hclk / slots;
    let period = 1e9 / slots;
    let quiet = period / (1. + drift)
        - number(adc, "frame_clocks")? * 1e9 / slow
        - number(adc, "release_max_ns")?
        - number(adc, "quiet_min_ns")?;
    require(
        0. < low
            && low < high
            && high <= 1.
            && 0. < a
            && a <= 50.
            && (50. ..100.).contains(&b)
            && slow > 0.
            && vmin > 0.,
        "serial domain limits",
    )?;
    let [rail_lo, rail_hi]: [f64; 2] = parse(&ctrl["vo_supply_exclusive_v"])?;
    let ok = rail_lo < vmin
        && vmax < rail_hi
        && lo >= 2.5
        && hi <= 3.6
        && margins.iter().all(|v| *v >= 0.)
        && peak <= number(ctrl, "spi_hz_max")?
        && setup >= 0.
        && hold >= 0.
        && quiet >= 0.;
    let mut report = json!({"ok":ok,"status":if ok{"conditional"}else{"failed"},"verified":false,
 "endpoints_v":{"VCC":[vmin,vmax],"VREF":[lo,hi]},
 "logic_margin_v":{"out_high":margins[0],"out_low":margins[1],"adc_ceiling":margins[2],
 "in_high":margins[3],"in_low":margins[4],"host_ceiling":margins[5]},
 "sclk_hz":[slow,peak],"min_setup_before_pcb_ns":setup,"min_hold_before_pcb_ns":hold,"inter_frame_spare_ns":quiet,
 "nominal_ticks_per_slot":count,"nominal_integer_ticks":(count-count.round()).abs()<1e-8,
 "ideal_divider_rate_hz_per_channel":[rate*(1.-drift),rate*(1.+drift)],
 "host_edge_ns_at_test_load":ctrl["edge_ns_max"],"receiver_test_edge_ns":if adc.get("edge_ns_test").is_some(){adc["edge_ns_test"].clone()}else{receiver["edge_ns_test"].clone()},
 "edge_covered_by_test":number(ctrl,"edge_ns_max")?<=edge,
 "limits":["data-sheet test currents only","independent input corners","clock duty sensitivity only",
 "no line delay, skew, loading, off-state leakage, pull contention, startup or back-power guarantee",
 "requested sample rate treated as nominal, divider ratio is not a scheduled conversion"],
 "source":ctrl["source"],"locator":ctrl["locator"]});
    if falling {
        report["receiver"] = receiver.clone();
        report["logic_ceiling_basis"] = json!("domain screen only");
    }
    Ok(report)
}
