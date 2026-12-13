//! Closed, dimensional input language. Unmodeled hard requirements stop compilation.
use super::*;
use crate::electric::ir::num;

pub fn keys(x: &Value, names: &str, path: &str) -> Res<()> {
    for k in x
        .as_object()
        .ok_or_else(|| format!("E_MISSING {path} object"))?
        .keys()
    {
        if !names.split_whitespace().any(|n| n == k) {
            return Err(format!("E_UNSUPPORTED {path}.{k}"));
        }
    }
    Ok(())
}
pub fn strings(x: &Value) -> Res<Vec<String>> {
    if x.is_null() {
        return Ok(vec![]);
    }
    x.as_array()
        .ok_or("E_ARGUMENT string list")?
        .iter()
        .map(|s| {
            s.as_str()
                .filter(|s| !s.is_empty())
                .map(str::to_owned)
                .ok_or_else(|| "E_ARGUMENT expected nonempty string".into())
        })
        .collect()
}
pub fn scalar(x: &Value, u: &str) -> Res<f64> {
    if x.is_null() {
        return Err(format!("E_MISSING quantity [{u}]"));
    }
    if let Some(s) = x.as_str()
        && !s.trim_end().replace('Ω', "Ohm").ends_with(u)
    {
        return Err(format!("E_UNIT {s} needs {u}"));
    }
    num(x, u)
}
pub fn interval(x: &Value, u: &str) -> Res<[f64; 2]> {
    if x.is_array() {
        if x.as_array().unwrap().len() != 2 {
            return Err("E_ARGUMENT interval [lo,hi]".into());
        }
        let a = scalar(&x[0], u)?;
        let b = scalar(&x[1], u)?;
        if a > b {
            return Err(format!("E_CONFLICT reversed {x}"));
        }
        Ok([a, b])
    } else {
        Ok([scalar(x, u)?; 2])
    }
}
fn band(x: &Value) -> Res<[f64; 2]> {
    let f = scalar(&x[0], "Hz")?;
    let db = scalar(&x[1], "dB")?;
    if x.as_array().is_none_or(|a| a.len() != 2)
        || !(0.01..=1e6).contains(&f)
        || !(0.0..=300.).contains(&db)
    {
        return Err("E_RANGE [Hz,dB]".into());
    }
    Ok([f, db])
}
pub fn count(x: &Value, default: usize, max: usize) -> Res<usize> {
    if x.is_null() {
        return Ok(default);
    }
    x.as_u64()
        .filter(|v| *v <= max as u64)
        .map(|v| v as usize)
        .ok_or_else(|| format!("E_RANGE integer 0..{max}"))
}
#[derive(Clone)]
pub struct Intent {
    pub raw: Value,
    pub kind: String,
    pub supply: f64,
    pub rail: f64,
    pub temp: f64,
    pub bias: f64,
    pub peak: f64,
    pub rs: f64,
    pub load: f64,
    pub gain: Option<[f64; 2]>,
    pub fc: Option<[f64; 2]>,
    pub dc: Option<[f64; 2]>,
    pub pass: Option<[f64; 2]>,
    pub stop: Option<[f64; 2]>,
    pub size: [f64; 2],
    pub layers: usize,
    pub rules: String,
    pub limits: BTreeMap<String, f64>,
    pub goals: Vec<String>,
    pub assumptions: Vec<String>,
}
pub const OBJECTIVES: &str =
    "parts bom proxy power margin accuracy area layers length vias rise drop preference";
