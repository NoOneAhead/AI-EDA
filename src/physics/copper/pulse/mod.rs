//! Charge-conservative offline switching studies over the routed copper snapshot.
use super::*;
mod axial;
mod bridge;
mod catalog;
mod em;
mod energy;
mod failure;
mod feedback;
mod hardware;
mod model;
mod monitor;
mod net;
mod period;
mod ports;
mod qualify_parts;
mod robust;
mod thermal;
mod three;
mod verify;
mod volume;
pub(crate) fn handles(op: &str, q: &Value) -> bool {
    (op == "power_optimize" && q["dynamic"] == true)
        || matches!(
            op,
            "sample_audit"
                | "verify_system"
                | "diagnose"
                | "repair"
                | "compare_repairs"
                | "dynamic_fault"
                | "fmea"
                | "rating_audit"
                | "power_tree"
                | "regeneration"
                | "electrical_record"
                | "hardware_synthesize"
                | "resolve_bom"
                | "qualify_parts"
                | "passive_synthesize"
                | "axial"
                | "hardware_system"
                | "hardware_budget"
                | "fault_injection"
                | "periodic"
                | "pulse_mna"
                | "distributed"
                | "robust"
                | "three_phase"
                | "thermal_network"
                | "model_audit"
                | "dynamic_model"
                | "dynamic_curve"
                | "switch_thermal"
                | "peec"
                | "dpt"
                | "pulse_deck"
        )
}
pub(crate) fn run(q: &Value) -> V {
    let op = string(q, "op")?;
    let mut out = match op {
        "sample_audit" | "verify_system" | "diagnose" | "repair" | "compare_repairs" => {
            verify::execute(q)
        }
        "dynamic_fault" | "fmea" | "rating_audit" => failure::execute(q),
        "power_tree" | "regeneration" | "electrical_record" => energy::execute(q),
        "axial" => axial::run(q),
        "resolve_bom" | "passive_synthesize" => catalog::execute(q),
        "qualify_parts" => qualify_parts::execute(q),
        "hardware_synthesize" | "hardware_system" | "hardware_budget" | "fault_injection" => {
            hardware::run(q)
        }
        "periodic" => period::run(q),
        "pulse_mna" => net::run(q),
        "robust" => robust::run(q),
        "three_phase" => three::run(q),
        "thermal_network" => thermal::run(q),
        "model_audit" => model::audit(q),
        "dynamic_curve" | "dynamic_model" => model::query(q),
        "peec" => em::run(q),
        "distributed" => {
            if q.get("bars").is_some() {
                volume::run(None, q)
            } else {
                volume::run(Some(&assemble(q)?), q)
            }
        }
        "switch_thermal" => feedback::junction(q),
        "power_optimize" => feedback::optimize(q),
        "dpt" | "pulse_deck" => {
            let em = if q.get("text").is_some() || q.get("board").is_some() {
                {
                    let s = assemble(q)?;
                    feedback::binding(q, &s)?;
                    if q["distributed"] == true {
                        volume::run(Some(&s), q)?
                    } else {
                        em::board(&s, q)?
                    }
                }
            } else {
                Value::Null
            };
            bridge::run(q, &em)
        }
        _ => Err(invalid("pulse operation")),
    }?;
    if q["detail"] != true {
        match op {
            "distributed" => {
                return Ok(
                    json!({"ok":true,"level":3,"revision":out["revision"],"ports":out["kinds"],"l00_h":out["l_h"][0][0],"r00_ohm":out["r_ohm"][0][0],"prisms":out["prisms"],"passive":out["passive"],"frequencies":out["network"]["rows"].as_array().map(Vec::len),"scope":out["scope"]}),
                );
            }
            "periodic" => {
                let a = &out["cycle"];
                let l = &a["ledger"];
                let sample = &out["sampling"];
                return Ok(
                    json!({"ok":out["ok"],"periodic":a["converged"],"full_control":a["full_error_control"],"power_w":l["net_w"],"heat_w":l["heat_w"],"error_j":l["error_j"],"limit_j":l["limit_j"],"delta_j":l["delta_j"],"iterations":a["iterations"],"state_ratio":a["max_ratio"],"charge_flux_ratio":a["charge_flux_ratio"],"samples":out["samples"],"peak_v":out["peaks_v"],"outside_rating":out["outside_rating"],"sample_filter":sample["winner"],"sampling_tested":sample.is_object(),"scope":a["scope"],"qualified":false}),
                );
            }
            "three_phase" if out["sampling"].is_object() => {
                let m = &out["sampling"];
                let winner = m["winner"].as_u64().unwrap_or(0) as usize;
                out["sampling"] = json!({"winner":m["winner"],"baseline":m["filters"][0],"selected":m["filters"][winner]});
            }
            _ => {}
        }
    }
    Ok(out)
}

