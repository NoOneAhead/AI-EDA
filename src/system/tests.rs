use super::*;
fn base() -> V {
    serde_json::from_str(include_str!("../../examples/system/controller.json")).unwrap()
}
fn request(p: &V) -> Res<V> {
    run(&json!({"product":p,"view":"full"}))
}
#[test]
fn mux_backtracks() {
    let mut p = base();
    p["reserve"] = json!([{"unit":"USART1"},{"unit":"I2C1"}]);
    let r = request(&p).unwrap();
    assert_eq!(r["fw"]["uart"]["unit"], "USART2");
    assert_eq!(r["fw"]["pins"]["ADC2"], "PA4");
    assert_eq!(r["fw"]["dma1"]["RX"], 6);
    p["channels"] = json!(8);
    assert_eq!(request(&p).unwrap()["status"], "blocked");
}
#[test]
fn reserved_timer_conflict() {
    let mut p = base();
    p["reserve"] = json!([{"unit":"TIM3"}]);
    assert_eq!(request(&p).unwrap()["status"], "blocked");
}
#[test]
fn no_hidden_wiring() {
    let mut p = base();
    p["netlist"] = json!(true);
    assert!(request(&p).is_err());
    let mut p = base();
    p["vin_v"] = json!(24);
    assert_eq!(request(&p).unwrap()["source"], V::Null);
}
#[test]
fn aperture_and_permutation() {
    let mut p = base();
    p["timing"] = json!({"expected_v":[1.3,2.,1.4,1.8],"min_track_us":6.});
    let r = request(&p).unwrap();
    assert_eq!(r["state"]["cycles"], 28.5);
    assert_ne!(r["state"]["order"], json!([0, 1, 2, 3]));
    p["timing"]["min_track_us"] = json!(100);
    assert_eq!(request(&p).unwrap()["status"], "blocked");
}
#[test]
fn switching_and_discard() {
    let p = base();
    let pair = |discard| {
        run(&json!({"product":p,"field":"/analysis/adc","state":{"driver_ohm":5000,"cycles":1.5,"discard_first":discard}})).unwrap()
    };
    let a = pair(false);
    let b = pair(true);
    assert!(num(&a["switch_lsb"]) > 1. && num(&b["switch_lsb"]) < num(&a["switch_lsb"]));
    assert!(num(&b["scan_us"]) > num(&a["scan_us"]));
}
#[test]
fn invalid_state_fails_closed() {
    for state in [
        json!({"order":[0,0,1,3]}),
        json!({"temperature":true}),
        json!({"vdda_v":0}),
        json!({"stimuli":[1.3]}),
    ] {
        assert!(run(&json!({"product":base(),"state":state})).is_err())
    }
}
#[test]
fn unqualified_options_are_not_substituted() {
    let mut p = base();
    p["allow"]["transceiver"] = json!(["unavailable"]);
    assert_eq!(request(&p).unwrap()["status"], "blocked");
}
#[test]
fn generated_board_and_capture() {
    let r = request(&base()).unwrap();
    let b = crate::lang::parse(s(&r["net"]["source"])).unwrap();
    for row in list(&r["fw"]["adc"]) {
        let k = b.electrical.resolve(&format!("U1.{}", s(&row["pin"])));
        assert_eq!(b.pad(&k).unwrap().net, row["net"]);
    }
    assert_eq!(r["analysis"]["link"]["fraction"], 0.71);
    let records = lab::schedule(&r, &json!({})).unwrap();
    assert!(list(&records["diagnosis"]["findings"]).is_empty());
}
#[test]
fn measurement_not_auto_corrected() {
    let a = run(&json!({"op":"repair","product":base(),"state":{"stock":false},"view":"full"}))
        .unwrap();
    assert_eq!(a["repair"]["status"], "unresolved");
    assert_eq!(a["repair"]["branch_state"]["stock"], false);
}

