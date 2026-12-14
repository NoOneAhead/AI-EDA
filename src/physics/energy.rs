//! Operating-point budgets. Loss definitions are exclusive, SI units throughout.
use super::*;
use rf::nonnegative as nn;
fn vector(q: &Value, k: &str, max: usize) -> Res<Vec<f64>> {
    list(q, k, max)?
        .iter()
        .map(|v| {
            v.as_f64()
                .filter(|x| x.is_finite() && x.abs() < 1e25)
                .ok_or_else(|| invalid(k))
        })
        .collect()
}
fn curve(q: &Value) -> Res<f64> {
    let x = vector(q, "x", 5)?;
    let axes = list(q, "axes", 5)?;
    let values = vector(q, "values", 65536)?;
    string(q, "unit")?;
    if x.len() != axes.len() {
        return Err(invalid("dimensions"));
    }
    let mut weights = vec![(0, 1.)];
    let mut size = 1;
    for (j, &t) in x.iter().enumerate() {
        let a = vector(&json!({"a":axes[j]}), "a", 512)?;
        if a.len() < 2 || a.windows(2).any(|p| p[0] >= p[1]) {
            return Err(invalid("ascending axis"));
        }
        let i = a
            .windows(2)
            .position(|w| w[0] <= t && t <= w[1])
            .ok_or("E_RANGE no extrapolation")?;
        let f = (t - a[i]) / (a[i + 1] - a[i]);
        weights = weights
            .iter()
            .flat_map(|&(k, w)| {
                [
                    (k * a.len() + i, w * (1. - f)),
                    (k * a.len() + i + 1, w * f),
                ]
            })
            .collect();
        size *= a.len();
        if size > 65536 {
            return Err(invalid("curve budget"));
        }
    }
    if values.len() != size {
        return Err(invalid("axis product"));
    }
    Ok(weights.iter().map(|&(i, w)| values[i] * w).sum())
}
fn required(q: &Value, k: &str) -> Res<f64> {
    num(q, k)?;
    nn(q, k)
}
fn coeff(q: &Value, k: &str, t: f64) -> Res<f64> {
    if q[k].is_object() {
        let mut z = q[k].clone();
        string(&z, "basis")?;
        let expected = if k.ends_with("_ohm") {
            "ohm"
        } else if k.ends_with("_v") {
            "V"
        } else if k.ends_with("_a") {
            "A"
        } else {
            "W"
        };
        if string(&z, "unit")? != expected {
            return Err(invalid("curve units"));
        }
        if let Some(i) = z["x"]
            .as_array()
            .and_then(|a| a.iter().position(|x| x == "temp_c"))
        {
            z["x"][i] = json!(t)
        }
        let v = curve(&z)?;
        if v < 0. {
            return Err(invalid(k));
        }
        Ok(v)
    } else {
        let a = required(q, k)?;
        let scale = 1. + real(q, "alpha_k", 0.)? * (t - real(q, "reference_c", 25.)?);
        Ok(a * positive(scale, "coefficient sign")?)
    }
}
pub(super) fn loss(q: &Value, t: f64) -> V {
    let kind = string(q, "kind")?;
    let mut p = BTreeMap::new();
    let mut unknown = vec![];
    let mut extra = json!({});
    let current = || required(q, "amps");
    if !(-273.15..=1000.).contains(&t) {
        return Err(invalid("temp_c"));
    }
    let mut add = |k, w| {
        p.insert(k, w);
    };
    match kind {
        "ldo" => {
            let (v, u) = (pos(q, "vin_v")?, pos(q, "out_v")?);
            if v < u + nn(q, "dropout_v")? {
                return Err("E_RANGE dropout".into());
            }
            add("series", (v - u) * current()?);
            add("bias", v * coeff(q, "iq_a", t)?)
        }
        "contact" | "fuse" | "resistor" | "shunt" | "ntc" | "connector" | "fet" => {
            let i = current()?;
            add("conduction", i * i * coeff(q, "r_ohm", t)?);
            if kind == "fet" {
                let f = pos(q, "hz")?;
                if q.get("event_j").is_some() {
                    if ["rise_s", "fall_s", "qrr_c", "coss_f", "dead_s"]
                        .iter()
                        .any(|k| q.get(*k).is_some())
                    {
                        return Err(invalid("overlapping switching energies"));
                    }
                    if q["test"]
                        .as_object()
                        .is_none_or(|t| t.is_empty() || t.iter().any(|(k, v)| q.get(k) != Some(v)))
                        || q["test"].get("vds_v").is_none()
                        || q["test"].get("edge_a").is_none()
                        || q["test"]["temp_c"].as_f64() != Some(t)
                    {
                        return Err("E_RANGE event test conditions".into());
                    }
                    add("events", required(q, "event_j")? * f)
                } else {
                    let v = pos(q, "vds_v")?;
                    if q.get("rise_s").is_some() || q.get("fall_s").is_some() {
                        add(
                            "overlap",
                            0.5 * v
                                * required(q, "edge_a")?
                                * (required(q, "rise_s")? + required(q, "fall_s")?)
                                * f,
                        )
                    } else {
                        unknown.push("edge energy")
                    }
                    add("output_cap", 0.5 * nn(q, "coss_f")? * v * v * f);
                    add("recovery", nn(q, "qrr_c")? * v * f);
                    if q.get("dead_s").is_some() {
                        add(
                            "dead_time",
                            nn(q, "dead_s")? * required(q, "edge_a")? * pos(q, "body_v")? * f,
                        )
                    }
                    for k in ["coss_f", "qrr_c", "dead_s"] {
                        if q.get(k).is_none() {
                            unknown.push(k)
                        }
                    }
                }
                if q.get("qg_c").is_some() {
                    add("driver", nn(q, "qg_c")? * pos(q, "gate_v")? * f)
                } else {
                    unknown.push("gate drive")
                }
                if q.get("off_leak_a").is_some() {
                    add("leak", nn(q, "off_leak_a")? * pos(q, "vds_v")?)
                }
            }
        }
        "diode" | "schottky" | "fast_diode" => {
            add("forward", current()? * coeff(q, "vf_v", t)?);
            if q.get("qrr_c").is_some() {
                add(
                    "recovery",
                    nn(q, "qrr_c")? * pos(q, "reverse_v")? * pos(q, "hz")?,
                )
            }
            if q.get("off_leak_a").is_some() {
                add("leak", nn(q, "off_leak_a")? * pos(q, "reverse_v")?)
            }
        }
        "inductor" => {
            let a = current()?;
            let di = required(q, "ripple_pp_a")?;
            let r = coeff(q, "dcr_ohm", t)?;
            add("dc", a * a * r);
            add("ripple", di * di / 12. * real(q, "ac_ohm", r)?);
            if q.get("core_w").is_some() {
                add("core", coeff(q, "core_w", t)?)
            } else {
                unknown.push("core loss")
            }
            extra["peak_a"] = json!(a + di / 2.);
            if q.get("isat_a").is_some() {
                extra["saturation_margin_a"] = json!(pos(q, "isat_a")? - a - di / 2.)
            } else {
                unknown.push("saturation")
            }
        }
        "mlcc" | "electrolytic" | "polymer" => {
            let r = coeff(q, "esr_ohm", t)?;
            add("ripple", required(q, "ripple_rms_a")?.powi(2) * r);
            if q.get("hz").is_some() {
                let w = 2. * PI * pos(q, "hz")?;
                extra["impedance_ohm"] =
                    json!(r.hypot(w * nn(q, "esl_h")? - 1. / (w * pos(q, "effective_f")?)))
            }
        }
        "wave" => {
            let period = pos(q, "period_s")?;
            let mut prev = None;
            let mut e = 0.;
            for row in list(q, "samples", 100000)? {
                let [s, v, i]: [f64; 3] =
                    serde_json::from_value(row.clone()).map_err(|_| invalid("s,V,A"))?;
                if let Some((a, b)) = prev {
                    e += (v * i + b) * 0.5 * positive(s - a, "time order")?
                } else if s != 0. {
                    return Err(invalid("t0"));
                }
                prev = Some((s, v * i))
            }
            if (prev.unwrap().0 - period).abs() > 1e-9 * period {
                return Err(invalid("period"));
            }
            add("wave", e / period)
        }
        _ => return Err("E_UNSUPPORTED loss model".into()),
    }
    let total = p.values().sum::<f64>();
    if p.values().any(|v| *v < 0.) || !total.is_finite() {
        return Err(invalid("loss"));
    }
    if q.get("self_k_w").is_some() {
        extra["rise_k"] = json!(total * pos(q, "self_k_w")?)
    }
    Ok(
        json!({"kind":kind,"level":1,"metrics":{"loss_w":total},"terms_w":p,"extra":extra,"temp_c":t,"unknown":unknown,"scope":"specified terms only; RMS for resistors, mean for diodes, external driver included when given"}),
    )
}
pub(super) fn run(q: &Value) -> V {
    let basis = string(q, "basis")?;
    let mut v = match string(q, "op")? {
        "curve" => json!({"level":1,"metrics":{"value":curve(q)?},"unit":q["unit"]}),
        "loss" => loss(q, real(q, "temp_c", 25.)?)?,
        "stress" => {
            let a = required(q, "applied")?;
            let rating = pos(q, "rating")?;
            let f = pos(q, "factor")?;
            if f > 1. {
                return Err(invalid("derating"));
            }
            json!({"level":0,"metrics":{"margin":f*rating-a,"absolute_margin":rating-a,"recommended_margin":q.get("recommended").map(|_|pos(q,"recommended")).transpose()?.map(|x|x-a)},"unit":string(q,"unit")?,"status":if a>f*rating{"fail"}else{"computed"},"scope":"declared stresses; no lifetime or SOA inference"})
        }
        "tree" => tree(q, &|_| real(q, "temp_c", 25.))?,
        "converter" => converter(q)?,
        _ => return Err(invalid("energy op")),
    };
    v["basis"] = json!(basis);
    Ok(v)
}

