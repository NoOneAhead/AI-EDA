//! Cross-check actual numbered nets with the existing electrical engine.
//! Missing digital/diode dynamics stay visible in the solver response.
use super::*;
pub fn electrical(src: &str, p: &V, r: &V) -> Res<V> {
    let d = &r["analysis"]["adc"];
    let mut select = vec![];
    // The unpowered driver has no small-signal model. Terminations alone
    // form a floating differential island. Fix its otherwise free common mode
    // at the declared external test boundary, conserving every resistor.
    let mut extra = vec![json!({"id":"busCommonMode","type":"V","p":"A","n":"GND","value":1.65})];
    for i in 0..p["bus"]["external_terminations"].as_u64().unwrap() {
        extra.push(json!({"id":format!("remoteEnd{i}"),"p":"A","n":"B","type":"R","value":p["bus"]["cable_ohm"]}));
    }
    for row in list(&d["scan"]) {
        let j = row["channel"].as_u64().unwrap();
        let node = format!("sensor{j}");
        extra.push(json!({"id":format!("stim{j}"),"p":node,"n":"GND","type":"V","value":row["input_v"],"ac":1}));
        // Zero source impedance requires the ideal source directly on the net.
        if num(&p["input"]["source_ohm"]) == 0. {
            extra.last_mut().unwrap()["p"] = json!(format!("IN{j}"))
        } else {
            extra.push(json!({"id":format!("source{j}"),"type":"R","p":node,"n":format!("IN{j}"),"value":p["input"]["source_ohm"]}))
        }
        select.push(format!("v:ADC{j}"));
    }
    let solve = |q: V| -> Res<V> {
        let v = crate::electric::cli(src, &q)?;
        ensure(
            v["metrics"].is_object(),
            "Electrical IR solve missing metrics",
        )?;
        Ok(
            json!({"status":v["status"],"metrics":v["metrics"],"numeric":v["numeric"],"missing":v["missing"],"checks":v["checks"]}),
        )
    };
    let dc = solve(json!({"op":"dc","extra":extra,"select":select}))?;
    let mut ac = vec![];
    let mut max: f64 = 0.;
    let mut meets = true;
    for row in list(&d["scan"]) {
        let j = row["channel"].as_u64().unwrap();
        let y = &dc["metrics"][format!("v:ADC{j}")];
        ensure(y.is_number(), "ADC net missing in DC solution")?;
        max = max.max((num(y) - num(&row["goal_v"])).abs());
        let node = if num(&p["input"]["source_ohm"]) == 0. {
            format!("IN{j}")
        } else {
            format!("sensor{j}")
        };
        let sweep = solve(
            json!({"op":"ac","extra":extra,"in":node,"out":format!("ADC{j}"),"start":1,"stop":2000,"points":41}),
        )?;
        let l = &p["limits"];
        meets &= numeric(
            &sweep["metrics"]["high_3db_hz"],
            num(&l["cutoff_hz"][0]),
            num(&l["cutoff_hz"][1]),
        ) && numeric(
            &sweep["metrics"]["peak"],
            -num(&l["gain"][1]),
            -num(&l["gain"][0]),
        );
        ac.push(json!({"channel":j,"hz":sweep["metrics"]["high_3db_hz"],"gain_magnitude":sweep["metrics"]["peak"],"solver":sweep["status"],"numeric":sweep["numeric"]}))
    }
    for j in 0..select.len() {
        extra.push(json!({"type":"R","p":format!("ADC{j}"),"n":"GND","id":format!("static{j}"),"value":100000}))
    }
    let reference = solve(json!({"op":"dc","extra":extra,"select":select}))?;
    Ok(
        json!({"dc":dc,"static_100k":reference,"ac":ac,"difference_v":max,"within_allocation":meets&&max*1e3<=num(&p["limits"]["total_mv"]),"scope":"Electrical IR finite gain amp and diode DC, common excitation AC, open ADC versus static termination. Idle cable ends included, 1.65 V common mode imposed externally. Digital behavior and calibrated measurements absent."}),
    )
}
pub fn coupling(snap: &crate::engine::Snapshot) -> Res<V> {
    let mut cache = crate::physics::Cache::default();
    let mut risks = vec![];
    for net in snap.d.board.nets.keys().filter(|n| {
        ["IN", "ADC", "MID", "REF", "OUT", "SUM", "CLAMP", "VREF"]
            .iter()
            .any(|k| n.starts_with(k))
    }) {
        let v = match cache.request(
            Some(snap),
            &json!({"op":"coupling","net":"SWCLK","other":net,"swing_v":3.3,"rise_s":5e-9}),
        ) {
            Ok(v) => v,
            Err(e) if e.starts_with("E_UNSUPPORTED no eligible") => {
                risks.push(json!({"net":net,"unknown":e}));
                continue;
            }
            Err(e) => return Err(e),
        };
        if num(&v["eligible_pairs"]) > 0. || num(&v["no_reference"]) > 0. {
            risks.push(json!({"net":net,"metrics":v["metrics"],"unsupported":v["no_reference"]}))
        }
    }
    Ok(
        json!({"aggressor":"SWCLK","scope":"5 ns, 3.3 V scenario. Parallel overlap only. SWD may be quiet during normal scans.","risks":risks}),
    )
}
