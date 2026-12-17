//! A controlled carrier brief. Account for every requested function before
//! querying capability records. Ambient and load assumptions stay explicit.
use super::*;

fn insert(x: &mut Value, k: &str, v: Value) -> Res<()> {
    if let Some(prev) = x.get(k)
        && prev != &v
    {
        return Err(format!("E_CONFLICT {k} {prev} vs {v}"));
    }
    x[k] = v;
    Ok(())
}
fn integer(text: &str, field: &str) -> Res<u64> {
    let n = match text {
        "一" | "单" => 1,
        "两" | "二" | "双" => 2,
        "三" => 3,
        "四" => 4,
        _ => text.parse().map_err(|_| format!("E_INTEGER {field}"))?,
    };
    if n == 0 {
        return Err(format!("E_RANGE {field}"));
    }
    Ok(n)
}
fn quantity(s: &str, unit: &str, scale: f64) -> Res<f64> {
    let v = intent::scalar(&json!(s), unit)? * scale;
    if !v.is_finite() || v <= 0. {
        return Err(format!("E_RANGE {s}"));
    }
    Ok(v)
}
fn clock(s: &str) -> Res<Value> {
    let v = quantity(s, "Hz", 1.)?;
    if v.fract() != 0. || v > 1e10 {
        return Err(format!("E_RANGE frequency {s}"));
    }
    Ok(json!(v as u64))
}
fn parse(s: &str, x: &mut Value, features: &mut BTreeSet<String>) -> Res<()> {
    let s = s.strip_suffix("同时可用").unwrap_or(s);
    if matches!(s, "SWD" | "复位" | "启动选择" | "状态灯") {
        features.insert(s.into());
        return Ok(());
    }
    if let Some(t) = s.strip_suffix("位MCU") {
        return insert(x, "bits", json!(integer(t, "bits")?));
    }
    for (suffix, key) in [("KiBFlash", "flash_kib"), ("KiBSRAM", "sram_kib")] {
        if let Some(t) = s.strip_suffix(suffix) {
            let n = t
                .strip_prefix("至少")
                .or_else(|| t.strip_prefix('≥'))
                .unwrap_or(t);
            return insert(x, key, json!(integer(n, key)?));
        }
    }
    for (tag, key, tol) in [
        ("输入", "supply_v", "input_tolerance"),
        ("输出", "rail_v", "output_tolerance"),
    ] {
        if let Some(volts) = s.strip_suffix(tag) {
            let (v, p) = volts.split_once('±').ok_or("E_MISSING supply tolerance")?;
            insert(x, key, json!(quantity(v, "V", 1.)?))?;
            let pct = p
                .strip_suffix('%')
                .ok_or("E_UNIT tolerance %")?
                .parse::<f64>()
                .map_err(|_| "E_UNIT tolerance")?;
            if !(0.0..100.0).contains(&pct) {
                return Err("E_RANGE tolerance".into());
            }
            return insert(x, tol, json!(pct / 100.));
        }
    }
    if let Some(v) = s.strip_prefix("可外供").or_else(|| s.strip_prefix("外供")) {
        return insert(x, "external_ma", json!(quantity(v, "A", 1000.)?));
    }
    if let Some(v) = s.strip_prefix("外置").and_then(|a| a.strip_suffix("晶体")) {
        return insert(x, "clock_hz", clock(v)?);
    }
    if let Some(n) = s.strip_suffix("路UART") {
        return insert(x, "uart", json!(integer(n, "uart")?));
    }
    if let Some(n) = s.strip_suffix("条I2C总线") {
        if integer(n, "i2c")? != 1 {
            return Err("E_UNSUPPORTED one I2C bus".into());
        }
        features.insert("I2C".into());
        return Ok(());
    }
    if let Some((f, c)) = s.split_once("下总负载") {
        insert(x, "bus_hz", clock(f)?)?;
        return insert(x, "bus_pf", json!(quantity(c, "F", 1e12)?));
    }
    if let Some(t) = s
        .strip_prefix("上升时间≤")
        .or_else(|| s.strip_prefix("上升时间<="))
    {
        return insert(x, "rise_ns", json!(quantity(t, "s", 1e9)?));
    }
    Err(format!("E_UNSUPPORTED clause {s}"))
}

