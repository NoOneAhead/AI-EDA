use super::*;
fn request() -> Value {
    json!({"op":"analog_capture","size_um":[48000,32000],"layers":2,"supply_v":5,
        "input_tolerance":0.05,"channels":2,"input_v":[0.2,3.0],"source_ohm":100,
        "min_bits":12,"rate_hz":20000,"logic_v":3.3,"pass_hz":100,"max_loss_db":1.0,
        "stop_hz":10000,"min_stop_db":30,"max_dc_fraction":0.01,"detail":true,"stage":"netlist"})
}
#[test]
fn shared_ports_are_independent_of_layer_count() {
    let mut q = request();
    q["adc_choice"] = json!("auto");
    q["sclk_hz"] = json!(2500000);
    let solo = run(&q, None).unwrap();
    let limits = Some([30., 0.03]);
    let pair = module(&q, limits, &[]).unwrap();
    for id in ["JPWR", "JSPI"] {
        assert!(solo["schematic"]["bom"].get(id).is_some());
        assert!(pair["schematic"]["bom"].get(id).is_none());
    }
    q["layers"] = json!(4);
    let four = module(&q, limits, &[]).unwrap();
    assert_eq!(pair["members"], four["members"]);
    assert_eq!(pair["schematic"], four["schematic"]);
    q["layers"] = json!(2);
    q["embedded"] = json!(true);
    assert!(run(&q, None).is_err());
}

#[test]
fn embedded_header_provenance_keeps_legacy_replay() {
    let mut q = request();
    q["layers"] = json!(4);
    q["adc_choice"] = json!("auto");
    q["sclk_hz"] = json!(2500000);
    let book = Book::read("analog", "AnalogParts/1").unwrap();
    let header = text(&book.interfaces["headers"], "six").unwrap();
    for limits in [None, Some([30., 0.03])] {
        let d = module(&q, limits, &[]).unwrap();
        assert_eq!(d["ok"], true);
        assert!(d["schematic"]["bom"].get("JSPI").is_none());
        assert_eq!(
            d["selection"]["knowledge"]["materials"]
                .get(header)
                .is_some(),
            limits.is_none()
        );
    }
    // An infeasible divider has no assembled BOM or comparison header.
    q["sclk_hz"] = json!(625000);
    let rejected = module(&q, None, &[]).unwrap();
    assert_eq!(rejected["ok"], false);
    assert!(
        rejected["selection"]["knowledge"]["materials"]
            .get(header)
            .is_none()
    );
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

#[test]
fn project_revisions_are_registered_and_never_self_approved() {
    let mut q = request();
    let old = run(&q, None).unwrap();
    let new = project(&q, [30., 0.03]).unwrap();
    let shared = "TLV9002IDR";
    assert!(old.get("package_revisions").is_none());
    assert_eq!(old["schematic"], new["schematic"]);
    let rev = &new["package_revisions"][shared];
    assert_eq!(rev, "D0008A-01");
    let part = new["request"]["board"]["parts"]
        .as_array()
        .unwrap()
        .iter()
        .find(|v| v["mpn"] == shared)
        .unwrap();
    let mut pkg: board::Package = parse(&part["package"]).unwrap();
    assert_eq!(pkg.source["footprint_revision"], *rev);
    let mut lib = library().unwrap();
    revision::validate(&lib, shared, &pkg).unwrap();
    pkg.height -= 1;
    assert!(revision::validate(&lib, shared, &pkg).is_err());
    let mut a = Assembly::default();
    a.bom.insert("A".into(), shared.into());
    lib["package_revisions"][shared]["other"] = json!({});
    assert!(automatic_revisions(&a, &lib).is_err());
    q["project"] = json!(true);
    assert!(run(&q, None).is_err());
}

#[test]
fn traced_two_face_drill_is_bound_before_placement() {
    let q = request();
    let legacy = run(&q, None).unwrap();
    assert_eq!(
        legacy["request"]["board"]["through_um"],
        json!([340, 300, 600])
    );
    let value = project(&q, [30., 0.03]).unwrap();
    let deck = &value["request"]["board"];
    assert_eq!(deck["through_um"], json!([390, 350, 740]));
    assert_eq!(deck["through_um"], value["drill_design"]["through_um"]);
    assert!(
        deck["parts"]
            .as_array()
            .unwrap()
            .iter()
            .all(|p| p["package"].is_object())
    );
    assert!(board::two_layer::accepts(Some([390, 350, 740])));
    assert!(!board::two_layer::accepts(Some([390, 350, 730])));
    assert!(!board::two_layer::accepts(None));
    let mut place = q.clone();
    place["stage"] = json!("place");
    let placed = project(&place, [30., 0.03]).unwrap();
    let b = Board::compile(
        parse(&placed["solution"]["board"]).unwrap(),
        &library().unwrap(),
    )
    .unwrap();
    let anchor = b.via(Pt(1000, 1000), None);
    assert!(!b.compatible(&anchor, &b.via(Pt(1689, 1000), None)));
    assert!(b.compatible(&anchor, &b.via(Pt(1690, 1000), None)));
    assert!(b.proc.mask_bridge >= 100);
    let mut damaged = value["request"].clone();
    damaged["board"]["parts"][0]["package"] = Value::Null;
    assert!(board::two_layer::apply(&mut damaged, board::two_layer::selection().unwrap()).is_err());
}

#[test]
fn combined_dc_rechecked_on_edited_routes() {
    let budget = json!({"conditional_v":0.011,"limit_v":0.028});
    let r = json!({"terminals":[{"feed_mv":1.0,"return_mv":1.0},{"feed_mv":10.,"return_mv":-10.}]});
    let worst = physical::pair_mv(&r).unwrap();
    assert_eq!(worst, 20.);
    assert_eq!(physical::dc_check(&budget, worst).unwrap()["ok"], false);
    assert_eq!(physical::dc_check(&budget, 16.).unwrap()["ok"], true);
    assert!(physical::pair_mv(&json!({"terminals":[]})).is_err());
}

#[test]
fn repeated_heat_allocations_cannot_cover_a_missing_case() {
    let mut cases: Vec<_> = (0..4)
        .map(|i| json!({"conditions":{"loads":[i%2],"watts":{"U":i/2}}}))
        .collect();
    assert!(physical::coverage(&json!(cases)));
    cases[3] = cases[1].clone();
    assert!(!physical::coverage(&json!(cases)));
}
