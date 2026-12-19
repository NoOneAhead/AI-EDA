//! Nominal terminal-to-terminal measurements from the expanded, sealed BOM.
//! No client-supplied model, simulation branches, ratings or pass flags.
use super::*;
use crate::{electric, erc::Role};
use electric::board::{branches, model};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Transfer {
    input: String,
    output: String,
    bias_v: f64,
    source_ohm: f64,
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
    let [lo, hi] = t.dc_v;
    valid(
        t.input != t.output
            && t.input != "GND"
            && t.output != "GND"
            && t.load_ohm > 0.
            && t.source_ohm > 0.
            && lo <= hi
            && t.ac.len() <= 16,
        "distinct signal ports, positive fixture resistances, ordered limits and at most 16 frequencies",
    )?;
    let mut last = 0.;
    for band in &t.ac {
        valid(
            band.hz > last && band.gain_db[0] <= band.gain_db[1],
            "increasing positive frequencies and ordered gain limits",
        )?;
        last = band.hz;
    }
    Ok(())
}

fn circuit(ir: &Value, t: &Transfer) -> V {
    let mut devices = json!({});
    let mut parts = Vec::new();
    let mut ports = Set::new();
    let mut supplies = Map::new();
    let mut ratings = vec![];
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
            Role::Output if net == t.input => (),
            _ => {
                return Err(format!(
                    "E_MODULE_MODEL terminal={key} net={net} unmodelled driver or role"
                ));
            }
        }
    }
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
        for (label, role) in pins {
            let pin_net = net(label)?;
            if pin_net == "-" || (*role == Role::Output && pin_net == t.input) {
                return Err(format!(
                    "E_MODULE_MODEL terminal={id}.{label} unusable fixture connection on {pin_net}"
                ));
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
            let mut p = json!({"id":id,"mpn":mpn,"p":net(&pins[0].0)?,"n":net(&pins[1].0)?,"type":kind,"value":value});
            for k in ["rated_v", "rated_w"] {
                if let Some(limit) = params.get(k) {
                    p[k] = limit.clone();
                }
            }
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
                if p["type"] == "amp"
                    && !(rails.len() == 1
                        && p["n"] == "GND"
                        && p["min_v"] == 0.
                        && supplies
                            .get(rails[0])
                            .is_some_and(|v| p["max_v"].as_f64() == Some(*v)))
                {
                    return Err(format!(
                        "E_MODULE_MODEL terminal={id} amplifier model needs grounded return and {} V rail",
                        p["max_v"]
                    ));
                }
            }
            parts.extend(stages);
        }
    }
    valid(
        ports.contains("GND"),
        "external measurement needs connector ground",
    )?;
    for signal in [&t.input, &t.output] {
        if !ports.contains(signal.as_str()) || supplies.contains_key(signal.as_str()) {
            return Err(format!(
                "E_MODULE_MODEL net={signal} expected connector signal"
            ));
        }
    }
    parts.push(json!(["@stimulus","V","@source","GND",t.bias_v,{"ac":1}]));
    parts.push(json!(["@series", "R", "@source", t.input, t.source_ohm]));
    parts.push(json!(["@load", "R", t.output, "GND", t.load_ohm]));
    Ok(json!({"ground":"GND","parts":parts,"devices":devices,"conflicts":ratings}))
}
fn solve(m: &Value, q: &Value) -> V {
    let result = electric::run(m, q).map_err(|e| {
        if e.starts_with("E_BUDGET") || e.starts_with("E_TIMEOUT") {
            e
        } else {
            format!("E_MODULE_MODEL {} analysis {e}", q["op"])
        }
    })?;
    if result["status"] != "pass" {
        let c = &result["checks"][0];
        let metric = text(c, "metric")?;
        let id = metric.split_once(':').map_or("fixture", |(_, id)| id);
        return Err(format!(
            "E_MODULE_LIMIT terminal={id} {metric}={} outside {}",
            c["actual"], c["range"]
        ));
    }
    Ok(result)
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
    json!({"status":t["status"],"output":t["output"],"dc_v":t["dc_v"],"ac":t["ac"],
        "rating_conflicts":t["rating_conflicts"].as_array().map(Vec::len)})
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
    let t: Transfer = parse(raw).map_err(|e| format!("E_MODULE_MODEL fixture {e}"))?;
    validate(&t)?;
    let m = circuit(&spec["composition"]["ir"], &t)?;
    let out = format!("v:{}", t.output);
    let dc = solve(&m, &json!({"op":"dc","select":[out]}))?;
    let bias = number(&dc["metrics"], &out)?;
    check(&t.output, "dc_v", bias, t.dc_v)?;
    let mut curve = Vec::new();
    for band in &t.ac {
        let f = band.hz;
        let ac = solve(
            &m,
            &json!({"op":"ac","in":"@source","out":t.output,"start":f,"stop":f,"points":1}),
        )?;
        let gain = number(&ac["metrics"], "peak_db").map_err(|_| {
            format!(
                "E_MODULE_LIMIT net={} zero or undefined transfer at {f}Hz",
                t.output
            )
        })?;
        check(&t.output, &format!("gain_db@{f}Hz"), gain, band.gain_db)?;
        curve.push(json!({"hz":f,"gain_db":display(gain)?,"phase_deg":display(number(&ac["metrics"],"phase_deg")?)?}));
    }
    spec["electrical"] = raw.clone();
    spec["transfer"] = json!({"status":"conditional","output":t.output,"dc_v":display(bias)?,"ac":curve,
        "devices":m["devices"],"rating_conflicts":m["conflicts"],"eir_sha256":dc["trace"]["input"],
        "scope":"Nominal DC bias and small-signal voltage transfer from the source at 25 C. Other passive connector pins open. No PCB parasitics, dynamic amplifier response, tolerance or hardware qualification."});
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
            assert_eq!(t["rating_conflicts"][0]["id"], "R3");
            assert_eq!(t["rating_conflicts"][0]["qualified"], false);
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
}