fn family(q: V) -> Res<V> {
    super::family::dispatch(&q, &mut Session::default())
}
#[test]
fn all_historical_terminals_survive() {
    let mut count = (0, 0);
    for (name, pins) in [("A", 233), ("B", 163), ("C", 373), ("E", 200)] {
        let file = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join(format!("output/v0.16.0/{name}/system.json"));
        let r: V = serde_json::from_slice(&fs::read(file).unwrap()).unwrap();
        let upgraded = graph::migrate(&r).unwrap();
        assert_eq!(upgraded["connected"], pins);
        assert_eq!(upgraded["nc"], 32);
        count.0 += pins;
        count.1 += num(&upgraded["nc"]) as usize;
        let mut altered = upgraded;
        altered["modules"]["digital/core"]["ports"]["GND"]
            .as_array_mut()
            .unwrap()
            .pop();
        assert!(graph::reconcile(&altered, &r["net"]).is_err())
    }
    assert_eq!(count, (969, 128))
}
#[test]
fn scanner_elaboration_has_identical_board_source() {
    for k in ["A", "B", "C", "E"] {
        let path =
            std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join(format!("output/v0.16.0/{k}"));
        let r: V = serde_json::from_slice(&fs::read(path.join("system.json")).unwrap()).unwrap();
        let result =
            run(&json!({"product":r["product"],"trial":r["net"]["trial"],"view":"full"})).unwrap();
        for id in ["source", "bom", "nets", "test"] {
            assert_eq!(result["net"][id], r["net"][id])
        }
    }
}
#[test]
fn scoped_nets_and_cycles() {
    let q = json!({"op":"compile","view":"full","module":"demo","definitions":{"demo":{"id":"demo","version":"1.0.0","ports":{},"globals":["VCC","GND","IN","OUT"],"parts":[],"instances":[{"id":"stage","count":2,"module":"buffer","requires":"^1.0.0","bind":{"VCC":"VCC","GND":"GND","IN":"IN","OUT":"OUT"}}]}}});
    let n = family(q.clone()).unwrap();
    let m = &n["hierarchy"]["instances"];
    assert_ne!(
        m["root/stage[0]"]["nets"]["IDLE"],
        m["root/stage[1]"]["nets"]["IDLE"]
    );
    let mut bad = q.clone();
    bad["definitions"]["demo"]["instances"][0]["module"] = json!("demo");
    assert!(family(bad).unwrap_err().contains("recursive"));
    let mut typo = q;
    typo["definitions"]["demo"]["instances"][0]["bind"]["IN"] = json!("typo");
    assert!(family(typo).is_err())
}
#[test]
fn reject_stale_module_lock() {
    let mut q = json!({"op":"compile","module":"rc","view":"full"});
    let r = family(q.clone()).unwrap();
    q["lock"] = r["hierarchy"]["lock"].clone();
    assert_eq!(family(q.clone()).unwrap(), r);
    q["lock"]["rc"]["digest"] = json!("bad");
    assert!(family(q).is_err())
}
#[test]
fn rename_preserves_explicit_identity() {
    let mut d = hierarchy::library("rc", "1.0.0").unwrap();
    d["parts"][0]["id"] = json!("series");
    let mut q = json!({"module":"rc","definitions":{"rc":d}});
    let a = hierarchy::Circuit::compile(&q).unwrap();
    q["definitions"]["rc"]["parts"][0]["ref"] = json!("R8");
    let b = hierarchy::Circuit::compile(&q).unwrap();
    assert_eq!(a.identity["R1"], b.identity["R8"])
}
#[test]
fn incompatible_units_do_not_bind() {
    let q = json!({"module":"mount","params":{"x":{"unit":"mV","value":5000}}});
    assert!(hierarchy::Circuit::compile(&q).is_err())
}
#[test]
fn digest_identity_and_transaction() {
    let mut session = Session::default();
    let q = json!({"schema":"family/1","op":"build","design":{"product":base(),"probe_um":400}});
    let a = session.run(&q).unwrap();
    let b = session
        .run(&json!({"schema":"family/1","op":"build","edit":{"/probe_um":450}}))
        .unwrap();
    assert_eq!(b["reused"], 45);
    assert_eq!(b["geometry"], a["geometry"]);
    assert!(
        session
            .run(&json!({"schema":"family/1","op":"build","edit":{"/product/channels":0}}))
            .is_err()
    );
    let rollback = session
        .run(&json!({"schema":"family/1","op":"undo"}))
        .unwrap();
    assert_eq!(rollback["rev"], a["rev"])
}
