//! Reduced two-port modes. The source impedance and dynamic load are inputs.
use super::*;
pub(super) fn barrel_h(len: f64, diam: f64) -> f64 {
    let u = 2. * len / diam;
    2e-13 * len * (u.asinh() - u / (1. + u.hypot(1.)))
}
fn plane_cap(d: &Design, p: &str, g: &str) -> Res<(f64, f64)> {
    let b = &d.board;
    let a = b
        .stack
        .copper
        .iter()
        .position(|c| c.plane.as_deref() == Some(p));
    let z = b
        .stack
        .copper
        .iter()
        .position(|c| c.plane.as_deref() == Some(g));
    let (Some(x), Some(y)) = (a, z) else {
        return Ok((0., 0.));
    };
    let (nx, ny) = mesh::dims(b, 100)?;
    let maps = [x + 1, y + 1].map(|l| {
        let mut buf = vec![0u8; nx * ny];
        for r in &d.regions {
            if r.spec.layer == l && b.stack.copper[l - 1].plane.as_ref() == Some(&r.spec.net) {
                for &s in &r.rects {
                    mesh::paint(&mut buf, nx, 100, s, 1)
                }
            }
        }
        buf
    });
    let area = maps[0]
        .iter()
        .zip(&maps[1])
        .filter(|(a, b)| **a != 0 && **b != 0)
        .count() as f64
        * 1e-8;
    let h = b.stack.dielectrics[x.min(y)..x.max(y)]
        .iter()
        .map(|d| d.thickness as f64 * 1e-3 / d.er_milli as f64)
        .sum::<f64>();
    Ok((area, line::EPS * area / h))
}
pub(super) fn simulate(root: &Value, query: &Value, out: &mut Value, q: &Value) -> V {
    let mut r = crate::electric::run(root, query)?;
    if r["status"] != "pass" {
        return Err(format!("E_NUMERIC electrical checks {}", r["checks"]));
    }
    out["numeric"] = r["numeric"].take();
    if q["waveform"] == true {
        out["waveform"] = r["waveform"].clone();
        out["columns"] = r["columns"].take()
    }
    if q["circuit"] == true {
        out["circuit"] = root.clone();
        out["analysis"] = query.clone()
    }
    Ok(r)
}
pub(super) fn pdn(d: &Design, q: &Value, m: &ir::Material) -> V {
    let b = &d.board;
    let rail = list(q, "rails", 1)?.first().unwrap();
    let load = &list(rail, "loads", 1)?[0];
    let p = ir::port(b, string(load, "pin")?)?;
    let g = ir::port(b, string(load, "return")?)?;
    let pi = power::Store::default()
        .solve(d, q, m, &|_, _| m.temp)?
        .report;
    let rdc = pos(&pi["metrics"], "loop_ohm")?;
    if pi["status"] == "fail" {
        return Err("E_RANGE DC voltage at load".into());
    }
    let via = num(&pi["metrics"], "weighted_via_h")?;
    let (area, pc) = plane_cap(d, &p.net, &g.net)?;
    let src = &q["source_model"];
    let v = pos(rail, "volts")?;
    let r = pos(src, "r_ohm")?;
    let l = pos(src, "l_h")?;
    let current = pos(load, "amps")?;
    // Copper loop inductance apart from barrel terms must be supplied explicitly.
    let loop_l = pos(q, "loop_h")? + via;
    let mut parts = vec![
        json!(["Vs", "V", "s", "0", v]),
        json!(["Rs", "R", "s", "a", r]),
        json!(["Ls", "L", "a", "supply", l]),
        json!(["Rf", "R", "supply", "b", rdc]),
        json!(["Lf", "L", "b", "port", loop_l]),
    ];
    if pc > 0. {
        parts.push(json!(["planes", "C", "port", "0", pc]))
    }
    let mut mounts = vec![];
    if q.get("caps").is_some() {
        let mut seen = BTreeSet::new();
        for c in q["caps"]
            .as_array()
            .filter(|v| v.len() <= 64)
            .ok_or("E_QUERY caps")?
        {
            let id = string(c, "id")?;
            let device = b
                .parts
                .iter()
                .find(|z| z.id == id && z.kind == "C0805")
                .ok_or_else(|| invalid(id))?;
            if !seen.insert(id) {
                return Err(invalid("duplicate capacitor"));
            }
            let a = ir::port(b, &format!("{id}.1"))?;
            let z = ir::port(b, &format!("{id}.2"))?;
            let (a, z) = if a.net == p.net { (a, z) } else { (z, a) };
            if a.net != p.net || z.net != g.net {
                return Err(format!("E_PIN {id} outside PDN"));
            }
            let (mut length, mut access) = (0., 0.);
            for pad in [a, z] {
                let n = &pad.net;
                let lay = b
                    .stack
                    .copper
                    .iter()
                    .position(|k| k.plane.as_ref() == Some(n));
                if let Some(layer) = lay {
                    let (at, dia) = ir::holes(d, n)
                        .into_iter()
                        .min_by_key(|(pt, _)| pad.at.d2(*pt))
                        .ok_or("E_MISSING plane access")?;
                    length += (pad.at.d2(at) as f64).sqrt();
                    access += barrel_h(b.stack.distance(1, layer + 1) as f64, dia as f64)
                } else {
                    length += (pad.at.d2(if n == &p.net { p.at } else { g.at }) as f64).sqrt()
                }
            }
            let install = length * 1e-6 * pos(q, "mount_h_m")? + access;
            let cap = if c.get("farads").is_some() {
                pos(c, "farads")?
            } else {
                crate::electric::capacitance(&device.value)?
            };
            let esl = pos(c, "esl_h")?;
            let esr = pos(c, "esr_ohm")?;
            mounts.push(json!({"part":id,"farads":cap,"esr_ohm":esr,"esl_h":esl,"mount_h":install,"nearest_access_um":length,"via_h":access}));
            parts.push(json!([
                format!("{id}.r"),
                "R",
                "port",
                format!("{id}a"),
                esr
            ]));
            parts.push(json!([
                format!("{id}.l"),
                "L",
                format!("{id}a"),
                format!("{id}b"),
                esl + install
            ]));
            parts.push(json!([id, "C", format!("{id}b"), "0", cap]))
        }
    }
    let mut out = json!({"level":2,"scope":"DC sheet reduced to one differential port, specified external RL source and lateral loop L, partial via energy, nearest access, plane overlap ignores intervening copper. No regulator stability claim","metrics":{"copper_r_ohm":rdc,"loop_h":loop_l,"via_h":via,"plane_f":pc,"overlap_mm2":area*1e6},"count":mounts.len()});
    if q["detail"] == true {
        out["mounting"] = Value::Array(mounts);
        out["dc"] = pi
    }
    if let Some(step) = q.get("transient") {
        let initial = num(step, "low_a")?;
        let high = pos(step, "high_a")?;
        let final_a = real(step, "final_a", high)?;
        let method = step.get("method").cloned().unwrap_or(json!("trap"));
        let wave = if let Some(w) = step.get("wave") {
            w.clone()
        } else {
            json!({"type":"step","high":high,"delay":pos(step,"delay_s")?})
        };
        parts.push(json!(["load","I","port","0",initial,{"wave":wave}]));
        let root = json!({"parts":parts});
        let mut scan = json!({"op":"tran","out":"port","step":pos(step,"step_s")?,"stop":pos(step,"stop_s")?,"method":method,"waveform":true,"final_v":v-final_a*(r+rdc)});
        if let Some(cap) = step.get("probe") {
            scan["current"] = cap.clone()
        }
        let res = simulate(&root, &scan, &mut out, q)?;
        let k = &res["metrics"];
        out["metrics"]["droop_v"] = json!(num(k, "initial_v")? - num(k, "min_v")?);
        // A step into an inductive network may have an impulse. Do not
        // silently turn a time-grid sample into a certified droop bound.
        let initial_drop = num(&out["metrics"], "droop_v")?;
        let mut fine = scan.clone();
        fine["step"] = json!(pos(step, "step_s")? / 2.);
        fine["waveform"] = json!(false);
        let rerun = crate::electric::run(&root, &fine)?;
        let k2 = &rerun["metrics"];
        let fine_drop = num(k2, "initial_v")? - num(k2, "min_v")?;
        let delta = (initial_drop - fine_drop).abs();
        let ok = rerun["status"] == "pass" && delta <= 1e-6 + 0.02 * fine_drop.abs();
        out["resolution"] = json!({"step_s":scan["step"],"half_step_droop_v":fine_drop,"delta_v":delta,"within_2pct_plus_1uv":ok,"ideal_step":step.get("wave").is_none()});
        if !ok {
            out["status"] = json!("unconverged");
            out["action"] = json!("state physical edge shape and refine time step");
        }
        out["metrics"]["min_load_v"] = k["min_v"].clone();
        out["metrics"]["overshoot_v"] = k["overshoot_v"].clone();
        out["metrics"]["settle_s"] = k["settle_s"].clone();
        if let Some(cap) = step.get("probe") {
            out["probe"] = cap.clone();
            out["metrics"]["peak_cap_a"] = json!(
                res["waveform"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|r| r[2].as_f64().unwrap().abs())
                    .fold(0., f64::max)
            )
        }
    } else {
        let supply = match q["port"].as_str() {
            Some("source") => true,
            None | Some("load") => false,
            _ => return Err(invalid("port")),
        };
        let probe = if supply { "supply" } else { "port" };
        parts.push(json!(["load", "I", "port", "0", current]));
        parts.push(json!(["test","I","0",probe,0,{"ac":1}]));
        let scan = json!({"op":"ac","out":probe,"start":pos(q,"start_hz")?,"stop":pos(q,"stop_hz")?,"points":count(q,"points",201,5000)?,"waveform":true});
        let res = simulate(&json!({"parts":parts}), &scan, &mut out, q)?;
        let data = res["waveform"].as_array().unwrap();
        let peaks = data
            .windows(3)
            .filter(|w| {
                let v = |i: usize| w[i][1].as_f64().unwrap();
                v(1) > v(0) && v(1) > v(2)
            })
            .map(|w| json!([w[1][0], w[1][1]]))
            .collect::<Vec<_>>();
        out["metrics"]["peak_ohm"] = res["metrics"]["peak"].clone();
        out["metrics"]["peak_hz"] = res["metrics"]["peak_hz"].clone();
        out["antiresonance_candidates_hz_ohm"] = json!(peaks);
    }
    Ok(out)
}
