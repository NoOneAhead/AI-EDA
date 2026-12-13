//! Use a new OS process for every call, including rollbacks and cold verification.
use serde_json::{Value, json};
use std::{
    fs,
    path::PathBuf,
    process::Command,
    sync::atomic::{AtomicUsize, Ordering},
};
static NEXT: AtomicUsize = AtomicUsize::new(0);
struct Project(PathBuf);
impl Drop for Project {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}
impl Project {
    fn new() -> Self {
        let dir = std::env::temp_dir().join(format!(
            "aieda-job-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&dir).unwrap();
        Self(dir)
    }
    fn call(&self, q: Value, ok: bool) -> Value {
        let input = self.0.join("query.json");
        fs::write(&input, q.to_string()).unwrap();
        let result = Command::new(env!("CARGO_BIN_EXE_aieda"))
            .arg("design_job")
            .arg(self.0.join("job"))
            .arg(input)
            .env(
                "AIEDA_LIBRARY",
                format!("{}/library", env!("CARGO_MANIFEST_DIR")),
            )
            .output()
            .unwrap();
        assert_eq!(
            result.status.success(),
            ok,
            "{} {}",
            String::from_utf8_lossy(&result.stdout),
            String::from_utf8_lossy(&result.stderr)
        );
        serde_json::from_slice(&result.stdout).unwrap()
    }
    fn run(&self, q: Value) -> Value {
        self.call(q, true)
    }
}
const BOARD: &str = include_str!("../examples/mcu.board");
const SIGNAL: &str = include_str!("../examples/sense.board");

#[test]
fn immutable_budget_resume_and_branch() {
    let p = Project::new();
    let q=p.run(json!({"op":"create","run":true,"input":{"source":BOARD,"budget":{"pcb":0},"freeze":{"parts":["J1","J2","J3"]}}}));
    assert_eq!(q["status"], "budget_exhausted");
    assert_eq!(q["pending"], 1);
    assert!(q.get("candidate").is_none());
    p.call(json!({"op":"run","base":0}), false);
    let s = p.run(json!({"op":"resume","extend":{"pcb":20},"steps":1}));
    assert_eq!(s["status"], "paused");
    assert_eq!(s["metrics"]["dfa"], 2);
    let start = s["best_observed"].clone();
    assert!(
        !p.run(json!({"op":"plan"}))["actions"]
            .as_array()
            .unwrap()
            .is_empty()
    );
    p.run(json!({"op":"pause"}));
    let r = p.run(json!({"op":"repair","first":true}));
    assert!(r["candidate"].is_string(), "{r}");
    assert!(r.to_string().len() <= 2048);
    assert_eq!(r["metrics"]["dfa"], 0);
    let delta = p.run(json!({"since":start}));
    assert_eq!(delta["change"]["delta"]["dfa"], -2.0);
    assert_eq!(p.run(json!({"op":"verify"}))["match"], true);
    assert_eq!(
        p.run(json!({"op":"compare","a":start,"b":r["candidate"]})),
        delta["change"]
    );
    let old = p.run(json!({"view":"spec","state":start}));
    assert_eq!(old["source"], BOARD);
    assert!(p.run(json!({"view":"experience"}))["move"].is_object());
    p.run(json!({"op":"experience","enabled":false,"clear":"*"}));
    let other =
        p.run(json!({"op":"branch","state":start,"objectives":["vias"],"run":true,"steps":1}));
    assert_eq!(other["metrics"]["dfa"], 2);
    assert!(other["candidate"].is_null());
    assert_eq!(
        p.run(json!({"op":"verify","state":r["candidate"]}))["match"],
        true
    );
    assert_eq!(p.run(json!({"view":"experience"})), json!({}));
    let cancel = p.run(json!({"op":"cancel"}));
    assert_eq!(cancel["status"], "cancelled");
    p.call(json!({"op":"resume"}), false);
}
#[test]
fn guard_changed_input_and_process_tampering() {
    let p = Project::new();
    let src = p.0.join("file.board");
    fs::write(&src, SIGNAL).unwrap();
    let r=p.run(json!({"op":"create","run":true,"first":true,"input":{"source_file":src,"manufacturing":{"mask_um":400}}}));
    assert!(r["candidate"].is_string(), "{r}");
    let s = p.run(json!({"view":"state"}));
    assert_eq!(s["reuse"]["snapshot"], true);
    assert_eq!(p.run(json!({"op":"verify"}))["match"], true);
    fs::write(&src, format!("{SIGNAL}\n")).unwrap();
    for op in ["inspect", "resume", "export", "verify"] {
        let stale = p.run(json!({"op":op}));
        assert_eq!(stale["status"], "stale");
        assert!(stale.get("candidate").is_none());
    }
    fs::write(&src, SIGNAL).unwrap();
    let object =
        p.0.join("job/objects")
            .join(r["evidence"].as_str().unwrap());
    let bytes = fs::read(&object).unwrap();
    fs::write(&object, b"{}").unwrap();
    p.call(json!({"op":"verify"}), false);
    p.call(json!({"op":"resume"}), false);
    fs::write(&object, bytes).unwrap();
    fs::write(p.0.join("job/revisions/partial.tmp"), b"partial").unwrap();
    assert_eq!(p.run(json!({"op":"verify"}))["match"], true);
    fs::write(p.0.join("job/revisions/00000001.json"), b"{}").unwrap();
    p.call(json!({"op":"verify"}), false);
}
#[test]
fn unknown_cannot_be_bought_off() {
    let p = Project::new();
    let r=p.run(json!({"op":"create","input":{"source":SIGNAL,"requirements":{"known":["registration"]},"objectives":["cash"],"goals":[{"metric":"vendor_field","min":5}]},"run":true}));
    assert!(r["quality"]["missing"].as_u64().unwrap() >= 2, "{r}");
    assert!(r.get("candidate").is_none());
    p.call(json!({"op":"export","out":p.0.join("bad")}), false);
    assert!(!p.0.join("bad").exists());
    let x = p.run(json!({"op":"explain","target":"R1"}));
    assert!(x["nodes"].as_array().unwrap().contains(&json!("cost")));
    let y = p.run(json!({"op":"explain","target":"cost","reverse":true}));
    assert!(y["nodes"].as_array().unwrap().contains(&json!("part/R1")));
}
#[test]
fn conflicting_or_unsupported_requests_are_rejected() {
    for input in [
        json!({"source":SIGNAL,"goals":[{"metric":"vias","min":5,"max":2}]}),
        json!({"source":SIGNAL,"goals":[{"metric":"vias","min":"1","max":2}]}),
        json!({"source":SIGNAL,"requirements":{"make_up":true}}),
        json!({"source":SIGNAL,"budget":{"fake":100}}),
        json!({"source":SIGNAL,"physical":[{"id":"a","query":{}},{"id":"a","query":{}}]}),
    ] {
        let p = Project::new();
        p.call(json!({"op":"create","input":input}), false);
        assert!(!p.0.join("job").exists())
    }
}
#[test]
fn stop_request_preserves_queue_and_consumption() {
    let p = Project::new();
    let r = p.run(json!({"op":"create","run":true,"input":{"source":SIGNAL,"budget":{"work":1}}}));
    assert_eq!(r["status"], "budget_exhausted");
    assert!(r["best_observed"].is_null());
    assert_eq!(r["pending"], 1);
    let v = p.run(json!({"op":"resume","extend":{"work":200000}}));
    assert_eq!(v["quality"]["eligible"], true, "{v}");
    assert_eq!(v["used"]["actions"], 1);
}
