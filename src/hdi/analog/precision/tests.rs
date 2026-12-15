use super::*;
fn case() -> Value {
    let mut q: Value = serde_json::from_str(include_str!(
        "../../../../examples/acceptance/precision.json"
    ))
    .unwrap();
    q["detail"] = json!(true);
    q["stage"] = json!("netlist");
    q
}

#[test]
fn precision_requirements_and_unproven_ripple() {
    let z = run(&case(), None).unwrap();
    assert_eq!(z["ok"], true);
    assert_eq!(z["reference"]["ripple_verified"], false);
    assert_eq!(z["guaranteed"], false);
    assert!(z["reference"]["board_ripple_mv_pp"].is_null());
    for (key, value) in [
        ("channels", json!(5)),
        ("supply_v", json!(5.1)),
        ("logic_v", json!(5)),
        ("min_bits", json!(25)),
        ("rate_hz", json!(250)),
        ("input_v", json!([0., 4.1])),
        ("source_ohm", json!(-1)),
        ("layers", json!(2)),
    ] {
        let mut q = case();
        q[key] = value;
        assert!(run(&q, None).is_err(), "{key}");
    }
}

#[test]
fn scaled_channel_count_and_incompatible_precision() {
    let mut q = case();
    q["min_bits"] = json!(17);
    let full = run(&q, None).unwrap();
    assert_eq!(full["bits"], 24);
    let expected = full["parts"].as_i64().unwrap();
    for n in 1..=3 {
        q["channels"] = json!(n);
        let z = run(&q, None).unwrap();
        assert_eq!(z["parts"], expected - 3 * (4 - n));
        assert!(z["schematic"]["bom"].get(format!("J{}", n + 1)).is_none());
        assert_eq!(z["ok"], true);
    }
    q["max_input_error_mv"] = json!(0.01);
    let narrow = run(&q, None).unwrap();
    assert_eq!(narrow["ok"], false);
    assert_eq!(narrow["error_status"], "conditional_budget_exceeded");
}

#[test]
fn no_unmodelled_modes_or_incomplete_assignments() {
    let q: Request = parse(&case()).unwrap();
    let mut b = records().unwrap();
    b.interfaces["adc"]["analog_pins"] = json!([7, 7, 5, 4]);
    assert!(topology(&b, &q).is_err());
    b.interfaces["mode"]["internal_reference"] = json!(true);
    assert!(electrical::screen(&q, &b).is_err());
}

#[test]
fn no_net_overcount_of_internal_current() {
    let z = run(&case(), None).unwrap();
    let mut sum = Map::new();
    for load in z["recommended_conditions"]["loads"].as_array().unwrap() {
        let i = load["amps"].as_f64().unwrap();
        for (key, s) in [("source", -1.), ("sink", 1.)] {
            *sum.entry(load[key][1].as_str().unwrap()).or_insert(0.) += s * i;
        }
    }
    for term in ["UR.3", "UR.4", "UR.5", "UR.8"] {
        assert!((sum[term] - sum["UR.8"]).abs() < 1e-12);
    }
    assert!(sum.values().sum::<f64>().abs() < 1e-12);
}
