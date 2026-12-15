//! Preserve the customer's channel order, burden and source impedance.
//! No inferred loop excitation or isolation.
use super::*;
use units::{count, exact, measure, normalize, pct, range, tolerance};

fn channel(c: &str) -> Res<Option<Value>> {
    if let Some((interval, burden)) = c.split_once("负担≤") {
        let [l, h] = range(interval, "A")?;
        require(
            (l - 0.004).abs() < 1e-12 && (h - 0.020).abs() < 1e-12,
            "current range 4..20 mA",
        )?;
        return Ok(Some(
            json!({"kind":"loop_4_20ma","compliance_v":measure(burden,"V",1.)?}),
        ));
    }
    if let Some((interval, impedance)) = c.split_once("源阻≤") {
        let (source, minimum) = impedance
            .split_once("输入阻抗≥")
            .ok_or("E_MISSING minimum input resistance")?;
        require(range(interval, "V")? == [0., 10.], "voltage range 0..10 V")?;
        return Ok(Some(
            json!({"kind":"voltage_0_10v","source_ohm":measure(source,"Ohm",1.)?,"min_input_ohm":measure(minimum,"Ohm",1.)?}),
        ));
    }
    Ok(None)
}
pub(super) fn compile(r: &Brief, size: [u64; 2]) -> Res<(Value, Value, Value)> {
    require(
        r.layers == 4
            && r.core_ma.is_none()
            && r.can_ma.is_none()
            && r.rs485_ma.is_none()
            && r.baud.is_none()
            && r.portfolio.is_none(),
        "sensor interface requires four layers and no extraneous options",
    )?;
    let mut facts = json!({});
    let mut channels = vec![];
    let mut clauses = vec![];
    for raw in r
        .text
        .split(['。', '，', '；', ',', ';', '、', '\n'])
        .map(str::trim)
        .filter(|s| !s.is_empty())
    {
        let c = normalize(raw)?;
        clauses.push(raw);
        if let Some(input) = channel(&c)? {
            require(channels.len() < 4, "at most four sensor inputs")?;
            channels.push(input);
            continue;
        }
        let (key, value) = if c == "共地传感器接口板" {
            ("common_ground", json!(true))
        } else if let Some(v) = c.strip_suffix("供电") {
            ("power", json!(tolerance(v, "V")?))
        } else if let Some(v) = c.strip_prefix("ADC≥").and_then(|s| s.strip_suffix('位')) {
            ("min_bits", count(v)?)
        } else if let Some(v) = c.strip_prefix("每路") {
            ("rate_hz", json!(measure(v, "S/s", 1.)?))
        } else if let Some(v) = c.strip_prefix("SPI逻辑") {
            ("logic_v", json!(measure(v, "V", 1.)?))
        } else if let Some(v) = c.strip_prefix("SPI时钟") {
            ("sclk_hz", json!(exact(measure(v, "Hz", 1.)?, "SPI clock")?))
        } else if let Some(v) = c.strip_prefix("跨度误差≤") {
            ("max_error_fraction", json!(pct(v)?))
        } else if let Some(v) = c
            .strip_prefix("参考纹波≤")
            .and_then(|s| s.strip_suffix("pp"))
        {
            ("max_reference_pp_mv", json!(measure(v, "V", 1e3)?))
        } else if let Some(v) = c.strip_prefix("环境").and_then(|s| s.strip_suffix("°C")) {
            let (l, h) = v.split_once('至').ok_or("E_MISSING temperature interval")?;
            let temperature = |s: &str| {
                s.parse::<f64>()
                    .ok()
                    .filter(|x| x.is_finite())
                    .ok_or("E_RANGE temperature")
            };
            let (l, h) = (temperature(l)?, temperature(h)?);
            require(l <= h, "ambient range")?;
            ("ambient_c", json!([l, h]))
        } else {
            return Err(format!("E_UNSUPPORTED sensor clause {raw}"));
        };
        if facts.get(key).is_some() {
            return Err(format!("E_CONFLICT duplicate sensor {key}"));
        }
        facts[key] = value;
    }
    require(!channels.is_empty(), "sensor input required")?;
    let mut q = facts.clone();
    let o = q.as_object_mut().unwrap();
    o.remove("sclk_hz");
    fields(
        &q,
        "common_ground power min_bits rate_hz logic_v max_error_fraction max_reference_pp_mv ambient_c",
        "",
    )?;
    q = json!({"op":"sensor_interface","size_um":size,"stage":"route","layers":r.layers,"inputs":channels,"supply_v":facts["power"][0],"input_tolerance":facts["power"][1]});
    for (k, v) in facts.as_object().unwrap() {
        if !matches!(k.as_str(), "common_ground" | "power") {
            q[k] = v.clone();
        }
    }
    Ok((
        q,
        json!({"clauses":clauses,"facts":facts,"inputs":channels}),
        json!({"external_excitation":true,"isolation":false,"nominal_resolution_only":true,"sclk_origin":if facts.get("sclk_hz").is_some(){"explicit"}else{"converter_policy"}}),
    ))
}
#[test]
fn handles_order_units_and_unsupported_clauses() {
    let mut q: Value = serde_json::from_str(include_str!(
        "../../../examples/acceptance/sensor-brief.json"
    ))
    .unwrap();
    q["stage"] = json!("compile");
    let spec = run(&q, None).unwrap()["spec"].clone();
    let text = q["text"].as_str().unwrap().to_string();
    assert_eq!(spec["inputs"][1]["min_input_ohm"], 50000.);
    assert_eq!(spec["inputs"][0]["compliance_v"], 4.);
    q["text"] = json!(
        text.replace("50 kΩ", "50000 Ω")
            .replace("1 mVpp", "1000 µVpp")
    );
    assert_eq!(spec, run(&q, None).unwrap()["spec"]);
    for bad in [
        text.replace("共地", "隔离"),
        text.replace("4 至", "0 至"),
        text.replace("源阻≤", "源阻≥"),
        text.replace("1 mVpp", "1 mV"),
        text.replace("20 S/s", "2 0 S/s"),
        format!("{text}环境 1 至 20°C。"),
        format!("{text}4 至 20 mA 负担≤3 V。"),
    ] {
        q["text"] = json!(bad);
        assert!(run(&q, None).is_err());
    }
}