pub(super) fn tree(q: &Value, temp: &dyn Fn(&str) -> Res<f64>) -> V {
    let mut volts = BTreeMap::from([("input", pos(q, "vin_v")?)]);
    let mut current = BTreeMap::from([("input", 0.)]);
    let mut rows = json!({});
    let mut ids = BTreeSet::from(["input"]);
    let parent = |s: &Value| s.get("parent").cloned().unwrap_or_else(|| json!("input"));
    let stages = q["stages"].as_array().ok_or_else(|| invalid("stages"))?;
    if stages.len() > 128 {
        return Err(invalid("stage count"));
    }
    for s in stages {
        let id = string(s, "id")?;
        if !ids.insert(id)
            || !volts.contains_key(parent(s).as_str().ok_or_else(|| invalid("parent"))?)
        {
            return Err(invalid("stage order or duplicate"));
        }
        volts.insert(id, pos(s, "out_v")?);
        current.insert(id, 0.);
    }
    let (mut devices, mut external) = (0., 0.);
    for l in list(q, "loads", 1024)? {
        let id = string(l, "id")?;
        if !ids.insert(id) {
            return Err(invalid("duplicate load"));
        }
        let k = string(l, "rail")?;
        let t = temp(id)?;
        let a = coeff(l, "amps", t)?;
        *current.get_mut(k).ok_or_else(|| invalid("supply rail"))? += a;
        let w = volts[k] * a;
        if l["external"] == true {
            external += w
        } else {
            devices += w
        }
        rows[id] = json!({"kind":"load","parent":k,"input_a":a,"in_v":volts[k],"loss_w":if l["external"]==true{0.}else{w},"external_w":if l["external"]==true{w}else{0.},"temp_c":t})
    }
    for s in stages.iter().rev() {
        let id = string(s, "id")?;
        let p = parent(s);
        let k = p.as_str().unwrap();
        let (a, u, v) = (current[id], volts[id], volts[k]);
        let t = temp(id)?;
        let mut state = Value::Null;
        let input = match string(s, "kind")? {
            "ldo" => {
                if v < u + nn(s, "dropout_v")? {
                    return Err("E_RANGE stage dropout".into());
                }
                a + coeff(s, "iq_a", t)?
            }
            "efficiency" => {
                let eff = pos(s, "efficiency")?;
                if eff > 1. {
                    return Err(invalid("efficiency"));
                }
                a * u / eff / v
            }
            "sync" | "buck" => {
                let mut z = s.clone();
                z["amps"] = json!(a);
                z["vin_v"] = json!(v);
                z["temp_c"] = json!(t);
                state = converter(&z)?;
                num(&state["metrics"], "input_w")? / v
            }
            _ => return Err(invalid("stage kind")),
        };
        let w = input * v - u * a;
        if w < -1e-12 || !w.is_finite() {
            return Err(invalid("negative stage loss"));
        }
        *current.get_mut(k).unwrap() += input;
        devices += w;
        rows[id] = json!({"kind":s["kind"],"parent":k,"input_a":input,"in_v":v,"output_a":a,"out_v":u,"loss_w":w,"temp_c":t,"state":state})
    }
    let input = volts["input"] * current["input"];
    if !input.is_finite() || (input - devices - external).abs() > 1e-9 * input.max(1.) {
        return Err("E_BALANCE tree W".into());
    }
    let mut out = json!({"level":1,"metrics":{"input_w":input,"input_a":current["input"],"devices_w":devices,"external_w":external,"balance_w":input-devices-external,"external_efficiency":if input>0.{Some(external/input)}else{None}},"scope":"steady DC, named external loads excluded from board heat, no conductor or storage terms"});
    if q["detail"] == true {
        out["items"] = rows
    }
    Ok(out)
}
pub(super) fn converter(q: &Value) -> V {
    let vin = pos(q, "vin_v")?;
    let u = pos(q, "out_v")?;
    let i = pos(q, "amps")?;
    let f = pos(q, "hz")?;
    let l = pos(q, "l_h")?;
    let c = pos(q, "c_f")?;
    let t = real(q, "temp_c", 25.)?;
    let sync = match string(q, "kind")? {
        "sync" => true,
        "buck" => false,
        _ => return Err(invalid("sync or buck")),
    };
    if !sync && q["forced"] == true {
        return Err(invalid("forced reverse current with diode"));
    }
    let d = u / vin;
    if d >= 1. {
        return Err(invalid("buck ratio"));
    }
    let delta = (vin - u) * d / (f * l);
    let dcm = i < delta * 0.5 && q["forced"] != true;
    let frac = if dcm { (2. * i / delta).sqrt() } else { 1. };
    let on = d * frac;
    let low = (1. - d) * frac;
    let ripple = delta * frac;
    let peak = if dcm { ripple } else { i + ripple / 2. };
    let rms2 = (i / frac).powi(2) + ripple * ripple / 12.;
    let ir = (rms2 * frac - i * i).max(0.).sqrt();
    let get = |key: &str| {
        if q.get(key).is_some() {
            coeff(
                &json!({key:q[key],"alpha_k":real(q,&format!("{key}_alpha_k"),0.)?}),
                key,
                real(&q["sensing_c"], key, t)?,
            )
        } else {
            Ok(0.)
        }
    };
    let esr = get("esr_ohm")?;
    let mut terms = BTreeMap::from([
        ("high", rms2 * on * get("high_ohm")?),
        (
            "low",
            if sync {
                rms2 * low * get("low_ohm")?
            } else {
                i * (1. - d) * required(q, "vf_v")?
            },
        ),
        ("inductor", rms2 * frac * get("dcr_ohm")? + nn(q, "core_w")?),
        ("output_cap", ir.powi(2) * esr),
        ("edges", 0.5 * vin * (i / frac) * nn(q, "edge_s")? * f),
        ("bias", nn(q, "iq_a")? * vin),
    ]);
    let cin = (rms2 * on - (d * i).powi(2)).max(0.).sqrt();
    terms.insert("input_cap", cin * cin * get("cin_esr_ohm")?);
    let input = i * u + terms.values().sum::<f64>();
    let vr = if dcm {
        i * (1. - i / peak).powi(2) / (f * c)
    } else {
        ripple / (8. * f * c)
    } + ripple * esr;
    let mut out = json!({"level":1,"mode":if dcm{"DCM"}else{"CCM"},"metrics":{"input_w":input,"input_a":input/vin,"output_w":i*u,"loss_w":input-i*u,"efficiency":i*u/input,"peak_a":peak,"rms_a":(frac*rms2).sqrt(),"duty":on,"off_fraction":low,"ripple_pp_a":ripple,"cin_rms_a":cin,"cout_rms_a":ir,"ripple_pp_v":vr},"terms_w":terms,"stability":"unknown","scope":"ideal buck volt-seconds and triangular current, specified first-order losses, no PFM or internal regulator loop","omitted":(["high_ohm","dcr_ohm","esr_ohm","edge_s","iq_a","core_w","cin_esr_ohm",if sync{"low_ohm"}else{"vf_v"}].iter().filter(|&&k|q.get(k).is_none()).collect::<Vec<_>>())});
    if q.get("sequence").is_some() {
        // Exact propagation between switching edges for a lossless LC and constant current.
        let mut a = real(q, "initial_a", 0.)?;
        let mut v = nn(q, "initial_v")?;
        let z = (l / c).sqrt();
        let tau = (l * c).sqrt();
        let mut ts = 0.;
        let mut data = Vec::new();
        let mut e = 0.;
        let mut used = 0;
        let init = (l * a * a + c * v * v) / 2.;
        let mut peak = a;
        for step in list(q, "sequence", 128)? {
            let n = count(step, "cycles", 1, 20000)?;
            let ratio = real(step, "duty", on)?;
            let load = required(step, "amps")?;
            let voltage = real(step, "vin_v", vin)?;
            used += n;
            if used > 20000 || !(0.0..=1.).contains(&ratio) || voltage <= 0. {
                return Err(invalid("switch sequence"));
            }
            for _ in 0..n {
                for (supply, dt) in [(voltage, ratio / f), (0., (1. - ratio) / f)] {
                    if dt == 0. {
                        continue;
                    }
                    if dt / tau > 1. {
                        return Err(invalid("switch interval compared to LC"));
                    }
                    let (sn, cs) = (dt / tau).sin_cos();
                    let old = v;
                    v = supply + (old - supply) * cs + z * (a - load) * sn;
                    a = load + (a - load) * cs - (old - supply) * sn / z;
                    if a < -1e-10 && (!sync || q["forced"] != true) {
                        return Err(
                            "E_RANGE reverse current, forced synchronous model required".into()
                        );
                    }
                    peak = peak.max(a);
                    e += supply * (c * (v - old) + load * dt)
                        - load
                            * (supply * dt
                                - l * (a - data
                                    .last()
                                    .map_or(real(q, "initial_a", 0.)?, |row: &[f64; 3]| row[2])));
                    ts += dt;
                    data.push([ts, v, a]);
                }
            }
        }
        out["level"] = json!(2);
        out["transient"] = json!({"final_v":v,"final_a":a,"peak_edge_a":peak,"balance_j":(l*a*a+c*v*v)/2.-init-e,"scope":"open loop ideal LC, prescribed PWM, constant load in each interval"});
        if q["detail"] == true {
            out["wave"] = json!(data)
        }
    }
    Ok(out)
}

