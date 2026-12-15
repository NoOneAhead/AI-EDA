//! Compile two controlled sub-briefs without allowing a nested board.
use super::*;
pub(super) fn compile_pair(r: &Brief, size: [u64; 2]) -> Res<(Value, Value, Value)> {
    require(
        r.layers == 4
            && r.portfolio.is_none()
            && r.baud.is_none()
            && r.can_ma.is_none()
            && r.rs485_ma.is_none()
            && r.package_revisions.is_empty()
            && !r.link_optimize
            && !r.recover
            && r.signal_policy.is_none()
            && r.precision_conditions.is_empty(),
        "mixed options or stack",
    )?;
    let (m, a) = r
        .text
        .trim()
        .strip_prefix("同板采集。数字域")
        .and_then(|s| s.split_once("模拟域"))
        .ok_or("E_MISSING 同板采集。数字域…模拟域…")?;
    require(
        !m.contains("同板采集")
            && !a.contains("同板采集")
            && m.contains("MCU")
            && a.contains("ADC"),
        "mixed module composition",
    )?;
    let lower = |text: &str, core: Option<f64>| {
        let mut v = json!({"op":"hardware_brief","size_mm":r.size_mm,"layers":r.layers,"text":text,"stage":"compile"});
        if let Some(x) = core {
            v["core_ma"] = json!(x)
        }
        compile(&parse::<Brief>(&v)?)
    };
    let (mut digital, mt, mp) = lower(m, r.core_ma)?;
    let (mut analog, at, ap) = lower(a, None)?;
    require(
        digital["op"] == "mcu_brief"
            && analog["op"] == "analog_capture"
            && analog["channels"] == 2
            && analog.get("max_input_error_mv").is_none(),
        "mixed analogue/MCU pair required",
    )?;
    let intent = &mt["carrier"];
    for (x, y) in [
        ("rail_v", "logic_v"),
        ("supply_v", "supply_v"),
        ("input_tolerance", "input_tolerance"),
    ] {
        if (assembly::number(intent, x)? - assembly::number(&analog, y)?).abs() > 1e-9 {
            return Err(format!("E_CONFLICT shared board {x} vs {y}"));
        }
    }
    require(
        digital["ambient_c"] == analog["ambient_c"],
        "shared ambient",
    )?;
    digital["detail"] = json!(true);
    analog["detail"] = json!(true);
    analog["adc_choice"] = json!("auto");
    analog["stage"] = json!("netlist");
    Ok((
        json!({"op":"mixed_capture","size_um":size,"digital":digital,"analog":analog}),
        json!({"digital":mt,"analog":at}),
        json!({"digital":mp,"analog":ap,"shared":["VIN","GND"],"host":"hardware SCK and MISO, two GPIO selects, no MOSI"}),
    ))
}
