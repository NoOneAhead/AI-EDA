use serde_json::{Value, json};
use std::{
    io::Write,
    process::{Command, Stdio},
};

fn manufacture(source: &str, q: Value, ok: bool) -> Value {
    let mut p = Command::new(env!("CARGO_BIN_EXE_aieda"))
        .args(["manufacture", "-", &q.to_string()])
        .env(
            "AIEDA_LIBRARY",
            format!("{}/library", env!("CARGO_MANIFEST_DIR")),
        )
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    p.stdin
        .take()
        .unwrap()
        .write_all(source.as_bytes())
        .unwrap();
    let result = p.wait_with_output().unwrap();
    assert_eq!(
        result.status.success(),
        ok,
        "{}",
        String::from_utf8_lossy(&result.stdout)
    );
    serde_json::from_slice(&result.stdout).unwrap()
}
const SENSE: &str = include_str!("../examples/sense.board");
const B2: &str = include_str!("../examples/industrial.board");

#[test]
fn testpoint_nets_and_mixed_faces() {
    let r = manufacture(B2, json!({"finish":"ENIG"}), true);
    assert_eq!(r["dft"]["accessible"], 7);
    assert_eq!(r["dft"]["functional"], Value::Null);
    let r = manufacture(SENSE, json!({"op":"assembly","dnp":["C2"]}), true);
    assert!(
        r["parts"]
            .as_array()
            .unwrap()
            .iter()
            .any(|x| x["id"] == "C2" && x["face"] == 4 && x["dnp"] == true)
    );
    manufacture(
        SENSE,
        json!({"dnp":["C2"],"paste":{"C2.1":{"windows":2}}}),
        false,
    );
    manufacture(
        &SENSE.replace("\"no_flip\":[", "\"no_flip\":[\"R1\","),
        json!({}),
        false,
    );
    manufacture(
        &B2.replace("\"add\":[", "\"no_stub\":[\"VIN\"],\"add\":["),
        json!({}),
        false,
    );
}

#[test]
fn protected_board_and_conditional_profiles() {
    manufacture(SENSE, json!({"profile_sha256":"forged"}), false);
    manufacture(&SENSE.replace("\"PTH\"", "\"blind\""), json!({}), false);
    manufacture(SENSE, json!({"panel":{"method":"vcut"}}), false);
    let public = manufacture(SENSE, json!({"profile":"jlc","detail":true}), true);
    assert!(public["dfm"]["counts"]["unknown"].as_u64().unwrap() > 0);
    assert!(public["dfa"]["counts"]["unsupported"].as_u64().unwrap() > 0);
    assert_eq!(public["hardware_verified"], false);
}

#[test]
fn profile_margins_and_aperture_transaction() {
    let bad = json!({"mask_um":400,"detail":true});
    let r = manufacture(B2, bad.clone(), true);
    assert!(r["dfm"]["counts"]["error"].as_u64().unwrap() > 0);
    let mut q = bad.clone();
    q["op"] = json!("manufacturing_repair");
    let improved = manufacture(B2, q, true);
    assert_eq!(improved["repair"]["result"], "candidate");
    assert_eq!(r["issues"], manufacture(B2, bad, true)["issues"]);
    let r = manufacture(
        B2,
        json!({"op":"manufacturing_compare","compare":[{"profile":"economy"},{"profile":"conservative"}]}),
        true,
    );
    assert_eq!(r["candidates"][0]["admitted"], true);
    assert_eq!(r["candidates"][1]["admitted"], false);
}

#[test]
fn reject_bad_contours() {
    for spec in [
        json!([[0, 0], [100, 100], [300, 100]]),
        json!([[0, 0], [1, 1], [2, 2], [0, 0]]),
        json!([[0, 0], [100, 500], [100, 0], [0, 200], [0, 0]]),
    ] {
        let board = SENSE
            .lines()
            .map(|line| {
                if line.starts_with("manufacture ") {
                    format!("manufacture {}", json!({"outline":spec}))
                } else {
                    line.to_owned()
                }
            })
            .collect::<Vec<_>>()
            .join("\n");
        manufacture(&board, json!({}), false);
    }
}
