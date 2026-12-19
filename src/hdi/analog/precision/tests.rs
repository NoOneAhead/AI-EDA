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

#[test]
fn escape_reserve_validates_geometry_before_placement() {
    let q = case();
    let r: Request = parse(&q).unwrap();
    let book = records().unwrap();
    let mut a = topology(&book, &r).unwrap();
    a.parts = mapped_parts(&a, &library().unwrap()).unwrap();
    let mut p = layout::plan(&a, &r, &book, true, false).unwrap();
    for invalid in [json!({"UNKNOWN":1}), json!({"U1":-1}), json!({"U1":5001})] {
        p["placement"]["escape_um"] = invalid;
        assert!(arrange::arrange(&p).unwrap_err().contains("escape reserve"));
    }
    p["placement"]["escape_um"] = json!({"U1":1040});
    let placed = arrange::arrange(&p).unwrap();
    let board = Board::compile(parse(&placed["board"]).unwrap(), &library().unwrap()).unwrap();
    verify(&board, &a).unwrap();
    for p in board.pins.iter().filter(|p| p.id.starts_with("U1.")) {
        for other in board.pins.iter().filter(|p| !p.id.starts_with("U1.")) {
            assert!(!p.shape().too_close(other.shape(), 1040));
        }
    }
}

#[test]
fn precision_edit_reconstructs_the_model_and_rejects_changed_constraints() {
    let mut spec = case();
    let common = json!({"max_temperature_rise_c":30,"dc_path_drop_fraction_max":0.03});
    assert!(edit_basis(&spec, &common).is_err());
    spec["stage"] = json!("route");
    let model = edit_basis(&spec, &common).unwrap();
    assert_eq!(edit_basis(&spec, &common).unwrap(), model);
    assert_eq!(model["stage"], "edit");
    assert!(model["request"]["placement"]["near"].is_array());
    assert!(model.get("solution").is_none());
    let mut reduced = common.clone();
    reduced["max_temperature_rise_c"] = json!(29.);
    assert_ne!(
        edit_basis(&spec, &reduced).unwrap()["model_sha256"],
        model["model_sha256"]
    );
    for key in [
        "schematic",
        "recommended_conditions",
        "package_revisions",
        "board",
    ] {
        let mut changed = model.clone();
        changed["board"] = model["request"]["board"].clone();
        changed["board"]["rules"]["near"] = model["request"]["placement"]["near"].clone();
        changed[key] = Value::Null;
        let mut live = model.clone();
        let error = accuracy::edit(&mut live, &changed).unwrap_err();
        assert!(error.contains("precision edit"), "{error}");
        assert_eq!(live, model);
    }
    spec["max_input_error_mv"] = json!(0.01);
    assert!(edit_basis(&spec, &common).is_err());
}
