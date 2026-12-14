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
