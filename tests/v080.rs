use serde_json::{Value, json};
use std::{fs, path::PathBuf, process::Command};
fn exe() -> Command {
    Command::new(env!("CARGO_BIN_EXE_aieda"))
}
fn folder(tag: &str) -> PathBuf {
    let path = std::env::temp_dir().join(format!(
        "aieda-080-{tag}-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    assert!(!path.exists());
    path
}
#[test]
fn export_replay_and_tampering() {
    let dst = folder("replay");
    let export = || {
        exe()
            .args([
                "generate",
                "examples/intent/filter40.intent",
                r#"{"budget":{"candidates":1}}"#,
                "--out",
            ])
            .arg(&dst)
            .output()
            .unwrap()
    };
    let first = export();
    assert!(first.status.success());
    assert!(!export().status.success());
    let v: Value = serde_json::from_slice(&first.stdout).unwrap();
    assert_eq!(v["status"], "feasible");
    let check = || {
        exe()
            .arg("designcheck")
            .arg(&dst)
            .output()
            .unwrap()
            .status
            .success()
    };
    assert!(check());
    for name in [
        "search.json",
        "source.intent",
        &format!("{}/PTH.drl", v["best"].as_str().unwrap()),
    ] {
        let path = dst.join(name);
        let saved = fs::read(&path).unwrap();
        fs::write(&path, b"0").unwrap();
        assert!(!check());
        fs::write(path, saved).unwrap()
    }
    assert!(check());
    fs::remove_dir_all(dst).unwrap()
}
#[test]
fn topology_and_model_seals() {
    let dst = folder("seal");
    fs::create_dir_all(dst.join("topologies")).unwrap();
    fs::write(dst.join("topologies/rc.json"), "{}").unwrap();
    let test = exe()
        .env("AIEDA_LIBRARY", &dst)
        .args([
            "design",
            "examples/intent/filter18.intent",
            r#"{"op":"library"}"#,
        ])
        .output()
        .unwrap();
    let v: Value = serde_json::from_slice(&test.stdout).unwrap();
    assert_eq!(v["status"], "unknown");
    assert!(v["reason"].as_str().unwrap().starts_with("E_DIGEST"));
    fs::remove_dir_all(dst).unwrap()
}
#[test]
fn inductor_nominal_and_dcr() {
    let dir = folder("L");
    fs::create_dir(&dir).unwrap();
    let path = dir.join("test.board");
    fs::write(
        &path,
        r#"board test = rect(28mm,22mm) | layers(2)
J = device("TSW-102-07-G-D") | auto()
L = device("MLZ2012N100LT000") | auto()
R = device("CRCW08051K00FKEA") | auto()
pin J.1 = source(3.3V)
pin J.2 = ground
net V = [J.1,L.1]
net OUT = [L.2,R.1]
net GND = [J.2,R.2]
nc = [J.3,J.4]
"#,
    )
    .unwrap();
    let r = exe()
        .arg("sim")
        .arg(&path)
        .arg(json!({"op":"dc","detail":true}).to_string())
        .output()
        .unwrap();
    let v: Value = serde_json::from_slice(&r.stdout).unwrap();
    assert_eq!(v["status"], "pass", "{v}");
    assert!((v["metrics"]["v:OUT"].as_f64().unwrap() - 3300. / 1000.3).abs() < 1e-9);
    fs::remove_dir_all(dir).unwrap()
}
