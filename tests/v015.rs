//! Offline round trips across independent processes. Never share an output with other tests.
use serde_json::{Value, json};
use std::{
    fs,
    io::Write,
    path::PathBuf,
    process::{Command, Stdio},
};
fn run(q: Value, ok: bool) -> Value {
    let mut p = Command::new(env!("CARGO_BIN_EXE_aieda"))
        .args(["experiment", "-"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    p.stdin
        .take()
        .unwrap()
        .write_all(q.to_string().as_bytes())
        .unwrap();
    let out = p.wait_with_output().unwrap();
    assert_eq!(out.status.success(), ok, "{out:?}");
    serde_json::from_slice(&out.stdout).unwrap()
}
fn sample(name: &str) -> Value {
    serde_json::from_slice(&fs::read(format!("examples/experiment/{name}.json")).unwrap()).unwrap()
}
struct Work(PathBuf);
impl Work {
    fn new(id: &str) -> Self {
        let folder = std::env::temp_dir().join(format!("aieda-lab-{id}-{}", std::process::id()));
        fs::create_dir(&folder).unwrap();
        Self(folder)
    }
}
impl Drop for Work {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}
#[test]
fn captured_failure_is_retained() {
    let tmp = Work::new("dc");
    let mut c = sample("import");
    let path = tmp.0.join("capture");
    c["out"] = json!(path);
    let id = run(c.clone(), true)["record"].clone();
    run(c, false);
    assert_eq!(
        run(json!({"op":"replay","record":path}), true)["provenance"]["record"],
        id
    );
    let mut sim = sample("simulate");
    sim["out"] = json!(tmp.0.join("prediction"));
    run(sim.clone(), true);
    let mut cmp = sample("report");
    cmp["prediction"] = sim["out"].clone();
    cmp["observation"] = json!(path);
    cmp["out"] = json!(tmp.0.join("review"));
    let r = run(cmp.clone(), true);
    assert_eq!(r["status"], "deviation");
    assert!(tmp.0.join("review/review.html").is_file());
    let mut diagnostic = sample("diagnose");
    diagnostic["capture"] = json!(path);
    assert_eq!(run(diagnostic, true)["top"][0], "reference");
    fs::write(path.join("source.bin"), "corrupt").unwrap();
    run(json!({"op":"replay","record":path}), false);
    cmp["out"] = json!(tmp.0.join("new"));
    run(cmp, false);
}
#[test]
fn indexed_fft_and_cross_block_window() {
    let tmp = Work::new("fft");
    let file = tmp.0.join("test.f64");
    let path = tmp.0.join("capture");
    let samples = (0..10001)
        .flat_map(|i| (3. + (std::f64::consts::TAU * i as f64 / 16.).sin()).to_le_bytes())
        .collect::<Vec<_>>();
    fs::write(&file, samples).unwrap();
    let mut q = sample("import");
    q["file"] = json!(file);
    q["format"] = json!("f64le");
    q["rate_hz"] = json!(4096);
    q["channels"] = json!([q["channels"][6]]);
    q["out"] = json!(path);
    q["implicit_time"] = json!(true);
    run(q, true);
    let r = run(
        json!({"op":"spectrum","record":path,"channel":"OUT","fft":1024,"remove_mean":true}),
        true,
    );
    assert_eq!(r["peak"]["hz"], 256.);
    assert!((r["peak"]["amplitude"].as_f64().unwrap() - 1.).abs() < 1e-8);
    let part = json!({"op":"inspect","record":path,"start":8191,"count":2});
    assert_eq!(
        run(part.clone(), true)["rows"][1][1]
            .as_f64()
            .unwrap()
            .round(),
        3.
    );
    let mut b = fs::read(path.join("rows.f64")).unwrap();
    b[8192 * 16] ^= 1;
    fs::write(path.join("rows.f64"), b).unwrap();
    run(part, false);
}
#[test]
fn frequency_axis_cannot_be_reinterpreted_as_time() {
    let tmp = Work::new("frequency");
    let file = tmp.0.join("scan.csv");
    let record = tmp.0.join("capture");
    fs::write(&file, "frequency_hz,OUT\n10,0.3\n100,0.2\n1000,0.05\n").unwrap();
    let mut q = sample("import");
    q["file"] = json!(file);
    q["out"] = json!(record);
    q["axis"] = json!("frequency_hz");
    q["channels"] = json!([q["channels"][6]]);
    q["view"] = json!("full");
    let r = run(q, true);
    assert_eq!(r["index"]["end_hz"], 1000.);
    assert!(r["index"]["metrics"]["OUT"]["period_s"].is_null());
    run(
        json!({"op":"spectrum","record":record,"channel":"OUT"}),
        false,
    );
}
#[test]
fn offline_cli_and_evidence_boundary() {
    let reply = Command::new(env!("CARGO_BIN_EXE_aieda"))
        .args(["experiment", "plan", "examples/experiment/plan.json"])
        .output()
        .unwrap();
    assert!(reply.status.success() && reply.stdout.len() < 2048);
    let v: Value = serde_json::from_slice(&reply.stdout).unwrap();
    assert_eq!(v["hardware_verified"], false);
    assert_eq!(v["nets"].as_array().unwrap().len(), 7);
    let mut q = sample("plan");
    q["dut"] = json!("examples/experiment/mcu.json");
    let plan = run(q, true);
    assert_eq!(plan["status"], "partial");
    assert_eq!(plan["functional"], "unverified");
}
