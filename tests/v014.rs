//! Exercise three-dimensional design decisions through independent CLI processes.
use serde_json::{Value, json};
use std::{
    io::Write,
    process::{Command, Stdio},
};
fn run(q: Value, ok: bool) -> Value {
    let mut p = Command::new(env!("CARGO_BIN_EXE_aieda"))
        .args(["assembly", "-"])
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
    let reply = p.wait_with_output().unwrap();
    assert_eq!(reply.status.success(), ok, "{reply:?}");
    serde_json::from_slice(&reply.stdout).unwrap()
}

fn body(x: i64) -> Value {
    json!({"shape":{"kind":"box","size":[2,2,2]},"at":[x,0,0]})
}
fn check(d: &Value, ok: bool) -> Value {
    run(json!({"op":"check","view":"full","design":d}), ok)
}
fn example(name: &str) -> Value {
    serde_json::from_str(
        &std::fs::read_to_string(format!("examples/assembly/{name}.json")).unwrap(),
    )
    .unwrap()
}
#[test]
fn contact_tolerance_and_fit() {
    let mut d = json!({"objects":{"a":body(0),"b":body(2)}});
    assert_eq!(check(&d, true)["status"], "pass");
    d["relations"] = json!({"wall":{"a":"a","b":"b","policy":"forbid"}});
    assert_eq!(check(&d, false)["first"]["relation"], "wall");
    d["relations"]["wall"]["policy"] = json!("mate");
    assert_eq!(check(&d, true)["status"], "pass");
    d["objects"]["a"] = body(-1);
    assert_eq!(check(&d, false)["first"]["cause"], "mate_separation");
    d["relations"] = json!({});
    d["objects"]["a"]["tolerance"] = json!(2);
    assert_eq!(check(&d, true)["status"], "unknown");
}
#[test]
fn swept_obstacle_endpoints_clear() {
    let d = json!({"objects":{"tool":body(-50),"foil":{"shape":{"kind":"box","size":[0.002,6,6]}}},"motions":{"remove":{"object":"tool","from":[0,0,0],"to":[100,0,0]}}});
    let r = check(&d, false);
    let issue = &r["first"];
    assert_eq!(issue["b"], "foil");
    assert!((issue["travel_um"].as_f64().unwrap() - 48.999).abs() < 0.0002);
    assert!(issue["remaining_um"].as_f64().unwrap() > 51.);
    let r = run(
        json!({"op":"motion","design":d,"motion":{"object":"tool","rotation":180}}),
        true,
    );
    assert_eq!(r["status"], "unsupported")
}
#[test]
fn ordered_installation() {
    let mut d = json!({"objects":{"a":body(0),"b":body(12)},"motions":{"place":{"object":"a","from":[30,0,0],"to":[0,0,0],"install":true},"close":{"object":"b","from":[0,0,10],"to":[0,0,0],"install":true,"after":["place"]}},"sequence":["close","place"]});
    let r = check(&d, false);
    assert_eq!(r["motions"]["close"]["cause"], "order");
    d["sequence"] = json!(["place", "close"]);
    assert_eq!(check(&d, true)["status"], "pass")
}
#[test]
fn frames_and_slots() {
    let d = json!({"objects":{"plate":{"shape":{"kind":"extrude","height":2,"rings":[[[0,0],[10,0],[10,8],[0,8]],[[3,1],[6,1],[6,7],[3,7]]]}}}});
    for (x, inside) in [(0, true), (2, true), (5, false), (7, true), (11, false)] {
        let v = run(
            json!({"op":"contains","design":d,"id":"plate","point":[x,4,0]}),
            true,
        );
        assert_eq!(v["inside_or_on"], inside);
    }
    let r = run(
        json!({"op":"section","design":d,"normal":[0,0,1],"offset_um":0}),
        true,
    );
    assert_eq!(r["total"], 16);
    let r = run(
        json!({"op":"transform","point":[2,3,4],"frames":[{"mirror":"xz","rotation":90,"at":[0,0,-1600]}]}),
        true,
    );
    assert_eq!(r["point"], json!([-3., -2., -1604.]));
    assert_eq!(r["frame"]["handedness"], 1.)
}
#[test]
fn bad_input() {
    for d in [
        json!({"objects":{"a":body(0)},"unit":"mm"}),
        json!({"objects":{"a":{"parent":"b"},"b":{"parent":"a"}}}),
        json!({"objects":{"a":{"shape":{"kind":"mesh","vertices":[]}}}}),
        json!({"objects":{"a":body(0)},"clearance":-2}),
        json!({"objects":{"a":{"shape":{"kind":"sphere","unit":"m","radius":1}}}}),
    ] {
        let v = run(json!({"op":"check","design":d}), false);
        assert!(v.to_string().contains("E_3D"), "{v}")
    }
}
#[test]
fn fixed_objects_and_cold_eco() {
    let mut q = example("repair");
    q.as_object_mut().unwrap().remove("out");
    let r = run(q.clone(), true);
    assert_eq!(r["accepted"], true);
    assert_eq!(r["cold_match"], true);
    assert_eq!(r["metrics"]["cost_delta"], 1.);
    q["variables"][0]["path"] = json!("/objects/jack/at");
    q["allow"] = json!(["/objects"]);
    let r = run(q.clone(), true);
    assert_eq!(r["accepted"], false);
    q["revision"] = json!("stale");
    run(q, false);
}
#[test]
fn three_way() {
    let q = example("merge");
    let r = run(q, false);
    assert_eq!(r["branches"][0]["status"], "pass");
    assert_eq!(r["branches"][1]["status"], "pass");
    assert_eq!(r["accepted"], false);
    assert_eq!(r["first"]["depth_lower_um"], 450.);
}
#[test]
fn bga_model() {
    let d = run(example("bga"), true);
    let r = check(&d, true);
    assert_eq!(r["shared_models"], 2);
    assert_eq!(r["instances"], 17);
    assert_eq!(d["objects"]["U1/ball/0-0"]["pin"], "A1");
}
#[test]
fn cam_variant_and_bottom() {
    let r = run(json!({"op":"source","design":example("sense-dnp")}), true);
    assert_eq!(r["pcb"]["summary"]["dnp"], json!(["C2"]));
    let b = run(
        json!({"op":"object","design":example("sense"),"id":"part/D1"}),
        true,
    );
    assert_eq!(b["frame"]["axes"][2], json!([0., 0., -1.]));
    assert_eq!(b["frame"]["handedness"], 1.);
    let r = run(
        json!({"op":"objects","design":example("sense-dnp"),"role":"pin","target":"C2"}),
        true,
    );
    assert_eq!(r["total"], 0);
}
#[test]
fn conditional_real_fixture() {
    let d = example("edge");
    let r = check(&d, true);
    assert_eq!(r["pcb"]["placed"], 16);
    assert_eq!(r["counts"]["unknown"], 2);
    assert_eq!(r["counts"]["motions"], 21);
    let r = run(json!({"op":"probe","design":d,"net":"GND"}), true);
    assert_eq!(r["items"][0]["target"]["pin"], "TPM2.1");
}
