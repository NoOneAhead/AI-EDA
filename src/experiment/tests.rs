use super::*;
#[test]
fn no_live_transport_or_promotions() {
    for v in [
        json!({"mode":"live_readonly"}),
        json!({"mode":"live_control"}),
        json!({"promote":true}),
        json!({"raw_command":"x"}),
        json!({"device":"COM1"}),
    ] {
        let mut q = v;
        q["op"] = json!("instrument");
        assert!(run(&q).is_err())
    }
    for name in ["//host/file", "COM1", "nul.txt", "https://example"] {
        assert!(local(&json!(name)).is_err())
    }
}
#[test]
fn scpi_block_is_binary_safe() {
    let q = json!({"op":"scpi","view":"full","bytes":[35,49,51,0,10,255,13,10]});
    assert_eq!(run(&q).unwrap()["payload"], json!([0, 10, 255]));
    for s in ["#11xX", "#29", "#0", "#15no", "#1q1"] {
        assert!(run(&json!({"op":"scpi","response":s})).is_err())
    }
}
#[test]
fn scpi_transcripts_only() {
    assert_eq!(
        run(&json!({"op":"scpi","response":"-1,\"input,range\""})).unwrap()["fields"],
        json!(["-1", "input,range"])
    );
    assert_eq!(
        run(&json!({"op":"scpi","request":"*IDN?"})).unwrap()["executed"],
        false
    );
    for x in ["x?;y?", "raw", "*IDN?\nx?"] {
        assert!(run(&json!({"op":"scpi","request":x})).is_err())
    }
}
fn sim() -> Value {
    json!({"op":"instrument","class":"supply","mode":"simulated","allow_output":true,"limits":{"volts":5,"amps":0.1,"timeout_ms":50},"actions":[{"op":"set","volts":3,"amps":0.05},{"op":"estop"}]})
}
#[test]
fn safety_stop_and_readback() {
    for act in [
        json!({"op":"estop"}),
        json!({"op":"abort"}),
        json!({"op":"disconnect"}),
        json!({"op":"readback","elapsed_ms":51}),
        json!({"op":"set","volts":6,"amps":0.01}),
    ] {
        let mut q = sim();
        q["actions"][1] = act;
        let r = run(&q).unwrap();
        assert_eq!(r["status"], "stopped");
        assert_eq!(r["state"]["enabled"], false);
        q["actions"]
            .as_array_mut()
            .unwrap()
            .push(json!({"op":"readback"}));
        assert!(run(&q).is_err());
    }
}
#[test]
fn simulation_interlock() {
    let mut q = sim();
    q["allow_output"] = json!(false);
    assert!(run(&q).is_err());
    q["class"] = json!("dmm");
    q["allow_output"] = json!(true);
    assert!(run(&q).is_err())
}
fn fit() -> Value {
    let rows=(0..10).map(|i|json!({"id":i.to_string(),"x":i,"y":2*i+1,"sigma":0.02,"set":if i<7{"train"}else{"holdout"},"run":i/7})).collect::<Vec<_>>();
    json!({"op":"calibrate","model":"line","bounds":[[-5,5],[-5,5]],"initial":[0,0],"samples":rows,"split":"run"})
}
#[test]
fn holdout_and_parameter_recovery() {
    let mut q = fit();
    let r = run(&q).unwrap();
    assert_eq!(r["status"], "holdout_pass");
    assert!((num(&r["parameters"][0]).unwrap() - 2.).abs() < 1e-8);
    q["samples"][8]["y"] = json!(4);
    assert_eq!(run(&q).unwrap()["status"], "rejected")
}
#[test]
fn split_leakage_is_rejected() {
    let mut q = fit();
    q["samples"][9]["run"] = json!(0);
    assert!(run(&q).is_err());
    let mut q = fit();
    q["samples"][8]["id"] = json!("1");
    assert!(run(&q).is_err())
}
#[test]
fn no_confidence_on_degenerate_design() {
    let mut q = fit();
    for x in q["samples"].as_array_mut().unwrap() {
        x["x"] = json!(1)
    }
    assert_eq!(run(&q).unwrap()["status"], "unidentifiable")
}
#[test]
fn bounded_models_require_positive_domain() {
    let mut q = fit();
    q["model"] = json!("thermal");
    assert!(run(&q).is_err());
    let mut q = fit();
    q["samples"][0]["sigma"] = json!(0);
    assert!(run(&q).is_err())
}
#[test]
fn minus_three_db_and_uncertainty() {
    let q = json!({"op":"response","points":[{"hz":1,"input":1,"output":2,"sigma_in":0.01,"sigma_out":0.02},{"hz":10,"input":1,"output":1,"sigma_in":0.01,"sigma_out":0.02}]});
    let r = run(&q).unwrap();
    assert!((num(&r["low_gain"]["sigma"]).unwrap() - 0.02 * 2f64.sqrt()).abs() < 1e-12);
    assert!((1. ..10.).contains(&num(&r["cutoff_hz"]).unwrap()))
}
#[test]
fn diagnosis_abstains_and_obeys_budget() {
    let mut q = json!({"op":"next","circuit":{"ri":47000,"rf":100000,"c":1e-8,"rs":10,"input":1.65,"reference":3.3,"load":100000,"vcc":3.3,"vin":5},"budget":0});
    let r = run(&q).unwrap();
    assert_eq!(r["status"], "unknown");
    assert!(r["next"].is_null());
    q["budget"] = json!(12);
    q["available"] = json!(["scope"]);
    let r = run(&q).unwrap();
    assert_eq!(r["next"]["instrument"], "scope");
    q["blocked"] = json!(["OUT"]);
    assert!(run(&q).unwrap()["next"].is_null())
}
#[test]
fn guarded_intervals_never_override_source() {
    let mut q = json!({"op":"assess","dut":"examples/experiment/edge.json","results":{"bias":{"value":1.65,"sigma":0.001},"gain":{"value":-2.1,"sigma":0.01},"cutoff":{"value":150,"sigma":1}}});
    assert_eq!(run(&q).unwrap()["status"], "inside");
    q["results"]["bias"]["value"] = json!(1.6);
    assert_eq!(run(&q).unwrap()["status"], "inconclusive");
    q["results"]["bias"]["value"] = json!(1.4);
    assert_eq!(run(&q).unwrap()["status"], "outside")
}
#[test]
fn oversized_and_interfering_probes() {
    let mut q = json!({"op":"fixture","dut":"examples/experiment/edge.json","barrels_um":[3000]});
    assert_eq!(run(&q).unwrap()["status"], "blocked");
    q["probe"] = json!({"length":5000,"diameter":700,"travel":5000});
    assert!(run(&q).is_err())
}
#[test]
fn board_revision_mismatch() {
    let mut dut = read(Path::new("examples/experiment/edge.json")).unwrap();
    dut["revision"] = json!("stale");
    assert!(run(&json!({"op":"simulate","dut":dut})).is_err());
    dut["assembly"] = json!("examples/assembly/adc.json");
    dut.as_object_mut().unwrap().remove("revision");
    assert!(run(&json!({"op":"plan","dut":dut})).is_err())
}
