//! Controlled Chinese engineering input. Account for every clause. A loose
//! substring hit must never turn an unsupported hard requirement into a pass.
use super::*;

fn measurement(s: &str, unit: &str) -> Res<f64> {
    let normalized = s
        .replace("千欧", "kOhm")
        .replace("兆欧", "MOhm")
        .replace(['Ω', '欧'], "Ohm")
        .replace("千赫兹", "kHz")
        .replace("兆赫兹", "MHz")
        .replace("赫兹", "Hz")
        .replace("千赫", "kHz")
        .replace("兆赫", "MHz")
        .replace("伏特", "V")
        .replace('伏', "V");
    let n = intent::scalar(&json!(normalized), unit)?;
    if n < 0.0 || !n.is_finite() {
        return Err(format!("E_RANGE {s}"));
    }
    Ok(n)
}

fn set(q: &mut Value, name: &str, value: Value) -> Res<()> {
    if let Some(old) = q.get(name)
        && *old != value
    {
        return Err(format!("E_CONFLICT {name} {old} vs {value}"));
    }
    q[name] = value;
    Ok(())
}

fn parse_clause(s: &str, input: &mut Value, goals: &mut Vec<Value>) -> Res<()> {
    let s = s.strip_prefix("请").unwrap_or(s);
    if matches!(
        s,
        "设计无源滤波板" | "设计无源RC电路" | "设计无源分压板" | "无源RC网络"
    ) {
        return Ok(());
    }
    fn trim(t: &str) -> &str {
        t.trim_start_matches(['为', '是', '=', '取'])
    }
    for (label, field, unit) in [
        ("输入峰值", "source_peak_v", "V"),
        ("峰值电压", "source_peak_v", "V"),
        ("源阻抗", "source_ohm", "Ohm"),
        ("信号源内阻", "source_ohm", "Ohm"),
        ("负载电阻", "load_ohm", "Ohm"),
        ("负载", "load_ohm", "Ohm"),
    ] {
        if let Some(q) = s.strip_prefix(label) {
            let value = measurement(trim(q), unit)?;
            if value == 0. {
                return Err(format!("E_RANGE {field} > 0"));
            }
            return set(input, field, json!(value));
        }
    }
    if let Some(s) = s.strip_prefix("板框").or_else(|| s.strip_prefix("板尺寸")) {
        let (x, y) = trim(s)
            .split_once(['×', 'x', '*'])
            .ok_or("E_DIM width × height")?;
        for (k, v) in [("width", x), ("height", y)] {
            let length = v.replace("毫米", "mm");
            if !length.ends_with("mm") || crate::lang::dimension(&length)? <= 0 {
                return Err(format!("E_DIM {k} {length}"));
            }
            set(input, k, json!(length))?;
        }
        return Ok(());
    }
    if let Some(n) = s.strip_suffix("层板").or_else(|| s.strip_suffix('层')) {
        let n = match n {
            "双" | "两" => 2,
            "四" => 4,
            "六" => 6,
            "八" => 8,
            _ => n.parse::<u64>().map_err(|_| "E_STACK number")?,
        };
        return set(input, "layers", json!(n));
    }
    for (prefix, suffix, k) in [
        ("最多", "个过孔", "max_vias"),
        ("过孔不超过", "个", "max_vias"),
        ("最多", "个元件", "max_parts"),
    ] {
        if let Some(s) = s.strip_prefix(prefix).and_then(|s| s.strip_suffix(suffix)) {
            let n = s.parse::<u64>().map_err(|_| "E_COUNT")?;
            return if k == "max_parts" {
                set(input, k, json!(n))
            } else {
                set(&mut input["pcb"], k, json!(n))
            };
        }
    }
    if let Some(length) = s.strip_prefix("走线总长不超过") {
        let n = crate::lang::dimension(&length.replace("毫米", "mm"))?;
        return set(&mut input["pcb"], "max_length_um", json!(n));
    }
    if let Some((a, b)) = s.split_once("增益") {
        let hz = a
            .strip_prefix('在')
            .unwrap_or(a)
            .trim_end_matches(['时', '处', '的']);
        let hz = if hz == "直流" {
            0.
        } else {
            measurement(hz, "Hz")?
        };
        let (min, max) = trim(b)
            .split_once(['至', '~', '到', '～'])
            .ok_or("E_GAIN min..max")?;
        let parse = |s: &str| -> Res<f64> {
            let value = if let Some(v) = s.strip_suffix("dB") {
                10f64.powf(v.parse::<f64>().map_err(|_| "E_GAIN dB")? / 20.)
            } else {
                s.parse().map_err(|_| "E_GAIN ratio")?
            };
            if value.is_finite() && value >= 0. {
                Ok(value)
            } else {
                Err("E_GAIN finite nonnegative".into())
            }
        };
        let (mut lo, mut hi) = (parse(min)?, parse(max)?);
        if let Some(i) = goals.iter().position(|p| p["hz"] == hz) {
            let old = goals.remove(i);
            lo = lo.max(old["min_gain"].as_f64().unwrap());
            hi = hi.min(old["max_gain"].as_f64().unwrap());
        }
        if hi <= lo {
            return Err(format!("E_CONFLICT {hz}Hz {lo}..{hi}"));
        }
        goals.push(json!({"hz":hz,"min_gain":lo,"max_gain":hi}));
        return Ok(());
    }
    Err(format!("E_UNSUPPORTED clause {s}"))
}

