use super::*;

fn region(x: &Value) -> Res<Option<(Pt, Pt)>> {
    let line = x[0].as_str().ok_or("E_CARRIER pose")?;
    let s = line
        .strip_prefix("auto(")
        .and_then(|s| s.strip_suffix(')'))
        .ok_or("E_CARRIER nonautomatic pose")?;
    if s.is_empty() {
        return Ok(None);
    }
    let v = s
        .split(',')
        .map(crate::lang::dimension)
        .collect::<Res<Vec<_>>>()?;
    require(v.len() == 4, "auto rectangle")?;
    Ok(Some((Pt(v[0], v[1]), Pt(v[2], v[3]))))
}

pub(super) fn plan(t: &Value, c: &Circuit, intent: &Value) -> V {
    let r = &intent["board"];
    let [x, y]: [String; 2] = parse(&r["size"])?;
    let dim = crate::lang::dimension;
    let size = Pt(dim(&x)?, dim(&y)?);
    let grid = dim(text(r, "grid")?)?;
    let line = dim(text(r, "width")?)?;
    let gap = dim(text(r, "gap")?)?;
    let drill = dim(text(r, "drill")?)?;
    require(
        line == 150 && gap == 150 && drill == 300 && grid == 125,
        "carrier process",
    )?;
    let mut window = Map::new();
    for id in c.a.bom.keys() {
        if let Some(w) = region(&t["placement"][id])? {
            window.insert(id, w);
        }
    }
    let mut near: Vec<_> = c
        .bypass
        .iter()
        .map(|(a, b, m, _)| json!([a, b, m]))
        .collect();
    let mut priority = Map::new();
    for net in ["OSCIN", "OSCOUT"] {
        let pins = c.a.nets.get(net).ok_or("E_CARRIER clock")?;
        let mut ends = Map::new();
        for p in pins {
            let (id, _) = p.split_once('.').ok_or("E_CARRIER clock terminal")?;
            let f = t["placement"][id][1].as_str().ok_or("E_CARRIER function")?;
            if id == text(&t["mux"], "controller")? {
                ends.insert("controller", p);
            } else if f == "interfaces.clock" {
                let xtal = c.a.nets["OSCIN"]
                    .iter()
                    .any(|pin| pin.starts_with(&format!("{id}.")))
                    && c.a.nets["OSCOUT"]
                        .iter()
                        .any(|pin| pin.starts_with(&format!("{id}.")));
                ends.insert(if xtal { "crystal" } else { "capacitor" }, p);
            }
        }
        require(ends.len() == 3 && pins.len() == 3, "HSE triplet")?;
        near.push(json!([ends["crystal"], ends["controller"], 8300]));
        near.push(json!([ends["capacitor"], ends["crystal"], 4600]));
        priority.insert(net, 3);
    }
    Ok(
        json!({"op":"arrange","board":{"size":size,"grid":grid,"line":line,"gap":gap,"process":"ML23",
        "copper":[35,35,35,35],"dielectric":[180,1100,180],"through_um":[340,300,600],
        "planes":{"2":"GND","3":"VCC"},"ground":"GND","min_finished_um":250,
        "strategy":"center","parts":c.a.parts,"budget":32000,
        "rules":{"edge_um":400,"window":window,"priority":priority,"width_um":{"VIN":250,"VCC":250,"GND":250},"power":{"paths":(["VIN","GND","VCC"].map(|k|json!({"net":k,"terminals":c.a.nets[k],"vias":1}))),"neck_max_um":0}}},
        "placement":{"step":150,"beam":8,"budget":1200000,"near":near}}),
    )
}

