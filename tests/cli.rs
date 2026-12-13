use serde_json::{Value, json};
use std::{
    fs,
    io::{BufRead, BufReader, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::atomic::{AtomicU32, Ordering},
};

const MCU: &str = include_str!("../examples/mcu.board");
const FILTER: &str = include_str!("../examples/filter.board");
const FOUR: &str = include_str!("../examples/filter4.board");
const ANALOG: &str = include_str!("../examples/analog.board");
const QUAD: &str = include_str!("../examples/quad.board");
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
        let tools = rpc("tools/list", json!({}));
        let names = tools["tools"].as_array().unwrap();
        assert_eq!(names.len(), 6);
        for name in ["eval", "explore", "inspect", "tx", "export", "erc"] {
            assert!(names.iter().any(|t| t["name"] == name));
        }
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
        let trial = call(
            "explore",
            json!({"base":5,"code":ANALOG,"count":5,"via_cost_um":0}),
            true,
        );
        assert_eq!(trial["rev"], 5);
        assert_eq!(trial["best"], 4);
        assert_eq!(call("inspect", json!({}), true)["board"], "filter");
        assert_eq!(
            call("explore", json!({"base":3,"count":2}), false)["rev"],
            5
        );
        let chosen = call(
            "eval",
            json!({"base":5,"batch":trial["batch"],"variant":trial["best"]}),
            true,
        );
        assert_eq!(chosen["from_explore"], true);
        assert_eq!(
            call(
                "eval",
                json!({"base":6,"batch":trial["batch"],"variant":4}),
                false
            )["rev"],
            6
        );
        assert_eq!(chosen["length_um"], trial["candidates"][0]["length_um"]);
        let same = call("explore", json!({"base":6,"count":1}), true);
        assert_eq!(same["rev"], 6);
        assert_eq!(
            call(
                "eval",
                json!({"base":6,"batch":same["batch"],"variant":4}),
                false
            )["rev"],
            6
        );
        let replay = call("eval", json!({"base":6,"variant":0}), true);
        assert_eq!(replay["length_um"], same["candidates"][0]["length_um"]);
        assert_eq!(replay["reused_nets"], 0);
        assert_eq!(replay["from_explore"], true);
        let failed = call("eval", json!({"base":7,"variant":8}), false);
        assert_eq!(failed["rev"], 7);
        let constrained = call(
            "eval",
            json!({"base":7,"patch":{"R1":"part(\"R0805\", \"1k\") | auto(3.4mm,10mm,9.2mm,17mm)"}}),
            true,
        );
        assert_eq!(constrained["changed_routes"], json!(["A", "INPUT"]));
        assert_eq!(constrained["reused_nets"], 6);
        assert_eq!(constrained["parts_delta"], json!(["R1"]));
        let moved = call(
            "eval",
            json!({"base":8,"patch":{"R1":"part(\"R0805\", \"1k\") | at(7mm, 13mm)"}}),
            true,
        );
        assert_eq!(moved["reused_nets"], 0);
        assert_eq!(moved["changed_count"], 8);
        assert!(
            moved["parts_delta"]
                .as_array()
                .unwrap()
                .contains(&json!("U1"))
        );
        assert!(moved["pour"]["strokes"].as_u64().unwrap() > 0);
        let version = moved["rev"].as_u64().unwrap();
        let preview = call("erc", json!({"code":MCU,"base":version}), true);
        assert_eq!(preview["rev"], version);
        assert_eq!(preview["physical_checked"], false);
        assert_eq!(call("inspect", json!({"topic":"mcu"}), true)["code"], MCU);
        let board = call("eval", json!({"code":MCU,"base":version}), true);
        let rev = board["rev"].as_u64().unwrap();
        assert_eq!(call("erc", json!({}), true)["physical_checked"], true);
        let expanded = call("inspect", json!({"topic":"expanded"}), true);
        assert!(expanded["code"].as_str().unwrap().contains("M_U = device"));
        assert_eq!(
            run(&["eval", "-"], expanded["code"].as_str().unwrap(), true)["length_um"],
            board["length_um"]
        );
        let patch = json!({"base":rev,"patch":{"Core.C":"part(\"C0805\", \"1nF\") | auto()"}});
        assert_eq!(
            call("erc", patch.clone(), false)["issues"][0]["code"],
            "E_ERC_BYPASS"
        );
        assert_eq!(call("eval", patch, false)["rev"], rev);
        assert_eq!(
            call(
                "erc",
                json!({"base":rev,"patch":{"C":"part(\"C0805\", \"1nF\") | auto()"}}),
                false
            )["rev"],
            rev
        );
        assert_eq!(
            call("inspect", json!({"topic":"source"}), true)["code"],
            MCU
        );
        let update = call(
            "eval",
            json!({"base":rev,"patch":{"Pull.R":"part(\"R0805\", \"3.3k\") | auto(5mm, 4.6mm, 25mm, 9mm)"}}),
            true,
        );
        assert_eq!(update["reused_nets"], 7);
        for pin in ["K_R", "D_R"] {
            assert_eq!(
                call("inspect", json!({"target":pin}), true)["value"],
                "3.3k"
            );
        }
    }
    drop(stdin);
    assert!(proc.wait().unwrap().success());
}