fn compile(q: &Value) -> Res<Value> {
    keys(
        q,
        "op text pool budget keep detail feedback",
        "passive_brief",
    )?;
    let text = q["text"]
        .as_str()
        .filter(|t| t.len() <= 8192)
        .ok_or("E_ARGUMENT text")?;
    let mut input = json!({"op":"passive_design","pcb":{}});
    let mut goals = Vec::new();
    for (i, clause) in text.split(['。', '；', ';', '，', ',', '\n']).enumerate() {
        let s = clause.split_whitespace().collect::<String>();
        if s.is_empty() {
            continue;
        }
        parse_clause(&s, &mut input, &mut goals).map_err(|e| format!("{e} at clause {}", i + 1))?;
    }
    if goals.is_empty() {
        return Err("E_MISSING frequency gain interval".into());
    }
    input["targets"] = json!(goals);
    for k in ["pool", "budget", "keep", "detail", "feedback"] {
        if let Some(v) = q.get(k) {
            input[k] = v.clone();
        }
    }
    let missing = [
        "source_peak_v",
        "source_ohm",
        "load_ohm",
        "width",
        "height",
        "layers",
    ]
    .into_iter()
    .filter(|k| input[k].is_null())
    .collect::<Vec<_>>();
    if !missing.is_empty() {
        return Err(format!("E_MISSING {}", missing.join(" ")));
    }
    if q.get("pool").is_none() {
        let path = crate::catalog::root()?.join("selection/brief.json");
        let err = |e| format!("E_LIBRARY brief pool {e}");
        if std::fs::metadata(&path).map_err(err)?.len() > 16384 {
            return Err("E_LIBRARY brief pool too large".into());
        }
        let data = std::fs::read_to_string(&path).map_err(err)?;
        if hash(&data)
            != std::fs::read_to_string(path.with_extension("sha256"))
                .map_err(err)?
                .trim()
        {
            return Err("E_DIGEST brief pool".into());
        }
        input["pool"] =
            serde_json::from_str(&data).map_err(|e| format!("E_LIBRARY brief pool {e}"))?;
    }
    Ok(input)
}

pub(crate) fn run(q: &Value, out: Option<&Path>) -> Res<Value> {
    let input = compile(q)?;
    let mut result = passive::run(&input, out)?;
    result["pool_sha256"] = json!(hash(&input["pool"].to_string()));
    if q["detail"] == true {
        result["intent"] = input;
    }
    result["request_sha256"] = json!(hash(&q.to_string()));
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn req() -> Value {
        let pool =
            serde_json::from_str::<Value>(include_str!("../../examples/acceptance/passive.json"))
                .unwrap()["pool"]
                .clone();
        json!({"text":"请设计无源滤波板，双层板，板框 28mm × 19mm，输入峰值 3.3V，源阻抗 50Ω，负载 1MΩ。在100Hz时增益为0.9至1.03；100kHz增益0到0.05，最多2个过孔。","pool":pool,"detail":true})
    }
    #[test]
    fn default_stock_and_units() {
        let q: Value =
            serde_json::from_str(include_str!("../../examples/acceptance/brief.json")).unwrap();
        let r = run(&q, None).unwrap();
        assert_eq!(r["ok"], true, "{r}");
        assert_eq!(r["electrical"]["truncated"], false);
        assert_eq!(measurement("3千欧", "Ohm").unwrap(), 3000.);
        assert_eq!(measurement("4兆赫兹", "Hz").unwrap(), 4e6);
    }
    #[test]
    fn closed_clauses_and_limits() {
        let q = req();
        let v = run(&q, None).unwrap();
        assert_eq!(v["ok"], true);
        assert_eq!(v["intent"]["load_ohm"], 1e6);
        assert_eq!(v["intent"]["pcb"]["max_vias"], 2);
        assert_eq!(v["intent"]["targets"][1]["hz"], 100000.);
        for suffix in [
            "高精度",
            "功耗必须小于1W",
            "源阻抗10Ω",
            "直流增益0.9至0.7",
            "在100Hz增益0.1至0.2",
            "100Hz增益0至NaN",
        ] {
            let mut x = req();
            x["text"] = json!(format!("{}{suffix}", x["text"].as_str().unwrap()));
            assert!(compile(&x).is_err());
        }
    }
}
