//! Low-side double-pulse experiment. Commands drive finite buffers, never Vgs.
use super::*;
use net::{Circuit, Law, State};
fn at(q: &Value, k: &str) -> Res<f64> {
    rf::nonnegative(q, k)
}
fn geometry(q: &Value, m: &Value) -> V {
    if m.is_null() {
        return Ok(q["fixture"].clone());
    }
    let row = |name: &str| {
        list(m, "kinds", 64)?
            .iter()
            .position(|s| s == name)
            .ok_or_else(|| invalid(name))
    };
    let i = row("commutation")?;
    let j = row("low_gate")?;
    let k = row("high_gate")?;
    let l = &m["l_h"];
    let r = &m["r_ohm"];
    let bus = q["bus_net"].as_str().unwrap_or("BUS");
    let snub = if q.get("snubber").is_some() {
        let s = row("snubber")?;
        json!({"l":l[s][s],"r":r[s][s],"m":[l[s][i],l[s][j],l[s][k]]})
    } else {
        Value::Null
    };
    Ok(
        json!({"snubber":snub,"power_h":l[i][i],"gate_h":l[j][j],"high_h":l[k][k],"mutual_h":l[i][j],"power_high_h":l[i][k],"gate_high_h":l[j][k],"power_ohm":r[i][i],"gate_ohm":r[j][j],"high_ohm":r[k][k],"ground_f":m["reference_f"],"bus_f":m["capacitors"][bus].as_f64().unwrap_or(0.)}),
    )
}
fn edge(q: &Value) -> Res<[f64; 4]> {
    let v: [f64; 4] =
        serde_json::from_value(q["pulse_s"].clone()).map_err(|_| invalid("pulse_s"))?;
    if v[0] <= 0. || v.windows(2).any(|p| p[1] - p[0] < 40e-9) || v[3] >= pos(q, "stop_s")? {
        return Err(invalid("ordered double pulse"));
    }
    Ok(v)
}
pub(super) fn deck(q: &Value, m: &Value) -> V {
    with_drive(q, m, None)
}
pub(super) fn with_drive(q: &Value, m: &Value, schedule: Option<&[Vec<[f64; 2]>; 2]>) -> V {
    let name = string(q, "mpn")?;
    let data = model::select(q)?;
    let bus = pos(q, "bus_v")?;
    let drive = pos(q, "gate_v")?;
    if bus >= 60. || drive >= 20. {
        return Err(invalid("nominal stimulus voltage"));
    }
    let driver = &q["driver"];
    let pkg = &model::package(q, &data)?;
    if data.get("fit26").is_some() && at(pkg, "extra_ohm")? > 0. {
        return Err(invalid("Rds includes package DC"));
    }
    let env = geometry(q, m)?;
    let stage = string(q, "stage")?;
    if !matches!(stage, "ideal" | "bare" | "package" | "pcb") {
        return Err(invalid("stage"));
    }
    let ideal = stage == "ideal";
    let use_pkg = matches!(stage, "package" | "pcb");
    let p = |k| if use_pkg { at(pkg, k) } else { Ok(0.) };
    let pcb = |k| if stage == "pcb" { at(&env, k) } else { Ok(0.) };
    let mut parts = vec![];
    macro_rules! part{($kind:expr,$id:expr,$p:expr,$n:expr,$x:expr)=>{parts.push(json!({"type":$kind,"id":$id,"p":$p,"n":$n,"value":$x}))}}
    macro_rules! induct {
        ($id:expr,$p:expr,$n:expr,$x:expr) => {
            if $x > 0. {
                part!("L", $id, $p, $n, $x)
            } else {
                part!("V", $id, $p, $n, 0.)
            }
        };
    }
    part!("V", "input", "supply", "0", bus);
    part!("R", "supply_r", "supply", "bus", pos(q, "supply_ohm")?);
    part!("R", "esr", "bus", "cap", pos(q, "bulk_esr")?);
    part!("C", "bulk", "cap", "0", pos(q, "bulk_f")?);
    part!("L", "load", "bus", "sw", pos(q, "load_h")?);
    let lp = p("extra_power_h")? + pcb("power_h")?;
    let lg = p("gate_h")? + pcb("gate_h")?;
    let lh = p("gate_h")? + pcb("high_h")?;
    let rp = p("extra_ohm")? + pcb("power_ohm")?;
    if rp > 0. {
        part!("R", "comm_r", "bus", "feed", rp)
    } else {
        part!("V", "comm_r", "bus", "feed", 0.)
    }
    induct!("comm", "feed", "hd", lp);
    part!("V", "drain", "sw", "d", 0.);
    induct!("shared", "s", "kelvin", p("source_h")?);
    part!("R", "shunt", "kelvin", "0", pos(q, "shunt_ohm")?);
    for (k, n) in [("ground_f", "0"), ("bus_f", "bus")] {
        let x = pcb(k)?;
        if x > 0. {
            part!("C", k, "sw", n, x)
        }
    }
    part!("V", "drive_supply", "vraw", "kelvin", drive);
    part!("R", "drive_r", "vraw", "vdd", pos(q, "drive_feed_ohm")?);
    part!("C", "bypass", "vdd", "kelvin", pos(q, "bypass_f")?);
    part!("C", "bootstrap", "hb", "sw", pos(q, "boot_f")?);
    part!("R", "boot_bleed", "hb", "sw", 1e6);
    parts.push(json!({"type":"body","id":"boot_d","p":"vdd","n":"hb","knee_v":driver["boot_knee_v"],"rd_ohm":driver["boot_rd"],"tau_s":0.}));
    if let Some(z) = q.get("snubber") {
        let w = &env["snubber"];
        part!("R", "snub_r", "hd", "rc", pos(z, "r_ohm")?);
        part!(
            "C",
            "snub_c",
            "rc",
            "cl",
            pos(z, "c_f")? * positive(real(q, "snub_cap_scale", 1.)?, "effective C")?
        );
        if stage == "pcb" {
            let ls = pos(w, "l")?
                + if q.get("snub_esl_h").is_some() {
                    at(q, "snub_esl_h")?
                } else {
                    0.
                };
            part!("L", "snub_l", "cl", "sr", ls);
            part!(
                "R",
                "snub_wire",
                "sr",
                "sw",
                pos(w, "r")?
                    + if q.get("snub_esr_ohm").is_some() {
                        at(q, "snub_esr_ohm")?
                    } else {
                        0.
                    }
            );
            for (j, (id, x)) in [("comm", lp), ("lo_gate", lg), ("hi_gate", lh)]
                .into_iter()
                .enumerate()
            {
                let value = w["m"][j].as_f64().ok_or("E_MUTUAL")? / (ls * x).sqrt();
                parts.push(
                    json!({"type":"K","id":format!("ks{j}"),"a":"snub_l","b":id,"value":value}),
                )
            }
        } else {
            part!("V", "snub_wire", "cl", "sw", 0.)
        }
    }
    // Optional measured or scenario displacement path across the isolated
    // bootstrap rectifier. Never inject a numerical shunt on a failing step.
    if driver.get("bootstrap_c_f").is_some() {
        let cap = at(driver, "bootstrap_c_f")?;
        if cap > 0. {
            part!("C", "boot_parasitic", "vdd", "hb", cap)
        }
    }
    let edges = if schedule.is_none() {
        edge(q)?.to_vec()
    } else {
        vec![]
    };
    let on = at(driver, "delay_on_s")?;
    let off = at(driver, "delay_off_s")?;
    let blend = pos(driver, "command_s")?;
    let signal = |events: &[f64]| -> Res<Vec<[f64; 2]>> {
        let mut v = vec![[0., 0.]];
        for (i, t) in events.iter().enumerate() {
            let rising = i % 2 == 0;
            let start = t + if rising { on } else { off };
            if start <= v.last().unwrap()[0] || start + blend >= pos(q, "stop_s")? {
                return Err(invalid("driver timing"));
            }
            v.push([start, if rising { 0. } else { 1. }]);
            v.push([start + blend, if rising { 1. } else { 0. }])
        }
        if events.is_empty() {
            v.push([pos(q, "stop_s")?, 0.])
        }
        Ok(v)
    };
    let high: Vec<f64> = if schedule.is_none()
        && let Some(e) = q.get("high_pulse_s")
    {
        let u: [f64; 2] = serde_json::from_value(e.clone()).map_err(|_| invalid("high pulse"))?;
        if u[0] < edges[1] || u[1] > edges[2] || u[1] - u[0] < 40e-9 {
            return Err(invalid("dead time"));
        }
        u.to_vec()
    } else {
        vec![]
    };
    let rg = pos(q, "rg_ohm")? * positive(real(q, "gate_scale", 1.)?, "gate scale")?;
    let caps = model::caps(&data)?;
    for (prefix, d, g, s, out, link, supply, ret, charge, external, wire, l) in [
        (
            "lo",
            "d",
            "g",
            "s",
            "out",
            "lead",
            "vdd",
            "kelvin",
            if let Some(s) = schedule {
                s[0].clone()
            } else {
                signal(&edges)?
            },
            rg,
            pcb("gate_ohm")?,
            lg,
        ),
        (
            "hi",
            "hd",
            "hg",
            "sw",
            "hout",
            "hlead",
            "hb",
            "sw",
            if let Some(s) = schedule {
                s[1].clone()
            } else {
                signal(&high)?
            },
            pos(q, "rg_high_ohm")?,
            pcb("high_ohm")?,
            lh,
        ),
    ] {
        let id = |key: &str| format!("{prefix}_{key}");
        let split = if prefix == "lo" {
            real(q, "rg_off_ohm", external)?
        } else {
            external
        };
        positive(split, "rg_off")?;
        for (key, a, b, r, imax, extra) in [
            ("up", supply, out, "up_ohm", "source_a", external),
            ("down", out, ret, "down_ohm", "sink_a", split),
        ] {
            let enable: Vec<_> = charge
                .iter()
                .map(|&[t, v]| [t, if key == "up" { v } else { 1. - v }])
                .collect();
            parts.push(json!({"type":"drive","id":id(key),"p":a,"n":b,"pwl":enable,"ohm":pos(driver,r)?+extra-external.min(split),"limit_a":pos(driver,imax)?}))
        }
        part!(
            "R",
            id("series"),
            out,
            link,
            external.min(split)
                + wire
                + if ideal {
                    0.
                } else {
                    pos(&data["table"], "rg_ohm")?
                }
        );
        induct!(id("gate"), link, g, l);
        part!("R", id("pull"), g, s, pos(q, "pulldown_ohm")?);
        let sense = id("anode");
        part!("V", id("recovery"), s, sense, 0.);
        let body = &q["body"];
        parts.push(json!({"type":"body","id":id("body"),"p":sense,"n":d,"knee_v":body["knee_v"],"rd_ohm":body["rd_ohm"],"tau_s":if !ideal&&q["recovery"]==true{at(body,"tau_s")?}else{0.}}));
        if ideal {
            parts.push(json!({"type":"S","id":id("channel"),"p":d,"n":s,"cp":g,"cn":s,"ron":0.0001,"roff":1e9,"threshold":drive/2.,"slope_v":0.2}));
            continue;
        }
        parts.push(json!({"type":"channel","compact":q["compact"],"id":id("channel"),"p":d,"n":s,"gate":g,"mpn":name,"temp_c":real(q,"temp_c",25.)?,"r_scale":real(q,"r_scale",1.)?}));
        for (c, (key, a, b, bias)) in
            caps.iter()
                .zip([("gd", d, g, bus), ("ds", d, s, bus), ("gs", g, s, 0.)])
        {
            let scale = positive(real(q, "c_scale", 1.)?, "c_scale")?;
            if q["nonlinear"] == true {
                let cv: Vec<_> = c.0.iter().map(|&[x, y]| [x, y * scale]).collect();
                parts.push(json!({"type":"CQ","id":id(key),"p":a,"n":b,"cv":cv}))
            } else {
                part!("C", id(key), a, b, c.at(bias) * scale)
            }
        }
    }
    if stage == "pcb" {
        for (key, a, b, product) in [
            ("mutual_h", "comm", "lo_gate", lp * lg),
            ("power_high_h", "comm", "hi_gate", lp * lh),
            ("gate_high_h", "lo_gate", "hi_gate", lg * lh),
        ] {
            let x = real(&env, key, 0.)?;
            if x != 0. {
                parts.push(json!({"id":key,"type":"K","a":a,"b":b,"value":x/product.sqrt()}))
            }
        }
    }
    Ok(json!({"parts":parts,"parasitics":env,"digest":data["digest"],"stage":stage}))
}

