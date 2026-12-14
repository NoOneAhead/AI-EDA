use serde_json::{Value, json};
use std::process::Command;
fn request(q: Value) -> Value {
    let out = Command::new(env!("CARGO_BIN_EXE_aieda"))
        .args(["hdi", &q.to_string()])
        .env(
            "AIEDA_LIBRARY",
            concat!(env!("CARGO_MANIFEST_DIR"), "/library"),
        )
        .output()
        .unwrap();
    serde_json::from_slice(&out.stdout).unwrap()
}
fn coupon(same: bool, last: usize) -> Value {
    let net = if same { "A" } else { "B" };
    let mut parts = vec![];
    for (i, x) in [2000, 5000, 2700, 4300].into_iter().enumerate() {
        parts.push(json!({"id":format!("J{i}"),"mpn":"coupon","at":[x,3000],"bottom":i>1,"bind":{"1":if i>1{net}else{"A"}},"package":{"kind":"pad","source":{"test":true},"height":1,"body":[300,300],"tolerance":0,"court":0,"lands":{"p":{"size":[300,300],"mask":[380,380],"paste":[260,260]}},"sites":[["1","port","passive",[0,0],"p"]]}}))
    }
    let mut runs = json!([{"net":"A","lines":[[[2000,3000],[5000,3000],1]],"vias":[{"drill":if last==4{"through"}else{"blind"},"at":[3500,3000],"first":1,"last":last,"finished":200,"tool":240,"plate":20,"land":400,"anti":600}]}]);
    let bottom = json!([[2700, 3000], [4300, 3000], 4]);
    if same {
        runs[0]["lines"].as_array_mut().unwrap().push(bottom)
    } else {
        runs.as_array_mut()
            .unwrap()
            .push(json!({"net":"B","lines":[bottom]}))
    }
    json!({"op":"check","board":{"parts":parts,"ground":"G","planes":{},"line":80,"gap":80,"size":[7000,6000],"grid":50,"process":"HDI1","copper":[18,18,18,18],"dielectric":[80,950,80]},"routes":runs})
}
#[test]
fn span_changes_short() {
    assert_eq!(request(coupon(false, 2))["ok"], true);
    assert_eq!(request(coupon(false, 4))["status"], "error")
}
#[test]
fn same_name_is_not_connectivity() {
    assert_eq!(request(coupon(true, 2))["open"], json!(["A"]));
    assert_eq!(request(coupon(true, 4))["ok"], true);
}
#[test]
fn ordinary_process_refuses_blind() {
    let mut q = coupon(false, 2);
    q["board"]["process"] = json!("ML");
    q["board"]["line"] = json!(100);
    q["board"]["gap"] = json!(100);
    assert!(request(q)["error"].as_str().unwrap().contains("span"))
}
#[test]
fn lane_boundary() {
    for (w, g, n) in [(150, 150, 0), (100, 100, 1), (200, 100, 1), (201, 100, 0)] {
        assert_eq!(
            request(json!({"op":"capacity","um":[800,400,w,g]}))["lanes"],
            n
        )
    }
}
