use super::*;
fn fixture() -> Value {
    serde_json::from_str(include_str!("../../../examples/acceptance/phase.json")).unwrap()
}

#[test]
fn phase_contract_is_offline_and_bounded() {
    for (name, v) in [
        ("pwm_inputs", json!(5)),
        ("pwm_hz", json!(0)),
        ("trip_a", json!(5)),
        ("vin_v", json!([28, 20])),
        ("size_mm", json!([124.0001, 94])),
        ("stage", json!("write")),
        ("delay_logic", json!(2)),
        ("external_dead_ns", json!(-1)),
        ("extra", json!(1)),
    ] {
        let mut q = fixture();
        q[name] = v;
        assert!(run(&q).is_err(), "{name}");
    }
}
#[test]
fn fresh_arm_edge_only_and_polarity_interlock() {
    let response = run(&fixture()).unwrap();
    let machine = &response["review"]["state_machine"];
    let trace = machine["events"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x[3].as_bool().unwrap())
        .collect::<Vec<_>>();
    assert_eq!(
        trace,
        [false, false, true, false, false, false, true, false, false]
    );
    let mut highs = 0;
    for row in machine["interlock"].as_array().unwrap() {
        let [armed, hi, lo, drive_high, drive_low] = parse::<[bool; 5]>(row).unwrap();
        assert!(!(drive_high && drive_low));
        assert_eq!(drive_high || drive_low, armed && (hi ^ lo));
        highs += usize::from(drive_high || drive_low);
    }
    assert_eq!(highs, 2);
}
#[test]
fn peak_threshold_and_assumed_delay_are_separate() {
    let mut q = fixture();
    q["policy"] = json!("initial");
    let first = run(&q).unwrap();
    q["policy"] = json!("search");
    let branch = run(&q).unwrap();
    let r = &branch["review"];
    assert_ne!(first["revision"], branch["revision"]);
    assert_eq!(first["selected"]["functional_step_screen"], false);
    assert_eq!(branch["selected"]["functional_step_screen"], true);
    assert_eq!(r["nominal_window_a"]["strict_overlap"], false);
    assert_eq!(branch["selected"]["full_range_below_trip"], false);
    assert_eq!(branch["qualified"], false);
    let d = &r["dynamic"];
    let replay = crate::physics::copper::pulse::run(&d["request"]).unwrap();
    assert_eq!(replay["rows"], d["rows"]);
    assert!(
        d["rows"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|v| v["mode"] == "clear_open")
            .all(|v| v["conditional"] == "FAIL")
    );
    assert!(r["grid"]["delta_ns"].as_f64().unwrap() < 6.);
    q["shutdown_us"] = json!(0.1);
    q["error_a"] = json!(0.05);
    q["external_dead_ns"] = json!(5);
    let tight = run(&q).unwrap();
    assert_eq!(tight["selected"]["functional_step_screen"], false);
    for key in ["dead_margin_ns", "error_margin_a"] {
        assert!(tight["selected"][key].as_f64().unwrap() < 0.);
    }
}
#[test]
fn delayed_arm_changes_circuit_and_not_threshold() {
    let mut q = fixture();
    let base = run(&q).unwrap();
    q["delay_logic"] = json!(true);
    let delayed = run(&q).unwrap();
    assert_ne!(base["revision"], delayed["revision"]);
    assert_eq!(base["selected"]["trip_a"], delayed["selected"]["trip_a"]);
    assert!(
        delayed["selected"]["reset_delay_ms"][0].as_f64().unwrap()
            > base["selected"]["reset_delay_ms"][1].as_f64().unwrap()
    );
    assert_eq!(
        delayed["schematic"]["nets"]["CTLOG"]
            .as_array()
            .unwrap()
            .len(),
        2
    );
    q["detail"] = json!(false);
    let compact = run(&q).unwrap();
    assert_eq!(compact["revision"], delayed["revision"]);
    assert!(compact.to_string().len() < 2048);
}
#[test]
fn bindings_do_not_mask_removed_copper_or_a_bypassed_latch() {
    let q: Request = parse(&fixture()).unwrap();
    let mut b = load().unwrap();
    let d = supply::select(&q, &mut b).unwrap();
    let mut circuit = Circuit::new(&b);
    let (choice, _) = screen::search(&q, &b, &d).unwrap();
    circuit.build(&choice, &d).unwrap();
    let lib = library().unwrap();
    let req = circuit.request(&q, &lib).unwrap();
    controls::validate(&circuit, &req, &lib, &choice).unwrap();
    for id in ["QHU", "FF", "UDV", "AIW"] {
        let mut v = req.clone();
        let p = v["board"]["parts"]
            .as_array_mut()
            .unwrap()
            .iter_mut()
            .find(|x| x["id"] == id)
            .unwrap();
        match id {
            "QHU" => p["package"]["lands"]["5"]["extra_copper_um"] = json!([]),
            "FF" => p["bind"]["1"] = json!("V33"),
            "UDV" => p["bind"]["7"] = json!("INHV"),
            _ => p["bind"]["7"] = json!("GND"),
        }
        assert!(
            controls::validate(&circuit, &v, &lib, &choice).is_err(),
            "{id}"
        );
    }
}
