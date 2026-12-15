//! Static FB closure and a conditional forced-PWM spectrum at the output capacitor.
//! All uncharacterized parameters are explicit assumptions. No approval latch.
use crate::hdi::{V, parse, require};
use crate::model::Res;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::f64::consts::TAU;
mod copper;
#[cfg(test)]
mod tests;
mod wave;

fn num(x: &Value, k: &str) -> Res<f64> {
    x[k].as_f64()
        .filter(|f| f.is_finite())
        .ok_or_else(|| format!("E_BUCK missing {k}"))
}
fn pos(x: &Value, k: &str) -> Res<f64> {
    let v = num(x, k)?;
    require(v > 0., "parameter must be positive")?;
    Ok(v)
}
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Profile {
    name: String,
    dc_bias_fraction: f64,
    cap_esr_ohm: f64,
    cap_esl_nh: f64,
    inductance_fraction: f64,
    rds_factor: f64,
    trtf_ns: f64,
    control_w: f64,
    core_w: f64,
    diode_v: f64,
}
fn profiles(q: &Value) -> Res<Vec<Profile>> {
    let rows = if let Some(v) = q.get("loss_profiles") {
        parse::<Vec<Profile>>(v)?
    } else {
        vec![
            Profile {
                name: "illustrative".into(),
                dc_bias_fraction: 0.8,
                cap_esr_ohm: 0.006,
                cap_esl_nh: 0.8,
                inductance_fraction: 1.,
                rds_factor: 1.,
                trtf_ns: 10.,
                control_w: 0.03,
                core_w: 0.02,
                diode_v: 0.7,
            },
            Profile {
                name: "reduced_capacitance".into(),
                dc_bias_fraction: 0.45,
                cap_esr_ohm: 0.02,
                cap_esl_nh: 2.,
                inductance_fraction: 0.9,
                rds_factor: 1.5,
                trtf_ns: 20.,
                control_w: 0.06,
                core_w: 0.05,
                diode_v: 1.,
            },
        ]
    };
    let mut keys = std::collections::BTreeSet::new();
    require(
        (1..=8).contains(&rows.len())
            && rows.iter().all(|p| {
                !p.name.trim().is_empty()
                    && p.name.len() <= 64
                    && keys.insert(&p.name)
                    && (0.05..=1.).contains(&p.dc_bias_fraction)
                    && (0.00001..=1.).contains(&p.cap_esr_ohm)
                    && (0.01..=100.).contains(&p.cap_esl_nh)
                    && (0.1..=1.).contains(&p.inductance_fraction)
                    && (0.5..=5.).contains(&p.rds_factor)
                    && (0.1..=200.).contains(&p.trtf_ns)
                    && (0.00001..=5.).contains(&p.control_w)
                    && (0.00001..=5.).contains(&p.core_w)
                    && (0.1..=2.).contains(&p.diode_v)
            }),
        "invalid loss profile",
    )?;
    Ok(rows)
}
struct Channel<'a> {
    id: &'a str,
    v: f64,
    rated: f64,
    ic: &'a Value,
    coil: &'a Value,
    top: &'a Value,
    bottom: &'a Value,
    caps: Vec<&'a Value>,
    input: Vec<&'a Value>,
}
impl<'a> Channel<'a> {
    fn new(d: &'a Value, row: &'a Value) -> Res<Self> {
        let load = |id: &Value| -> Res<&'a Value> {
            let k = id.as_str().ok_or("E_BUCK MPN")?;
            let p = &d["parts"][k];
            require(p["mpn"] == k && p["parameters"].is_object(), "MPN lookup")?;
            Ok(&p["parameters"])
        };
        let caps = |k: &str| -> Res<Vec<&'a Value>> {
            let mut all = vec![];
            for id in row[k].as_array().ok_or("E_BUCK caps")? {
                let p = load(id)?;
                require(
                    pos(p, "cap_f")? > 0. && num(p, "tolerance")? < 1.,
                    "capacitance",
                )?;
                all.push(p);
            }
            require((1..=16).contains(&all.len()), "bank size")?;
            Ok(all)
        };
        let v = pos(row, "voltage_v")?;
        let rated = pos(row, "rated_a")?;
        let id = row["id"].as_str().ok_or("E_BUCK id")?;
        let ic = load(&row["regulator"])?;
        require(
            ic["mode"] == "FPWM" && rated <= pos(ic, "rated_a")? && matches!(id, "A" | "B"),
            "forced PWM stage",
        )?;
        Ok(Self {
            id,
            v,
            rated,
            ic,
            coil: load(&row["inductor"])?,
            top: load(&row["top"])?,
            bottom: load(&row["bottom"])?,
            caps: caps("output_caps")?,
            input: caps("input_caps")?,
        })
    }
}

