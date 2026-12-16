//! Search two-BGA orientations and relative offsets, then grow local
//! neighborhoods directly from the pin assignments on both faces.
use super::*;
mod cluster;
#[derive(Clone, Copy, Debug, Serialize)]
struct Pose {
    angle: [i32; 2],
    delta: Pt,
    crossings: usize,
    max_pair_um: i32,
    total_manhattan_um: i32,
    #[serde(skip)]
    launch: [i32; 3],
}
fn orientations(r: &Request, b: &[Part], lib: &Value) -> Res<Vec<Pose>> {
    let mut candidate = Vec::new();
    let mut scans = vec![];
    for p in &b[..2] {
        let pkg = p.package.as_ref().ok_or("E_DDR array package")?;
        let mut ports = vec![];
        for rot in [0, 90, 180, 270] {
            let mut x = p.clone();
            x.rot = rot;
            let (_, pins) = x.map(lib, 8, true)?;
            let by_net = pins
                .into_iter()
                .filter(|pin| !pin.net.is_empty())
                .map(|pin| (pin.net, pin.at))
                .collect::<Map<_, _>>();
            ports.push((
                rot,
                if rot % 180 == 0 {
                    pkg.body.0
                } else {
                    pkg.body.1
                },
                by_net,
            ))
        }
        scans.push(ports)
    }
    for (i, s, m) in &scans[0] {
        for (j, t, n) in &scans[1] {
            let pairs = ["CK", "DQS0", "DQS1"]
                .iter()
                .filter_map(|&k| {
                    let l = format!("{k}_N");
                    Some((
                        (m.get(k)?.1 + m.get(&l)?.1) / 2,
                        (n.get(k)?.1 + n.get(&l)?.1) / 2,
                        (m.get(k)?.1 - m.get(&l)?.1).signum(),
                        (n.get(k)?.1 - n.get(&l)?.1).signum(),
                    ))
                })
                .collect::<Vec<_>>();
            require(!pairs.is_empty(), "DDR differential endpoints")?;
            let mut offsets = pairs.iter().map(|(a, z, ..)| a - z).collect::<Vec<_>>();
            offsets.sort();
            let ideal = offsets[offsets.len() / 2];
            let mut crossings = 0;
            for (k, (a, z, ..)) in pairs.iter().enumerate() {
                for (x, y, ..) in &pairs[..k] {
                    if (a - x) * (z - y) < 0 {
                        crossings += 1
                    }
                }
            }
            let pitch = 800;
            for adjust in [
                0,
                -pitch,
                pitch,
                -pitch / 2,
                pitch / 2,
                -2 * pitch,
                2 * pitch,
                -3 * pitch,
                3 * pitch,
            ] {
                let delta = Pt(
                    (s + t) / 2 + r.separation_um.unwrap_or(3000),
                    ideal + adjust + r.trim_um,
                );
                if delta.0 > 25400 || delta.1.abs() > 38100 {
                    continue;
                }
                let mut max_pair_um = 0;
                let mut total_manhattan_um = 0;
                for (net, a) in m {
                    if matches!(net.as_str(), "GND" | "VDDR" | "REF_DDR") {
                        continue;
                    }
                    let Some(z) = n.get(net) else { continue };
                    let d = z.plus(delta).minus(*a);
                    let len = d.0.abs() + d.1.abs();
                    total_manhattan_um += len;
                    if net.starts_with("DQS") || net.starts_with("CK") {
                        max_pair_um = max_pair_um.max(len);
                    }
                }
                candidate.push(Pose {
                    angle: [*i, *j],
                    delta,
                    crossings,
                    max_pair_um,
                    total_manhattan_um,
                    // The array centres are separated along X. Opposite Y
                    // polarity forces a dogleg. Inline source balls compete
                    // for the same X channel. Rank the transverse mismatch
                    // before aggregate wire length; this does not waive DRC.
                    launch: [
                        pairs.iter().filter(|p| p.2 * p.3 < 0).count() as i32,
                        pairs.iter().filter(|p| p.2 == 0).count() as i32,
                        pairs.iter().map(|p| (p.0 - p.1 - delta.1).abs()).sum(),
                    ],
                });
            }
        }
    }
    candidate.sort_by_key(|x| (x.crossings, x.max_pair_um, x.total_manhattan_um));
    Ok(candidate)
}
#[derive(Clone, Copy)]
struct BoxAt {
    face: usize,
    lo: Pt,
    hi: Pt,
}
impl BoxAt {
    fn at(&self, p: Pt) -> Self {
        Self {
            face: self.face,
            lo: self.lo.plus(p),
            hi: self.hi.plus(p),
        }
    }
    fn legal(self, size: Pt, occupied: &[Self]) -> bool {
        self.lo.0 >= 500
            && self.lo.1 >= 500
            && self.hi.0 <= size.0 - 500
            && self.hi.1 <= size.1 - 500
            && occupied.iter().all(|x| {
                x.face != self.face
                    || x.hi.0 < self.lo.0
                    || x.hi.1 < self.lo.1
                    || x.lo.0 > self.hi.0
                    || x.lo.1 > self.hi.1
            })
    }
}
fn envelope(p: &Part, lib: &Value) -> Res<(BoxAt, Vec<Pin>)> {
    let (shape, pins) = p.map(lib, 8, true)?;
    let mut t = BoxAt {
        face: if p.bottom { 8 } else { 1 },
        lo: shape.lo,
        hi: shape.hi,
    };
    for u in &pins {
        if let Some(x) = &u.land {
            let w = x.mask.0 / 2 + 120;
            let h = x.mask.1 / 2 + 120;
            t.lo.0 = t.lo.0.min(u.at.0 - w);
            t.hi.0 = t.hi.0.max(u.at.0 + w);
            t.lo.1 = t.lo.1.min(u.at.1 - h);
            t.hi.1 = t.hi.1.max(u.at.1 + h);
        }
    }
    Ok((t, pins))
}
fn install(p: &mut Part, target: Pt, obstacles: &[BoxAt], size: Pt, lib: &Value) -> Res<()> {
    let mut shapes = vec![];
    for rot in [0, 90, 180, 270] {
        p.rot = rot;
        let (shape, pins) = envelope(p, lib)?;
        let start = pins.first().ok_or("E_DDR local pin")?.at;
        shapes.push((rot, shape, start));
    }
    let mut best = None;
    let mut best_cost = i64::MAX;
    let grid = 400;
    for k in 0..=size.0.max(size.1) / grid {
        if i64::from(grid * k).pow(2) > best_cost {
            break;
        }
        for i in -k..=k {
            let steps = if i.abs() == k { k } else { 0 };
            for j in -steps..=steps {
                let a = if steps == 0 { k } else { j };
                for y in [a, -a] {
                    let pos = target.plus(Pt(grid * i, grid * y));
                    for &(rot, shape, start) in &shapes {
                        let cost = pos.d2(target) + pos.plus(start).d2(target);
                        if cost < best_cost && shape.at(pos).legal(size, obstacles) {
                            best_cost = cost;
                            best = Some((pos, rot))
                        }
                    }
                    if steps != 0 || a == 0 {
                        break;
                    }
                }
            }
        }
    }
    let (at, rot) = best.ok_or_else(|| format!("E_DDR no space {}", p.id))?;
    p.at = at;
    p.rot = rot;
    Ok(())
}
fn default_target(
    p: &Part,
    size: Pt,
    parts: &Map<String, Pt>,
    pins: &Map<String, Pt>,
    g: &Design,
) -> Pt {
    let Pt(w, h) = size;
    let body = p.package.as_ref().map_or(Pt(0, 0), |x| x.body);
    let inset = body.1 / 2 + 4500;
    // Project the median of already placed peer terminals to an available
    // edge. Shared returns and fan-out rails do not pull headers inward.
    let mut xy = vec![];
    for k in p.bind.values() {
        if matches!(
            k.as_str(),
            "GND" | "V33" | "A18" | "V18" | "VDDR" | "CORE" | "MPU" | "SYS"
        ) {
            continue;
        }
        if let Some(v) = g.a.nets.get(k) {
            xy.extend(v.iter().filter_map(|t| pins.get(t).copied()));
        }
    }
    let mid = if xy.is_empty() {
        parts.get("U1").copied().unwrap_or(Pt(w / 2, h / 2))
    } else {
        let i = xy.len() / 2;
        xy.sort_by_key(|p| p.0);
        let x = xy[i].0;
        xy.sort_by_key(|p| p.1);
        Pt(x, xy[i].1)
    };
    if p.id == "UP" {
        // Reserve room beside, away from the DDR bank, for the power stages.
        return Pt(mid.0 / 2, mid.1);
    }
    if p.id == "JPWR" {
        return Pt(w / 2, h - inset);
    }
    [
        Pt(inset, mid.1),
        Pt(w - inset, mid.1),
        Pt(mid.0, inset),
        Pt(mid.0, h - inset),
    ]
    .into_iter()
    .min_by_key(|t| t.d2(mid))
    .unwrap_or(mid)
}
pub(super) fn arrange(
    board: &mut Value,
    g: &Design,
    r: &mut Request,
    corridor: bool,
    lib: &Value,
    limits: &Value,
) -> V {
    let mut parts: Vec<Part> = parse(&board["parts"])?;
    require(parts.len() >= 2, "DDR missing sites")?;
    let choices = orientations(r, &parts, lib)?;
    if corridor {
        r.candidate = choices
            .iter()
            .enumerate()
            .min_by_key(|(_, p)| (p.crossings, p.launch, p.total_manhattan_um, p.max_pair_um))
            .map(|(index, _)| index)
            .ok_or("E_DDR no array orientation")?;
    }
    let pose = *choices.get(r.candidate).ok_or("E_DDR candidate ordinal")?;
    let mut pins = Map::new();
    let mut origins = Map::new();
    let mut boxes = Vec::new();
    let mut rows = vec![];
    // Reserve the two array footprints. Critical terminations land ahead
    // of general bypass and bias components. Every other owner follows.
    let mut order = (0..parts.len()).collect::<Vec<_>>();
    order.sort_by_key(|&index| match parts[index].id.as_str() {
        "U1" | "U2" => 0,
        "RCP" | "RNC" | "CCK" => 1,
        "UP" | "X1" => 2,
        "L1" | "L2" | "L3" | "UA" | "UD" => 3,
        id if id.starts_with("CD") => 4,
        _ => 5,
    });
    for i in order {
        let p = &mut parts[i];
        if i < 2 {
            let sign = if i == 0 { -1 } else { 1 };
            p.rot = pose.angle[i];
            p.at = Pt(
                (r.size_um.0 + sign * pose.delta.0) / 2,
                (r.size_um.1 + sign * pose.delta.1) / 2,
            );
        } else {
            let anchor = g.anchors.get(&p.id);
            let target = if let Some(k) = anchor {
                *pins.get(k).ok_or_else(|| format!("E_DDR anchor {k}"))?
            } else {
                default_target(p, r.size_um, &origins, &pins, g)
            };
            p.bottom = p.id.starts_with("CD")
                || p.id.starts_with("CR")
                || p.id.starts_with("RB")
                || matches!(p.id.as_str(), "RVTP" | "RZQ");
            if r.aligned_termination && matches!(p.id.as_str(), "RCP" | "RNC") {
                let a = pins[g.endpoint("U2", "CK")?];
                let b = pins[g.endpoint("U2", "CK_N")?];
                let axis = a.minus(b);
                let exit = r.termination_exit.as_deref().unwrap_or("near");
                let dst = if exit == "far" {
                    origins["U2"].minus(target)
                } else {
                    target.minus(origins["U2"])
                };
                let outward = if axis.0 == 0 {
                    Pt(dst.0.signum(), 0)
                } else {
                    Pt(0, dst.1.signum())
                };
                let (start, outward) = if matches!(exit, "gap_in" | "gap_out") {
                    let remote = origins["U1"].minus(origins["U2"]);
                    let samples = pins
                        .iter()
                        .filter_map(|(id, &pos)| id.starts_with("U2.").then_some(pos));
                    cluster::side_exit([a, b], target, remote, samples, exit == "gap_in")?
                } else {
                    let lateral = if p.id == "RCP" {
                        axis
                    } else {
                        Pt(-axis.0, -axis.1)
                    };
                    (target.plus(Pt(lateral.0 / 2, lateral.1 / 2)), outward)
                };
                p.rot = match outward {
                    Pt(0, 1) => 90,
                    Pt(0, -1) => 270,
                    Pt(1, 0) => 0,
                    Pt(-1, 0) => 180,
                    _ => return Err("E_DDR ambiguous clock exit".into()),
                };
                let (shape, _) = envelope(p, lib)?;
                p.at = (1..=31)
                    .find_map(|i| {
                        let at = start.plus(Pt(outward.0 * 400 * i, outward.1 * 400 * i));
                        shape.at(at).legal(r.size_um, &boxes).then_some(at)
                    })
                    .ok_or("E_DDR no symmetric clock exit")?;
            } else {
                install(p, target, &boxes, r.size_um, lib)?;
            }
            if let Some(a) = anchor {
                rows.push(
                    json!({"part":p.id,"target":a,"center_um":(p.at.d2(target) as f64).sqrt()}),
                );
            }
        }
        let (occ, ends) = envelope(p, lib)?;
        require(occ.legal(r.size_um, &boxes), "DDR pair clearance or edge")?;
        boxes.push(occ);
        origins.insert(p.id.clone(), p.at);
        for pin in ends {
            pins.insert(pin.id, pin.at);
        }
    }
    board["parts"] = json!(parts);
    if !g.windows.is_empty() {
        board["rules"] = json!({"routing_keepout":g.windows});
    }
    let mut summary = json!({"chosen":pose,"options":choices.len(),"bottom":parts.iter().filter(|p|p.bottom).count()});
    if corridor {
        let [opposite, inline, offset] = pose.launch;
        summary["launch"] = json!({"opposed":opposite,"inline":inline,"transverse_um":offset});
    }
    if let Some(policy) = r.placement_policy.as_deref() {
        let mut cluster = cluster::apply(
            board,
            lib,
            &mut rows,
            &g.local,
            limits,
            policy,
            r.bypass_retreat_um,
        )?;
        cluster["termination_exit"] = json!(if r.aligned_termination {
            r.termination_exit.as_deref().unwrap_or("near")
        } else {
            "free"
        });
        if !r.detail {
            for key in ["before", "after"] {
                if let Some(arrays) = cluster[key].as_object_mut() {
                    for row in arrays.values_mut() {
                        if let Some(m) = row.as_object_mut() {
                            m.remove("no_direct_option");
                        }
                    }
                }
            }
        }
        summary["bottom"] = cluster["bottom"].clone();
        summary["cluster"] = cluster;
    }
    Ok(json!({"summary":summary,"options":choices,"targets":rows}))
}
