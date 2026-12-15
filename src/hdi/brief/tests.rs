use super::*;

#[test]
fn dimensional_boundaries_and_counts() {
    assert_eq!(units::range("0.1至2.5V", "V").unwrap(), [0.1, 2.5]);
    assert_eq!(units::range("100mV至2V", "V").unwrap(), [0.1, 2.0]);
    assert_eq!(units::range("2至5kHz", "Hz").unwrap(), [2000.0, 5000.0]);
    assert!(units::range("3V至1V", "V").is_err());
    assert!(units::normalize("5 0mA").is_err());
    assert!(units::measure("50ns", "V", 1.).is_err());
    assert!(units::pct("NaN%").is_err());
    assert!(units::exact(0.001, "submicron").is_err());
    assert!(units::count("0").is_err());
    let (claims, source) =
        clauses::parse_all("经典CAN 500 kbit/s，半双工 RS-485 1 Mbit/s；经典CAN 0.5Mbps").unwrap();
    assert_eq!(claims["can_bps"], 500000);
    assert_eq!(claims["rs485_bps"], 1000000);
    assert_eq!(source["can_bps"], json!([1, 3]));
}

#[test]
fn composition_does_not_drop_unhandled_constraints() {
    let q = json!({"op":"hardware_brief","text":"参考纹波峰峰值<=300uV；每路采样率>=0.12kS/s，输出SPI 3.3V，16位以上，二路100mV至2.4V；源阻抗≤0.15kΩ，全温输入折算总误差≤1.2mV。5V±4%供电","size_mm":[61.2,35.5],"layers":4,"stage":"compile"});
    let v = run(&q, None).unwrap();
    assert_eq!(v["spec"]["size_um"], json!([61200, 35500]));
    assert_eq!(v["spec"]["source_ohm"], 150.0);
    assert_eq!(v["spec"]["rate_hz"], 120.0);
    assert!((v["spec"]["max_reference_pp_mv"].as_f64().unwrap() - 0.3).abs() < 1e-8);
    for (extra, why) in [
        ("全温输入折算总误差≤1mV", "E_CONFLICT"),
        ("SWD", "E_UNSUPPORTED"),
        ("隔离耐压≥500V", "E_UNSUPPORTED"),
    ] {
        let mut m = q.clone();
        m["text"] = json!(format!("{}。{extra}", q["text"].as_str().unwrap()));
        assert!(run(&m, None).unwrap_err().contains(why));
    }
    let mut m = q.clone();
    m["baud"] = json!(230400);
    assert!(run(&m, None).unwrap_err().contains("E_CONFLICT"));
    assert!(run(&q, Some(Path::new("unused"))).is_err());
}
