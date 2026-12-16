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

/// The synchronous converter cell shared by standalone and embedded supplies.
/// Its inductor is physically passive. A host that models a powered output
/// may declare that separately at its own system boundary.
pub(in crate::hdi) fn branch(
    a: &mut Assembly,
    b: &Book,
    row: &Value,
    input: &str,
    return_net: &str,
    output: &str,
) -> Res<Vec<String>> {
    let id = text(row, "id")?;
    let reg = text(row, "regulator")?;
    let card = b.get(reg)?;
    require(
        card.functions == ["GND", "SW", "VIN", "FB", "EN", "CB"]
            && card.roles
                == [
                    "ground_in",
                    "output",
                    "power_in",
                    "input",
                    "input",
                    "passive",
                ]
            && [input, return_net, output].into_iter().all(ident)
            && Set::from([input, return_net, output]).len() == 3,
        "unsupported buck pin map or shorted branch",
    )?;
    let sw = format!("SW{id}");
    let fb = format!("FB{id}");
    let boot = format!("BOOT{id}");
    let [ci, cj]: [String; 2] = parse(&row["input_caps"])?;
    let [co, cp]: [String; 2] = parse(&row["output_caps"])?;
    a.add(
        b,
        &format!("U{id}"),
        reg,
        Assignment::ordered(&[return_net, &sw, input, &fb, input, &boot]),
    )?;
    let mut members = Vec::new();
    for (tag, mpn, pos, neg) in [
        ("I0", ci.as_str(), input, return_net),
        ("I1", cj.as_str(), input, return_net),
        ("C", text(row, "input_hf")?, input, return_net),
        ("B", text(row, "boot")?, boot.as_str(), sw.as_str()),
        ("L", text(row, "inductor")?, sw.as_str(), output),
        ("O0", co.as_str(), output, return_net),
        ("O1", cp.as_str(), output, return_net),
        ("T", text(row, "top")?, output, fb.as_str()),
        ("R", text(row, "bottom")?, fb.as_str(), return_net),
    ] {
        let name = format!("{tag}{id}");
        require(
            b.get(mpn)?.roles == ["passive", "passive"],
            "buck passive pin map",
        )?;
        a.add(b, &name, mpn, Assignment::ordered(&[pos, neg]))?;
        members.push(name);
    }
    Ok(members)
}
