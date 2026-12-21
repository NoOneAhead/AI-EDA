//! Dimensioned observations. Keep the test condition and kind with each value.
use super::*;
fn split(s: &str) -> Res<(f64, &str)> {
    let s = s.trim();
    let b = s.as_bytes();
    let mut i = usize::from(matches!(b.first(), Some(b'+' | b'-')));
    while matches!(b.get(i), Some(b'0'..=b'9' | b'.')) {
        i += 1
    }
    if matches!(b.get(i), Some(b'E' | b'e'))
        && matches!(b.get(i + 1), Some(b'+' | b'-' | b'0'..=b'9'))
    {
        i += 1;
        if matches!(b.get(i), Some(b'+' | b'-')) {
            i += 1
        }
        while matches!(b.get(i), Some(b'0'..=b'9')) {
            i += 1
        }
    }
    let n = s[..i]
        .parse::<f64>()
        .ok()
        .filter(|x| x.is_finite())
        .ok_or("E_UNIT number")?;
    Ok((n, s[i..].trim()))
}
fn convert(s: &str) -> Res<(f64, String)> {
    let (v, unit) = split(s)?;
    if matches!(unit, "kOhm" | "MOhm") {
        // Scale the original decimal literal before rounding to binary64.
        let digits = s
            .trim()
            .strip_suffix(unit)
            .ok_or("E_UNIT number")?
            .trim_end();
        let (mantissa, exp) = digits.split_once(['e', 'E']).unwrap_or((digits, "0"));
        let exp = exp
            .parse::<i32>()
            .ok()
            .and_then(|e| e.checked_add(if unit == "kOhm" { 3 } else { 6 }))
            .ok_or("E_UNIT number")?;
        let exact = format!("{mantissa}e{exp}")
            .parse::<f64>()
            .ok()
            .filter(|x| x.is_finite())
            .ok_or("E_UNIT number")?;
        return Ok((exact, "Ohm".into()));
    }
    let (factor, name) = match unit {
        "°C" | "degC" | "Celsius" => return Ok((v + 273.15, "K".into())),
        "%" => (1e-2, "ratio"),
        "ppm" => (1e-6, "ratio"),
        "ppm/K" | "ppm/°C" => (1e-6, "1/K"),
        "mil" => (0.0000254, "m"),
        "1" => (1., "ratio"),
        _ => {
            let base = [
                "Ohm", "Hz", "W", "V", "A", "s", "F", "H", "J", "K", "m", "g", "C", "dB", "dBm",
                "V/s", "A/s", "V/√Hz", "K/W", "W/K", "1/K", "J/K", "W/mK", "kg/m3", "rad", "mol",
                "cd", "ratio",
            ];
            let mut found = None;
            for (p, f) in [
                ("", 1.),
                ("f", 1e-15),
                ("p", 1e-12),
                ("n", 1e-9),
                ("u", 1e-6),
                ("m", 1e-3),
                ("c", 1e-2),
                ("k", 1e3),
                ("M", 1e6),
                ("G", 1e9),
                ("T", 1e12),
            ] {
                if let Some(rest) = unit.strip_prefix(p)
                    && base.contains(&rest)
                {
                    if !p.is_empty() && matches!(rest, "dB" | "dBm" | "ratio" | "kg/m3" | "1/K") {
                        break;
                    }
                    found = Some(if rest == "g" {
                        (f * 0.001, "kg")
                    } else {
                        (f, rest)
                    });
                    break;
                }
            }
            found.ok_or("E_UNIT dimension")?
        }
    };
    Ok((v * factor, name.to_string()))
}
pub(super) fn normalized(raw: &str) -> String {
    raw.replace(['µ', 'μ'], "u")
        .replace(['Ω', 'Ω'], "Ohm")
        .replace("ohm", "Ohm")
        .replace('−', "-")
        .replace("+/-", "±")
}
fn spread(a: &str, unit: &str, nom: f64) -> Res<f64> {
    let (n, u) = convert(&a.replace("°C", "K").replace("degC", "K"))?;
    if n < 0. {
        return Err("E_RANGE tolerance".into());
    }
    if u == "ratio" {
        Ok(n * nom.abs())
    } else if u == unit {
        Ok(n)
    } else {
        Err("E_UNIT tolerance".into())
    }
}
pub fn parse(q: &Value) -> V {
    let raw = normalized(text(q, "text")?);
    let (s, condition) = raw
        .split_once(" at ")
        .or_else(|| raw.split_once(" under "))
        .map_or(
            (
                raw.as_str(),
                q.get("condition").cloned().unwrap_or(Value::Null),
            ),
            |(a, b)| (a, json!(b)),
        );
    let (s, kind) = [
        "continuous",
        "peak",
        "RMS",
        "typical",
        "minimum",
        "maximum",
        "nominal",
    ]
    .into_iter()
    .find_map(|k| s.strip_suffix(k).map(|a| (a.trim(), k)))
    .unwrap_or((s.trim(), q["kind"].as_str().unwrap_or("unspecified")));
    let (mut closed, mut tol) = ([true, true], false);
    let (value, lo, hi, unit) = if s.starts_with(['[', '(']) && s.ends_with([']', ')']) {
        closed = [s.starts_with('['), s.ends_with(']')];
        let (a, b) = s[1..s.len() - 1]
            .split_once(',')
            .ok_or("E_RANGE interval")?;
        let (x, u) = convert(a)?;
        let (y, w) = convert(b)?;
        if u != w {
            return Err("E_UNIT interval".into());
        }
        (None, x, y, u)
    } else {
        let (s, pm) = s
            .split_once('±')
            .map_or((s, None), |(a, b)| (a, Some((b, b))));
        let (s, pm) = if let Some((a, d)) = s.split_once(" +") {
            let (p, m) = d.split_once("/-").ok_or("E_RANGE asymmetric")?;
            (a, Some((p, m)))
        } else {
            (s, pm)
        };
        let (v, u) = convert(s)?;
        let (l, h) = if let Some((p, m)) = pm {
            tol = true;
            (v - spread(m, &u, v)?, v + spread(p, &u, v)?)
        } else {
            (v, v)
        };
        (Some(v), l, h, u)
    };
    if lo > hi
        || lo == hi && closed.contains(&false)
        || !lo.is_finite()
        || !hi.is_finite()
        || (q["positive"] == true && lo <= 0.)
        || (unit == "K" && lo < 0.)
    {
        return Err("E_RANGE invalid quantity".into());
    }
    if let Some(u) = q["unit"].as_str()
        && normalized(u) != unit
    {
        return Err("E_UNIT dimension mismatch".into());
    }
    Ok(
        json!({"value":value,"unit":unit,"low":lo,"high":hi,"closed":closed,"tolerance":tol,"kind":kind,"condition":condition,"guaranteed":false}),
    )
}
pub fn number(x: &Value, dim: &str) -> Res<f64> {
    if let Some(n) = x.as_f64() {
        return Ok(n);
    }
    let s = normalized(x.as_str().ok_or("E_UNIT value")?);
    let (n, u) = convert(&s)?;
    if u != dim || !n.is_finite() {
        return Err("E_UNIT filter".into());
    }
    Ok(n)
}
