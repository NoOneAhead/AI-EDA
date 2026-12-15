//! Parse independent constraints. Do not assign a board type until all
//! clauses have been consumed. Unknown text and contradictory claims fail.
use super::*;
use units::*;
type Fact = (&'static str, Value);
fn flag(key: &'static str) -> Fact {
    (key, json!(true))
}
fn pair(a: &'static str, b: &'static str, values: (f64, f64)) -> Vec<Fact> {
    vec![(a, json!(values.0)), (b, json!(values.1))]
}
fn parse_clause(s: &str) -> Res<Vec<Fact>> {
    let s = s
        .strip_suffix("同时使用")
        .or_else(|| s.strip_suffix("同时可用"))
        .unwrap_or(s);
    if let Some(x) = s.strip_prefix("输入").and_then(|x| x.strip_suffix("V"))
        && x.contains('至')
    {
        return Ok(vec![("vin_v", json!(range(&format!("{x}V"), "V")?))]);
    }
    if let Some(x) = s
        .strip_suffix("RMS每相")
        .or_else(|| s.strip_suffix("每相有效值"))
    {
        return Ok(vec![("phase_rms_a", json!(measure(x, "A", 1.)?))]);
    }
    if let Some((n, level)) = s.strip_suffix("PWM输入").and_then(|x| x.split_once('路')) {
        return Ok(vec![
            ("pwm_inputs", count(n)?),
            ("pwm_v", json!(measure(level, "V", 1.)?)),
        ]);
    }
    if s.ends_with("Hz") && s.starts_with(|c: char| c.is_ascii_digit()) && !s.contains('至') {
        return Ok(vec![(
            "pwm_hz",
            json!(exact(measure(s, "Hz", 1.)?, "PWM Hz")?),
        )]);
    }
    if let Some((n, x)) = s.split_once("路相电流检测范围±") {
        require(count(n)? == 3, "three phase sensors")?;
        return Ok(vec![("range_a", json!(measure(x, "A", 1.)?))]);
    }
    if let Some(x) = s.strip_prefix("误差≤")
        && x.ends_with('A')
    {
        return Ok(vec![("error_a", json!(measure(x, "A", 1.)?))]);
    }
    if let Some((current, delay)) = s.split_once("过流至关断≤") {
        return Ok(vec![
            ("trip_a", json!(measure(current, "A", 1.)?)),
            ("shutdown_us", json!(measure(delay, "s", 1e6)?)),
        ]);
    }
    if let Some(n) = s.strip_prefix('≥').and_then(|v| v.strip_suffix("球BGAMCU")) {
        return Ok(vec![flag("bga_mcu"), ("min_balls", count(n)?)]);
    }
    if let Some(n) = s
        .strip_prefix("带磁性器件的")
        .and_then(|v| v.strip_suffix("BASE-TXRJ45"))
    {
        return Ok(vec![flag("magnetics"), ("ethernet_mbps", count(n)?)]);
    }
    if let Some(speed) = s.strip_suffix("CAN") {
        return Ok(vec![(
            "can_bps",
            json!(exact(measure(speed, "bps", 1.)?, "CAN bitrate")?),
        )]);
    }
    if let Some((spec, rate)) = s.split_once("位模拟输入各") {
        let (n, span) = spec.split_once('路').ok_or("E_MISSING number of inputs")?;
        let (volts, bits) = span.rsplit_once('V').ok_or("E_UNIT ADC range")?;
        return Ok(vec![
            ("channels", count(n)?),
            ("input_v", json!(range(&format!("{volts}V"), "V")?)),
            ("adc_bits", count(bits)?),
            (
                "sps",
                json!(exact(measure(rate, "S/s", 1.)?, "sample rate")?),
            ),
        ]);
    }
    if let Some(v) = s.strip_prefix("模拟输入满量程误差≤") {
        return Ok(vec![("adc_error", json!(pct(v)?))]);
    }
    if let Some(v) = s.strip_prefix("均±") {
        return Ok(vec![("common_tolerance", json!(pct(v)?))]);
    }
    for (tag, key) in [("差分阻抗以太网", "ether_ohm"), ("USB", "usb_ohm")] {
        if let Some(v) = s.strip_prefix(tag)
            && (v.ends_with('Ω') || v.ends_with("Ohm"))
        {
            return Ok(vec![(key, json!(measure(v, "Ohm", 1.)?))]);
        }
    }
    let fixed = match s {
        "三相半桥" | "3相半桥" => Some("phase_bridge"),
        "硬件互锁" => Some("interlock"),
        "欠压关断" => Some("uvlo"),
        "硬件过流锁断" => Some("latched_fault"),
        "复位" => Some("reset"),
        "限制仅适用于离线设计" | "仅限离线设计" => Some("offline_only"),
        "提供调试端口" | "调试端口" => Some("debug_interface"),
        "启动选择" | "启动配置" => Some("boot_select"),
        "全套时钟复位与供电" | "完整时钟复位与供电" => Some("clock_reset_power"),
        "USB2.0全速设备" | "USB2.0FS设备" => Some("usb_device_fs"),
        "SWD" => Some("swd"),
        "MCU" => Some("mcu"),
        "每个电源域独立去耦" | "各电源域独立去耦" => Some("decoupling"),
        "支持两种插入方向" | "支持正反插" | "正反插" => Some("reversible"),
        "接口侧有静电保护" | "接口ESD保护" | "接口侧静电保护" => Some("esd"),
        "分别引出端子" => Some("separate"),
        "提供方向控制" | "方向控制" => Some("direction"),
        "上电默认接收状态" | "上电默认接收" => Some("rx_default"),
        "SPI输出" | "输出SPI" => Some("spi_out"),
        "单端" => Some("single_ended"),
        _ => None,
    };
    if let Some(k) = fixed {
        return Ok(vec![flag(k)]);
    }
    if let Some(bus) = s
        .strip_prefix("具有外部存储控制器的MPU配")
        .or_else(|| s.strip_prefix("带外部存储控制器的MPU配"))
    {
        let width = bus
            .strip_suffix("位总线")
            .ok_or("E_UNIT memory bus width")?;
        return Ok(vec![flag("mpu_emif"), ("bus_bits", count(width)?)]);
    }
    if let Some(capacity) = s
        .strip_prefix("容量≥")
        .and_then(|s| s.strip_suffix("MiB的DDR3L"))
    {
        return Ok(vec![flag("ddr3l"), ("minimum_mib", count(capacity)?)]);
    }
    if s.ends_with("T/s") {
        return Ok(vec![(
            "mtps",
            json!(exact(measure(s, "T/s", 1e-6)?, "MT/s")?),
        )]);
    }
    for (prefix, key, tol) in [("CK差分", "ck_ohm", "ck_tol"), ("单端", "se_ohm", "se_tol")] {
        if let Some(v) = s.strip_prefix(prefix) {
            return Ok(pair(key, tol, tolerance(v, "Ohm")?));
        }
    }
    if let Some(limit) = s
        .strip_prefix("字节内DQ与DQS飞行时间差≤")
        .or_else(|| s.strip_prefix("字节内DQ与DQS时延差≤"))
    {
        return Ok(vec![(
            "max_byte_skew_ps",
            json!(measure(limit, "s", 1e12)?),
        )]);
    }
    if let Some(v) = s.strip_suffix("输入").or_else(|| s.strip_suffix("供电")) {
        if v.contains('至') {
            return Err("E_UNSUPPORTED supply interval".into());
        }
        return Ok(pair("supply_v", "input_tolerance", tolerance(v, "V")?));
    }
    if let Some(v) = s.strip_suffix("逻辑两路独立") {
        return Ok(vec![
            ("logic_v", json!(measure(v, "V", 1.)?)),
            flag("independent"),
        ]);
    }
    for (prefix, k, u, scale) in [
        ("源阻抗", "source_ohm", "Ohm", 1.),
        ("总电流≤", "max_ma", "A", 1000.),
        ("对内偏斜≤", "max_skew_ps", "s", 1e12),
        ("全温输入折算总误差≤", "max_input_error_mv", "V", 1e3),
        ("参考纹波峰峰值≤", "max_reference_pp_mv", "V", 1e3),
    ] {
        if let Some(v) = s.strip_prefix(prefix) {
            let is_bound = k == "source_ohm" && v.starts_with('≤');
            let mut f = vec![(
                k,
                json!(measure(
                    if is_bound { &v['≤'.len_utf8()..] } else { v },
                    u,
                    scale
                )?),
            )];
            if is_bound {
                f.push(flag("source_limit"))
            }
            return Ok(f);
        }
    }
    if let Some(v) = s.strip_prefix("VBUS") {
        let (v, a) = v.split_once("总电流≤").ok_or("E_MISSING VBUS current")?;
        return Ok(vec![
            ("vbus_v", json!(range(v, "V")?)),
            ("max_ma", json!(measure(a, "A", 1e3)?)),
        ]);
    }
    if let Some(v) = s
        .strip_prefix("D+/D-目标差分")
        .or_else(|| s.strip_prefix("差分阻抗"))
    {
        return Ok(pair("ohm", "ohm_tol", tolerance(v, "Ohm")?));
    }
    for prefix in [
        "USB-CUSB2.0全速设备转",
        "Type-CUSB2.0全速设备转",
        "USB2.0全速设备USB-C转",
    ] {
        if let Some(v) = s.strip_prefix(prefix).and_then(|a| a.strip_suffix("UART")) {
            return Ok(vec![
                flag("usb_fs_c"),
                ("logic_v", json!(measure(v, "V", 1.)?)),
            ]);
        }
    }
    for (prefix, k) in [("经典CAN", "can_bps"), ("半双工RS485", "rs485_bps")] {
        if let Some(v) = s.strip_prefix(prefix) {
            return Ok(vec![(k, json!(exact(measure(v, "bps", 1.)?, k)?))]);
        }
    }
    if let Some(v) = s
        .strip_prefix("允许独立接入或移除")
        .or_else(|| s.strip_prefix("独立可拆"))
        .and_then(|v| v.strip_suffix("终端"))
    {
        return Ok(pair(
            "termination_ohm",
            "termination_tolerance",
            tolerance(v, "Ohm")?,
        ));
    }
    if let Some(v) = s.strip_suffix("球").or_else(|| s.strip_suffix("球BGA")) {
        return Ok(vec![(
            "min_balls",
            count(v.strip_prefix('≥').ok_or("E_MISSING minimum balls")?)?,
        )]);
    }
    if let Some(v) = s.strip_prefix("球距≤") {
        let (n, mcu) = v.strip_suffix("的MCU").map_or((v, false), |u| (u, true));
        let mut a = vec![(
            "max_pitch_um",
            json!(exact(measure(n, "m", 1e6)?, "pitch")?),
        )];
        if mcu {
            a.push(flag("mcu"))
        }
        return Ok(a);
    }
    if let Some(n) = s
        .strip_prefix("片上存储≥")
        .or_else(|| s.strip_prefix("Flash≥"))
        .and_then(|v| v.strip_suffix("KiB"))
    {
        return Ok(vec![("min_flash_kib", count(n)?)]);
    }
    if let Some(p) = s
        .strip_prefix("最坏各域静态压降≤标称")
        .or_else(|| s.strip_prefix("各域静态压降≤"))
    {
        return Ok(vec![("max_drop_fraction", json!(pct(p)?))]);
    }
    if let Some(v) = s.strip_prefix("直流满量程误差≤") {
        return Ok(vec![("max_dc_fraction", json!(pct(v)?))]);
    }
    if let Some(v) = s
        .strip_suffix("SPI输出")
        .or_else(|| s.strip_prefix("输出SPI"))
    {
        return Ok(vec![
            flag("spi_out"),
            ("logic_v", json!(measure(v, "V", 1.)?)),
        ]);
    }
    if let Some((n, v)) = s.split_once('路') {
        match v {
            "GPIO" => return Ok(vec![("gpio", count(n)?)]),
            "UART" => return Ok(vec![("uart", count(n)?)]),
            _ => {}
        }
        if let Some(t) = v.strip_prefix("SPI各") {
            return Ok(vec![
                ("spi", count(n)?),
                ("spi_hz", json!(exact(measure(t, "Hz", 1.)?, "clock")?)),
            ]);
        }
        if n != "每" && v.ends_with('V') {
            let mut facts = vec![("channels", count(n)?)];
            let v = if let Some(t) = v.strip_prefix("单端") {
                facts.push(flag("single_ended"));
                t
            } else {
                v
            };
            facts.push(("input_v", json!(range(v, "V")?)));
            return Ok(facts);
        }
    }
    let (n, filter) = s
        .strip_prefix("每路经抗混叠滤波送入")
        .map_or((s, false), |v| (v, true));
    if let Some(v) = n
        .strip_suffix("位或更高ADC")
        .or_else(|| n.strip_suffix("位以上"))
        .or_else(|| n.strip_prefix('≥').and_then(|v| v.strip_suffix("位ADC")))
    {
        let mut f = vec![("min_bits", count(v)?)];
        if filter {
            f.push(flag("anti_alias"))
        }
        return Ok(f);
    }
    if let Some(v) = s.strip_prefix("每路≥").or_else(|| {
        s.strip_prefix('以')
            .and_then(|v| v.strip_suffix("每通道采样"))
    }) {
        return Ok(vec![("rate_hz", json!(measure(v, "S/s", 1.)?))]);
    }
    if let Some((band, limit)) = s.split_once("衰减≤") {
        let [lo, hi] = range(band.strip_prefix("通带").ok_or("E_MISSING passband")?, "Hz")?;
        if lo != 0. {
            return Err("E_UNSUPPORTED nonzero passband start".into());
        }
        return Ok(vec![
            ("pass_hz", json!(hi)),
            ("max_loss_db", json!(measure(limit, "dB", 1.)?)),
        ]);
    }
    if let Some((band, limit)) = s.split_once("衰减≥") {
        return Ok(vec![
            ("stop_hz", json!(measure(band, "Hz", 1.)?)),
            ("min_stop_db", json!(measure(limit, "dB", 1.)?)),
        ]);
    }
    Err(format!("E_UNSUPPORTED clause {s}"))
}
pub fn parse_all(text: &str) -> Res<(Value, Value)> {
    let mut values = json!({});
    let mut origin = json!({});
    for (idx, raw) in text
        .split(['，', '。', '；', '、', ';', '\n', ',', '并', '及'])
        .enumerate()
    {
        let s = normalize(raw)?;
        if s.is_empty() {
            continue;
        }
        let facts = parse_clause(&s).map_err(|e| format!("{e} at clause {}", idx + 1))?;
        for (key, value) in facts {
            if let Some(prev) = values.get(key)
                && *prev != value
            {
                return Err(format!(
                    "E_CONFLICT {key} {prev} vs {value} at clauses {} and {}",
                    origin[key],
                    idx + 1
                ));
            }
            values[key] = value;
            if origin[key].is_null() {
                origin[key] = json!([])
            }
            origin[key].as_array_mut().unwrap().push(json!(idx + 1));
        }
    }
    Ok((values, origin))
}
