use serde_json::{Value, json};
use std::process::Command;
fn supply(q: Value, success: bool) -> Value {
    let r = Command::new(env!("CARGO_BIN_EXE_aieda"))
        .args(["supply", &q.to_string()])
        .output()
        .unwrap();
    assert_eq!(
        r.status.success(),
        success,
        "{}",
        String::from_utf8_lossy(&r.stdout)
    );
    serde_json::from_slice(&r.stdout).unwrap()
}
fn sample() -> Value {
    json!({"snapshot":"market","as_of":1797168660,"boards":100,"items":[{"ref":"A/U1","mpn":"TLV9002IDR"},{"ref":"B/U1","mpn":"TLV9002IDR","dnp":true}]})
}
#[test]
fn default_policy_is_not_a_live_quote() {
    let mut q = sample();
    let r = supply(q.clone(), true);
    assert!(r["cost"].is_null());
    q["policy"] = json!({"allow_estimates":true});
    let r = supply(q.clone(), true);
    assert_eq!(r["status"], "estimate");
    assert_eq!(r["coverage"]["needed"], 100);
    assert_eq!(r["dnp"], 1);
    q["policy"]["max_days"] = json!(10);
    assert_eq!(supply(q, true)["status"], "blocked");
}
#[test]
fn order_limits_prevent_inventory_and_identity_errors() {
    for field in [
        json!({"package":"D0009A"}),
        json!({"qty":0}),
        json!({"qty":100000000}),
        json!({"manufacturer":"other"}),
    ] {
        let mut q = sample();
        q["items"][0]
            .as_object_mut()
            .unwrap()
            .extend(field.as_object().unwrap().clone());
        supply(q, false);
    }
    for policy in [
        json!({"misspelled":true}),
        json!({"allow_stale":1}),
        json!({"loss_ppm":1000001}),
    ] {
        let mut q = sample();
        q["policy"] = policy;
        supply(q, false);
    }
}
#[test]
fn pin_and_epoch_are_checked() {
    let mut q = sample();
    q["as_of"] = json!(1);
    supply(q, false);
    let mut q = sample();
    q["expected"] = json!("unrelated");
    supply(q, false);
}
#[test]
fn source_and_quantity_are_not_optimistic() {
    let mut q = sample();
    q["detail"] = json!(true);
    q["policy"] = json!({"allow_estimates":true});
    q["items"] = json!([{"mpn":"TSW-102-07-G-D","ref":"J","qty":2}]);
    q["boards"] = json!(10000);
    let missing = supply(q, true);
    assert_eq!(missing["status"], "blocked");
    assert_eq!(missing["optimality"], "no_admissible_plan");
    assert!(missing["orders"].as_array().unwrap().is_empty());
    assert!(missing["cost"].is_null());
    assert!(missing["shortages"][0][2].as_u64().unwrap() > 0);
}
#[test]
fn a_cash_limit_is_a_hard_constraint() {
    let mut q = sample();
    q["policy"] = json!({"allow_estimates":true,"max_cash":"0"});
    assert!(supply(q, true)["cost"].is_null());
}
