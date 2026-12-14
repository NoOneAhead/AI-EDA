//! Charge-conservative offline switching studies over the routed copper snapshot.
use super::*;
mod bridge;
mod em;
mod feedback;
mod model;
mod net;
pub(crate) fn handles(op: &str, q: &Value) -> bool {
    (op == "power_optimize" && q["dynamic"] == true)
        || matches!(
            op,
            "pulse_mna"
                | "dynamic_model"
                | "dynamic_curve"
                | "switch_thermal"
                | "peec"
                | "dpt"
                | "pulse_deck"
        )
}
pub(crate) fn run(q: &Value) -> V {
    match string(q, "op")? {
        "pulse_mna" => net::run(q),
        "dynamic_curve" | "dynamic_model" => model::query(q),
        "peec" => em::run(q),
        "switch_thermal" => feedback::junction(q),
        "power_optimize" => feedback::optimize(q),
        "dpt" | "pulse_deck" => {
            let em = if q.get("text").is_some() || q.get("board").is_some() {
                {
                    let s = assemble(q)?;
                    feedback::binding(q, &s)?;
                    em::board(&s, q)?
                }
            } else {
                Value::Null
            };
            bridge::run(q, &em)
        }
        _ => Err(invalid("pulse operation")),
    }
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
        "wave" => &v["wave"],
        "spectrum" => &v["emi"]["bins_hz_v_a"],
        "parts" => &v["deck"]["parts"],
        "sections" => &v["extraction"]["sections"],
        _ => return Err(invalid("pulse view")),
    };
    let a = src
        .as_array()
        .ok_or_else(|| invalid("view not available"))?;
    let n = count(q, "limit", 8, 1024)?;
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
    if view == "wave" || view == "spectrum" {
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
                    "op" | "view" | "from" | "to" | "key" | "stride" | "offset" | "limit"
                )
            }) {
                return Err(invalid("read-only view"));
            }
            return read_page(self.result.as_ref().ok_or("E_SNAPSHOT pulse_open")?, q);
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
