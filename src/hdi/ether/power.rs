//! Share the buck selector and land generator. Preserve the land keepout
//! independently of all floorplanning and route choices.
use super::*;

fn import(b: &mut Book, d: &Value, mpn: &str) -> Res<()> {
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
pub(super) fn load(b: &mut Book, q: &Request) -> V {
    let d = buck::electrical(
        q.vin_v,
        q.ambient_c,
        q.max_rise_k,
        0.03,
        &[
            buck::Output {
                voltage_v: 5.,
                rated_a: 0.2,
            },
            buck::Output {
                voltage_v: 3.3,
                rated_a: 1.0,
            },
        ],
    )?;
    for branch in d["branches"].as_array().ok_or("E_BUCK branches")? {
        for k in ["regulator", "inductor", "top", "bottom", "input_hf", "boot"] {
            import(b, &d, text(branch, k)?)?
        }
        for k in ["input_caps", "output_caps"] {
            for c in parse::<Vec<String>>(&branch[k])? {
                import(b, &d, &c)?
            }
        }
    }
    Ok(d)
}

pub(super) fn build(sys: &mut System, d: &Value) -> Res<()> {
    sys.header("JPWR", "two", &[("VIN", "source"), ("GND", "source")])?;
    for (branch, rail) in d["branches"]
        .as_array()
        .ok_or("E_BUCK branches")?
        .iter()
        .zip(["V5", "V33"])
    {
        let s = text(branch, "id")?;
        let (sw, fb, boot) = (&format!("SW{s}"), &format!("FB{s}"), &format!("BOOT{s}"));
        let u = format!("U{s}");
        sys.add(
            &u,
            text(branch, "regulator")?,
            &["GND", sw, "VIN", fb, "VIN", boot],
        )?;
        let mut nearby = vec![];
        for (tag, mpn, net1, net2) in [
            (
                "I0",
                parse::<String>(&branch["input_caps"][0])?,
                "VIN",
                "GND",
            ),
            ("I1", parse(&branch["input_caps"][1])?, "VIN", "GND"),
            ("C", parse(&branch["input_hf"])?, "VIN", "GND"),
            ("B", parse(&branch["boot"])?, boot, sw),
            ("L", parse(&branch["inductor"])?, sw, rail),
            ("O0", parse(&branch["output_caps"][0])?, rail, "GND"),
            ("O1", parse(&branch["output_caps"][1])?, rail, "GND"),
            ("T", parse(&branch["top"])?, rail, fb),
            ("R", parse(&branch["bottom"])?, fb, "GND"),
        ] {
            let id = format!("{tag}{s}");
            sys.add(&id, &mpn, &[net1, net2])?;
            if tag == "L" {
                sys.feed(2)?;
                sys.keepout[&id] = d["parts"][&mpn]["route_keepout_um"].clone();
            }
            nearby.push(id);
        }
        sys.group(&u, "switching", None, &nearby);
        sys.near
            .push(json!([format!("{u}.3"), format!("C{s}"), 5000]));
    }
    Ok(())
}
