use super::*;

fn low() -> Value {
    serde_json::from_str(include_str!("../../examples/intent/filter18.intent")).unwrap()
}
fn report(x: &Value, q: Value) -> Value {
    cli(&x.to_string(), &q.to_string()).unwrap()
}
#[test]
fn dimensionality_unknown_conflict() {
    let mut x = low();
    x["supply"] = json!("3.3A");
    assert_eq!(report(&x, json!({}))["status"], "invalid");
    x = low();
    x["rail"] = json!("5V");
    assert_eq!(report(&x, json!({}))["status"], "infeasible");
    x = low();
    x["output"]["load"] = Value::Null;
    assert_eq!(report(&x, json!({}))["status"], "unknown");
    x = low();
    x["hard"] = json!({"noise":"30nV"});
    assert_eq!(report(&x, json!({}))["status"], "unknown");
    x = low();
    x["input"]["unknown"] = json!(0);
    assert_eq!(report(&x, json!({}))["status"], "unsupported");
    x = low();
    x["pass"] = json!(["5kHz", "1dB"]);
    assert_eq!(report(&x, json!({}))["status"], "infeasible");
    x = low();
    x["output"]["gain"] = json!([1, 0]);
    assert_eq!(report(&x, json!({}))["status"], "infeasible");
}
#[test]
fn library_graph_equivalence_and_asymmetry() {
    assert!(audit().unwrap()["topologies"].as_array().unwrap().len() >= 35);
    let mut g = Graph::new(&["rc".into(), "rc".into()]).unwrap();
    let other = Graph::new(&["ladder".into()]).unwrap();
    assert_eq!(g.key, other.key);
    g.names[4] = "OTHER".into();
    g.elements.reverse();
    g.elements[0].nodes.swap(0, 1);
    assert_eq!(g.canonical(), other.key);
    let mut a = Graph::new(&["sk".into()]).unwrap();
    a.elements.last_mut().unwrap().nodes.swap(0, 1);
    assert_ne!(a.key, a.canonical());
    assert!(Graph::new(&["crystal".into()]).is_err());
    assert!(template("../rc").is_err())
}
#[test]
fn series_and_binding() {
    for n in [6, 12, 24, 48, 96] {
        let a = electric::synth::preferred(&format!("E{n}")).unwrap();
        assert_eq!(a.len(), n);
        assert!(a.windows(2).all(|z| z[0] < z[1]))
    }
    let s = Stock::load(&json!({"require":{"amp.channels":2,"amp.gbw_typ_hz":[900000,2000000]}}))
        .unwrap();
    assert!(s.find("amp", |_| true).is_ok());
    assert!(s.find("L", |_| true).is_ok());
    assert!(s.find("diode", |_| true).is_ok());
    let s = Stock::load(&json!({"require":{"amp.unavailable":1},"forbid":["C"]})).unwrap();
    assert!(s.find("amp", |_| true).is_err() && s.find("C", |_| true).is_err());
}
#[test]
fn physical_branch_and_loaded_response() {
    let mut x = low();
    let q = json!({"detail":true,"budget":{"candidates":1}});
    let a = report(&x, q.clone());
    x["stop"][1] = json!("40dB");
    let b = report(&x, q);
    assert_eq!(a["summary"]["status"], "feasible");
    assert_eq!(b["summary"]["status"], "feasible");
    assert_eq!(b["search"][0]["screened_in"], 0);
    assert!(
        b["search"][0]["single_best_stop_db_with_pass"]
            .as_f64()
            .unwrap()
            < 40.
    );
    let r = &b["candidates"][0];
    assert_ne!(
        r["trace"]["signal"]["structure"],
        a["candidates"][0]["trace"]["signal"]["structure"]
    );
    assert_eq!(r["cam"]["readback"], "verified");
    assert!(number(&r["metrics"]["loaded_stop_db"]).unwrap() >= 40.);
    assert!(number(&r["metrics"]["loaded_pass_db"]).unwrap() <= 1.);
    assert!(r["electrical"]["corners"].as_array().unwrap().len() >= 16)
}
#[test]
fn budget_and_pruning() {
    for k in [
        "ms",
        "candidates",
        "parameters",
        "pcb",
        "physics",
        "simulations",
        "variants",
        "beam",
    ] {
        let q = json!({"budget":{(k):0}});
        assert_eq!(report(&low(), q)["status"], "budget", "{k}")
    }
    let mut x = low();
    x["hard"] = json!({"parts":2});
    assert_eq!(report(&x, json!({}))["status"], "infeasible");
    let mut x = low();
    x["parts"] = json!({"allow":[]});
    assert_eq!(report(&x, json!({}))["status"], "unknown");
    let a = report(&low(), json!({"level":"B"}));
    let z = report(&low(), json!({"level":"B","prune":false,"dedup":false}));
    assert_eq!(a["best"], z["best"]);
    assert!(number(&a["combinations"]).unwrap() < number(&z["combinations"]).unwrap());
}
#[test]
fn group_conflicts() {
    let mut x: Value =
        serde_json::from_str(include_str!("../../examples/intent/tiny.intent")).unwrap();
    x["interfaces"]["uart"] = json!(2);
    let v = report(&x, json!({"level":"B"}));
    assert_eq!(v["status"], "unknown");
    assert!(v["reason"].as_str().unwrap().contains("E_PIN"));
    x["interfaces"]["uart"] = json!(1);
    x["interfaces"]["fixed"] = json!({"uart1":["PA1","PA2"]});
    assert_eq!(report(&x, json!({"level":"B"}))["retained"], 0);
    x["interfaces"]["fixed"] = json!({"uart1":["PA6","PA7"]});
    let r = report(&x, json!({"level":"B","detail":true}));
    assert_eq!(
        r["candidates"][0]["trace"]["mux"]["selected"][0]["unit"],
        "UPDI"
    );
    let mut y: Value =
        serde_json::from_str(include_str!("../../examples/intent/stm32.intent")).unwrap();
    y["mcu"] = json!("STM32F405VGT6");
    let r = report(&y, json!({"level":"B","detail":true}));
    assert!(
        r["candidates"][0]["source"]
            .as_str()
            .unwrap()
            .contains("VCAP_2")
    );
}
#[test]
fn warm_matches_cold_and_missing_metrics_never_dominate() {
    let mut engine = Engine::default();
    let mut x = low();
    let q = json!({"intent":x,"budget":{"candidates":1}});
    let r = engine.request(&q, None).unwrap();
    x["hard"] = json!({"parts":4});
    let warm = engine
        .request(
            &json!({"op":"refine","change":{"hard":x["hard"]},"budget":{"candidates":1}}),
            None,
        )
        .unwrap();
    let cold = report(&x, json!({"budget":{"candidates":1}}));
    assert_eq!(warm["reused"], 1);
    assert_eq!(warm["metrics"], cold["metrics"]);
    assert_eq!(warm["best"], cold["best"]);
    assert_ne!(r["best"], warm["best"]);
    assert!(!dominates(
        &json!({}),
        &json!({"rise":0.1}),
        &["rise".into()]
    ));
}
#[test]
fn isolated_feedback_branch_and_floating_input() {
    let mut x = low();
    x["hard"] = json!({"output_r":"1Ohm"});
    x["parts"] = json!({"forbid":["amp"]});
    let r = report(&x, json!({"level":"C"}));
    assert_eq!(r["retained"], 0);
    let code = report(&low(), json!({"op":"generate_board","level":"B"}))["source"]
        .as_str()
        .unwrap()
        .to_owned();
    let test = code.replace("pin J1.3 = output", "pin J1.3 = input");
    assert_eq!(crate::lang::erc(&test).unwrap()["status"], "fail");
}
