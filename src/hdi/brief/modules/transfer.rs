//! Terminal-to-terminal measurements from the expanded, sealed BOM.
//! No client-supplied model, simulation branches, ratings or pass flags.
use super::*;
use crate::{electric, erc::Role};
use electric::board::{branches, model};
use std::collections::BTreeMap;
mod dissipation;
mod endpoints;
mod feed;
pub(in crate::hdi) mod screen;
pub(in crate::hdi) mod shunt;
mod supply;

#[derive(Deserialize, Default, PartialEq)]
#[serde(rename_all = "snake_case")]
enum Tolerance {
    #[default]
    Nominal,
    Corners,
    Interval,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Transfer {
    input: String,
    bias_v: f64,
    source_ohm: f64,
    #[serde(default)]
    drives: BTreeMap<String, Drive>,
    #[serde(default)]
    tolerance: Tolerance,
    outputs: BTreeMap<String, Target>,
}

#[derive(Deserialize, Clone, Copy)]
#[serde(deny_unknown_fields)]
struct Drive {
    bias_v: f64,
    source_ohm: f64,
    #[serde(default)]
    ac_ratio: f64,
}

impl Transfer {
    fn driven(&self, net: &str) -> bool {
        net == self.input || self.drives.contains_key(net)
    }

    fn inputs(&self) -> impl Iterator<Item = &String> {
        std::iter::once(&self.input).chain(self.drives.keys())
    }

    fn current(&self, net: &str) -> String {
        if net == self.input {
            "i:@series".to_owned()
        } else {
            format!("i:@series/{net}")
        }
    }

