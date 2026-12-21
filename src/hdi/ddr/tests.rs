use super::*;
fn case() -> Value {
    serde_json::from_str(include_str!("../../../examples/acceptance/ddr.json")).unwrap()
}
fn from(q: &Value) -> Deck {
    parse(&run(q).unwrap()["request"]["board"]).unwrap()
}
fn failures(d: &Value) -> Vec<String> {
    parse(&d["hard_failures"]).unwrap()
}
#[test]
fn evidence_has_real_signed_polarity_and_open_failures() {
    let mut q = case();
    q["stage"] = json!("netlist");
    let a = run(&q).unwrap();
    assert_eq!(a["acceptance"], "blocked");
    assert_eq!(a["qualified"], false);
    assert_eq!(a["ok"], false);
    let n = &a["schematic"]["nets"];
    for (name, pins) in [
        ("CK", vec!["U1.D2", "U2.J7", "RCP.1"]),
        ("CK_N", vec!["U1.D1", "U2.K7", "RNC.1"]),
        ("DQS0", vec!["U1.P1", "U2.F3"]),
        ("DQS1_N", vec!["U1.L2", "U2.B7"]),
        ("BAT_OPEN", vec!["UP.4", "UP.5", "UP.6"]),
    ] {
        assert_eq!(n[name], json!(pins));
    }
    assert!(
        a["footprints"]
            .as_array()
            .unwrap()
            .iter()
            .all(|p| p.get("at").is_none())
    );
    let origin = failures(&a);
    assert!(origin.contains(&"COUT_LDO3".to_owned()) && origin.contains(&"COUT_LDO4".to_owned()));
    q["power_tree"] = json!("buffered");
    let b = run(&q).unwrap();
    let issue = failures(&b);
    assert!(
        issue.contains(&"MPU_FMAX_CORNER".into()) && issue.contains(&"DDR_CL6_CWL5_CORNER".into())
    );
    assert!(!issue.iter().any(|x| x.starts_with("COUT_")));
    assert_eq!(b["bypass"], a["bypass"]);
    assert_eq!(
        b["parts"].as_u64().unwrap(),
        a["parts"].as_u64().unwrap() + 6
    );
    assert_eq!(
        b["schematic"]["nets"]["EN_A18"],
        json!(["UP.40", "CP40.1", "UA.3"])
    );
    assert_eq!(
        b["schematic"]["nets"]["EN_V33"],
        json!(["UP.43", "CP43.1", "UD.3"])
    );
    assert!(b["screen"]["clock"]["fast_hz"].as_f64().unwrap() > 400e6);
    assert!(b["screen"]["clock"]["tck_ns"][0].as_f64().unwrap() < 2.5);
}
#[test]
fn coupons_and_dynamic_rotations_do_not_change_the_bus() {
    let mut q = case();
    q["coupon"] = json!("terminated");
    q["aligned_termination"] = json!(true);
    let a = run(&q).unwrap();
    let board = &a["request"]["board"];
    assert_eq!(a["qualified"], false);
    let pairs = board["pairs"].as_array().unwrap();
    assert_eq!(pairs.len(), 90);
    assert_eq!(
        pairs
            .iter()
            .filter(|p| p[1].as_str().unwrap().starts_with("DQS"))
            .count(),
        18
    );
    assert_eq!(board["coupled"][0]["stub_skew_um"], 127);
    assert_eq!(board["coupled"][0]["max_stub_um"], 12700);
    assert_eq!(
        board["parts"][0]["package"]["sites"]
            .as_array()
            .unwrap()
            .len(),
        324
    );
    assert_eq!(
        board["parts"][1]["package"]["sites"]
            .as_array()
            .unwrap()
            .len(),
        96
    );
    q["size_um"] = json!([85000, 61000]);
    q["stack"] = json!("symmetric");
    q["aligned_termination"] = json!(false);
    let b = run(&q).unwrap();
    assert_eq!(a["schematic"], b["schematic"]);
    assert_ne!(
        board["parts"][1]["at"],
        b["request"]["board"]["parts"][1]["at"]
    );
    assert_eq!(b["request"]["board"]["planes"]["5"], "GND");
    q["coupon"] = json!("terminated_geometry");
    let c = run(&q).unwrap();
    assert_eq!(c["strict_length_rules"], false);
    assert_eq!(c["request"]["board"]["pairs"], json!([]));
    assert_eq!(c["schematic"], a["schematic"]);
}
#[test]
fn reject_incomplete_packet_and_overclaims() {
    for (k, v) in [
        ("minimum_mib", json!(257)),
        ("bus_bits", json!(8)),
        ("mtps", json!(1600)),
        ("layers", json!(6)),
        ("input_tolerance", json!(0.051)),
        ("stack", json!("other")),
        ("extra", json!(1)),
        ("candidate", json!(144)),
        ("power_tree", json!("ignore")),
        ("se_ohm", json!(95)),
    ] {
        let mut q = case();
        q[k] = v;
        assert!(run(&q).is_err(), "{k}");
    }
    let mut b = book().unwrap();
    let r: Request = parse(&case()).unwrap();
    b.interfaces["mpu"]["balls"]["P1"]["name"] = json!("DDR_DQSn0");
    assert!(bus::bind(&mut Design::default(), &r, &b).is_err());
}
#[test]
fn exclusion_follows_rotation_and_never_exempts_copper_or_other_parts() {
    let lib = library().unwrap();
    let d = from(&case());
    let b = Board::compile(d.clone(), &lib).unwrap();
    let (pins, k) = b.routing_keepout[0].clone();
    let owner = b.pins[pins.start].shape();
    assert!(k.touches(owner));
    assert!(!b.no_trace(owner, 1, Some(pins.start)));
    assert!(b.no_trace(owner, 1, None));
    assert!(b.no_trace(owner, 8, Some(0)));
    let t = Shape::circle(k.lo, 100);
    for l in [1, 3, 8] {
        assert!(!World::new(&b).unwrap().clear("GND", t, l));
    }
    let bad = |mut d: Deck, key: &str, size: Pt| {
        d.rules.routing_keepout.insert(key.to_owned(), size);
        Board::compile(d, &lib).is_err()
    };
    assert!(bad(d.clone(), "missing", Pt(2000, 2200)));
    assert!(bad(d.clone(), "L1", Pt(2202, 2400)));
    assert!(bad(d.clone(), "L1", Pt(2201, 2400)));
    let mut changed = d.clone();
    let id = "L1";
    let p = changed.parts.iter_mut().find(|p| p.id == id).unwrap();
    p.rot = (p.rot + 90) % 360;
    p.at = Pt(6000, 5000);
    let b2 = Board::compile(changed.clone(), &lib).unwrap();
    let w = b2.routing_keepout[0].1;
    assert_eq!(w.hi.minus(w.lo), Pt(k.hi.1 - k.lo.1, k.hi.0 - k.lo.0));
    changed.npth.push((Pt(6000, 5000), 500));
    assert!(Board::compile(changed, &lib).is_err());
}
#[test]
fn compact_does_not_omit_blocking_decisions() {
    let mut q = case();
    q["detail"] = json!(false);
    let a = run(&q).unwrap();
    assert!(a.to_string().len() < 2048);
    assert_eq!(a["generated"], true);
    assert_eq!(a["ok"], false);
    assert!(a["request"].is_null());
    assert_eq!(a["hs_center_screen"]["count"], 32);
    assert!(failures(&a).contains(&"MPU_FMAX_CORNER".to_owned()));
}
#[test]
fn precision_and_regulator_options_are_independent() {
    let mut q = case();
    let base = run(&q).unwrap();
    q["zq"] = json!("precision");
    q["power_tree"] = json!("buffered");
    let changed = run(&q).unwrap();
    let issue = failures(&changed);
    assert!(issue.contains(&"MPU_FMAX_CORNER".to_owned()));
    assert!(issue.contains(&"DDR_CL6_CWL5_CORNER".to_owned()));
    assert!(!issue.contains(&"ZQ_TEMPERATURE_BUDGET".to_owned()));
    assert!(failures(&base).contains(&"ZQ_TEMPERATURE_BUDGET".to_owned()));
    assert_ne!(
        base["schematic"]["bom"]["RZQ"],
        changed["schematic"]["bom"]["RZQ"]
    );
    assert_eq!(
        base["schematic"]["nets"]["ZQ"],
        changed["schematic"]["nets"]["ZQ"]
    );
    assert_eq!(changed["qualified"], false);
}

