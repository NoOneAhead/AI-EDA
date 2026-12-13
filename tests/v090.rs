use serde_json::{Value, json};
use std::{fs, path::PathBuf, process::Command};

fn exe() -> Command {
    Command::new(env!("CARGO_BIN_EXE_aieda"))
}
fn component(q: Value) -> Value {
    let o = exe().arg("component").arg(q.to_string()).output().unwrap();
    assert!(o.status.success(), "{}", String::from_utf8_lossy(&o.stdout));
    serde_json::from_slice(&o.stdout).unwrap()
}

#[test]
fn grades_and_scopes_are_separate() {
    let q = json!({"op":"explain_parameter","mpn":"TLV9002IDR","field":"vos_typ"});
    let r = component(q.clone());
    assert_eq!(r["observations"][0]["kind"], "typical");
    assert_eq!(r["observations"][0]["source"]["page"], 17);
    let mut bound = q;
    bound["conditions"] = r["observations"][0]["conditions"].clone();
    bound["guaranteed"] = json!(true);
    assert_eq!(component(bound.clone())["status"], "unknown");
    bound["field"] = json!("vos_max");
    assert_eq!(component(bound.clone())["observations"][0]["si"], 0.0016);
    bound["conditions"] = json!("3.3V");
    assert_eq!(component(bound)["status"], "unknown");
}

#[test]
fn layout_gate_is_not_a_name_match() {
    assert!(
        !exe()
            .args(["catalog", "TLV9062IDR"])
            .output()
            .unwrap()
            .status
            .success()
    );
    for mpn in ["ERA6AEB104V", "C0805C103F5GACTU"] {
        assert_eq!(
            component(json!({"op":"validate_component","mpn":mpn}))["status"],
            "qualified"
        );
        assert!(
            exe()
                .args(["catalog", mpn])
                .output()
                .unwrap()
                .status
                .success()
        );
    }
    let r = component(json!({"op":"compare_parts","mpn":"ERA6AEB104V","other":"ERA6AEB473V"}));
    assert_eq!(r["class"], "recalculate");
    assert_eq!(r["approved"], false);
    assert_eq!(
        component(json!({"op":"compare_parts","mpn":"TLV9062IDGKR","other":"TLV9062IDR"}))["class"],
        "pcb_redesign"
    );
}

#[test]
fn strict_query_and_rejection() {
    let mut q = json!({"op":"catalog_search","category":"amplifier","supply_v":3.3,"common_mode_v":[0,3.3],"ranges":{"channels":[2,2],"vos_max":[0.,0.002]}});
    assert!(component(q.clone())["count"].as_u64().unwrap() > 0);
    q["supply_v"] = json!(12.);
    assert_eq!(component(q)["count"], 0);
    for q in [
        json!({"mpn":"../../abs"}),
        json!({"op":"catalog_search","unknown":2}),
        json!({"op":"catalog_search","ranges":{"x":[1,0]}}),
    ] {
        assert!(
            !exe()
                .arg("component")
                .arg(q.to_string())
                .output()
                .unwrap()
                .status
                .success()
        );
    }
}

#[test]
fn changed_record_and_edited_projection_blocked() {
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("library/knowledge");
    let temp = std::env::temp_dir().join(format!(
        "aieda-evidence-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    fs::create_dir(&temp).unwrap();
    let dir = temp.join("knowledge");
    let paths = [
        "index.json",
        "index.sha256",
        "records/ERA6AEB104V.json",
        "devices/ERA6AEB104V.json",
        "devices/ERA6AEB104V.sha256",
        "fixtures/ERA6AEB104V.circuit",
    ];
    for name in paths {
        fs::create_dir_all(dir.join(name).parent().unwrap()).unwrap();
        fs::copy(root.join(name), dir.join(name)).unwrap();
    }
    let run = || {
        exe()
            .env("AIEDA_LIBRARY", &temp)
            .args(["catalog", "ERA6AEB104V"])
            .output()
            .unwrap()
            .status
            .success()
    };
    assert!(run());
    for path in paths {
        fs::write(dir.join(path), "{}").unwrap();
        assert!(!run(), "{path}");
        fs::copy(root.join(path), dir.join(path)).unwrap();
    }
    fs::remove_dir_all(temp).unwrap();
}

#[test]
fn reference_legacy_replay() {
    assert!(
        exe()
            .args(["designcheck", "output/v0.8.0/filter18"])
            .output()
            .unwrap()
            .status
            .success()
    );
}
