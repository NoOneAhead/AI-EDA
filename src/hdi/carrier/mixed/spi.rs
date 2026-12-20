//! Static levels and launch/sample budgets across VCC and VREF. This
//! screen does not establish simultaneous power-up or data validity.
use super::*;

pub(in crate::hdi) fn summarize_buses(d: &Value, answer: &mut Value) {
    let Some(buses) = d["port"]["buses"].as_array() else {
        return;
    };
    let mut rows = vec![];
    for (i, bus) in buses.iter().enumerate() {
        let timing = &d["spi_screen"]["buses"][i];
        rows.push(
            json!({"unit":bus["unit"],"channels":bus["channels"],"divider":bus["divider"],
          "hz":bus["hz"],"spare_pf_before_pcb_typ":timing["spare_pf_before_pcb_typ"]}),
        );
    }
    answer["port"]["buses"] = json!(rows);
    answer["port"]["interleaved_only"] = json!(true);
}

pub(super) fn groups(q: &Value) -> Res<Vec<usize>> {
    let Some(values) = q["composition"].get("spi_groups") else {
        return Ok(vec![]);
    };
    let rows: Vec<usize> = parse(values)?;
    require(
        !rows.is_empty() && analog::valid_groups(parse(&q["analog"]["channels"])?, &rows),
        "incomplete SPI groups",
    )?;
    Ok(rows)
}

pub(super) fn frequency(e: &Value, lane: &Value) -> Res<f64> {
    match lane["unit"].as_str() {
        Some("SPI1") => number(&e["i2c"], "hclk_hz"),
        Some("SPI2") => number(&e["i2c"], "pclk1_hz"),
        _ => Err("E_MUX unmodeled source clock".into()),
    }
}

// An upper bound on the common wire rate. Exclude only impossible requests.
// Input setup and the converter model are still checked at both clock corners.
pub(super) fn receiver(q: &Value, clocks: &[f64], drift: f64) -> Res<Option<String>> {
    if clocks.is_empty() {
        return Ok(None);
    }
    let model = assembly::Book::read("mixed_spi", "MixedSPI/1")?;
    let ctrl = &model.interfaces["controller"];
    let receiver = &model.interfaces["receiver"];
    let source = assembly::Book::read("thermal_parts", "ThermalParts/1")?;
    let adc = &source.interfaces["adc"];
    let divisors: Vec<u64> = parse(&ctrl["spi_dividers"])?;
    let limit = number(ctrl, "spi_hz_max")?.min(number(adc, "max_sclk_hz")?);
    let low = number(adc, "min_sclk_hz")?;
    require(
        receiver["mpn"] == adc["mpn"]
            && (0.0..1.).contains(&drift)
            && divisors.iter().all(|&d| d > 0),
        "E_MUX invalid SPI receiver model",
    )?;
    let fastest=divisors.iter().map(|d|clocks[0]/ *d as f64)
        .filter(|&hz| hz*(1.+drift)<=limit && hz*(1.-drift)>=low
            && clocks.iter().all(|f|divisors.iter().any(|&d|f/d as f64==hz)))
        .max_by(f64::total_cmp).ok_or("E_MODULE_SCHEDULE terminal=SCLK no common divider in the registered ADC clock interval")?;
    let n = number(&q["analog"], "channels")?;
    let rate = number(&q["analog"], "rate_hz")?;
    let min_slot = (1. + drift)
        * (number(adc, "frame_clocks")? * 1e9 / (fastest * (1. - drift))
            + number(adc, "release_max_ns")?
            + number(adc, "quiet_min_ns")?);
    let ceiling = 1e9 / (min_slot * n);
    if rate > ceiling {
        return Err(format!(
            "E_MODULE_SCHEDULE terminal=SCLK channels={n} rate_hz={rate} max_rate_hz={ceiling} common_sclk_hz={fastest} min_slot_ns={min_slot} serialized frame and release"
        ));
    }
    Ok(Some(text(receiver, "mpn")?.to_string()))
}

