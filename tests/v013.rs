//! Review the published protocol through independent CLI processes.
use serde_json::{Value, json};
use std::{
    io::Write,
    process::{Command, Stdio},
};
fn run(q: Value, ok: bool) -> Value {
    let mut p = Command::new(env!("CARGO_BIN_EXE_aieda"))
        .args(["review", "-"])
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
const FILTER: &str = include_str!("../examples/filter.board");
const EDGE: &str = "output/v0.12.0/jobs/edge-25";
#[test]
fn archive_and_identity() {
    let q = json!({"base":{"source":FILTER},"candidate":{"source":FILTER.replace("IN2","EXT").replace("J2","Z9")},"view":"full"});
    let d = run(q, true);
    assert_eq!(d["equivalence"]["semantic"], "equivalent");
    assert_eq!(d["match"]["pairs"]["part/Z9"], "part/J2");
    assert_eq!(d["equivalence"]["behavior"], "unknown");
    let migration = d["match"]["identities"].clone();
    let migrated = run(
        json!({"base":{"source":FILTER.replace("IN2","EXT").replace("J2","Z9"),"identities":migration},"op":"snapshot"}),
        true,
    );
    assert_eq!(migrated["identities"]["part/Z9"], migration["part/Z9"]);
    let snapshot = run(json!({"op":"snapshot","base":EDGE}), true);
    assert_eq!(snapshot["provenance"]["engine"], "0.12.0");
}
#[test]
fn truth_table() {
    let q = json!({"base":{"source":FILTER},"candidate":{"source":FILTER.replace("1k","4k")},"view":"full"});
    let d = run(q, true);
    assert_eq!(d["equivalence"]["topology"], "equivalent");
    assert_eq!(d["equivalence"]["parameters"], "different");
    assert_eq!(d["equivalence"]["bom"], "different");
    assert_eq!(d["equivalence"]["geometry"], "unknown");
    let q = json!({"op":"review","base":{"data":{"temperature":[-20,70],"hard":true}},"candidate":{"data":{"temperature":[0,40],"hard":false}}});
    assert_eq!(run(q, true)["blocking"], 2);
}
#[test]
fn path_and_polarity() {
    let r = |s: Value| json!({"routes":{"routes":{"OUT":{"segments":s,"width_um":180}}}});
    let mut q = json!({"base":r(json!([[0,0,400,400,1]])),"candidate":r(json!([[400,400,100,100,1],[0,0,100,100,1]])),"view":"full"});
    assert_eq!(run(q.clone(), true)["summary"]["changed"], 0);
    q["candidate"] = r(json!([[0, 400, 400, 0, 1]]));
    let d = run(q, true);
    assert_eq!(d["changes"][0]["path"]["retained_um"], 0.0);
    assert_eq!(d["changes"][0]["kind"][0], "rerouted");
}
#[test]
fn guard_no_commit() {
    let a = json!({"patch":[{"path":"/input/goals/0/min","set":0}]});
    let q = json!({"op":"merge","base":EDGE,"a":a,"b":{"patch":[] }});
    let v = run(q, true);
    assert_eq!(v["status"], "conflict");
    assert_eq!(v["accepted"], false);
    let mut eco = json!({"op":"eco","base":EDGE,"eco":{"id":"eco1","goal":"edge","reason":"clearance","base":v["base"],"allow":["/board/part~1C1"],"edits":[{"path":"/board/rules/edge","set":"0.550mm"}]}});
    run(eco.clone(), false);
    eco["eco"]["allow"] = json!(["/board/rules"]);
    assert_eq!(run(eco.clone(), true)["status"], "needs_revalidation");
    eco["eco"]["base"] = json!("stale");
    run(eco, false);
}
#[test]
fn merged_gates_are_intersections() {
    let row = |v: i32| json!({"patch":[{"path":"/input/goals/0/min","set":v}]});
    let mut q = json!({"base":EDGE,"op":"merge","a":row(50),"b":row(100),"view":"full"});
    assert_eq!(run(q.clone(), true)["status"], "conflict");
    q["op"] = json!("resolve");
    let p = run(q, true);
    assert_eq!(p["candidate"]["input"]["goals"][0]["min"], 100);
    assert_eq!(p["accepted"], false)
}
#[test]
fn no_implicit_proofs() {
    run(
        json!({"base":{"git":"-p","path":"examples/mcu.board"},"op":"snapshot"}),
        false,
    );
    run(
        json!({"op":"snapshot","base":{"source":FILTER,"revision":"0"}}),
        false,
    );
    run(
        json!({"op":"snapshot","base":{"source":FILTER,"identities":{"part/J1":"id","part/J2":"id"}}}),
        false,
    );
    let q =
        json!({"base":{"data":{"budget":9}},"candidate":{"data":{"budget":9}},"op":"equivalence"});
    let result = run(q, true);
    assert_eq!(result["topology"], "unknown");
    assert_eq!(result["behavior"], "unknown");
}
#[test]
fn actual_copper_change() {
    let v = run(
        json!({"op":"review","base":"output/v0.12.0/cam/edge-25","candidate":"output/v0.12.0/cam/edge-100","view":"full","step_um":10}),
        true,
    );
    let films = &v["geometry"]["files"];
    assert_eq!(films["F_Cu.gbr"]["same_geometry_set"], true);
    let lower = &films["B_Cu.gbr"];
    assert_eq!(lower["nets"], json!(["GND"]));
    assert!(
        lower["area"]["xor_mm2"].as_f64().unwrap()
            > lower["area"]["abs_error_bound_mm2"].as_f64().unwrap()
    );
    assert_eq!(v["equivalence"]["topology"], "equivalent");
    assert_eq!(v["equivalence"]["manufacturing_image"], "different");
    assert_eq!(v["summary"]["same_schematic_inputs"], true);
}

#[test]
fn cursor_is_bound_to_both_revisions_and_view() {
    let mut q = json!({"base":{"source":FILTER},"candidate":{"source":FILTER.replace("1k","4k")}});
    let first = run(q.clone(), true);
    q["since"] = first["cursor"].clone();
    assert_eq!(run(q.clone(), true)["changed"], false);
    q["base"] = json!({"source":FILTER.replace("1k","2k")});
    let rebased = run(q.clone(), true);
    assert_ne!(rebased["cursor"], first["cursor"]);
    assert!(rebased["changed"].as_u64().unwrap() > 0);
    q["since"] = rebased["cursor"].clone();
    q["view"] = json!("changes");
    assert!(run(q, true)["items"].is_array());
    let mut snapshot = json!({"op":"snapshot","base":{"source":FILTER}});
    let index = run(snapshot.clone(), true);
    snapshot["base"]["identities"] = json!({"part/J1":index["identities"]["part/J2"]});
    run(snapshot, false);
}

#[test]
fn environment_change_invalidates_assumptions_without_rewriting_history() {
    let dir = std::env::temp_dir().join(format!(
        "aieda-review-condition-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    let mut q = json!({"op":"record","dir":dir,"base":{"source":FILTER},"candidate":{"source":FILTER},"revision":0,"conditions":{"temp_c":25},"assumption":{"conditions":{"temp_c":25},"reason":"bench only"}});
    run(q.clone(), true);
    q.as_object_mut().unwrap().remove("assumption");
    q["revision"] = json!(1);
    q["conditions"]["temp_c"] = json!(80);
    run(q, true);
    let read = |at| {
        run(
            json!({"op":"review_status","dir":dir,"view":"full","at":at}),
            true,
        )
    };
    assert_eq!(read(1)["assumptions"][0]["valid"], true);
    assert_eq!(read(2)["assumptions"][0]["valid"], false);
    for name in ["00000001.review", "00000002.review"] {
        std::fs::remove_file(dir.join(name)).unwrap();
    }
    std::fs::remove_dir(dir).unwrap();
}

#[test]
fn placement_policy_preserves_sealed_revisions() {
    let mut conflict: Value =
        serde_json::from_str(include_str!("../examples/review/edge-conflict.json")).unwrap();
    let sealed = run(json!({"op":"snapshot","base":EDGE}), true);
    assert_eq!(sealed["revision"], conflict["revision"]);
    assert_eq!(run(conflict.clone(), true)["status"], "conflict");
    conflict["revision"] = json!("stale");
    assert_eq!(run(conflict, false)["code"], "E_REVIEW");
    let rules = |code: &str| {
        run(
            json!({"op":"snapshot","base":{"source":code},"view":"objects"}),
            true,
        )["rule/routing"]
            .clone()
    };
    let old = rules(FILTER);
    let new = rules(&FILTER.replacen("rules ", "rules placement=escape ", 1));
    assert!(old.get("placement").is_none());
    assert_eq!(new["placement"], "escape");
    assert_eq!(old["configuration"], new["configuration"]);
}
