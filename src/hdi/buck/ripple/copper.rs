//! FEM board operating-point estimate. Keep the signed shared returns.
use super::*;
pub(super) struct Case {
    pub vin: f64,
    pub fractions: [f64; 2],
}
impl Case {
    fn request(
        &self,
        channels: &[Channel],
        hottest: &Profile,
        temp: f64,
        hot: f64,
        plate: f64,
    ) -> V {
        let mut flows = vec![];
        let mut heat = json!({});
        for (c, &fraction) in channels.iter().zip(&self.fractions) {
            let s = c.id;
            let amps = c.rated * fraction;
            let x = point(
                c,
                hottest,
                self.vin,
                amps,
                c.v,
                pos(c.ic, "hz_max")?,
                Drop::default(),
                hot,
            )?;
            let ia = (amps * c.v + x.total_w) / self.vin;
            let fb = pos(c.ic, "vfb_v")? / pos(c.bottom, "r_ohm")?;
            let bias = pos(c.ic, "fb_bias_max_na")? * 1e-9;
            let mut send = |from: String, to: String, i: f64| {
                flows.push(json!({"from":from,"to":to,"amps":i}));
            };
            for p in [1, 3] {
                send(format!("J0.{p}"), format!("U{s}.3"), ia * 0.5);
                send(format!("U{s}.1"), format!("J0.{}", p + 1), ia * 0.5);
                send(format!("L{s}.2"), format!("J{s}.{p}"), amps * 0.5);
                send(format!("J{s}.{}", p + 1), format!("U{s}.1"), amps * 0.5);
            }
            send(format!("U{s}.2"), format!("L{s}.1"), amps + fb + bias);
            send(format!("L{s}.2"), format!("T{s}.1"), fb + bias);
            send(format!("T{s}.2"), format!("R{s}.1"), fb);
            send(format!("T{s}.2"), format!("U{s}.4"), bias);
            send(format!("R{s}.2"), format!("U{s}.1"), fb);
            heat[format!("U{s}")] = json!(x.switch_w + x.overlap_w + x.dead_w + x.control_w);
            heat[format!("L{s}")] = json!(x.winding_w + x.core_w);
            heat[format!("T{s}")] = json!(x.divider_w);
            let bank = (c.input.len() + c.caps.len()) as f64;
            for (symbol, n) in [("I", c.input.len()), ("O", c.caps.len())] {
                for j in 0..n {
                    heat[format!("{symbol}{j}{s}")] = json!(x.caps_w / bank);
                }
            }
        }
        Ok(
            json!({"basis":"FPWM table loss sensitivity at high switching frequency. Estimated input current; split contacts equally. Signed shared return; no junction model.",
            "ambient_c":temp,"h_w_m2k":10,"plating_um":plate,"thermal_um":1000,"h_um":900,
            "port_diameter_um":200,"seed_um":700,"flows":flows,"watts":heat}),
        )
    }
}
pub(super) fn solve(
    channels: &[Channel],
    profiles: &[Profile],
    cases: &[Case],
    amb: f64,
    hot: f64,
    g: &Value,
) -> V {
    require(g["ok"] == true && g["revision"].is_string(), "copper input")?;
    let mut packet = g["request"].clone();
    let obj = packet.as_object_mut().ok_or("E_BUCK geometry request")?;
    obj.remove("loops");
    require(
        obj.get("op").is_some_and(|v| v == "power_board")
            && !obj.contains_key("conditions")
            && !obj.contains_key("cases"),
        "ambiguous copper request",
    )?;
    let mut requests = vec![];
    let plate = pos(&packet, "plating_um")?;
    for case in cases {
        // All declared scenarios, rather than positional preference among
        // user-supplied profiles, compete for the largest heat source.
        let mut best = None;
        for p in profiles {
            let r = case.request(channels, p, amb, hot, plate)?;
            let sum = r["watts"]
                .as_object()
                .ok_or("E_BUCK heat")?
                .values()
                .filter_map(Value::as_f64)
                .sum::<f64>();
            if best.as_ref().is_none_or(|(old, _)| sum > *old) {
                best = Some((sum, r));
            }
        }
        requests.push(best.ok_or("E_BUCK no heat source")?.1);
    }
    packet["revision"] = g["revision"].clone();
    packet["detail"] = json!(true);
    packet["cases"] = Value::Array(requests);
    let mut result = crate::physics::copper::run(&packet, None)?;
    require(
        result["revision"] == g["revision"]
            && result["results"]
                .as_array()
                .is_some_and(|x| x.len() == cases.len()),
        "stale copper or missing points",
    )?;
    Ok(
        json!({"ok":result["ok"],"revision":result["revision"],"compute_us":result["compute_us"],
        "conditions":packet["cases"].take(),"results":result["results"].take()}),
    )
}

pub(super) fn extract(result: &Value, id: &str) -> Res<[Drop; 2]> {
    let paths = result["paths"].as_array().ok_or("E_BUCK conductor paths")?;
    let get = |a: String, b: String| -> Res<f64> {
        paths
            .iter()
            .find(|r| r[1] == a && r[2] == b)
            .and_then(|r| r[4].as_f64())
            .ok_or_else(|| format!("E_BUCK path {a} -> {b}"))
    };
    let mut d = Drop {
        sw_v: get(format!("U{id}.2"), format!("L{id}.1"))?,
        sense_v: get(format!("L{id}.2"), format!("T{id}.1"))?,
        fb_upper_v: get(format!("T{id}.2"), format!("U{id}.4"))?,
        fb_lower_v: get(format!("T{id}.2"), format!("R{id}.1"))?,
        fb_return_v: get(format!("R{id}.2"), format!("U{id}.1"))?,
        ..Drop::default()
    };
    for p in [1, 3] {
        d.input_v += 0.5
            * (get(format!("J0.{p}"), format!("U{id}.3"))?
                + get(format!("U{id}.1"), format!("J0.{}", p + 1))?);
    }
    let load = |p: usize| -> Res<Drop> {
        Ok(Drop {
            output_v: get(format!("L{id}.2"), format!("J{id}.{p}"))?,
            ground_v: get(format!("J{id}.{}", p + 1), format!("U{id}.1"))?,
            ..d
        })
    };
    Ok([load(1)?, load(3)?])
}
