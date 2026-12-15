use super::*;

fn sample() -> Value {
    serde_json::from_str(include_str!(
        "../../../examples/acceptance/interconnect.json"
    ))
    .unwrap()
}

#[test]
fn aggregate_budget_and_nesting_are_closed_before_dispatch() {
    let mut q = sample();
    q["generation_budget"] = json!(12);
    assert!(run(&q, None).unwrap_err().contains("aggregate nested"));
    q["generation_budget"] = json!(13);
    q["boards"][2]["design"]["op"] = json!("interconnect");
    assert!(run(&q, None).unwrap_err().contains("nested generator"));
    let mut q = sample();
    q["boards"][0]["design"]["portfolio"] = json!({});
    assert!(run(&q, None).unwrap_err().contains("nested generator"));
    let mut q = sample();
    q["boards"][1]["id"] = q["boards"][0]["id"].clone();
    assert!(run(&q, None).unwrap_err().contains("identifier collision"));
}

#[test]
fn unknown_supply_fields_and_inconsistent_roles_cannot_enable_power() {
    let mut q = sample();
    q["links"][0]["feed_v"] = json!(5);
    assert!(run(&q, None).unwrap_err().contains("unknown field"));
    assert!(spans([4.75, 5.25], [4.8, 5.1]));
    assert!(!spans([4.75, 5.25], [4.7, 5.1]));
    assert!(!spans([4.75, 5.25], [4.9, 4.8]));
    assert!(!spans([4.75, 5.25], [-5.25, -4.75]));
}

#[test]
fn hardware_contact_and_logic_conditions_are_independent() {
    let inv = Inventory::load().unwrap();
    let s = &inv.record;
    let mut input = match parse::<Input>(&sample()) {
        Ok(x) => x,
        Err(e) => panic!("{e}"),
    };
    let t = &input.boards[0];
    let r = &input.boards[1];
    let terminal = |mpn: &str| Terminal {
        jack: String::new(),
        net: String::new(),
        role: String::new(),
        group: String::new(),
        chip: String::new(),
        mpn: mpn.into(),
        series: 0.,
        bias_a: 0.,
        inputs: 1,
        summary: Value::Null,
    };
    let mcu = terminal(text(&inv.books["bga"].interfaces["mcu"], "mpn").unwrap());
    let trx = terminal(text(&inv.books["can485"].interfaces["rs485"], "mpn").unwrap());
    let metric = levels::Level::measure(&inv, t, r, &mcu, &trx, 0.01).unwrap();
    let mut issues = vec![];
    let report = metric.screen(0., "TX", &mut issues);
    assert_eq!(issues, ["TX.input_range"]);
    assert!(report["high_margin_v"].as_f64().unwrap() > 0.);
    assert_eq!(s["policy"]["transfer_power"], false);
    input.boards[1].logic.range_v = [2.5, 3.3];
    assert!(
        levels::Level::measure(&inv, &input.boards[0], &input.boards[1], &mcu, &trx, 0.01).is_err()
    );
}
