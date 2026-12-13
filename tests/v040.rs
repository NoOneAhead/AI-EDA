use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::{BufRead, BufReader, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
};

const EXE: &str = env!("CARGO_BIN_EXE_aieda");
struct Temp(PathBuf);
impl Temp {
    fn new(name: &str) -> Self {
        let d = std::env::temp_dir().join(format!(
            "aieda040-{}-{name}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::create_dir(&d).unwrap();
        Self(d)
    }
}
impl Drop for Temp {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}
fn cli(dir: &Path, args: &[&str], lib: bool, ok: bool) -> Value {
    let mut cmd = Command::new(EXE);
    cmd.current_dir(dir).args(args);
    if lib {
        cmd.env("AIEDA_LIBRARY", dir);
    }
    let out = cmd.output().unwrap();
    let v: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(out.status.success(), ok, "{v}");
    v
}
#[test]
fn add_a_new_model_without_compilation_and_reject_corruption() {
    let t = Temp::new("library");
    let d = &t.0;
    let model = d.join("TEST42.json");
    let mut data = json!({"format":1,"revision":"test.1","mpn":"TEST42","manufacturer":"fixture",
        "package":"TEST","geometry":"chip(2mm,1mm,1mm)","sources":["synthetic test only"],
        "pins":[{"number":1,"name":"A","role":"passive"},{"number":2,"name":"K","role":"passive"}],
        "functions":{"A":"terminal"},"constraints":{}});
    fs::write(&model, data.to_string()).unwrap();
    fs::write(d.join("unrelated.json"), "broken").unwrap();
    let args = ["catalog", "seal", "TEST42"];
    cli(d, &args, true, true);
    assert_eq!(
        cli(d, &["catalog", "TEST42", "pin.A"], true, true)["pin"]["number"],
        1
    );
    fs::write(
        d.join("a.board"),
        r#"board external = rect(20mm,10mm) | layers(2)
D = device("TEST42") | at(5mm,4mm)
R = part("R0805","1k") | at(12mm,4mm)
net A = [D.A,R.1]
net B = [D.K,R.2]"#,
    )
    .unwrap();
    cli(d, &["export", "a.board", "--out", "out"], true, true);
    data["revision"] = json!("test.2");
    fs::write(&model, data.to_string()).unwrap();
    assert_eq!(
        cli(d, &["eval", "a.board"], true, false)["code"],
        "E_DIGEST"
    );
    cli(d, &args, true, true);
    assert_eq!(cli(d, &["verify", "out"], true, false)["code"], "E_DIGEST");
    data["pins"][1]["number"] = json!(1);
    fs::write(&model, data.to_string()).unwrap();
    assert_eq!(cli(d, &args, true, false)["code"], "E_DEVICE");
    assert_eq!(
        cli(d, &["catalog", "../other"], true, false)["code"],
        "E_DEVICE"
    );
}
#[test]
fn semantic_transactions_restore_exact_state() {
    let t = Temp::new("session");
    let mut proc = Command::new(EXE)
        .current_dir(&t.0)
        .arg("mcp")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    {
        let mut input = proc.stdin.take().unwrap();
        let mut output = BufReader::new(proc.stdout.take().unwrap());
        let mut call = |name: &str, args: Value, ok: bool| -> Value {
            writeln!(input,"{}",json!({"jsonrpc":"2.0","method":"tools/call","id":7,"params":{"name":name,"arguments":args}})).unwrap();
            let mut s = String::new();
            output.read_line(&mut s).unwrap();
            let response: Value = serde_json::from_str(&s).unwrap();
            let block = &response["result"];
            let data: Value =
                serde_json::from_str(block["content"][0]["text"].as_str().unwrap()).unwrap();
            assert_eq!(block["isError"], !ok, "{data}");
            assert!(data["us"].is_number());
            data
        };
        let src = include_str!("../examples/filter4.board");
        call("eval", json!({"code":src}), true);
        call(
            "tx",
            json!({"action":"checkpoint","tag":"base","base":1}),
            true,
        );
        let edit = json!([{"id":"R1","at_um":[14000,18000]},{"id":"R2","at_um":[14000,16000]}]);
        let p = call(
            "eval",
            json!({"base":1,"edits":edit,"delta":true,"preview":true}),
            true,
        );
        assert_eq!(p["rev"], 1);
        assert_eq!(p["cost"]["reused"], 5);
        assert_eq!(p["cost"]["searches"], 4);
        assert_eq!(p["delta"]["parts"], json!(["R1", "R2"]));
        let bad = call(
            "eval",
            json!({"base":1,"edits":[{"id":"R1","at_um":[14000,18000]},{"id":"R2","rot":1}]}),
            false,
        );
        assert_eq!(bad["location"], "edit 1");
        assert_eq!(bad["rev"], 1);
        assert!(bad["hint"].is_string());
        call(
            "eval",
            json!({"base":1,"edits":edit,"branch":"candidate"}),
            true,
        );
        assert_eq!(
            call("inspect", json!({"topic":"source"}), true)["code"],
            src
        );
        assert_eq!(
            call(
                "tx",
                json!({"base":1,"action":"compare","tag":"candidate"}),
                true
            )["delta"],
            p["delta"]
        );
        call(
            "tx",
            json!({"base":1,"action":"checkout","tag":"candidate"}),
            true,
        );
        assert_eq!(
            call("inspect", json!({"target":"R1"}), true)["center_um"],
            json!([14000, 18000])
        );
        assert_eq!(
            call("eval", json!({"base":1,"edits":edit}), false)["code"],
            "E_STALE"
        );
        call("export", json!({"base":2,"dir":"branch"}), true);
        call(
            "tx",
            json!({"base":2,"action":"rollback","tag":"base"}),
            true,
        );
        assert_eq!(
            call("inspect", json!({"topic":"source"}), true)["code"],
            src
        );
        let v = call(
            "eval",
            json!({"base":3,"edits":[{"id":"R1","value":"2k"}]}),
            true,
        );
        assert_eq!(v["cost"]["searches"], 0);
        assert_eq!(v["cost"]["reused"], 9);
        call(
            "tx",
            json!({"base":4,"action":"drop","tag":"candidate"}),
            true,
        );
        call(
            "tx",
            json!({"base":4,"action":"checkout","tag":"candidate"}),
            false,
        );
    }
    assert!(proc.wait().unwrap().success());
    cli(&t.0, &["verify", "branch"], false, true);
}
#[test]
fn class_width_readback_survives_forged_file_hash() {
    let t = Temp::new("films");
    let dir = &t.0;
    let src = r#"board wires = rect(20mm,14mm) | layers(2)
A = part("TP") | at(2mm,4mm)
Z = part("TP") | at(18mm,4mm)
C = part("TP") | at(2mm,8mm)
D = part("TP") | at(18mm,8mm)
net PWR = [A.1,Z.1]
net DATA = [C.1,D.1]
class P power width=0.4mm gap=0.3mm = PWR
hard length PWR max=17mm"#;
    fs::write(dir.join("w.board"), src).unwrap();
    cli(dir, &["export", "w.board", "--out", "out"], false, true);
    let file = dir.join("out/F_Cu.gbr");
    let m = dir.join("out/manifest.json");
    let text = fs::read_to_string(&file)
        .unwrap()
        .replace("C,0.400", "C,0.200");
    fs::write(&file, &text).unwrap();
    let mut manifest: Value = serde_json::from_str(&fs::read_to_string(&m).unwrap()).unwrap();
    manifest["sha256"]["F_Cu.gbr"] = json!(format!("{:x}", Sha256::digest(text.as_bytes())));
    fs::write(m, manifest.to_string()).unwrap();
    assert_eq!(
        cli(dir, &["verify", "out"], false, false)["code"],
        "E_WIDTH"
    );
}
