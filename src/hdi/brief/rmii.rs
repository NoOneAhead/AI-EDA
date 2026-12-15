//! Independent RMII peripheral, without an invented MAC or USB subsystem.
use super::*;
use units::{exact, measure, normalize, range, tolerance};

fn limits(value: &str, unit: &str) -> Res<[f64; 2]> {
    if value.contains('至') {
        return range(value, unit);
    }
    let (center, tol) = tolerance(value, unit)?;
    Ok([center - center * tol, center + center * tol])
}
pub(super) fn compile(r: &Brief) -> Res<(Value, Value, Value)> {
    require(
        r.core_ma.is_none()
            && r.baud.is_none()
            && r.can_ma.is_none()
            && r.rs485_ma.is_none()
            && r.portfolio.is_none(),
        "unrelated RMII options",
    )?;
    let mut spec = json!({"op":"rmii_port","layers":r.layers,"size_mm":r.size_mm,"stage":"review"});
    let mut trace = json!({});
    for raw in r
        .text
        .split(['。', '，', '、', '；', ';', ',', '\n'])
        .filter(|v| !v.trim().is_empty())
    {
        let s = normalize(raw)?;
        let (key, val) = if matches!(s.as_str(), "RMII以太网接口" | "RMII以太网板" | "RMII接口板")
        {
            ("interface", json!("RMII"))
        } else if matches!(
            s.as_str(),
            "集成磁性器件的RJ45" | "带磁性器件的RJ45" | "RJ45带网络变压器"
        ) {
            ("magnetics", json!(true))
        } else if let Some(n) = s.strip_suffix("供电").or_else(|| s.strip_suffix("输入")) {
            ("supply_v", json!(limits(n, "V")?))
        } else if let Some(n) = s.strip_suffix("Mbps") {
            (
                "speed_mbps",
                json!(n.parse::<u32>().map_err(|_| "E_UNIT Mbps")?),
            )
        } else if let Some(n) = s
            .strip_prefix("差分阻抗")
            .or_else(|| s.strip_prefix("MDI差分阻抗"))
        {
            ("diff_ohm", json!(limits(n, "Ohm")?))
        } else if let Some(n) = s
            .strip_prefix("对内偏斜≤")
            .or_else(|| s.strip_prefix("对内时延差≤"))
        {
            ("skew_ps", json!(measure(n, "s", 1e12)?))
        } else if let Some(n) = s
            .strip_prefix("板载时钟")
            .or_else(|| s.strip_prefix("外部时钟"))
        {
            if exact(measure(n, "Hz", 1.)?, "RMII clock")? != 50_000_000 {
                return Err("E_CONFLICT RMII clock must be 50 MHz".into());
            }
            (
                "clock",
                json!(if s.starts_with("板载") {
                    "on_board"
                } else {
                    "external"
                }),
            )
        } else {
            return Err(format!("E_UNSUPPORTED RMII clause {raw}"));
        };
        if trace.get(key).is_some() {
            return Err(format!("E_CONFLICT duplicate RMII {key}"));
        }
        trace[key] = json!(raw);
        if !matches!(key, "interface" | "magnetics") {
            spec[key] = val;
        }
    }
    fields(
        &trace,
        "interface supply_v speed_mbps clock diff_ohm skew_ps",
        "magnetics",
    )?;
    ether::phy::validate(&spec)?;
    Ok((
        spec,
        json!({"clauses":trace}),
        json!({"fixture":"2.54 mm headers","line_um":150,"gap_um":150,
 "min_finished_um":250,"regulator":"external","clock_hz":50000000,"drive_model":"not supplied"}),
    ))
}