pub(super) fn assess(d: &Value, old: &Value, analog: &Value) -> V {
    let port = &d["port"];
    let Some(buses) = port.get("buses") else {
        return assess_unit(d, old, analog, port, ["SCLK", "SDATA", "CS1"]);
    };
    let source = assembly::Book::read("thermal_parts", "ThermalParts/1")?;
    let adc = &source.interfaces["adc"];
    let limits = &source.get(text(adc, "mpn")?)?.limits;
    let cap = number(limits, "sdata_off_cap_pf")?;
    let test = number(adc, "sdata_load_pf_test")?;
    let spec = assembly::Book::read("mixed_spi", "MixedSPI/1")?;
    let input = number(&spec.interfaces["controller"], "input_pf_typ")?;
    let mut reports = vec![];
    for bus in buses.as_array().ok_or("E_MUX SPI groups")? {
        let keys = [
            text(bus, "clock")?,
            text(bus, "data")?,
            text(bus, "select")?,
        ];
        let mut report = assess_unit(d, old, analog, bus, keys)?;
        if report["status"] == "unsupported_combination" {
            return Ok(report);
        }
        let width = bus["channels"]
            .as_array()
            .ok_or("E_MUX SPI channels")?
            .len();
        let inactive = (width as f64 - 1.) * cap;
        let spare = test - inactive - input;
        require(
            (2..=4).contains(&width)
                && spare > 0.
                && frequency(&d["electrical"], bus)? / number(bus, "divider")?
                    == number(port, "hz")?,
            "E_MUX SPI load or frequency",
        )?;
        report["unit"] = bus["unit"].clone();
        report["inactive_pf"] = json!(inactive);
        report["spare_pf_before_pcb_typ"] = json!(spare);
        reports.push(report);
    }
    require(reports.len() == 2, "E_MUX missing SPI unit")?;
    let mut screen = reports[0].clone();
    let fields = screen.as_object_mut().ok_or("E_MUX SPI report")?;
    for field in ["unit", "inactive_pf", "spare_pf_before_pcb_typ"] {
        fields.remove(field);
    }
    for field in [
        "min_setup_before_pcb_ns",
        "min_hold_before_pcb_ns",
        "inter_frame_spare_ns",
    ] {
        screen[field] = json!(number(&reports[0], field)?.min(number(&reports[1], field)?));
    }
    for (key, v) in screen["logic_margin_v"]
        .as_object_mut()
        .ok_or("E_MUX margins")?
    {
        *v = json!(
            number(&reports[0]["logic_margin_v"], key)?
                .min(number(&reports[1]["logic_margin_v"], key)?)
        );
    }
    if reports.iter().any(|r| r["ok"] != true) {
        screen["ok"] = json!(false);
        screen["status"] = json!("failed");
    }
    screen["buses"] = json!(reports);
    screen["schedule_scope"] = json!(
        "One active converter across all receive buses. Remaining capacitance uses typical MCU input, before board parasitics. No simultaneous operation or startup guarantee."
    );
    Ok(screen)
}