// SI units throughout. Currents enter the drain and gate, diode current goes S to D.
const CSV: &str = "time_s vds_v vgs_v id_a ig_a sw_v load_a vgs_high_v recovery_a supply_a vdd_v boot_v source_bounce_v channel_w high_channel_w body_w high_body_w source_w dissipated_w stored_j terminal_w returned_w drive_w vds_high_v comm_a snubber_w";
type Row = [f64; 26];
fn observe(c: &Circuit, s: &State) -> Row {
    let x = &s.x;
    let v = |n: &str| x[c.ids[n]];
    let i = |n: &str| x[c.names.iter().position(|a| a == n).unwrap()];
    let vd = v("d") - v("s");
    let mut row = [
        s.t,
        vd,
        v("g") - v("s"),
        i("@drain"),
        i("@lo_gate"),
        v("sw"),
        i("@load"),
        v("hg") - v("sw"),
        i("@hi_recovery"),
        -i("@input"),
        v("vdd") - v("kelvin"),
        v("hb") - v("sw"),
        v("s") - v("kelvin"),
        0.,
        0.,
        0.,
        0.,
        0.,
        0.,
        0.,
        vd * i("@drain"),
        0.,
        0.,
        v("hd") - v("sw"),
        i("@comm"),
        0.,
    ];
    for e in &c.parts {
        let z = x[e.p] - x[e.n];
        let current = match &e.law {
            Law::L(k, l) => {
                row[19] += 0.5 * l * x[*k] * x[*k];
                continue;
            }
            Law::V(k, _) => {
                let w = -z * x[*k];
                row[17] += w;
                row[21] += (-w).max(0.);
                if e.id == "drive_supply" {
                    row[22] = w
                }
                continue;
            }
            Law::Channel(a, m) => m.current(z, x[*a] - x[e.n]).0,
            Law::Buffer(u, r, lim) => u.at(s.t) * lim * (z / (r * lim)).tanh(),
            Law::Switch(a, b, r, t, threshold, w) => {
                let u = ((x[*a] - x[*b] - threshold) / w).tanh();
                0.5 * z * ((1. + u) / r + (1. - u) / t)
            }
            _ => {
                row[19] += e.law.storage(z);
                e.law.passive(z).unwrap().0
            }
        };
        let w = z * current;
        row[18] += w;
        match e.id.as_str() {
            "snub_r" => row[25] = w,
            "lo_channel" => row[13] = w,
            "hi_channel" => row[14] = w,
            "lo_body" => row[15] = w,
            "hi_body" => row[16] = w,
            _ => (),
        }
    }
    for &(a, b, m) in &c.mutual {
        row[19] += m * x[a] * x[b]
    }
    row
}
fn sample(v: &[Row], t: f64) -> Row {
    let j = v.partition_point(|r| r[0] < t);
    if j == 0 {
        return v[0];
    }
    if j == v.len() {
        return v[j - 1];
    }
    let (a, b) = (&v[j - 1], &v[j]);
    let k = (t - a[0]) / (b[0] - a[0]);
    std::array::from_fn(|i| a[i] + k * (b[i] - a[i]))
}
fn window(v: &[Row], a: f64, b: f64) -> Vec<Row> {
    let mut w = vec![sample(v, a)];
    w.extend(v.iter().filter(|r| r[0] > a && r[0] < b));
    w.push(sample(v, b));
    w
}
fn peak(v: &[Row], k: usize) -> f64 {
    v.iter().map(|r| r[k]).fold(f64::NEG_INFINITY, f64::max)
}
fn low(v: &[Row], k: usize) -> f64 {
    v.iter().map(|r| r[k]).fold(f64::INFINITY, f64::min)
}
fn crossing(v: &[Row], k: usize, x: f64, up: bool) -> Option<f64> {
    v.windows(2).find_map(|a| {
        let y = a[0][k];
        let z = a[1][k];
        if (up && y < x && x <= z) || (!up && z <= x && x < y) {
            Some(a[0][0] + (x - y) * (a[1][0] - a[0][0]) / (z - y))
        } else {
            None
        }
    })
}
fn event(v: &[Row], bus: f64, off: bool) -> Value {
    let mut sum = [0.; 26];
    let mut dv = 0f64;
    let mut di = 0f64;
    let mut qr = 0.;
    let mut ir = 0f64;
    let mut recovered = false;
    for z in v.windows(2) {
        let (x, y) = (&z[0], &z[1]);
        let h = y[0] - x[0];
        for i in 0..26 {
            sum[i] += (x[i] + y[i]) * h * 0.5
        }
        dv = dv.max((y[1] - x[1]).abs() / h);
        di = di.max((y[3] - x[3]).abs() / h);
        if !off && !recovered {
            if ir > 1e-6 && y[8] >= 0. {
                recovered = true
            }
            qr += ((-x[8]).max(0.) + (-y[8]).max(0.)) * 0.5 * h;
            ir = ir.max(-y[8])
        }
    }
    let end = v.last().unwrap();
    let u = end[19] - v[0][19];
    let residual = sum[17] - sum[18] - u;
    let lo = crossing(v, 1, 0.1 * bus, off);
    let hi = crossing(v, 1, 0.9 * bus, off);
    let delay = if off { lo } else { hi }.map(|t| t - v[0][0]);
    let duration = lo.zip(hi).map(|(a, b)| (a - b).abs());
    json!({"window_s":[v[0][0],end[0]],"snubber_j":sum[25],"device_j":sum[13]+sum[15],"high_j":sum[14]+sum[16],"diode_high_j":sum[16],"port_j":sum[20],"drive_j":sum[22],"source_net_j":sum[17],"returned_j":sum[21],"dissipated_j":sum[18],"delta_store_j":u,"balance_j":residual,"balance_rel":residual.abs()/(sum[18].abs()+u.abs()+sum[17].abs()).max(1e-18),"dt_s":duration,"delay_s":delay,"dv_v_s":dv,"di_a_s":di,"qrr_c":qr,"irr_a":ir})
}
fn fft(v: &[Row], a: f64, b: f64, k: usize, n: usize) -> Vec<f64> {
    let mut x: Vec<_> = (0..n)
        .map(|j| sample(v, a + (b - a) * j as f64 / n as f64)[k])
        .collect();
    let mean = x.iter().sum::<f64>() / n as f64;
    let mut y = vec![];
    for (j, w) in x.iter_mut().enumerate() {
        let h = 0.5 - 0.5 * (2. * PI * j as f64 / n as f64).cos();
        y.push(((*w - mean) * h, 0.))
    }
    crate::experiment::wave::fft(&mut y);
    y[..n / 2]
        .iter()
        .map(|(a, b)| 4. * a.hypot(*b) / n as f64)
        .collect()
}
fn spectrum(v: &[Row], off: f64, b: f64, c: f64, detail: bool) -> (Value, Option<f64>, f64) {
    let a = v[0][0];
    let stop = v.last().unwrap()[0];
    let n = 2048;
    let sw = fft(v, a, stop, 5, n);
    let current = fft(v, a, stop, 9, n);
    let hz = 1. / (stop - a);
    let s = off + 0.25 * (b - off);
    let ring = fft(v, s, b, 5, 512);
    let max_step = v.windows(2).map(|p| p[1][0] - p[0][0]).fold(0., f64::max);
    let band = (0.5 / max_step).min(n as f64 * hz / 2.);
    let pick = |y: &[f64], df: f64| {
        (2..y.len() - 1)
            .filter(|&j| j as f64 * df <= band)
            .max_by(|&i, &j| y[i].total_cmp(&y[j]))
    };
    let f = pick(&ring, 1. / (b - s))
        .filter(|&i| ring[i] > 1e-4)
        .map(|j| {
            let (x, y, z) = (ring[j - 1], ring[j], ring[j + 1]);
            let shift = if x - 2. * y + z < 0. {
                (0.5 * (x - z) / (x - 2. * y + z)).clamp(-0.5, 0.5)
            } else {
                0.
            };
            (j as f64 + shift) / (b - s)
        });
    let cm = sw
        .iter()
        .enumerate()
        .filter(|(i, _)| *i as f64 * hz <= band)
        .map(|(i, &y)| 2. * PI * hz * i as f64 * c * y)
        .fold(0., f64::max);
    let mut r = json!({"df_hz":hz,"band_screen_hz":band,"window":"linear resample / periodic Hann / remove DC / peak amplitude","n":n,"ring_window_s":[s,b],"ring_df_hz":1./(b-s),"cm_peak_bin_a":cm,"compliance":null});
    if detail {
        r["bins_hz_v_a"] = json!(
            (1..n / 2)
                .map(|j| [j as f64 * hz, sw[j], current[j]])
                .collect::<Vec<_>>()
        )
    }
    (r, f, cm)
}

