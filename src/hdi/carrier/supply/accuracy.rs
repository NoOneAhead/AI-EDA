//! The regulator rating is conditional on its *application*, not only the MPN.
//! The matrix, delivered rail, rise and startup proof live in the board audit.
use super::*;

fn range(v: &Value) -> Option<[f64; 2]> {
    let [lo, hi]: [f64; 2] = parse(v).ok()?;
    (lo.is_finite() && hi.is_finite() && lo <= hi).then_some([lo, hi])
}

fn covers(v: &Value, wanted: [f64; 2]) -> bool {
    range(v).is_some_and(|[lo, hi]| lo <= wanted[0] && wanted[0] <= wanted[1] && wanted[1] <= hi)
}

fn reference(x: &Value, grade: &str) -> bool {
    x["grade"] == grade
        && x["source"]
            .as_str()
            .is_some_and(|s| s.starts_with("https://") && s.len() > 8)
        && x["locator"].as_str().is_some_and(|s| !s.trim().is_empty())
        && x["source_sha256"].as_str().is_some_and(|h| {
            h.len() == 64
                && h.bytes().any(|b| b != b'0')
                && h.bytes()
                    .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
        })
}

fn applies(q: &Value, row: &Value) -> Option<bool> {
    let app = &row["application"];
    let joint = &row["joint"];
    let load = range(&q["load_ma"])?;
    let inputs = range(&joint["input_v"])?;
    let enable = range(&joint["enable_v"])?;
    let delta = range(&joint["en_minus_in_v"])?;
    let output = range(&joint["output_v"])?;
    let req = range(&q["connector_v"])?;
    let temp = range(&q["ambient_to_film_c"])?;
    let limits = &q["limits"];
    let local = range(&app["local_cout_uf"])?;
    let total = range(&app["total_cout_uf"])?;
    let cin = range(&app["local_cin_uf"])?;
    let esr = range(&app["esr_mohm"])?;
    // No interpolation between separate line/load, no ESR inferred from a
    // nominal part. EN is routed copper, so a point condition EN=IN is not enough.
    Some(
        reference(row, "joint_operating_accuracy")
            && reference(app, "biased_aged_network_with_external_loads")
            && row["mpn"] == q["mpn"]
            && row["rail"] == q["rail"]
            && app["capacitors"] == q["capacitors"]
            && q["ties"] == true
            && q["rated_load"] == true
            && q["input_upper_ma"].as_f64()? > 0.
            && load[0] > 0.
            && load[1] <= limits["rated_ma"].as_f64()?
            && covers(&limits["tolerance_load_ma"], load)
            && covers(&joint["load_ma"], load)
            && covers(&joint["junction_c"], range(&limits["junction_c"])?)
            && covers(&joint["input_v"], req)
            && covers(&joint["enable_v"], req)
            && delta[0] < 0.
            && delta[1] > 0.
            && covers(&limits["tolerance_input_v"], inputs)
            && covers(&limits["input_v"], enable)
            && enable[0] >= limits["logic_high_min_v"].as_f64()?
            && inputs[0] >= output[1] + limits["dropout_max_v"].as_f64()?
            && output[0] > 0.
            && output[0] < output[1]
            && covers(&q["source_v"], output)
            && covers(&q["output_spec_v"], range(&q["source_v"])?)
            && covers(&app["temperature_c"], temp)
            && covers(&app["input_v"], inputs)
            && covers(&app["output_v"], range(&q["output_spec_v"])?)
            && cin[0] >= limits["c_in_effective_recommended_min_uf"].as_f64()?
            && covers(&limits["c_out_effective_uf"], local)
            && covers(&limits["c_out_effective_uf"], total)
            && local[0] <= total[0]
            && local[1] <= total[1]
            && esr[0] >= 0.
            && esr[1] > 0.
            && esr[1] <= limits["c_out_esr_max_mohm"].as_f64()?
            && covers(&joint["cin_uf"], cin)
            && covers(&joint["cout_uf"], total)
            && covers(&joint["esr_mohm"], esr),
    )
}

fn record(q: Value, row: &Value) -> Value {
    let accepted = applies(&q, row) == Some(true);
    json!({"required":q,"accepted":accepted,"basis":accepted.then_some(row)})
}