fn assess_unit(d: &Value, old: &Value, analog: &Value, link: &Value, keys: [&str; 3]) -> V {
    let spec = assembly::Book::read("mixed_spi", "MixedSPI/1")?;
    let ctrl = &spec.interfaces["controller"];
    let receiver = &spec.interfaces["receiver"];
    let signal = &d["port"]["roles"];
    let bank = &ctrl["banks"][text(link, "unit")?];
    if ctrl["mpn"] != old["mcu"] || receiver["mpn"] != d["adc"] {
        return Ok(json!({"status":"unsupported_combination","ok":false,"verified":false}));
    }
    let source = assembly::Book::read("thermal_parts", "ThermalParts/1")?;
    let adc = &source.interfaces["adc"];
    let limits = &source.get(text(adc, "mpn")?)?.limits;
    let pins: [String; 4] = parse(&bank["pins"])?;
    let ordinals: [u64; 4] = parse(&bank["pad_ordinals"])?;
    let chip = text(&d["mux"], "controller")?;
    for (i, id) in keys.into_iter().enumerate() {
        require(
            signal[id]["terminal"] == format!("{chip}.{}", ordinals[i]),
            "incorrect SPI physical pad",
        )?;
    }
    let [sclk, sdata, cs] = keys;
    let ft = parse::<bool>(&bank["ft"])?;
    let divs: Vec<u64> = parse(&ctrl["spi_dividers"])?;
    require(
        adc["mpn"] == receiver["mpn"]
            && receiver["cpol"] == 1
            && receiver["cpha"] == 1
            && receiver["valid_rising_edges"] == json!([4, 15])
            && divs.contains(&parse(&link["divider"])?)
            && signal[sclk]["pin"] == pins[0]
            && signal[sdata]["pin"] == pins[1]
            && signal[cs]["pin"] == pins[2]
            && d["analog"]["spi"]["clock_idle"] == "high"
            && d["analog"]["spi"]["valid_rising_edges"] == receiver["valid_rising_edges"],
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
    let margins = [
        vmin - drop - number(limits, "vih_min_v_at_3v")?,
        number(limits, "vil_max_v_at_3v")? - drop,
        number(limits, "v_digital_max_v")? - vmax.max(hi),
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
    let setup = t * (1. - b * 0.01) - number(adc, "access_max_ns")? - number(ctrl, "setup_ns")?;
    let hold = t * a * 0.01 + number(adc, "hold_min_ns")?.min(number(adc, "hold_eoc_min_ns")?)
        - number(ctrl, "hold_ns")?;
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
    Ok(
        json!({"ok":ok,"status":if ok{"conditional"}else{"failed"},"verified":false,
 "endpoints_v":{"VCC":[vmin,vmax],"VREF":[lo,hi]},
 "logic_margin_v":{"out_high":margins[0],"out_low":margins[1],"adc_ceiling":margins[2],
 "in_high":margins[3],"in_low":margins[4],"host_ceiling":margins[5]},
 "sclk_hz":[slow,peak],"min_setup_before_pcb_ns":setup,"min_hold_before_pcb_ns":hold,"inter_frame_spare_ns":quiet,
 "nominal_ticks_per_slot":count,"nominal_integer_ticks":(count-count.round()).abs()<1e-8,
 "ideal_divider_rate_hz_per_channel":[rate*(1.-drift),rate*(1.+drift)],
 "host_edge_ns_at_test_load":ctrl["edge_ns_max"],"receiver_test_edge_ns":adc["edge_ns_test"],
 "edge_covered_by_test":number(ctrl,"edge_ns_max")?<=number(adc,"edge_ns_test")?,
 "limits":["data-sheet test currents only","independent input corners","clock duty sensitivity only",
 "no line delay, skew, loading, off-state leakage, pull contention, startup or back-power guarantee",
 "requested sample rate treated as nominal, divider ratio is not a scheduled conversion"],
 "source":ctrl["source"],"locator":ctrl["locator"]}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn request(banks: &[usize]) -> Value {
        let source: Value = serde_json::from_str(include_str!(
            "../../../../examples/composition/request.json"
        ))
        .unwrap();
        let mut brief = source["brief"].clone();
        brief["stage"] = json!("compile");
        let rows = brief["instances"].as_array_mut().unwrap();
        let mut template = rows.pop().unwrap();
        template["params"]["rate_hz"] = json!(16000);
        template["params"]["stop_hz"] = json!(8000);
        rows[0]["requires"] = json!("=2.0.0");
        rows[0]["bind"]["CS"] = json!(
            (1..=banks.len() * 2)
                .map(|k| format!("out{k}"))
                .rev()
                .collect::<Vec<_>>()
        );
        rows[0]["bind"]["SCLK2"] = json!("B_clk");
        rows[0]["bind"]["SDATA2"] = json!("B_data");
        for (i, &bus) in banks.iter().enumerate() {
            let mut adc = template.clone();
            adc["id"] = json!(format!("pair{i}"));
            for role in ["SCLK", "SDATA"] {
                adc["bind"][role] = rows[0]["bind"][analog::bank_id(role, bus)].clone();
            }
            let start = i * 2 + 1;
            adc["bind"]["CS"] = json!([format!("out{start}"), format!("out{}", start + 1)]);
            adc["bind"]["IN1"] = json!(format!("input{start}"));
            adc["bind"]["IN2"] = json!(format!("input{}", start + 1));
            rows.push(adc);
        }
        brief
    }

    #[test]
    fn separate_load_envelopes_one_interleaved_schedule() {
        for lanes in [&[1, 0][..], &[1, 0, 1], &[0, 1, 1, 0]] {
            let n = lanes.len() * 2;
            let raw = request(lanes);
            let spec = brief::run(&raw, None).unwrap()["spec"].clone();
            let old = controller(&spec).unwrap();
            for option in old["options"].as_array().unwrap() {
                let (c, mut d) = compile(&spec, &old, option, &library().unwrap()).unwrap();
                screen(&mut d, &c, &old).unwrap();
                assert_eq!(d["source"]["analog"]["channels"], n);
                let buses = d["port"]["buses"].as_array().unwrap();
                assert_eq!(buses.len(), 2);
                assert_ne!(buses[0]["unit"], buses[1]["unit"]);
                assert_eq!(d["spi_screen"]["ok"], true);
                assert_eq!(d["spi_screen"]["verified"], false);
                let mut pins = Set::new();
                for role in d["port"]["roles"].as_object().unwrap().values() {
                    assert!(pins.insert(role["terminal"].as_str().unwrap()));
                }
                assert_eq!(pins.len(), n + 4);
                let cases = d["mixed_cases"]["cases"].as_array().unwrap();
                assert_eq!(cases.len(), n * 2);
                for i in 1..=n {
                    let bus = lanes[(i - 1) / 2];
                    let unit = &buses[bus];
                    let receivers = unit["channels"].as_array().unwrap();
                    assert!(receivers.contains(&json!(i)));
                    let data = text(unit, "data").unwrap();
                    let net = text(&d["port"]["roles"][data], "net").unwrap();
                    let group = d["schematic"]["nets"][net].as_array().unwrap();
                    assert!(group.contains(&json!(format!("AU{i}.5"))));
                    assert_eq!(group.len(), receivers.len() + 1);
                    assert_eq!(
                        d["spi_screen"]["buses"][bus]["inactive_pf"]
                            .as_f64()
                            .unwrap(),
                        10. * (receivers.len() - 1) as f64
                    );
                    assert_eq!(d["analog"]["spi"]["schedule"][i - 1], format!("out{i}"));
                }
            }
        }
    }

    #[test]
    fn forbid_crossed_bus_pairs_and_overloaded_data_lines() {
        let mut crossed = request(&[1, 0]);
        crossed["instances"][1]["bind"]["SCLK"] = json!("SCLK");
        for item in [crossed, request(&[1, 1]), request(&[0, 0, 0, 1])] {
            let error = brief::run(&item, None).unwrap_err();
            assert!(error.contains("E_MODULE_NET"), "{error}");
        }
        for forged in [
            json!([0, 1, 0, 1]),
            json!([0, 0, 2, 2]),
            json!([0, 0]),
            json!([1, 1, 1, 1]),
        ] {
            assert!(
                groups(&json!({"composition":{"spi_groups":forged},"analog":{"channels":4}}))
                    .is_err()
            );
        }
    }

    #[test]
    fn filter_and_schedule_have_distinct_witnesses() {
        let mut raw = request(&[0, 1, 0, 1]);
        for bank in &mut raw["instances"].as_array_mut().unwrap()[1..] {
            bank["params"]["rate_hz"] = json!(10000);
            bank["params"]["stop_hz"] = json!(10000);
        }
        let error = brief::run(&raw, None).unwrap_err();
        assert!(error.starts_with("E_MODULE_SAMPLE"), "{error}");
        let diagnostic = crate::edit::error(&error);
        assert_eq!(diagnostic["sampling"]["nyquist_hz"], 5000.);
        for bank in &mut raw["instances"].as_array_mut().unwrap()[1..] {
            bank["params"]["rate_hz"] = json!(20000);
        }
        let spec = brief::run(&raw, None).unwrap()["spec"].clone();
        let old = controller(&spec).unwrap();
        let mut reasons = Set::new();
        for opt in old["options"].as_array().unwrap() {
            let error = compile(&spec, &old, opt, &library().unwrap())
                .err()
                .unwrap();
            assert!(error.starts_with("E_MODULE_SCHEDULE"), "{error}");
            let d = crate::edit::error(&error);
            let limit = d["sampling"]["max_rate_hz"].as_f64().unwrap();
            assert!(limit < 20000. && limit > 19000.);
            reasons.insert(error);
        }
        assert_eq!(reasons.len(), 1);
    }
}
