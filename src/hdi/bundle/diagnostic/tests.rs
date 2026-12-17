use super::*;

fn failed(path: &str) -> Value {
    let raw = fs::read_to_string(format!("output/composition-process/{path}.json")).unwrap();
    let mut v: Value = serde_json::from_str(&raw).unwrap();
    v["source_sha256"] = json!(hash(&v["design"]["source"].to_string()));
    v
}

#[test]
fn net_projection_is_exact_and_bound_to_the_solve() {
    let mut full = failed("combined/attempts");
    let ports = View::Ports {
        nets: Some(vec!["CS4".into(), "CS1".into()]),
    };
    let first = Snapshot::capture(&full).unwrap();
    let subset = first.project(&ports).unwrap();
    assert_eq!(subset["roles"].as_object().unwrap().len(), 2);
    assert_eq!(subset["pads_um_layer"].as_object().unwrap().len(), 2);
    let net = &subset["pads_um_layer"]["CS1"];
    let term = full["design"]["port"]["roles"]["CS1"]["terminal"]
        .as_str()
        .unwrap();
    assert!(net[term].is_array() && net.as_object().unwrap().len() == 3);
    assert!(first.project(&View::Power {}).is_err());
    assert!(
        first
            .project(&View::Ports {
                nets: Some(vec!["absent".into()])
            })
            .is_err()
    );
    let first_id = first.digest;
    full["elapsed_us"] = json!(0);
    assert_eq!(Snapshot::capture(&full).unwrap().digest, first_id);
    full["review"]["candidate"]["routes"]
        .as_array_mut()
        .unwrap()
        .pop();
    assert_ne!(Snapshot::capture(&full).unwrap().digest, first_id);
    full["design"]["port"]["roles"]["CS1"]["terminal"] = json!("missing");
    assert!(Snapshot::capture(&full).is_err());
}

#[test]
fn independent_slots_reject_stale_or_mixed_selectors() {
    let mut slot = readonly::Slot::default();
    let receipt = json!({"revision":hash("kept")});
    let store = |slot: &mut readonly::Slot| {
        let text = receipt.to_string();
        slot.store(
            &receipt,
            text.clone(),
            hash(&text),
            Files::new(),
            Files::new(),
        )
        .unwrap()
    };
    let project = store(&mut slot)["read"].clone();
    let mut blocked = json!({});
    attach(
        &failed("combined/attempts"),
        None,
        Some(&mut slot),
        &mut blocked,
    )
    .unwrap();
    let request = blocked["next"].clone();
    let answer = slot.read(&request).unwrap();
    assert_eq!(answer["project_status"], "blocked");
    assert_eq!(answer["artifacts"], json!([]));
    assert!(answer.get("revision").is_none());
    for (key, value) in [
        ("diagnostic_sha256", json!("stale")),
        ("file", json!("receipt.json")),
        ("op", json!("change")),
        ("out", json!("here")),
        ("revision", json!("stale")),
    ] {
        let mut bad = request.clone();
        bad[key] = value;
        assert!(slot.read(&bad).is_err());
    }
    assert_eq!(slot.read(&request).unwrap(), answer);
    let mut hot = failed("limit20/detail");
    attach(&hot, None, Some(&mut slot), &mut blocked).unwrap();
    assert!(slot.read(&request).is_err());
    let thermal = slot.read(&blocked["next"]).unwrap();
    let cases = thermal["diagnostic"]["cases"].as_array().unwrap();
    assert_eq!(cases.len(), 4);
    assert_eq!(cases.iter().filter(|c| c["ok"] == false).count(), 2);
    assert_eq!(
        cases[3]["rise_k"],
        hot["review"]["power"]["cases"][3]["rise_k"]
    );
    assert_eq!(cases[3]["limit_k"], 20.0);
    assert!(slot.read(&project).is_ok());
    store(&mut slot);
    assert!(slot.read(&blocked["next"]).is_err());
    hot["review"]["power"]["cases"][0]["index"] = json!(1);
    assert!(Snapshot::capture(&hot).is_err());
    assert!(slot.read(&project).is_ok());
}

#[test]
fn invalid_views_are_refused_before_circuit_search() {
    for v in [
        json!({"view":"files"}),
        json!({"view":"power","extra":1}),
        json!({"view":"ports","nets":[]}),
        json!({"view":"ports","nets":["a","a"]}),
        json!({"view":"ports","nets":[""]}),
        json!({"view":"ports","nets":(0..17).map(|n|n.to_string()).collect::<Vec<_>>()}),
    ] {
        assert!(parse::<View>(&v).and_then(|q| q.validate()).is_err());
    }
    let q = json!({"op":"hardware_project","detail":true,"diagnostic":{"view":"power"},"brief":{"instances":[]}});
    assert!(
        super::super::run(&q, None)
            .unwrap_err()
            .contains("compact module")
    );
}
