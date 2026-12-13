//! Dimension-driven reusable parts for fixtures, package families and detailed vendor solids.
use super::*;
pub(super) fn dimensions(v: &Value) -> Res<()> {
    ensure(arr(&v["dimensions"]).len() == 3, "three dimension rows")?;
    text(&v["source"])?;
    for row in arr(&v["dimensions"]) {
        let mut prev = 0.;
        ensure(arr(row).len() == 3, "min / typical / max")?;
        for val in arr(row).iter().filter(|v| !v.is_null()) {
            let t = pos(val)?;
            ensure(prev <= t, "inverted dimension limits")?;
            prev = t;
        }
        ensure(prev > 0., "missing dimension")?
    }
    Ok(())
}
fn count(v: &Value) -> Res<usize> {
    v.as_u64()
        .filter(|n| (1..=256).contains(n))
        .map(|n| n as usize)
        .ok_or("E_3D feature count".into())
}
// The caller specifies package coordinates. No guessed lead dimensions or implicit numbering.
pub(super) fn features(model: &Value) -> Res<Vec<(String, Frame, Value, Value)>> {
    let mut rows = vec![];
    for (name, v) in obj(&model["features"]) {
        ensure(!name.contains('/') && !name.is_empty(), "feature id")?;
        let [nx, ny] = if let Some(g) = v.get("grid") {
            [count(&g[0])?, count(&g[1])?]
        } else {
            [1, 1]
        };
        ensure(rows.len() + nx * ny <= 4096, "feature budget")?;
        let pitch = if nx * ny == 1 {
            O
        } else {
            V(num(&v["pitch"][0])?, num(&v["pitch"][1])?, 0.)
        };
        ensure(
            (nx == 1 || pitch.0 != 0.) && (ny == 1 || pitch.1 != 0.),
            "zero pitch",
        )?;
        let start = Frame::read(v)?;
        let role = text(&v["role"])?;
        let shape = &v["shape"];
        Solid::build(shape)?;
        if let Some(labels) = v.get("pins") {
            ensure(arr(labels).len() == nx * ny, "pin map size")?
        }
        for j in 0..ny {
            for i in 0..nx {
                let id = if nx * ny == 1 {
                    name.clone()
                } else {
                    format!("{name}/{i}-{j}")
                };
                let f = start.then(Frame {
                    p: V(pitch.0 * i as f64, pitch.1 * j as f64, 0.),
                    ..Frame::default()
                });
                let meta = json!({"role":role,"pin":v["pins"][j*nx+i],"source":v.get("source").unwrap_or(&model["source"]),"seat":v["seat"]==true});
                rows.push((id, f, shape.clone(), meta))
            }
        }
    }
    Ok(rows)
}
pub(super) fn generate(m: &Value) -> Res<Value> {
    ensure(m["unit"] == "um", "model unit")?;
    dimensions(m)?;
    let id = text(&m["id"])?;
    let family = text(&m["family"])?;
    let level = text(&m["level"])?;
    ensure(matches!(level, "L0" | "L1" | "L2"), "model level")?;
    let complete = arr(&m["dimensions"]).iter().all(|r| r[2].is_number());
    let quality = if !complete || m["estimate"] == true || m.get("standoff").is_none() {
        "unknown"
    } else {
        "conditional"
    };
    let [x, y, z] = [0, 1, 2].map(|i| {
        let r = &m["dimensions"][i];
        r[2].as_f64()
            .or_else(|| r[1].as_f64())
            .or_else(|| r[0].as_f64())
            .unwrap()
    });
    let offset = number(m, "standoff", 0.)?;
    ensure(offset >= 0., "negative standoff")?;
    let body = match family {
        "can" | "electrolytic" | "screw" | "post" => {
            ensure(x == y, "diameter mismatch")?;
            cylinder(x * 0.5, z)
        }
        "washer" | "nut" => {
            let r = pos(&m["bore"])? * 0.5;
            ensure(x == y && 2. * r < x, "bore")?;
            rings(
                &[
                    circle(O, x * 0.5, if family == "nut" { 6 } else { 48 }),
                    circle(O, r, 48),
                ],
                z,
            )
        }
        _ => cuboid(x, y, z),
    };
    let def = m.get("body").unwrap_or(&body);
    let surface = Solid::build(def)?;
    let bbox = surface.bounds(Frame::default());
    ensure(
        (bbox.size() - V(x, y, z)).norm() < EPS,
        "body dimension mismatch",
    )?;
    let mut objects = json!({});
    objects[id] = json!({"role":"frame"});
    objects[format!("{id}/body")] = json!({"role":"component","parent":id,"owner":id,"quality":quality,"at":[-bbox.mid().0,-bbox.mid().1,offset-bbox.lo.2],"seat":true,"source":m["source"],"shape":def,"level":level,"family":family,"envelope":level!="L2"});
    let features = features(m)?;
    ensure(
        level != "L2" || !features.is_empty() && m.get("body").is_some(),
        "detailed body and features required",
    )?;
    if level != "L0" {
        for (name, f, shape, mut meta) in features {
            let k = format!("{id}/{name}");
            ensure(objects.get(&k).is_none(), "duplicate feature")?;
            meta["parent"] = json!(id);
            meta["owner"] = json!(id);
            meta["shape"] = shape;
            meta["at"] = json!(f.p.a());
            let original = &m["features"][name.split('/').next().unwrap()];
            for attr in ["rotation", "mirror"] {
                if let Some(v) = original.get(attr) {
                    meta[attr] = v.clone()
                }
            }
            objects[k] = meta;
        }
    }
    Ok(json!({"unit":"um","objects":objects,"evidence":m}))
}
