//! Loads on a regulated carrier rail, inferred from the expanded physical pads.
//! This is an upper-voltage, lower-initial-resistance DC screen. Film
//! temperature and dynamic loading remain outside the P70 screen.
use super::*;

pub(in crate::hdi) fn loads(ir: &Value, digital: &Value) -> V {
    let mut extra = json!({});
    let high = number(digital, "rail_v")? * (1. + number(digital, "output_tolerance")?);
    let anchors = ir["bypass"].as_array();
    for (id, part) in ir["bom"].as_object().ok_or("E_MODULE assembly")? {
        let pads = part["pins"].as_object().ok_or("E_MODULE pads")?;
        if pads.len() != 2
            || anchors.is_some_and(|links| links.iter().any(|a| a[0] == format!("{id}.1")))
        {
            continue;
        }
        let net = |name: &str| pads.values().find(|p| p["net"] == name);
        let (Some(line), Some(ret)) = (net("VCC"), net("GND")) else {
            continue;
        };
        let sink = [
            format!("{id}.{}", parse::<usize>(&line["pad"])?),
            format!("{id}.{}", parse::<usize>(&ret["pad"])?),
        ];
        extra[id] = resistor_load(part, sink, high)?;
    }
    Ok(extra)
}

/// Upper DC demand for a passive between VCC and a verified return path.
/// The caller owns connectivity, including any series output stage.
pub(in crate::hdi) fn resistor_load(part: &Value, sink: [String; 2], high: f64) -> V {
    let mpn = text(part, "mpn")?;
    let card = crate::catalog::load(mpn, false)?;
    let fail = |why: &str| format!("E_MODULE_MODEL terminal={} {mpn} VCC load {why}", sink[0]);
    if part["sha256"] != card.digest
        || !card.package.starts_with('R')
        || card.pins.len() != 2
        || !card.pins.iter().all(|(_, role)| *role == Role::Passive)
    {
        return Err(fail(
            "requires a resistor DC model or a verified bypass anchor",
        ));
    }
    let evidence = model(mpn)?.ok_or_else(|| fail("missing resistor model"))?;
    let p = &evidence["parameters"];
    let mut limits = json!({"type":"R","rated_v":p["rated_v"],"rated_w":p["rated_w"]});
    let mut source = json!({});
    dissipation::Book::read()?.bind(&card, &evidence, &mut source, &mut limits)?;
    let tolerance = p["tolerance"]
        .as_f64()
        .filter(|&x| x > 0. && x < 1.)
        .ok_or_else(|| fail("missing initial tolerance"))?;
    if source.get("p70").is_none() || p["nominal"] != card.raw["parameters"]["value"] {
        return Err(fail("missing matched standard P70 evidence"));
    }
    let ohm = crate::electric::ir::num(&p["nominal"], "Ohm")?;
    let minimum = ohm * (1. - tolerance);
    let amps = high / minimum;
    let watts = high * amps;
    let rated = number(&limits, "rated_w")?;
    if minimum <= 0.
        || !amps.is_finite()
        || amps <= 0.
        || watts > rated
        || high > number(&limits, "rated_v")?
    {
        return Err(format!(
            "E_MODULE_POWER terminal={} net=VCC {mpn} demand_w={watts} standard_p70_w={rated} rail_max_v={high}",
            sink[0]
        ));
    }
    Ok(
        json!({"sink":sink,"amps":amps,"mpn":mpn,"model_sha256":evidence["sha256"],
        "ohm":ohm,"tolerance":tolerance,"rail_max_v":high,"power_w":watts,
        "p70":source["p70"],"qualified":false,"scope":"DC at initial tolerance and highest rail. P70 only. Film temperature, drift, AC and pulses unverified."}),
    )
}

pub(in crate::hdi) fn summarize(port: &Value, report: &mut Value) {
    if let Some(m) = port["rail_shunts"].as_object() {
        let sum = |key: &str| m.values().map(|r| r[key].as_f64()).sum::<Option<f64>>();
        report["rail_shunts"] = json!({"count":m.len(),"amps":sum("amps"),"power_w":sum("power_w"),
            "basis":"initial_tolerance_max_vcc","film_temperature":"UNKNOWN"});
    }
}