pub(super) fn run(q: &Value, em: &Value) -> V {
    let d = deck(q, em)?;
    if q["op"] == "pulse_deck" {
        return Ok(d);
    }
    let circuit = Circuit::read(&d)?;
    let (states, numeric) = circuit.integrate(q)?;
    let v: Vec<_> = states.iter().map(|s| observe(&circuit, s)).collect();
    if v.iter().flatten().any(|x| !x.is_finite()) {
        return Err(invalid("nonfinite sample"));
    }
    let [_, a, b, c] = edge(q)?;
    let bus = pos(q, "bus_v")?;
    let turnoff = window(&v, a, b);
    let turnon = window(&v, b, c);
    let on = event(&turnon, bus, false);
    let off = event(&turnoff, bus, true);
    let summary = event(&v, bus, false);
    let complete = on["dt_s"].is_number() && off["dt_s"].is_number();
    let detail = q["detail"] == true;
    let ground = if q["stage"] == "pcb" {
        at(&d["parasitics"], "ground_f")?
    } else {
        0.
    };
    let (spectra, f, cm) = spectrum(&v, a, b, ground, detail);
    let gate_tail = window(&v, b + 0.6 * (c - b), c);
    let sw_tail = window(&v, a + 0.4 * (b - a), b);
    let cross = v.iter().map(|r| r[2].min(r[7])).fold(0., f64::max);
    let max = peak(&v, 1);
    let clamp = peak(&v, 23) >= 60.
        || peak(&v, 7) >= 20.
        || low(&v, 7) <= -20.
        || max >= 60.
        || peak(&v, 2) >= 20.
        || low(&v, 2) <= -20.;
    let stats = json!({"peak_v":max,"high_peak_v":peak(&v,23),"overshoot_v":(max-bus).max(0.),"gate_max_v":peak(&v,2),"gate_min_v":low(&v,2),"high_vgs_v":peak(&v,7),"gate_pp_v":peak(&gate_tail,2)-low(&gate_tail,2),"sw_pp_v":peak(&sw_tail,5)-low(&sw_tail,5),"ring_hz":f,"ig_a":peak(&v,4).max(-low(&v,4)),"id_a":peak(&v,3),"load_off_a":turnoff[0][6],"bounce_v":peak(&v,12).max(-low(&v,12)),"coincident_vgs_v":cross,"min_vdd_v":low(&v,10),"boot_max_v":peak(&v,11),"eon_j":on["device_j"],"eoff_j":off["device_j"],"ton_s":on["dt_s"],"toff_s":off["dt_s"],"qrr_c":on["qrr_c"],"irr_a":on["irr_a"],"dv_v_s":num(&on,"dv_v_s")?.max(num(&off,"dv_v_s")?),"di_a_s":num(&on,"di_a_s")?.max(num(&off,"di_a_s")?),"cm_bin_a":cm,"balance_rel":summary["balance_rel"],"record_snubber_j":summary["snubber_j"],"snubber_j":num(&on,"snubber_j")?+num(&off,"snubber_j")?});
    let key = hash(
        &json!([
            env!("CARGO_PKG_VERSION"),
            q,
            d["digest"],
            em["revision"],
            em["material"],
            d["parasitics"]
        ])
        .to_string(),
    );
    let mut out = json!({"ok":complete&&!clamp,"qualified":false,"key":key,"numeric":numeric,"metrics":stats,"outside_rating":clamp,"complete_edges":complete,"junction_c":null,"scope":"offline reduced model, typical curves and scenario package, no measured or EMC claim"});
    if !em.is_null() {
        out["revision"] = em["revision"].clone();
        out["pcb"] = d["parasitics"].clone()
    }
    if detail {
        out["events"] = json!({"off":off,"on":on,"total":summary});
        out["deck"] = d;
        out["columns"] = json!(CSV.split_whitespace().collect::<Vec<_>>());
        out["wave"] = json!(v);
        out["emi"] = spectra;
        if !em.is_null() {
            out["extraction"] = em.clone()
        }
    }
    Ok(out)
}