// Match the crystal's terminal direction to the ordered HSE pair. Place it
// in an outward window derived from both controller pins, retaining all
// original rules. The trial window and frozen set do not constrain future edits.
pub(super) fn align(t: &Value, c: &Circuit, b: &Board, step: i32, clearance: i32) -> V {
    let owner = text(&t["mux"], "controller")?;
    let chip =
        b.d.parts
            .iter()
            .find(|p| p.id == owner)
            .ok_or("E_CARRIER controller")?;
    let ids = |k: &str| b.nets[k].iter().map(|&i| &b.pins[i]).collect::<Vec<_>>();
    let mut xy = vec![];
    let mut terminals = vec![];
    let crystal =
        b.d.parts
            .iter()
            .find(|p| {
                p.id != owner
                    && ["OSCIN", "OSCOUT"]
                        .iter()
                        .all(|&k| p.bind.values().any(|v| v == k))
            })
            .ok_or("E_CARRIER crystal")?;
    for net in ["OSCIN", "OSCOUT"] {
        let pins = ids(net);
        let get = |s: &str| {
            pins.iter()
                .find(|p| p.id.split('.').next() == Some(s))
                .map(|p| p.at)
                .ok_or("E_CARRIER clock pin")
        };
        xy.push(get(owner)?);
        terminals.push(get(&crystal.id)?);
    }
    let tangent = xy[1].minus(xy[0]);
    let direction = |d: Pt| Pt(d.0.signum(), d.1.signum());
    require(
        (tangent.0 == 0) != (tangent.1 == 0),
        "HSE alignment requires a row of pins",
    )?;
    let delta = terminals[1]
        .minus(terminals[0])
        .rotate((360 - crystal.rot) % 360);
    let rot = [0, 90, 180, 270]
        .into_iter()
        .find(|&a| direction(delta.rotate(a)) == direction(tangent))
        .ok_or("E_CARRIER HSE axis")?;
    let mid = xy[0].plus(Pt(tangent.0 / 2, tangent.1 / 2));
    let d = direction(mid.minus(chip.at));
    let normal = if tangent.0 == 0 {
        Pt(d.0, 0)
    } else {
        Pt(0, d.1)
    };
    let center = mid.plus(Pt(normal.0 * clearance, normal.1 * clearance));
    let pkg = crystal
        .package
        .as_ref()
        .ok_or("E_CARRIER no oscillator package")?;
    let sz = pkg.body.rotate(rot);
    let margin = Pt(
        sz.0.abs() / 2 + if normal.0 == 0 { 900 } else { 750 },
        sz.1.abs() / 2 + if normal.1 == 0 { 900 } else { 750 },
    );
    let mut board = json!(b.d);
    let rules = &mut board["rules"];
    rules["rotation"][&crystal.id] = json!([rot]);
    rules["window"][&crystal.id] = json!([center.minus(margin), center.plus(margin)]);
    let size = chip
        .package
        .as_ref()
        .ok_or("E_CARRIER controller body")?
        .body;
    let ring = size.0.max(size.1) * 6 / 5;
    let mut fixed = b.d.rules.fixed.clone();
    let mut gaps = b.d.rules.distance.clone();
    for (a, z, _, _) in &c.bypass {
        for n in [a, z] {
            fixed.insert(n.split_once('.').ok_or("E_CARRIER id")?.0.to_owned());
        }
    }
    for header in t["headers"]
        .as_object()
        .ok_or("E_CARRIER headers")?
        .values()
    {
        fixed.insert(text(header, "id")?.to_owned());
    }
    for p in &b.d.parts {
        if fixed.contains(&p.id) || t["placement"][&p.id][1] == "interfaces.clock" {
            continue;
        }
        let cap = c.interface["ratings"][&p.id]["parameters"]
            .get("capacitance")
            .is_some()
            || p.package.as_ref().is_some_and(|r| r.kind.starts_with('C'));
        if !cap {
            gaps.push((owner.to_owned(), p.id.clone(), ring, 60000));
        }
    }
    rules["fixed"] = json!(fixed);
    rules["distance"] = json!(gaps);
    let window = rules["window"][&crystal.id].clone();
    let mut next = arrange::arrange(&json!({"op":"arrange","board":board,
        "placement":{"beam":4,"step":step,"budget":1200000}}))?;
    next["board"]["rules"] = json!(b.d.rules);
    next["alignment"] = json!({"pair":xy,"crystal":crystal.id,"rotation":rot,"outward_um":clearance,
        "window":window,"released_after_placement":true,"outside_ring_um":ring});
    Ok(next)
}
