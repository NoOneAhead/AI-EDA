use serde_json::{Value, json};
use std::{
    fs,
    io::{BufRead, BufReader, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::atomic::{AtomicU32, Ordering},
};

const FILTER: &str = include_str!("../examples/filter.board");
const FOUR: &str = include_str!("../examples/filter4.board");
const CROSS: &str = include_str!("../examples/crossing.board");
const EXE: &str = env!("CARGO_BIN_EXE_aieda");

fn run(args: &[&str], source: &str, ok: bool) -> Value {
    let mut child = Command::new(EXE)
        .args(args)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    if !source.is_empty() {
        child
            .stdin
            .take()
            .unwrap()
            .write_all(source.as_bytes())
            .unwrap()
    }
    let out = child.wait_with_output().unwrap();
    let result: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(out.status.success(), ok, "{result}");
    result
}
fn rejects(s: &str, kind: &str) {
    let result = run(&["eval", "-"], s, false);
    assert!(result["error"].as_str().unwrap().contains(kind), "{result}");
}

#[test]
fn complete_and_query() {
    let r = run(&["eval", "-"], FILTER, true);
    assert_eq!(r["parts"], 8);
    assert_eq!(r["nets"], 5);
    assert_eq!(r["release"], false);
    let r = run(&["inspect", "-", "C1"], FILTER, true);
    assert!(r["limits"][0]["actual_um"].as_f64().unwrap() <= 3000.);
    let r = run(&["inspect", "-", "OUT1"], FILTER, true);
    assert_eq!(r["pins"], json!(["R1.2", "TP1.1", "C1.1", "J2.1"]));
}

#[test]
fn explicit_nc_and_terminal_integrity() {
    rejects(&FILTER.replace("J2.4]", "J2.3]"), "E_DUP_PIN");
    rejects(&FILTER.replace("J2.4]", "J2.9]"), "E_PIN");
    rejects(&FILTER.replace(", J2.4]", "]"), "E_UNASSIGNED");
    rejects(&FILTER.replace("net IN1", "net C1"), "E_NAME");
    rejects(&FILTER.replace("R0805", "QFN48"), "E_LIBRARY");
}

#[test]
fn dimensions_and_placement_fail_closed() {
    rejects(&FILTER.replace("40mm", "40"), "E_UNIT");
    rejects(&FILTER.replace("12mm, 18mm", "12.0001mm, 18mm"), "E_UNIT");
    rejects(&FILTER.replace("12mm, 18mm", "12.1mm, 18mm"), "E_GRID");
    rejects(&FILTER.replace("12mm, 18mm", "12mm, 16mm"), "E_OVERLAP");
    rejects(&FILTER.replace("12mm, 18mm", "0mm, 18mm"), "E_EDGE");
    rejects(&FILTER.replace("max=3mm", "max=0.1mm"), "E_NEAR");
    rejects(
        &format!("{FILTER}\nrequire distance(TP1.1,J2.1) <= 11.999mm"),
        "E_DISTANCE",
    );
    run(
        &["eval", "-"],
        &format!("{FILTER}\nrequire distance(TP1.1,J2.1) <= 12mm"),
        true,
    );
}

#[test]
fn vias_can_be_required() {
    let r = run(&["eval", "-"], CROSS, true);
    assert_eq!(r["vias"], 2);
    rejects(&CROSS.replace("vias=on", "vias=off"), "E_ROUTE");
}

struct Bundle(PathBuf);
impl Bundle {
    fn make(src: &str, views: bool) -> Self {
        static NEXT: AtomicU32 = AtomicU32::new(0);
        let dir = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/it")
            .join(format!(
                "case-{}-{}-{}",
                std::process::id(),
                NEXT.fetch_add(1, Ordering::Relaxed),
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .unwrap()
                    .as_nanos()
            ));
        let mut args = vec!["export", "-", "--out", dir.to_str().unwrap()];
        if views {
            args.push("--views")
        }
        let r = run(&args, src, true);
        assert_eq!(r["readback"], "pass");
        Self(dir)
    }
    fn file(&self, name: &str) -> String {
        fs::read_to_string(self.0.join(name)).unwrap()
    }
    fn tamper(&self, name: &str, from: &str, to: &str, kind: &str) {
        let data = self.file(name);
        assert!(data.contains(from), "{name}: {from}");
        fs::write(self.0.join(name), data.replacen(from, to, 1)).unwrap();
        let r = run(&["verify", self.0.to_str().unwrap()], "", false);
        assert!(r["error"].as_str().unwrap().contains(kind), "{r}");
        fs::write(self.0.join(name), data).unwrap();
    }
}
impl Drop for Bundle {
    fn drop(&mut self) {
        for e in fs::read_dir(&self.0).unwrap() {
            let e = e.unwrap();
            if e.file_type().unwrap().is_file() {
                let _ = fs::remove_file(e.path());
            }
        }
        let _ = fs::remove_dir(&self.0);
    }
}

#[test]
fn cam_damage_is_rejected() {
    let b = Bundle::make(FILTER, false);
    b.tamper("PTH.drl", "X3.000Y18.000\n", "", "E_HOLE");
    b.tamper(
        "F_Cu.gbr",
        "X11000000Y18000000D01*",
        "X8000000Y18000000D01*",
        "E_OPEN",
    );
    b.tamper(
        "F_Cu.gbr",
        "X11000000Y18000000D01*",
        "X13000000Y18000000D01*",
        "E_SHORT",
    );
    b.tamper("F_Cu.gbr", "C,0.200", "C,0.202", "E_WIDTH");
    b.tamper(
        "Edge_Cuts.gbr",
        "X40000000Y0D01",
        "X39000000Y0D01",
        "E_PROFILE",
    );
    b.tamper("F_Paste.gbr", "1.200X1.400", "1.600X1.400", "E_FILM");
    b.tamper("bom.csv", "100nF", "100uF", "E_DIGEST");
    b.tamper("B_Mask.gbr", "M02*", "", "E_GERBER");
    let r = run(
        &["export", "-", "--out", b.0.to_str().unwrap()],
        FOUR,
        false,
    );
    assert!(r["error"].as_str().unwrap().starts_with("E_EXISTS"));
    run(&["verify", b.0.to_str().unwrap()], "", true);
}

#[test]
fn reproducible_artifacts_and_optional_views() {
    let a = Bundle::make(FOUR, false);
    let b = Bundle::make(FOUR, false);
    assert_eq!(a.file("manifest.json"), b.file("manifest.json"));
    assert!(!b.0.join("board.svg").exists());
    let c = Bundle::make(FOUR, true);
    assert_eq!(a.file("F_Cu.gbr"), c.file("F_Cu.gbr"));
    assert!(c.file("board.svg").contains("<svg"));
    assert!(c.file("schematic.svg").contains("OUT4"));
}

#[test]
fn bottom_layer_readback() {
    let b = Bundle::make(CROSS, false);
    assert!(b.file("B_Cu.gbr").contains("D01*"));
    b.tamper("PTH.drl", "C0.300", "C0.320", "E_HOLE");
}

#[test]
fn session_is_atomic_and_reuses_routes() {
    let mut proc = Command::new(EXE)
        .arg("mcp")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut stdin = proc.stdin.take().unwrap();
    let mut out = BufReader::new(proc.stdout.take().unwrap());
    {
        let mut rpc = |method: &str, params: Value| {
            writeln!(
                stdin,
                "{}",
                json!({"jsonrpc":"2.0","id":1,"method":method,"params":params})
            )
            .unwrap();
            let mut line = String::new();
            out.read_line(&mut line).unwrap();
            let val: Value = serde_json::from_str(&line).unwrap();
            val["result"].clone()
        };
        assert_eq!(
            rpc("initialize", json!({"protocolVersion":"2025-06-18"}))["protocolVersion"],
            "2025-06-18"
        );
        assert_eq!(
            rpc("tools/list", json!({}))["tools"]
                .as_array()
                .unwrap()
                .len(),
            4
        );
        let mut call = |name: &str, args: Value, ok: bool| -> Value {
            let result = rpc("tools/call", json!({"name":name,"arguments":args}));
            assert_eq!(result["isError"], !ok, "{result}");
            serde_json::from_str(result["content"][0]["text"].as_str().unwrap()).unwrap()
        };
        assert_eq!(call("eval", json!({"code":FILTER}), true)["rev"], 1);
        call(
            "tx",
            json!({"base":1,"action":"checkpoint","tag":"start"}),
            true,
        );
        assert_eq!(
            call("eval", json!({"base":1,"code":FOUR}), true)["reused_nets"],
            4
        );
        let edit = call(
            "eval",
            json!({"base":2,"patch":{"R1":"part(\"R0805\", \"1k\") | at(14mm, 18mm)"}}),
            true,
        );
        assert_eq!(edit["reused_nets"], 7);
        assert_eq!(edit["changed_routes"], json!(["IN1", "OUT1"]));
        let failed = call(
            "eval",
            json!({"base":3,"patch":{"R1":"part(\"R0805\", \"1k\") | at(12mm, 16mm)"}}),
            false,
        );
        assert_eq!(failed["rev"], 3);
        call("eval", json!({"base":1,"code":FILTER}), false);
        assert_eq!(
            call("inspect", json!({"target":"R1"}), true)["pins"][0]["at_um"],
            json!([13000, 18000])
        );
        call("export", json!({"dir":"../bad","base":3}), false);
        call("tx", json!({"action":"undo","base":3}), true);
        assert_eq!(
            call("inspect", json!({"target":"R1"}), true)["pins"][0]["at_um"],
            json!([11000, 18000])
        );
        call(
            "tx",
            json!({"action":"rollback","tag":"start","base":4}),
            true,
        );
        assert_eq!(
            call("inspect", json!({"topic":"source"}), true)["code"],
            FILTER
        );
    }
    drop(stdin);
    assert!(proc.wait().unwrap().success());
}
