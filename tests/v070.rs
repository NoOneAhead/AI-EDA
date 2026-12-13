use serde_json::{Value, json};
use std::{fs, process::Command};
fn field(q: Value) -> Value {
    let out = Command::new(env!("CARGO_BIN_EXE_aieda"))
        .args(["field", &q.to_string()])
        .output()
        .unwrap();
    serde_json::from_slice(&out.stdout).unwrap()
}
#[test]
fn digest_and_invalid_inputs_fail_closed() {
    let p = std::env::temp_dir().join(format!("aieda070-material-{}", std::process::id()));
    fs::create_dir(&p).unwrap();
    fs::create_dir(p.join("materials")).unwrap();
    let file = p.join("materials/standard.json");
    let seal = p.join("materials/standard.sha256");
    fs::copy("library/materials/standard.sha256", &seal).unwrap();
    fs::write(&file, "{}").unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_aieda"))
        .env("AIEDA_LIBRARY", &p)
        .args(["field", r#"{"op":"materials"}"#])
        .output()
        .unwrap();
    assert!(!out.status.success());
    let bad: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(bad["error"], "E_DIGEST");
    fs::remove_file(file).unwrap();
    fs::remove_file(seal).unwrap();
    fs::remove_dir(p.join("materials")).unwrap();
    fs::remove_dir(p).unwrap();
    for input in [
        json!({"op":"materials","library":"../library"}),
        json!({"op":"impedance","er":4,"width_um":0,"height_um":200}),
        json!({"op":"sheet","nx":10000}),
        json!({"op":"batch","cases":[{"op":"batch"}]}),
        json!({"op":"barrel","branches":[{"drill_um":1,"length_um":1,"plating_um":-1}]}),
    ] {
        assert!(field(input).get("error").is_some())
    }
}
#[test]
fn impedances_are_forward_verified() {
    let v = field(
        json!({"op":"impedance","height_um":200,"er":4.2,"copper_um":35,"target_ohm":50,"widths_um":[200,250,350,400],"min_width_um":250,"tolerance_ohm":5,"corners":[{"er":4.5}]}),
    );
    assert_eq!(v["selection"]["trials"], 3);
    assert_eq!(v["selection"]["forward_verified"], true);
    assert_eq!(v["status"], "computed");
    assert!(v["corners"][0][1]["z_ohm"].is_number());
}
#[test]
fn multiple_ports_and_optional_fields() {
    let q = json!({"op":"reduce","ports":["J1.1","R1.1","R4.1"],"plating_um":20,"matrix":true,"circuit":true});
    let o = Command::new(env!("CARGO_BIN_EXE_aieda"))
        .args(["physics", "examples/distribution.board", &q.to_string()])
        .output()
        .unwrap();
    let r: Value = serde_json::from_slice(&o.stdout).unwrap();
    assert!(o.status.success(), "{r}");
    assert!(r["metrics"]["mna_delta_v"].as_f64().unwrap() < 1e-8);
    assert!(r["circuit"]["parts"].as_array().unwrap().len() >= 2);
    assert_eq!(r["columns_s"].as_array().unwrap().len(), 3);
}