/// Expand the existing acquisition-family budget to real force and return pins.
/// The legacy LED and pulls include capacity reservations, not measured currents.
pub(super) fn profile(d: &Design, q: &Value) -> V {
    let b = &d.board;
    let mut stages = vec![];
    let mut loads = vec![];
    let mut nodes = json!({});
    let mut first = None;
    for part in &b.parts {
        let Some(pre) = part.id.strip_suffix("U2") else {
            continue;
        };
        if !pre.is_empty() && !pre.ends_with('_') {
            continue;
        }
        let name = |s: &str| format!("{pre}{s}");
        if !b.parts.iter().any(|p| p.id == name("V1")) {
            continue;
        }
        let n = (0..64)
            .take_while(|i| b.parts.iter().any(|p| p.id == name(&format!("X{i}_U"))))
            .count();
        if n == 0 {
            continue;
        }
        first.get_or_insert_with(|| pre.to_string());
        let mode = q["modes"]
            .get(&part.id)
            .or_else(|| q.get("mode"))
            .and_then(Value::as_str)
            .unwrap_or("peak");
        let budget = crate::system::budget::power(&json!({"channels":n,"vin_v":5.0}), &Value::Null);
        let point = &budget["modes"][mode];
        let alloc = &point["loads_a"];
        let led = num(alloc, "led")?;
        let led_i = real(q, "led_a", 0.0013)?;
        if led_i < 0. || led_i > 0.0033 || led_i * 2. > led {
            return Err(invalid("LED current budget"));
        }
        let reserve = led - led_i * 2. + num(alloc, "pulls")?;
        nodes[&part.id] = json!({"mode":mode,"input_w":point["input_w"],"capacity_reserve_a":reserve,"ldo_w":point["ldo_w"],"channels":n});
        for (id, refpin, g, iq) in [
            ("U2", "OUT", "GND", num(&budget, "iq_a")?),
            ("V1", "OUT_F", "GND_F", 95e-6),
        ] {
            stages.push(json!({"id":name(id),"pin":format!("{pre}{id}.IN"),"return":format!("{pre}{id}.{g}"),"out":format!("{pre}{id}.{refpin}"),"kind":"ldo","out_v":3.3,"iq_a":iq}));
        }
        let make = |id: &str, site: &str, pin: &str, ground: &str, amps: f64| json!({"id":name(id),"site":name(site),"rail":name("U2"),"pin":name(pin),"return":name(ground),"amps":amps});
        for (j, (pin, gnd)) in [
            ("VDDA", "VSSA"),
            ("VDD_1", "VSS_1"),
            ("VDD_2", "VSS_2"),
            ("VDD_3", "VSS_3"),
        ]
        .iter()
        .enumerate()
        {
            loads.push(make(
                &format!("cpu{j}"),
                "U1",
                &format!("U1.{pin}"),
                &format!("U1.{gnd}"),
                num(alloc, "mcu")? / 4.,
            ));
        }
        loads.push(make("reserve", "U1", "U1.VDD_1", "U1.VSS_1", reserve));
        loads.push(make("bus", "U3", "U3.VCC", "U3.GND", num(alloc, "rs485")?));
        for j in 0..2 {
            let resistor = format!("R{}", 4 + j);
            let led = format!("D{}", 1 + j);
            let mut z = make(
                &format!("led{j}"),
                &resistor,
                &format!("{resistor}.1"),
                if j == 0 { "D1.1" } else { "U1.VSS_2" },
                led_i,
            );
            z["share"] = json!([name(&led), 1. - 1000. * led_i / 3.3]);
            z["through"] = json!([[name(&format!("{resistor}.2")), name(&format!("{led}.2"))]]);
            if j == 1 {
                z["through"]
                    .as_array_mut()
                    .unwrap()
                    .push(json!([name("D2.1"), name("U1.PB0")]))
            }
            loads.push(z);
        }
        for j in 0..n {
            let x = format!("X{j}_");
            loads.push(make(
                &format!("amplifier{j}"),
                &format!("{x}U"),
                &format!("{x}U.VDD"),
                &format!("{x}U.VSS"),
                num(alloc, "front_ends")? / n as f64,
            ));
            let mut z = make(
                &format!("divider{j}"),
                &format!("{x}RH"),
                &format!("{x}RH.1"),
                &format!("{x}RL.2"),
                num(&budget, "vref_load_a")? / n as f64,
            );
            z["rail"] = json!(name("V1"));
            z["share"] = json!([name(&format!("{x}RL")), 0.5]);
            z["through"] = json!([[name(&format!("{x}RH.2")), name(&format!("{x}RL.1"))]]);
            loads.push(z);
        }
    }
    let pre = first.ok_or("E_MODEL no acquisition nodes")?;
    let root = q["source"]
        .as_str()
        .map(str::to_owned)
        .unwrap_or_else(|| format!("{pre}J1.1"));
    let ret = q["return"]
        .as_str()
        .map(str::to_owned)
        .unwrap_or_else(|| format!("{pre}J1.2"));
    Ok(
        json!({"level":1,"op":"tree","vin_v":5.,"nodes":nodes,"source":root,"return":ret,"stages":stages,"loads":loads,"basis":"system::budget acquisition v1; force paths, 4 equal MCU injections, 95 uA V1, U2 IQ and LED assumptions, unallocated pulls/LED reserve at digital MCU rail, bus dissipation upper scenario including remote load","detail":true}),
    )
}