#[derive(Clone, Copy, Default, Serialize)]
struct Drop {
    input_v: f64,
    output_v: f64,
    sw_v: f64,
    ground_v: f64,
    sense_v: f64,
    fb_lower_v: f64,
    fb_upper_v: f64,
    fb_return_v: f64,
}
fn divider(ch: &Channel, delta: Drop, temps: [f64; 2]) -> Res<[f64; 2]> {
    let range = |r: &Value| -> Res<[f64; 2]> {
        let value = pos(r, "r_ohm")?;
        let t = num(r, "reference_c")?;
        let d = (temps[0] - t).abs().max((temps[1] - t).abs()) * num(r, "tcr_ppm_per_k")? * 1e-6;
        let p = num(r, "tolerance")?;
        require(
            (0.0..1.).contains(&d) && (0.0..1.).contains(&p),
            "divider tolerances",
        )?;
        Ok([value * (1. - p) * (1. - d), value * (1. + p) * (1. + d)])
    };
    let a = range(ch.top)?;
    let b = range(ch.bottom)?;
    let bias = pos(ch.ic, "fb_bias_max_na")? * 1e-9;
    let vfb = parse::<[f64; 2]>(&ch.ic["feedback_v"])?;
    let mut range = [f64::INFINITY, f64::NEG_INFINITY];
    for v in vfb {
        for top in a {
            for bot in b {
                for leak in [-bias, bias] {
                    // Control ground is U.1. The FB node is U.4. The lower
                    // resistor is referenced to R.2, the upper senses T.1.
                    let low = (v - delta.fb_return_v + delta.fb_upper_v - delta.fb_lower_v) / bot;
                    let sensed = v + delta.fb_upper_v + top * (low + leak);
                    let terminal = sensed + delta.sense_v - delta.output_v - delta.ground_v;
                    range[0] = range[0].min(terminal);
                    range[1] = range[1].max(terminal);
                }
            }
        }
    }
    Ok(range)
}