impl Intent {
    pub fn parse(x: &Value) -> Res<Self> {
        keys(
            x,
            "version function input output supply rail pass stop temp hard objectives assumptions unknown board parts interfaces mcu tolerance series variables existing sourcing",
            "intent",
        )?;
        if x["version"] != 1 {
            return Err("E_UNSUPPORTED version (expected 1)".into());
        }
        let kind = x["function"].as_str().ok_or("E_MISSING function")?;
        let mcu = kind == "mcu";
        if !matches!(
            kind,
            "lowpass" | "conditioner" | "mcu" | "divider" | "amplifier"
        ) {
            return Err("E_UNSUPPORTED function".into());
        }
        let mut assumptions = strings(&x["assumptions"])?;
        if !strings(&x["unknown"])?.is_empty() {
            return Err(format!(
                "E_MISSING resolve {} or declare numeric assumptions",
                x["unknown"]
            ));
        }
        if !x["existing"].is_null() {
            return Err("E_UNSUPPORTED existing module composition".into());
        }
        if !x["variables"].is_null() {
            keys(&x["variables"], "resistance capacitance", "variables")?;
            for (k, u) in [("resistance", "Ohm"), ("capacitance", "F")] {
                if let Some(r) = x["variables"].get(k) {
                    interval(r, u)?;
                }
            }
        }
        let supply = scalar(&x["supply"], "V").map_err(|e| format!("{e} supply"))?;
        let rail = x
            .get("rail")
            .map(|v| scalar(v, "V"))
            .transpose()?
            .unwrap_or(supply);
        if rail > supply || rail <= 0. {
            return Err("E_CONFLICT only linear step-down, require supply >= rail > 0".into());
        }
        if supply > 5.5 || (supply * 1000. - (supply * 1000.).round()).abs() > 1e-7 {
            return Err("E_UNSUPPORTED supply up to 5.5 V in mV steps".into());
        }
        let temp = x
            .get("temp")
            .map(|v| scalar(v, "C"))
            .transpose()?
            .unwrap_or_else(|| {
                assumptions.push("25 C nominal".into());
                25.
            });
        if !(-40.0..=85.).contains(&temp) {
            return Err("E_UNSUPPORTED temperature scope".into());
        }
        let b = &x["board"];
        if !b.is_null() {
            keys(
                b,
                "size layers grid width gap edge via drill locations",
                "board",
            )?;
        }
        let size = if let Some(a) = b.get("size") {
            if a.as_array().is_none_or(|v| v.len() != 2) {
                return Err("E_RANGE size [width,height]".into());
            }
            [scalar(&a[0], "m")? * 1000., scalar(&a[1], "m")? * 1000.]
        } else {
            assumptions.push("44 x 32 mm board".into());
            [44., 32.]
        };
        if size.iter().any(|v| !(1.0..=150.).contains(v)) {
            return Err("E_RANGE PCB size".into());
        }
        let layers = count(&b["layers"], 2, 8)?;
        if !matches!(layers, 2 | 4) {
            return Err("E_UNSUPPORTED generated layers 2 or 4".into());
        }
        let mut rules = String::new();
        for (k, d) in [
            ("grid", 0.125),
            ("width", 0.2),
            ("gap", 0.2),
            ("edge", 0.4),
            ("via", 0.6),
            ("drill", 0.3),
        ] {
            let v = b
                .get(k)
                .map(|a| scalar(a, "m").map(|v| v * 1000.))
                .transpose()?
                .unwrap_or(d);
            if !(0.05..=5.).contains(&v) || (v * 1000. - (v * 1000.).round()).abs() > 1e-7 {
                return Err(format!("E_RANGE {k} manufacturing dimension"));
            }
            rules += &format!(" {k}={v:.3}mm");
        }
        if size
            .iter()
            .any(|v| (v * 1000. - (v * 1000.).round()).abs() > 1e-7)
        {
            return Err("E_RANGE board 1um resolution".into());
        }
        let mut limits = BTreeMap::new();
        if let Some(h) = x.get("hard") {
            for (k, v) in h.as_object().ok_or("E_ARGUMENT hard object")? {
                let unit = match k.as_str() {
                    "parts" | "vias" | "bom" => {
                        count(v, 0, 100000)?;
                        ""
                    }
                    "power" => "W",
                    "current" => "A",
                    "drop" => "V",
                    "rise" => "K",
                    "length" => "m",
                    "output_r" | "input_r" => "Ohm",
                    "resolution" | "accuracy" | "bandwidth" | "ripple" | "response" | "cost"
                    | "noise" | "efficiency" => {
                        return Err(format!("E_MISSING {k} full model or price"));
                    }
                    _ => return Err(format!("E_UNSUPPORTED hard.{k}")),
                };
                let value = scalar(v, unit)?;
                if value < 0. {
                    return Err(format!("E_CONFLICT negative {k}"));
                }
                limits.insert(k.clone(), value);
            }
        }
        let mut goals = strings(&x["objectives"])?;
        if goals.is_empty() {
            goals = vec![
                "parts".into(),
                "bom".into(),
                "preference".into(),
                if mcu { "length" } else { "margin" }.into(),
            ]
        }
        for k in &goals {
            if !OBJECTIVES.split_whitespace().any(|s| s == k) {
                return Err(format!("E_UNSUPPORTED objective {k}"));
            }
        }
        if let Some(p) = x.get("parts") {
            keys(
                p,
                "prefer used forbid allow packages lifecycle require exclude catalog reference",
                "parts",
            )?;
            for (key, v) in p.as_object().unwrap() {
                if key == "reference" {
                    if !v.is_string() || kind != "conditioner" {
                        return Err("E_ARGUMENT reference part".into());
                    }
                } else if key == "catalog" {
                    if v != "qualified" {
                        return Err("E_ARGUMENT unknown catalog".into());
                    }
                } else if key != "require" {
                    strings(v)?;
                } else {
                    for a in v.as_object().ok_or("E_ARGUMENT require object")?.values() {
                        interval(a, "")?;
                    }
                }
            }
        }
        if let Some(s) = x.get("series") {
            electric::synth::preferred(s.as_str().ok_or("E_ARGUMENT series")?)?;
        }
        assumptions.push("Nominal low-frequency linear response. No die temperature, process, saturation or aging model.".into());
        assumptions.push("Cu barrel 20 um, er 4.2, ideal reference for line extraction, thermal h=10 W/m2K each side".into());
        if mcu {
            assumptions.push(
                "MCU 10 mA scenario, bus 100 pF and 1 us, POR or flash boot, firmware unverified"
                    .into(),
            );
        }
        let mut r = Self {
            raw: x.clone(),
            kind: kind.into(),
            supply,
            rail,
            temp,
            bias: 0.,
            peak: 0.,
            rs: 0.,
            load: 0.,
            gain: None,
            fc: None,
            dc: None,
            pass: None,
            stop: None,
            size,
            layers,
            rules,
            limits,
            goals,
            assumptions,
        };
        if mcu {
            if ["pass", "stop", "input", "output", "tolerance"]
                .iter()
                .any(|k| x.get(*k).is_some())
            {
                return Err("E_UNSUPPORTED analog requirement on MCU".into());
            }
            keys(
                &x["interfaces"],
                "uart spi i2c gpio adc pwm irq debug clock led reserved fixed boot",
                "interfaces",
            )?;
            if x["mcu"].is_null() {
                return Err("E_MISSING mcu".into());
            }
            return Ok(r);
        }
        if x.get("mcu").is_some() || x.get("interfaces").is_some() {
            return Err("E_UNSUPPORTED MCU requirement on analog".into());
        }
        let a = &x["input"];
        let o = &x["output"];
        keys(a, "bias peak resistance signal", "input")?;
        keys(o, "load gain cutoff bias", "output")?;
        if a.get("signal").is_some() && a["signal"] != "sine" {
            return Err("E_UNSUPPORTED input.signal".into());
        }
        r.bias = scalar(&a["bias"], "V")?;
        r.peak = scalar(&a["peak"], "V")?;
        r.rs = scalar(&a["resistance"], "Ohm")?;
        r.load = scalar(&o["load"], "Ohm")?;
        if r.peak <= 0.
            || r.bias - r.peak < 0.
            || r.bias + r.peak > rail
            || r.rs < 0.
            || r.load <= 0.
        {
            return Err("E_CONFLICT input envelope outside rail or invalid impedance".into());
        }
        r.gain = o.get("gain").map(|v| interval(v, "")).transpose()?;
        r.fc = o.get("cutoff").map(|v| interval(v, "Hz")).transpose()?;
        r.dc = o.get("bias").map(|v| interval(v, "V")).transpose()?;
        if r.fc.is_some_and(|[a, b]| a < 0.01 || b > 1e6) {
            return Err("E_RANGE cutoff".into());
        }
        r.pass = x.get("pass").map(band).transpose()?;
        r.stop = x.get("stop").map(band).transpose()?;
        if kind == "lowpass" && (r.pass.is_none() || r.stop.is_none()) {
            return Err("E_MISSING pass and stop masks".into());
        }
        if kind == "conditioner" && (r.gain.is_none() || r.fc.is_none() || r.dc.is_none()) {
            return Err("E_MISSING output.gain, bias and cutoff intervals".into());
        }
        if matches!(kind, "divider" | "amplifier") && r.gain.is_none() {
            return Err("E_MISSING output.gain interval".into());
        }
        if let (Some([a, b]), Some([c, d])) = (r.pass, r.stop)
            && a >= c
            && b < d
        {
            return Err("E_CONFLICT overlapping pass/stop masks".into());
        }
        if let Some([a, b]) = r.dc
            && (b < 0. || a > rail)
        {
            return Err("E_CONFLICT output bias outside supply".into());
        }
        if let Some(v) = x.get("tolerance")
            && !matches!(v.as_str(), Some("corners" | "report"))
        {
            return Err("E_UNSUPPORTED tolerance".into());
        }
        Ok(r)
    }
    pub fn freq(&self) -> f64 {
        self.pass.map_or_else(
            || self.fc.map_or(100., |[a, b]| (a * b).sqrt() * 0.5),
            |p| p[0],
        )
    }
    pub fn graph(&self) -> Value {
        let mut nodes = vec![];
        let mut edges = vec![];
        let mut push = |role: &str, from: &str, flow: &str, req: &str, domain: Value| {
            nodes.push(json!({"id":role,"requires":req,"contract":domain,"cost":"parts,unique_mpn","check":if flow=="energy"{"ERC,DC,PI"}else if flow=="control"{"mux,ERC"}else{"DC,AC,tran"}}));
            if !from.is_empty() {
                edges.push(json!([from, role, flow]))
            }
        };
        push(
            "supply",
            "",
            "energy",
            "supply",
            json!({"out_v":self.supply}),
        );
        push(
            "rail",
            "supply",
            "energy",
            "rail",
            json!({"input_v":self.supply,"out_v":self.rail,"convert":self.rail!=self.supply,"max_a":self.limits.get("current")}),
        );
        if self.kind == "mcu" {
            push("mcu", "rail", "energy", "mcu", self.raw["mcu"].clone());
            for (k, v) in self.raw["interfaces"].as_object().unwrap() {
                push(k, "mcu", "control", "interfaces", v.clone())
            }
        } else {
            push("sensor", "", "signal", "input", self.raw["input"].clone());
            let mut prev = "sensor";
            if matches!(self.kind.as_str(), "conditioner" | "amplifier") {
                push(
                    "reference",
                    "rail",
                    "energy",
                    "output.bias",
                    json!({"target_v":self.bias}),
                );
                push("gain", prev, "signal", "output.gain", json!(self.gain));
                prev = "gain";
            }
            if !matches!(self.kind.as_str(), "divider" | "amplifier") {
                push(
                    "lowpass",
                    prev,
                    "signal",
                    "pass,stop,output.cutoff",
                    json!([self.pass, self.stop, self.fc]),
                );
                prev = "lowpass";
            }
            push(
                "output",
                prev,
                "signal",
                "output",
                self.raw["output"].clone(),
            );
            if matches!(self.kind.as_str(), "conditioner" | "amplifier") {
                edges.push(json!(["reference", "gain", "signal"]));
                edges.push(json!(["rail", "gain", "energy"]))
            }
        }
        json!({"nodes":nodes,"edges":edges,"hard":self.raw["hard"],"objectives":self.goals,"assumptions":self.assumptions})
    }
}