/// Linearized continuous-conduction voltage-mode buck with a declared type II compensator.
/// No internal commercial regulator parameters are inferred.
pub(super) fn bode(q: &Value) -> V {
    use rf::Z;
    if q["model"] != "voltage_mode_ccm" {
        return Err("E_MODEL no regulator loop model".into());
    }
    let vin = pos(q, "vin_v")?;
    let load = pos(q, "load_ohm")?;
    let c = pos(q, "c_f")?;
    let l = pos(q, "l_h")?;
    let esr = nn(q, "esr_ohm")?;
    let dcr = nn(q, "dcr_ohm")?;
    let fmax = pos(q, "switch_hz")? / 10.;
    let scale = pos(q, "integrator_rad_s")?;
    let zero = pos(q, "zero_hz")?;
    let pole = pos(q, "pole_hz")?;
    let mut prev: Option<[f64; 3]> = None;
    let mut pm = vec![];
    let mut gm = vec![];
    let mut rows = vec![];
    for f in rf::hz(q)? {
        if f <= 0. || f > fmax {
            return Err(invalid("averaged loop band"));
        }
        let w = 2. * PI * f;
        let zc = Z(esr, -1. / (w * c));
        let zl = Z(dcr, l * w);
        let parallel = zc * Z(load, 0.) / (zc + Z(load, 0.));
        let regulator = Z(0., -scale / w) * Z(1., f / zero) / Z(1., f / pole);
        let gain = Z(vin, 0.) * parallel / (parallel + zl) * regulator;
        let zout = parallel * zl / (parallel + zl) / (Z::ONE + gain);
        if !zout.finite() || !gain.finite() {
            return Err(invalid("loop singular"));
        }
        let db = 20. * gain.abs().log10();
        let mut deg = gain.1.atan2(gain.0).to_degrees();
        if let Some([old, g, a]) = prev {
            deg -= 360. * ((deg - a) / 360.).round();
            if (db >= 0.) != (g >= 0.) {
                let t = g / (g - db);
                pm.push([old * (f / old).powf(t), 180. + a + t * (deg - a)])
            }
            if (a >= -180.) != (deg >= -180.) {
                let t = (180. + a) / (a - deg);
                gm.push([old * (f / old).powf(t), -g - t * (db - g)])
            }
        } else if deg > 0. {
            deg -= 360.
        }
        prev = Some([f, db, deg]);
        rows.push([f, db, deg, zout.abs()]);
    }
    let mut out = json!({"level":2,"basis":string(q,"basis")?,"phase_margins_hz_deg":pm,"gain_margins_hz_db":gm,"scope":"explicit averaged voltage mode model only, sampled crossings in-band, commercial stability unknown"});
    if q["detail"] == true {
        out["bode"] = json!(rows)
    }
    Ok(out)
}
