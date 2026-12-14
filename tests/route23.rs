use serde_json::{Value, json};
use std::process::Command;

fn ask(v: Value) -> Value {
    let out = Command::new(env!("CARGO_BIN_EXE_aieda"))
        .args(["hdi", &v.to_string()])
        .env(
            "AIEDA_LIBRARY",
            concat!(env!("CARGO_MANIFEST_DIR"), "/library"),
        )
        .output()
        .unwrap();
    serde_json::from_slice(&out.stdout).unwrap()
}
fn board() -> Value {
    let mut parts = vec![];
    for (i, x) in [3000, 12000].into_iter().enumerate() {
        parts.push(json!({"id":format!("P{i}"),"mpn":"test","at":[x,5000],"bind":{"1":"A","2":"B"},"package":{"kind":"port","body":[1000,3000],"height":1000,"tolerance":0,"court":0,"source":{"test":true},"lands":{"p":{"size":[400,400],"mask":[470,470],"paste":[360,360]}},"sites":[["1","A","signal",[0,800],"p"],["2","B","signal",[0,-800],"p"]]}}))
    }
    json!({"parts":parts,"ground":"GND","size":[16000,10000],"grid":100,"line":120,"gap":90,"copper":[18,18,18,18],"planes":{},"dielectric":[80,950,80],"process":"ML","rules":{"fixed":["P0"]}})
}
#[test]
fn invalidation() {
    let a = ask(json!({"board":board(),"detail":true}));
    assert_eq!(a["connected"], 2);
    let q = json!({"op":"patch","previous":a,"revision":a["revision"],"edits":[{"op":"move","id":"P1","at":[12000,6000]}]});
    let r = ask(q.clone());
    assert_eq!(r["ok"], true, "{r}");
    assert_eq!(r["change"]["count"], 2);
    let mut z = q.clone();
    z["edits"][0]["id"] = json!("P0");
    assert!(ask(z)["error"].is_string());
    let mut z = q;
    z["revision"] = json!("old");
    assert!(ask(z)["error"].is_string());
}
#[test]
fn exact_budget() {
    let a = ask(json!({"board":board(),"board_limit":0}));
    assert_eq!(a["expanded"], 0);
    assert_eq!(a["ok"], false)
}
#[test]
fn deterministic_placement() {
    let mut q = json!({"board":board(),"op":"optimize","beam":3,"rounds":1,"detail":true});
    let a = ask(q.clone());
    q["serial"] = json!(true);
    let b = ask(q);
    assert_eq!(a["ok"], true);
    assert_eq!(a["routes"], b["routes"]);
    assert_eq!(a["board"]["parts"][0]["at"], json!([3000, 5000]));
    assert!(a["length_um"].as_u64().unwrap() < 18000)
}