#[test]
fn project_clock_checks_both_endpoints_and_the_actual_oscillator() {
    let mut q = case();
    q["stage"] = json!("netlist");
    q["power_tree"] = json!("buffered");
    q["zq"] = json!("precision");
    let prior = run(&q).unwrap();
    let d = assemble(&q, true).unwrap();
    assert_eq!(prior["selected"], d["selected"]);
    assert_eq!(prior["schematic"]["nets"], d["schematic"]["nets"]);
    assert_ne!(prior["schematic"]["bom"]["X1"], d["schematic"]["bom"]["X1"]);
    assert_eq!(
        d["schematic"]["bom"]["X1"],
        d["conditions"]["oscillator"]["mpn"]
    );
    assert_eq!(d["selected"]["mtps"], 800);
    assert_eq!(d["conditions"]["ddr"]["nominal_tck_ns"], 2.5);
    let hz = &d["conditions"]["ddr"]["clock_sensitivity"];
    assert!((number(hz, "max_hz").unwrap() - 399997999.8).abs() < 0.001);
    assert!((number(hz, "min_hz").unwrap() - 399982000.2).abs() < 0.001);
    assert!(failures(&d).is_empty());
    let mut b = book().unwrap();
    clock::select(&mut b).unwrap();
    let mpn = b.interfaces["clock"]["mpn"].as_str().unwrap().to_owned();
    b.parts.get_mut(&mpn).unwrap().parameters["frequency_hz"] = json!(23_999_279);
    assert!(clock::Clock::selected(&b).is_err());
    b.parts.get_mut(&mpn).unwrap().parameters["frequency_hz"] = json!(24_000_000);
    assert!(!clock::Clock::selected(&b).unwrap().memory_ok);
    let mut b = book().unwrap();
    b.interfaces["clock"]["project_candidates"] = json!([b.interfaces["clock"]["mpn"]]);
    clock::select(&mut b).unwrap();
    assert!(clock::Clock::selected(&b).unwrap().fast > 400e6);
}