    fn report_inputs(&self, dc: &Value) -> V {
        let mut ports = json!({});
        for net in self.inputs() {
            let row = self.drives.get(net).copied().unwrap_or(Drive {
                bias_v: self.bias_v,
                source_ohm: self.source_ohm,
                ac_ratio: 1.,
            });
            let metrics = &dc["metrics"];
            let terminal = number(metrics, &format!("v:{net}"))?;
            let injection = number(metrics, &self.current(net))?;
            ports[net] = json!({"terminal_v":display(terminal)?,"injected_a":display(injection)?,
                               "bias_v":row.bias_v,"source_ohm":row.source_ohm,"ac_ratio":row.ac_ratio});
        }
        Ok(json!({"reference":self.input,"ports":ports,
            "scope":"Simultaneous Thevenin drives to GND. Positive DC current enters the board. Signed AC ratios relative to the unloaded reference source."}))
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Target {
    load_ohm: f64,
    dc_v: [f64; 2],
    #[serde(default)]
    ac: Vec<Band>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Band {
    hz: f64,
    gain_db: [f64; 2],
}

fn valid(ok: bool, msg: &str) -> Res<()> {
    if ok {
        Ok(())
    } else {
        Err(format!("E_MODULE_MODEL {msg}"))
    }
}

fn validate(t: &Transfer) -> Res<()> {
    valid(
        t.input != "GND" && t.source_ohm > 0. && !t.outputs.is_empty(),
        "expected input, positive source resistance and at least one output",
    )?;
    for (net, drive) in &t.drives {
        if net == "GND"
            || net == &t.input
            || drive.source_ohm <= 0.
            || !drive.source_ohm.is_finite()
            || !drive.bias_v.is_finite()
            || !drive.ac_ratio.is_finite()
        {
            return Err(format!(
                "E_MODULE_MODEL net={net} additional drive needs a distinct signal and positive finite source_ohm, finite bias_v and signed ac_ratio"
            ));
        }
    }
    let mut hz = Set::new();
    for (net, target) in &t.outputs {
        let [lo, hi] = target.dc_v;
        if t.driven(net) || net == "GND" || target.load_ohm <= 0. || lo > hi {
            return Err(format!(
                "E_MODULE_MODEL net={net} distinct signal ports, positive load resistance and ordered DC limits"
            ));
        }
        let mut last = 0.;
        for band in &target.ac {
            if band.hz <= last || band.gain_db[0] > band.gain_db[1] {
                return Err(format!(
                    "E_MODULE_MODEL net={net} increasing positive frequencies and ordered gain limits"
                ));
            }
            hz.insert(band.hz.to_bits());
            valid(
                hz.len() <= 16,
                "at most 16 distinct frequencies across outputs",
            )?;
            last = band.hz;
        }
    }
    Ok(())
}

fn circuit(
    ir: &Value,
    t: Option<&Transfer>,
    loads: &supply::Loads,
) -> Res<(Value, BTreeMap<String, f64>)> {
    let mut tolerances = BTreeMap::new();
    let mut devices = json!({});
    let mut parts = Vec::new();
    let mut ports = Set::new();
    let mut supplies = Map::new();
    let mut ratings = vec![];
    let mut required = vec![];
    for (key, role) in parse::<Vec<(String, String)>>(&ir["roles"])? {
        let (id, pad) = key.split_once('.').ok_or("E_MODULE_MODEL terminal")?;
        let pad = pad
            .parse::<u64>()
            .map_err(|_| "E_MODULE_MODEL pad number")?;
        let pin = ir["bom"][id]["pins"]
            .as_object()
            .and_then(|p| p.values().find(|v| v["pad"] == pad))
            .ok_or("E_MODULE_MODEL absent pad")?;
        let net = text(pin, "net")?;
        match Role::parse(&role)? {
            Role::Source(mv) if net != "GND" => {
                let v = f64::from(mv) / 1000.;
                valid(supplies.insert(net, v).is_none(), "repeated supply")?;
                parts.push(json!({"id":format!("@rail/{net}"),"type":"V","p":net,"n":"GND","value":v,"supply":true}));
            }
            Role::Ground if net == "GND" => (),
            Role::Output if t.is_some_and(|s| s.driven(net)) => (),
            _ => {
                return Err(format!(
                    "E_MODULE_MODEL terminal={key} net={net} unmodelled driver or role"
                ));
            }
        }
    }
    let modes = dissipation::Book::read()?;
    let analog = assembly::Book::read("analog", "AnalogParts/1")?;
    for (id, row) in ir["bom"].as_object().ok_or("E_MODULE_MODEL BOM")? {
        let mpn = text(row, "mpn")?;
        let card = crate::catalog::load(mpn, false)?;
        valid(row["sha256"] == card.digest, "stale electrical pin map")?;
        let net = |name: &str| -> Res<&str> { text(&row["pins"][name], "net") };
        if card.raw["parameters"]["type"] == "connector" {
            for (label, _) in &card.pins {
                ports.insert(net(label)?);
            }
            continue;
        }
        let model = model(mpn)?
            .ok_or_else(|| format!("E_MODULE_MODEL terminal={id} no behavioral model for {mpn}"))?;
        devices[mpn] = json!({"device":card.digest,"model":model["sha256"],"level":model["level"],"scope":model["scope"]});
        let pins = &card.pins;
        let mut outputs = vec![];
        for (label, role) in pins {
            let pin_net = net(label)?;
            if *role == Role::Nc {
                if pin_net != "-" {
                    return Err(format!(
                        "E_MODULE_NET terminal={id}.{label} net={pin_net} must be NC"
                    ));
                }
                continue;
            }
            if pin_net == "-" || (*role == Role::Output && t.is_some_and(|s| s.driven(pin_net))) {
                return Err(format!(
                    "E_MODULE_MODEL terminal={id}.{label} unusable fixture connection on {pin_net}"
                ));
            }
            if let Role::Source(mv) = role {
                if pin_net == "GND" || supplies.insert(pin_net, f64::from(*mv) / 1000.).is_some() {
                    return Err(format!(
                        "E_MODULE_POWER terminal={id}.{label} net={pin_net} conflicting regulated output"
                    ));
                }
                outputs.push((pin_net, *mv));
            }
        }
        let descriptor = card.package.as_bytes();
        if pins.len() == 2
            && descriptor.len() == 5
            && descriptor[1..].iter().all(u8::is_ascii_digit)
            && matches!(descriptor[0], b'R' | b'C')
            && pins.iter().all(|(_, role)| *role == Role::Passive)
        {
            let kind = &card.package[..1];
            let value = &card.raw["parameters"]["value"];
            let params = &model["parameters"];
            valid(
                value.is_string() && *value == params["nominal"],
                "nominal device/model mismatch",
            )?;
            if t.is_some_and(|s| s.tolerance != Tolerance::Nominal) {
                let tol = params["tolerance"]
                    .as_f64()
                    .filter(|x| *x > 0. && *x < 1.)
                    .ok_or_else(|| {
                        format!("E_MODULE_MODEL terminal={id} no initial tolerance for {mpn}")
                    })?;
                tolerances.insert(id.clone(), tol);
            }
            let mut p = json!({"id":id,"mpn":mpn,"p":net(&pins[0].0)?,"n":net(&pins[1].0)?,"type":kind,"value":value});
            for k in ["rated_v", "rated_w"] {
                if let Some(limit) = params.get(k) {
                    p[k] = limit.clone();
                }
            }
            modes.bind(&card, &model, &mut devices[mpn], &mut p)?;
            if let Some(other) = analog.parts.get(mpn)
                && let Some(w) = other.limits["rated_w_70c"].as_f64()
                && let Some(old) = p["rated_w"].as_f64()
                && w != old
            {
                ratings.push(json!({"id":id,"model_w":old,"assembly_w_70c":w,"qualified":false}));
                p["rated_w"] = json!(old.min(w));
            }
            parts.push(p);
        } else {
            let stages = branches(id, mpn, &model, net)
                .map_err(|e| format!("E_MODULE_MODEL terminal={id} {mpn} {e}"))?;
            let rails = pins
                .iter()
                .filter(|(_, role)| *role == Role::PowerIn)
                .map(|(pin, _)| net(pin))
                .collect::<Res<Vec<_>>>()?;
            if !outputs.is_empty() {
                supply::regulator(id, &stages, &outputs, &rails)?;
                parts.extend(stages);
                continue;
            }
            if stages.is_empty()
                || !stages
                    .iter()
                    .all(|p| matches!(p["type"].as_str(), Some("amp" | "load")))
            {
                return Err(format!(
                    "E_MODULE_MODEL terminal={id} unsupported transfer model {mpn}"
                ));
            }
            for p in &stages {
                if p["type"] == "amp" {
                    valid(
                        rails.len() == 1 && p["n"] == "GND" && p["min_v"] == 0.,
                        "single-supply amplifier with grounded return",
                    )?;
                    required.push((id, rails[0], number(p, "max_v")?, text(p, "id")?.to_owned()));
                }
            }
            parts.extend(stages);
        }
    }
    valid(
        ports.contains("GND"),
        "external measurement needs connector ground",
    )?;
    // Resolve after walking the entire BOM. A regulator may sort after its loads.
    let mut sourced = Map::<&str, Vec<String>>::new();
    for (id, net, volts, amp) in required {
        sourced.entry(net).or_default().push(amp);
        if supplies.get(net) != Some(&volts) {
            return Err(format!(
                "E_MODULE_MODEL terminal={id} amplifier model needs grounded return and {volts} V rail"
            ));
        }
    }
    supply::account(&mut parts, sourced)?;
    // Signal-dependent demand must enter the KCL of any private,
    // resistively fed input. Bind the device window into every DC solve.
    if t.is_some() {
        for part in parts.iter_mut().filter(|p| p["type"] == "ldo") {
            if !supplies.contains_key(text(part, "cp")?) {
                let card = crate::catalog::load(text(part, "mpn")?, false)?;
                part["input_range_mv"] = card.raw["supply_mv"].clone();
            }
        }
    }
    supply::drive(&mut parts, &ports, loads)?;
    if let Some(t) = t {
        for signal in t.inputs().chain(t.outputs.keys()) {
            if !ports.contains(signal.as_str()) || supplies.contains_key(signal.as_str()) {
                return Err(format!(
                    "E_MODULE_MODEL net={signal} expected connector signal"
                ));
            }
        }
        parts.push(json!(["@stimulus","V","@source","GND",t.bias_v,{"ac":1}]));
        parts.push(json!(["@series", "R", "@source", t.input, t.source_ohm]));
        // Fixture nodes are outside the physical BOM. The primary source
        // stays at one AC volt, including with a negative secondary drive.
        for (net, drive) in &t.drives {
            let node = format!("@source/{net}");
            parts.push(json!([format!("@stimulus/{net}"),"V",node,"GND",drive.bias_v,{"ac":drive.ac_ratio}]));
            parts.push(json!([
                format!("@series/{net}"),
                "R",
                node,
                net,
                drive.source_ohm
            ]));
        }
        for (net, target) in &t.outputs {
            let id = if t.outputs.len() == 1 {
                "@load".to_owned()
            } else {
                format!("@terminal/{net}")
            };
            parts.push(json!([id, "R", net, "GND", target.load_ohm]));
        }
    }
    Ok((
        json!({"ground":"GND","parts":parts,"devices":devices,"conflicts":ratings}),
        tolerances,
    ))
}

fn rating_error(m: &Value, c: &Value) -> String {
    let metric = c["metric"].as_str().unwrap_or("unknown");
    let id = metric.split_once(':').map_or("fixture", |(_, id)| id);
    let note = if metric.starts_with("power_w:") {
        dissipation::basis(m, id)
    } else {
        ""
    };
    format!(
        "E_MODULE_LIMIT terminal={id} {metric}={} outside {}{note}",
        c["actual"], c["range"]
    )
}

fn solve(
    m: &Value,
    q: &Value,
    plan: &electric::corners::Observations,
) -> Res<(Value, Vec<(f64, f64)>)> {
    let (dc, ac) = plan.nominal(m, q, "@source").map_err(|e| {
        if e.starts_with("E_BUDGET")
            || e.starts_with("E_TIMEOUT")
            || e.starts_with("E_MODULE_LIMIT")
        {
            e
        } else {
            format!("E_MODULE_MODEL fixture analysis {e}")
        }
    })?;
    if dc["status"] != "pass" {
        return Err(rating_error(m, &dc["checks"][0]));
    }
    Ok((dc, ac))
}

// Stabilize serialized measurements only after the unrounded comparison.
fn display(x: f64) -> Res<f64> {
    if x == 0. {
        Ok(0.)
    } else {
        Ok(persisted_excitation(x.abs())?.copysign(x))
    }
}

pub(in crate::hdi) fn summary(t: &Value) -> Value {
    let mut out = json!({"status":t["status"],"rating_conflicts":t["rating_conflicts"].as_array().map(Vec::len)});
    for key in [
        "output",
        "outputs",
        "fixture_solves",
        "drives",
        "dc_v",
        "ac",
        "rails",
        "dc_p70",
    ] {
        if let Some(value) = t.get(key) {
            out[key] = value.clone();
        }
    }
    if let Some(feeds) = t["series_feeds"].as_object() {
        for (input, f) in feeds {
            out["series_feeds"][input] =
                json!({"input_range_v":f["input_range_v"],"loss_w":f["loss_w"]});
        }
    }
    if let Some(c) = t.get("corners") {
        out["corners"] = endpoints::summary(c);
    }
    out
}

fn check(net: &str, measure: &str, value: f64, [lo, hi]: [f64; 2]) -> Res<()> {
    if !(lo..=hi).contains(&value) {
        return Err(format!(
            "E_MODULE_LIMIT net={net} {measure}={value} outside [{lo},{hi}]"
        ));
    }
    Ok(())
}

pub(in crate::hdi) fn apply(spec: &mut Value, raw: &Value) -> Res<()> {
    valid(
        spec["op"] == "module_assembly",
        "electrical fixture requires a module assembly",
    )?;
    let mut fixture = raw.clone();
    let screen = fixture
        .as_object_mut()
        .and_then(|o| o.remove("rail_screen"));
    let (signal, loads) = supply::fixture(&fixture)?;
    let (m, tolerances) = circuit(&spec["composition"]["ir"], signal.as_ref(), &loads)?;
    let mut select = supply::measures(&m)?;
    let regulated = !select.is_empty();
    let banks = feed::identify(&spec["composition"]["ir"], &m, &mut select)?;
    if regulated && banks.is_empty() {
        // No ideal output without its physical input, ground, ties and bypass parts.
        super::physical::assemble(spec)?;
    }
    let mut plan = electric::corners::Observations::default();
    if let Some(t) = &signal {
        for (net, target) in &t.outputs {
            select.push(format!("v:{net}"));
            plan.add(net, target.ac.iter().map(|b| b.hz));
        }
    }
    if screen.is_some() {
        valid(regulated, "rail_screen requires a regulated supply")?;
        for part in m["parts"].as_array().ok_or("E_MODULE_MODEL components")? {
            if matches!(part["type"].as_str(), Some("R" | "amp")) {
                let id = text(part, "id")?;
                select.extend([format!("i:{id}"), format!("w:{id}")]);
            }
        }
    }
    if let Some(t) = &signal {
        for net in t.inputs() {
            if !t.drives.is_empty() {
                select.push(format!("v:{net}"));
            }
            if screen.is_some() || !t.drives.is_empty() {
                select.push(t.current(net));
            }
        }
    }
    if !banks.is_empty() {
        let mut seen = Set::new();
        select.retain(|metric| seen.insert(metric.clone()));
    }
    let limits = dissipation::select(&m, &mut select)?;
    let (dc, ac) = solve(&m, &json!({"op":"dc","select":select}), &plan)?;
    spec["electrical"] = raw.clone();
    spec["transfer"] = json!({"status":"conditional","devices":m["devices"],"rating_conflicts":m["conflicts"],"eir_sha256":dc["trace"]["input"]});
    dissipation::report(&limits, &dc, &mut spec["transfer"])?;
    if regulated {
        let report = &mut spec["transfer"];
        report["rails"] = supply::report(&m, &loads, &dc)?;
        report["rail_scope"] = json!(
            "Nominal DC at 25 C, fixed setpoints, explicit loads and positive amplifier output current only. No PCB drops, tolerance of active devices, effective capacitance, transient, stability or thermal qualification."
        );
    }
    if !banks.is_empty() {
        spec["transfer"]["series_feeds"] = feed::report(&banks, spec, &dc)?;
        super::physical::assemble(spec)?;
    }
    if let Some(raw) = screen {
        spec["transfer"]["rail_screen"] =
            screen::derive(spec, &raw, &m, &dc, &loads, signal.as_ref())?;
    }
    let Some(t) = &signal else {
        spec["transfer"]["scope"] = spec["transfer"]["rail_scope"].clone();
        return Ok(());
    };
    let result = &mut spec["transfer"];
    let grouped = raw.get("outputs").is_some();
    for ((net, target), columns) in t.outputs.iter().zip(&plan.ranges) {
        let bias = number(&dc["metrics"], &format!("v:{net}"))?;
        check(net, "dc_v", bias, target.dc_v)?;
        let mut curve = Vec::with_capacity(target.ac.len());
        for (band, &(gain, phase)) in target.ac.iter().zip(&ac[columns.clone()]) {
            let f = band.hz;
            check(net, &format!("gain_db@{f}Hz"), gain, band.gain_db)?;
            curve.push(json!({"hz":f,"gain_db":display(gain)?,"phase_deg":display(phase)?}));
        }
        let row = if grouped {
            &mut result["outputs"][net]
        } else {
            result["output"] = json!(net);
            &mut *result
        };
        row["dc_v"] = json!(display(bias)?);
        row["ac"] = json!(curve);
    }
    if !t.drives.is_empty() {
        result["drives"] = t.report_inputs(&dc)?;
    }
    if grouped {
        result["fixture_solves"] = json!({"dc":1,"ac":plan.frequencies()});
    }
    result["scope"] = json!(
        "Nominal DC bias and small-signal voltage transfer from the source at 25 C. Other passive connector pins open. No PCB parasitics, dynamic amplifier response, tolerance or hardware qualification."
    );
    if t.tolerance != Tolerance::Nominal {
        let result = &mut spec["transfer"];
        result["corners"] = endpoints::measure(&m, t, &tolerances, &plan, grouped)?;
        result["scope"] = if t.tolerance == Tolerance::Interval {
            json!(
                "DC ratings and small-signal voltage transfer over the initial R/C ranges at 25 C. Constant fixture, rails and active models. Numerical model only. No board parasitics, drift or hardware qualification."
            )
        } else {
            json!(
                "DC ratings and small-signal transfer at nominal and initial R/C endpoints at 25 C. Other passive connector pins open. Fixed source, load, rails and active models. No board parasitics, drift, interior bounds or hardware qualification."
            )
        };
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn request(example: &str, input: &str) -> Value {
        let path = format!("examples/composition/{example}.json");
        let mut q: Value = serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap();
        let b = &mut q["brief"];
        b["stage"] = json!("compile");
        b["electrical"] = json!({"input":input,"output":"OUT","bias_v":1.,"source_ohm":50.,
            "load_ohm":100000.,"dc_v":[0.1,2.1],"ac":[{"hz":1000.,"gain_db":[-20.,6.1]}]});
        q
    }
    fn compile(q: &Value) -> V {
        Ok(crate::hdi::brief::run(&q["brief"], None)?["spec"].clone())
    }

    #[test]
    fn signed_drives_share_the_loaded_network_and_the_reference() {
        let mut q = tapped();
        q["brief"]["electrical"] = json!({
            "input":"IN","source_ohm":1000.,"bias_v":1.,
            "drives":{"B":{"source_ohm":1000.,"bias_v":0.}},
            "output":"A","load_ohm":1000.,"dc_v":[0.24,0.26],
            "ac":[{"hz":800.,"gain_db":[-22.,-5.]}]
        });
        for (ratio, gain) in [(None, 0.25_f64), (Some(1.), 0.5), (Some(-0.5), 0.125)] {
            if let Some(r) = ratio {
                q["brief"]["electrical"]["drives"]["B"]["ac_ratio"] = json!(r);
            }
            let d = compile(&q).unwrap();
            let report = &d["transfer"];
            let ports = &report["drives"]["ports"];
            assert_eq!(report["drives"]["reference"], "IN");
            for (net, v, i) in [("IN", 0.625, 0.000375), ("B", 0.125, -0.000125)] {
                assert!((number(&ports[net], "terminal_v").unwrap() - v).abs() < 1e-9);
                assert!((number(&ports[net], "injected_a").unwrap() - i).abs() < 1e-12);
            }
            assert!((number(report, "dc_v").unwrap() - 0.25).abs() < 1e-10);
            assert!(
                (number(&report["ac"][0], "gain_db").unwrap() - 20. * gain.log10()).abs() < 1e-8
            );
            assert_eq!(summary(report)["drives"], report["drives"]);
        }
        let mut corners = q.clone();
        corners["brief"]["electrical"]["tolerance"] = json!("interval");
        let d = compile(&corners).unwrap();
        assert!(d["transfer"]["corners"]["interval"].is_object());
        q["brief"]["electrical"]["drives"]["B"]["ac_ratio"] = json!(-1.);
        assert!(compile(&q).unwrap_err().contains("E_MODULE_LIMIT"));
    }

    #[test]
    fn auxiliary_source_cannot_alias_or_inject_an_internal_model() {
        let mut q = tapped();
        let d = json!({"bias_v":1.0,"source_ohm":100.});
        for drivers in [
            json!({}),
            json!({"A":d}),
            json!({"GND":d}),
            json!({"IN":d}),
            json!({"X":d}),
            json!({"B":{"source_ohm":0.,"bias_v":1.}}),
            json!({"B":{"bias_v":1.,"source_ohm":100.,"current_a":0.}}),
        ] {
            q["brief"]["electrical"]["drives"] = drivers;
            assert!(compile(&q).unwrap_err().contains("E_MODULE_MODEL"));
        }
    }

    fn tapped() -> Value {
        let mut q = request("ladder", "IN");
        q["brief"]["instances"] = json!([
            {"id":"J1","mpn":"TSW-102-07-G-D","bind":{"P1":"IN","P2":"A","P3":"B","P4":"GND"}},
            {"id":"R1","mpn":"CRCW08051K00FKEA","bind":{"1":"IN","2":"A"}},
            {"id":"R2","mpn":"CRCW08051K00FKEA","bind":{"1":"A","2":"B"}}
        ]);
        q["brief"]["electrical"] = json!({"input":"IN","bias_v":1.,"source_ohm":50.,"tolerance":"interval",
        "outputs":{
            "B":{"load_ohm":1000.,"dc_v":[0.18,0.21],"ac":[{"hz":100.,"gain_db":[-15.,-13.]},{"hz":1000.,"gain_db":[-15.,-13.]}]},
            "A":{"load_ohm":1000.,"dc_v":[0.37,0.41],"ac":[{"hz":1000.,"gain_db":[-9.,-7.]},{"hz":2000.,"gain_db":[-9.,-7.]}]}
        }});
        q
    }

    #[test]
    fn shared_equations_account_for_the_second_load_and_frequency_overlap() {
        let q = tapped();
        let spec = compile(&q).unwrap();
        let tr = &spec["transfer"];
        let a = 1.0_f64 / (1. + 1050. * (1. / 1000. + 1. / 2000.));
        for (net, dc) in [("A", a), ("B", a / 2.)] {
            let sample = &tr["outputs"][net];
            assert!((sample["dc_v"].as_f64().unwrap() - dc).abs() < 1e-10);
            for (row, band) in sample["ac"].as_array().unwrap().iter().zip(
                q["brief"]["electrical"]["outputs"][net]["ac"]
                    .as_array()
                    .unwrap(),
            ) {
                assert_eq!(row["hz"], band["hz"]);
                assert!((row["gain_db"].as_f64().unwrap() - 20. * dc.log10()).abs() < 1e-10);
            }
            assert_eq!(
                tr["corners"]["interval"]["ac"][net]
                    .as_array()
                    .unwrap()
                    .len(),
                2
            );
        }
        assert_eq!(tr["fixture_solves"], json!({"ac":3,"dc":1}));
        assert_eq!(tr["corners"]["vertices"], 4);
        assert_eq!(tr["corners"]["dc_solves"], 4);
        assert_eq!(tr["corners"]["ac_solves"], 12);
        let mut changed = q.clone();
        changed["brief"]["electrical"]["outputs"]["B"]["load_ohm"] = json!(100.);
        assert!(compile(&changed).unwrap_err().contains("net=A dc_v"));
        let mut bad = q;
        bad["brief"]["electrical"]["outputs"]["B"]["ac"][1]["gain_db"] = json!([-7., 0.]);
        assert!(compile(&bad).unwrap_err().contains("net=B gain_db@1000Hz"));
    }

    #[test]
    fn invalid_fixture_ports_and_ambiguous_shorthand_are_rejected() {
        for net in ["IN", "GND", "ABSENT"] {
            let mut q = tapped();
            let targets = &mut q["brief"]["electrical"]["outputs"];
            targets[net] = targets["A"].take();
            targets.as_object_mut().unwrap().remove("A");
            let err = compile(&q).unwrap_err();
            assert!(
                err.starts_with("E_MODULE_MODEL") && err.contains(&format!("net={net}")),
                "{err}"
            );
        }
        let mut q = tapped();
        q["brief"]["electrical"]["output"] = json!("A");
        assert!(compile(&q).unwrap_err().contains("output or outputs"));
        let mut q = tapped();
        q["brief"]["electrical"]["outputs"]["B"]["load_ohm"] = json!(0.);
        assert!(compile(&q).unwrap_err().contains("net=B"));
        let mut q = tapped();
        q["brief"]["electrical"]["outputs"]["A"]["ac"] = Value::Array(
            (1..=16)
                .map(|hz| json!({"hz":hz,"gain_db":[-9.,-7.]}))
                .collect(),
        );
        assert!(compile(&q).unwrap_err().contains("16 distinct"));
    }

    #[test]
    fn passive_ladder_uses_bom_and_loaded_terminal_divider() {
        let mut q = request("ladder", "IN");
        for r in [1000., 10000.] {
            if r > 1000. {
                q["brief"]["instances"][2]["mpn"] = json!("CRCW080510K0FKEA");
            }
            let mut spec = compile(&q).unwrap();
            let t = &spec["transfer"];
            let load = 1. / (1. / 4700. + 1. / 100000.);
            let dc = load / (10050. + r + load);
            let tau = 1e-8 / (1. / 10050. + 1. / (r + load));
            let gain = dc / 1f64.hypot(std::f64::consts::TAU * 1000. * tau);
            assert!((number(t, "dc_v").unwrap() - dc).abs() < 1e-9);
            assert!((number(&t["ac"][0], "gain_db").unwrap() - 20. * gain.log10()).abs() < 1e-8);
            assert_eq!(t["rating_conflicts"], json!([]));
            assert_eq!(t["dc_p70"]["mode"], "standard");
            assert_eq!(t["dc_p70"]["count"], 3);
            assert_eq!(t["dissipation"]["nominal"]["R3"]["limit_w"], 0.125);
            assert!(
                (number(&t["dissipation"]["nominal"]["R3"], "dc_w").unwrap() - dc * dc / 4700.)
                    .abs()
                    < 1e-13
            );
            assert_eq!(t["eir_sha256"].as_str().unwrap().len(), 64);
            constrain(&mut spec, &q["common"]).unwrap();
            spec["detail"] = json!(true);
            let saved: Value = serde_json::from_str(&spec.to_string()).unwrap();
            assert_eq!(rebuild(&saved).unwrap(), saved);
            assert_eq!(spec, saved);
        }
    }
    #[test]
    fn active_fixture_tracks_schematic_and_rejects_out_of_scope_rails() {
        let mut q = request("cascade", "VIN");
        let spec = compile(&q).unwrap();
        let t = &spec["transfer"];
        let dc = (1e5f64 / 100001.).powi(2);
        let gain = dc / 1f64.hypot(std::f64::consts::TAU * 1000. * 4.7e-5);
        assert!((number(t, "dc_v").unwrap() - dc).abs() < 1e-9);
        assert!((number(&t["ac"][0], "gain_db").unwrap() - 20. * gain.log10()).abs() < 1e-8);
        q["brief"]["instances"][0]["roles"]["P1"] = json!("source(5V)");
        let e = compile(&q).unwrap_err();
        assert!(e.starts_with("E_MODULE_MODEL") && e.contains("3.3"), "{e}");
    }
    #[test]
    fn require_real_ports_load_models_and_ordered_limits() {
        for (key, value, code) in [
            ("output", json!("MID"), "E_MODULE_MODEL"),
            ("source_ohm", json!(0.), "E_MODULE_MODEL"),
            ("input", json!("OUT"), "E_MODULE_MODEL"),
            ("parts", json!([]), "E_MODULE_MODEL"),
            ("dc_v", json!([3., 2.]), "E_MODULE_MODEL"),
            (
                "ac",
                json!([{"hz":0.,"gain_db":[-90.,0.]}]),
                "E_MODULE_MODEL",
            ),
            ("bias_v", json!(200.), "E_MODULE_LIMIT"),
            ("dc_v", json!([1., 2.]), "E_MODULE_LIMIT"),
            (
                "ac",
                json!([{"hz":1000.,"gain_db":[0.,1.]}]),
                "E_MODULE_LIMIT",
            ),
        ] {
            let mut q = request("ladder", "IN");
            q["brief"]["electrical"][key] = value;
            let e = compile(&q).unwrap_err();
            assert!(e.starts_with(code), "{key} {e}");
        }
    }

    #[test]
    fn independent_vertices_bind_ratings_and_caps_to_physical_instances() {
        let mut q = request("ladder", "IN");
        q["brief"]["electrical"]["tolerance"] = json!("corners");
        let mut spec = compile(&q).unwrap();
        let trial = &spec["transfer"]["corners"];
        assert_eq!(trial["vertices"], 16);
        assert_eq!(trial["dc_solves"], 8);
        assert_eq!(trial["ac_solves"], 16);
        assert_eq!(trial["axes"][0]["id"], "C1");
        assert_eq!(trial["axes"][0]["unit"], "F");
        for (i, delta) in [(0usize, 0.01), (1, -0.01)] {
            let r = 4700. * (1. - delta);
            let load = r * 1e5 / (r + 1e5);
            let dc = load / (50. + 11000. * (1. + delta) + load);
            assert!((trial["dc_v"][i].as_f64().unwrap() - dc).abs() < 1e-12);
        }
        constrain(&mut spec, &q["common"]).unwrap();
        spec["detail"] = json!(true);
        let saved: Value = serde_json::from_str(&spec.to_string()).unwrap();
        assert_eq!(saved, spec);
        assert_eq!(rebuild(&saved).unwrap(), saved);
        let mut bad = q.clone();
        bad["brief"]["electrical"]["dc_v"] = json!([0.286, 0.31]);
        let why = compile(&bad).unwrap_err();
        let error = crate::edit::error(&why);
        assert_eq!(error["code"], "E_MODULE_LIMIT");
        assert_eq!(error["corner"]["largest_step"]["id"], "R3");
        assert_eq!(error["corner"]["high"], json!(["R1", "R2"]));
        bad["brief"]["electrical"]["tolerance"] = json!("nominal");
        assert!(compile(&bad).unwrap()["transfer"].get("corners").is_none());
        for mode in [
            json!(false),
            Value::Null,
            json!({"R1":0.001}),
            json!("typical"),
        ] {
            bad["brief"]["electrical"]["tolerance"] = mode;
            assert!(compile(&bad).unwrap_err().starts_with("E_MODULE_MODEL"));
        }
    }

    #[test]
    fn passive_limits_inside_the_box_cannot_be_inferred_from_endpoints() {
        let mut q = request("twin-t", "IN");
        q["brief"]["electrical"]["dc_v"] = json!([0.8, 0.9]);
        q["brief"]["electrical"]["ac"] = json!([{"hz":1600,"gain_db":[-100.,-30.]}]);
        q["brief"]["electrical"]["tolerance"] = json!("corners");
        assert_eq!(compile(&q).unwrap()["transfer"]["corners"]["vertices"], 256);
        q["brief"]["electrical"]["tolerance"] = json!("interval");
        let diagnostic = crate::edit::error(&compile(&q).unwrap_err());
        assert_eq!(diagnostic["code"], "E_MODULE_LIMIT", "{diagnostic}");
        assert_eq!(diagnostic["violation"]["hz"], 1600.);
        assert!(diagnostic["violation"]["actual"].as_f64().unwrap() < 1e-5);
        assert!(diagnostic["interior"]["evaluations"].as_u64().unwrap() <= 256);
        let values = diagnostic["interior"]["values_si"].as_object().unwrap();
        assert!(
            values
                .values()
                .all(|v| (9900.0..10100.).contains(&v.as_f64().unwrap()))
        );
        assert_eq!(values.len(), 4);
    }

    #[test]
    fn standard_power_bound_blocks_nominal_and_corner_loads() {
        let mut q = request("ladder", "IN");
        let b = &mut q["brief"];
        b["instances"] = json!([b["instances"][0],
            {"id":"feed","mpn":"CRCW080533R0FKEA","bind":{"1":"IN","2":"OUT"}},
            {"id":"shunt","mpn":"CRCW08051K00FKEA","bind":{"1":"OUT","2":"GND"}}]);
        b["electrical"] = json!({"input":"IN","output":"OUT","bias_v":3.0,"source_ohm":2.,"load_ohm":5.,"dc_v":[0.,1.]});
        let why = crate::edit::error(&compile(&q).unwrap_err());
        assert_eq!(why["violation"]["metric"], "power_w:feed", "{why}");
        assert_eq!(why["violation"]["basis"], "standard_p70");
        let watts = 9. * 33. / (35_f64 + 1. / (1. / 5. + 1. / 1000.)).powi(2);
        assert!((number(&why["violation"], "actual").unwrap() - watts).abs() < 1e-10);
        q["brief"]["electrical"]["bias_v"] = json!(2.455);
        let tr = compile(&q).unwrap();
        let transfer = &tr["transfer"];
        assert_eq!(transfer["dc_p70"]["limiting"], "feed");
        let mut spoof = tr.clone();
        constrain(&mut spoof, &q["common"]).unwrap();
        spoof["detail"] = json!(true);
        assert_eq!(rebuild(&spoof).unwrap(), spoof);
        spoof["transfer"]["devices"]["CRCW080533R0FKEA"]["p70"]["mode"] = json!("extended");
        let rebuilt = rebuild(&spoof).unwrap();
        assert_ne!(rebuilt, spoof);
        assert_eq!(
            rebuilt["transfer"]["devices"]["CRCW080533R0FKEA"]["p70"]["mode"],
            "standard"
        );
        q["brief"]["electrical"]["tolerance"] = json!("corners");
        let why = crate::edit::error(&compile(&q).unwrap_err());
        assert_eq!(why["corner"]["low"], json!(["feed", "shunt"]));
        assert_eq!(why["violation"]["basis"], "standard_p70");
        q["brief"]["electrical"]["bias_v"] = json!(2.4);
        assert!(compile(&q).is_ok());
        q["brief"]["electrical"]["p70"] = json!("extended");
        assert!(compile(&q).is_err());
    }

    #[test]
    fn serialized_excitation_and_limits_preserve_the_declared_bits() {
        let v = 10.892101332186005_f64;
        let mut q = request("ladder", "IN");
        for bits in v.to_bits() - 128..=v.to_bits() + 128 {
            let value = f64::from_bits(bits);
            q["brief"]["electrical"]["bias_v"] = json!(value);
            q["brief"]["electrical"]["dc_v"] = json!([value, value]);
            let encoded = serde_json::to_string(&q).unwrap();
            let restored = crate::hdi::wire::decode(&encoded, false).unwrap();
            assert_eq!(
                restored["brief"]["electrical"]["bias_v"]
                    .as_f64()
                    .unwrap()
                    .to_bits(),
                bits
            );
            assert_eq!(restored, q);
        }
    }
    #[test]
    fn continuous_screen_reconstructs_thevenin_peak_and_reopens() {
        let mut q = request("ladder", "IN");
        let b = &mut q["brief"];
        b["instances"] = json!([b["instances"][0],{"id":"R1","mpn":"CRCW080533R0FKEA","bind":{"1":"IN","2":"OUT"}}]);
        let fixture = &mut b["electrical"];
        fixture["source_ohm"] = json!(16.);
        fixture["load_ohm"] = json!(17.165);
        fixture["ac"] = json!([]);
        fixture["bias_v"] = json!((4_f64 * 33.165 * 0.2500005).sqrt());
        fixture["tolerance"] = json!("corners");
        let previous = crate::edit::error(&compile(&q).unwrap_err());
        assert_eq!(previous["violation"]["basis"], "standard_p70");
        q["brief"]["electrical"]["bias_v"] = json!((4_f64 * 33.165 * 0.12500025).sqrt());
        assert!(compile(&q).is_ok());
        q["brief"]["electrical"]["tolerance"] = json!("interval");
        let why = crate::edit::error(&compile(&q).unwrap_err());
        assert_eq!(why["violation"]["metric"], "power_w:R1", "{why}");
        assert!((why["interior"]["values_si"]["R1"].as_f64().unwrap() - 33.165).abs() < 1e-9);
        q["brief"]["electrical"]["bias_v"] = json!(5.);
        assert!(compile(&q).is_err());
        q["brief"]["electrical"]["bias_v"] = json!(4.);
        let mut spec = compile(&q).unwrap();
        let r = &spec["transfer"]["corners"]["interval"]["power"]["R1"];
        assert!((r["peak_w"].as_f64().unwrap() - 16. / (4. * 33.165)).abs() < 1e-12);
        constrain(&mut spec, &q["common"]).unwrap();
        spec["detail"] = json!(true);
        let saved: Value = serde_json::from_str(&spec.to_string()).unwrap();
        assert_eq!(spec, saved);
        assert_eq!(rebuild(&saved).unwrap(), saved);
    }
}
