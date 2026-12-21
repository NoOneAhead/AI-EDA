use super::*;
fn request() -> Value {
    serde_json::from_str(include_str!("../../../../examples/acceptance/sar.json")).unwrap()
}
#[test]
fn selection_rebinds_all_pins() {
    let mut q = request();
    q["stage"] = json!("netlist");
    let v = run(&q, None).unwrap();
    assert_eq!(v["adc_mpn"], "ADS7866IDBVR");
    assert_eq!(v["selection"]["candidates"].as_array().unwrap().len(), 2);
    assert_eq!(v["schematic"]["nc"], json!([]));
    for i in [1, 2] {
        let n = &v["schematic"]["nets"];
        for (net, pin) in [
            ("VREF".into(), 1),
            ("GND".into(), 2),
            (format!("ADC{i}"), 3),
            ("SCLK".into(), 4),
            ("SDATA".into(), 5),
            (format!("CS{i}"), 6),
        ] {
            assert!(
                n[net]
                    .as_array()
                    .unwrap()
                    .contains(&json!(format!("U{i}.{pin}")))
            )
        }
        assert_eq!(v["schematic"]["bom"][format!("CD{i}")], "C0805C104K5RACTU");
    }
    let s = &v["electrical"]["spi"];
    assert_eq!(s["capture_edge"], "rising");
    assert_eq!(s["valid_rising_edges"], json!([4, 15]));
    assert_eq!(s["conversion_margin_ns"], 2676.);
    assert_eq!(s["acquisition_margin_ns"], 607.);
    assert_eq!(s["quiet_margin_ns"], 17180.);
    assert_eq!(v["qualified"], false);
    q["detail"] = json!(false);
    let brief = run(&q, None).unwrap();
    assert!(brief.to_string().len() < 2048);
    assert_eq!(brief["adc_mpn"], v["adc_mpn"]);
    assert_eq!(
        brief["selection"]["candidates"].as_array().unwrap().len(),
        2
    );
    assert!(brief.get("solution").is_none());
}
#[test]
fn explicit_base_has_a_bound_registry_and_one_candidate() {
    let mut q = request();
    q["stage"] = json!("netlist");
    q["detail"] = json!(true);
    q["adc_choice"] = json!("AD7476ABRMZ");
    let v = run(&q, None).unwrap();
    assert_eq!(v["adc_mpn"], q["adc_choice"]);
    assert_eq!(v["selection"]["candidates"].as_array().unwrap().len(), 1);
    let mut info = v["selection"]["knowledge"].clone();
    assert_eq!(info["sources"], json!({}));
    check_knowledge(&info).unwrap();
    info["version"] = Value::Null;
    assert!(check_knowledge(&info).is_err());
    q["min_bits"] = json!(14);
    assert!(module(&q, None).unwrap_err().contains("below min_bits=14"));
    q["min_bits"] = json!(12);
    q["adc_choice"] = json!("ADS7866IDBVR");
    q["rate_hz"] = json!(300000);
    assert!(
        module(&q, None)
            .unwrap_err()
            .contains("below rate_hz=300000")
    );
}

#[test]
fn forced_and_automatic_candidates_retain_failures() {
    let mut q = request();
    q["stage"] = json!("netlist");
    q["sclk_hz"] = json!(5000000);
    let v = run(&q, None).unwrap();
    assert_eq!(v["adc_mpn"], "AD7476ABRMZ");
    assert_eq!(v["selection"]["candidates"][1]["status"], "rejected");
    q["adc_choice"] = json!("ADS7866IDBVR");
    assert!(run(&q, None).is_err());
    q["sclk_hz"] = json!(3400000);
    assert!(run(&q, None).is_err());
    q["sclk_hz"] = json!(3300000);
    assert!(run(&q, None).is_ok());
    q["adc_choice"] = json!("unbound");
    assert!(run(&q, None).is_err());
    q["adc_choice"] = json!("auto");
    q["max_dc_fraction"] = json!(1e-6);
    let v = run(&q, None).unwrap();
    assert_eq!(v["ok"], false);
    assert_eq!(v["status"], "no_eligible_converter");
    assert!(
        v["selection"]["candidates"]
            .as_array()
            .unwrap()
            .iter()
            .all(|r| r["error"].is_string())
    );
}
#[test]
fn replacement_does_not_ignore_bypass_or_roles() {
    let mut b = Book::read("analog", "AnalogParts/1").unwrap();
    let mut c = Book::read("thermal_parts", "ThermalParts/1").unwrap();
    c.interfaces["adc"]["bypass_mpn"] = b.interfaces["adc"]["bypass_mpn"].clone();
    assert!(substitute(&mut b, c).is_err());
    let mut c = Book::read("thermal_parts", "ThermalParts/1").unwrap();
    c.parts.get_mut("ADS7866IDBVR").unwrap().parameters["serial"] = json!("fixed_output");
    assert!(substitute(&mut b, c).is_err());
}

#[test]
fn declared_bus_limits_must_hold() {
    let r: Request = parse(&request()).unwrap();
    for (k, v) in [
        ("v_digital_max_v", json!(3.2)),
        ("sdata_off_leak_ua", json!(201)),
        ("duty_pct", json!([51, 60])),
        ("sdata_off_cap_pf", json!(50)),
    ] {
        let mut b = Book::read("analog", "AnalogParts/1").unwrap();
        substitute(
            &mut b,
            Book::read("thermal_parts", "ThermalParts/1").unwrap(),
        )
        .unwrap();
        assert!(electrical::screen(&r, &b).is_ok());
        b.parts.get_mut("ADS7866IDBVR").unwrap().limits[k] = v;
        assert!(electrical::screen(&r, &b).is_err());
    }
}
