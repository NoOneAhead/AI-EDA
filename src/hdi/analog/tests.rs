use super::*;
fn request() -> Value {
    json!({"op":"analog_capture","size_um":[48000,32000],"layers":2,"supply_v":5,
        "input_tolerance":0.05,"channels":2,"input_v":[0.2,3.0],"source_ohm":100,
        "min_bits":12,"rate_hz":20000,"logic_v":3.3,"pass_hz":100,"max_loss_db":1.0,
        "stop_hz":10000,"min_stop_db":30,"max_dc_fraction":0.01,"detail":true,"stage":"netlist"})
}
#[test]
fn tolerance_search_and_conditional_status() {
    let mut q = request();
    let z = run(&q, None).unwrap();
    assert_eq!(z["ok"], true);
    assert_eq!(z["acceptance"], "unknown");
    assert_eq!(z["dc"]["guaranteed"], false);
    assert_eq!(z["electrical"]["spi"]["quiet_margin_ns"], 17164.);
    assert!(
        z["request"]["board"]["parts"]
            .as_array()
            .unwrap()
            .iter()
            .all(|v| v.get("at").is_none())
    );
    for row in z["electrical"]["filter"]["nominal_ac"].as_array().unwrap() {
        assert!(row["error_db"].as_f64().unwrap().abs() < 1e-9)
    }
    q["source_ohm"] = json!(12000.);
    let other = run(&q, None).unwrap();
    assert_ne!(z["filter"]["resistor"], other["filter"]["resistor"]);
    assert_ne!(z["schematic"]["bom"]["R1"], other["schematic"]["bom"]["R1"]);
    assert_eq!(other["filter"]["resistor"], other["schematic"]["bom"]["R2"]);
}

#[test]
fn invalid_inputs_and_shared_bus_timing() {
    for (key, value) in [
        ("channels", json!(3)),
        ("logic_v", json!(5)),
        ("min_bits", json!(14)),
        ("rate_hz", json!(90000)),
        ("sclk_hz", json!(500000)),
        ("min_stop_db", json!(45)),
        ("max_loss_db", json!(0.05)),
        ("input_v", json!([0., 3.6])),
        ("max_dc_fraction", json!(1e-4)),
        ("supply_v", json!(3.3)),
        ("layers", json!(4)),
    ] {
        let mut q = request();
        q[key] = value;
        assert!(run(&q, None).is_err(), "accepted {key}");
    }
}

#[test]
fn two_outer_faces_only() {
    let mut q = request();
    q["stage"] = json!("place");
    let placed = run(&q, None).unwrap();
    assert_eq!(placed["ok"], true, "{}", placed["trials"]);
    let board = &placed["solution"]["board"];
    let lib = library().unwrap();
    let b = Board::compile(parse(board).unwrap(), &lib).unwrap();
    let mut v = b.via(Pt(1000, 1000), None);
    assert_eq!((v.first, v.last, b.depth(&v)), (1, 2, 1600));
    for kind in [Drill::Blind, Drill::Laser, Drill::Buried] {
        v.drill = kind;
        assert!(b.validate(&v).is_err());
    }
    for (key, value) in [
        ("copper", json!([35])),
        ("copper", json!([35, 35, 35])),
        ("copper", json!([18, 18])),
        ("dielectric", json!([900])),
        ("process", json!("unknown")),
        ("min_finished_um", json!(249)),
        ("through_um", json!([240, 200, 400])),
        ("planes", json!({"2":"GND"})),
        ("gap", json!(140)),
        ("line", json!(140)),
    ] {
        let mut damaged = board.clone();
        damaged[key] = value;
        assert!(
            Board::compile(parse(&damaged).unwrap(), &lib).is_err(),
            "accepted {key}"
        );
    }
    let mut part = board["parts"][0].clone();
    part["bottom"] = json!(true);
    let mapped = query(&json!({"op":"map","part":part,"layers":2}), None).unwrap();
    assert!(mapped.as_array().unwrap().iter().all(|p| p["l"] == 2));
}
