use super::*;

fn board() -> Value {
    json!({"op":"resolve_bom","detail":true,"boards":[{"id":"frontend","text":
        "board frontend = rect(28mm,20mm) | layers(2)\nA = part(\"R0805\", \"10R\") | auto() # guard\nB = part(\"C0805\", \"1nF 75V\") | auto()\nnet X = [A.1, B.1]\nnet Y = [A.2, B.2]\n"
    }]})
}
#[test]
fn nominal_mapping_and_hard_limits() {
    let mut q = board();
    let selected = execute(&q).unwrap();
    assert_eq!(selected["ok"], true);
    assert_eq!(selected["boards"][0]["bom"]["B"], "C2012C0G2A102J060AA");
    assert_eq!(selected["devices"]["CRCW080510R0FKEA"]["value"], 10.);
    assert!(
        selected["boards"][0]["text"]
            .as_str()
            .unwrap()
            .contains("# guard")
    );
    q["boards"][0]["limits"] = json!({"A":{"continuous_v":2.},"B":{"min_voltage_v":101.}});
    let blocked = execute(&q).unwrap();
    assert_eq!(blocked["ok"], false);
    assert_eq!(blocked["summary"]["unresolved"], 2);
    assert_eq!(blocked["rows"][0]["rejected"][0][1], "rated_w");
    assert_eq!(blocked["boards"][0]["text"], q["boards"][0]["text"]);
    q["boards"][0]["limits"] = json!({"A":{"min_wat":1.}});
    assert!(execute(&q).is_err());
    q["boards"][0]["limits"] = json!({"MISSING":{}});
    assert!(execute(&q).is_err());
}
#[test]
fn stale_pin_and_bom_contracts_are_rejected() {
    for k in ["expected", "bom"] {
        let mut q = board();
        q["boards"][0][k] = json!({});
        assert!(execute(&q).unwrap_err().contains("E_CONFLICT"));
    }
    assert!(stock::parse("22pF 25V 10%", "C").is_err());
    assert!(stock::parse("22pF", "R").is_err());
    assert!(stock::parse("1mA", "C").is_err());
}
#[test]
fn inverse_passive_graph_loaded_divider() {
    let mut q = json!({"op":"passive_synthesize","detail":true,"width":"20mm","height":"20mm","max_parts":2,
      "pool":[{"package":"R0805","value":"1k"}],"source_ohm":100.,"load_ohm":1000.,"source_peak_v":1.,
      "targets":[{"hz":0,"min_gain":0.30,"max_gain":0.33},{"hz":1000,"min_gain":0.30,"max_gain":0.33}]});
    let ans = execute(&q).unwrap();
    let row = &ans["candidates"][0];
    let gain = row["gain"][0].as_f64().unwrap();
    assert!((gain - 500. / 1600.).abs() < 1e-12);
    assert_eq!(row["erc"], "pass");
    assert_eq!(row["corners"], 4);
    assert_eq!(ans["summary"]["truncated"], false);
    q["targets"][0]["min_gain"] = json!(0.3124);
    assert_eq!(execute(&q).unwrap()["ok"], false);
    q["budget"] = json!(1);
    assert_eq!(execute(&q).unwrap()["summary"]["truncated"], true);
}