pub(crate) fn compile(q: &Value) -> Res<Value> {
    keys(
        q,
        "op text board core_ma ambient_c max_rise_c max_drop_fraction detail",
        "mcu_brief",
    )?;
    let text = q["text"]
        .as_str()
        .filter(|s| !s.is_empty() && s.len() <= 8192)
        .ok_or("E_MISSING text")?;
    let mut x = json!({"op":"mcu_design"});
    let mut features = BTreeSet::new();
    for (i, s) in text
        .split(['。', '，', '、', '；', ',', ';', '\n', '和', '并'])
        .enumerate()
    {
        let s = s.split_whitespace().collect::<String>().replace('²', "2");
        if !s.is_empty() {
            parse(&s, &mut x, &mut features).map_err(|e| format!("{e} at clause {}", i + 1))?
        }
    }
    let mut missing = vec![];
    for k in ["SWD", "复位", "启动选择", "状态灯", "I2C"] {
        if !features.contains(k) {
            missing.push(k)
        }
    }
    for k in [
        "board",
        "core_ma",
        "ambient_c",
        "max_rise_c",
        "max_drop_fraction",
        "detail",
    ] {
        if let Some(v) = q.get(k) {
            x[k] = v.clone()
        }
    }
    for k in [
        "board",
        "core_ma",
        "ambient_c",
        "max_rise_c",
        "max_drop_fraction",
        "bits",
        "flash_kib",
        "sram_kib",
        "clock_hz",
        "uart",
        "rise_ns",
        "bus_pf",
        "bus_hz",
        "supply_v",
        "rail_v",
        "external_ma",
    ] {
        if x[k].is_null() {
            missing.push(k)
        }
    }
    if !missing.is_empty() {
        return Err(format!("E_MISSING {}", missing.join(" ")));
    }
    Ok(x)
}

pub(crate) fn run(q: &Value, out: Option<&Path>) -> Res<Value> {
    select(q, out, false)
}
pub(crate) fn module(q: &Value) -> Res<Value> {
    with_ports(select(q, None, true)?)
}
fn with_ports(mut v: Value) -> Res<Value> {
    if v["ok"] == true {
        let id = v["mcu"].as_str().ok_or("E_MCU missing controller")?;
        let mux = read("mux", id)?;
        v["gpio"] = mux["groups"]["gpio"].clone();
        v["options"] = mux["groups"]["spi"].clone();
    }
    Ok(v)
}
pub(crate) fn candidates(q: &Value) -> Res<Vec<Value>> {
    let mut alternatives = vec![module(q)?];
    let dir = crate::catalog::root()?.join("options/controllers");
    if !dir.is_dir() {
        return Ok(alternatives);
    }
    let intent = compile(q)?;
    let mut ids = BTreeSet::new();
    for f in fs::read_dir(dir).map_err(io)? {
        let path = f.map_err(io)?.path();
        if path.extension().is_some_and(|e| e == "json") {
            ids.insert(
                path.file_stem()
                    .and_then(|n| n.to_str())
                    .ok_or("E_LIBRARY optional controller")?
                    .to_owned(),
            );
        }
    }
    if ids.len() > 31 {
        return Err("E_LIBRARY controller budget".into());
    }
    for id in ids {
        let mut x = intent.clone();
        x["mcu"] = json!(id);
        let outcome = mcu_extensions::module(&x).and_then(|mut v| {
            v["mcu"] = json!(id);
            if v["ok"] == true {
                let mux = read("mux", &id)?;
                v["gpio"] = mux["groups"]["gpio"].clone();
                v["options"] = mux["groups"]["spi"].clone();
                v["intent"] = x;
                v["request_sha256"] = json!(hash(&q.to_string()));
            }
            Ok(v)
        });
        alternatives.push(outcome.unwrap_or_else(
            |err| json!({"mcu":id,"ok":false,"status":"model_rejected","error":err}),
        ));
    }
    Ok(alternatives)
}

