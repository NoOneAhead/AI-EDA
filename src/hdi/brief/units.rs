use super::*;

pub fn measure(s: &str, unit: &str, scale: f64) -> Res<f64> {
    if !s.trim_end().replace('Ω', "Ohm").ends_with(unit) {
        return Err(format!("E_UNIT {s} needs {unit}"));
    }
    let n = crate::electric::ir::decimal_quantity(&json!(s), unit)? * scale;
    if !n.is_finite() || n < 0. || n > 1e15 {
        return Err(format!("E_RANGE {s}"));
    }
    Ok(n)
}
pub fn exact(n: f64, label: &str) -> Res<u64> {
    if n < 1. || n > 1e12 || !n.is_finite() || (n - n.round()).abs() > 1e-8 {
        return Err(format!("E_INTEGER {label}"));
    }
    Ok(n.round() as u64)
}
pub fn count(n: &str) -> V {
    let n = match n {
        "一" | "单" => 1,
        "二" | "两" | "双" => 2,
        "三" => 3,
        "四" => 4,
        "五" => 5,
        "六" => 6,
        "七" => 7,
        "八" => 8,
        _ => n.parse::<u32>().map_err(|_| format!("E_INTEGER {n}"))?,
    };
    if n == 0 {
        return Err("E_RANGE count".into());
    }
    Ok(json!(n))
}
pub fn pct(s: &str) -> Res<f64> {
    let n = s
        .strip_suffix('%')
        .ok_or("E_UNIT expected %")?
        .parse::<f64>()
        .map_err(|_| "E_UNIT percentage")?;
    if !(0.0..100.0).contains(&n) {
        return Err(format!("E_RANGE {s}"));
    }
    Ok(n / 100.)
}
pub fn tolerance(s: &str, unit: &str) -> Res<(f64, f64)> {
    let (n, t) = s.split_once('±').ok_or("E_MISSING tolerance")?;
    Ok((measure(n, unit, 1.)?, pct(t)?))
}
// When a prefix is written only once it applies to both ends, e.g. 1 至 3 mV.
pub fn range(s: &str, unit: &str) -> Res<[f64; 2]> {
    let (l, r) = s.split_once('至').ok_or("E_MISSING interval")?;
    let hi = measure(r, unit, 1.)?;
    let suffix = r.trim_start_matches(|c: char| c.is_ascii_digit() || c == '.');
    let lo = if l.chars().last().is_some_and(|c| c.is_ascii_digit()) {
        measure(&format!("{l}{suffix}"), unit, 1.)?
    } else {
        measure(l, unit, 1.)?
    };
    if lo >= hi {
        return Err(format!("E_CONFLICT interval {s}"));
    }
    Ok([lo, hi])
}
pub fn normalize(s: &str) -> Res<String> {
    let mut prev_digit = false;
    let mut gap = false;
    let mut buf = String::new();
    for c in s.chars() {
        if c.is_whitespace() {
            gap = true;
            continue;
        }
        if gap
            && prev_digit
            && c.is_ascii_digit()
            && !buf.ends_with("RS-485")
            && !buf.ends_with("RS485")
        {
            return Err("E_UNIT separated digits".into());
        }
        prev_digit = c.is_ascii_digit();
        gap = false;
        buf.push(c);
    }
    Ok(buf
        .replace("<=", "≤")
        .replace(">=", "≥")
        .replace("+/-", "±")
        .replace("不超过", "≤")
        .replace("不少于", "≥")
        .replace("至少", "≥")
        .replace(['~', '～', '到'], "至")
        .replace('−', "-")
        .replace("欧姆", "Ω")
        .replace("Mbit/s", "Mbps")
        .replace("kbit/s", "kbps")
        .replace("RS-485", "RS485")
        .replace("双通道", "双路")
        .replace("每路采样率", "每路"))
}

#[test]
fn prefixes_preserve_spec_identity() {
    for s in ["3300mV", "3.3e3mV", "0.0033kV", "3300000µV"] {
        assert_eq!(
            measure(s, "V", 1.).unwrap(),
            measure("3.3V", "V", 1.).unwrap()
        )
    }
}
