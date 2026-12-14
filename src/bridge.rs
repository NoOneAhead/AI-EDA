//! Projection from the placed schematic and sealed component catalogue.
//! No copper is downcast. The caller chooses a manufacturing process explicitly.
use crate::{
    catalog, footprint,
    model::{Part, Pt, Res},
};
use serde_json::{Value, json};
fn package(p: &Part, stage: &Value, height: i64) -> Res<Value> {
    let mut src = p.clone();
    src.center = Pt(0, 0);
    src.face = 1;
    src.rot = 0;
    let (pads, box_) = footprint::geometry(&src);
    let mut sites = vec![];
    let mut lands = json!({});
    for (i, pad) in pads.iter().enumerate() {
        if pad.drill != 0 {
            return Err(format!(
                "E_PROJECTION {} PTH component requires plated pin model",
                p.id
            ));
        }
        let k = (i + 1).to_string();
        let a = &stage["pins"][i];
        let role = match a["role"].as_str() {
            Some("ground_in") => "ground",
            Some("power_in") => "power",
            Some("output") => "output",
            Some("nc") => "nc",
            _ => "signal",
        };
        let name = a["name"].as_str().unwrap_or(&k);
        sites.push(json!([k, name, role, pad.at, k]));
        let openings = pad.openings(4);
        let mask = pad.openings(2);
        let paste = openings.first().map_or(pad.size, |v| v.1);
        let offsets: Vec<_> = openings.iter().map(|v| v.0.minus(pad.at)).collect();
        if mask.len() != 1 || mask[0].0 != pad.at || openings.iter().any(|v| v.1 != paste) {
            return Err("E_PROJECTION aperture".into());
        }
        lands[&k] = json!({"size":pad.size,"rect":!pad.round,"mask":mask[0].1,"paste":paste,"paste_offsets":offsets,"smd":mask[0].1.0<pad.size.0})
    }
    Ok(
        json!({"body":box_.hi.minus(box_.lo),"court":0,"tolerance":0,"height":height,"kind":"projection","sites":sites,"lands":lands,"source":{"generator":"footprint::geometry","height_basis":"caller","geometry":stage["geometry"],"sources":stage["sources"]}}),
    )
}
pub(crate) fn project(q: &Value) -> Res<Value> {
    let height = q["height_um"]
        .as_i64()
        .filter(|n| (1..=30000).contains(n))
        .ok_or("E_HEIGHT explicit envelope")?;
    if let Some(mpn) = q["mpn"].as_str() {
        let dev = catalog::load(mpn, false)?;
        let p = Part {
            id: "U".into(),
            face: 1,
            center: Pt(0, 0),
            rot: 0,
            pattern: Some(dev.pattern.clone()),
            value: mpn.into(),
            kind: "custom".into(),
        };
        let mut v = package(&p, &dev.raw, height)?;
        v["source"]["digest"] = json!(dev.digest);
        return Ok(v);
    }
    let board = crate::lang::parse(q["text"].as_str().ok_or("E_BOARD text")?)?;
    let mut parts = vec![];
    for p in &board.parts {
        let dev = board.electrical.devices.get(&p.id);
        let stage = dev.map_or(&Value::Null, |k| &board.electrical.models[k].raw);
        let mut pack = package(p, stage, height)?;
        let mut bind = json!({});
        for a in pack["sites"].as_array_mut().unwrap() {
            let key = a[0].as_str().unwrap().to_string();
            let pad = board.pad(&format!("{}.{}", p.id, key))?;
            if pad.net.is_empty() {
                a[2] = json!("unused")
            } else {
                bind[&key] = json!(pad.net)
            }
        }
        parts.push(json!({"id":p.id,"at":p.center,"rot":p.rot,"bottom":p.face!=1,"mpn":dev.unwrap_or(&p.kind),"bind":bind,"package":pack}))
    }
    let copper: Vec<_> = board.stack.copper.iter().map(|c| c.thickness).collect();
    let dielectric: Vec<_> = board
        .stack
        .dielectrics
        .iter()
        .map(|c| c.thickness)
        .collect();
    let planes: std::collections::BTreeMap<_, _> = board
        .stack
        .copper
        .iter()
        .enumerate()
        .filter_map(|(i, c)| c.plane.as_ref().map(|s| (i + 1, s)))
        .collect();
    let pins = board
        .pads
        .iter()
        .map(|p| json!([p.id, p.at, p.net, p.face]))
        .collect::<Vec<_>>();
    Ok(
        json!({"parts":parts,"size":board.size,"copper":copper,"dielectric":dielectric,"planes":planes,"pins":pins,"scope":"placed endpoints only; declare process, source roles, clearances and constraints before routing. No traces or holes imported."}),
    )
}
pub(crate) fn section(mut section: Value) -> Res<Value> {
    section["op"] = json!("impedance");
    crate::physics::Cache::default().request(None, &section)
}
