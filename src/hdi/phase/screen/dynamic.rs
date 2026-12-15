//! Independently replayable chain from phase current to a representative gate.
//! The six gate commands share a latch; this is a conditional fault model.
use super::*;

pub(super) fn run(q: &Request, b: &Book, f: &FrontEnd, t: &Threshold, fast: bool, dt_ns: f64) -> V {
    let hall = part(b, "sensor")?;
    let drv = part(b, "driver")?;
    let mos = part(b, "switch")?;
    let latch = part(b, "latch")?;
    let gate = part(b, "gate")?;
    let mut detectors = Vec::new();
    let mut cases = Vec::new();
    let off = if fast {
        number(&gate.limits, "delay_max_ns")? * 1e-9
    } else {
        number(&drv.limits, "disable_typ_us")? * 1e-6
    };
    let [low, high] = t.range;
    let mid = (low + high) * 0.5;
    for phase in ["U", "V", "W"] {
        let ai = format!("AI{phase}");
        // Use the midpoint rather than the nominal setpoint so ±1 hits both
        // independently bounded thresholds even with the input shunt.
        let mut path = vec![ai.clone(), "CLEAR_N".into(), "FF".into(), "ARMED".into()];
        if fast {
            path.extend(["UGH".to_string(), "UGL".to_string()])
        }
        path.push(format!("UD{phase}"));
        detectors.push(json!({"id":phase,"object":ai,"path":path,"scale":f.s,"offset":f.zero,
            "normal_v":f.zero,"low":f.zero-mid*f.s,"high":f.zero+mid*f.s,
            "uncertainty_v":(high-low)*0.5*f.s,"tau_s":1e-9,"delay_s":number(&hall.limits,"oc_max_ns")?*1e-9}));
        let mut add = |label: &str, mode: &str, value: f64, corner: f64| {
            cases.push(json!({"id":format!("{phase}.{label}"),"channel":phase,"domain":"phase current step","affected":["U","V","W"],
            "value":value,"mode":mode,"corner":corner,"error_v":0,"bus_v":q.vin_v[1],"current_a":value.abs(),
            "duration_s":12e-6,"deadline_s":q.shutdown_us*1e-6,"max_j":0.01}));
        };
        for (tag, k) in [("positive", 1.), ("negative", -1.)] {
            add(tag, "deviation", k * q.trip_a, 1.);
            add(&format!("load_{tag}"), "deviation", k * q.peak(), -1.);
        }
        for mode in [
            "open",
            "clear_open",
            "latch_stuck",
            "stuck_mid",
            "pull_open",
            "oe_stuck",
            "supply_loss",
        ] {
            add(mode, mode, q.trip_a, 1.);
        }
    }
    let d = &drv.limits;
    let m = &mos.limits;
    let mut shared = vec![
        json!({"object":"FF","risk":"common latch"}),
        json!({"object":"CLEAR_N","risk":"common clear"}),
        json!({"object":"ARMED","risk":"common command"}),
    ];
    if fast {
        for id in ["UGH", "UGL"] {
            shared.push(json!({"object":id,"risk":"one gate package covers all three phases of one polarity"}))
        }
    }
    let req = json!({"op":"dynamic_fault","detail":true,"chain":{"rail_v":q.pwm_v,"detectors":detectors},
        "dynamics":{"step_s":dt_ns*1e-9,"recovery_s":5e-6,"hysteresis_v":number(&hall.parameters,"oc_hysteresis_typ_a")?*f.s,"delay_spread":0.,
        "latch_s":number(&latch.limits,"clr_to_q_max_ns_at_2v")?*1e-9,"disable_s":off,"driver_s":number(d,"propagation_max_ns")?*1e-9,
        "pull_ohm":resistor(q,b,"r24k9")?[2],"sink_ohm":number(&hall.limits,"oc_vol_max_v")?/number(&hall.limits,"oc_iol_ma")?*1000.,"line_f":50e-12,
        "gate_v":number(&drv.parameters,"vdd_v")?,"gate_f":number(m,"ciss_max_pf")?*1e-12,"gate_ohm":resistor(q,b,"r33")?[2]+number(m,"rg_max_ohm")?+1.,
        "gate_threshold_v":m["threshold_v"][0],"load_h":1e-3,"load_ohm":0.3,"rds":number(m,"rds_10v_max_mohm")?*1e-3},
        "cases":cases,"shared":shared});
    let mut result = crate::physics::copper::pulse::run(&req)?;
    result["request"] = req;
    Ok(result)
}

pub(super) fn screen(result: &Value) -> Res<(f64, bool)> {
    let rows = result["rows"].as_array().ok_or("E_PHASE fault rows")?;
    let mut worst: f64 = 0.;
    let mut pairs = (0, 0);
    let mut ok = true;
    for row in rows.iter().filter(|v| v["mode"] == "deviation") {
        let load = text(row, "id")?.contains(".load_");
        ok &= row["conditional"] == "PASS";
        if load {
            pairs.0 += 1;
            ok &= row["expected"] == "normal" && row["enabled"] == true && row["latched"] == false;
        } else {
            pairs.1 += 1;
            ok &= row["expected"] == "trip" && row["latched"] == true && row["enabled"] == false;
            if let Some(x) = row["gate_off_s"].as_f64() {
                worst = worst.max(x)
            } else {
                ok = false
            }
        }
    }
    require(pairs == (6, 6), "three phases and each polarity")?;
    Ok((worst, ok))
}