fn select(q: &Value, out: Option<&Path>, logic_only: bool) -> Res<Value> {
    select_intent(q, compile(q)?, out, logic_only)
}
pub(crate) fn hardware_module(q: &Value) -> Res<Value> {
    with_ports(select_intent(q, q.clone(), None, true)?)
}
fn select_intent(q: &Value, mut x: Value, out: Option<&Path>, logic_only: bool) -> Res<Value> {
    let mut ids = Vec::new();
    for e in fs::read_dir(crate::catalog::root()?.join("mux_caps")).map_err(io)? {
        let path = e.map_err(io)?.path();
        if path.extension().and_then(|x| x.to_str()) == Some("json") {
            ids.push(
                path.file_stem()
                    .and_then(|v| v.to_str())
                    .ok_or("E_LIBRARY mux_caps")?
                    .to_owned(),
            );
        }
    }
    ids.sort();
    // Legacy direct exports require the default library. Physical review
    // enumerates optional devices and requalifies their different pin maps.
    let root = crate::catalog::root()?;
    ids.retain(|id| {
        !root
            .join("options/controllers")
            .join(format!("{id}.json"))
            .is_file()
    });
    if ids.is_empty() || ids.len() > 32 {
        return Err("E_LIBRARY expected 1..32 MCU records".into());
    }
    let mut rejected = vec![];
    for id in ids {
        let caps = read("mux_caps", &id)?;
        if let Some((field, key)) = [
            ("bits", "bits"),
            ("flash_kib", "flash_kib"),
            ("sram_kib", "sram_kib"),
            ("i2c_max_hz", "bus_hz"),
        ]
        .iter()
        .find(|(f, k)| caps[*f].as_u64() < x[*k].as_u64())
        {
            rejected.push(
                json!({"mpn":id,"conflict":field,"required":x[*key],"available":caps[*field]}),
            );
            continue;
        }
        x["mcu"] = json!(id);
        let mut ans = if logic_only {
            mcu_extensions::module(&x)?
        } else {
            mcu_extensions::run(&x, out)?
        };
        if ans["ok"] == true {
            if q["detail"] == true {
                ans["intent"] = x;
                ans["discarded"] = json!(rejected)
            }
            ans["request_sha256"] = json!(hash(&q.to_string()));
            return Ok(ans);
        }
        rejected.push(json!({"mpn":id,"reason":ans}));
    }
    Ok(
        json!({"ok":false,"status":"no_candidate","qualified":false,"measured":false,"rejected":rejected,
       "suggestion":"Review conflicting limits or supply additional verified capability records."}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bind_optional_boot_and_supplies() {
        let mut request = json!({"text":"5V±4%输入，3.3V±2%输出，外供0.06A，32位MCU，至少48KiBFlash，8KiBSRAM，外置8000kHz晶体，SWD、状态灯、复位、启动选择，一路UART和一条I2C总线，400kHz下总负载0.1nF，上升时间≤300ns。",
            "board":{"size":["56mm","42mm"],"layers":4,"width":"0.15mm","gap":"0.15mm","drill":"0.30mm","grid":"0.125mm"},"detail":true,
            "core_ma":15,"ambient_c":[5,30],"max_rise_c":20,"max_drop_fraction":0.02});
        let rows = candidates(&request).unwrap();
        let pick = |v: &Value| v["mcu"] == "STM32F072C8T6";
        assert!(rows.len() >= 2);
        let d = rows.iter().find(|r| pick(r)).unwrap();
        assert_eq!(d["ok"], true, "{d}");
        let t = &d["design"]["trace"];
        assert!(t["nets"].get("BOOT1").is_none());
        assert!(
            t["nets"]["VCC"]
                .as_array()
                .unwrap()
                .iter()
                .any(|pin| pin.as_str().unwrap().ends_with(".VDDIO2"))
        );
        assert!(rows[0]["design"]["trace"]["nets"].get("BOOT1").is_some());
        request["text"] = json!(
            request["text"]
                .as_str()
                .unwrap()
                .replace("8KiBSRAM", "20KiBSRAM")
        );
        let changed = candidates(&request).unwrap();
        assert!(!changed.iter().any(|v| pick(v) && v["ok"] == true));
    }

    #[test]
    fn engineering_units_and_closed_vocabulary() {
        let q = json!({"text":"5V±4%输入，3.3V±2%输出，外供0.06A，32位MCU，至少48KiBFlash，8KiBSRAM，外置8000kHz晶体，SWD、状态灯、复位、启动选择，一路UART和一条I2C总线，100kHz下总负载0.2nF，上升时间≤900ns。",
            "board":{},"core_ma":20,"ambient_c":[5,30],"max_rise_c":12,"max_drop_fraction":0.02});
        let v = compile(&q).unwrap();
        assert_eq!(v["external_ma"], 60.0);
        assert_eq!(v["uart"], 1);
        assert_eq!(v["clock_hz"], 8000000);
        assert!((v["bus_pf"].as_f64().unwrap() - 200.).abs() < 1e-9);
        for (s, b) in [
            ("900ns", "900V"),
            ("48KiB", "1MB"),
            ("一条", "两条"),
            ("状态灯", ""),
            ("外供", "禁止外供"),
            ("复位", "复位，隔离"),
        ] {
            let mut bad = q.clone();
            bad["text"] = json!(q["text"].as_str().unwrap().replace(s, b));
            assert!(compile(&bad).is_err(), "{s} {b}");
        }
    }
}