// MCP holds one immutable answer. A digest mismatch never triggers an implicit
// re-run using a partially updated stimulus or geometry.
#[derive(Default)]
pub(crate) struct Live {
    result: Option<Value>,
}
fn read_page(v: &Value, q: &Value) -> V {
    if v["key"] != q["key"] {
        return Err("E_CONFLICT pulse key".into());
    }
    let view = string(q, "view")?;
    let src = match view {
        "events" | "metrics" | "numeric" => return Ok(json!({"key":v["key"],"data":v[view]})),
        "item" => {
            let item = v.pointer(string(q, "path")?).ok_or("E_VIEW path")?;
            if item.to_string().len() > 1250 {
                return Err(invalid("use array pages or narrower pointer"));
            }
            return Ok(json!({"key":v["key"],"data":item}));
        }
        "array" => v.pointer(string(q, "path")?).ok_or("E_VIEW path")?,
        "wave" => &v["wave"],
        "spectrum" => &v["emi"]["bins_hz_v_a"],
        "parts" => &v["deck"]["parts"],
        "sections" => &v["extraction"]["sections"],
        _ => return Err(invalid("pulse view")),
    };
    let a = src
        .as_array()
        .ok_or_else(|| invalid("view not available"))?;
    let n = count(q, "limit", if view == "array" { 1 } else { 8 }, 1024)?;
    let stride = count(q, "stride", 1, 1000000)?;
    let offset = if q.get("offset").is_some() {
        q["offset"]
            .as_u64()
            .filter(|&x| x <= a.len() as u64)
            .ok_or("E_OFFSET")? as usize
    } else {
        0
    };
    let mut first = 0;
    let mut last = a.len();
    if view == "wave"
        || view == "spectrum"
        || (view == "array" && (q.get("from").is_some() || q.get("to").is_some()))
    {
        if view == "array" && !string(q, "path")?.ends_with("/wave") {
            return Err(invalid("time axis required"));
        }
        let lo = real(q, "from", 0.)?;
        let hi = real(q, "to", f64::MAX)?;
        if lo > hi {
            return Err(invalid("window"));
        }
        first = a.partition_point(|r| r[0].as_f64().unwrap() < lo);
        last = a.partition_point(|r| r[0].as_f64().unwrap() <= hi)
    }
    let start = (first + offset).min(last);
    let rows: Vec<_> = a[start..last].iter().step_by(stride).take(n).collect();
    let next = offset + stride * rows.len();
    Ok(
        json!({"key":v["key"],"columns":if view=="wave"{&v["columns"]}else{&Value::Null},"count":last-first,"rows":rows,"next":(next<last-first).then_some(next)}),
    )
}
impl Live {
    pub(crate) fn request(&mut self, q: &Value) -> V {
        if q["op"] == "pulse_read" {
            if q.as_object().unwrap().keys().any(|s| {
                !matches!(
                    s.as_str(),
                    "op" | "view" | "from" | "to" | "key" | "stride" | "offset" | "limit" | "path"
                )
            }) {
                return Err(invalid("read-only view"));
            }
            return read_page(self.result.as_ref().ok_or("E_SNAPSHOT pulse_open")?, q);
        }
        if q["op"] == "study_open" {
            let mut z = q["request"].clone();
            let op = string(&z, "op")?.to_owned();
            if !matches!(
                op.as_str(),
                "sample_audit"
                    | "verify_system"
                    | "diagnose"
                    | "repair"
                    | "compare_repairs"
                    | "dynamic_fault"
                    | "fmea"
                    | "rating_audit"
                    | "power_tree"
                    | "regeneration"
                    | "electrical_record"
                    | "hardware_synthesize"
                    | "resolve_bom"
                    | "qualify_parts"
                    | "passive_synthesize"
                    | "dynamic_model"
                    | "axial"
                    | "hardware_system"
                    | "hardware_budget"
                    | "fault_injection"
                    | "periodic"
                    | "three_phase"
                    | "distributed"
                    | "robust"
                    | "dpt"
                    | "thermal_network"
                    | "model_audit"
            ) {
                return Err(invalid("study"));
            }
            z["detail"] = json!(true);
            let mut v = run(&z)?;
            let key = hash(
                &serde_json::to_string(&(env!("CARGO_PKG_VERSION"), &z, &v))
                    .map_err(|_| invalid("study digest"))?,
            );
            v["key"] = json!(key);
            let head = if v["summary"].is_object() {
                json!({"ok":v["ok"],"op":op,"key":key,"result":v["summary"]})
            } else {
                json!({"ok":v["ok"],"op":op,"key":key,"samples":v["samples"],"prisms":v["prisms"],"l00_h":v["l_h"][0][0],"peaks_v":v["peaks_v"],"sampling":v["sampling"]["winner"],"robust":v["robust"],"passed":v["passed"],"worst":v["least_burden"],"cycle":v["cycle"]["converged"],"ratio":v["cycle"]["max_ratio"],"power_w":v["cycle"]["ledger"]["net_w"],"faults":v["total"],"pairs":v["pairs"],"scope":v["scope"],"qualified":false})
            };
            self.result = Some(v);
            return Ok(head);
        }
        let mut z = q.clone();
        z["op"] = json!("dpt");
        z["detail"] = json!(true);
        let v = run(&z)?;
        let r = json!({"ok":v["ok"],"key":v["key"],"metrics":v["metrics"],"numeric":v["numeric"],"scope":v["scope"],"outside_rating":v["outside_rating"],"samples":v["wave"].as_array().unwrap().len()});
        self.result = Some(v);
        Ok(r)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn charge_and_energy_are_consistent() {
        let q = net::Charge::new(net::Curve(vec![[-1., 2.], [1., 4.], [3., 4.]]));
        for v in [-5., -0.4, 0., 0.3, 2., 6.] {
            let (a, c, u) = q.get(v);
            let h = 1e-5;
            let (b, _, s) = q.get(v + h);
            let (d, _, t) = q.get(v - h);
            assert!((c - (b - d) / (2. * h)).abs() < 1e-8);
            assert!((v * c - (s - t) / (2. * h)).abs() < 1e-8);
            assert!(u >= 0. && v * a >= 0.);
        }
    }
    #[test]
    fn reject_indefinite_despite_pairwise_bounds() {
        let a = vec![vec![1., 0.7, 0.7], vec![0.7, 1., -0.7], vec![0.7, -0.7, 1.]];
        assert!(em::passive(&a).is_err());
    }
    #[test]
    fn large_rc_chain_has_dc_reference() {
        let mut parts = vec![json!({"type":"V","id":"in","p":"1","n":"0","value":1})];
        for k in 1..=64 {
            parts.push(json!({"type":"R","id":k.to_string(),"p":k.to_string(),"n":((k+1)%65).to_string(),"value":1000.}))
        }
        let x = net::run(&json!({"parts":parts,"step_s":1e-6,"stop_s":1e-5})).unwrap();
        assert!((x["end"][2].as_f64().unwrap() + 1. / 64000.).abs() < 1e-12)
    }
    #[test]
    fn reject_unreferenced_initial_state() {
        assert!(net::run(&json!({"parts":[{"type":"R","id":"r","p":"a","n":"b","value":1}],"step_s":1e-6,"stop_s":1e-5})).unwrap_err().contains("SINGULAR"));
    }
}
