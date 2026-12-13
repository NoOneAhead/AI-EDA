use serde_json::{Value, json};
use std::{fs, path::Path, process::Command};
fn call(args: &[&str], expected: bool) -> Value {
    let o = Command::new(env!("CARGO_BIN_EXE_aieda"))
        .args(args)
        .output()
        .unwrap();
    assert_eq!(
        o.status.success(),
        expected,
        "{}",
        String::from_utf8_lossy(&o.stdout)
    );
    serde_json::from_slice(&o.stdout).unwrap()
}
#[test]
fn replay_fails_closed() {
    let p = std::env::temp_dir().join(format!("aieda060-{}", std::process::id()));
    let dir = p.to_str().unwrap();
    assert!(!p.exists());
    let q = json!({"op":"ac","in":"SENSOR","out":"ADC","start":1,"stop":10000,"points":301});
    let result = call(
        &["simout", "examples/conditioner.board", &q.to_string(), dir],
        true,
    );
    assert_eq!(result["analysis_status"], "pass");
    call(&["simcheck", dir], true);
    for filename in [
        "wave.csv",
        "wave.svg",
        "result.json",
        "sha256.json",
        "source.txt",
        "request.json",
    ] {
        let path = p.join(filename);
        let original = fs::read(&path).unwrap();
        fs::write(&path, [original.as_slice(), b"\n"].concat()).unwrap();
        call(&["simcheck", dir], false);
        fs::write(&path, original).unwrap()
    }
    call(&["simcheck", dir], true);
    fs::remove_dir_all(p).unwrap();
}
#[test]
fn no_false_pass() {
    for file in ["mcu", "stm32", "stm32-4", "f405"] {
        let source = format!("examples/{file}.board");
        assert!(Path::new(&source).is_file());
        let r = call(&["sim", &source], true);
        assert_eq!(r["status"], "unknown");
        assert_eq!(r["topology"], "pass");
        assert!(!r["uncovered"].as_array().unwrap().is_empty())
    }
}
