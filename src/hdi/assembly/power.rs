//! Reuse signed power-device geometry without rebuilding a power-board DSL.
use super::*;
pub(in crate::hdi) fn import(b: &mut Book, d: &Value, mpn: &str) -> Res<()> {
    if b.parts.contains_key(mpn) {
        return Ok(());
    }
    let p = &d["parts"][mpn];
    let device = crate::catalog::load(mpn, false)?;
    require(device.raw == *p, "buck component identity")?;
    let g = crate::footprint::preview(text(p, "geometry")?, "0")?;
    let mut pads = Vec::new();
    let mut names = Vec::new();
    let mut roles = Vec::new();
    for (i, pad) in g["pads"]
        .as_array()
        .ok_or("E_BUCK pads")?
        .iter()
        .enumerate()
    {
        require(
            pad["shape"] == "rect"
                && pad["copper"].as_array().is_some_and(|a| a.len() == 1)
                && p["pins"][i]["number"] == i + 1,
            "unsupported buck land",
        )?;
        pads.push(parse::<[i32; 4]>(&pad["copper"][0])?);
        names.push(text(&p["pins"][i], "name")?);
        roles.push(text(&p["pins"][i], "role")?);
    }
    let mut body = device.pattern.body;
    if let Some(v) = p["parameters"].get("body_max_um") {
        let Pt(x, y) = parse(v)?;
        body = Pt(body.0.max(x), body.1.max(y));
    }
    let height = p["parameters"]["height_max_mm"]
        .as_f64()
        .map(|v| (1000. * v).ceil() as i32);
    require(
        height.is_some() || p["parameters"]["cap_f"].is_number(),
        "missing buck height",
    )?;
    let r = parse(
        &json!({"package":p["package"],"origin":"center","source":format!("power/devices/{mpn}.json sha256={}",text(&d["sha256"],mpn)?),
        "functions":names,"roles":roles,"pads_um":pads,"npth_um":[],"body_um":body,
        "height_um":height.unwrap_or(3000),"mask_clearance_um":50,"parameters":p["parameters"],"limits":{}}),
    )?;
    b.parts.insert(mpn.into(), r);
    Ok(())
}