#[test]
fn diagonal_length_direction_and_readback() {
    let code = "board diag = rect(14mm,14mm) | layers(2)
rules angles=45
A = part(\"TP\") | at(2mm,2mm)
B = part(\"TP\") | at(12mm,12mm)
net N = [A.1,B.1]";
    let out = run(&["eval", "-"], code, true);
    assert_eq!(out["length_um"], 14142);
    assert_eq!(out["diagonals"], 1);
    assert_eq!(
        run(&["eval", "-"], &code.replace("45", "90"), true)["length_um"],
        20000
    );
    rejects(&code.replace("45", "60"), "E_RULE");
    let files = Bundle::make(code, false);
    files.tamper(
        "F_Cu.gbr",
        "X12000000Y12000000D01",
        "X12000000Y11999000D01",
        "E_ANGLE",
    );
    files.tamper("source.board", "angles=45", "angles=90", "E_ANGLE");
}

#[test]
fn exact_footprint_centers_and_routed_entries() {
    let info = run(&["inspect", "-", "U1"], ANALOG, true);
    let pins = info["pins"].as_array().unwrap();
    assert_eq!(pins.len(), 8);
    assert_eq!(
        pins[0]["at_um"][1].as_i64().unwrap() - pins[1]["at_um"][1].as_i64().unwrap(),
        1270
    );
    for pin in pins {
        for i in 0..2 {
            let x = pin["entry_um"][i].as_i64().unwrap();
            assert_eq!(x % 200, 0);
            assert!(
                (x - pin["at_um"][i].as_i64().unwrap()).abs() * 2
                    <= pin["size_um"][i].as_i64().unwrap()
            );
        }
    }
    let c = run(&["inspect", "-", "C1"], ANALOG, true);
    assert!(c["limits"][0]["actual_um"].as_f64().unwrap() <= 4000.);
    rejects(&ANALOG.replace("dual(8", "dual(9"), "E_PATTERN");
    rejects(&ANALOG.replace("1.27mm", "0.7mm"), "E_GAP");
    rejects(&ANALOG.replace("1.27mm", "1.271mm"), "E_PATTERN");
    rejects(
        &ANALOG.replace("auto(7mm, 4mm, 23mm, 16mm)", "auto(7mm,4mm,8mm,5mm)"),
        "E_AUTO",
    );
    rejects(&ANALOG.replace("23mm, 16mm", "31mm,16mm"), "E_AREA");
    rejects(
        &ANALOG.replace("angles=45", "angles=45 grid=0.2mm"),
        "E_RULE",
    );
    rejects(
        &format!("{ANALOG}\nrequire distance(U1.1,J1.1) <= 1mm"),
        "E_AUTO",
    );
}

#[test]
fn families_rotate_and_exposed_pad_is_electrical() {
    for (kind, count) in [
        ("SOIC8", 8),
        ("SOT23", 3),
        ("SOT23_5", 5),
        ("SOT23_6", 6),
        ("QFP32", 32),
        ("QFN16", 17),
    ] {
        let nc = (2..=count)
            .map(|i| format!("U1.{i}"))
            .collect::<Vec<_>>()
            .join(",");
        let code = format!(
            "board ic = rect(24mm,24mm) | layers(2)
rules angles=45
U1 = part(\"{kind}\") | at(12mm,12mm) | rotate(90)
TP1 = part(\"TP\") | at(3mm,3mm)
net A = [U1.1,TP1.1]
nc = [{nc}]"
        );
        let info = run(&["inspect", "-", "U1"], &code, true);
        assert_eq!(info["pins"].as_array().unwrap().len(), count);
        assert_eq!(info["angle"], 90);
        if kind == "QFN16" {
            assert_eq!(info["pins"][16]["at_um"], json!([12000, 12000]));
            rejects(&code.replace(",U1.17", ""), "E_UNASSIGNED");
        }
        if kind == "SOIC8" {
            assert_eq!(info["pins"][0]["at_um"], json!([10095, 9300]));
            assert_eq!(info["pins"][0]["size_um"], json!([600, 1600]));
        }
        let files = Bundle::make(&code, true);
        assert!(
            files
                .file("placement.csv")
                .contains("U1,12.000,12.000,90,Top")
        );
        assert_eq!(files.file("F_Paste.gbr").matches("D03*").count(), count);
    }
}

#[test]
fn pour_drops_islands_and_rejects_wrong_layer() {
    let code = "board islands = rect(20mm,10mm) | layers(2)
P = part(\"TP\") | at(3mm,3mm)
Q = part(\"TP\") | at(3mm,7mm)
A = part(\"TP\") | at(10mm,1mm)
B = part(\"TP\") | at(10mm,9mm)
net GND = [P.1,Q.1]
net WALL = [A.1,B.1]
pour GND = top";
    let files = Bundle::make(code, false);
    let routes: Value = serde_json::from_str(&files.file("routes.json")).unwrap();
    let spans = routes["pour"]["strokes"].as_array().unwrap();
    assert!(spans.len() > 50);
    assert!(spans.iter().all(|v| v[2].as_i64().unwrap() <= 9600));
    files.tamper("F_Cu.gbr", "G04 AI-EDA pour*\n", "", "E_POUR");
    files.tamper("source.board", "pour GND", "pour WALL", "E_POUR");
    rejects(&code.replace("top", "bottom"), "E_POUR");
    rejects(&code.replace("pour GND", "pour UNKNOWN"), "E_POUR");
    rejects(&format!("{code}\npour GND = bottom"), "E_POUR");
}

#[test]
fn variants_rank_replay_and_deduplicate() {
    let r = run(&["explore", "-", "8"], ANALOG, true);
    assert_eq!(r["tried"], 8);
    assert_eq!(r["best"], 0);
    assert_eq!(r, run(&["explore", "-", "8"], ANALOG, true));
    let wire = run(&["explore", "-", "8", "0"], ANALOG, true);
    assert_eq!(wire["best"], 4);
    let chosen = run(&["eval", "-", "--variant", "4"], ANALOG, true);
    assert_eq!(chosen["length_um"], wire["candidates"][0]["length_um"]);
    assert_eq!(chosen["vias"], wire["candidates"][0]["vias"]);
    let same = run(&["explore", "-"], FOUR, true);
    assert_eq!(same["route_solves"], 2);
    assert_eq!(same["candidates"][0]["equivalent"], json!([1, 2, 3]));
    assert_eq!(
        run(&["explore", "-"], "invalid", true)["status"],
        "no_candidate"
    );
    run(&["explore", "-", "9"], ANALOG, false);
    run(&["eval", "-", "--variant", "8"], ANALOG, false);
    rejects(&format!("{ANALOG}\nvariant = 1\nvariant = 2"), "E_VARIANT");
}

#[test]
fn quad_exports_a_replayable_layout() {
    let b = Bundle::make(QUAD, true);
    assert_eq!(b.file("F_Paste.gbr").matches("D03*").count(), 40);
    assert!(b.file("B_Cu.gbr").contains("G04 AI-EDA pour*"));
    assert!(b.file("schematic.svg").contains(">32</text>"));
    assert_eq!(run(&["inspect", "-"], QUAD, true)["pads"], 72);
    let failed = run(&["eval", "-", "--variant", "0"], QUAD, false);
    assert!(failed["error"].as_str().unwrap().contains("E_ROUTE"));
}

#[test]
fn library_pin_numbers_and_package_dimensions() {
    let cat = run(&["catalog"], "", true);
    assert_eq!(cat["mpn"], "ATtiny412-SSN");
    assert_eq!(cat["supply_mv"], json!([1800, 5500]));
    let data = run(&["inspect", "-", "M_U"], MCU, true);
    let pins = data["pins"].as_array().unwrap();
    assert_eq!(pins.len(), 8);
    for (i, name) in ["VDD", "PA6", "PA7", "PA1", "PA2", "PA0", "PA3", "GND"]
        .iter()
        .enumerate()
    {
        assert_eq!(pins[i]["name"], *name);
        assert_eq!(pins[i]["id"], format!("M_U.{}", i + 1));
        assert_eq!(pins[i]["size_um"], json!([1550, 600]));
    }
    assert_eq!(
        pins[7]["at_um"][0].as_i64().unwrap() - pins[0]["at_um"][0].as_i64().unwrap(),
        5400
    );
    assert_eq!(
        pins[0]["at_um"][1].as_i64().unwrap() - pins[1]["at_um"][1].as_i64().unwrap(),
        1270
    );
    let named = run(&["inspect", "-", "M_U.PA1"], MCU, true);
    assert_eq!(named["role"], "open_drain");
    assert_eq!(named["pin"], "M_U.4");
    assert_eq!(named, run(&["inspect", "-", "M_U.4"], MCU, true));
    rejects(
        &MCU.replace("ATtiny412-SSN", "ATtiny412-UNKNOWN"),
        "E_DEVICE",
    );
    rejects(&MCU.replace("U.PA0", "U.PA9"), "E_PIN");
    rejects(&format!("{MCU}\npin M_U.VDD = output"), "E_ROLE");
    rejects(&format!("{MCU}\npin M_U.4 = input"), "E_ROLE");
}

#[test]
fn erc_runs_before_placement_and_avoids_false_assurance() {
    assert_eq!(run(&["erc", "-"], FILTER, true)["status"], "unmodeled");
    let unknown = MCU
        .replace("pin U.PA6 = output", "pin U.PA6 = io")
        .replace("pin J1.2 = input", "pin J1.2 = passive")
        .replace("pin U.PA7 = input", "");
    let r = run(&["erc", "-"], &unknown, true);
    assert_eq!(r["status"], "partial");
    assert_eq!(r["issues"][0]["code"], "W_GPIO_MODE");
    let invalid = MCU.replace("27mm, 15mm", "3mm, 15mm");
    let r = run(&["erc", "-"], &invalid, true);
    assert_eq!(r["status"], "pass");
    assert_eq!(r["physical_checked"], false);
    assert_eq!(r["pullups"], json!({"SDA":["D_R"],"SCL":["K_R"]}));
    assert_eq!(r["bypass"][0]["pins"], json!(["M_U.1", "M_C.1"]));
    rejects(&invalid, "E_OVERLAP");
    rejects(
        &invalid.replace("source(3.3V)", "source(6V)"),
        "E_ERC_VOLTAGE",
    );
    for v in ["1.8", "5.5"] {
        assert_eq!(
            run(
                &["erc", "-"],
                &MCU.replace("3.3V)", &format!("{v}V)")),
                true
            )["status"],
            "pass"
        );
    }
    for value in ["0.1uF", "100000pF"] {
        assert_eq!(
            run(&["erc", "-"], &MCU.replace("100nF", value), true)["status"],
            "pass"
        );
    }
}

#[test]
fn electrical_faults_are_actionable_and_block_solving() {
    for (src, code, net) in [
        (
            MCU.replace("source(3.3V)", "source(5.501V)"),
            "E_ERC_VOLTAGE",
            "VCC",
        ),
        (
            MCU.replace("source(3.3V)", "passive"),
            "E_ERC_UNPOWERED",
            "VCC",
        ),
        (
            MCU.replace("pin J1.4 = ground", "pin J1.4 = source(3.3V)"),
            "E_ERC_POWER",
            "GND",
        ),
        (
            MCU.replace("pin J1.2 = input", "pin J1.2 = output"),
            "E_ERC_DRIVER",
            "TXD",
        ),
        (
            MCU.replace("pin J1.3 = output", "pin J1.3 = passive"),
            "E_ERC_FLOAT",
            "RXD",
        ),
        (
            MCU.replace("use D = Pull(VCC, SDA)", "use D = Pull(GND, SDA)"),
            "E_ERC_PULLUP",
            "SDA",
        ),
        (MCU.replace("4.7k", "0R"), "E_ERC_PULLUP", "SCL"),
        (MCU.replace("100nF", "1nF"), "E_ERC_BYPASS", "VCC"),
        (
            format!("{MCU}\npin J3.1 = source(3.3V)"),
            "E_ERC_POWER",
            "VCC",
        ),
        (format!("{MCU}\npin M_U.PA3 = input"), "E_ERC_NC", "NC"),
        (
            format!(
                "{}\nP = part(\"TP\") | at(3mm,4mm)\npin P.1 = source(5V)\nnet EXTRA = [P.1]",
                MCU.replace("use D = Pull(VCC, SDA)", "use D = Pull(EXTRA, SDA)")
            ),
            "E_ERC_LEVEL",
            "SDA",
        ),
    ] {
        let r = run(&["erc", "-"], &src, false);
        assert_eq!(r["status"], "fail", "{code} {r}");
        assert!(
            r["issues"]
                .as_array()
                .unwrap()
                .iter()
                .any(|v| v["code"] == code
                    && v["net"] == net
                    && !v["pins"].as_array().unwrap().is_empty()),
            "{r}"
        );
        rejects(&src, "E_ERC");
    }
    let faulty = MCU.replace("100nF", "1nF");
    assert_eq!(run(&["explore", "-"], &faulty, true)["route_solves"], 0);
    let out = Path::new(env!("CARGO_MANIFEST_DIR")).join("target/it/invalid-erc-must-not-export");
    run(
        &["export", "-", "--out", out.to_str().unwrap()],
        &faulty,
        false,
    );
    assert!(!out.exists());
}

#[test]
fn module_scope_and_pin_binding() {
    let src = r#"board pair = rect(26mm,18mm) | layers(2)
module Divider(A,B)
R1 = part("R0805","10k") | auto()
R2 = part("R0805","5.1k") | near(R1.2,max=5mm)
net A = [R1.1]
net MID = [R1.2,R2.1]
net B = [R2.2]
end
J = part("HDR2") | at(2mm,10mm)
net P = [J.1]
net G = [J.2]
use L = Divider(P,G)
use R = Divider(P,G)"#;
    let r = run(&["inspect", "-"], src, true);
    assert_eq!(r["nets"], json!(["G", "L_MID", "P", "R_MID"]));
    assert_eq!(
        run(&["inspect", "-", "R_MID"], src, true)["pins"],
        json!(["R_R1.2", "R_R2.1"])
    );
    rejects(&src.replace("use R", "use L"), "E_MODULE");
    rejects(&src.replace("Divider(P,G)", "Divider(P)"), "E_MODULE");
    rejects(&src.replace("R2.1", "X.1"), "E_MODULE");
    rejects(
        &src.replace("module Divider(A,B)", "module Divider(A,A)"),
        "E_MODULE",
    );
    rejects(
        &src.replace("use R = Divider(P,G)", "use R = Divider(L_MID,G)"),
        "E_MODULE",
    );
    rejects(
        &src.replace("R1 = part", "use C = Divider(A,B)\nR1 = part"),
        "E_MODULE",
    );
    rejects(
        &MCU.replace("net V = [U.VDD", "net V = [U.1, U.VDD"),
        "E_DUP_PIN",
    );
}

#[test]
fn bypass_constraint_survives_export_and_tamper() {
    let b = Bundle::make(MCU, true);
    let report: Value = serde_json::from_str(&b.file("erc.json")).unwrap();
    assert_eq!(report["status"], "pass");
    assert_eq!(report["physical_checked"], true);
    assert_eq!(report["bypass"][0]["trace_um"], 2180);
    assert_eq!(report["bypass"][0]["center_um"], 2264);
    assert!(b.file("schematic.svg").contains("1 VDD"));
    assert!(b.file("bom.csv").contains("M_U,SOIC8_SN,ATtiny412-SSN,1"));
    b.tamper("erc.json", "2180", "2190", "E_ERC_REPORT");
    b.tamper("source.board", "100nF", "47nF", "E_ERC_BYPASS");
    // Still connected with valid widths, but this extra detour violates the 4 mm path budget.
    b.tamper("F_Cu.gbr","X11600000Y13000000D01*",
        "X10200000Y14600000D01*\nX10200000Y14600000D02*\nX11600000Y14600000D01*\nX11600000Y14600000D02*\nX11600000Y13000000D01*","E_BYPASS_ROUTE");
    let far = MCU.replace("100nF\") | auto()", "100nF\") | at(5mm,19mm)");
    rejects(&far, "E_AUTO");
    rejects(
        &far.replace("auto(9mm, 7mm, 21mm, 17mm)", "at(12.8mm,9.6mm)"),
        "E_DISTANCE",
    );
    let report = run(
        &["erc", "-"],
        &MCU.replace("U.VDD, C.1", "U.VDD, C.2")
            .replace("U.GND, C.2", "U.GND, C.1"),
        true,
    );
    assert_eq!(report["bypass"][0]["pins"], json!(["M_U.1", "M_C.2"]));
}