pub(super) fn annotate(c: &Circuit, x: &mut Value, b: &Book, intent: &Value) -> Res<()> {
    if !x["demand"].is_object() {
        x["checks"]["full_rating_accuracy"] = Value::Null;
        return Ok(());
    }
    let [cold, ambient]: [f64; 2] = parse(&intent["ambient_c"])?;
    let hot = ambient + number(intent, "max_rise_c")?;
    let mpn = text(x, "part")?;
    let mut rows = json!({});
    let mut complete = true;
    for (net, id) in [
        ("VCC", text(x, "regulator_id")?),
        ("VEXT", text(&x["split"], "reg")?),
    ] {
        let pin = |n| format!("{id}.{n}");
        let ties = c.symbol_net(&pin(1))? == "VIN"
            && c.symbol_net(&pin(3))? == "VIN"
            && c.symbol_net(&pin(2))? == "GND"
            && c.symbol_net(&pin(5))? == net;
        let mut caps = json!({});
        for hint in x["capacitors"]["bypass"]
            .as_array()
            .ok_or("E_ACCURACY bypass")?
        {
            let pad = text(hint, "pad")?;
            let line = c.symbol_net(pad)?;
            if line == "VIN" || line == net {
                caps[pad] = json!([line, hint["mpn"], hint["supply"]]);
            }
        }
        let q = json!({"rail":net,"mpn":mpn,"id":id,"ties":ties,"capacitors":caps,
        "ambient_to_film_c":[cold,hot],"connector_v":x["input_connector_v"],"source_v":x["source_v"],
        "output_spec_v":x["output_spec_v"],"limits":x["regulation"]["limits"],
        "rated_load":x["demand"]["rated_for_operation"],"input_upper_ma":x["demand"]["input_upper_ma"],
        "load_ma":[x["preload"]["min_ma"],x["demand"]["rails"][net]["upper_ma"]]});
        let rec = record(q, &b.interfaces["rail_accuracy"][mpn][net]);
        complete &= rec["accepted"] == true;
        rows[net] = rec;
    }
    x["checks"]["full_rating_accuracy"] = json!(complete.then_some(true));
    x["accuracy"] = json!({"schema":"RailRating/1","rails":rows});
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn joint_not_typical_or_unrelated() {
        let cap = json!({"C.1":["VCC","test-C","a.5"]});
        let q = json!({"rail":"VCC","mpn":"synthetic","ties":true,"rated_load":true,"input_upper_ma":200,
            "load_ma":[1.5,120],"ambient_to_film_c":[0,75],"connector_v":[4.75,5.25],
            "output_spec_v":[3.2,3.4],"source_v":[3.25,3.35],"capacitors":cap,
            "limits":{"rated_ma":300,"tolerance_load_ma":[1,300],"junction_c":[-40,125],
            "tolerance_input_v":[3.6,6],"input_v":[1.6,6],"logic_high_min_v":0.9,
            "dropout_max_v":0.145,"c_in_effective_recommended_min_uf":0.47,
            "c_out_effective_uf":[0.47,200],"c_out_esr_max_mohm":100}});
        let row = json!({"grade":"joint_operating_accuracy","source":"https://example.invalid/test",
            "source_sha256":"a".repeat(64),"locator":"unit test","mpn":"synthetic","rail":"VCC",
            "joint":{"load_ma":[1,200],"junction_c":[-40,125],"input_v":[4,6],"enable_v":[4,6],
            "en_minus_in_v":[-0.1,0.1],"output_v":[3.26,3.34],"cin_uf":[1,10],"cout_uf":[1,100],"esr_mohm":[0,100]},
            "application":{"grade":"biased_aged_network_with_external_loads","source":"https://example.invalid/test",
            "source_sha256":"b".repeat(64),"locator":"unit test","capacitors":cap,"temperature_c":[0,75],
            "input_v":[4,6],"output_v":[3,4],"local_cin_uf":[2,5],"local_cout_uf":[2,5],
            "total_cout_uf":[2,10],"esr_mohm":[0,80]}});
        assert_eq!(applies(&q, &row), Some(true));
        for (k, v) in [
            ("load_ma", json!([1, 119])),
            ("enable_v", json!([1, 1])),
            ("output_v", json!([3.1, 3.35])),
            ("en_minus_in_v", json!([0, 0])),
            ("cin_uf", json!([1, 1])),
            ("junction_c", json!([-40, 124])),
        ] {
            let mut r = row.clone();
            r["joint"][k] = v;
            assert_ne!(applies(&q, &r), Some(true));
        }
        for (k, v) in [
            ("capacitors", json!({})),
            ("grade", json!("typical")),
            ("esr_mohm", Value::Null),
        ] {
            let mut r = row.clone();
            r["application"][k] = v;
            assert_ne!(applies(&q, &r), Some(true));
        }
        let mut absent = q.clone();
        absent["load_ma"][1] = Value::Null;
        assert_ne!(applies(&absent, &row), Some(true));
        assert_ne!(applies(&q, &Value::Null), Some(true));
    }
}