#[derive(Serialize)]
struct Point {
    duty: f64,
    delta_a: f64,
    peak_a: f64,
    valley_a: f64,
    i_rms_a: f64,
    switch_w: f64,
    overlap_w: f64,
    dead_w: f64,
    control_w: f64,
    winding_w: f64,
    core_w: f64,
    caps_w: f64,
    divider_w: f64,
    total_w: f64,
    min_on_ns: f64,
    min_off_ns: f64,
    bank_f: f64,
    bank_esr: f64,
    bank_esl_h: f64,
    within_characterized_screen: bool,
}
#[allow(clippy::too_many_arguments)]
fn point(
    c: &Channel,
    p: &Profile,
    vin: f64,
    amps: f64,
    vload: f64,
    hz: f64,
    d: Drop,
    hot: f64,
) -> Res<Point> {
    let ic = c.ic;
    let high = pos(ic, "high_ohm")? * p.rds_factor;
    let low = pos(ic, "low_ohm")? * p.rds_factor;
    let l = pos(c.coil, "l_h")? * (1. - num(c.coil, "tolerance")?) * p.inductance_fraction;
    let r = pos(c.coil, "dcr_max_ohm")? * (1. + 0.00393 * (hot - num(c.coil, "reference_c")?));
    let rt = pos(c.top, "r_ohm")? + pos(c.bottom, "r_ohm")?;
    let load = amps + vload / rt;
    let rail = vin - d.input_v;
    let node = vload + d.output_v + d.ground_v + d.sw_v + load * r;
    let charge = rail - node - high * load;
    let discharge = node + low * load;
    require(
        charge > 0. && discharge > 0. && l > 0.,
        "FPWM switch headroom",
    )?;
    let duty = discharge / (charge + discharge);
    let delta = charge * duty / (hz * l);
    let peak = load + delta * 0.5;
    let valley = load - delta * 0.5;
    let irms2 = load * load + delta * delta / 12.;
    let n = c.caps.len() as f64;
    let bank_f = c
        .caps
        .iter()
        .map(|v| Ok(pos(v, "cap_f")? * (1. - num(v, "tolerance")?) * p.dc_bias_fraction))
        .sum::<Res<f64>>()?;
    let bank_esr = p.cap_esr_ohm / n;
    let bank_esl_h = p.cap_esl_nh * 1e-9 / n;
    let switch = irms2 * (duty * high + (1. - duty) * low);
    // Split the assumed total transition duration equally at both edges.
    let edges = peak.abs() + valley.abs();
    let overlap = 0.25 * rail * edges * p.trtf_ns * 1e-9 * hz;
    let dead = p.diode_v * edges * pos(ic, "dead_time_typ_ns")? * 1e-9 * hz;
    let winding = irms2 * r;
    let caps = delta * delta / 12. * bank_esr
        + (duty * irms2 - (load * duty).powi(2)) * p.cap_esr_ohm / c.input.len() as f64;
    let divider = vload * vload / rt;
    let total = switch + overlap + dead + p.control_w + winding + p.core_w + caps + divider;
    let ton = duty / hz * 1e9;
    let toff = (1. - duty) / hz * 1e9;
    let valid = ton >= pos(ic, "min_on_ns_typ")?
        && toff >= pos(ic, "min_off_ns_typ")?
        && peak < parse::<[f64; 3]>(&ic["peak_limit_a"])?[0]
        && valley < parse::<[f64; 3]>(&ic["valley_limit_a"])?[0]
        && valley > num(ic, "negative_limit_typ_a")?
        && peak < pos(c.coil, "isat_typ_a")?
        && irms2.sqrt() < pos(c.coil, "irp_40k_a")?;
    Ok(Point {
        duty,
        delta_a: delta,
        peak_a: peak,
        valley_a: valley,
        i_rms_a: irms2.sqrt(),
        switch_w: switch,
        overlap_w: overlap,
        dead_w: dead,
        control_w: p.control_w,
        winding_w: winding,
        core_w: p.core_w,
        caps_w: caps,
        divider_w: divider,
        total_w: total,
        min_on_ns: ton,
        min_off_ns: toff,
        bank_f,
        bank_esr,
        bank_esl_h,
        within_characterized_screen: valid,
    })
}

pub(super) fn audit(q: &Value, design: &Value, geometry: &Value) -> V {
    let profiles = profiles(q)?;
    let mut channels = vec![];
    for item in design["branches"].as_array().ok_or("E_BUCK branches")? {
        channels.push(Channel::new(design, item)?);
    }
    require(
        (1..=2).contains(&channels.len())
            && channels[0].id == "A"
            && (channels.len() == 1 || channels[1].id == "B"),
        "branch bank",
    )?;
    let [cold, amb]: [f64; 2] = parse(&q["ambient_c"])?;
    let hot = amb + pos(q, "max_rise_k")?;
    let vin = parse::<[f64; 2]>(&q["vin_v"])?;
    let loads = parse::<[f64; 2]>(&q["load_fraction"])?;
    let bw = pos(q, "bandwidth_hz")?;
    let efficiency = pos(q, "min_efficiency")?;
    let mut cases: Vec<copper::Case> = vec![];
    for v in vin {
        for a in loads {
            for b in loads {
                let fractions = [a, if channels.len() == 1 { 1. } else { b }];
                if cases
                    .iter()
                    .any(|old| old.vin == v && old.fractions == fractions)
                {
                    continue;
                }
                cases.push(copper::Case { vin: v, fractions });
            }
        }
        // The rated-efficiency check is independent of a narrower sweep.
        if !cases
            .iter()
            .any(|old| old.vin == v && old.fractions == [1., 1.])
        {
            cases.push(copper::Case {
                vin: v,
                fractions: [1., 1.],
            });
        }
    }
    let mut fem = copper::solve(&channels, &profiles, &cases, amb, hot, geometry)?;
    let mut branches = vec![];
    let mut full = vec![];
    let mut worst_acc = 0f64;
    let mut worst_pp = 0f64;
    let mut min_eff = 1f64;
    let mut current_ok = true;
    let mut temp = 0f64;
    for (k, case) in cases.iter().enumerate() {
        let result = &fem["results"][k];
        require(
            result["numeric"]["converged"] == true,
            "electrothermal nonconvergence",
        )?;
        let m = &result["metrics"];
        let cu = num(m, "barrel_w")? + num(m, "sheet_w")? + num(m, "contact_w")?;
        temp = temp.max(num(m, "rise_k")?);
        let mut watts = 0.;
        let mut losses = vec![cu; profiles.len()];
        for (c, frac) in channels.iter().zip(case.fractions) {
            let d = copper::extract(result, c.id)?;
            let span0 = divider(c, d[0], [cold, hot])?;
            let span1 = divider(c, d[1], [cold, hot])?;
            let span = [span0[0].min(span1[0]), span0[1].max(span1[1])];
            let acc = (span[0] / c.v - 1.).abs().max((span[1] / c.v - 1.).abs());
            worst_acc = worst_acc.max(acc);
            let mut data = vec![];
            let amps = c.rated * frac;
            watts += span[0] * amps;
            for (idx, p) in profiles.iter().enumerate() {
                let mut max_loss = 0f64;
                for hz in [pos(c.ic, "hz_min")?, pos(c.ic, "hz")?, pos(c.ic, "hz_max")?] {
                    for v in span {
                        let x = point(c, p, case.vin, amps, v, hz, d[0], hot)?;
                        let [pp, error, n] = wave::spectrum(
                            x.duty,
                            x.delta_a,
                            hz,
                            [x.bank_f, x.bank_esr, x.bank_esl_h],
                            bw,
                            2048,
                        )?;
                        max_loss = max_loss.max(x.total_w);
                        worst_pp = worst_pp.max(pp + error);
                        current_ok &= x.within_characterized_screen;
                        data.push(json!({"profile":p.name,"hz":hz,"output_v":v,"point":x,
                         "sampled_pp_v":pp,"interpolation_bound_v":error,"harmonics":n as usize}));
                    }
                }
                losses[idx] += max_loss;
            }
            branches.push(
                json!({"case":k,"id":c.id,"vin_v":case.vin,"amps":amps,"paths":d,
                "output_range_v":span,"accuracy":acc,"points":data}),
            );
        }
        if case.fractions == [1., 1.] {
            for (p, loss) in profiles.iter().zip(losses) {
                let estimate = watts / (watts + loss);
                min_eff = min_eff.min(estimate);
                full.push(json!({"vin_v":case.vin,"profile":p.name,"p_out_floor_w":watts,
                    "loss_w":loss,"copper_w":cu,"efficiency":estimate,"extra_loss_margin_w":watts*(1./efficiency-1.)-loss}));
            }
        }
    }
    require(!full.is_empty(), "full load required")?;
    let acc_ok = worst_acc <= pos(q, "accuracy")?;
    let pp_ok = worst_pp <= pos(q, "ripple_pp_v")?;
    let eff_ok = min_eff >= efficiency;
    let heat_ok = temp <= pos(q, "max_rise_k")?;
    let ok = acc_ok && pp_ok && eff_ok && current_ok && heat_ok && fem["ok"] == true;
    let mut out = json!({"ok":ok,"status":if ok{"conditional_only"}else{"conditional_failed"},
        "qualified":false,"guaranteed":false,"release":false,"measured":false,
        "worst_accuracy":worst_acc,"worst_pp_v":worst_pp,"min_full_efficiency":min_eff,
        "summary":{"accuracy":acc_ok,"ripple":pp_ok,"efficiency":eff_ok,"current_and_timing":current_ok,
        "thermal":heat_ok,"rise_k":temp,"cases":cases.len(),"copper":fem["ok"]},
        "assumptions":{"profiles":profiles,"scope":[
          "Divider limits and signed copper correction assume an ideal error amplifier. 50 nA FB test at 1.2 V. TI typical circuit regulation condition at VIN=24 V.",
          "Equal header current sharing. DC FEM and coupled board temperature at illustrative component powers. No semiconductor junction model or contact qualification.",
          "Forced PWM piecewise linear current, ideal brick-wall harmonic cutoff at the capacitor. Unknown effective capacitance, ESR, ESL, switching spikes and common ground noise.",
          "Endpoint loads, VIN endpoints and three switching frequencies sampled. Unverified switching, idle, gate and magnetic losses. No dynamic stability or continuous envelope proof."]},
        "full_load":full});
    if q["detail"] == true {
        out["branches"] = Value::Array(branches);
        out["copper"] = fem.take();
    }
    Ok(out)
}
